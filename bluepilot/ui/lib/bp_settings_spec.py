"""Declarative specification of the BluePilot settings panel.

Mirrors the Qt control panel defined by
``selfdrive/ui/bluepilot/menus/bp_dev_2_menu.json`` (5 tabs: Preferences,
Lat. Tuning, Utilities, Debug, Info) plus the extra custom parameters from
``bluepilot/params/params.json`` so nothing that was previously exposed in the
raylib panel disappears.

This module is pure data (plus validation helpers) so it can be imported and
tested outside the raylib UI runtime.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

try:
  from openpilot.bluepilot.ui.lib.model_path_color_bp import PRESET_COLORS
except ImportError:  # local tooling where the checkout is not installed as openpilot
  from bluepilot.ui.lib.model_path_color_bp import PRESET_COLORS
try:
  from openpilot.bluepilot.ui.lib.theme_pack import selector_entries as _theme_pack_entries
except ImportError:
  from bluepilot.ui.lib.theme_pack import selector_entries as _theme_pack_entries

PARAMS_JSON_PATH = "/data/openpilot/bluepilot/params/params.json"

TAB_PREFERENCES = "Preferences"
TAB_TUNING = "Lat. Tuning"
TAB_UTILITIES = "Utilities"
TAB_DEBUG = "Debug"
TAB_INFO = "Info"
TABS = (TAB_PREFERENCES, TAB_TUNING, TAB_UTILITIES, TAB_DEBUG, TAB_INFO)

VEHICLE_OPTIONS = (
  ("Auto Detect", ""),
  ("Ford Bronco Sport (2021-2024)", "FORD_BRONCO_SPORT_MK1"),
  ("Ford Edge (2019-2024)", "FORD_EDGE_MK2"),
  ("Lincoln Nautilus (2019-2024)", "FORD_EDGE_MK2"),
  ("Ford Explorer (2020-2024)", "FORD_EXPLORER_MK6"),
  ("Lincoln Aviator (2020-2024)", "FORD_EXPLORER_MK6"),
  ("Ford Escape (2020-2022)", "FORD_ESCAPE_MK4"),
  ("Lincoln Corsair (2020-2022)", "FORD_ESCAPE_MK4"),
  ("Ford Escape (2023-2025)", "FORD_ESCAPE_MK5"),
  ("Lincoln Corsair (2023-2025)", "FORD_ESCAPE_MK5"),
  ("Ford F-150 (2021-2023)", "FORD_F_150_MK14"),
  ("Ford F-150 Lightning (2022-2025)", "FORD_F_150_LIGHTNING_MK1"),
  ("Ford Expedition (2022-2024)", "FORD_EXPEDITION_MK4"),
  ("Lincoln Navigator (2022-2024)", "FORD_EXPEDITION_MK4"),
  ("Ford Mustang Mach-E (2021-2024)", "FORD_MUSTANG_MACH_E_MK1"),
  ("Ford Maverick 1st Gen", "FORD_MAVERICK_MK1"),
  ("Ford Ranger (2023-2024)", "FORD_RANGER_MK2"),
)

# Same 9 choices as the Qt selection control (includes Rainbow).
PATH_COLOR_OPTIONS = (
  ("Stock", "Stock"),
  ("Rainbow", "Rainbow"),
  ("Blue", "Blue"),
  ("Green", "Green"),
  ("Purple", "Purple"),
  ("Orange", "Orange"),
  ("Red", "Red"),
  ("Cyan", "Cyan"),
  ("Yellow", "Yellow"),
)

# Built-in + user theme packs (see bluepilot/ui/lib/theme_pack.py).
THEME_PACK_OPTIONS = tuple(_theme_pack_entries())

STEERING_WHEEL_STYLE_OPTIONS = (
  ("Comma 4", "0"),
  ("Comma 3X", "1"),
)

DM_STYLE_OPTIONS = (
  ("Comma 4", "0"),
  ("Comma 3X", "1"),
)

CUSTOM_SOUND_OPTIONS = (
  ("Comma 4", "0"),
  ("Comma 3X", "1"),
  ("Tesla", "2"),
)


@dataclass(frozen=True)
class ControlSpec:
  ctype: str  # toggle | float | selection | segmented | command | file_viewer | param_list_viewer | param_viewer | recent_changes
  param: str = ""
  title: str = ""
  desc: str = ""
  hidden: bool = False
  readonly: bool = False
  # float controls
  min_val: float | None = None
  max_val: float | None = None
  increment: float = 0.01
  suffix: str = ""
  # selection / segmented controls: (display name, stored value)
  options: tuple[tuple[str, str], ...] = ()
  # paramValueEquals conditions: every (param, value) pair must match
  requires: tuple[tuple[str, str], ...] = ()
  # command buttons
  command: str = ""
  working_dir: str = ""
  button_text: str = ""
  confirm: bool = False
  confirm_text: str = ""
  confirm_button_text: str = "Run"
  cancel_button_text: str = "Cancel"
  allow_shell: bool = False
  only_on_device: bool = False
  timeout: float = 15.0
  # file viewers / recent changes
  path: str = ""
  header: str = ""


@dataclass(frozen=True)
class GroupSpec:
  title: str
  controls: tuple[ControlSpec, ...]
  reset: bool = False


@dataclass(frozen=True)
class TabSpec:
  name: str
  groups: tuple[GroupSpec, ...]


def _toggle(param: str, title: str, desc: str, **kw) -> ControlSpec:
  return ControlSpec("toggle", param=param, title=title, desc=desc, **kw)


def _float(param: str, title: str, desc: str, min_val: float, max_val: float, increment: float, **kw) -> ControlSpec:
  return ControlSpec("float", param=param, title=title, desc=desc,
                     min_val=min_val, max_val=max_val, increment=increment, **kw)


def _selection(param: str, title: str, desc: str, options, **kw) -> ControlSpec:
  return ControlSpec("selection", param=param, title=title, desc=desc, options=tuple(options), **kw)


def _segmented(param: str, title: str, desc: str, options, **kw) -> ControlSpec:
  return ControlSpec("segmented", param=param, title=title, desc=desc, options=tuple(options), **kw)


def _command(title: str, desc: str, command: str, button_text: str, **kw) -> ControlSpec:
  return ControlSpec("command", title=title, desc=desc, command=command, button_text=button_text, **kw)


def _file_viewer(title: str, desc: str, path: str, button_text: str = "VIEW", header: str = "", **kw) -> ControlSpec:
  return ControlSpec("file_viewer", title=title, desc=desc, path=path, button_text=button_text, header=header, **kw)


TAB_SPECS: tuple[TabSpec, ...] = (
  TabSpec(TAB_PREFERENCES, (
    GroupSpec("System Preferences:", (
      ControlSpec("vehicle_selector", title="Manual Vehicle Selector",
                  desc="Select vehicle to force fingerprint manually."),
      _selection(
        "FordSelectedVehicleModel", "Vehicle Model",
        "Force the fingerprint for the selected vehicle so it exits Dashcam Mode and can drive.",
        VEHICLE_OPTIONS,
      ),
      _toggle(
        "QuietMode", "Quiet Mode - Warnings/Alerts Only",
        "Warnings and alerts only, mute other sounds.",
      ),
      _toggle(
        "FordPrefSupportsHybridDrive", "Vehicle Supports Hybrid Drive",
        "Enable hybrid powertrain data handling for this vehicle.",
      ),
    )),
    GroupSpec("Longitudinal Features:", (
      _toggle(
        "SmartCruiseControlVision", "Smart Cruise Control (Vision)",
        "Predictively slows down before curves using model-predicted lateral acceleration; works with experimental mode.",
      ),
    )),
    GroupSpec("Visual Onroad Preferences:", (
      _toggle(
        "FordPrefShowAnimatedWheelAngle", "Show Animated Steer Angle Icon",
        "Animates Comma icon based on steering angle.",
      ),
      _toggle(
        "ShowBrakeStatus", "Show Brake Status",
        "Changes the speed color to red when the brake is pressed.",
      ),
      _toggle(
        "FordPrefShowRadarLeadOverlay", "Show Radar Lead Vehicle Overlay",
        "Displays radar data lead vehicle overlay.",
      ),
      _segmented(
        "FordPrefRadarOverlaySize", "Radar Lead Vehicle Overlay Size",
        "Adjusts the size of the radar lead vehicle overlay",
        (("Small", "1"), ("Medium", "2"), ("Large", "3"), ("Ex-Large", "4")),
        requires=(("FordPrefShowRadarLeadOverlay", "1"),),
      ),
      _toggle(
        "FordPrefHybridDriveOverlay", "Show Hybrid Electric Data Overlays",
        "Displays hybrid electric vehicle data.",
      ),
      _toggle(
        "FordPrefHybridBatteryOverlay", "Show Hybrid Battery Data Overlays",
        "Displays hybrid battery data.",
      ),
      _segmented(
        "FordPrefHybridDriveGaugeSize", "Hybrid Drive Gauge Size",
        "Adjusts the size of the hybrid drive gauge",
        (("Small", "1"), ("Medium", "2"), ("Large", "3")),
        requires=(("FordPrefHybridDriveOverlay", "1"),),
      ),
      _toggle("ShowGForceMeter", "Show G-Force Meter", "Displays a g-force meter when onroad."),
      _toggle("StandstillTimer", "Show Standstill Timer", "Displays a timer when the vehicle is in standstill."),
      _toggle("ShowStopIndicatorOverlay", "Show Stop Indicator Overlay",
              "Displays a stop indicator overlay when it detects a stop point."),
      _toggle("ShowWideCameraAtLowSpeed", "Show Wide Camera at Low Speed", "Show the wide camera at low speed."),
      _toggle("FordPrefHideSteerSaturatedAlerts", "Hide Steer Saturated Alerts", "Hide steer saturated alerts."),
      _toggle("ShowTurnSignals", "Show Turn Signals", "Display on-screen turn signal indicators."),
      _toggle("ShowBlindspotOverlay", "Show Blindspot Overlay",
              "Show blindspot screen-edge glow and warning indicators."),
      _toggle("BPShowConfidenceBall", "Show Confidence Ball",
              "Show confidence indicator based on model disengage predictions."),
      _toggle("BPShowSteeringArc", "Show Steering Arc (Classic HUD)",
              "Show a steering angle arc on the classic HUD."),
      _toggle("BPAnimateSteeringWheel", "Animate Steering Wheel",
              "Rotate the steering wheel icon with the steering angle."),
      _toggle("ShowTorqueBar", "Show Torque Bar",
              "Display the curved lateral torque bar at the bottom of the driving view."),
      _toggle("BpShowLateralControl", "Show Lateral Control Mode",
              "Show the A/C/OP lateral control mode badge on the steering wheel icon."),
      _selection("BPSteeringWheelIconStyle", "Steering Wheel Icon Style",
                 "Steering wheel icon style used for the onroad engage button.",
                 STEERING_WHEEL_STYLE_OPTIONS),
      _selection("BPDMStylingChoice", "Driver Monitor Icon Style",
                 "Driver monitoring icon style shown onroad.", DM_STYLE_OPTIONS),
    )),
    GroupSpec("Theme & Sound:", (
      _selection("BPThemePack", "Theme Pack",
                 "Road and steering wheel colour theme.",
                 THEME_PACK_OPTIONS),
      _toggle("BPThemeAutoSeasonal", "Auto Seasonal Theme",
              "Automatically use the seasonal theme for today's date."),
      _toggle("BPUseCustomSounds", "Use Custom Engage/Disengage Sounds",
              "Replace the stock engage and disengage sounds with a custom pack."),
      _selection("BPCustSoundsSelection", "Custom Sound Pack",
                 "Engage/disengage sound pack.",
                 CUSTOM_SOUND_OPTIONS,
                 requires=(("BPUseCustomSounds", "1"),)),
    )),
    GroupSpec("Cluster Preferences:", (
      _toggle(
        "FordPrefSendHandsFreeCanMsg", "Show Hands-Free UI (On Supported Vehicles)",
        "Enables hands-free UI for supported vehicles.",
      ),
      _toggle(
        "FordPrefLaneDepartCanMsg", "Send Lane Departure Signals to Vehicle",
        "Send Openpilot lane departure signals for native cluster alerts.",
      ),
      _toggle(
        "FordPrefDriverMonitorCanMsg", "Send Driver Monitor Signals",
        "Send driver monitor notice signals to the vehicle for native cluster alerts.",
      ),
    )),
  )),
  TabSpec(TAB_TUNING, (
    GroupSpec("Lateral Controls:", (
      _toggle(
        "FordPrefHumanTurnDetectionEnable", "Enable Human Turn Detection",
        "Reset steering so you don't fight the wheel making manual turns.",
      ),
      _float(
        "FordPrefHumanTurnAngleDeg", "Human Turn Trigger Angle",
        "Steering angle threshold for detecting a manual turn (degrees). Default 10°.",
        5.0, 45.0, 1.0, suffix="°",
        requires=(("FordPrefHumanTurnDetectionEnable", "1"),),
      ),
      _float(
        "FordPrefHumanTurnHoldFrames", "Human Turn Zero-Torque Hold",
        "Frames to keep resetting steering after releasing the wheel (20 Hz; 10 frames = 0.5 s).",
        0.0, 30.0, 1.0, suffix=" frames",
        requires=(("FordPrefHumanTurnDetectionEnable", "1"),),
      ),
      _float(
        "FordLatTuningLaneChgFactorHigh", "Lane Change Factor High",
        "Adjust lane change curvature aggressiveness (lower = slower).",
        0.0, 1.0, 0.05,
      ),
      _toggle(
        "FordLatTuningTuningCustomProfile", "Use Custom Tuning Profile",
        "Use custom tuning profile for advanced lateral control",
      ),
      _float(
        "FordLatTuningPCBlendRatio_low_C", "Predicted Curvature Blend Ratio Low",
        "Adjust the blend ratio of predicted curvature in straightaways.",
        0.0, 1.0, 0.05,
        requires=(("FordLatTuningTuningCustomProfile", "1"),),
      ),
      _float(
        "FordLatTuningPCBlendRatio_high_C", "Predicted Curvature Blend Ratio High",
        "Adjust the blend ratio of predicted curvature in curves.",
        0.0, 1.0, 0.05,
        requires=(("FordLatTuningTuningCustomProfile", "1"),),
      ),
      _toggle(
        "FordLatTuningEnableLanePositioning", "Enable Advanced Lane Positioning",
        "Allows custom lane positioning and lanefull.",
      ),
      _float(
        "FordLatTuningCustomPathOffset", "In Lane Offset",
        "Adjusts lane position - left (-) / right (+)",
        -0.5, 0.5, 0.01,
        requires=(("FordLatTuningEnableLanePositioning", "1"),),
      ),
      _toggle(
        "FordLatTuningEnableLanefullMode", "Enable Lane Full Mode",
        "Enable Auto Lanefull Mode similar to legacy SunnyPilot",
        requires=(("FordLatTuningEnableLanePositioning", "1"),),
      ),
      _float(
        "FordLatTuningLCPIDGainUI", "Low Curvature PID Gain",
        "Adjust the gain of the PID controller for low curvature",
        0.0, 10.0, 0.1,
        requires=(("FordLatTuningTuningCustomProfile", "1"), ("FordLatTuningEnableLanePositioning", "1")),
      ),
    ), reset=True),
    GroupSpec("Additional Lateral Tuning:", (
      _toggle(
        "FordLatTuningEnableHighCurvatureMode", "Enable High Curvature Mode",
        "Enables dedicated tuning when driving through high curvature curves.",
      ),
      _float(
        "FordLatTuningHCPIDGainUI", "High Curvature PID Gain",
        "Adjust the gain of the PID controller for high curvature.",
        0.0, 5.0, 0.1,
      ),
      _float(
        "FordLatTuningWheelAngleLookupTime", "Wheel Angle Lookup Time",
        "Time window used for wheel angle lookups in lateral tuning.",
        0.0, 0.8, 0.05,
      ),
      _float(
        "FordLatTuningPathOffsetLookupTime", "Path Offset Lookup Time",
        "Time window used for path offset lookups in lateral tuning.",
        0.0, 0.8, 0.05,
      ),
    ), reset=True),
  )),
  TabSpec(TAB_UTILITIES, (
    GroupSpec("Utility Commands:", (
      _command(
        "Test Command", "Test Command",
        'echo "Starting process..." && for i in {1..5}; do echo "[$(date \'+%H:%M:%S\')] Processing batch $i/5..."; sleep 1; echo "  -> Completed subtask $i"; sleep 1; done && echo "All tasks completed successfully!"',
        "Test Command",
        working_dir="/data/openpilot", confirm=True,
        confirm_text="Are you sure you want to run this command?",
        confirm_button_text="Run", cancel_button_text="Cancel",
        allow_shell=True, timeout=20.0,
      ),
      _command(
        "Install Comma Utility", "Install Comma Utility",
        "wget https://raw.githubusercontent.com/tonesto7/op-utilities/main/CommaUtility.sh && chmod +x /data/CommaUtility.sh",
        "Install",
        working_dir="/data", confirm=False, allow_shell=True, only_on_device=True, timeout=60.0,
      ),
      _file_viewer(
        "Recent Crashes", "View the crashes file",
        "/data/community/crashes/error.txt", "View Error",
      ),
      _file_viewer(
        "BluePilot Log", "View the BluePilot log",
        "/data/logs/bp_logger/bluepilot.log", "View Log",
      ),
      _command(
        "Get Network Info", "Get network info using ifconfig",
        "ifconfig", "Get Info", working_dir="/data/openpilot",
      ),
      _command(
        "Joystick Control", "Joystick Control",
        "python3 joystick_control.py", "Start Joystick",
        working_dir="/data/openpilot/tools/joystick", confirm=True,
        confirm_text="Are you sure you want to start Joystick Control?",
        confirm_button_text="Start", cancel_button_text="Cancel",
        only_on_device=True, timeout=3600.0,
      ),
      _command(
        "View Launch Log", "View the launch log",
        "tail -n 200 /tmp/launch_log", "View Log", working_dir="/data/openpilot",
      ),
      _toggle("GsmMetered", "GSM Metered Mode Enabled", "Toggle GSM metered mode"),
      _toggle("DisableUpdates", "Disable Updates", "Toggle Disable Updates"),
      _command(
        "Test Force Update (Dry Run)", "Simulate force update without changes",
        "/data/openpilot/scripts/force_branch_update.sh --test bp-5.0-beta", "Test Update",
        working_dir="/data/openpilot", confirm=False, only_on_device=True, timeout=120.0,
      ),
      _command(
        "Force Update to bp-5.0-beta",
        "Force update by cloning fresh bp-5.0-beta branch. Replaces /data/openpilot with automatic rollback on failure. Reboot required after completion.",
        "/data/openpilot/scripts/force_branch_update.sh bp-5.0-beta", "Force Update",
        working_dir="/data/openpilot", confirm=True,
        confirm_text="This will force update to bp-5.0-beta by cloning a fresh copy. Your device will need to reboot after the update completes. Continue?",
        confirm_button_text="Yes, Force Update", cancel_button_text="Cancel",
        only_on_device=True, timeout=300.0,
      ),
    )),
  )),
  TabSpec(TAB_DEBUG, (
    GroupSpec("Parameter Viewer", (
      ControlSpec("param_list_viewer", title="All Parameters", desc="View all available parameters in the system",
                  button_text="VIEW"),
      ControlSpec("param_viewer", param="LiveParameters", title="Live Parameters", desc="Displays live parameters",
                  button_text="VIEW"),
      ControlSpec("model_viewer", title="Model Data Viewer", desc="Live modelV2 diagnostics (2 Hz)",
                  button_text="VIEW"),
    )),
    GroupSpec("Debug Preferences:", (
      _toggle(
        "FordPrefEnableDebugLogs", "Enable Debug Logging",
        "Enable this to collect more detailed logs for the route.",
      ),
      _toggle(
        "BPUIDebugLog", "Enable UI Debug Logging",
        "Log onroad UI overlay visibility/state transitions to the swaglog.",
      ),
      _toggle(
        "BPStartupProfile", "Startup Profiling",
        "Log UI startup phase timings to the swaglog.",
      ),
      _toggle(
        "BPRenderProfile", "Render Profiling",
        "Log average/max frame render time every 5 seconds while onroad.",
      ),
    )),
    GroupSpec("System Status", (
      _toggle("EnableBluepilotRlogUploader", "Enable BluePilot rlog Uploader",
              "Disabled in params.json. Reserved for development data collection.", readonly=True),
      _toggle("FordPrefHevDataAvailable", "HEV Data Available",
              "Read-only flag set when hybrid vehicle data is present.", readonly=True),
      _toggle("FordPrefHevBattDataAvailable", "HEV Battery Data Available",
              "Read-only flag set when hybrid battery data is present.", readonly=True),
      _toggle("LaneLineCalibrationRequired", "Lane Line Calibration Required",
              "Read-only flag raised when lane line calibration is needed.", readonly=True),
      ControlSpec("text", param="BPLastSeenVersion", title="Last Seen BluePilot Version",
                  desc="Version recorded by the BluePilot updater.", readonly=True),
    )),
  )),
  TabSpec(TAB_INFO, (
    GroupSpec("Info:", (
      _file_viewer(
        "BluePilot Changelog", "View the latest changes and updates for BluePilot",
        "CHANGELOGS_BP.md", "VIEW", header="BluePilot Changelog",
      ),
      ControlSpec("recent_changes", title="Recent Changes",
                  desc="View recent changes and updates for the current version", button_text="VIEW"),
    )),
  )),
)

TABS_BY_NAME = {tab.name: tab for tab in TAB_SPECS}
ALL_CONTROLS: tuple[ControlSpec, ...] = tuple(c for tab in TAB_SPECS for g in tab.groups for c in g.controls)
PARAM_CONTROLS: tuple[ControlSpec, ...] = tuple(
  c for c in ALL_CONTROLS if c.param and c.ctype in ("toggle", "float", "selection", "segmented", "text")
)

# System parameters (registered in common/params_keys.h) that are not declared
# in bluepilot/params/params.json.
SYSTEM_PARAMS = frozenset({
  "QuietMode", "GsmMetered", "DisableUpdates", "BlindSpot", "LiveParameters",
  "BPLastSeenVersion",
})


def encode_bool(value: bool) -> str:
  """Match bp_params.get_param_value(), which treats '1' as True."""
  return "1" if value else "0"


def decode_bool(raw: str | bytes | None) -> bool:
  if isinstance(raw, bytes):
    raw = raw.decode("utf-8", errors="replace")
  return raw is not None and (raw == "1" or str(raw).lower() in ("true", "yes"))


def params_json_path() -> str:
  if os.path.isfile(PARAMS_JSON_PATH):
    return PARAMS_JSON_PATH
  # Allow local tooling / tests to resolve relative to this package.
  return os.path.join(os.path.dirname(__file__), "..", "..", "params", "params.json")


def load_params_json() -> dict:
  with open(params_json_path(), encoding="utf-8") as f:
    return json.load(f)


def load_param_defaults() -> dict[str, str]:
  """Map every custom param name to its default as a Params string."""
  defaults: dict[str, str] = {}
  try:
    for p in load_params_json().get("params", []):
      name = p.get("name")
      if not name:
        continue
      if p.get("type") == "bool":
        defaults[name] = encode_bool(bool(p.get("default", False)))
      else:
        default = p.get("default", "")
        defaults[name] = "" if default is None else str(default)
  except (OSError, ValueError, KeyError):
    pass
  # Aliases / system params that only exist in params_keys.h.
  defaults.setdefault("BlindSpot", "1")
  defaults.setdefault("QuietMode", "0")
  defaults.setdefault("GsmMetered", "0")
  defaults.setdefault("DisableUpdates", "0")
  defaults.setdefault("CustomModelPathColor", "Stock")
  defaults.setdefault("FordPrefRadarOverlaySize", "1")
  defaults.setdefault("FordPrefHybridDriveGaugeSize", "1")
  defaults.setdefault("BPSteeringWheelIconStyle", "1")
  defaults.setdefault("BPDMStylingChoice", "1")
  defaults.setdefault("BPCustSoundsSelection", "0")
  defaults.setdefault("BPThemePack", "Stock")
  return defaults


def validate_spec() -> tuple[list[str], list[str]]:
  """Return (missing_from_spec, extra_in_spec) against params.json."""
  declared = {p["name"] for p in load_params_json().get("params", [])}
  spec_names = {c.param for c in PARAM_CONTROLS}
  return sorted(declared - spec_names), sorted(spec_names - declared - SYSTEM_PARAMS)
