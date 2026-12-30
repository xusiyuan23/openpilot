"""On-road screen overlays ported from bp-7.1 sunnypilot/bp features.

Kept in one self-contained module so both HUD skins (new / classic) get the
same extras and every draw is guarded: a missing message or param only hides
that one overlay and never interrupts the camera render loop.

Features:
  * Turn signal screen indicators (ShowTurnSignals)
  * Blindspot screen-edge glow (ShowBlindspotOverlay)
  * Confidence ball from modelV2.meta.disengagePredictions (BPShowConfidenceBall)
  * Standstill timer (StandstillTimer + carState.standstill)
  * Steering arc for the classic HUD (BPShowSteeringArc)
  * Lead-depart hint (approx. of bp-7.1 e2eAlerts; uses radarState leadOne)
  * Upcoming speed limit hint (approx. of Speed Limit Assist preActive, using
    liveMapDataSP.speedLimitAhead / speedLimitAheadDistance)
"""

from __future__ import annotations

import math
import time

import pyray as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import DEFAULT_FPS, FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.text_render import no_text_scale
from openpilot.bluepilot.ui.lib.ui_debug_logger import bp_ui_log

SLOW_INTERVAL = 1.0
# Pills/timers follow the same 30% HUD font bump as the classic HUD.
OVERLAY_SCALE = 1.69
# New-HUD popup pills get another +20% text/box bump (all cards except the
# top-left vehicle info block). Classic HUD keeps the existing 1.69x sizing.
NEW_HUD_TEXT_BOOST = 1.2
# bp-7.1 confidence ball geometry (tici): 100px ball in a 105px left strip.
BALL_RADIUS = 50
BALL_MARGIN = 5
BALL_WIDTH = BALL_RADIUS * 2 + BALL_MARGIN
BALL_BORDER_MARGIN = 15


def _sz(value: float) -> int:
  return int(round(value * OVERLAY_SCALE))


def _hud_px(value: float) -> float:
  try:
    from openpilot.selfdrive.ui.onroad.hud_renderer import _px
    return _px(value)
  except Exception:
    return value * OVERLAY_SCALE


def _pill_text_top(y: float, h: float, size: int) -> float:
  # Matches the original paddings (10/58, 12/64, 11/56) at scale 1.0.
  return y + (h - size) * 0.42

# Defaults are the safe fallbacks when a param is missing/unknown.
DEFAULT_OPTS = {
  "ShowTurnSignals": True,
  "ShowBlindspotOverlay": True,
  "BPShowConfidenceBall": True,
  "BPShowSteeringArc": False,
  "StandstillTimer": False,
  "ShowStopIndicatorOverlay": True,
}


def _num(value, default: float = 0.0) -> float:
  return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _bool(value) -> bool:
  return bool(value) if isinstance(value, bool) else False


def _fmt_mmss(seconds: float) -> str:
  total = max(0, int(seconds))
  minutes, secs = divmod(total, 60)
  return f"{minutes:02d}:{secs:02d}"


