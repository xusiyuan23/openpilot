import time
import pyray as rl
from collections.abc import Callable

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

REFRESH_INTERVAL = 0.5


class StyleCard(Widget):
  """Home screen card showing the current driving/acceleration style.

  Tapping the card cycles through the available options and writes the
  corresponding Params key.
  """

  def __init__(self, title: str, param_key: str, options: tuple[tuple[str, int], ...],
               subtitle_fn: Callable[[], str],
               start_color: rl.Color, end_color: rl.Color,
               text_color: rl.Color = rl.WHITE):
    super().__init__()
    self.params = Params()
    self.title = title
    self.param_key = param_key
    self.options = options
    self.subtitle_fn = subtitle_fn
    self.start_color = start_color
    self.end_color = end_color
    self.text_color = text_color

    self._value = self._read_param()
    self._last_refresh = 0.0

    self._title_font = gui_app.font(FontWeight.MEDIUM)
    self._value_font = gui_app.font(FontWeight.BOLD)
    self._subtitle_font = gui_app.font(FontWeight.NORMAL)

    self._title_text = tr(self.title)
    self._value_text = self._value_label()
    self._subtitle_text = self.subtitle_fn()
    tr_, tg_, tb_ = int(self.text_color[0]), int(self.text_color[1]), int(self.text_color[2])
    self._title_color = rl.Color(tr_, tg_, tb_, 220)
    self._subtitle_color = rl.Color(tr_, tg_, tb_, 235)

  def _valid_values(self) -> list[int]:
    return [value for _, value in self.options]

  def _read_param(self) -> int:
    try:
      raw = self.params.get(self.param_key, encoding="utf-8")
      if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
      value = 1 if raw in (None, "") else int(raw)
    except (TypeError, ValueError):
      value = 1
    valid = self._valid_values()
    if value in valid:
      return value
    return 1 if 1 in valid else valid[0]

  def _value_label(self) -> str:
    for label, value in self.options:
      if value == self._value:
        return tr(label)
    return tr(self.options[0][0])

  def _update_state(self):
    now = time.time()
    if now - self._last_refresh >= REFRESH_INTERVAL:
      self._last_refresh = now
      new_value = self._read_param()
      if new_value != self._value:
        self._value = new_value
        self._value_text = self._value_label()
      # Cache the subtitle so Params are not read on every rendered frame.
      self._subtitle_text = self.subtitle_fn()

  def _handle_mouse_release(self, mouse_pos) -> bool:
    valid = self._valid_values()
    idx = valid.index(self._value) if self._value in valid else 0
    new_value = valid[(idx + 1) % len(valid)]
    self._value = new_value
    self._value_text = self._value_label()
    self.params.put(self.param_key, str(new_value))
    return True

  def _render(self, rect: rl.Rectangle):
    radius = 0.08
    rl.draw_rectangle_rounded(rect, radius, 20, rl.Color(255, 255, 255, 255))
    rl.begin_scissor_mode(int(rect.x), int(rect.y), int(rect.width), int(rect.height))
    rl.draw_rectangle_gradient_h(int(rect.x), int(rect.y), int(rect.width), int(rect.height),
                                 self.start_color, self.end_color)
    rl.end_scissor_mode()

    left = rect.x + 50
    rl.draw_text_ex(self._title_font, self._title_text, rl.Vector2(int(left), int(rect.y + 28)), 38, 0,
                    self._title_color)

    value_y = rect.y + rect.height / 2 - 44
    rl.draw_text_ex(self._value_font, self._value_text, rl.Vector2(int(left), int(value_y)), 76, 0, self.text_color)

    subtitle = self._subtitle_text
    if subtitle:
      subtitle_y = rect.y + rect.height - 72
      max_width = rect.width - 100
      size = 32
      size_measured = measure_text_cached(self._subtitle_font, subtitle, size).x
      if size_measured > max_width and max_width > 0:
        size = max(20, int(size * max_width / size_measured))
      rl.draw_text_ex(self._subtitle_font, subtitle, rl.Vector2(int(left), int(subtitle_y)), size, 0,
                      self._subtitle_color)
