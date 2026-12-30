"""Navigation (AMap) speed-limit cap for the maximum cruise speed.

navd publishes the current step's speed limit (m/s) in navInstruction.speedLimit
and the AMap current road name in NavRoadName. card uses that limit as the
effective vCruise while online navigation is active; when the map has no limit
(or routing ends / the feature is disabled) the user's / PCM set speed is used
unchanged.
"""

from __future__ import annotations

import math

# Keep in sync with selfdrive/car/cruise.py (V_CRUISE_MIN/MAX/UNSET).
V_CRUISE_MIN_KPH = 8.0
V_CRUISE_MAX_KPH = 145.0
V_CRUISE_UNSET = 255.0
SPEED_LIMIT_MIN_KPH = 5.0
SPEED_LIMIT_MAX_KPH = 200.0
NAV_LIMIT_CONFIRM_S = 1.5


def parse_nav_speed_limit_ms(value) -> float:
  """Validate a speed limit in m/s; returns 0.0 when missing/invalid."""
  try:
    ms = float(value)
  except (TypeError, ValueError):
    return 0.0
  if not math.isfinite(ms):
    return 0.0
  kph = ms * 3.6
  if SPEED_LIMIT_MIN_KPH <= kph <= SPEED_LIMIT_MAX_KPH:
    return ms
  return 0.0


def clamp_cruise_kph(limit_kph: float) -> float:
  """Round and clamp a map limit into the set-speed range used by cruise.py."""
  return float(max(V_CRUISE_MIN_KPH, min(V_CRUISE_MAX_KPH, round(float(limit_kph)))))


def read_auto_speed_limit_enabled(params, default: bool = True) -> bool:
  """Read NavAutoSpeedLimitEnabled; missing/empty means default (enabled)."""
  try:
    raw = params.get("NavAutoSpeedLimitEnabled")
  except Exception:
    return default
  if raw is None:
    return default
  if isinstance(raw, bytes):
    try:
      raw = raw.decode("utf-8", "replace")
    except Exception:
      return default
  text = str(raw).strip().lower()
  if text == "":
    return default
  return text in ("1", "true", "yes", "on")


def effective_v_cruise_kph(base_kph: float, map_limit_kph: float, auto_enabled: bool,
                           op_long_enabled: bool) -> float:
  """Effective maximum set speed in km/h.

  * Only applies when the feature is enabled AND openpilot actually controls
    longitudinal actuation (stock PCM ACC cannot be changed from here, so we
    must not fake vCruise / the HUD setting on stock ACC).
  * A valid map limit replaces the base set speed (map is authoritative).
  * Without a map limit (0) the base set speed is returned unchanged.
  """
  base = float(base_kph)
  if not (auto_enabled and op_long_enabled):
    return base
  if not (V_CRUISE_MIN_KPH <= base < V_CRUISE_UNSET):
    return base
  try:
    limit = float(map_limit_kph)
  except (TypeError, ValueError):
    return base
  if not math.isfinite(limit) or limit <= 0.0:
    return base
  return clamp_cruise_kph(limit)


class NavSpeedLimitController:
  """Debounce map speed-limit changes so step boundaries don't flicker."""

  def __init__(self, confirm_s: float = NAV_LIMIT_CONFIRM_S):
    self.confirm_s = max(0.0, float(confirm_s))
    self.limit_kph = 0.0
    self._pending: float | None = None
    self._since = 0.0

  def reset(self) -> None:
    self.limit_kph = 0.0
    self._pending = None
    self._since = 0.0

  def update(self, raw_kph: float, now: float) -> float:
    try:
      raw = float(raw_kph)
    except (TypeError, ValueError):
      raw = 0.0
    if not math.isfinite(raw) or not (SPEED_LIMIT_MIN_KPH <= raw <= SPEED_LIMIT_MAX_KPH):
      raw = 0.0
    if abs(raw - self.limit_kph) <= 0.5:
      self._pending = None
      self._since = 0.0
      return self.limit_kph
    if self.confirm_s <= 0.0:
      self.limit_kph = raw
      self._pending = None
      self._since = 0.0
      return self.limit_kph
    if self._pending is None or abs(raw - self._pending) > 0.5:
      self._pending = raw
      self._since = float(now)
      return self.limit_kph
    if float(now) - self._since >= self.confirm_s:
      self.limit_kph = raw
      self._pending = None
      self._since = 0.0
    return self.limit_kph
