import pyray as rl
from dataclasses import dataclass
from enum import IntEnum
from collections.abc import Callable
from openpilot.system.ui.lib.application import gui_app, FontWeight, MousePos
from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

# Import individual panels

SETTINGS_CLOSE_TEXT = "X"
# Constants
SIDEBAR_WIDTH = 500
CLOSE_BTN_SIZE = 96
CLOSE_BTN_FONT_SIZE = 60
CLOSE_BTN_MARGIN_LEFT = 50
CLOSE_BTN_MARGIN_TOP = 38
NAV_TOP = 230
NAV_BOTTOM_MARGIN = 24
NAV_BTN_HEIGHT = 84
NAV_FONT_SIZE = 56
PANEL_MARGIN = 50

# Colors
SIDEBAR_COLOR = rl.BLACK
PANEL_COLOR = rl.Color(41, 41, 41, 255)
CLOSE_BTN_COLOR = rl.Color(41, 41, 41, 255)
CLOSE_BTN_PRESSED = rl.Color(59, 59, 59, 255)
TEXT_NORMAL = rl.Color(128, 128, 128, 255)
TEXT_SELECTED = rl.Color(255, 255, 255, 255)


class PanelType(IntEnum):
  DEVICE = 0
  NETWORK = 1
  TOGGLES = 2
  SOFTWARE = 3
  DEVELOPER = 4
  BLUEPILOT = 5
  STATISTICS = 6
  TRIP = 7
  STEERING = 8
  MODELS = 9
  SUNNYLINK = 10
  MAP = 11


def _lazy_panel(module_path: str, class_name: str) -> Callable:
  """Import a settings panel module only when the panel is first opened.

  Importing every panel (and their dependencies: models/sunnylink/network
  stacks, reqs, etc.) at launch added ~0.2-0.5 s to the cold UI start on
  comma 3 although the home screen never renders them.
  """
  def factory():
    import importlib
    module = importlib.import_module(module_path)
    return getattr(module, class_name)()
  return factory


_S_PANELS = "openpilot.selfdrive.ui.layouts.settings"


@dataclass
class PanelInfo:
  name: str
  factory: Callable
  instance: object = None
  button_rect: rl.Rectangle = rl.Rectangle(0, 0, 0, 0)

  def get_instance(self):
    if self.instance is None:
      self.instance = self.factory()
    return self.instance