class RoadOverlays:
  def __init__(self):
    self._params = None
    self._opts = dict(DEFAULT_OPTS)
    self._opt_ts = 0.0
    self._last_t = time.monotonic()
    self._font_bold = gui_app.font(FontWeight.BOLD)
    self._font_semi = gui_app.font(FontWeight.SEMI_BOLD)
    dt = 1.0 / max(1, DEFAULT_FPS)
    self._left_turn = FirstOrderFilter(0.0, 0.3, dt)
    self._right_turn = FirstOrderFilter(0.0, 0.3, dt)
    self._left_edge = FirstOrderFilter(0.0, 0.15, dt)
    self._right_edge = FirstOrderFilter(0.0, 0.15, dt)
    self._confidence = FirstOrderFilter(-0.5, 0.5, dt)
    self._accent = rl.Color(96, 208, 236, 255)
    self._standstill_since: float | None = None
    self._lead_depart_until = 0.0
    self._lead_depart_armed = False
    self._state = {}
    self._new_hud = True

  # ---------------------------------------------------------------- options
  def _refresh_options(self, now: float) -> None:
    if now - self._opt_ts < SLOW_INTERVAL:
      return
    self._opt_ts = now
    if self._params is None:
      try:
        from openpilot.common.params import Params
        self._params = Params()
      except Exception:
        self._params = False
    params = self._params or None
    if params is None:
      return
    for key, default in DEFAULT_OPTS.items():
      try:
        raw = params.get(key)
        if raw is None:
          self._opts[key] = default
        elif isinstance(raw, bytes):
          self._opts[key] = raw not in (b"0", b"false", b"")
        else:
          self._opts[key] = bool(raw)
      except Exception:
        pass
    try:
      from openpilot.bluepilot.ui.lib.theme_pack import get_active_pack
      pack = get_active_pack()
      if pack is not None:
        accent = pack.rl_colors().get("Accent")
        if accent is not None:
          self._accent = accent
    except Exception:
      pass

  # ---------------------------------------------------------------- helpers
  def _state_from_sm(self, sm) -> dict:
    st = self._state
    try:
      cs = sm["carState"] if sm.valid["carState"] else None
    except Exception:
      cs = None
    st["left_blinker"] = _bool(getattr(cs, "leftBlinker", False)) if cs is not None else False
    st["right_blinker"] = _bool(getattr(cs, "rightBlinker", False)) if cs is not None else False
    st["left_blindspot"] = _bool(getattr(cs, "leftBlindspot", False)) if cs is not None else False
    st["right_blindspot"] = _bool(getattr(cs, "rightBlindspot", False)) if cs is not None else False
    st["v_ego"] = _num(getattr(cs, "vEgo", 0.0)) if cs is not None else 0.0
    standstill = _bool(getattr(cs, "standstill", False)) if cs is not None else False
    # Only trust the explicit standstill flag / very low speed when carState exists.
    st["standstill"] = bool(cs is not None and (standstill or st["v_ego"] < 0.1))
    st["steer_deg"] = _num(getattr(cs, "steeringAngleDeg", 0.0)) if cs is not None else 0.0

    try:
      bsm = bool(getattr(sm["carParams"], "enableBsm", False))
    except Exception:
      bsm = False
    st["bsm"] = bsm

    lead_status = False
    lead_d = 0.0
    lead_v = 0.0
    try:
      rs = sm["radarState"] if sm.valid["radarState"] else None
      if rs is not None:
        lead = rs.leadOne
        lead_status = _bool(getattr(lead, "status", False))
        lead_d = _num(getattr(lead, "dRel", 0.0))
        lead_v = _num(getattr(lead, "vLead", 0.0))
    except Exception:
      pass
    st["lead_status"] = lead_status
    st["lead_d"] = lead_d
    st["lead_v"] = lead_v

    # bp-7.1 ConfidenceBall formula: (1 - max(brakeDisengageProbs)) *
    # (1 - max(steerOverrideProbs)), both capped at 1 when no prediction exists.
    brake_p = 1.0
    steer_p = 1.0
    have_prob = False
    try:
      model = sm["modelV2"]
      dp = getattr(getattr(model, "meta", None), "disengagePredictions", None)
      for name in ("brakeDisengageProbs", "steerOverrideProbs"):
        arr = getattr(dp, name, None)
        if arr:
          try:
            m = max(float(x) for x in arr)
          except Exception:
            continue
          have_prob = True
          if name == "brakeDisengageProbs":
            brake_p = m
          else:
            steer_p = m
    except Exception:
      pass
    st["confidence_prob"] = max(0.0, min(1.0, (1.0 - brake_p) * (1.0 - steer_p))) if have_prob else 0.0

    limit_ahead = 0.0
    limit_ahead_valid = False
    try:
      m = sm["liveMapDataSP"]
      valid = _bool(getattr(m, "speedLimitAheadValid", False))
      dist = _num(getattr(m, "speedLimitAheadDistance", 0.0))
      raw_limit = _num(getattr(m, "speedLimitAhead", 0.0))
      if valid and raw_limit > 0 and 0 < dist <= 200.0:
        limit_ahead_valid = True
        limit_ahead = raw_limit * (3.6 if ui_state.is_metric else 2.236936)
        st["limit_ahead_dist"] = dist
    except Exception:
      pass
    st["limit_ahead_valid"] = limit_ahead_valid
    st["limit_ahead"] = limit_ahead
    return st

  # ------------------------------------------------------------ edge glow
  def render_edges(self, rect: rl.Rectangle, dt: float) -> None:
    try:
      if not self._opts["ShowBlindspotOverlay"]:
        return
      st = self._state
      show = st.get("bsm", False)
      left = 1.0 if (show and st.get("left_blindspot", False)) else 0.0
      right = 1.0 if (show and st.get("right_blindspot", False)) else 0.0
      la = self._left_edge.update(left)
      ra = self._right_edge.update(right)
      if la <= 0.02 and ra <= 0.02:
        return
      pulse = 0.75 + 0.25 * (0.5 + 0.5 * math.sin(time.monotonic() * 8.0))
      edge_w = max(180.0, min(320.0, rect.width * 0.14))
      y = int(rect.y)
      h = int(rect.height)
      if la > 0.02:
        c0 = rl.Color(235, 40, 40, int(170 * min(1.0, la) * pulse))
        c1 = rl.Color(235, 40, 40, 0)
        rl.draw_rectangle_gradient_h(int(rect.x), y, int(edge_w), h, c0, c1)
      if ra > 0.02:
        c0 = rl.Color(235, 40, 40, int(170 * min(1.0, ra) * pulse))
        c1 = rl.Color(235, 40, 40, 0)
        rl.draw_rectangle_gradient_h(int(rect.x + rect.width - edge_w), y, int(edge_w), h, c1, c0)
    except Exception as e:
      cloudlog.debug(f"Overlay edges skipped: {e}")

  # --------------------------------------------------------------- widgets
  def ball_offset(self) -> float:
    """Horizontal offset reserved for the left confidence-ball strip."""
    scale = BALL_WIDTH / 105.0
    return float(BALL_WIDTH + BALL_BORDER_MARGIN) * scale if self._opts["BPShowConfidenceBall"] else 0.0

  def render(self, rect: rl.Rectangle, new_hud: bool = True, ball_rect: rl.Rectangle | None = None) -> None:
    now = time.monotonic()
    dt = min(0.25, max(0.0, now - self._last_t))
    self._last_t = now
    self._new_hud = bool(new_hud)
    self._refresh_options(now)
    sm = ui_state.sm
    st = self._state_from_sm(sm)

    # Filters keep running every frame (even when disabled) so fades stay smooth.
    lt = self._left_turn.update(1.0 if st["left_blinker"] else 0.0)
    rt = self._right_turn.update(1.0 if st["right_blinker"] else 0.0)
    # bp-7.1: filter settles to -0.5 (ball parked at bottom) when disengaged.
    conf_val = self._confidence.update(
      -0.5 if ui_state.status == UIStatus.DISENGAGED else st["confidence_prob"]
    )
    self._state["confidence_filter"] = conf_val

    try:
      self._update_standstill(st, dt)
      self._update_lead_depart(st, now)
    except Exception:
      pass

    bp_ui_log.state("TurnSignals", "left", bool(st["left_blinker"]))
    bp_ui_log.state("TurnSignals", "right", bool(st["right_blinker"]))
    bp_ui_log.state("BlindspotOverlay", "left", bool(st["left_blindspot"]))
    bp_ui_log.state("BlindspotOverlay", "right", bool(st["right_blindspot"]))
    bp_ui_log.state("Standstill", "standstill", bool(st["standstill"]))

    with no_text_scale():
      for fn in (lambda: self._draw_turn_signals(rect, lt, rt),
                 lambda: self._draw_confidence_ball(ball_rect if ball_rect is not None else rect, conf_val),
                 lambda: self._draw_standstill(rect),
                 lambda: self._draw_lead_depart(rect, now),
                 lambda: self._draw_limit_ahead(rect),
                 lambda: self._draw_steering_arc(rect, new_hud)):
        try:
          fn()
        except Exception as e:
          cloudlog.debug(f"Overlay draw skipped: {e}")

  def _update_standstill(self, st: dict, dt: float) -> None:
    if not self._opts["StandstillTimer"]:
      self._standstill_since = None
      return
    if st["standstill"] and ui_state.started:
      if self._standstill_since is None:
        self._standstill_since = time.monotonic()
      st["standstill_seconds"] = time.monotonic() - self._standstill_since
    else:
      self._standstill_since = None
      st["standstill_seconds"] = None

  def _update_lead_depart(self, st: dict, now: float) -> None:
    if not self._opts["ShowStopIndicatorOverlay"]:
      self._lead_depart_armed = False
      return
    ready = (st["lead_status"] and st["lead_d"] < 20.0 and st["lead_v"] > 0.8 and st["v_ego"] < 0.6)
    if ready and self._lead_depart_armed and now > self._lead_depart_until - 1.2:
      self._lead_depart_until = now + 2.5
      self._lead_depart_armed = False
      bp_ui_log.event("LeadDepart", "lead started moving")
    if not ready and st["v_ego"] < 0.3 and st["lead_d"] < 20.0:
      self._lead_depart_armed = True

  # --------------------------------------------------------------- drawing
  def _draw_turn_signals(self, rect: rl.Rectangle, left: float, right: float) -> None:
    if not self._opts["ShowTurnSignals"]:
      return
    if left <= 0.03 and right <= 0.03:
      return
    blink_phase = (time.monotonic() % 1.1) < 0.62
    blink = 1.0 if blink_phase else 0.25
    both = left > 0.5 and right > 0.5
    base_color = (255, 190, 60) if both else (80, 255, 140)
    scale = max(0.5, rect.height / 1020.0)
    cy = rect.y + 190.0 * scale
    size = 150.0 * scale
    lx = rect.x + rect.width / 2.0 - (80.0 + 150.0) * scale
    rx = rect.x + rect.width / 2.0 + (80.0 + 150.0) * scale

    def arrow(cx: float, direction: int, alpha: float):
      a = int(235 * min(1.0, alpha) * blink)
      if a <= 4:
        return
      col = rl.Color(base_color[0], base_color[1], base_color[2], a)
      # Thick chevron: two strokes meeting at the tip with a rounded joint.
      tip = (cx + direction * size * 0.32, cy)
      top = (cx - direction * size * 0.34, cy - size * 0.42)
      bottom = (cx - direction * size * 0.34, cy + size * 0.42)
      thickness = max(6.0, size * 0.24)
      rl.draw_line_ex(rl.Vector2(*top), rl.Vector2(*tip), thickness, col)
      rl.draw_line_ex(rl.Vector2(*bottom), rl.Vector2(*tip), thickness, col)
      rl.draw_circle(int(tip[0]), int(tip[1]), thickness / 2.0, col)

    if left > 0.03:
      arrow(lx, -1, left)
    if right > 0.03:
      arrow(rx, 1, right)

  def _draw_confidence_ball(self, rect: rl.Rectangle, conf: float) -> None:
    """bp-7.1 ConfidenceBallTiciBP: 100px gradient ball in a left-hand strip."""
    if not self._opts["BPShowConfidenceBall"]:
      return
    scale = max(0.5, rect.height / 1020.0)
    radius = BALL_RADIUS * scale
    margin = BALL_MARGIN * scale
    strip_w = BALL_WIDTH * scale
    border_margin = BALL_BORDER_MARGIN * scale
    x = rect.x + border_margin
    cx = x + radius + margin * 0.5

    # Dark gradient backdrop for contrast against the live camera feed.
    rl.draw_rectangle_gradient_h(
      int(rect.x), int(rect.y), int(strip_w + border_margin), int(rect.height),
      rl.Color(20, 20, 20, 120), rl.Color(20, 20, 20, 0),
    )

    # Map filter [-0.5, 1.0] -> [bottom, top] (bp-7.1 ConfidenceBallBP).
    normalized = max(0.0, min(1.0, (conf + 0.5) / 1.5))
    cy = rect.y + rect.height - radius - normalized * (rect.height - 2.0 * radius)

    status = ui_state.status
    if status == UIStatus.ENGAGED:
      if conf > 0.5:
        top, bottom = rl.Color(0, 255, 204, 255), rl.Color(0, 255, 38, 255)
      elif conf > 0.2:
        top, bottom = rl.Color(255, 200, 0, 255), rl.Color(255, 115, 0, 255)
      else:
        top, bottom = rl.Color(255, 0, 21, 255), rl.Color(255, 0, 89, 255)
    elif status == UIStatus.OVERRIDE:
      top, bottom = rl.Color(255, 255, 255, 255), rl.Color(82, 82, 82, 255)
    else:
      top, bottom = rl.Color(50, 50, 50, 255), rl.Color(13, 13, 13, 255)

    ir = int(round(radius))
    # Smooth vertical gradient clipped to the circle (thin horizontal strips).
    for dy in range(-ir, ir + 1, 2):
      t = (dy + ir) / max(1.0, 2.0 * ir)
      col = rl.Color(
        int(top.r + (bottom.r - top.r) * t),
        int(top.g + (bottom.g - top.g) * t),
        int(top.b + (bottom.b - top.b) * t),
        255,
      )
      half = math.sqrt(max(0.0, float(ir * ir - dy * dy)))
      rl.draw_rectangle(int(cx - half), int(cy + dy), int(2.0 * half) + 1, 2, col)
    rl.draw_circle_lines(int(cx), int(cy), radius + 2.0, rl.Color(255, 255, 255, 55))
    bp_ui_log.state("ConfidenceBall", "conf", round(conf, 2))

  def _pill(self, x: float, y: float, w: float, h: float, bg: rl.Color, border: rl.Color | None = None) -> None:
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 0.32, 16, bg)
    if border is not None:
      rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x, y, w, h), 0.32, 16, 3, border)

  def _centered_text(self, text: str, cx: float, cy: float, size: int, color: rl.Color) -> None:
    font = self._font_bold
    try:
      from openpilot.bluepilot.ui.lib.i18n import font_for_text, needs_dynamic_font
      if needs_dynamic_font(text):
        font = font_for_text(text, size) or font
    except Exception:
      pass
    w = measure_text_cached(font, text, size).x
    rl.draw_text_ex(font, text, rl.Vector2(cx - w / 2.0, cy), size, 0, color)

  def _classic_left_column_x(self, rect: rl.Rectangle) -> float:
    try:
      from openpilot.selfdrive.ui.onroad.hud_renderer import classic_max_box_rect
      return classic_max_box_rect(rect).x
    except Exception:
      return rect.x + _hud_px(60)

  def _classic_left_column_y(self, rect: rl.Rectangle) -> float:
    """Top of the timer stack under the classic HUD MAX box."""
    try:
      from openpilot.selfdrive.ui.onroad.hud_renderer import classic_max_box_rect
      box = classic_max_box_rect(rect)
      box_bottom = box.y + box.height
    except Exception:
      box_bottom = rect.y + _hud_px(45 + 265)
    return box_bottom + _hud_px(20)

  def _nsz(self, value: float) -> int:
    base = _sz(value)
    return int(round(base * NEW_HUD_TEXT_BOOST)) if self._new_hud else base

  def _new_hud_stack_y(self, rect: rl.Rectangle, slot: int) -> float:
    """Vertical slots for the top-centre pills on the new HUD (no overlap)."""
    gap = float(_sz(12))
    y = rect.y + rect.height * 0.125
    if slot <= 0:
      return y
    y += float(int(round(_sz(58) * NEW_HUD_TEXT_BOOST))) + gap
    if slot == 1:
      return y
    return y + float(int(round(_sz(64) * NEW_HUD_TEXT_BOOST))) + gap

  def _new_hud_pill_x(self, rect: rl.Rectangle, w: float) -> float:
    """Center new-HUD popup pills, clamped left of the top-right card stack."""
    x = rect.x + rect.width / 2.0 - w / 2.0
    max_right = rect.x + rect.width - 830.0
    if x + w > max_right:
      x = max(rect.x + 520.0, max_right - w)
    return x

  def _draw_standstill(self, rect: rl.Rectangle) -> None:
    secs = self._state.get("standstill_seconds")
    if secs is None or secs < 1.0:
      return
    size = self._nsz(36)
    w, h = float(self._nsz(172)), float(self._nsz(58))
    if self._new_hud:
      # New HUD has nothing at the top centre: stack above the speed cluster.
      x = self._new_hud_pill_x(rect, w)
      y = self._new_hud_stack_y(rect, 0)
    else:
      # Classic HUD: the centre is the big current-speed number (and the road
      # name above it), so park the timer under the MAX box on the left.
      x = self._classic_left_column_x(rect)
      y = self._classic_left_column_y(rect)
    self._pill(x, y, w, h, rl.Color(20, 30, 42, 210), self._accent)
    self._centered_text(_fmt_mmss(secs), x + w / 2.0, _pill_text_top(y, h, size), size, rl.Color(255, 255, 255, 245))

  def _draw_lead_depart(self, rect: rl.Rectangle, now: float) -> None:
    if now >= self._lead_depart_until:
      return
    label = "前车起步"
    size = self._nsz(36)
    w, h = float(self._nsz(240)), float(self._nsz(64))
    if self._new_hud:
      x = self._new_hud_pill_x(rect, w)
      y = self._new_hud_stack_y(rect, 1)
    else:
      # Classic HUD: bottom centre, well below the speed number/unit.
      x = rect.x + rect.width / 2.0 - w / 2.0
      y = rect.y + rect.height - _hud_px(170)
    self._pill(x, y, w, h, rl.Color(20, 80, 50, 225), rl.Color(80, 255, 140, 235))
    self._centered_text(label, x + w / 2.0, _pill_text_top(y, h, size), size, rl.Color(255, 255, 255, 245))

  def _draw_limit_ahead(self, rect: rl.Rectangle) -> None:
    if not self._state.get("limit_ahead_valid"):
      return
    limit = self._state.get("limit_ahead", 0.0)
    dist = self._state.get("limit_ahead_dist", 0.0)
    v_ego = self._state.get("v_ego", 0.0)
    speeding = (v_ego * (3.6 if ui_state.is_metric else 2.236936)) > (limit + 3.0)
    unit = "km/h" if ui_state.is_metric else "mph"
    label = f"前方限速 {int(round(limit))} {unit} · {int(round(dist))}m"
    size = self._nsz(30)
    font = self._font_semi
    try:
      from openpilot.bluepilot.ui.lib.i18n import font_for_text, needs_dynamic_font
      if needs_dynamic_font(label):
        font = font_for_text(label, size) or font
    except Exception:
      pass
    tw = measure_text_cached(font, label, size).x
    pad = float(self._nsz(24))
    w = tw + pad * 2.0
    h = float(self._nsz(56))
    if self._new_hud:
      x = self._new_hud_pill_x(rect, w)
      y = self._new_hud_stack_y(rect, 2)
    else:
      # Classic HUD: second row of the left column, under the standstill pill.
      x = self._classic_left_column_x(rect)
      y = self._classic_left_column_y(rect) + float(_sz(58)) + float(_sz(12))
    bg = rl.Color(120, 32, 32, 220) if speeding else rl.Color(70, 52, 12, 220)
    border = rl.Color(255, 90, 90, 235) if speeding else rl.Color(255, 210, 80, 235)
    self._pill(x, y, w, h, bg, border)
    rl.draw_text_ex(font, label, rl.Vector2(x + pad, _pill_text_top(y, h, size)), size, 0, rl.Color(255, 255, 255, 245))

  def _draw_steering_arc(self, rect: rl.Rectangle, new_hud: bool) -> None:
    if not self._opts["BPShowSteeringArc"] or new_hud:
      return
    # Classic HUD steering arc: +20% larger than bp-4.0 so the angle needle is
    # legible on the comma 3 screen (radius 150 -> 180).
    arc_scale = 1.2
    cx = rect.x + rect.width * 0.5
    cy = rect.y + rect.height - 70.0
    radius = 150.0 * arc_scale
    for deg in range(-50, 51, 5):
      rad = math.radians(deg - 90.0)
      major = deg % 15 == 0
      r0 = radius - (26.0 if major else 14.0) * arc_scale
      x0, y0 = cx + r0 * math.cos(rad), cy + r0 * math.sin(rad)
      x1, y1 = cx + radius * math.cos(rad), cy + radius * math.sin(rad)
      col = rl.Color(self._accent.r, self._accent.g, self._accent.b, 220 if major else 120)
      rl.draw_line_ex(rl.Vector2(x0, y0), rl.Vector2(x1, y1), (4 if major else 2) * arc_scale, col)
    steer = max(-50.0, min(50.0, self._state.get("steer_deg", 0.0)))
    rad = math.radians(steer - 90.0)
    rl.draw_line_ex(
      rl.Vector2(cx + (radius - 60.0 * arc_scale) * math.cos(rad), cy + (radius - 60.0 * arc_scale) * math.sin(rad)),
      rl.Vector2(cx + (radius + 10.0 * arc_scale) * math.cos(rad), cy + (radius + 10.0 * arc_scale) * math.sin(rad)),
      7 * arc_scale, self._accent,
    )
