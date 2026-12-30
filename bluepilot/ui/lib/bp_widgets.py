"""raylib widgets and Params helpers for the BluePilot control panel."""

from __future__ import annotations

import pyray as rl
from collections.abc import Callable

from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.list_view import ItemAction, ListItem
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.bp_settings_spec import ControlSpec, encode_bool
from openpilot.bluepilot.ui.lib.i18n import tr

SLIDER_WIDTH = 420
STEPPER_BUTTON_WIDTH = 100
STEPPER_BUTTON_HEIGHT = 88
STEPPER_GAP = 14
STEPPER_BG_COLOR = rl.Color(57, 57, 57, 255)
STEPPER_ACTIVE_COLOR = rl.Color(51, 171, 76, 255)
STEPPER_DISABLED_COLOR = rl.Color(45, 45, 45, 255)
STEPPER_VALUE_COLOR = rl.Color(228, 228, 228, 255)
STEPPER_DISABLED_TEXT = rl.Color(140, 140, 140, 255)
HEADER_HEIGHT = 80
HEADER_COLOR = rl.Color(170, 170, 170, 255)
HEADER_LINE_COLOR = rl.Color(80, 80, 80, 255)


def read_raw(params, spec: ControlSpec, default: str = "") -> str:
  value = params.get(spec.param, encoding="utf-8")
  if isinstance(value, bytes):
    value = value.decode("utf-8", errors="replace")
  if value is None or value == "":
    return default
  return str(value)


def read_bool(params, spec: ControlSpec, default: bool = False) -> bool:
  raw = read_raw(params, spec, encode_bool(default))
  return raw == "1" or raw.lower() in ("true", "yes")


def read_float(params, spec: ControlSpec, default: float = 0.0) -> float:
  try:
    value = float(read_raw(params, spec, str(default)))
  except ValueError:
    value = default
  if spec.min_val is not None:
    value = max(spec.min_val, value)
  if spec.max_val is not None:
    value = min(spec.max_val, value)
  return value


def read_enum_index(params, spec: ControlSpec, default: str = "") -> int:
  raw = read_raw(params, spec, default)
  for i, (_, value) in enumerate(spec.options):
    if raw == value:
      return i
  return 0


def enum_label(params, spec: ControlSpec, default: str = "") -> str:
  idx = read_enum_index(params, spec, default)
  return tr(spec.options[idx][0]) if spec.options else tr("N/A")


def format_float(value: float, step: float = 0.01) -> str:
  decimals = 0
  s = f"{step:.4f}".rstrip("0").rstrip(".")
  if "." in s:
    decimals = len(s.split(".")[1])
  return f"{value:.{max(decimals, 1)}f}" if decimals else f"{value:.0f}"


class StepperAction(ItemAction):
  """Touch-friendly +/- stepper used for BluePilot float tuning parameters."""

  def __init__(self, value: float, min_val: float, max_val: float,
               callback: Callable[[float], None] | None = None,
               enabled: bool = True, width: int = SLIDER_WIDTH, step: float = 0.01,
               label_fn: Callable[[float], str] | None = None):
    super().__init__(width=width, enabled=enabled)
    self.min_val = min_val
    self.max_val = max_val
    self.step = step if step and step > 0 else 0.01
    self.value = value
    self.callback = callback
    self.label_fn = label_fn
    self._font = gui_app.font(FontWeight.MEDIUM)

  def _button_rects(self, rect: rl.Rectangle) -> tuple[rl.Rectangle, rl.Rectangle]:
    y = rect.y + (rect.height - STEPPER_BUTTON_HEIGHT) / 2
    minus = rl.Rectangle(rect.x + 8, y, STEPPER_BUTTON_WIDTH, STEPPER_BUTTON_HEIGHT)
    plus = rl.Rectangle(rect.x + rect.width - STEPPER_BUTTON_WIDTH - 8, y,
                        STEPPER_BUTTON_WIDTH, STEPPER_BUTTON_HEIGHT)
    return minus, plus

  def _step(self, direction: int) -> bool:
    if not self.enabled:
      return False
    new_value = round(self.value + direction * self.step, 4)
    new_value = max(self.min_val, min(self.max_val, new_value))
    if new_value == self.value:
      return False
    self.value = new_value
    if self.callback:
      self.callback(self.value)
    return True

  def _render(self, rect: rl.Rectangle) -> bool:
    minus, plus = self._button_rects(rect)
    clicked = False
    if self.enabled and self._touch_valid():
      if gui_app.clicked_in(minus):
        clicked = self._step(-1) or clicked
      if gui_app.clicked_in(plus):
        clicked = self._step(1) or clicked

    for btn, symbol in ((minus, "-"), (plus, "+")):
      bg = STEPPER_DISABLED_COLOR if not self.enabled else STEPPER_BG_COLOR
      rl.draw_rectangle_rounded(btn, 0.25, 12, bg)
      text_color = STEPPER_DISABLED_TEXT if not self.enabled else STEPPER_VALUE_COLOR
      size = measure_text_cached(self._font, symbol, 52)
      rl.draw_text_ex(self._font, symbol,
                      rl.Vector2(btn.x + (btn.width - size.x) / 2, btn.y + (btn.height - size.y) / 2),
                      52, 0, text_color)

    label = self.label_fn(self.value) if self.label_fn else format_float(self.value, self.step)
    text_size = measure_text_cached(self._font, label, 38)
    center_x = rect.x + rect.width / 2
    center_y = rect.y + rect.height / 2
    rl.draw_text_ex(self._font, label,
                    rl.Vector2(center_x - text_size.x / 2, center_y - text_size.y / 2),
                    38, 0, STEPPER_VALUE_COLOR)
    return clicked


