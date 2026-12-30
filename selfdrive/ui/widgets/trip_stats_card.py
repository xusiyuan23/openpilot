import time

import pyray as rl

from openpilot.selfdrive.ui.layouts.settings.trip_stats import trip_tracker
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

GRADIENT_START_COLOR = rl.Color(79, 70, 229, 255)
GRADIENT_END_COLOR = rl.Color(59, 130, 246, 255)
CARD_CORNER_RADIUS = 0.08
TITLE_FONT_SIZE = 38
SECTION_FONT_SIZE = 28
CAPTION_FONT_SIZE = 26
VALUE_FONT_SIZE = 56
PADDING_X = 50
REFRESH_INTERVAL = 0.5
TITLE_ALPHA = 220
SECTION_ALPHA = 200
CAPTION_ALPHA = 190


def _fmt_distance(km: float) -> str:
  if km >= 100:
    value = f"{km:.0f}"
  elif km >= 10:
    value = f"{km:.1f}"
  else:
    value = f"{km:.2f}"
  return f"{value} {tr('km')}"


def _fmt_duration(seconds: float) -> str:
  s = max(0.0, seconds)
  if s >= 3600:
    return f"{s / 3600:.1f} {tr('h')}"
  return f"{s / 60:.1f} {tr('min')}"


class TripStatsCard(Widget):
  """Home-screen trip statistics card matching the gradient style cards."""

  def __init__(self):
    super().__init__()
    self._title_font = gui_app.font(FontWeight.MEDIUM)
    self._value_font = gui_app.font(FontWeight.BOLD)
    self._text_font = gui_app.font(FontWeight.NORMAL)

    self._title = tr("Trip")
    self._sections = (tr("This trip"), tr("Total"))
    self._captions = (tr("Distance"), tr("Duration"), tr("Engaged"))
    self._rows: tuple[tuple[str, str, str], tuple[str, str, str]] = (("", "", ""), ("", "", ""))
    self._last_refresh = 0.0
    self._refresh(force=True)

  def _refresh(self, force: bool = False) -> None:
    now = time.monotonic()
    if not force and now - self._last_refresh < REFRESH_INTERVAL:
      return
    self._last_refresh = now
    self._rows = (
      (
        _fmt_distance(trip_tracker.trip_distance_km),
        _fmt_duration(trip_tracker.trip_drive_time_s),
        _fmt_distance(trip_tracker.trip_engaged_distance_km),
      ),
      (
        _fmt_distance(trip_tracker.total_distance_km),
        _fmt_duration(trip_tracker.total_drive_time_s),
        _fmt_distance(trip_tracker.total_engaged_distance_km),
      ),
    )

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
    section_height = body_height / 2
    col_width = width / 3
    for section_idx, rows in enumerate(self._rows):
      section_y = body_top + section_idx * section_height
      rl.draw_text_ex(self._text_font, self._sections[section_idx],
                      rl.Vector2(int(x), int(section_y)), SECTION_FONT_SIZE, 0,
                      rl.Color(255, 255, 255, SECTION_ALPHA))
      for i, value in enumerate(rows):
        col_x = x + i * col_width
        rl.draw_text_ex(self._text_font, self._captions[i],
                        rl.Vector2(int(col_x), int(section_y + 42)), CAPTION_FONT_SIZE, 0,
                        rl.Color(255, 255, 255, CAPTION_ALPHA))
        rl.draw_text_ex(self._value_font, value,
                        rl.Vector2(int(col_x), int(section_y + 72)), VALUE_FONT_SIZE, 0, rl.WHITE)
