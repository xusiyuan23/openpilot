"""bp-7.1 BluePilot hybrid battery / power-flow and G-force onroad gauges.

Both are opt-in via settings that already exist in the BluePilot panel:
  * FordPrefHybridBatteryOverlay / FordPrefHybridDriveOverlay
  * ShowGForceMeter

Hybrid data comes from ``carStateBP`` (published by card.py for Ford platforms
with HEV_CLUSTER_DATA / HEV_BATTERY_DATA flags). When the message is absent or
``dataAvailable`` is false, the gauge is simply hidden.
"""

import math
import time

import pyray as rl

from openpilot.common.params import Params
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.text_render import no_text_scale


class BPGauges:
  def __init__(self):
    self._params = Params()
    self._ts = 0.0
    self._opts = {
      "FordPrefHybridBatteryOverlay": False,
      "FordPrefHybridDriveOverlay": False,
      "ShowGForceMeter": False,
    }
    self._font = gui_app.font(FontWeight.SEMI_BOLD)
    self._g_long = 0.0
    self._g_lat = 0.0

  def _refresh(self) -> None:
    now = time.monotonic()
    if now - self._ts < 1.0:
      return
    self._ts = now
    for key in self._opts:
      try:
        self._opts[key] = bool(self._params.get_bool(key))
      except Exception:
        self._opts[key] = False

  def render(self, rect: rl.Rectangle, new_hud: bool = True) -> None:
    self._refresh()
    with no_text_scale():
      hybrid_top = self._draw_hybrid_gauge(rect)
      self._draw_gforce_meter(rect, hybrid_top)

  def _text(self, text: str, x: float, y: float, size: int, color: rl.Color) -> None:
    rl.draw_text_ex(self._font, text, rl.Vector2(x, y), size, 0, color)

  def _draw_hybrid_gauge(self, rect: rl.Rectangle) -> float | None:
    """Draw battery / power-flow card at the bottom-right; return its top y."""
    if not (self._opts["FordPrefHybridBatteryOverlay"] or self._opts["FordPrefHybridDriveOverlay"]):
      return None
    try:
      sm = ui_state.sm
      if not sm.valid.get("carStateBP", False):
        return None
      bp = sm["carStateBP"]
    except Exception:
      return None
    batt = getattr(bp, "hybridBattery", None)
    drive = getattr(bp, "hybridDrive", None)
    batt_ok = bool(self._opts["FordPrefHybridBatteryOverlay"] and getattr(batt, "dataAvailable", False))
    drive_ok = bool(self._opts["FordPrefHybridDriveOverlay"] and getattr(drive, "dataAvailable", False))
    if not (batt_ok or drive_ok):
      return None

    # Both HUD skins use the free bottom-right corner: away from the left
    # speed cluster / vehicle cards and to the right of the centre torque bar.
    w = 340.0
    rows = 2 if (batt_ok and drive_ok) else 1
    h = 78.0 + (rows - 1) * 96.0
    x = max(rect.x + 40.0, rect.x + rect.width - w - 40.0)
    y = rect.y + rect.height - 70.0 - h
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), 0.25, 12, rl.Color(15, 20, 26, 215))
    rl.draw_rectangle_rounded_lines_ex(rl.Rectangle(x, y, w, h), 0.25, 12, 2, rl.Color(90, 210, 175, 190))

    row = 0
    if batt_ok:
      soc = float(getattr(batt, "socActual", 0.0))
      lo = float(getattr(batt, "socMinPerc", 0.0))
      hi = float(getattr(batt, "socMaxPerc", 100.0))
      ry = y + 12.0 + row * 96.0
      self._text(f"电池 {soc:.0f}%  {float(getattr(batt, 'voltActual', 0.0)):.0f}V  {float(getattr(batt, 'ampsActual', 0.0)):.0f}A",
                 x + 16.0, ry, 28, rl.Color(220, 245, 235, 255))
      bar_y = ry + 42.0
      rl.draw_rectangle_rounded(rl.Rectangle(x + 16.0, bar_y, w - 32.0, 16.0), 0.4, 4, rl.Color(60, 70, 76, 220))
      frac = max(0.0, min(1.0, (soc - lo) / max(1.0, hi - lo)))
      fill = rl.Color(60, 225, 140, 240) if frac > 0.25 else rl.Color(255, 120, 60, 240)
      rl.draw_rectangle_rounded(rl.Rectangle(x + 16.0, bar_y, (w - 32.0) * frac, 16.0), 0.4, 4, fill)
      row += 1
    if drive_ok:
      ry = y + 12.0 + row * 96.0
      mode = str(getattr(drive, "powerFlowMode", "") or "")
      demand = float(getattr(drive, "throttleDemandPercent", 0.0))
      thresh = float(getattr(drive, "throttleThresholdPercent", 0.0))
      self._text(f"动力 {mode or 'HEV'}  {demand:.0f}% / {thresh:.0f}%",
                 x + 16.0, ry, 28, rl.Color(220, 245, 235, 255))
      bar_y = ry + 42.0
      rl.draw_rectangle_rounded(rl.Rectangle(x + 16.0, bar_y, w - 32.0, 16.0), 0.4, 4, rl.Color(60, 70, 76, 220))
      frac = max(0.0, min(1.0, demand / 100.0))
      rl.draw_rectangle_rounded(rl.Rectangle(x + 16.0, bar_y, (w - 32.0) * frac, 16.0), 0.4, 4,
                                rl.Color(255, 190, 60, 240))
    return y

  def _draw_gforce_meter(self, rect: rl.Rectangle, above_top: float | None = None) -> None:
    if not self._opts["ShowGForceMeter"]:
      return
    try:
      cs = ui_state.sm["carState"]
      self._g_long = float(cs.aEgo) / 9.81
      self._g_lat = float(cs.yawRate) * max(0.0, float(cs.vEgo)) / 9.81
    except Exception:
      return
    cx, cy, r = max(rect.x + 40.0, rect.x + rect.width - 380.0) + 68.0, rect.y + rect.height - 70.0 - 68.0, 60.0
    if above_top is not None:
      cy = min(cy, above_top - 16.0 - 68.0)
    rl.draw_circle(int(cx), int(cy), r, rl.Color(12, 16, 22, 190))
    rl.draw_circle_lines(int(cx), int(cy), r, rl.Color(160, 180, 190, 170))
    rl.draw_line_ex(rl.Vector2(cx - r + 8, cy), rl.Vector2(cx + r - 8, cy), 2, rl.Color(160, 180, 190, 110))
    rl.draw_line_ex(rl.Vector2(cx, cy - r + 8), rl.Vector2(cx, cy + r - 8), 2, rl.Color(160, 180, 190, 110))
    # Clamp marker to 1.5 G
    gx = max(-1.5, min(1.5, self._g_lat)) / 1.5 * (r - 10)
    gy = -max(-1.5, min(1.5, self._g_long)) / 1.5 * (r - 10)
    rl.draw_circle(int(cx + gx), int(cy + gy), 9, rl.Color(80, 225, 255, 245))
    self._text(f"G {self._g_lat:+.1f} / {self._g_long:+.1f}", cx - 75.0,
               cy - r - 34.0 if above_top is not None else cy + r + 8.0, 26,
               rl.Color(210, 225, 235, 230))