# Backwards-compatible alias for existing imports.
FloatSliderAction = StepperAction


def float_item(title: str, description: str, value: float, min_val: float, max_val: float,
               callback: Callable[[float], None] | None = None,
               enabled: bool = True, icon: str = "", step: float = 0.01,
               label_fn: Callable[[float], str] | None = None) -> ListItem:
  action = StepperAction(value, min_val, max_val, callback=callback, enabled=enabled, step=step,
                         label_fn=label_fn)
  return ListItem(title=title, description=description, icon=icon, action_item=action)


class GroupHeader(Widget):
  """Lightweight section divider inside a Scroller, with optional Reset button."""

  def __init__(self, text: str, reset_callback: Callable[[], None] | None = None):
    super().__init__()
    self.text = tr(text)
    self.reset_callback = reset_callback
    self.set_rect(rl.Rectangle(0, 0, 0, HEADER_HEIGHT))
    self._font = gui_app.font(FontWeight.MEDIUM)

  def set_parent_rect(self, parent_rect: rl.Rectangle) -> None:
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width

  def _render(self, _):
    y = self._rect.y + HEADER_HEIGHT - 12
    rl.draw_line(int(self._rect.x + 20), int(y), int(self._rect.x + self._rect.width - 20), int(y), HEADER_LINE_COLOR)
    rl.draw_text_ex(self._font, self.text, rl.Vector2(self._rect.x + 20, self._rect.y + 12), 40, 0, HEADER_COLOR)
    if self.reset_callback is not None:
      reset_rect = rl.Rectangle(self._rect.x + self._rect.width - 240, self._rect.y + 6, 220, 58)
      if gui_button(reset_rect, tr("Reset"), font_size=34, button_style=ButtonStyle.LIST_ACTION,
                    border_radius=29, text_padding=10):
        self.reset_callback()
    return None


class SegmentedAction(ItemAction):
  """Row of mutually exclusive buttons (Qt segmented_control)."""

  def __init__(self, options: tuple[tuple[str, str], ...], current_value: str,
               callback: Callable[[str], None] | None = None, enabled: bool = True,
               segment_width: int = 180, height: int = 100):
    spacing = 14
    width = len(options) * segment_width + max(0, len(options) - 1) * spacing
    super().__init__(width=width, enabled=enabled)
    self.options = options
    self.callback = callback
    self.segment_width = segment_width
    self.height = height
    self.spacing = spacing
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._selected = next((i for i, (_, v) in enumerate(options) if v == current_value), 0)

  def _render(self, rect: rl.Rectangle) -> bool:
    clicked = False
    button_y = rect.y + (rect.height - self.height) / 2
    for i, (label, value) in enumerate(self.options):
      bx = rect.x + i * (self.segment_width + self.spacing)
      button_rect = rl.Rectangle(bx, button_y, self.segment_width, self.height)
      selected = i == self._selected
      bg_color = rl.Color(51, 171, 76, 255) if selected else rl.Color(57, 57, 57, 255)
      if not self.enabled:
        bg_color = rl.Color(45, 45, 45, 255)
      rl.draw_rectangle_rounded(button_rect, 0.5, 12, bg_color)

      text = tr(label)
      text_size = measure_text_cached(self._font, text, 40)
      text_x = bx + (self.segment_width - text_size.x) / 2
      text_y = button_y + (self.height - text_size.y) / 2
      color = rl.Color(228, 228, 228, 255) if self.enabled else rl.Color(140, 140, 140, 255)
      rl.draw_text_ex(self._font, text, rl.Vector2(text_x, text_y), 40, 0, color)

      if self.enabled and gui_app.clicked_in(button_rect) and not selected:
        self._selected = i
        if self.callback:
          self.callback(value)
        clicked = True
    return clicked


def segmented_item(title: str, description: str, options: tuple[tuple[str, str], ...], current_value: str,
                   callback: Callable[[str], None] | None = None, enabled: bool = True,
                   segment_width: int = 180) -> ListItem:
  action = SegmentedAction(options, current_value, callback=callback, enabled=enabled, segment_width=segment_width)
  return ListItem(title=title, description=description, action_item=action)
