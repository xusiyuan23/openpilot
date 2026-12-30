import os
import json
import re

import pyray as rl

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.selfdrive.ui.onroad.driver_camera_dialog import DriverCameraDialog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.hardware import TICI
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, text_item, button_item, dual_button_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget, DialogResult
from openpilot.selfdrive.ui.widgets.pairing_dialog import PairingDialog
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog, alert_dialog
from openpilot.system.ui.widgets.html_render import HtmlRenderer
from openpilot.bluepilot.ui.lib.bp_widgets import float_item
from openpilot.bluepilot.ui.lib.i18n import tr

# Description constants
DESCRIPTIONS = {
  'pair_device': "Pair your device with comma connect (connect.comma.ai) and claim your comma prime offer.",
  'driver_camera': "Preview the driver facing camera to ensure that driver monitoring has good visibility. (vehicle must be off)",
  'reset_calibration': (
      "openpilot requires the device to be mounted within 4° left or right and within 5° " +
      "up or 9° down. openpilot is continuously calibrating, resetting is rarely required."
  ),
  'review_guide': "Review the rules, features, and limitations of openpilot",
}

TRAINING_DIR = os.path.join(BASEDIR, "selfdrive/assets/training")
CLOSE_RECT = rl.Rectangle(gui_app.width - 190, 30, 160, 100)

# Max Time Offroad options in minutes (0 = always on), matching the Qt device panel.
MAX_TIME_OFFROAD_OPTIONS = (
  ("Always On", 0),
  ("2h", 120),
  ("3h", 180),
  ("5h", 300),
  ("10h", 600),
  ("24h", 1440),
  ("30h (default)", 1800),
)

# Interactivity timeout options in seconds (0 = built-in 10s onroad / 30s offroad).
INTERACTIVITY_TIMEOUT_OPTIONS = (
  ("Default", 0),
  ("5 s", 5),
  ("10 s", 10),
  ("30 s", 30),
  ("60 s", 60),
  ("2 min", 120),
  ("5 min", 300),
)


