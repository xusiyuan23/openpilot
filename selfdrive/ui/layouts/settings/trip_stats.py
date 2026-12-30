"""Trip statistics panel for the BluePilot raylib UI.

bp-4.0's cereal CarState has no odometer or fuel-consumption field.  Two data
sources feed the statistics:

* ``TripTracker`` integrates ``carState.vEgo`` at 1 Hz while the UI is running
  (the "current trip" card, persisted in Params).
* ``TripHistory`` scans ``/data/media/0/realdata`` in a low-priority background
  thread and derives historical route totals (distance, driving time, engaged
  distance/time) from the qlogs, cached on disk so subsequent UI starts are
  instant and only new segments are parsed.
"""

from __future__ import annotations

import json
import os
import threading
import time

import pyray as rl

from openpilot.common.params import Params, UnknownKeyName
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget, DialogResult
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog
from openpilot.selfdrive.ui.layouts.settings.statistics import (
  CARD_MARGIN,
  StatCard,
)
from openpilot.bluepilot.ui.lib.i18n import tr

SAMPLE_INTERVAL = 1.0
PERSIST_INTERVAL = 10.0
MOVING_THRESHOLD_KPH = 0.5
BUTTON_HEIGHT = 130
BUTTON_MARGIN = 30

REALDATA_DIR = os.environ.get("BP_REALDATA_DIR", "/data/media/0/realdata")
HISTORY_CACHE_PATH = os.environ.get(
  "BP_TRIP_HISTORY_CACHE",
  os.path.join(os.environ.get("BP_DATA_DIR", "/data"), "bp_trip_history.json"),
)
SCAN_INTERVAL = 15.0
ACTIVE_SEGMENT_AGE = 45.0
WEEK_SECONDS = 7 * 86400
MIN_SEGMENT_DISTANCE_KM = 0.01  # ignore segments shorter than 10 m

TOTAL_KEYS = {
  "distance": "BPTripTotalDistanceKm",
  "drive_time": "BPTripTotalDriveTimeS",
  "engaged_distance": "BPTripTotalEngagedDistanceKm",
  "engaged_time": "BPTripTotalEngagedTimeS",
}
CURRENT_KEYS = {
  "distance": "BPTripCurrentDistanceKm",
  "drive_time": "BPTripCurrentDriveTimeS",
  "engaged_distance": "BPTripCurrentEngagedDistanceKm",
  "engaged_time": "BPTripCurrentEngagedTimeS",
  "max_speed": "BPTripCurrentMaxSpeedKph",
}


def _fmt_duration(seconds: float) -> str:
  s = max(0, int(seconds))
  h, rem = divmod(s, 3600)
  m, sec = divmod(rem, 60)
  if h:
    return f"{h}{tr('h')} {m}{tr('m')}"
  if m:
    return f"{m}{tr('m')} {sec}{tr('s')}"
  return f"{s}{tr('s')}"


def _fmt_distance(km: float) -> str:
  return f"{km:.1f} {tr('km')}"


def _fmt_hours(seconds: float) -> str:
  return f"{max(0.0, seconds) / 3600.0:.1f} {tr('h')}"


def _read_float(params, key: str) -> float:
  try:
    value = params.get(key, encoding="utf-8")
    return max(0.0, float(value or 0.0))
  except (UnknownKeyName, ValueError, TypeError):
    return 0.0


def _read_str(params, key: str, default: str = "") -> str:
  try:
    value = params.get(key, encoding="utf-8")
  except Exception:
    return default
  if isinstance(value, bytes):
    value = value.decode("utf-8", "replace")
  return str(value) if value is not None else default


