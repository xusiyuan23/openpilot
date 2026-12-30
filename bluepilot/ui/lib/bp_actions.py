"""Reusable list actions shared by the sunnypilot-style settings panels."""

from __future__ import annotations

from collections.abc import Callable

import pyray as rl

from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.list_view import (
  ItemAction,
  ListItem,
  BUTTON_BORDER_RADIUS,
  BUTTON_FONT_SIZE,
  BUTTON_FONT_WEIGHT,
  BUTTON_HEIGHT,
  BUTTON_WIDTH,
)
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.bluepilot.ui.lib.i18n import tr

VALUE_FONT_SIZE = 42
VALUE_COLOR = rl.Color(170, 170, 170, 255)
VALUE_BUTTON_WIDTH = 820
BUTTON_DEFAULT_WIDTH = 260


def _resolve(value, default=""):
  if callable(value):
    return value()
  return value if value is not None else default


class ValueButtonAction(ItemAction):
  """Left-aligned status text followed by a right-aligned action button."""

  def __init__(self, value, button_text, enabled: bool | Callable[[], bool] = True,
               value_color: rl.Color | None = None, width: int = VALUE_BUTTON_WIDTH,
               button_width: int = BUTTON_DEFAULT_WIDTH):
    super().__init__(width=width, enabled=enabled)
    self._value_source = value
    self._button_text_source = button_text
    self.value_color = value_color or VALUE_COLOR
    self.button_width = button_width
    self._font = gui_app.font(FontWeight.NORMAL)

  @property
  def value(self) -> str:
    return str(_resolve(self._value_source, ""))

  @property
  def button_text(self) -> str:
    return str(_resolve(self._button_text_source, ""))

  def _truncate(self, text: str, max_width: float) -> str:
    if not text or max_width <= 0:
      return ""
    if measure_text_cached(self._font, text, VALUE_FONT_SIZE).x <= max_width:
      return text
    shortened = text
    while shortened and measure_text_cached(self._font, shortened + "…", VALUE_FONT_SIZE).x > max_width:
      shortened = shortened[:-1]
    return shortened + "…" if shortened else ""

  def _render(self, rect: rl.Rectangle) -> bool:
    btn_w = min(self.button_width, max(BUTTON_WIDTH, rect.width - 40))
    btn_rect = rl.Rectangle(rect.x + rect.width - btn_w,
                            rect.y + (rect.height - BUTTON_HEIGHT) / 2, btn_w, BUTTON_HEIGHT)
    value_width = rect.width - btn_w - 30
    text = self._truncate(self.value, value_width)
    if text:
      text_size = measure_text_cached(self._font, text, VALUE_FONT_SIZE)
      rl.draw_text_ex(self._font, text,
                      rl.Vector2(rect.x + 10, rect.y + (rect.height - text_size.y) / 2),
                      VALUE_FONT_SIZE, 0, self.value_color)
    return gui_button(
      btn_rect,
      tr(self.button_text),
      border_radius=BUTTON_BORDER_RADIUS,
      font_weight=BUTTON_FONT_WEIGHT,
      font_size=BUTTON_FONT_SIZE,
      button_style=ButtonStyle.LIST_ACTION,
      is_enabled=self.enabled,
    ) == 1


def value_button_item(title: str, value, button_text, description=None, callback: Callable | None = None,
                      enabled: bool | Callable[[], bool] = True, value_color: rl.Color | None = None,
                      width: int = VALUE_BUTTON_WIDTH, button_width: int = BUTTON_DEFAULT_WIDTH) -> ListItem:
  action = ValueButtonAction(value, button_text, enabled=enabled, value_color=value_color,
                             width=width, button_width=button_width)
  return ListItem(title=tr(title), description=description, action_item=action, callback=callback)


class FullButtonAction(ItemAction):
  """A single wide push button occupying the full list row (Qt PushButtonSP)."""

  def __init__(self, text, enabled: bool | Callable[[], bool] = True):
    super().__init__(width=0, enabled=enabled)
    self._text_source = text

  @property
  def text(self) -> str:
    return str(_resolve(self._text_source, ""))

  def _render(self, rect: rl.Rectangle) -> bool:
    btn_rect = rl.Rectangle(rect.x, rect.y + (rect.height - 120) / 2, rect.width, 120)
    return gui_button(
      btn_rect,
      tr(self.text),
      font_size=50,
      button_style=ButtonStyle.LIST_ACTION,
      border_radius=24,
      is_enabled=self.enabled,
    ) == 1


def full_button_item(label: str, callback: Callable | None = None, description: str | None = None,
                     enabled: bool | Callable[[], bool] = True, title: str = "", icon: str = "") -> ListItem:
  return ListItem(title=title, description=description, action_item=FullButtonAction(label, enabled=enabled),
                  callback=callback, icon=icon)
