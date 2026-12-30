from dataclasses import dataclass
from threading import Lock
from typing import Literal

import pyray as rl
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.button import ButtonStyle, gui_button
from openpilot.system.ui.lib.label import gui_label
from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
from openpilot.system.ui.lib.wifi_manager import NetworkInfo, WifiManagerCallbacks, WifiManagerWrapper, SecurityType
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog
from openpilot.system.ui.widgets.network_advanced import AdvancedNetworkSettings
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

NM_DEVICE_STATE_NEED_AUTH = 60
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 64
ITEM_HEIGHT = 160
ICON_SIZE = 50
HEADER_HEIGHT = 120
CONNECTED_COLOR = rl.Color(46, 204, 113, 255)
CONNECTING_COLOR = rl.Color(255, 213, 0, 255)
DISCONNECTED_COLOR = rl.Color(170, 170, 170, 255)

STRENGTH_ICONS = [
  "icons/wifi_strength_low.png",
  "icons/wifi_strength_medium.png",
  "icons/wifi_strength_high.png",
  "icons/wifi_strength_full.png",
]


@dataclass
class StateIdle:
  action: Literal["idle"] = "idle"


@dataclass
class StateConnecting:
  network: NetworkInfo
  action: Literal["connecting"] = "connecting"


@dataclass
class StateNeedsAuth:
  network: NetworkInfo
  action: Literal["needs_auth"] = "needs_auth"


@dataclass
class StateShowForgetConfirm:
  network: NetworkInfo
  action: Literal["show_forget_confirm"] = "show_forget_confirm"


@dataclass
class StateForgetting:
  network: NetworkInfo
  action: Literal["forgetting"] = "forgetting"


UIState = StateIdle | StateConnecting | StateNeedsAuth | StateShowForgetConfirm | StateForgetting