def _parse_segment_log(path: str) -> dict | None:
  """Integrate vEgo from one qlog/rlog segment (trapezoidal rule)."""
  try:
    from openpilot.tools.lib.logreader import LogReader
  except ImportError:
    try:
      from tools.lib.logreader import LogReader
    except ImportError:
      return None

  dist_m = 0.0
  engaged_m = 0.0
  engaged_s = 0.0
  t_first: float | None = None
  t_last: float | None = None
  last_t: float | None = None
  last_v = 0.0
  engaged = False
  seen_selfdrive_state = False

  try:
    for msg in LogReader(path):
      which = msg.which()
      t = float(msg.logMonoTime) / 1e9
      if which == "carState":
        v = float(msg.carState.vEgo)
        if last_t is not None and 0.0 < t - last_t < 30.0:
          dt = t - last_t
          d = (v + last_v) * 0.5 * dt
          dist_m += d
          if engaged:
            engaged_m += d
            engaged_s += dt
        if t_first is None:
          t_first = t
        t_last = t
        last_t = t
        last_v = v
      elif which == "selfdriveState":
        try:
          engaged = bool(msg.selfdriveState.enabled)
        except Exception:
          try:
            engaged = bool(msg.selfdriveState.active)
          except Exception:
            engaged = False
        seen_selfdrive_state = True
      elif which == "controlsState" and not seen_selfdrive_state:
        try:
          engaged = bool(msg.controlsState.active)
        except Exception:
          pass
  except Exception:
    return None

  if t_first is None or t_last is None:
    return None
  duration = max(0.0, t_last - t_first)
  return {
    "distance_km": dist_m / 1000.0,
    "drive_time_s": duration,
    "engaged_distance_km": engaged_m / 1000.0,
    "engaged_time_s": engaged_s,
  }


class TripHistory:
  """Incremental realdata scanner + cached route totals."""

  def __init__(self, on_update=None):
    self._on_update = on_update
    self._lock = threading.RLock()
    self._segments: dict[str, dict] = {}
    self._dirty = False
    self._stop = threading.Event()
    self._thread: threading.Thread | None = None
    self.totals: dict = self._empty_totals()
    self._load_cache()
    self._recompute()
    if os.path.isdir(REALDATA_DIR):
      self._thread = threading.Thread(target=self._run, name="TripHistory", daemon=True)
      self._thread.start()

  @staticmethod
  def _empty_totals() -> dict:
    return {
      "routes": 0,
      "distance_km": 0.0,
      "drive_time_s": 0.0,
      "engaged_distance_km": 0.0,
      "engaged_time_s": 0.0,
      "week": {
        "routes": 0,
        "distance_km": 0.0,
        "drive_time_s": 0.0,
        "engaged_distance_km": 0.0,
        "engaged_time_s": 0.0,
      },
    }

  def _load_cache(self) -> None:
    try:
      with open(HISTORY_CACHE_PATH, encoding="utf-8") as f:
        data = json.load(f)
      segments = data.get("segments") if isinstance(data, dict) else None
      if isinstance(segments, dict):
        for name, info in segments.items():
          if isinstance(info, dict) and "mtime" in info and "route" in info:
            self._segments[str(name)] = info
    except (OSError, ValueError, TypeError):
      self._segments = {}

  def _save_cache(self) -> None:
    try:
      directory = os.path.dirname(HISTORY_CACHE_PATH)
      if directory:
        os.makedirs(directory, exist_ok=True)
      tmp = HISTORY_CACHE_PATH + ".tmp"
      with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "segments": self._segments}, f, separators=(",", ":"))
      os.replace(tmp, HISTORY_CACHE_PATH)
    except (OSError, TypeError, ValueError):
      pass

  def _run(self) -> None:
    while not self._stop.is_set():
      try:
        self._scan_once()
      except Exception:
        pass
      self._stop.wait(SCAN_INTERVAL)

  def _scan_once(self) -> None:
    try:
      entries = list(os.scandir(REALDATA_DIR))
    except OSError:
      return
    now = time.time()
    parsed_since_save = 0
    changed = False
    for entry in sorted(entries, key=lambda e: e.name):
      if self._stop.is_set():
        break
      if not entry.is_dir():
        continue
      name = entry.name
      if "boot" in name or "crash" in name:
        continue
      try:
        mtime = entry.stat().st_mtime
      except OSError:
        continue
      cached = self._segments.get(name)
      if cached is not None and abs(float(cached.get("mtime", 0.0)) - mtime) < 1e-3:
        continue
      if now - mtime < ACTIVE_SEGMENT_AGE:
        # Segment may still be recording; pick it up on a later pass.
        continue
      log_path = self._find_log(entry.path)
      if log_path is None:
        continue
      summary = _parse_segment_log(log_path)
      if summary is None:
        continue
      if summary["distance_km"] < MIN_SEGMENT_DISTANCE_KM:
        summary["distance_km"] = 0.0
        summary["engaged_distance_km"] = 0.0
      route = "--".join(name.split("--")[:2])
      record = {
        "mtime": mtime,
        "route": route,
        "distance_km": round(summary["distance_km"], 4),
        "drive_time_s": round(summary["drive_time_s"], 1),
        "engaged_distance_km": round(summary["engaged_distance_km"], 4),
        "engaged_time_s": round(summary["engaged_time_s"], 1),
        "end_ts": mtime,
      }
      with self._lock:
        self._segments[name] = record
      changed = True
      parsed_since_save += 1
      # Yield between segments so the scan stays low priority on comma 3.
      time.sleep(0.01)
      if parsed_since_save >= 10:
        parsed_since_save = 0
        self._commit()
    if changed:
      self._commit()

  @staticmethod
  def _find_log(segment_path: str) -> str | None:
    try:
      names = os.listdir(segment_path)
    except OSError:
      return None
    for prefix in ("qlog.zst", "qlog.bz2", "qlog"):
      for name in names:
        if name == prefix or name.startswith(prefix + "."):
          return os.path.join(segment_path, name)
    return None

  def _commit(self) -> None:
    with self._lock:
      self._save_cache()
    self._recompute()

  def _recompute(self) -> None:
    with self._lock:
      items = list(self._segments.values())
    routes: dict[str, dict] = {}
    for info in items:
      distance = float(info.get("distance_km", 0.0) or 0.0)
      if distance <= 0.0:
        continue
      route_id = str(info.get("route", ""))
      route = routes.get(route_id)
      if route is None:
        route = routes[route_id] = {
          "distance_km": 0.0,
          "drive_time_s": 0.0,
          "engaged_distance_km": 0.0,
          "engaged_time_s": 0.0,
          "end_ts": 0.0,
        }
      route["distance_km"] += distance
      route["drive_time_s"] += float(info.get("drive_time_s", 0.0) or 0.0)
      route["engaged_distance_km"] += float(info.get("engaged_distance_km", 0.0) or 0.0)
      route["engaged_time_s"] += float(info.get("engaged_time_s", 0.0) or 0.0)
      route["end_ts"] = max(route["end_ts"], float(info.get("end_ts", 0.0) or 0.0))

    totals = self._empty_totals()
    cutoff = time.time() - WEEK_SECONDS
    for route in routes.values():
      totals["routes"] += 1
      totals["distance_km"] += route["distance_km"]
      totals["drive_time_s"] += route["drive_time_s"]
      totals["engaged_distance_km"] += route["engaged_distance_km"]
      totals["engaged_time_s"] += route["engaged_time_s"]
      if route["end_ts"] >= cutoff:
        week = totals["week"]
        week["routes"] += 1
        week["distance_km"] += route["distance_km"]
        week["drive_time_s"] += route["drive_time_s"]
        week["engaged_distance_km"] += route["engaged_distance_km"]
        week["engaged_time_s"] += route["engaged_time_s"]
    self.totals = totals
    if self._on_update is not None:
      self._on_update(totals)

  def stop(self) -> None:
    self._stop.set()