class SettingsLayout(Widget):
  def __init__(self):
    super().__init__()
    self._current_panel = PanelType.DEVICE

    # Build every panel on first visit. The network panel starts the Wi-Fi
    # manager / dbus scanner in its constructor, so instantiating it at boot
    # added startup CPU and background scanning while modeld was warming up.
    self._panels = {
      PanelType.DEVICE: PanelInfo("Device", _lazy_panel(f"{_S_PANELS}.device", "DeviceLayout")),
      PanelType.NETWORK: PanelInfo("Network", _lazy_panel("openpilot.selfdrive.ui.layouts.network", "NetworkLayout")),
      PanelType.TOGGLES: PanelInfo("Toggles", _lazy_panel(f"{_S_PANELS}.toggles", "TogglesLayout")),
      PanelType.STEERING: PanelInfo("Steering", _lazy_panel(f"{_S_PANELS}.steering", "SteeringLayout")),
      PanelType.MODELS: PanelInfo("Models", _lazy_panel(f"{_S_PANELS}.models", "ModelsLayout")),
      PanelType.MAP: PanelInfo("Map", _lazy_panel(f"{_S_PANELS}.osm", "OsmLayout")),
      PanelType.TRIP: PanelInfo("Trips", _lazy_panel(f"{_S_PANELS}.trip_stats", "TripLayout")),
      PanelType.SUNNYLINK: PanelInfo("sunnylink", _lazy_panel(f"{_S_PANELS}.sunnylink", "SunnylinkLayout")),
      PanelType.SOFTWARE: PanelInfo("Software", _lazy_panel(f"{_S_PANELS}.software", "SoftwareLayout")),
      PanelType.DEVELOPER: PanelInfo("Developer", _lazy_panel(f"{_S_PANELS}.developer", "DeveloperLayout")),
      PanelType.BLUEPILOT: PanelInfo("BluePilot", _lazy_panel(f"{_S_PANELS}.bluepilot", "BluePilotLayout")),
      PanelType.STATISTICS: PanelInfo("Statistics", _lazy_panel(f"{_S_PANELS}.statistics", "StatisticsLayout")),
    }
    self._nav_scroll = GuiScrollPanel(show_vertical_scroll_bar=True)

    self._font_medium = gui_app.font(FontWeight.MEDIUM)
    self._font_bold = gui_app.font(FontWeight.SEMI_BOLD)

    # Callbacks
    self._close_callback: Callable | None = None

  def set_callbacks(self, on_close: Callable):
    self._close_callback = on_close

  def _render(self, rect: rl.Rectangle):
    # Calculate layout
    sidebar_rect = rl.Rectangle(rect.x, rect.y, SIDEBAR_WIDTH, rect.height)
    panel_rect = rl.Rectangle(rect.x + SIDEBAR_WIDTH, rect.y, rect.width - SIDEBAR_WIDTH, rect.height)

    # Draw components
    self._draw_sidebar(sidebar_rect)
    self._draw_current_panel(panel_rect)

  def _draw_sidebar(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, SIDEBAR_COLOR)

    # Close button
    close_btn_rect = rl.Rectangle(
      rect.x + CLOSE_BTN_MARGIN_LEFT, rect.y + CLOSE_BTN_MARGIN_TOP, CLOSE_BTN_SIZE, CLOSE_BTN_SIZE
    )

    pressed = (rl.is_mouse_button_down(rl.MouseButton.MOUSE_BUTTON_LEFT) and
               rl.check_collision_point_rec(rl.get_mouse_position(), close_btn_rect))
    close_color = CLOSE_BTN_PRESSED if pressed else CLOSE_BTN_COLOR
    rl.draw_rectangle_rounded(close_btn_rect, 1.0, 20, close_color)

    close_text_size = measure_text_cached(self._font_bold, SETTINGS_CLOSE_TEXT, CLOSE_BTN_FONT_SIZE)
    close_text_pos = rl.Vector2(
      close_btn_rect.x + (close_btn_rect.width - close_text_size.x) / 2,
      close_btn_rect.y + (close_btn_rect.height - close_text_size.y) / 2,
    )
    rl.draw_text_ex(self._font_bold, SETTINGS_CLOSE_TEXT, close_text_pos, CLOSE_BTN_FONT_SIZE, 0, TEXT_SELECTED)

    # Store close button rect for click detection
    self._close_btn_rect = close_btn_rect

    # Navigation buttons: scroll when there are more panels than fit on screen
    view_rect = rl.Rectangle(rect.x, rect.y + NAV_TOP, rect.width,
                             max(1.0, rect.height - NAV_TOP - NAV_BOTTOM_MARGIN))
    content_rect = rl.Rectangle(view_rect.x, view_rect.y, view_rect.width,
                                len(self._panels) * NAV_BTN_HEIGHT)
    scroll = self._nav_scroll.handle_scroll(view_rect, content_rect)

    rl.begin_scissor_mode(int(view_rect.x), int(view_rect.y), int(view_rect.width), int(view_rect.height))
    clicked_panel = None
    y = view_rect.y + scroll.y
    for panel_type, panel_info in self._panels.items():
      button_rect = rl.Rectangle(rect.x + 50, y, rect.width - 150, NAV_BTN_HEIGHT)

      is_selected = panel_type == self._current_panel
      text_color = TEXT_SELECTED if is_selected else TEXT_NORMAL
      label = tr(panel_info.name)
      text_size = measure_text_cached(self._font_medium, label, NAV_FONT_SIZE)
      text_pos = rl.Vector2(
        button_rect.x + button_rect.width - text_size.x,
        button_rect.y + (button_rect.height - text_size.y) / 2,
      )
      rl.draw_text_ex(self._font_medium, label, text_pos, NAV_FONT_SIZE, 0, text_color)

      panel_info.button_rect = button_rect
      if gui_app.clicked_in(button_rect):
        clicked_panel = panel_type

      y += NAV_BTN_HEIGHT
    rl.end_scissor_mode()

    # Subtle scroll indicator when the panel list does not fit on screen.
    if content_rect.height > view_rect.height:
      track_x = rect.x + rect.width - 22
      rl.draw_rectangle_rounded(rl.Rectangle(track_x, view_rect.y, 8, view_rect.height), 0.5, 6,
                                rl.Color(45, 45, 45, 255))
      bar_h = max(40.0, view_rect.height * view_rect.height / content_rect.height)
      max_scroll = content_rect.height - view_rect.height
      ratio = max(0.0, min(1.0, -scroll.y / max_scroll)) if max_scroll > 0 else 0.0
      bar_y = view_rect.y + ratio * (view_rect.height - bar_h)
      rl.draw_rectangle_rounded(rl.Rectangle(track_x, bar_y, 8, bar_h), 0.5, 6, rl.Color(140, 140, 140, 255))

    if clicked_panel is not None:
      self.set_current_panel(clicked_panel)

  def _draw_current_panel(self, rect: rl.Rectangle):
    rl.draw_rectangle_rounded(
      rl.Rectangle(rect.x + 10, rect.y + 10, rect.width - 20, rect.height - 20), 0.04, 30, PANEL_COLOR
    )
    content_rect = rl.Rectangle(rect.x + PANEL_MARGIN, rect.y + 25, rect.width - (PANEL_MARGIN * 2), rect.height - 50)
    # rl.draw_rectangle_rounded(content_rect, 0.03, 30, PANEL_COLOR)
    panel = self._panels[self._current_panel]
    instance = panel.get_instance()
    if instance:
      instance.render(content_rect)

  def _handle_mouse_release(self, mouse_pos: MousePos) -> bool:
    # Check close button
    if rl.check_collision_point_rec(mouse_pos, self._close_btn_rect):
      if self._close_callback:
        self._close_callback()
      return True

    return False

  def set_current_panel(self, panel_type: PanelType):
    if panel_type != self._current_panel:
      self._current_panel = panel_type

  def close_settings(self):
    if self._close_callback:
      self._close_callback()
