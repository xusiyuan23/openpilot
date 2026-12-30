from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, multiple_button_item, button_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.common.params import Params
from openpilot.sunnypilot.selfdrive.controls.lib.vibe_personality import vibe_config as vc
from openpilot.bluepilot.ui.lib.bp_widgets import float_item
from openpilot.bluepilot.ui.lib.model_path_color_bp import (
  PARAM_KEY as MODEL_PATH_COLOR_PARAM,
  PRESET_COLORS,
  model_path_color_label,
  normalize_model_path_color,
)
from openpilot.bluepilot.ui.lib.i18n import tr

MODEL_PATH_COLOR_PRESETS = list(PRESET_COLORS)

# Description constants
DESCRIPTIONS = {
  "OpenpilotEnabledToggle": (
    "Use the openpilot system for adaptive cruise control and lane keep driver assistance. " +
    "Your attention is required at all times to use this feature."
  ),
  "DisengageOnAccelerator": "When enabled, pressing the accelerator pedal will disengage openpilot.",
  "LongitudinalPersonality": (
    "Standard is recommended. In aggressive mode, openpilot will follow lead cars closer and be more aggressive with the gas and brake. " +
    "In relaxed mode openpilot will stay further away from lead cars. On supported cars, you can cycle through these personalities with " +
    "your steering wheel distance button."
  ),
  "IsLdwEnabled": (
    "Receive alerts to steer back into the lane when your vehicle drifts over a detected lane line " +
    "without a turn signal activated while driving over 31 mph (50 km/h)."
  ),
  "AlwaysOnDM": "Enable driver monitoring even when openpilot is not engaged.",
  'RecordFront': "Upload data from the driver facing camera and help improve the driver monitoring algorithm.",
  "IsMetric": "Display speed in km/h instead of mph.",
  "RecordAudio": "Record and store microphone audio while driving. The audio will be included in the dashcam video in comma connect.",
  "DynamicExperimentalControl": "Enable toggle to allow the model to determine when to use sunnypilot ACC or sunnypilot End to End Longitudinal.",
  "CustomAccIncrementsEnabled": "Enable custom Short & Long press increments for cruise speed increase/decrease.",
  "AccelPersonality": (
    "Normal is recommended. In sport mode, sunnypilot will provide aggressive acceleration for a dynamic driving experience. "
    "In eco mode, sunnypilot will apply smoother and more relaxed acceleration. On supported cars, you can cycle through these "
    "acceleration personality within Onroad Settings on the driving screen.\n\n"
    "Requires Vibe Personality Controller and Vibe Acceleration Personality to be enabled; otherwise this setting has no effect."
  ),
  "VibePersonalityEnabled": (
    "Master switch for the Vibe personality system. When off, the Vibe Acceleration and Following Distance toggles do nothing "
    "and stock longitudinal behavior is used.\n\n"
    "When on, acceleration behavior (Eco/Normal/Sport) and following distance/braking (Relaxed/Standard/Aggressive) can be "
    "controlled independently."
  ),
  "VibeAccelPersonalityEnabled": (
    "Requires Vibe Personality Controller.\n\n"
    "Controls acceleration behavior: Eco (efficient), Normal (balanced), Sport (responsive) from Acceleration Personality, "
    "and the braking limit from Driving Personality. Only affects ACC (non-End-to-End) acceleration limits."
  ),
  "VibeFollowPersonalityEnabled": (
    "Requires Vibe Personality Controller.\n\n"
    "Overrides the following time gap using Driving Personality or the dedicated Following Gap Personality: "
    "Relaxed 1.40 s, Standard 1.35 s, Aggressive 1.20 s by default (stock gaps are Relaxed 1.75 s, Standard 1.45 s, "
    "Aggressive 1.25 s). The low/high speed gaps are adjustable below."
  ),
  "VibeFollowGapPersonality": (
    "Following gap personality used when Following Distance Personality is enabled. Each personality keeps its own "
    "low-speed and high-speed time gaps, which can be adjusted with the +/- buttons below."
  ),
  "VibeBrakeLimit": (
    "Braking deceleration limit for the selected Driving Personality (m/s²). More negative means stronger braking. "
    "Used when Vibe Acceleration Personality is enabled."
  ),
  "VibeFollowGapLow": (
    "Following time gap at low speed (up to 19.7 m/s) for the selected Following Gap Personality, in seconds."
  ),
  "VibeFollowGapHigh": (
    "Following time gap at high speed (22.2 m/s and above) for the selected Following Gap Personality, in seconds."
  ),
  "VibeAccelRef": (
    "Maximum acceleration at 9 m/s for the selected Acceleration Personality (m/s²). The rest of the acceleration "
    "curve is scaled proportionally."
  ),
}

