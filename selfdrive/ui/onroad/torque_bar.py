"""bp-7.1 BluePilot torque bar, adapted to bp-4.0 messages.

Draws the wide curved torque arc at the bottom centre of the onroad view:
white/grey background arc, accent/white fill growing from the centre toward
the steering direction, turning yellow/orange near the lateral limit.

bp-4.0 does not publish ``carOutput`` or ``vehicleParameters`` to the UI, so
the angle-state torque estimate uses ``controlsState.curvature`` /
``desiredCurvature`` and ``carParams.maxLateralAccel`` (both available), and
the fallback uses ``carControl.actuators.torque``.
"""

import math
import pyray as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import DEFAULT_FPS, gui_app

TORQUE_ANGLE_SPAN = 12.7  # degrees, bp-7.1
ARC_SCALE = 3.0           # bp-7.1 TICI torque bar scale
DEFAULT_MAX_LAT_ACCEL = 3.0


def _blend(c0: rl.Color, c1: rl.Color, t: float) -> rl.Color:
  t = max(0.0, min(1.0, t))
  return rl.Color(
    int(c0.r + (c1.r - c0.r) * t),
    int(c0.g + (c1.g - c0.g) * t),
    int(c0.b + (c1.b - c0.b) * t),
    int(c0.a + (c1.a - c0.a) * t),
  )


class TorqueBar:
  def __init__(self):
    dt = 1.0 / max(1, DEFAULT_FPS)
    self._torque_filter = FirstOrderFilter(0.0, 0.2, dt)
    self._alpha_filter = FirstOrderFilter(0.0, 0.15, dt)
    self._enabled = True
    self._param_ts = 0.0

  def _refresh_param(self) -> None:
    import time
    now = time.monotonic()
    if now - self._param_ts < 1.0:
      return
    self._param_ts = now
    try:
      from openpilot.common.params import Params
      self._enabled = Params().get_bool("ShowTorqueBar", True)
    except Exception:
      self._enabled = True

  def update(self) -> None:
    self._refresh_param()
    torque = 0.0
    try:
      sm = ui_state.sm
      cs = sm["controlsState"]
      cc = sm["carControl"]
      car_state = sm["carState"]
      v_ego = max(0.0, float(car_state.vEgo))
      if cs.lateralControlState.which() == "angleState":
        if cc.latActive:
          actual = float(cs.curvature) * v_ego * v_ego
          desired = float(cs.desiredCurvature) * v_ego * v_ego
          max_lat = float(getattr(sm["carParams"], "maxLateralAccel", 0.0)) or DEFAULT_MAX_LAT_ACCEL
          torque = (actual + (desired - actual)) / max_lat
          torque = max(-1.0, min(1.0, torque))
      else:
        torque = -float(cc.actuators.torque)
    except Exception:
      torque = 0.0
    self._torque_filter.update(torque)
    self._alpha_filter.update(1.0 if ui_state.status != UIStatus.DISENGAGED else 0.0)

  def render(self, rect: rl.Rectangle) -> None:
    if not self._enabled:
      return
    alpha = self._alpha_filter.x
    if alpha < 0.02:
      return
    torque = self._torque_filter.x
    abs_t = abs(torque)
    t = max(0.0, min(1.0, (abs_t - 0.5) * 2.0))
    offset = (22.0 + t * 4.0) * ARC_SCALE
    thickness = (14.0 + t * 14.0) * ARC_SCALE

    cx = rect.x + rect.width / 2.0 + 8.0
    cy = rect.y + rect.height + 1200.0 * ARC_SCALE - offset
    radius = 1200.0 * ARC_SCALE
    span = TORQUE_ANGLE_SPAN * alpha
    a0 = -90.0
    segs = 48

    def arc_points(start: float, end: float):
      if abs(end - start) < 0.05:
        return []
      return [
        (cx + radius * math.cos(math.radians(start + (end - start) * i / segs)),
         cy + radius * math.sin(math.radians(start + (end - start) * i / segs)))
        for i in range(segs + 1)
      ]

    bg_alpha = int(255 * (0.25 + t * 0.25) * alpha)
    bg_color = rl.Color(255, 255, 255, bg_alpha)
    bg_pts = arc_points(a0 - span / 2.0, a0 + span / 2.0)
    for (x0, y0), (x1, y1) in zip(bg_pts, bg_pts[1:]):
      rl.draw_line_ex(rl.Vector2(x0, y0), rl.Vector2(x1, y1), thickness, bg_color)

    fill_pts = arc_points(a0, a0 + span / 2.0 * torque)
    high = max(0.0, min(1.0, (abs_t - 0.75) * 4.0))
    base = rl.Color(255, 255, 255, int(255 * 0.9 * alpha))
    start_color = _blend(base, rl.Color(255, 200, 0, int(255 * alpha)), high)
    end_color = _blend(base, rl.Color(255, 115, 0, int(255 * alpha)), high)
    for i, ((x0, y0), (x1, y1)) in enumerate(zip(fill_pts, fill_pts[1:])):
      col = _blend(start_color, end_color, i / max(1, len(fill_pts) - 1))
      rl.draw_line_ex(rl.Vector2(x0, y0), rl.Vector2(x1, y1), thickness, col)

    if abs_t < 0.5:
      dot_y = rect.y + rect.height - offset - thickness / 2.0
      rl.draw_circle(int(cx), int(dot_y), 15.0 * ARC_SCALE / 3.0,
                     rl.Color(182, 182, 182, int(255 * 0.9 * alpha)))
