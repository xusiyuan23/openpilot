import os
import time

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, button_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget, DialogResult
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog, alert_dialog
from openpilot.selfdrive.ui.widgets.ssh_key import ssh_key_item
from openpilot.bluepilot.ui.lib.bp_viewers import FileViewerDialog
from openpilot.bluepilot.ui.lib.i18n import tr

ERROR_LOG_PATH = "/data/community/crashes/error.log"
PREBUILT_PATH = os.environ.get("BP_PREBUILT_PATH", os.path.join(BASEDIR, "prebuilt"))

# Description constants
DESCRIPTIONS = {
  'enable_adb': (
    "ADB (Android Debug Bridge) allows connecting to your device over USB or over the network. " +
    "See https://docs.comma.ai/how-to/connect-to-comma for more info."
  ),
  'joystick_debug_mode': "Preview the driver facing camera to ensure that driver monitoring has good visibility. (vehicle must be off)",
  'ssh_key': (
    "Warning: This grants SSH access to all public keys in your GitHub settings. Never enter a GitHub username " +
    "other than your own. A comma employee will NEVER ask you to add their GitHub username."
  ),
  'alpha_longitudinal': (
    "WARNING: openpilot longitudinal control is in alpha for this car and may disable Automatic Emergency Braking (AEB). "
    "Enabling Experimental mode is recommended. Changing this setting will restart openpilot if the car is powered on."
  ),
  'show_advanced': (
    "Toggle visibility of advanced sunnypilot controls.\n"
    "This only toggles the visibility of the controls; it does not toggle the actual control enabled/disabled state."
  ),
  'github_runner': "Enables or disables the github runner service.",
  'quickboot': (
    "When toggled on, this creates a prebuilt file to allow accelerated boot times. When toggled off, "
    "it immediately removes the prebuilt file so compilation of locally edited cpp files can be made.\n\n"
    "To edit C++ files locally on device, you MUST first turn off this toggle so the changes can recompile."
  ),
  'quickboot_disabled_updates': (
    "Quickboot mode requires updates to be disabled.\nEnable 'Disable Updates' in the Software panel first."
  ),
  'error_log': "View the error log for sunnypilot crashes.",
}


class DeveloperLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._toggles: dict[str, ToggleAction] = {}
    self._show_advanced = self._params.get_bool("ShowAdvancedControls")
    self._updates_disabled = self._params.get_bool("DisableUpdates")
    self._flag_refresh = 0.0
    self._quickboot_item: ListItem | None = None
    self._github_item: ListItem | None = None

    items = [
      self._toggle_item("ShowAdvancedControls", "Show Advanced Controls", DESCRIPTIONS["show_advanced"],
                        self._on_show_advanced),
      self._toggle_item("EnableGithubRunner", "Enable GitHub runner service", DESCRIPTIONS["github_runner"],
                        self._on_enable_github_runner),
      self._toggle_item("QuickBootToggle", "Enable Quickboot Mode", DESCRIPTIONS["quickboot"],
                        self._on_quickboot),
      button_item(tr("Error Log"), tr("VIEW"), tr(DESCRIPTIONS["error_log"]),
                  callback=self._show_error_log),
      self._toggle_item("AdbEnabled", "Enable ADB", DESCRIPTIONS["enable_adb"], self._on_enable_adb),
      ssh_key_item(tr("SSH Key"), tr(DESCRIPTIONS["ssh_key"])),
      self._toggle_item("JoystickDebugMode", "Joystick Debug Mode", DESCRIPTIONS["joystick_debug_mode"],
                        self._on_joystick_debug_mode),
      self._toggle_item("LongitudinalManeuverMode", "Longitudinal Maneuver Mode", "",
                        self._on_long_maneuver_mode),
      self._toggle_item("AlphaLongitudinalEnabled", "openpilot Longitudinal Control (Alpha)",
                        DESCRIPTIONS["alpha_longitudinal"], self._on_alpha_long_enabled),
    ]
    self._quickboot_item = items[2]
    self._github_item = items[1]
    self._apply_advanced_visibility()
    self._sync_quickboot_state()

    self._scroller = Scroller(items, line_separator=True, spacing=0)

  def _toggle_item(self, key: str, title: str, desc: str, callback) -> ListItem:
    action = ToggleAction(initial_state=self._params.get_bool(key))
    action.callback = lambda a=action: callback(key, a)
    self._toggles[key] = action
    return ListItem(title=tr(title), description=tr(desc), action_item=action)

  def _apply_advanced_visibility(self):
    # Controls marked "advanced" in the Qt UI are hidden while Show Advanced
    # Controls is off.
    if self._github_item is not None:
      self._github_item.set_visible(lambda: self._show_advanced)
    if self._quickboot_item is not None:
      self._quickboot_item.set_visible(lambda: self._show_advanced)

  def _sync_quickboot_state(self):
    exists = os.path.exists(PREBUILT_PATH)
    try:
      if self._params.get_bool("QuickBootToggle") != exists:
        self._params.put_bool("QuickBootToggle", exists)
    except Exception:
      pass
    if "QuickBootToggle" in self._toggles:
      self._toggles["QuickBootToggle"].set_state(exists)

  def _refresh_flags(self):
    now = time.monotonic()
    if now - self._flag_refresh < 0.5:
      return
    self._flag_refresh = now
    self._show_advanced = self._params.get_bool("ShowAdvancedControls")
    self._updates_disabled = self._params.get_bool("DisableUpdates")
    # Quickboot requires updates to be disabled and reflects the prebuilt file.
    if "QuickBootToggle" in self._toggles:
      self._sync_quickboot_state()

  def _render(self, rect):
    self._refresh_flags()
    self._scroller.render(rect)

  def _write(self, key: str, state: bool):
    self._params.put_bool(key, state)

  def _on_show_advanced(self, key: str, action: ToggleAction):
    self._write(key, action.state)
    self._show_advanced = action.state

  def _on_enable_github_runner(self, key: str, action: ToggleAction):
    self._write(key, action.state)

  def _on_quickboot(self, key: str, action: ToggleAction):
    if action.state:
      if not self._params.get_bool("DisableUpdates"):
        action.set_state(False)
        gui_app.set_modal_overlay(lambda: alert_dialog(tr(DESCRIPTIONS["quickboot_disabled_updates"])))
        return
      try:
        os.makedirs(os.path.dirname(PREBUILT_PATH), exist_ok=True)
        with open(PREBUILT_PATH, "w", encoding="utf-8"):
          pass
      except OSError:
        action.set_state(False)
        return
      self._write(key, True)
    else:
      try:
        if os.path.exists(PREBUILT_PATH):
          os.remove(PREBUILT_PATH)
      except OSError:
        pass
      self._write(key, False)

  def _show_error_log(self):
    dialog = FileViewerDialog("Error Log", ERROR_LOG_PATH)
    gui_app.set_modal_overlay(dialog, callback=lambda result: None)

  def _on_enable_adb(self, key: str, action: ToggleAction):
    self._write(key, action.state)

  def _on_joystick_debug_mode(self, key: str, action: ToggleAction):
    self._write(key, action.state)
    if action.state:
      # Joystick debug and maneuver modes are mutually exclusive (same as Qt).
      for other in ("LongitudinalManeuverMode",):
        self._write(other, False)
        if other in self._toggles:
          self._toggles[other].set_state(False)

  def _on_long_maneuver_mode(self, key: str, action: ToggleAction):
    self._write(key, action.state)
    if action.state:
      self._write("JoystickDebugMode", False)
      if "JoystickDebugMode" in self._toggles:
        self._toggles["JoystickDebugMode"].set_state(False)

  def _on_alpha_long_enabled(self, key: str, action: ToggleAction):
    if not action.state:
      self._write(key, False)
      self._params.put_bool("OnroadCycleRequested", True)
      return

    def handle_result(result: int):
      if result == DialogResult.CONFIRM:
        self._write(key, True)
        self._params.put_bool("OnroadCycleRequested", True)
      else:
        action.set_state(False)

    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr(DESCRIPTIONS["alpha_longitudinal"]), tr("Enable")),
      callback=handle_result,
    )