class TripTracker:
  """1 Hz vehicle-speed integrator feeding the trip statistics cards."""

  def __init__(self):
    self._params = Params()
    self._last_sample = 0.0
    self._last_persist = 0.0
    self.trip_distance_km = _read_float(self._params, CURRENT_KEYS["distance"])
    self.trip_drive_time_s = _read_float(self._params, CURRENT_KEYS["drive_time"])
    self.trip_engaged_distance_km = _read_float(self._params, CURRENT_KEYS["engaged_distance"])
    self.trip_engaged_time_s = _read_float(self._params, CURRENT_KEYS["engaged_time"])
    self.max_speed_kph = _read_float(self._params, CURRENT_KEYS["max_speed"])
    self.fuel_level: float | None = None
    self.total_distance_km = _read_float(self._params, TOTAL_KEYS["distance"])
    self.total_drive_time_s = _read_float(self._params, TOTAL_KEYS["drive_time"])
    self.total_engaged_distance_km = _read_float(self._params, TOTAL_KEYS["engaged_distance"])
    self.total_engaged_time_s = _read_float(self._params, TOTAL_KEYS["engaged_time"])
    self.total_routes = 0
    self.week_routes = 0
    self.week_distance_km = 0.0
    self.week_drive_time_s = 0.0
    self.week_engaged_distance_km = 0.0
    self.week_engaged_time_s = 0.0
    self.history_ready = False
    self.has_data = False
    self.history = TripHistory(self._apply_history)

  def _apply_history(self, totals: dict) -> None:
    self.total_routes = int(totals.get("routes", 0))
    self.total_distance_km = float(totals.get("distance_km", 0.0))
    self.total_drive_time_s = float(totals.get("drive_time_s", 0.0))
    self.total_engaged_distance_km = float(totals.get("engaged_distance_km", 0.0))
    self.total_engaged_time_s = float(totals.get("engaged_time_s", 0.0))
    week = totals.get("week", {}) or {}
    self.week_routes = int(week.get("routes", 0))
    self.week_distance_km = float(week.get("distance_km", 0.0))
    self.week_drive_time_s = float(week.get("drive_time_s", 0.0))
    self.week_engaged_distance_km = float(week.get("engaged_distance_km", 0.0))
    self.week_engaged_time_s = float(week.get("engaged_time_s", 0.0))
    self.history_ready = True
    self._persist_totals()

  def reset_trip(self) -> None:
    self.trip_distance_km = 0.0
    self.trip_drive_time_s = 0.0
    self.trip_engaged_distance_km = 0.0
    self.trip_engaged_time_s = 0.0
    self.max_speed_kph = 0.0
    self._persist()

  def _put_param(self, key: str, value: str) -> None:
    try:
      self._params.put(key, value)
    except UnknownKeyName:
      self._params.register_key(key, 0x02)  # PERSISTENT
      try:
        self._params.put(key, value)
      except Exception:
        pass
    except Exception:
      pass

  def _persist_totals(self) -> None:
    for key, value in (
      (TOTAL_KEYS["distance"], self.total_distance_km),
      (TOTAL_KEYS["drive_time"], self.total_drive_time_s),
      (TOTAL_KEYS["engaged_distance"], self.total_engaged_distance_km),
      (TOTAL_KEYS["engaged_time"], self.total_engaged_time_s),
    ):
      self._put_param(key, f"{value:.3f}")

  def _persist(self) -> None:
    self._persist_totals()
    for key, value in (
      (CURRENT_KEYS["distance"], self.trip_distance_km),
      (CURRENT_KEYS["drive_time"], self.trip_drive_time_s),
      (CURRENT_KEYS["engaged_distance"], self.trip_engaged_distance_km),
      (CURRENT_KEYS["engaged_time"], self.trip_engaged_time_s),
      (CURRENT_KEYS["max_speed"], self.max_speed_kph),
    ):
      self._put_param(key, f"{value:.3f}")

  def update(self) -> None:
    now = time.monotonic()
    if self._last_sample == 0.0:
      # Seed the clock on the first call; otherwise dt stays 0 forever.
      self._last_sample = now
      return
    dt = now - self._last_sample
    if dt < SAMPLE_INTERVAL:
      return
    self._last_sample = now
    dt = min(dt, 5.0)  # ignore long UI suspensions / sleep

    try:
      from openpilot.selfdrive.ui.ui_state import UIState, UIStatus

      ui_state = UIState()
      sm = ui_state.sm
      if not sm.alive["carState"] or not ui_state.started:
        return
      cs = sm["carState"]
      speed_kph = max(0.0, float(cs.vEgo) * 3.6)
      self.has_data = True
      if cs.fuelGauge >= 0:
        self.fuel_level = float(cs.fuelGauge)
    except Exception:
      return

    if speed_kph < MOVING_THRESHOLD_KPH:
      return

    dist = speed_kph * dt / 3600.0
    engaged = False
    try:
      engaged = ui_state.status == UIStatus.ENGAGED
    except Exception:
      pass

    self.trip_distance_km += dist
    self.trip_drive_time_s += dt
    self.max_speed_kph = max(self.max_speed_kph, speed_kph)
    if engaged:
      self.trip_engaged_distance_km += dist
      self.trip_engaged_time_s += dt

    if now - self._last_persist >= PERSIST_INTERVAL:
      self._last_persist = now
      self._persist()