class TrainingGuideDialog(Widget):
  """Full-screen review of selfdrive/assets/training/step*.png (Qt Review Training Guide)."""

  def __init__(self):
    super().__init__()
    self._step = 0
    self._done = False
    self._texture: rl.Texture | None = None
    self._texture_path: str | None = None
    self._paths = self._load_image_paths()
    self._load_step_texture()

  @staticmethod
  def _load_image_paths() -> list[str]:
    try:
      names = [fn for fn in os.listdir(TRAINING_DIR) if re.match(r'^step\d*\.png$', fn)]
      names.sort(key=lambda x: int(re.search(r'\d+', x).group()))
      return [os.path.join(TRAINING_DIR, fn) for fn in names]
    except OSError:
      return []

  def _load_step_texture(self):
    if not self._paths:
      return
    path = self._paths[min(self._step, len(self._paths) - 1)]
    if path == self._texture_path:
      return
    if self._texture is not None:
      rl.unload_texture(self._texture)
      self._texture = None
    try:
      image = rl.load_image(path)
      self._texture = rl.load_texture_from_image(image)
      rl.set_texture_filter(self._texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
      rl.unload_image(image)
      self._texture_path = path
    except Exception:
      self._texture = None
      self._texture_path = None

  def _render(self, rect: rl.Rectangle) -> int:
    rl.clear_background(rl.BLACK)
    if self._texture is not None:
      scale = min(gui_app.width / self._texture.width, gui_app.height / self._texture.height)
      draw_w = self._texture.width * scale
      draw_h = self._texture.height * scale
      pos = rl.Vector2((gui_app.width - draw_w) / 2, (gui_app.height - draw_h) / 2)
      rl.draw_texture_ex(self._texture, pos, 0.0, scale, rl.WHITE)
    else:
      font = gui_app.font(FontWeight.MEDIUM)
      msg = tr("Training guide not available.")
      size = rl.measure_text_ex(font, msg, 60, 0)
      rl.draw_text_ex(font, msg, rl.Vector2((gui_app.width - size.x) / 2, gui_app.height / 2 - size.y / 2), 60, 0, rl.WHITE)

    if self._paths:
      page = f"{self._step + 1} / {len(self._paths)}"
      font = gui_app.font(FontWeight.MEDIUM)
      rl.draw_text_ex(font, page, rl.Vector2(50, gui_app.height - 90), 50, 0, rl.Color(228, 228, 228, 255))

    if gui_button(CLOSE_RECT, tr("X"), font_size=60, button_style=ButtonStyle.NORMAL):
      return 0
    if self._done:
      return 0
    return -1

  def _handle_mouse_release(self, mouse_pos):
    if rl.check_collision_point_rec(mouse_pos, CLOSE_RECT):
      return
    self._step += 1
    if self._step >= len(self._paths):
      self._done = True
      return
    self._load_step_texture()


class DeviceLayout(Widget):
  def __init__(self):
    super().__init__()

    self._params = Params()
    self._select_language_dialog: MultiOptionDialog | None = None
    self._driver_camera: DriverCameraDialog | None = None
    self._pair_device_dialog: PairingDialog | None = None
    self._fcc_dialog: HtmlRenderer | None = None
    self._training_guide: TrainingGuideDialog | None = None
    self._offroad_action: ToggleAction | None = None
    self._wake_dialog: MultiOptionDialog | None = None
    self._max_time_dialog: MultiOptionDialog | None = None
    self._max_time_choices: list[tuple[str, int]] = []
    self._interactivity_dialog: MultiOptionDialog | None = None
    self._interactivity_choices: list[tuple[str, int]] = []

    items = self._initialize_items()
    self._scroller = Scroller(items, line_separator=True, spacing=0)

  def _toggle_item(self, key: str, title: str, desc: str = "", callback=None) -> ListItem:
    action = ToggleAction(initial_state=self._params.get_bool(key))
    if callback is None:
      action.callback = lambda a=action, k=key: self._params.put_bool(k, a.state)
    else:
      action.callback = lambda a=action: callback(a)
    return ListItem(title=tr(title), description=tr(desc), action_item=action)

  def _initialize_items(self):
    dongle_id = self._params.get("DongleId", encoding="utf-8") or "N/A"
    serial = self._params.get("HardwareSerial") or "N/A"
    if isinstance(serial, bytes):
      serial = serial.decode("utf-8", errors="replace")

    items = [
      text_item(tr("Dongle ID"), dongle_id),
      text_item(tr("Serial"), serial),
      button_item(tr("Pair Device"), tr("PAIR"), tr(DESCRIPTIONS['pair_device']), callback=self._pair_device),
      self._toggle_item("DisableAthenad", "Disable Cloud Connection (athenad)",
                        "Stop athenad remote access and log uploads. Takes effect within seconds."),
      button_item(tr("Driver Camera"), tr("PREVIEW"), tr(DESCRIPTIONS['driver_camera']),
                  callback=self._show_driver_camera, enabled=ui_state.is_offroad),
      button_item(tr("Reset Calibration"), tr("RESET"), tr(DESCRIPTIONS['reset_calibration']),
                  callback=self._reset_calibration_prompt),
      regulatory_btn := button_item(tr("Regulatory"), tr("VIEW"), callback=self._on_regulatory),
      button_item(tr("Review Training Guide"), tr("REVIEW"), tr(DESCRIPTIONS['review_guide']),
                  self._on_review_training_guide),
      button_item(tr("Change Language"), tr("CHANGE"), callback=self._show_language_selection,
                  enabled=ui_state.is_offroad),
      dual_button_item(tr("Reboot"), tr("Power Off"), left_callback=self._reboot_prompt,
                       right_callback=self._power_off_prompt),
      # sunnypilot device options restored from the Qt UI
      self._always_offroad_item(),
      button_item(tr("Wake-Up Behavior"), self._wake_behavior_label,
                  tr("Controls state of the device after boot/sleep."), callback=self._show_wake_behavior),
      self._toggle_item("QuietMode", "Quiet Mode", "Warnings and alerts only, mute other sounds."),
      button_item(tr("Max Time Offroad"), self._max_time_offroad_label,
                  tr("Device will automatically shutdown after set time once the engine is turned off.<br/>(30h is the default)"),
                  callback=self._show_max_time_offroad),
      button_item(tr("Interactivity Timeout"), self._interactivity_timeout_label,
                  tr("Apply a custom timeout for settings UI. This is the time after which settings UI closes "
                     "automatically if user is not interacting with the screen."),
                  callback=self._show_interactivity_timeout),
      self._build_brightness_item(),
      button_item(tr("Reset Settings"), tr("RESET"),
                  tr("Reset all sunnypilot settings to default. Once the settings are reset, there is no going back."),
                  callback=self._reset_settings_prompt),
    ]
    regulatory_btn.set_visible(TICI)
    return items

  def _render(self, rect):
    self._scroller.render(rect)

  def _show_language_selection(self):
    try:
      languages_file = os.path.join(BASEDIR, "selfdrive/ui/translations/languages.json")
      with open(languages_file, encoding='utf-8') as f:
        languages = json.load(f)

      self._select_language_dialog = MultiOptionDialog(tr("Select a language"), languages)
      gui_app.set_modal_overlay(self._select_language_dialog, callback=self._handle_language_selection)
    except FileNotFoundError:
      pass

  def _handle_language_selection(self, result: int):
    if result == 1 and self._select_language_dialog:
      selected_language = self._select_language_dialog.selection
      self._params.put("LanguageSetting", selected_language)
      from openpilot.bluepilot.ui.lib.i18n import set_language
      set_language(selected_language)

    self._select_language_dialog = None

  def _show_driver_camera(self):
    if not self._driver_camera:
      self._driver_camera = DriverCameraDialog()

    gui_app.set_modal_overlay(self._driver_camera, callback=lambda result: setattr(self, '_driver_camera', None))

  def _reset_calibration_prompt(self):
    if ui_state.engaged:
      gui_app.set_modal_overlay(lambda: alert_dialog(tr("Disengage to Reset Calibration")))
      return

    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Are you sure you want to reset calibration?"), tr("Reset")),
      callback=self._reset_calibration,
    )

  def _reset_calibration(self, result: int):
    if ui_state.engaged or result != DialogResult.CONFIRM:
      return

    self._params.remove("CalibrationParams")
    self._params.remove("LiveTorqueParameters")
    self._params.remove("LiveParameters")
    self._params.remove("LiveParametersV2")
    self._params.remove("LiveDelay")
    self._params.put_bool("OnroadCycleRequested", True)

  def _reboot_prompt(self):
    if ui_state.engaged:
      gui_app.set_modal_overlay(lambda: alert_dialog(tr("Disengage to Reboot")))
      return

    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Are you sure you want to reboot?"), tr("Reboot")),
      callback=self._perform_reboot,
    )

  def _perform_reboot(self, result: int):
    if not ui_state.engaged and result == DialogResult.CONFIRM:
      self._params.put_bool_nonblocking("DoReboot", True)

  def _power_off_prompt(self):
    if ui_state.engaged:
      gui_app.set_modal_overlay(lambda: alert_dialog(tr("Disengage to Power Off")))
      return

    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Are you sure you want to power off?"), tr("Power Off")),
      callback=self._perform_power_off,
    )

  def _perform_power_off(self, result: int):
    if not ui_state.engaged and result == DialogResult.CONFIRM:
      self._params.put_bool_nonblocking("DoShutdown", True)

  def _pair_device(self):
    if not self._pair_device_dialog:
      self._pair_device_dialog = PairingDialog()
    gui_app.set_modal_overlay(self._pair_device_dialog, callback=lambda result: setattr(self, '_pair_device_dialog', None))

  def _on_regulatory(self):
    if not self._fcc_dialog:
      self._fcc_dialog = HtmlRenderer(os.path.join(BASEDIR, "selfdrive/assets/offroad/fcc.html"))

    gui_app.set_modal_overlay(self._fcc_dialog,
      callback=lambda result: setattr(self, '_fcc_dialog', None),
    )

  def _on_review_training_guide(self):
    if not self._training_guide:
      self._training_guide = TrainingGuideDialog()
    gui_app.set_modal_overlay(self._training_guide,
      callback=lambda result: setattr(self, '_training_guide', None))

  # --- sunnypilot device options (restored from the Qt device panel) ---

  def _always_offroad_item(self) -> ListItem:
    action = ToggleAction(initial_state=self._params.get_bool("OffroadMode"))
    self._offroad_action = action
    action.callback = self._on_always_offroad_toggled
    return ListItem(
      title=tr("Always Offroad"),
      description=tr("Keeps the device offroad after boot and prevents engaging until disabled."),
      action_item=action,
    )

  def _on_always_offroad_toggled(self):
    action = self._offroad_action
    if action is None:
      return
    want = action.state
    if want:
      if ui_state.engaged:
        action.set_state(False)
        gui_app.set_modal_overlay(lambda: alert_dialog(tr("Disengage to Enter Always Offroad Mode")))
        return
      gui_app.set_modal_overlay(
        lambda: confirm_dialog(tr("Are you sure you want to enter Always Offroad mode?"), tr("Confirm")),
        callback=lambda result, a=action: self._apply_always_offroad(a, True, result),
      )
    else:
      gui_app.set_modal_overlay(
        lambda: confirm_dialog(tr("Are you sure you want to exit Always Offroad mode?"), tr("Confirm")),
        callback=lambda result, a=action: self._apply_always_offroad(a, False, result),
      )

  def _apply_always_offroad(self, action: ToggleAction, enabled: bool, result: int):
    if result == DialogResult.CONFIRM:
      self._params.put_bool("OffroadMode", enabled)
      action.set_state(enabled)
    else:
      action.set_state(not enabled)

  def _wake_behavior_label(self) -> str:
    return tr("Offroad") if self._params.get_bool("DeviceBootMode") else tr("Default")

  def _show_wake_behavior(self):
    options = [tr("Default"), tr("Offroad")]
    self._wake_dialog = MultiOptionDialog(tr("Wake-Up Behavior"), options, current=self._wake_behavior_label())
    gui_app.set_modal_overlay(self._wake_dialog, callback=self._handle_wake_behavior)

  def _handle_wake_behavior(self, result: int):
    if result == 1 and self._wake_dialog is not None and self._wake_dialog.selection:
      self._params.put("DeviceBootMode", "1" if self._wake_dialog.selection == tr("Offroad") else "0")
    self._wake_dialog = None

  @staticmethod
  def _format_max_time(minutes: int) -> str:
    if minutes == 0:
      return tr("Always On")
    if minutes % 60 == 0:
      return f"{minutes // 60}{tr('h')}"
    return f"{minutes} {tr('m')}"

  def _max_time_offroad_label(self) -> str:
    try:
      value = int(self._params.get("MaxTimeOffroad", encoding="utf-8") or 1800)
    except (TypeError, ValueError):
      value = 1800
    return self._format_max_time(value)

  def _show_max_time_offroad(self):
    self._max_time_choices = [(tr(key), minutes) for key, minutes in MAX_TIME_OFFROAD_OPTIONS]
    try:
      current_value = int(self._params.get("MaxTimeOffroad", encoding="utf-8") or 1800)
    except (TypeError, ValueError):
      current_value = 1800
    if current_value not in {v for _, v in self._max_time_choices}:
      self._max_time_choices.append((self._format_max_time(current_value), current_value))
    labels = [label for label, _ in self._max_time_choices]
    self._max_time_dialog = MultiOptionDialog(tr("Max Time Offroad"), labels, current=self._max_time_offroad_label())
    gui_app.set_modal_overlay(self._max_time_dialog, callback=self._handle_max_time_offroad)

  def _handle_max_time_offroad(self, result: int):
    if result == 1 and self._max_time_dialog is not None and self._max_time_dialog.selection:
      for label, minutes in self._max_time_choices:
        if label == self._max_time_dialog.selection:
          self._params.put("MaxTimeOffroad", str(minutes))
          break
    self._max_time_dialog = None

  # --- Screen brightness (uses the existing sunnypilot Brightness param) ---

  def _read_brightness(self) -> int:
    try:
      value = self._params.get("Brightness", encoding="utf-8")
      if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
      return max(0, min(100, int(float(value)))) if value not in (None, "") else 0
    except (TypeError, ValueError):
      return 0

  def _build_brightness_item(self) -> ListItem:
    self._brightness_item = float_item(
      tr("Screen Brightness"),
      tr("Manual screen brightness. Auto follows the ambient light sensor."),
      value=float(self._read_brightness()),
      min_val=0.0, max_val=100.0, step=5.0,
      callback=self._set_brightness,
      label_fn=lambda v: tr("Auto") if int(round(v)) == 0 else f"{int(round(v))}%",
    )
    return self._brightness_item

  def _set_brightness(self, value: float) -> None:
    level = max(0, min(100, int(round(value))))
    try:
      self._params.put("Brightness", str(level))
    except Exception:
      pass
    try:
      ui_state._brightness_override = level
    except Exception:
      pass

  # --- Interactivity Timeout / Reset Settings (Qt DevicePanelSP) ---

  def _read_interactivity_timeout(self) -> int:
    try:
      value = self._params.get("InteractivityTimeout", encoding="utf-8")
      if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
      return max(0, int(float(value))) if value not in (None, "") else 0
    except (TypeError, ValueError):
      return 0

  def _interactivity_timeout_label(self) -> str:
    value = self._read_interactivity_timeout()
    for key, seconds in INTERACTIVITY_TIMEOUT_OPTIONS:
      if seconds == value:
        return tr(key)
    return f"{value} s"

  def _show_interactivity_timeout(self):
    self._interactivity_choices = [(tr(key), seconds) for key, seconds in INTERACTIVITY_TIMEOUT_OPTIONS]
    current = self._read_interactivity_timeout()
    if current not in {v for _, v in self._interactivity_choices}:
      self._interactivity_choices.append((f"{current} s", current))
    labels = [label for label, _ in self._interactivity_choices]
    self._interactivity_dialog = MultiOptionDialog(tr("Interactivity Timeout"), labels,
                                                   current=self._interactivity_timeout_label())
    gui_app.set_modal_overlay(self._interactivity_dialog, callback=self._handle_interactivity_timeout)

  def _handle_interactivity_timeout(self, result: int):
    if result == 1 and self._interactivity_dialog is not None and self._interactivity_dialog.selection:
      for label, seconds in self._interactivity_choices:
        if label == self._interactivity_dialog.selection:
          self._params.put("InteractivityTimeout", str(seconds))
          break
    self._interactivity_dialog = None

  def _reset_settings_prompt(self):
    gui_app.set_modal_overlay(
      lambda: confirm_dialog(
        tr("Are you sure you want to reset all sunnypilot settings to default? "
           "Once the settings are reset, there is no going back."),
        tr("Reset"), tr("Cancel")),
      callback=self._reset_settings_first_confirm,
    )

  def _reset_settings_first_confirm(self, result: int):
    if result != 1:
      return
    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("The reset cannot be undone. You have been warned."), tr("Confirm"), tr("Cancel")),
      callback=self._reset_settings_second_confirm,
    )

  def _reset_settings_second_confirm(self, result: int):
    if result != 1:
      return
    try:
      keys = list(self._params.all_keys())
    except Exception:
      keys = []
    for key in keys:
      try:
        self._params.remove(key)
      except Exception:
        pass
    try:
      self._params.put_bool_nonblocking("DoReboot", True)
    except Exception:
      try:
        self._params.put_bool("DoReboot", True)
      except Exception:
        pass