CHEVRON_INFO_DESC = ("Display useful metrics below the chevron that tracks the lead car (only applicable to cars with "
                     "openpilot longitudinal control).")
CHEVRON_OPTIONS = ("Off", "Distance", "Speed", "Time", "All")

PERSONALITY_LABELS = ("Aggressive", "Standard", "Relaxed")
ACCEL_PERSONALITY_LABELS = ("Sport", "Normal", "Eco")


class TogglesLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._dialog: MultiOptionDialog | None = None
    self._vibe_master = self._params.get_bool("VibePersonalityEnabled")
    self._vibe_accel = self._params.get_bool("VibeAccelPersonalityEnabled")
    self._vibe_follow = self._params.get_bool("VibeFollowPersonalityEnabled")
    self._brake_item = None
    self._follow_low_item = None
    self._follow_high_item = None
    self._accel_ref_item = None
    self._scroller = Scroller(self._build_items(), line_separator=True, spacing=0)
    self._last_long_idx = self._personality_index("LongitudinalPersonality", 1)
    self._last_follow_idx = vc.follow_personality(self._params, self._last_long_idx)
    self._last_accel_idx = self._personality_index("AccelPersonality", 1)

  def _toggle_item(self, key: str, title: str, desc: str, icon: str = "", enabled=True, on_change=None) -> ListItem:
    action = ToggleAction(initial_state=self._params.get_bool(key), enabled=enabled)

    def _callback(a=action, k=key):
      self._params.put_bool(k, a.state)
      if on_change is not None:
        on_change(a.state)

    action.callback = _callback
    return ListItem(title=tr(title), description=tr(desc), action_item=action, icon=icon)

  def _personality_index(self, key: str, default: int = 1) -> int:
    try:
      raw = self._params.get(key, encoding="utf-8")
      if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
      value = default if raw in (None, "") else int(raw)
    except (TypeError, ValueError):
      value = default
    return max(0, min(2, value))

  def _follow_personality_index(self) -> int:
    return vc.follow_personality(self._params, self._personality_index("LongitudinalPersonality", 1))

  def _build_items(self):
    selected_index = self._personality_index("LongitudinalPersonality", 1)
    accel_index = self._personality_index("AccelPersonality", 1)
    follow_index = self._follow_personality_index()

    return [
      self._toggle_item("OpenpilotEnabledToggle", "Enable openpilot", DESCRIPTIONS["OpenpilotEnabledToggle"],
                        icon="chffr_wheel.png"),
      self._toggle_item("ExperimentalMode", "Experimental Mode", "", icon="experimental_white.png"),
      self._toggle_item("DynamicExperimentalControl", "Enable Dynamic Experimental Control",
                        DESCRIPTIONS["DynamicExperimentalControl"], icon="experimental_white.png"),
      self._toggle_item("DisengageOnAccelerator", "Disengage on Accelerator Pedal",
                        DESCRIPTIONS["DisengageOnAccelerator"], icon="disengage_on_accelerator.png"),
      multiple_button_item(
        tr("Driving Personality"),
        tr(DESCRIPTIONS["LongitudinalPersonality"]),
        buttons=[tr(x) for x in PERSONALITY_LABELS],
        button_width=255,
        callback=self._set_longitudinal_personality,
        selected_index=selected_index,
        icon="speed_limit.png"
      ),
      self._build_brake_limit_item(),
      multiple_button_item(
        tr("Acceleration Personality"),
        tr(DESCRIPTIONS["AccelPersonality"]),
        buttons=[tr(x) for x in ACCEL_PERSONALITY_LABELS],
        button_width=255,
        callback=self._set_accel_personality,
        selected_index=accel_index,
        icon="speed_limit.png",
        enabled=lambda: self._vibe_master and self._vibe_accel,
      ),
      self._build_accel_ref_item(),
      self._toggle_item("VibePersonalityEnabled", "Vibe Personality Controller",
                        DESCRIPTIONS["VibePersonalityEnabled"], icon="experimental_white.png",
                        on_change=lambda state: setattr(self, "_vibe_master", state)),
      self._toggle_item("VibeAccelPersonalityEnabled", "Vibe Acceleration Personality",
                        DESCRIPTIONS["VibeAccelPersonalityEnabled"], icon="speed_limit.png",
                        enabled=lambda: self._vibe_master,
                        on_change=lambda state: setattr(self, "_vibe_accel", state)),
      self._toggle_item("VibeFollowPersonalityEnabled", "Following Distance Personality",
                        DESCRIPTIONS["VibeFollowPersonalityEnabled"], icon="speed_limit.png",
                        enabled=lambda: self._vibe_master,
                        on_change=lambda state: setattr(self, "_vibe_follow", state)),
      multiple_button_item(
        tr("Following Gap Personality"),
        tr(DESCRIPTIONS["VibeFollowGapPersonality"]),
        buttons=[tr(x) for x in PERSONALITY_LABELS],
        button_width=255,
        callback=self._set_follow_personality,
        selected_index=follow_index,
        icon="speed_limit.png",
        enabled=lambda: self._vibe_master and self._vibe_follow,
      ),
      self._follow_gap_item(high=False),
      self._follow_gap_item(high=True),
      self._toggle_item("IsLdwEnabled", "Enable Lane Departure Warnings", DESCRIPTIONS["IsLdwEnabled"],
                        icon="warning.png"),
      self._toggle_item("AlwaysOnDM", "Always-On Driver Monitoring", DESCRIPTIONS["AlwaysOnDM"],
                        icon="monitoring.png"),
      self._toggle_item("RecordFront", "Record and Upload Driver Camera", DESCRIPTIONS["RecordFront"],
                        icon="monitoring.png"),
      self._toggle_item("RecordAudio", "Record Microphone Audio", DESCRIPTIONS["RecordAudio"],
                        icon="microphone.png"),
      self._toggle_item("IsMetric", "Use Metric System", DESCRIPTIONS["IsMetric"], icon="monitoring.png"),
      # Merged from the former Cruise tab (Dynamic Experimental Control is already above).
      self._toggle_item("CustomAccIncrementsEnabled", "Custom ACC Speed Increments",
                        DESCRIPTIONS["CustomAccIncrementsEnabled"], icon="speed_limit.png"),
      self._acc_short_item(),
      self._acc_long_item(),
      # Merged from the former Visuals tab.
      multiple_button_item(
        tr("Display Metrics Below Chevron"), tr(CHEVRON_INFO_DESC),
        buttons=[tr(label) for label in CHEVRON_OPTIONS],
        selected_index=self._chevron_index(), button_width=190,
        callback=lambda idx: self._params.put("ChevronInfo", str(idx)),
        icon="experimental_white.png",
      ),
      # BluePilot: model path color presets (ported onto the 4.0 raylib UI)
      button_item(
        tr("Model Path Color"),
        lambda: self._model_path_color_label(),
        tr("Choose the BluePilot model path color, or Stock for throttle-based coloring."),
        callback=self._show_model_path_color,
        icon="chffr_wheel.png",
      ),
    ]

  @staticmethod
  def _read_number(params: Params, key: str, default: float) -> float:
    try:
      value = params.get(key, encoding="utf-8")
      if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
      return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
      return default

  def _acc_short_item(self):
    item = float_item(
      tr("Short Press"), tr(DESCRIPTIONS["CustomAccIncrementsEnabled"]),
      value=self._read_number(self._params, "CustomAccShortPressIncrement", 1.0),
      min_val=1, max_val=10, step=1,
      callback=lambda v: self._params.put("CustomAccShortPressIncrement", str(int(round(v)))),
      label_fn=lambda v: f"{int(round(v))} (Default)" if int(round(v)) == 1 else str(int(round(v))),
    )
    item.set_visible(lambda: self._params.get_bool("CustomAccIncrementsEnabled"))
    return item

  def _acc_long_item(self):
    item = float_item(
      tr("Long Press"), tr(DESCRIPTIONS["CustomAccIncrementsEnabled"]),
      value=self._read_number(self._params, "CustomAccLongPressIncrement", 5.0),
      min_val=1, max_val=10, step=1,
      callback=lambda v: self._params.put("CustomAccLongPressIncrement", str(int(round(v)))),
      label_fn=lambda v: f"{int(round(v))} (Default)" if int(round(v)) == 5 else str(int(round(v))),
    )
    item.set_visible(lambda: self._params.get_bool("CustomAccIncrementsEnabled"))
    return item

  def _build_brake_limit_item(self):
    item = float_item(
      tr("Braking Limit"),
      tr(DESCRIPTIONS["VibeBrakeLimit"]),
      value=vc.brake_limit(self._params, self._personality_index("LongitudinalPersonality", 1)),
      min_val=vc.BRAKE_RANGE[0], max_val=vc.BRAKE_RANGE[1], step=vc.BRAKE_STEP,
      callback=self._set_brake_limit,
      label_fn=lambda v: f"{v:.2f} m/s^2",
    )
    item.set_visible(lambda: self._vibe_master and self._vibe_accel)
    self._brake_item = item
    return item

  def _build_accel_ref_item(self):
    item = float_item(
      tr("Max Acceleration"),
      tr(DESCRIPTIONS["VibeAccelRef"]),
      value=vc.accel_reference(self._params, self._personality_index("AccelPersonality", 1)),
      min_val=vc.ACCEL_RANGE[0], max_val=vc.ACCEL_RANGE[1], step=vc.ACCEL_STEP,
      callback=self._set_accel_reference,
      label_fn=lambda v: f"{v:.2f} m/s^2",
    )
    item.set_visible(lambda: self._vibe_master and self._vibe_accel)
    self._accel_ref_item = item
    return item

  def _follow_gap_item(self, high: bool):
    idx = self._follow_personality_index()
    low_val, high_val = vc.follow_times(self._params, idx)
    title = tr("Following Gap (High Speed)") if high else tr("Following Gap (Low Speed)")
    desc = tr(DESCRIPTIONS["VibeFollowGapHigh"] if high else DESCRIPTIONS["VibeFollowGapLow"])
    item = float_item(
      title, desc,
      value=high_val if high else low_val,
      min_val=vc.FOLLOW_RANGE[0], max_val=vc.FOLLOW_RANGE[1], step=vc.FOLLOW_STEP,
      callback=(self._set_follow_gap_high if high else self._set_follow_gap_low),
      label_fn=lambda v: f"{v:.2f} s",
    )
    item.set_visible(lambda: self._vibe_master and self._vibe_follow)
    if high:
      self._follow_high_item = item
    else:
      self._follow_low_item = item
    return item

  def _set_brake_limit(self, value: float):
    idx = self._personality_index("LongitudinalPersonality", 1)
    self._params.put(vc.BRAKE_KEYS.get(idx, vc.BRAKE_KEYS[1]), f"{round(value, 2):.2f}")

  def _set_accel_reference(self, value: float):
    idx = self._personality_index("AccelPersonality", 1)
    self._params.put(vc.ACCEL_KEYS.get(idx, vc.ACCEL_KEYS[1]), f"{round(value, 2):.2f}")

  def _set_follow_gap(self, value: float, high: bool):
    idx = self._follow_personality_index()
    keys = vc.FOLLOW_KEYS.get(idx, vc.FOLLOW_KEYS[1])
    self._params.put(keys[1 if high else 0], f"{round(value, 2):.2f}")

  def _set_follow_gap_low(self, value: float):
    self._set_follow_gap(value, high=False)

  def _set_follow_gap_high(self, value: float):
    self._set_follow_gap(value, high=True)

  def _set_follow_personality(self, button_index: int):
    self._params.put(vc.FOLLOW_PERSONALITY_PARAM, str(button_index))

  def _sync_tuning_items(self):
    long_idx = self._personality_index("LongitudinalPersonality", 1)
    if long_idx != self._last_long_idx:
      self._last_long_idx = long_idx
      if self._brake_item is not None:
        self._brake_item.action_item.value = vc.brake_limit(self._params, long_idx)

    follow_idx = self._follow_personality_index()
    if follow_idx != self._last_follow_idx:
      self._last_follow_idx = follow_idx
      low_val, high_val = vc.follow_times(self._params, follow_idx)
      if self._follow_low_item is not None:
        self._follow_low_item.action_item.value = low_val
      if self._follow_high_item is not None:
        self._follow_high_item.action_item.value = high_val

    accel_idx = self._personality_index("AccelPersonality", 1)
    if accel_idx != self._last_accel_idx:
      self._last_accel_idx = accel_idx
      if self._accel_ref_item is not None:
        self._accel_ref_item.action_item.value = vc.accel_reference(self._params, accel_idx)

  def _update_state(self):
    self._sync_tuning_items()

  def _chevron_index(self) -> int:
    try:
      chevron = int(self._params.get("ChevronInfo", encoding="utf-8") or 0)
    except (TypeError, ValueError):
      chevron = 0
    return max(0, min(len(CHEVRON_OPTIONS) - 1, chevron))

  def _render(self, rect):
    self._scroller.render(rect)

  def _set_longitudinal_personality(self, button_index: int):
    self._params.put("LongitudinalPersonality", str(button_index))

  def _set_accel_personality(self, button_index: int):
    self._params.put("AccelPersonality", str(button_index))

  def _model_path_color_label(self) -> str:
    return tr(model_path_color_label(self._params.get(MODEL_PATH_COLOR_PARAM)))

  def _show_model_path_color(self):
    self._dialog = MultiOptionDialog(tr("Model Path Color"), [tr(x) for x in MODEL_PATH_COLOR_PRESETS],
                                     current=self._model_path_color_label())
    gui_app.set_modal_overlay(self._dialog, callback=self._handle_model_path_color)

  def _handle_model_path_color(self, result: int):
    if result == 1 and self._dialog is not None and self._dialog.selection:
      for preset in MODEL_PATH_COLOR_PRESETS:
        if tr(preset) == self._dialog.selection:
          self._params.put(MODEL_PATH_COLOR_PARAM, normalize_model_path_color(preset))
          break
    self._dialog = None
