"""New on-road HUD skin (OnroadHudStyle=new, 'classic' restores hud_renderer.ClassicHudRenderer).

Design goals for comma 3 (Adreno 630 / 2160x1080 / 20 FPS):
  * All static chrome (gradients, arc ticks, unit) is baked into one cached
    RenderTexture, rebuilt only when rect / unit / font changes.
  * State is sampled at 10 Hz, clock and timers at 1 Hz; dynamic text is
    measured through measure_text_cached and only formatted when the value
    changed, so per-frame cost stays a few dozen small 2D draws.
  * Every data source is guarded: a missing navd / mapd / radar message only
    hides the affected card, never interrupts the render loop.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone

import pyray as rl

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.common.conversions import Conversions as CV
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.onroad.exp_button import ExpButton
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.text_render import no_text_scale
from openpilot.system.ui.lib.widget import Widget

SET_SPEED_NA = 255
CRUISE_DISABLED_CHAR = "-"
KM_TO_MILE = 0.621371
MAP_LIMIT_IS_KPH = False  # mapd writes MapSpeedLimit in m/s
RED_LIGHT_NEAR_M = 80.0
STATE_INTERVAL = 0.1
SLOW_INTERVAL = 1.0

# The new HUD follows the same +30% readability bump as the classic HUD.
# Fonts, paddings, pills and card geometry are derived from this factor.
NEW_HUD_SCALE = 1.3
STEERING_ARC_SCALE = 1.2
# Every card except the top-left vehicle-info block is enlarged another +20%
# for readability on the comma 3 panel.
CARD_TEXT_SCALE = 1.2
# Right-hand place / road-name text (navigation road names and the
# "current road" card) is enlarged another +30% for readability.
ROAD_NAME_SCALE = 1.3
# The device clock runs in UTC; show clock, date and ETA in Beijing time.
BEIJING_TZ = timezone(timedelta(hours=8))

# Left-side QR code (replaces the left speed-limit sign in the new HUD).
# URL follows the device's current IP so it works on both WiFi LAN and c3 hotspot.
QR_SERVICE_PORT = 8765
QR_REFRESH_INTERVAL = 5.0  # seconds between IP checks

def _device_ip() -> str | None:
  """Return current non-loopback IPv4 address, preferring wlan0."""
  try:
    out = subprocess.check_output(["ip", "-4", "-o", "addr", "show"],
                                  timeout=1.5, text=True)
    candidates = []
    for line in out.splitlines():
      parts = line.split()
      if len(parts) >= 4 and parts[2] == "inet":
        ip = parts[3].split("/")[0]
        if ip and not ip.startswith("127."):
          candidates.append((parts[1], ip))
    for iface, ip in candidates:
      if iface == "wlan0":
        return ip
    return candidates[0][1] if candidates else None
  except Exception:
    pass
  return None

def _qr_url() -> str | None:
  ip = _device_ip()
  return f"http://{ip}:{QR_SERVICE_PORT}/" if ip else None

def _qr_matrix(url: str) -> tuple[str, ...]:
  import qrcode
  q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                    box_size=1, border=2)
  q.add_data(url)
  q.make(fit=True)
  return tuple("".join("1" if c else "0" for c in row) for row in q.get_matrix())
def _fs(size: float) -> int:
  return int(round(size * NEW_HUD_SCALE))


def _px(value: float) -> int:
  return int(round(value * NEW_HUD_SCALE))


def _card_fs(size: float) -> int:
  return int(round(size * CARD_TEXT_SCALE))


def _road_fs(size: float) -> int:
  return int(round(size * ROAD_NAME_SCALE))


def _beijing_now() -> datetime:
  return datetime.now(BEIJING_TZ)


def _pill_text_top(y: float, h: float, size: int) -> float:
  return y + (h - size) * 0.42


# Palette tuned for the dark camera overlay
WHITE = rl.Color(255, 255, 255, 255)
WHITE_SOFT = rl.Color(255, 255, 255, 220)
WHITE_DIM = rl.Color(200, 210, 215, 170)
CYAN = rl.Color(96, 208, 236, 255)
GREEN = rl.Color(110, 220, 155, 255)
RED = rl.Color(220, 62, 62, 235)
RED_BG = rl.Color(120, 32, 32, 220)
YELLOW = rl.Color(230, 195, 70, 255)
CARD_BG = rl.Color(10, 22, 34, 190)
CARD_BG_SOLID = rl.Color(9, 20, 32, 225)
CARD_LINE = rl.Color(120, 175, 205, 90)
GRADIENT_TOP = rl.Color(0, 0, 0, 130)
GRADIENT_BOTTOM = rl.Color(0, 0, 0, 0)
GREY = rl.Color(130, 140, 148, 255)
BLACK_SOFT = rl.Color(0, 0, 0, 150)


def _num(value, default: float = 0.0) -> float:
  return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _bool(value) -> bool:
  return bool(value) if isinstance(value, bool) else False


def _text(value) -> str:
  if isinstance(value, str):
    return value
  if isinstance(value, bytes):
    return value.decode("utf-8", "replace")
  return ""


def _fmt_mmss(seconds: float) -> str:
  total = max(0, int(seconds))
  h, rem = divmod(total, 3600)
  m, s = divmod(rem, 60)
  return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _gear_label(gear) -> str:
  name = str(getattr(gear, "name", "") or "").lower()
  if "park" in name:
    return "驻车"
  if "reverse" in name:
    return "倒车"
  if "neutral" in name:
    return "空挡"
  if any(k in name for k in ("drive", "sport", "eco", "manumatic", "low")):
    return "前进"
  return ""


def _is_drive_gear(gear) -> bool:
  name = str(getattr(gear, "name", "") or "").lower()
  return any(k in name for k in ("drive", "sport", "eco", "manumatic", "low"))


def _maneuver_arrow(action: str) -> str:
  a = (action or "").lower()
  if "掉头" in a or "uturn" in a:
    return "⤴"
  if "左" in a or "left" in a:
    return "↖"
  if "右" in a or "right" in a:
    return "↗"
  if "直" in a or "straight" in a or "continue" in a:
    return "↑"
  if "并入" in a or "merge" in a:
    return "⇧"
  return "↑"


class NewHudRenderer(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._font_bold = gui_app.font(FontWeight.BOLD)
    self._font_semi = gui_app.font(FontWeight.SEMI_BOLD)
    self._font_medium = gui_app.font(FontWeight.MEDIUM)
    self._exp_button = ExpButton(192, 144)
    self._show_brake_status = False
    self._brake_ts = 0.0

    self._static_texture = None
    self._static_key = None

    self._last_state_ts = 0.0
    self._last_slow_ts = 0.0
    self._last_vehicle_refresh = 0.0
    self._last_tick = time.monotonic()
    self._was_started = False
    self._nav_prev_active = False
    self._nav_initial_distance = 0.0
    self._nav_road_name = ""
    self._drive_seconds = 0.0
    self._red_seconds = 0.0
    self._clock_str = "--:--"
    self._date_str = ""
    self._host_temp = "--°C"

    # Cached device identity (read once / on onroad transition, never per frame)
    self._car_name = "Ford Edge"
    self._branch_name = "bp-4.0"
    self._model_name = "Default"
    self._load_vehicle_info()

    self._state = {
      "speed": 0.0, "set_speed": SET_SPEED_NA, "cruise_set": False, "cruise_avail": False,
      "gear": "", "steer_deg": 0.0, "stock_lkas": False, "steering_pressed": False,
      "lat_active": False, "enabled": False, "status": UIStatus.DISENGAGED,
      "map_limit": 0.0, "map_limit_valid": False, "road_name": "",
      "vision_limit": 0.0, "vision_limit_valid": False, "speed_limit_source": "none",
      "lead_d": 0.0, "lead_v": 0.0, "lead_rel": 0.0, "lead_status": False, "lead_radar": False,
      "nav_active": False, "nav_arrow": "↑", "nav_primary": "", "nav_secondary": "",
      "nav_distance": 0.0, "nav_eta": "", "nav_remaining": "", "nav_progress": 0.0,
      "near_junction": False, "stopped_in_d": False,
      "left_blindspot": False, "right_blindspot": False, "left_blinker": False, "right_blinker": False,
      "radar_overlay": True,
    }
    self._opt_cache = ((False, True), 0.0)
    # Bound cache of (font, measured size) per (font_id, text, size)
    self._text_cache: dict[tuple[int, str, int], tuple] = {}

  # --- cached device metadata ------------------------------------------------

  def _load_vehicle_info(self) -> None:
    try:
      from cereal import car as car_capnp
    except Exception:
      car_capnp = None
    try:
      raw = None
      for key in ("CarParams", "CarParamsCache", "CarParamsPersistent"):
        try:
          raw = self._params.get(key)
          if raw:
            break
        except Exception:
          continue
      if raw and car_capnp is not None:
        with car_capnp.CarParams.from_bytes(raw) as cp:
          brand = _text(cp.brand).upper()
          fingerprint = _text(cp.carFingerprint).upper()
          if fingerprint:
            self._car_name = fingerprint.replace("FORD ", "Ford ").title() if brand == "FORD" else fingerprint
          elif brand:
            self._car_name = brand.title()
    except Exception:
      pass

    try:
      raw = self._params.get("ModelManager_ActiveBundle", encoding="utf-8")
      if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
      bundle = json.loads(raw) if raw else {}
      self._model_name = _text(bundle.get("displayName") or bundle.get("internalName")) or "Default"
      if len(self._model_name) > 34:
        self._model_name = self._model_name[:33] + "..."
    except Exception:
      pass

    try:
      git_head = os.getenv("BP_GIT_HEAD", "/data/openpilot/.git/HEAD")
      with open(git_head, encoding="utf-8", errors="replace") as f:
        head = f.read().strip()
      if head.startswith("ref: refs/heads/"):
        self._branch_name = head[len("ref: refs/heads/"):]
      elif head.startswith("ref:"):
        self._branch_name = head.split("/", 1)[-1]
    except Exception:
      pass

  def _refresh_options(self):
    now = time.monotonic()
    if now - self._opt_cache[1] < SLOW_INTERVAL:
      return
    enabled = False
    try:
      enabled = _bool(self._params.get_bool("OnlineNavigationEnabled"))
    except Exception:
      pass
    radar = True
    try:
      radar = _bool(self._params.get_bool("FordPrefShowRadarLeadOverlay"))
    except Exception:
      pass
    road = ""
    try:
      raw_road = self._params.get("NavRoadName", encoding="utf-8")
      if isinstance(raw_road, bytes):
        raw_road = raw_road.decode("utf-8", "replace")
      road = _text(raw_road).strip()
    except Exception:
      road = ""
    self._nav_road_name = road
    self._opt_cache = ((enabled, radar), now)

  # --- state sampling (10 Hz) ------------------------------------------------

  def _update_state(self) -> None:
    now = time.monotonic()
    dt = min(0.5, max(0.0, now - self._last_tick))
    self._last_tick = now

    started = bool(ui_state.started)
    if started and not self._was_started:
      self._drive_seconds = 0.0
      self._red_seconds = 0.0
      self._load_vehicle_info()
    self._was_started = started
    if started:
      self._drive_seconds += dt

    if now - self._last_slow_ts >= SLOW_INTERVAL:
      self._last_slow_ts = now
      lt = _beijing_now()
      self._clock_str = f"{lt.hour:02d}:{lt.minute:02d} {lt.second:02d}"
      week = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[lt.weekday()]
      self._date_str = f"{lt.month}月{lt.day}日 {week}"
      try:
        dev = ui_state.sm["deviceState"]
        temperature = _num(dev.maxTempC, 0.0)
        if temperature <= 0:
          temps = dev.cpuTempC
          temperature = _num(temps[0], 0.0) if len(temps) else 0.0
        self._host_temp = f"{int(round(temperature))}°C" if temperature > 0 else "--°C"
      except Exception:
        self._host_temp = "--°C"

    if now - self._last_state_ts < STATE_INTERVAL:
      self._update_timers(dt)
      return
    self._last_state_ts = now
    self._refresh_options()

    sm = ui_state.sm
    s = self._state
    s["vision_limit_valid"] = False
    s["vision_limit"] = 0.0
    try:
      cs = sm["carState"]
      ctrl = sm["controlsState"]
      s["status"] = ui_state.status
      s["enabled"] = bool(ui_state.engaged)
      s["gear"] = _gear_label(cs.gearShifter)
      s["steer_deg"] = _num(getattr(cs, "steeringAngleDeg", 0))
      s["stock_lkas"] = _bool(getattr(cs, "stockLkas", False))
      s["steering_pressed"] = _bool(getattr(cs, "steeringPressed", False))
      s["left_blindspot"] = _bool(getattr(cs, "leftBlindspot", False))
      s["right_blindspot"] = _bool(getattr(cs, "rightBlindspot", False))
      s["left_blinker"] = _bool(getattr(cs, "leftBlinker", False))
      s["right_blinker"] = _bool(getattr(cs, "rightBlinker", False))

      v_cruise = _num(getattr(cs, "vCruiseCluster", 0))
      if v_cruise == 0.0:
        v_cruise = _num(getattr(ctrl, "vCruiseDEPRECATED", 0))
      s["set_speed"] = v_cruise
      s["cruise_set"] = 0 < v_cruise < SET_SPEED_NA
      s["cruise_avail"] = v_cruise != -1

      v_ego_cluster = _num(getattr(cs, "vEgoCluster", 0))
      if v_ego_cluster > 0:
        self._cluster_seen = True
      v_ego = v_ego_cluster if getattr(self, "_cluster_seen", False) and v_ego_cluster > 0 else _num(getattr(cs, "vEgo", 0))
      s["speed"] = max(0.0, v_ego * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH))
      s["v_ego"] = v_ego
      s["stopped_in_d"] = _is_drive_gear(cs.gearShifter) and v_ego < 0.3 and not _bool(getattr(cs, "parkingBrake", False))

      lat = sm["carControl"]
      s["lat_active"] = _bool(getattr(lat, "latActive", False))

      # Original-car vision speed-limit sign (Ford TSR, m/s).
      raw_vision = _num(getattr(getattr(cs, "cruiseState", None), "speedLimit", 0.0))
      if 0.5 < raw_vision < 80.0:
        s["vision_limit_valid"] = True
        s["vision_limit"] = raw_vision * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH)
    except Exception as e:
      cloudlog.debug(f"HUD carState update skipped: {e}")

    # Speed-limit sign priority: AMap navigation limit > mapd map limit >
    # original-car vision sign. AMap v5's current road name overrides mapd's.
    nav_enabled, _ = self._opt_cache[0]
    nav_alive = False
    nav_limit_valid = False
    nav_limit = 0.0
    nav_road = ""
    try:
      nav = sm["navInstruction"]
      nav_alive = nav_enabled and bool(sm.alive["navInstruction"]) and bool(sm.valid["navInstruction"])
      if nav_alive:
        nav_primary_txt = _text(getattr(nav, "maneuverPrimaryText", ""))
        nav_rem_m = _num(getattr(nav, "distanceRemaining", 0))
        raw_nav_ms = _num(getattr(nav, "speedLimit", 0.0))
        if 0.5 < raw_nav_ms < 80.0 and nav_primary_txt and nav_rem_m > 0:
          nav_limit_valid = True
          nav_limit = raw_nav_ms * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH)
        if nav_primary_txt and nav_rem_m > 0:
          nav_road = self._nav_road_name
    except Exception:
      pass

    map_valid = False
    map_limit = 0.0
    road = ""
    try:
      m = sm["liveMapDataSP"]
      raw_limit = _num(m.speedLimit)
      if _bool(m.speedLimitValid) and raw_limit > 0:
        map_valid = True
        map_limit = raw_limit * (3.6 if ui_state.is_metric else CV.MS_TO_MPH) if not MAP_LIMIT_IS_KPH else (
          raw_limit if ui_state.is_metric else raw_limit * KM_TO_MILE)
      road = _text(m.roadName).strip()
      if len(road) > 28:
        road = road[:27] + "..."
    except Exception:
      pass
    if nav_road:
      road = nav_road[:28]
    s["road_name"] = road
    if nav_limit_valid:
      s["map_limit"] = nav_limit
      s["map_limit_valid"] = True
      s["speed_limit_source"] = "map"
    elif map_valid:
      s["map_limit"] = map_limit
      s["map_limit_valid"] = True
      s["speed_limit_source"] = "map"
    elif s.get("vision_limit_valid"):
      s["map_limit"] = s["vision_limit"]
      s["map_limit_valid"] = True
      s["speed_limit_source"] = "vision"
    else:
      s["map_limit"] = 0.0
      s["map_limit_valid"] = False
      s["speed_limit_source"] = "none"

    try:
      lead = sm["radarState"].leadOne
      s["lead_status"] = _bool(lead.status)
      s["lead_d"] = _num(lead.dRel)
      s["lead_v"] = _num(lead.vLead) * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH)
      s["lead_rel"] = _num(lead.vRel) * (CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH)
      s["lead_radar"] = _bool(lead.radar) and self._opt_cache[0][1]
    except Exception:
      s["lead_status"] = False

    try:
      nav_enabled, _ = self._opt_cache[0]
      nav = sm["navInstruction"]
      alive = nav_enabled and bool(sm.alive["navInstruction"]) and bool(sm.valid["navInstruction"])
      nav_primary_txt = _text(getattr(nav, "maneuverPrimaryText", "")) if alive else ""
      s["nav_active"] = alive and bool(nav_primary_txt)
      s["near_junction"] = False
      if alive and not self._nav_prev_active:
        self._nav_initial_distance = 0.0
      self._nav_prev_active = alive and bool(nav_primary_txt)
      if s["nav_active"]:
        s["nav_primary"] = nav_primary_txt
        s["nav_secondary"] = _text(getattr(nav, "maneuverSecondaryText", ""))
        s["nav_distance"] = _num(getattr(nav, "maneuverDistance", 0))
        s["nav_arrow"] = _maneuver_arrow(_text(getattr(nav, "maneuverType", "")) or _text(getattr(nav, "maneuverModifier", "")))
        rem_m = _num(getattr(nav, "distanceRemaining", 0))
        rem_s = _num(getattr(nav, "timeRemaining", 0))
        if rem_m > 0 and (self._nav_initial_distance == 0 or rem_m > self._nav_initial_distance):
          self._nav_initial_distance = rem_m
        s["nav_progress"] = (1.0 - rem_m / self._nav_initial_distance) if self._nav_initial_distance > 0 else 0.05
        s["nav_eta"] = self._eta_clock(rem_s)
        s["nav_remaining"] = (
          f"{int(round(rem_s / 60))}分钟 · {rem_m / 1000:.1f}公里" if ui_state.is_metric
          else f"{int(round(rem_s / 60))}分钟 · {rem_m * KM_TO_MILE / 1000:.1f}英里"
        )
        # Red-light timer only counts near a junction when online navigation is live
        for m in nav.allManeuvers:
          if 0 <= _num(getattr(m, "distance", 0)) <= RED_LIGHT_NEAR_M:
            s["near_junction"] = True
            break
        if s["nav_distance"] <= RED_LIGHT_NEAR_M:
          s["near_junction"] = True
    except Exception as e:
      cloudlog.debug(f"HUD nav update skipped: {e}")
      s["nav_active"] = False
      s["near_junction"] = False

    self._update_timers(dt)

  @staticmethod
  def _eta_clock(seconds: float) -> str:
    if seconds <= 0:
      return "--:--"
    t = _beijing_now().timestamp() + seconds
    lt = datetime.fromtimestamp(t, BEIJING_TZ)
    return f"{lt.hour:02d}:{lt.minute:02d}"

  def _update_timers(self, dt: float) -> None:
    s = self._state
    stopped = s["stopped_in_d"] and (not s["nav_active"] or s["near_junction"])
    if stopped and ui_state.started:
      self._red_seconds += dt
    else:
      self._red_seconds = 0.0
    s["red_seconds"] = self._red_seconds
    s["drive_seconds"] = self._drive_seconds

  # --- static chrome cache --------------------------------------------------

  def prepare_static(self, rect: rl.Rectangle) -> None:
    key = (int(rect.x), int(rect.y), int(rect.width), int(rect.height), bool(ui_state.is_metric))
    if self._static_key == key and self._static_texture is not None:
      return
    self.close_static()
    w, h = int(rect.width), int(rect.height)
    if w <= 0 or h <= 0:
      return
    tex = rl.load_render_texture(w, h)
    rl.begin_texture_mode(tex)
    rl.clear_background(rl.BLANK)
    # Top and bottom soft scrims behind cards
    rl.draw_rectangle_gradient_v(0, 0, w, 420, GRADIENT_TOP, GRADIENT_BOTTOM)
    rl.draw_rectangle_gradient_v(0, h - 360, w, 360, GRADIENT_BOTTOM, GRADIENT_TOP)
    # Steering wheel arc ticks and speed bar background (never change)
    self._draw_arc_static(w, h)
    bar_y = h - _px(40) - _px(238)
    for i in range(36):
      rl.draw_rectangle(_px(60) + i * _px(14), bar_y, _px(8), _px(22), rl.Color(120, 130, 140, 85))
    rl.end_texture_mode()
    self._static_texture = tex
    self._static_key = key

  def _draw_arc_static(self, w: int, h: int) -> None:
    # +20% steering arc for readability on the comma 3 panel (same as classic HUD).
    cx, cy = w * 0.5 - 180, h - 120
    radius = 330.0 * STEERING_ARC_SCALE
    for deg in range(-50, 51, 5):
      rad = math.radians(deg - 90)
      major = deg % 15 == 0
      r0 = radius - (34 if major else 18) * STEERING_ARC_SCALE
      r1 = radius
      x0, y0 = cx + r0 * math.cos(rad), cy + r0 * math.sin(rad)
      x1, y1 = cx + r1 * math.cos(rad), cy + r1 * math.sin(rad)
      col = rl.Color(220, 230, 235, 190 if major else 110)
      rl.draw_line_ex(rl.Vector2(x0, y0), rl.Vector2(x1, y1), (3 if major else 2) * STEERING_ARC_SCALE, col)

  def close_static(self) -> None:
    if self._static_texture is not None:
      rl.unload_render_texture(self._static_texture)
      self._static_texture = None
    self._static_key = None

  def close(self) -> None:
    self.close_static()

  # --- text / primitives ----------------------------------------------------

  def _font_for(self, font, text: str):
    if not text or text.isascii():
      return font
    try:
      from openpilot.bluepilot.ui.lib.i18n import font_for_text, needs_dynamic_font
      if needs_dynamic_font(text):
        return font_for_text(text, 48) or font
    except Exception:
      pass
    return font

  @staticmethod
  def _font_key(font) -> int:
    """Stable cache key for a pyray Font struct (it has no `.id` field)."""
    try:
      return int(font.texture.id)
    except Exception:
      return id(font)

  def _measure(self, text: str, font, size: int) -> float:
    if not text:
      return 0.0
    key = (self._font_key(font), text, size)
    entry = self._text_cache.get(key)
    if entry is None:
      resolved = self._font_for(font, text)
      width = measure_text_cached(resolved, text, size).x
      entry = (resolved, width)
      if len(self._text_cache) >= 96:
        self._text_cache.clear()
      self._text_cache[key] = entry
    return float(entry[1])

  def _fit_text(self, text: str, font, size: int, max_width: float) -> str:
    """Trim a string with an ellipsis so it never overflows its card."""
    if not text:
      return ""
    if self._measure(text, font, size) <= max_width:
      return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
      mid = (lo + hi + 1) // 2
      if self._measure(text[:mid] + ell, font, size) <= max_width:
        lo = mid
      else:
        hi = mid - 1
    return (text[:lo] + ell) if lo > 0 else ell

  def _draw_text(self, text: str, x: float, y: float, size: int, color=WHITE,
                 font=None, align: str = "left") -> float:
    if not text:
      return 0.0
    font = font or self._font_medium
    key = (self._font_key(font), text, size)
    entry = self._text_cache.get(key)
    if entry is None:
      resolved = self._font_for(font, text)
      width = measure_text_cached(resolved, text, size).x
      entry = (resolved, width)
      if len(self._text_cache) >= 96:
        self._text_cache.clear()
      self._text_cache[key] = entry
    resolved, width = entry
    if align == "center":
      x -= width / 2
    elif align == "right":
      x -= width
    rl.draw_text_ex(resolved, text, rl.Vector2(x, y), size, 0, color)
    return float(width)

  def _pill(self, x: float, y: float, w: float, h: float, bg=CARD_BG, border=CARD_LINE,
            radius: float = 0.28) -> None:
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), radius, 18, bg)
    if border is not None:
      rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x, y, w, h), radius, 18, 2, border)

  # --- render ----------------------------------------------------------------

  def _render(self, rect: rl.Rectangle) -> None:
    self.prepare_static(rect)
    with no_text_scale():
      if self._static_texture is not None:
        rl.draw_texture_pro(
          self._static_texture.texture,
          rl.Rectangle(0, 0, float(self._static_texture.texture.width), -float(self._static_texture.texture.height)),
          rl.Rectangle(rect.x, rect.y, rect.width, rect.height),
          rl.Vector2(0, 0), 0.0, rl.WHITE,
        )
      for part in (self._draw_vehicle_and_timers, self._draw_top_right,
                   self._draw_speed_cluster, self._draw_lead_card):
        try:
          part(rect)
        except Exception as e:
          cloudlog.debug(f"HUD draw part {part.__name__} skipped: {e}")
      bx = rect.x + rect.width - 30 - 192
      by = rect.y + 30
      self._exp_button.render(rl.Rectangle(bx, by, 192, 192))

  def handle_mouse_event(self) -> bool:
    return bool(self._exp_button.handle_mouse_event())

  def _draw_vehicle_and_timers(self, rect: rl.Rectangle) -> None:
    x, y = rect.x + _px(42), rect.y + _px(28)
    self._draw_text(self._car_name, x, y, _fs(48), WHITE, self._font_bold)
    self._draw_text(f"分支 {self._branch_name}", x, y + _px(62), _fs(30), WHITE_DIM)
    self._draw_text(f"模型 {self._model_name}", x, y + _px(102), _fs(30), WHITE_DIM)
    # Trip timer (no QR code)
    ty = y + _px(152)
    pw, ph = _px(152), _px(54)
    self._pill(x, ty, pw, ph, RED_BG, None, 0.35)
    self._draw_text(_fmt_mmss(self._state["drive_seconds"]), x + pw / 2,
                    _pill_text_top(ty, ph, _fs(34)), _fs(34), WHITE, self._font_semi, "center")
    # Red-light timer, only when actively counting
    if self._state["red_seconds"] >= 1.0:
      rx = x + _px(168)
      self._pill(rx, ty, pw, ph, RED_BG, None, 0.35)
      self._draw_text(_fmt_mmss(self._state["red_seconds"]), rx + pw / 2,
                      _pill_text_top(ty, ph, _fs(34)), _fs(34), WHITE, self._font_semi, "center")

  def _draw_top_right(self, rect: rl.Rectangle) -> None:
    s = self._state
    t = CARD_TEXT_SCALE
    w = int(round(480 * t))
    x = rect.x + rect.width - 240 - w
    y = rect.y + _px(28)

    # Clock / date / host temperature card (Beijing time)
    h1 = 172
    self._pill(x, y, w, h1, CARD_BG_SOLID, CARD_LINE)
    self._draw_text(self._clock_str[:5], x + 24, y + 10, _card_fs(76), WHITE, self._font_bold)
    self._draw_text(self._clock_str[6:], x + int(round(252 * t)), y + int(round(32 * t)),
                    _card_fs(36), WHITE_DIM)
    self._draw_text(f"主机 {self._host_temp}", x + int(round(312 * t)), y + int(round(28 * t)),
                    _card_fs(34), WHITE_DIM)
    self._draw_text(self._date_str, x + 24, y + 106, _card_fs(34), WHITE_SOFT)

    # Approximate status capsules (no real fusion signal on this platform)
    cap_y = y + h1 + 14
    cap_h = 72
    cap_x = x
    if s["steering_pressed"] or s["stock_lkas"]:
      cap_w = int(round(230 * t))
      self._pill(cap_x, cap_y, cap_w, cap_h, CARD_BG, CYAN, 0.35)
      self._draw_text("原车转向中", cap_x + cap_w / 2,
                      _pill_text_top(cap_y, cap_h, _card_fs(36)), _card_fs(36), CYAN, self._font_semi, "center")
      cap_x += cap_w + int(round(12 * t))
    if s["lat_active"] and s["stock_lkas"]:
      cap_w = w - (cap_x - x)
      self._pill(cap_x, cap_y, cap_w, cap_h, CARD_BG, GREEN, 0.35)
      self._draw_text("融合·原车主控", cap_x + cap_w / 2,
                      _pill_text_top(cap_y, cap_h, _card_fs(32)), _card_fs(32), GREEN, self._font_semi, "center")
    elif s["lat_active"]:
      cap_w = w - (cap_x - x)
      self._pill(cap_x, cap_y, cap_w, cap_h, CARD_BG, GREEN, 0.35)
      self._draw_text("辅助驾驶中", cap_x + cap_w / 2,
                      _pill_text_top(cap_y, cap_h, _card_fs(34)), _card_fs(34), GREEN, self._font_semi, "center")

    # Navigation / current-road card
    nav_y = cap_y + cap_h + 14
    if s["nav_active"] and s["nav_primary"]:
      nav_h = 252
      self._pill(x, nav_y, w, nav_h, CARD_BG_SOLID, CYAN)
      self._draw_text(s["nav_arrow"], x + 24, nav_y + 12, _card_fs(96), CYAN, self._font_bold)
      dist = s["nav_distance"]
      dist_txt = f"{dist / 1000:.1f}公里" if dist >= 1000 else f"{int(round(dist))}米"
      self._draw_text(dist_txt, x + int(round(140 * t)), nav_y + 20, _card_fs(60), WHITE, self._font_bold)
      max_txt_w = w - int(round(140 * t)) - 24
      primary_fs = _road_fs(_card_fs(36))
      secondary_fs = _road_fs(_card_fs(30))
      self._draw_text(self._fit_text(s["nav_primary"], self._font_medium, primary_fs, max_txt_w),
                      x + int(round(140 * t)), nav_y + 96, primary_fs, WHITE_SOFT)
      self._draw_text(self._fit_text(s["nav_secondary"], self._font_medium, secondary_fs, max_txt_w),
                      x + int(round(140 * t)), nav_y + 160, secondary_fs, WHITE_DIM)
      rl.draw_rectangle_rounded(rl.Rectangle(x + 22, nav_y + 226, w - 44, 12), 0.5, 4, GREY)
      rl.draw_rectangle_rounded(rl.Rectangle(x + 22, nav_y + 226, (w - 44) * max(0.05, min(1.0, s["nav_progress"])), 12), 0.5, 4, CYAN)
      # Arrival card
      eta_y = nav_y + nav_h + 12
      eta_h = 128
      self._pill(x, eta_y, w, eta_h, CARD_BG_SOLID, CARD_LINE)
      self._draw_text(f"{s['nav_eta']} 到达", x + 24, eta_y + 10, _card_fs(50), WHITE, self._font_bold)
      self._draw_text(self._fit_text(s["nav_remaining"], self._font_medium, _card_fs(32), w - 48),
                      x + 24, eta_y + 74, _card_fs(32), WHITE_SOFT)
    else:
      card_h = 190
      self._pill(x, nav_y, w, card_h, CARD_BG, CARD_LINE)
      self._draw_text("当前道路", x + 24, nav_y + 10, _card_fs(32), WHITE_DIM)
      sign_w = 180 if s["map_limit_valid"] else 0
      road_txt = s["road_name"] or "暂无道路信息"
      road_fs = _road_fs(_card_fs(46))
      road_txt = self._fit_text(road_txt, self._font_semi, road_fs, w - 48 - sign_w)
      self._draw_text(road_txt, x + 24, nav_y + 62, road_fs, WHITE, self._font_semi)
      if s["map_limit_valid"]:
        self._draw_speed_sign(x + w - int(round(86 * t)), nav_y + 98, int(round(62 * t)),
                              int(round(s["map_limit"])))

  def _draw_qr(self, cx: float, cy: float, box: int) -> None:
    """Draw a scannable QR code for this device's navd web UI (dynamic IP)."""
    now = time.monotonic()
    last = getattr(self, "_qr_ts", 0.0)
    if getattr(self, "_qr_rows", None) is None or now - last >= QR_REFRESH_INTERVAL:
      url = _qr_url()
      if url and url != getattr(self, "_qr_url", None):
        try:
          self._qr_rows = _qr_matrix(url)
          self._qr_url = url
        except Exception as e:
          cloudlog.debug(f"new HUD QR generation failed: {e}")
      self._qr_ts = now
    rows = getattr(self, "_qr_rows", None)
    if not rows:
      return
    n = len(rows)
    module = box / float(n)
    left = cx - box / 2.0
    top = cy - box / 2.0
    rl.draw_rectangle_rounded(rl.Rectangle(left - 8, top - 8, box + 16, box + 16),
                              0.08, 8, WHITE)
    dark = rl.Color(10, 10, 10, 255)
    for j, row in enumerate(rows):
      for i, ch in enumerate(row):
        if ch == "1":
          rl.draw_rectangle(int(round(left + i * module)), int(round(top + j * module)),
                            int(math.ceil(module)), int(math.ceil(module)), dark)

  def _draw_speed_sign(self, cx: float, cy: float, radius: int, value: int) -> None:
    rl.draw_circle(int(cx), int(cy), float(radius + 8), RED)
    rl.draw_circle(int(cx), int(cy), float(radius), WHITE)
    self._draw_text(str(value), cx, cy - radius * 0.58, int(radius * 1.15), rl.Color(20, 20, 20, 255),
                    self._font_bold, "center")

  def _draw_speed_cluster(self, rect: rl.Rectangle) -> None:
    s = self._state
    x = rect.x + 60
    bottom = rect.y + rect.height - _px(40)
    speed_text = str(int(round(s["speed"])))
    speed_color = WHITE
    now = time.monotonic()
    if now - self._brake_ts > 1.0:
      self._brake_ts = now
      try:
        self._show_brake_status = self._params.get_bool("ShowBrakeStatus", False)
      except Exception:
        self._show_brake_status = False
    if self._show_brake_status:
      try:
        cs = ui_state.sm["carState"]
        if float(getattr(cs, "brake", 0.0)) > 0.05 or bool(getattr(cs, "brakePressed", False)):
          speed_color = rl.Color(255, 60, 60, 255)
      except Exception:
        pass
    self._draw_text(speed_text, x, bottom - _px(420), _fs(200), speed_color, self._font_bold)

    pill_x = x + _px(290)
    pill_y = bottom - _px(360)
    if s["gear"]:
      gw, gh = _px(120), _px(66)
      self._pill(pill_x, pill_y, gw, gh, CARD_BG_SOLID, None, 0.25)
      self._draw_text(s["gear"], pill_x + gw / 2, _pill_text_top(pill_y, gh, _fs(40)),
                      _fs(40), WHITE, self._font_semi, "center")
    unit = "公里/小时" if ui_state.is_metric else "mph"
    self._draw_text(unit, pill_x + _px(140), pill_y + 12, _fs(42), WHITE_SOFT)
    self._draw_qr(x + _px(250), bottom - _px(500), 152)

    # Only the filled speed ticks are drawn; the 36 grey ticks live in the static cache
    bar_y = bottom - _px(238)
    tick_x = rect.x + _px(60)
    filled = int(min(1.0, s["speed"] / (140.0 if ui_state.is_metric else 90.0)) * 36)
    for i in range(filled):
      rl.draw_rectangle(int(tick_x + i * _px(14)), int(bar_y), _px(8), _px(22), CYAN)

    # Steering angle needle over the cached arc
    cx, cy = rect.x + rect.width * 0.5 - 180, rect.y + rect.height - 120
    rad = math.radians(max(-50, min(50, s["steer_deg"])) - 90)
    rl.draw_line_ex(
      rl.Vector2(cx + 280 * STEERING_ARC_SCALE * math.cos(rad), cy + 280 * STEERING_ARC_SCALE * math.sin(rad)),
      rl.Vector2(cx + 332 * STEERING_ARC_SCALE * math.cos(rad), cy + 332 * STEERING_ARC_SCALE * math.sin(rad)),
      8 * STEERING_ARC_SCALE, CYAN)

    # Bottom status bar (laid out left-to-right from measured widths so the
    # enlarged text never overflows or collides with fixed offsets).
    t = CARD_TEXT_SCALE
    bar_x = rect.x + _px(42)
    bar_y2 = bottom - _px(110)
    bar_h = _px(86)
    cx = bar_x + 30 * t
    items = []

    def add_text(txt: str, size: int, color, font, gap_after: float = 34) -> None:
      nonlocal cx
      items.append((txt, cx, size, color, font))
      cx += self._measure(txt, font, size) + gap_after * t

    set_txt = str(int(round(s["set_speed"]))) if s["cruise_set"] else CRUISE_DISABLED_CHAR
    add_text("设定 " + set_txt, _card_fs(52), WHITE, self._font_semi)
    add_text("|", _card_fs(46), GREY, self._font_medium)
    add_text("车距", _card_fs(46), WHITE_SOFT, self._font_medium, 20)
    slot_w = 26 * t
    bars_x = cx
    cx += 4 * slot_w + 12 * t
    personality = getattr(ui_state.personality, "value", 1)
    gap = 3 if isinstance(personality, int) and personality > 1 else 2
    add_text(str(gap), _card_fs(48), WHITE, self._font_semi)
    add_text("|", _card_fs(46), GREY, self._font_medium)
    angle = s["steer_deg"]
    side = "左" if angle < 0 else "右"
    add_text(f"实角 {side} {abs(angle):.1f}°", _card_fs(46), WHITE_SOFT, self._font_medium, 0)
    if s["left_blindspot"] or s["right_blindspot"]:
      cx += 30 * t
      alert = "盲区 左" if s["left_blindspot"] else "盲区 右"
      add_text(alert, _card_fs(42), RED, self._font_semi, 0)
    bar_w = cx + 30 * t - bar_x
    self._pill(bar_x, bar_y2, bar_w, bar_h, CARD_BG, None, 0.18)
    for txt, tx, size, color, font in items:
      self._draw_text(txt, tx, _pill_text_top(bar_y2, bar_h, size), size, color, font)
    for i in range(4):
      rl.draw_rectangle_rounded(
        rl.Rectangle(bars_x + i * slot_w, bar_y2 + (bar_h - 50) / 2.0, 19, 50),
        0.2, 3, CYAN if i < gap else GREY)

  def _draw_lead_card(self, rect: rl.Rectangle) -> None:
    s = self._state
    if not s["lead_status"] or s["lead_d"] <= 0 or s["lead_d"] > 150:
      return
    w, h = 560, 360
    x = rect.x + rect.width - _px(42) - w
    y = rect.y + rect.height - 30 - h
    accent = CYAN if s["lead_radar"] else YELLOW
    self._pill(x, y, w, h, CARD_BG, accent)
    # Car silhouette + radar waves
    cx = x + 100
    cy = y + 122
    rl.draw_rectangle_rounded(rl.Rectangle(cx - 58, cy - 38, 116, 76), 0.24, 10, WHITE_SOFT)
    rl.draw_rectangle_rounded(rl.Rectangle(cx - 38, cy - 58, 76, 28), 0.3, 8, WHITE_SOFT)
    rl.draw_rectangle(int(cx - 44), int(cy + 8), 88, 9, rl.Color(220, 60, 60, 230))
    for r in (54, 70, 86):
      rl.draw_circle_lines(int(cx), int(cy + 22), float(r), accent)
    if s["lead_radar"]:
      self._pill(x + w - 132, y + 18, 116, 50, CARD_BG_SOLID, CYAN, 0.3)
      self._draw_text("雷达", x + w - 74, _pill_text_top(y + 18, 50, _card_fs(30)),
                      _card_fs(30), CYAN, self._font_semi, "center")

    dist = s["lead_d"]
    dist_txt = f"{dist:.0f}米" if ui_state.is_metric else f"{dist * KM_TO_MILE:.0f}英尺"
    dist_txt = self._fit_text(dist_txt, self._font_bold, _card_fs(96), w - 220)
    self._draw_text(dist_txt, x + 200, y + 62, _card_fs(96), WHITE, self._font_bold)
    if s.get("v_ego", 0) > 1.0:
      ttc_txt = f"时距 {dist / s['v_ego']:.1f} 秒"
    else:
      ttc_txt = "时距 --"
    self._draw_text(ttc_txt, x + 200, y + 190, _card_fs(40), WHITE_SOFT)
    self._draw_text(f"前车速度 {int(round(s['lead_v']))}", x + 22, y + 292, _card_fs(38), WHITE_DIM)
    self._draw_text(f"相对 {int(round(s['lead_rel']))}", x + 320, y + 292, _card_fs(38), WHITE_DIM)
