import time

import pyray as rl

from openpilot.selfdrive.ui.layouts.settings.statistics import (
  _as_float_list,
  _cpu_usage_from_proc,
  _mem_usage_from_proc,
  _safe_device_state,
)
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

GRADIENT_START_COLOR = rl.Color(15, 118, 110, 255)
GRADIENT_END_COLOR = rl.Color(20, 184, 166, 255)
CARD_CORNER_RADIUS = 0.08
TITLE_FONT_SIZE = 38
CAPTION_FONT_SIZE = 28
VALUE_FONT_SIZE = 64
PADDING_X = 50
REFRESH_INTERVAL = 1.0
TITLE_ALPHA = 220
CAPTION_ALPHA = 200


def _uptime_text() -> str:
  try:
    seconds = int(float(open("/proc/uptime", encoding="ascii").readline().split()[0]))
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    return f"{h}{tr('h')} {m}{tr('min')}"
  except (OSError, ValueError, IndexError):
    return "N/A"


def _temp_from_sysfs() -> float | None:
  try:
    import glob
    temps = []
    for path in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
      try:
        value = int(open(path, encoding="ascii").read().strip())
        zone_type = open(path.replace("temp", "type"), encoding="ascii").read().strip().lower()
      except (OSError, ValueError):
        continue
      # Skip software limit/virtual sensors (e.g. lmh-dcvs) which report trip limits, not real temps.
      if value > 0 and not any(skip in zone_type for skip in ("lmh", "virt", "limit")):
        temps.append(value / 1000.0)
    if temps:
      return max(temps)
  except Exception:
    pass
  return None


def collect_home_system_metrics() -> list[tuple[str, str]]:
  ds = _safe_device_state()
  cpu = mem = temp = None
  if ds is not None:
    try:
      cores = _as_float_list(ds.cpuUsagePercent)
      if cores:
        cpu = sum(cores) / len(cores)
      mem = float(ds.memoryUsagePercent)
      temps = _as_float_list(getattr(ds, "maxTempC", 0.0)) + _as_float_list(getattr(ds, "cpuTempC", None))
      temps = [t for t in temps if t > 0]
      if temps:
        temp = max(temps)
    except Exception:
      pass
  if cpu is None:
    cpu = _cpu_usage_from_proc()
  if mem is None:
    mem = _mem_usage_from_proc()
  if temp is None:
    temp = _temp_from_sysfs()
  rows = [
    (tr("CPU"), f"{cpu:.0f}%"),
    (tr("Memory"), f"{mem:.0f}%"),
    (tr("Temp"), f"{temp:.0f} C" if temp is not None else "N/A"),
    (tr("Uptime"), _uptime_text()),
  ]
  return rows


class SystemStatsCard(Widget):
  """Home-screen system resource card matching the gradient style cards."""

  def __init__(self):
    super().__init__()
    self._title_font = gui_app.font(FontWeight.MEDIUM)
    self._value_font = gui_app.font(FontWeight.BOLD)
    self._text_font = gui_app.font(FontWeight.NORMAL)
    self._title = tr("System Resources")
    self._rows = [(tr("CPU"), "--"), (tr("Memory"), "--"), (tr("Temp"), "--"), (tr("Uptime"), "--")]
    self._last_refresh = 0.0

  def _refresh(self) -> None:
    now = time.monotonic()
    if now - self._last_refresh >= REFRESH_INTERVAL:
      self._last_refresh = now
      self._rows = collect_home_system_metrics()

  def _render(self, rect: rl.Rectangle):
    self._refresh()
    rl.draw_rectangle_rounded(rect, CARD_CORNER_RADIUS, 20, rl.Color(255, 255, 255, 255))
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), int(rect.height))
    rl.draw_rectangle_gradient_h(int(rect.x), int(rect.y), int(rect.width), int(rect.height),
                                 GRADIENT_START_COLOR, GRADIENT_END_COLOR)
    rl.end_scissor_mode()

    x = rect.x + PADDING_X
    width = rect.width - 2 * PADDING_X
    rl.draw_text_ex(self._title_font, self._title, rl.Vector2(int(x), int(rect.y + 28)),
                    TITLE_FONT_SIZE, 0, rl.Color(255, 255, 255, TITLE_ALPHA))

    body_top = rect.y + 88
    body_height = max(0.0, rect.height - 88 - 24)
    cell_height = body_height / 2
    col_width = width / 2
    for i, (caption, value) in enumerate(self._rows):
      col = i % 2
      row = i // 2
      cell_x = x + col * col_width
      cell_y = body_top + row * cell_height
      rl.draw_text_ex(self._text_font, caption, rl.Vector2(int(cell_x), int(cell_y + 28)),
                      CAPTION_FONT_SIZE, 0, rl.Color(255, 255, 255, CAPTION_ALPHA))
      rl.draw_text_ex(self._value_font, value, rl.Vector2(int(cell_x), int(cell_y + 62)),
                      VALUE_FONT_SIZE, 0, rl.WHITE)
