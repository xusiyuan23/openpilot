import time
import pyray as rl

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.button import ButtonStyle, gui_button
from openpilot.system.ui.lib.list_view import button_item, multiple_button_item, text_item, toggle_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget
from openpilot.system.ui.lib.wifi_manager import WifiManagerWrapper
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.bluepilot.ui.lib.i18n import tr

METERED_OPTIONS = ("default", "metered", "unmetered")
REFRESH_INTERVAL = 2.0
BACK_BUTTON_WIDTH = 240
HEADER_HEIGHT = 120


class AdvancedNetworkSettings(Widget):
  """Advanced networking settings page (tethering, roaming, APN, metered, hidden network)."""

  def __init__(self, wifi_manager: WifiManagerWrapper, on_back=None):
    super().__init__()
    self.wifi_manager = wifi_manager
    self.on_back = on_back
    self.params = Params()

    self._tethering_active = False
    self._tethering_password = ""
    self._ipv4_address = ""
    self._metered = "default"
    self._last_refresh = 0.0
    self._pending_ssid = ""
    self._back_rect = rl.Rectangle(0, 0, 0, 0)

    self._ssid_keyboard = Keyboard(max_text_size=64, min_text_size=1)
    self._password_keyboard = Keyboard(max_text_size=64, min_text_size=8, password_mode=True, show_password_toggle=True)
    self._tethering_keyboard = Keyboard(max_text_size=64, min_text_size=8, password_mode=True, show_password_toggle=True)
    self._apn_keyboard = Keyboard(max_text_size=64, min_text_size=0)

    self._tethering_item = None
    self._metered_item = None
    self._scroller = Scroller(self._build_items(), line_separator=True, spacing=0)

  def _build_items(self):
    tethering_item = toggle_item(
      tr("Enable Tethering"),
      tr("Share this device's internet connection as a Wi-Fi hotspot."),
      initial_state=self._tethering_active,
      callback=self._on_tethering_toggled,
    )
    self._tethering_item = tethering_item

    metered_item = multiple_button_item(
      tr("Wi-Fi Network Metered"),
      tr("Prevent large data uploads when on a metered Wi-Fi connection"),
      buttons=[tr(x) for x in METERED_OPTIONS],
      selected_index=METERED_OPTIONS.index(self._metered),
      button_width=255,
      callback=self._set_metered,
    )
    self._metered_item = metered_item

    roaming_item = toggle_item(
      tr("Enable Roaming"),
      tr("Allow cellular data roaming."),
      initial_state=self.params.get_bool("GsmRoaming"),
      callback=lambda: self._set_bool_param("GsmRoaming", self._roaming_item.action_item.state),
    )
    self._roaming_item = roaming_item

    cellular_metered_item = toggle_item(
      tr("Cellular Metered"),
      tr("Prevent large data uploads when on a metered cellular connection"),
      initial_state=self.params.get_bool("GsmMetered"),
      callback=lambda: self._set_bool_param("GsmMetered", self._cellular_metered_item.action_item.state),
    )
    self._cellular_metered_item = cellular_metered_item

    return [
      tethering_item,
      button_item(
        tr("Tethering Password"),
        tr("EDIT"),
        tr("Password for the Wi-Fi hotspot (at least 8 characters)."),
        callback=self._edit_tethering_password,
      ),
      text_item(tr("IP Address"), lambda: self._ipv4_address or tr("Not connected")),
      roaming_item,
      button_item(
        tr("APN Setting"),
        lambda: self._apn_label(),
        tr("leave blank for automatic configuration"),
        callback=self._edit_apn,
      ),
      cellular_metered_item,
      metered_item,
      button_item(
        tr("Hidden Network"),
        tr("CONNECT"),
        tr("Connect to a hidden Wi-Fi network by entering its SSID and password."),
        callback=self._connect_hidden_network,
      ),
    ]

  def _set_bool_param(self, key: str, value: bool):
    self.params.put_bool(key, bool(value))

  def _apn_label(self) -> str:
    apn = self.params.get("GsmApn", encoding="utf-8")
    if isinstance(apn, bytes):
      apn = apn.decode("utf-8", "replace")
    return apn if apn else tr("default")

  def refresh_values(self, force: bool = False):
    now = time.time()
    if not force and now - self._last_refresh < REFRESH_INTERVAL:
      return
    self._last_refresh = now
    if self.wifi_manager is None:
      return
    if force:
      active = bool(self.wifi_manager.is_tethering_active())
      self._tethering_active = active
      if self._tethering_item is not None:
        self._tethering_item.action_item.set_state(active)
      password = self.wifi_manager.get_tethering_password()
      if password:
        self._tethering_password = password
    self._ipv4_address = self.wifi_manager.get_ipv4_address()
    metered = self.wifi_manager.get_current_network_metered()
    if metered not in METERED_OPTIONS:
      metered = "default"
    self._metered = metered
    if self._metered_item is not None:
      self._metered_item.action_item.selected_button = METERED_OPTIONS.index(metered)

  def _on_tethering_toggled(self):
    state = self._tethering_item.action_item.state
    self._tethering_active = state
    self.wifi_manager.set_tethering_active(state)

  def _set_metered(self, index: int):
    if 0 <= index < len(METERED_OPTIONS):
      value = METERED_OPTIONS[index]
      self._metered = value
      self.wifi_manager.set_current_network_metered(value)

  def _edit_tethering_password(self):
    self._tethering_keyboard.clear()
    self._tethering_keyboard.set_title(tr("Enter new tethering password"))
    gui_app.set_modal_overlay(self._tethering_keyboard, callback=self._on_tethering_password_entered)

  def _on_tethering_password_entered(self, result: int):
    password = self._tethering_keyboard.text
    self._tethering_keyboard.clear()
    if result == 1 and len(password) >= 8:
      self._tethering_password = password
      self.wifi_manager.set_tethering_password(password)

  def _edit_apn(self):
    self._apn_keyboard.clear()
    apn = self.params.get("GsmApn", encoding="utf-8")
    if isinstance(apn, bytes):
      apn = apn.decode("utf-8", "replace")
    if apn:
      self._apn_keyboard._input_box.text = apn
    self._apn_keyboard.set_title(tr("Enter APN"), tr("leave blank for automatic configuration"))
    gui_app.set_modal_overlay(self._apn_keyboard, callback=self._on_apn_entered)

  def _on_apn_entered(self, result: int):
    apn = self._apn_keyboard.text.strip()
    self._apn_keyboard.clear()
    if result == 1:
      if apn:
        self.params.put("GsmApn", apn)
      else:
        self.params.remove("GsmApn")

  def _connect_hidden_network(self):
    self._ssid_keyboard.clear()
    self._ssid_keyboard.set_title(tr("Enter SSID"))
    gui_app.set_modal_overlay(self._ssid_keyboard, callback=self._on_hidden_ssid_entered)

  def _on_hidden_ssid_entered(self, result: int):
    ssid = self._ssid_keyboard.text.strip()
    self._ssid_keyboard.clear()
    if result != 1 or not ssid:
      return
    self._pending_ssid = ssid
    self._password_keyboard.clear()
    self._password_keyboard.set_title(tr("Enter password"), f"{tr('for')} {ssid}")
    gui_app.set_modal_overlay(self._password_keyboard, callback=self._on_hidden_password_entered)

  def _on_hidden_password_entered(self, result: int):
    password = self._password_keyboard.text
    self._password_keyboard.clear()
    ssid = self._pending_ssid
    self._pending_ssid = ""
    if result != 1 or not ssid:
      return
    self.wifi_manager.connect_to_network(ssid, password, is_hidden=True)
    if self.on_back is not None:
      self.on_back()

  def _render(self, rect: rl.Rectangle):
    self.refresh_values()

    self._back_rect = rl.Rectangle(rect.x, rect.y + 10, BACK_BUTTON_WIDTH, 90)
    if gui_button(self._back_rect, tr("Back"), font_size=44, button_style=ButtonStyle.LIST_ACTION,
                  border_radius=45, text_padding=20):
      if self.on_back is not None:
        self.on_back()
      return

    scroller_rect = rl.Rectangle(rect.x, rect.y + HEADER_HEIGHT, rect.width, max(0.0, rect.height - HEADER_HEIGHT))
    self._scroller.render(scroller_rect)