trip_tracker = TripTracker()


def current_trip_rows() -> list[tuple[str, str]]:
  avg = (trip_tracker.trip_distance_km / (trip_tracker.trip_drive_time_s / 3600.0)
         if trip_tracker.trip_drive_time_s > 0 else 0.0)
  ratio = (100.0 * trip_tracker.trip_engaged_distance_km / trip_tracker.trip_distance_km
           if trip_tracker.trip_distance_km > 0 else 0.0)
  rows = [
    (tr("Trip Duration"), _fmt_duration(trip_tracker.trip_drive_time_s)),
    (tr("Trip Distance"), _fmt_distance(trip_tracker.trip_distance_km)),
    (tr("Average Speed"), f"{avg:.1f} km/h"),
    (tr("Max Speed"), f"{trip_tracker.max_speed_kph:.1f} km/h"),
    (tr("Engaged Distance"), _fmt_distance(trip_tracker.trip_engaged_distance_km)),
    (tr("Engaged Ratio"), f"{ratio:.0f}%"),
  ]
  if trip_tracker.fuel_level is not None:
    rows.append((tr("Fuel Level"), f"{trip_tracker.fuel_level * 100:.0f}%"))
  return rows


def total_stats_rows() -> list[tuple[str, str]]:
  ratio = (100.0 * trip_tracker.total_engaged_distance_km / trip_tracker.total_distance_km
           if trip_tracker.total_distance_km > 0 else 0.0)
  rows = [
    (tr("Total Distance"), _fmt_distance(trip_tracker.total_distance_km)),
    (tr("Total Drive Time"), _fmt_duration(trip_tracker.total_drive_time_s)),
    (tr("Total Engaged Distance"), _fmt_distance(trip_tracker.total_engaged_distance_km)),
    (tr("Total Engaged Time"), _fmt_duration(trip_tracker.total_engaged_time_s)),
    (tr("Engaged Ratio"), f"{ratio:.0f}%"),
  ]
  if trip_tracker.total_routes:
    rows.insert(0, (tr("Drives"), str(trip_tracker.total_routes)))
  return rows


