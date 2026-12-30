"""Steering (Lateral) settings panel ported from sunnypilot's LateralPanel.

Also hosts the auto lane change and blind spot controls that used to live in
their own tab, so lateral-related settings are all in one place.
"""

from __future__ import annotations

import pyray as rl

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, multiple_button_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.bluepilot.ui.lib.bp_actions import full_button_item, value_button_item
from openpilot.bluepilot.ui.lib.bp_widgets import float_item
from openpilot.bluepilot.ui.lib.i18n import tr

MADS_DESC = "Enable the beloved MADS feature. Disable toggle to revert back to stock sunnypilot engagement/disengagement."
MADS_MAIN_CRUISE_DESC = "Note: For vehicles without LFA/LKAS button, disabling this will prevent lateral control engagement."
MADS_UEM_DESC = ("Engage lateral and longitudinal control with cruise control engagement. "
                 "Note: Once lateral control is engaged via UEM, it will remain engaged until it is manually disabled "
                 "via the MADS button or car shut off.")
MADS_STEERING_DESC = ("Choose how Automatic Lane Centering (ALC) behaves after the brake pedal is manually pressed in sunnypilot. "
                      "Remain Active: ALC will remain active when the brake pedal is pressed. "
                      "Pause: ALC will pause when the brake pedal is pressed. "
                      "Disengage: ALC will disengage when the brake pedal is pressed.")
BLINKER_PAUSE_DESC = "Pause lateral control with blinker when traveling below the desired speed selected."
NNLC_DESC = ("Formerly known as \"NNFF\", this replaces the lateral \"torque\" controller, with one using a neural network "
             "trained on each car's (actually, each separate EPS firmware) driving data for increased controls accuracy.")
NNLC_UNAVAILABLE_ANGLE = ("Not available for this vehicle: it uses angle-based steering control, while NNLC only replaces "
                          "the torque-based lateral controller and requires a matching NNLC model for the car's EPS firmware.")
NNLC_UNAVAILABLE_NO_MODEL = ("Not available for this vehicle: no matching NNLC model was found for this car's EPS firmware.")
BLIND_SPOT_DESC = ("Enabling this will display warnings when a vehicle is detected in your blind spot as long as "
                   "your car has BSM supported.")
LANE_CHANGE_TIMER_DESC = ("Set a timer to delay the auto lane change operation when the blinker is used. "
                          "No nudge on the steering wheel is required to auto lane change if a timer is set. Default is Nudge. "
                          "Please use caution when using this feature. Only use the blinker when traffic and road conditions permit.")
LANE_CHANGE_BSM_DESC = ("Toggle to enable a delay timer for seamless lane changes when blind spot monitoring (BSM) detects "
                        "a obstructing vehicle, ensuring safe maneuvering.")

MADS_STEERING_OPTIONS = ("Remain Active", "Pause", "Disengage")
LANE_CHANGE_TIMER_OPTIONS = (
  ("Off", "-1"),
  ("Nudge", "0"),
  ("Nudgeless", "1"),
  ("0.5 s", "2"),
  ("1 s", "3"),
  ("2 s", "4"),
  ("3 s", "5"),
)


def detect_nnlc_support(params: Params | None = None) -> tuple[bool, str]:
  """Return (supported, reason). NNLC only runs on torque-steering cars with a real model."""
  try:
    from cereal import car
    from openpilot.sunnypilot.selfdrive.controls.lib.nnlc.helpers import MOCK_MODEL_PATH, get_nn_model_path

    p = params or Params()
    raw = p.get("CarParamsPersistent")
    if not raw:
      return False, NNLC_UNAVAILABLE_NO_MODEL
    if isinstance(raw, str):
      raw = raw.encode("latin1")
    with car.CarParams.from_bytes(raw) as cp:
      path, name, _ = get_nn_model_path(cp)
      if name == "MOCK" or path == MOCK_MODEL_PATH:
        if cp.steerControlType == car.CarParams.SteerControlType.angle:
          return False, NNLC_UNAVAILABLE_ANGLE
        return False, NNLC_UNAVAILABLE_NO_MODEL
      return True, name
  except Exception:
    return False, NNLC_UNAVAILABLE_NO_MODEL


class SteeringLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._page = "main"
    self._dialog: MultiOptionDialog | None = None
    self._nnlc_supported, self._nnlc_reason = detect_nnlc_support(self._params)
    if not self._nnlc_supported and self._params.get_bool("NeuralNetworkLateralControl"):
      # Clear the misleading no-op toggle on unsupported vehicles.
      self._params.put_bool("NeuralNetworkLateralControl", False)
    self._scrollers = {
      "main": Scroller(self._build_main_items(), line_separator=True, spacing=0),
      "mads": Scroller(self._build_mads_items(), line_separator=True, spacing=0),
    }
    self._scroller = self._scrollers["main"]

  # --- item builders -------------------------------------------------------

  def _toggle(self, key: str, title: str, desc: str, confirm: bool = False, enabled=True) -> ListItem:
    action = ToggleAction(initial_state=self._params.get_bool(key), enabled=enabled)
    if confirm:
      action.callback = lambda a=action, k=key, t=title: self._on_confirm_toggle(a, k, t)
    else:
      action.callback = lambda a=action, k=key: self._params.put_bool(k, a.state)
    return ListItem(title=tr(title), description=tr(desc), action_item=action)

  def _on_confirm_toggle(self, action: ToggleAction, key: str, title: str) -> None:
    want = action.state
    message = tr("Are you sure you want to enable %1?").replace("%1", tr(title)) if want \
      else tr("Are you sure you want to disable %1?").replace("%1", tr(title))

    def _handle(result: int):
      if result == 1:
        self._params.put_bool(key, want)
      else:
        action.set_state(not want)

    gui_app.set_modal_overlay(lambda: confirm_dialog(message, tr("Confirm"), tr("Cancel")), callback=_handle)

  def _build_main_items(self) -> list[Widget]:
    self._blinker_toggle = self._toggle("BlinkerPauseLateralControl", "Pause Lateral Control with Blinker",
                                        BLINKER_PAUSE_DESC)
    is_metric = self._params.get_bool("IsMetric")
    unit = "km/h" if is_metric else "mph"
    try:
      blinker_speed = float(self._params.get("BlinkerMinLateralControlSpeed", encoding="utf-8") or 0)
    except (TypeError, ValueError):
      blinker_speed = 0.0
    self._blinker_speed_item = float_item(
      tr("Pause Lateral Control Speed"), tr(BLINKER_PAUSE_DESC),
      value=blinker_speed, min_val=0, max_val=255, step=5,
      callback=lambda v: self._params.put("BlinkerMinLateralControlSpeed", str(int(round(v)))),
      label_fn=lambda v: f"{int(round(v))} {unit}",
    )
    nnlc_desc = NNLC_DESC if self._nnlc_supported else f"{NNLC_DESC}\n\n{self._nnlc_reason}"
    return [
      self._toggle("Mads", "Modular Assistive Driving System (MADS)", MADS_DESC, confirm=True),
      full_button_item("Customize MADS", callback=lambda: self._set_page("mads")),
      self._blinker_toggle,
      self._blinker_speed_item,
      self._toggle("NeuralNetworkLateralControl", "Neural Network Lateral Control (NNLC)", nnlc_desc,
                   confirm=self._nnlc_supported, enabled=self._nnlc_supported),
      value_button_item(
        tr("Auto Lane Change by Blinker"), lambda: self._lane_change_timer_label(), tr("SELECT"),
        description=tr(LANE_CHANGE_TIMER_DESC), callback=self._show_lane_change_timer,
      ),
      self._toggle("AutoLaneChangeBsmDelay", "Auto Lane Change: Delay with Blind Spot", LANE_CHANGE_BSM_DESC),
      self._toggle("BlindSpot", "Show Blind Spot Warnings", BLIND_SPOT_DESC),
    ]

  def _build_mads_items(self) -> list[Widget]:
    try:
      mode_index = int(self._params.get("MadsSteeringMode", encoding="utf-8") or 0)
    except (TypeError, ValueError):
      mode_index = 0
    mode_index = max(0, min(len(MADS_STEERING_OPTIONS) - 1, mode_index))
    return [
      self._toggle("MadsMainCruiseAllowed", "Toggle with Main Cruise", MADS_MAIN_CRUISE_DESC),
      self._toggle("MadsUnifiedEngagementMode", "Unified Engagement Mode (UEM)", MADS_UEM_DESC),
      multiple_button_item(
        tr("Steering Mode on Brake Pedal"), tr(MADS_STEERING_DESC),
        buttons=[tr(label) for label in MADS_STEERING_OPTIONS],
        selected_index=mode_index, button_width=320,
        callback=lambda idx: self._params.put("MadsSteeringMode", str(idx)),
      ),
    ]

  # --- lane change / blind spot -------------------------------------------

  def _lane_change_timer_label(self) -> str:
    value = self._params.get("AutoLaneChangeTimer", encoding="utf-8")
    if isinstance(value, bytes):
      value = value.decode("utf-8", "replace")
    value = str(value or "0").strip()
    for label, stored in LANE_CHANGE_TIMER_OPTIONS:
      if stored == value:
        return tr(label)
    return tr("Nudge")

  def _show_lane_change_timer(self) -> None:
    labels = [tr(label) for label, _ in LANE_CHANGE_TIMER_OPTIONS]
    self._dialog = MultiOptionDialog(tr("Auto Lane Change by Blinker"), labels,
                                     current=self._lane_change_timer_label())
    gui_app.set_modal_overlay(self._dialog, callback=self._on_lane_change_timer_selected)

  def _on_lane_change_timer_selected(self, result: int) -> None:
    dialog = self._dialog
    self._dialog = None
    if result != 1 or dialog is None or not dialog.selection:
      return
    for label, stored in LANE_CHANGE_TIMER_OPTIONS:
      if tr(label) == dialog.selection:
        self._params.put("AutoLaneChangeTimer", stored)
        break

  # --- navigation / dialogs ------------------------------------------------

  def _set_page(self, page: str) -> None:
    self._page = page
    self._scroller = self._scrollers[page]

  # --- rendering -----------------------------------------------------------

  def _render(self, rect: rl.Rectangle):
    if self._page == "main":
      self._scroller.render(rect)
      return

    back_rect = rl.Rectangle(rect.x, rect.y, 300, 100)
    if gui_button(back_rect, tr("Back"), font_size=46, button_style=ButtonStyle.LIST_ACTION, border_radius=20):
      self._set_page("main")
    self._scroller.render(rl.Rectangle(rect.x, rect.y + 120, rect.width, max(0, rect.height - 120)))