class WifiManagerUI(Widget):
  def __init__(self, wifi_manager: WifiManagerWrapper):
    super().__init__()
    self.state: UIState = StateIdle()
    self.btn_width: int = 200
    self.scroll_panel = GuiScrollPanel()
    self.keyboard = Keyboard(max_text_size=MAX_PASSWORD_LENGTH, min_text_size=MIN_PASSWORD_LENGTH, show_password_toggle=True)

    self._networks: list[NetworkInfo] = []
    self._lock = Lock()
    self.wifi_manager = wifi_manager
    self._page = "wifi"
    self._advanced_ui: AdvancedNetworkSettings | None = None

    self.wifi_manager.set_callbacks(
      WifiManagerCallbacks(
        need_auth=self._on_need_auth,
        activated=self._on_activated,
        forgotten=self._on_forgotten,
        networks_updated=self._on_network_updated,
        connection_failed=self._on_connection_failed
      )
    )
    self.wifi_manager.start()
    self.wifi_manager.connect()

  def _show_wifi_page(self):
    self._page = "wifi"

  def _show_advanced_page(self):
    if self._advanced_ui is None:
      self._advanced_ui = AdvancedNetworkSettings(self.wifi_manager, on_back=self._show_wifi_page)
    self._page = "advanced"
    self._advanced_ui.refresh_values(force=True)

  def _render(self, rect: rl.Rectangle):
    with self._lock:
      state = self.state
      networks = list(self._networks)

    match state:
      case StateNeedsAuth(network):
        self.keyboard.set_title(tr("Enter password"), f"{tr('for')} {network.ssid}")
        gui_app.set_modal_overlay(self.keyboard, lambda result: self._on_password_entered(network, result))
        return
      case StateShowForgetConfirm(network):
        gui_app.set_modal_overlay(
          lambda: confirm_dialog(tr('Forget Wi-Fi Network "{ssid}"?').format(ssid=network.ssid), tr("Forget")),
          callback=lambda result: self.on_forgot_confirm_finished(network, result))
        return
      case _:
        pass

    if self._page == "advanced" and self._advanced_ui is not None:
      self._advanced_ui.render(rect)
      return

    self._draw_advanced_button(rect)
    if not networks:
      gui_label(rl.Rectangle(rect.x, rect.y + HEADER_HEIGHT, rect.width, max(0.0, rect.height - HEADER_HEIGHT)),
                tr("Scanning Wi-Fi networks..."), 72, alignment=rl.GuiTextAlignment.TEXT_ALIGN_CENTER)
      return
    self._draw_network_list(rect, networks, state)

  def _draw_advanced_button(self, rect: rl.Rectangle):
    btn_rect = rl.Rectangle(rect.x + rect.width - 360, rect.y + 10, 340, 90)
    if gui_button(btn_rect, tr("Advanced"), font_size=44, button_style=ButtonStyle.LIST_ACTION,
                  border_radius=45, text_padding=20):
      self._show_advanced_page()

  def _on_password_entered(self, network: NetworkInfo, result: int):
    if result == 1:
      password = self.keyboard.text
      self.keyboard.clear()

      if len(password) >= MIN_PASSWORD_LENGTH:
        self.connect_to_network(network, password)
    elif result == 0:
      self.state = StateIdle()

  def on_forgot_confirm_finished(self, network, result: int):
    if result == 1:
      self.forget_network(network)
    elif result == 0:
      self.state = StateIdle()

  def _draw_connected_header(self, rect: rl.Rectangle):
    connected = next((n for n in self._networks if n.is_connected), None)
    if isinstance(self.state, StateConnecting):
      text = tr("Connecting to: {}").format(self.state.network.ssid)
      color = CONNECTING_COLOR
    elif connected is not None:
      text = tr("Connected to: {}").format(connected.ssid)
      color = CONNECTED_COLOR
    else:
      text = tr("Not connected")
      color = DISCONNECTED_COLOR
    gui_label(rl.Rectangle(rect.x, rect.y, max(0.0, rect.width - 380), HEADER_HEIGHT - 10), text, 52,
              color=color, font_weight=FontWeight.MEDIUM)
    rl.draw_line(int(rect.x), int(rect.y + HEADER_HEIGHT - 2), int(rect.x + rect.width),
                 int(rect.y + HEADER_HEIGHT - 2), rl.Color(90, 90, 90, 255))

  def _draw_network_list(self, rect: rl.Rectangle, networks: list[NetworkInfo], state: UIState):
    self._draw_connected_header(rect)
    list_rect = rl.Rectangle(rect.x, rect.y + HEADER_HEIGHT, rect.width,
                             max(0.0, rect.height - HEADER_HEIGHT))
    content_rect = rl.Rectangle(list_rect.x, list_rect.y, list_rect.width, len(networks) * ITEM_HEIGHT)
    offset = self.scroll_panel.handle_scroll(list_rect, content_rect)
    click_pos = None
    if not gui_app.click_suppressed:
      for ev in gui_app.mouse_events:
        if ev.left_released:
          click_pos = ev.pos

    rl.begin_scissor_mode(int(list_rect.x), int(list_rect.y), int(list_rect.width), int(list_rect.height))
    for i, network in enumerate(networks):
      y_offset = list_rect.y + i * ITEM_HEIGHT + offset.y
      item_rect = rl.Rectangle(list_rect.x, y_offset, list_rect.width, ITEM_HEIGHT)
      if not rl.check_collision_recs(item_rect, list_rect):
        continue

      self._draw_network_item(item_rect, network, click_pos, state)
      if i < len(networks) - 1:
        line_y = int(item_rect.y + item_rect.height - 1)
        rl.draw_line(int(item_rect.x), int(line_y), int(item_rect.x + item_rect.width), line_y, rl.LIGHTGRAY)

    rl.end_scissor_mode()

  def _draw_network_item(self, rect, network: NetworkInfo, click_pos, state: UIState):
    spacing = 50
    ssid_rect = rl.Rectangle(rect.x, rect.y, rect.width - self.btn_width * 2, ITEM_HEIGHT)
    signal_icon_rect = rl.Rectangle(rect.x + rect.width - ICON_SIZE, rect.y + (ITEM_HEIGHT - ICON_SIZE) / 2, ICON_SIZE, ICON_SIZE)
    security_icon_rect = rl.Rectangle(signal_icon_rect.x - spacing - ICON_SIZE, rect.y + (ITEM_HEIGHT - ICON_SIZE) / 2, ICON_SIZE, ICON_SIZE)

    gui_label(ssid_rect, network.ssid, 55,
              color=CONNECTED_COLOR if network.is_connected else rl.WHITE)

    status_text = ""
    match state:
      case StateConnecting(network=connecting):
        if connecting.ssid == network.ssid:
          status_text = tr("CONNECTING...")
      case StateForgetting(network=forgetting):
        if forgetting.ssid == network.ssid:
          status_text = tr("FORGETTING...")

    if status_text:
      status_text_rect = rl.Rectangle(security_icon_rect.x - 410, rect.y, 410, ITEM_HEIGHT)
      gui_label(status_text_rect, status_text, font_size=48, alignment=rl.GuiTextAlignment.TEXT_ALIGN_CENTER)
    else:
      # If the network is saved, show the "Forget" button
      if network.is_saved:
        forget_btn_rect = rl.Rectangle(
          security_icon_rect.x - self.btn_width - spacing,
          rect.y + (ITEM_HEIGHT - 80) / 2,
          self.btn_width,
          80,
        )
        if isinstance(state, StateIdle) and gui_button(forget_btn_rect, tr("Forget"), button_style=ButtonStyle.ACTION):
          self.state = StateShowForgetConfirm(network)

    self._draw_status_icon(security_icon_rect, network)
    self._draw_signal_strength_icon(signal_icon_rect, network)

    if isinstance(state, StateIdle) and click_pos is not None and rl.check_collision_point_rec(click_pos, ssid_rect):
      if not network.is_saved and network.security_type != SecurityType.OPEN:
        self.state = StateNeedsAuth(network)
      elif not network.is_connected:
        self.connect_to_network(network)

  def _draw_status_icon(self, rect, network: NetworkInfo):
    """Draw the status icon based on network's connection state"""
    icon_file = None
    if network.is_connected:
      icon_file = "icons/checkmark.png"
    elif network.security_type == SecurityType.UNSUPPORTED:
      icon_file = "icons/circled_slash.png"
    elif network.security_type != SecurityType.OPEN:
      icon_file = "icons/lock_closed.png"

    if not icon_file:
      return

    texture = gui_app.texture(icon_file, ICON_SIZE, ICON_SIZE)
    icon_rect = rl.Vector2(rect.x, rect.y + (ICON_SIZE - texture.height) / 2)
    rl.draw_texture_v(texture, icon_rect, rl.WHITE)

  def _draw_signal_strength_icon(self, rect: rl.Rectangle, network: NetworkInfo):
    """Draw the Wi-Fi signal strength icon based on network's signal strength"""
    strength_level = max(0, min(3, round(network.strength / 33.0)))
    rl.draw_texture_v(gui_app.texture(STRENGTH_ICONS[strength_level], ICON_SIZE, ICON_SIZE), rl.Vector2(rect.x, rect.y), rl.WHITE)

  def connect_to_network(self, network: NetworkInfo, password=''):
    self.state = StateConnecting(network)
    if network.is_saved and not password:
      self.wifi_manager.activate_connection(network.ssid)
    else:
      self.wifi_manager.connect_to_network(network.ssid, password)

  def forget_network(self, network: NetworkInfo):
    self.state = StateForgetting(network)
    network.is_saved = False
    self.wifi_manager.forget_connection(network.ssid)

  def _on_network_updated(self, networks: list[NetworkInfo]):
    with self._lock:
      self._networks = networks

  def _on_need_auth(self, ssid):
    with self._lock:
      network = next((n for n in self._networks if n.ssid == ssid), None)
      if network:
        self.state = StateNeedsAuth(network)

  def _on_activated(self):
    with self._lock:
      if isinstance(self.state, StateConnecting):
        self.state = StateIdle()

  def _on_forgotten(self, ssid):
    with self._lock:
      if isinstance(self.state, StateForgetting):
        self.state = StateIdle()

  def _on_connection_failed(self, ssid: str, error: str):
    with self._lock:
      if isinstance(self.state, StateConnecting):
        self.state = StateIdle()


def main():
  gui_app.init_window("Wi-Fi Manager")
  wifi_manager = WifiManagerWrapper()
  wifi_ui = WifiManagerUI(wifi_manager)

  for _ in gui_app.render():
    wifi_ui.render(rl.Rectangle(50, 50, gui_app.width - 100, gui_app.height - 100))

  wifi_manager.shutdown()
  gui_app.close()


if __name__ == "__main__":
  main()