def all_time_rows() -> list[tuple[str, str]]:
  return [
    (tr("Drives"), str(trip_tracker.total_routes)),
    (tr("Distance"), _fmt_distance(trip_tracker.total_distance_km)),
    (tr("Hours"), _fmt_hours(trip_tracker.total_drive_time_s)),
  ]


def past_week_rows() -> list[tuple[str, str]]:
  return [
    (tr("Drives"), str(trip_tracker.week_routes)),
    (tr("Distance"), _fmt_distance(trip_tracker.week_distance_km)),
    (tr("Hours"), _fmt_hours(trip_tracker.week_drive_time_s)),
  ]


class ResetTripButton(Widget):
  """Reset action shown below the trip cards (with confirmation)."""

  def __init__(self):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, 0, BUTTON_HEIGHT + BUTTON_MARGIN))

  def set_parent_rect(self, parent_rect: rl.Rectangle) -> None:
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width

  def _render(self, _):
    btn_rect = rl.Rectangle(self._rect.x + CARD_MARGIN, self._rect.y,
                            self._rect.width - 2 * CARD_MARGIN, BUTTON_HEIGHT)
    if gui_button(btn_rect, tr("Reset Current Trip"), button_style=ButtonStyle.NORMAL):
      gui_app.set_modal_overlay(
        lambda rect: confirm_dialog(
          tr("Reset this trip? Total statistics will be kept."),
          tr("Confirm"), tr("Cancel"),
        ),
        callback=lambda result: trip_tracker.reset_trip() if result == DialogResult.CONFIRM else None,
      )
    return None


class TripLayout(Widget):
  """Displays ALL TIME / PAST WEEK drive stats, current trip and totals."""

  def __init__(self):
    super().__init__()
    self._cards = [
      StatCard(tr("ALL TIME"), all_time_rows()),
      StatCard(tr("PAST WEEK"), past_week_rows()),
      StatCard(tr("Current Trip"), current_trip_rows()),
      StatCard(tr("Total Statistics"), total_stats_rows()),
    ]
    self._scroller = Scroller(self._cards + [ResetTripButton()], spacing=24)
    self._last_refresh = 0.0

  def _render(self, rect: rl.Rectangle):
    now = time.monotonic()
    if now - self._last_refresh >= SAMPLE_INTERVAL:
      self._cards[0].update_rows(all_time_rows())
      self._cards[1].update_rows(past_week_rows())
      self._cards[2].update_rows(current_trip_rows())
      self._cards[3].update_rows(total_stats_rows())
      self._last_refresh = now
    self._scroller.render(rl.Rectangle(rect.x + CARD_MARGIN, rect.y,
                                       rect.width - 2 * CARD_MARGIN, rect.height))
