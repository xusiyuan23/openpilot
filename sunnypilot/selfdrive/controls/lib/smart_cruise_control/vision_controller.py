"""Predictive curve slowdown controller.

Trimmed port of sunnypilot/bp-7.1 ``SmartCruiseControlVision`` for bp-4.0.
It uses the model's predicted orientation-rate and velocity profile to predict
lateral acceleration ahead, then gently reduces the speed target / acceleration
before entering a curve, holds a comfortable acceleration through the turn and
recovers afterwards.

Unlike bp-7.1 this implementation does not depend on ``LongitudinalPlanSP``
messages.  State lives inside the controller and is consumed directly by the
bp-4.0 ``LongitudinalPlanner``.
"""

from __future__ import annotations

from enum import IntEnum

import numpy as np

from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.car.cruise import V_CRUISE_UNSET

from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control import MIN_V


class VisionState(IntEnum):
  disabled = 0
  enabled = 1
  overriding = 2
  entering = 3
  turning = 4
  leaving = 5


ACTIVE_STATES = (VisionState.entering, VisionState.turning, VisionState.leaving)
ENABLED_STATES = (VisionState.enabled, VisionState.overriding, *ACTIVE_STATES)

_ENTERING_PRED_LAT_ACC_TH = 1.3   # Predicted Lat Acc threshold to trigger entering turn state.
_ABORT_ENTERING_PRED_LAT_ACC_TH = 1.1  # Predicted Lat Acc threshold to abort entering state if speed drops.

_TURNING_LAT_ACC_TH = 1.6   # Lat Acc threshold to trigger turning state.

_LEAVING_LAT_ACC_TH = 1.3   # Lat Acc threshold to trigger leaving turn state.
_FINISH_LAT_ACC_TH = 1.1    # Lat Acc threshold to trigger the end of the turn cycle.

_A_LAT_REG_MAX = 2.0        # Maximum lateral acceleration
_NO_OVERSHOOT_TIME_HORIZON = 4.0  # s. Time to use for velocity desired based on a_target when not overshooting.

# Lookup table for the minimum smooth deceleration during the ENTERING state
# depending on the actual maximum absolute lateral acceleration predicted on the turn ahead.
_ENTERING_SMOOTH_DECEL_V = [-0.2, -1.0]  # min decel value allowed on ENTERING state
_ENTERING_SMOOTH_DECEL_BP = [1.3, 3.0]   # absolute value of lat acc ahead

# Lookup table for the acceleration for the TURNING state
# depending on the current lateral acceleration of the vehicle.
_TURNING_ACC_V = [0.5, 0.0, -0.4]  # acc value
_TURNING_ACC_BP = [1.5, 2.3, 3.0]  # absolute value of current lat acc

_LEAVING_ACC = 0.5  # Conformable acceleration to regain speed while leaving a turn.

PARAMS_UPDATE_FRAMES = max(1, int(round(1.0 / DT_MDL)))  # ~1 s at 20 Hz planner rate
PARAM_KEY = "SmartCruiseControlVision"
V_TARGET_IDLE = 1e9


class SmartCruiseControlVision:
  v_target: float = V_TARGET_IDLE
  a_target: float = 0.0
  v_ego: float = 0.0
  a_ego: float = 0.0
  output_v_target: float = float(V_CRUISE_UNSET)
  output_a_target: float = 0.0

  def __init__(self, params=None):
    self.params = params or Params()
    self.frame = 0
    self.long_enabled = False
    self.long_override = False
    self.is_enabled = False
    self.is_active = False
    self.enabled = True
    self._read_enabled()
    self.v_cruise_setpoint = 0.0

    self.state = VisionState.disabled
    self.current_lat_acc = 0.0
    self.max_pred_lat_acc = 0.0

  def _read_enabled(self) -> None:
    try:
      self.enabled = bool(self.params.get_bool(PARAM_KEY))
    except Exception:
      # Key may not be registered yet (e.g. first boot before params.json
      # registration): fall back to enabled so the feature works out of the box.
      self.enabled = True

  def reset(self) -> None:
    """Reset the turn state machine, e.g. after a transient model failure."""
    self.state = VisionState.disabled
    self.is_enabled = False
    self.is_active = False
    self.a_target = 0.0
    self.v_target = V_TARGET_IDLE
    self.output_v_target = float(V_CRUISE_UNSET)
    self.output_a_target = 0.0
    self.current_lat_acc = 0.0
    self.max_pred_lat_acc = 0.0

  def get_a_target_from_control(self) -> float:
    return self.a_target

  def get_v_target_from_control(self) -> float:
    if self.is_active:
      return max(self.v_target, MIN_V) + self.a_target * _NO_OVERSHOOT_TIME_HORIZON
    return float(V_CRUISE_UNSET)

  def _update_params(self) -> None:
    if self.frame % PARAMS_UPDATE_FRAMES == 0:
      self._read_enabled()

  def _update_calculations(self, sm) -> None:
    if not self.long_enabled:
      return

    try:
      # controlsState.curvature is the vehicle's current curvature (1/m).
      curvature = float(getattr(sm['controlsState'], 'curvature', 0.0) or 0.0)
    except Exception:
      curvature = 0.0
    self.current_lat_acc = self.v_ego ** 2 * abs(curvature)

    try:
      rate_plan = np.abs(np.asarray(sm['modelV2'].orientationRate.z, dtype=float))
      vel_plan = np.asarray(sm['modelV2'].velocity.x, dtype=float)
      n = min(rate_plan.size, vel_plan.size)
      if n > 0:
        predicted_lat_accels = rate_plan[:n] * vel_plan[:n]
        predicted_lat_accels = predicted_lat_accels[np.isfinite(predicted_lat_accels)]
      else:
        predicted_lat_accels = np.empty(0)
      self.max_pred_lat_acc = float(np.percentile(predicted_lat_accels, 97)) if predicted_lat_accels.size else 0.0
    except Exception:
      self.max_pred_lat_acc = 0.0

    # Get the target velocity for the maximum curve while predicting max lateral accel.
    v_ego = max(self.v_ego, 0.1)
    if self.max_pred_lat_acc > 1e-3:
      max_curve = self.max_pred_lat_acc / (v_ego ** 2)
      self.v_target = float(np.sqrt(_A_LAT_REG_MAX / max(max_curve, 1e-6)))
    else:
      self.v_target = V_TARGET_IDLE

  def _update_state_machine(self) -> tuple[bool, bool]:
    # ENABLED, ENTERING, TURNING, LEAVING, OVERRIDING
    if self.state != VisionState.disabled:
      # longitudinal and feature disable always have priority in a non-disabled state
      if not self.long_enabled or not self.enabled:
        self.state = VisionState.disabled
      elif self.long_override:
        self.state = VisionState.overriding
      else:
        if self.state == VisionState.enabled:
          # Do not enter a turn control cycle if the speed is low.
          if self.v_ego <= MIN_V:
            pass
          elif self.max_pred_lat_acc >= _ENTERING_PRED_LAT_ACC_TH:
            self.state = VisionState.entering
        elif self.state == VisionState.overriding:
          if not self.long_override:
            self.state = VisionState.enabled
        elif self.state == VisionState.entering:
          if self.current_lat_acc >= _TURNING_LAT_ACC_TH:
            self.state = VisionState.turning
          elif self.max_pred_lat_acc < _ABORT_ENTERING_PRED_LAT_ACC_TH:
            self.state = VisionState.enabled
        elif self.state == VisionState.turning:
          if self.current_lat_acc <= _LEAVING_LAT_ACC_TH:
            self.state = VisionState.leaving
        elif self.state == VisionState.leaving:
          if self.current_lat_acc >= _TURNING_LAT_ACC_TH:
            self.state = VisionState.turning
          elif self.current_lat_acc < _FINISH_LAT_ACC_TH:
            self.state = VisionState.enabled

    elif self.state == VisionState.disabled:
      if self.long_enabled and self.enabled:
        if self.long_override:
          self.state = VisionState.overriding
        else:
          self.state = VisionState.enabled

    enabled = self.state in ENABLED_STATES
    active = self.state in ACTIVE_STATES
    return enabled, active

  def _update_solution(self) -> float:
    if self.state not in ACTIVE_STATES:
      a_target = self.a_ego
    elif self.state == VisionState.entering:
      a_target = np.interp(self.max_pred_lat_acc, _ENTERING_SMOOTH_DECEL_BP, _ENTERING_SMOOTH_DECEL_V)
    elif self.state == VisionState.turning:
      a_target = np.interp(self.current_lat_acc, _TURNING_ACC_BP, _TURNING_ACC_V)
    elif self.state == VisionState.leaving:
      a_target = _LEAVING_ACC
    else:
      a_target = self.a_ego
    return float(a_target)

  def update(self, sm, long_enabled: bool, long_override: bool, v_ego: float, a_ego: float,
             v_cruise_setpoint: float) -> None:
    self.long_enabled = bool(long_enabled)
    self.long_override = bool(long_override)
    self.v_ego = float(v_ego) if np.isfinite(v_ego) else 0.0
    self.a_ego = float(a_ego) if np.isfinite(a_ego) else 0.0
    self.v_cruise_setpoint = float(v_cruise_setpoint) if np.isfinite(v_cruise_setpoint) else 0.0

    try:
      self._update_params()
      self._update_calculations(sm)
      self.is_enabled, self.is_active = self._update_state_machine()
      if self.is_active:
        self.a_target = self._update_solution()
      else:
        self.a_target = self.a_ego
      self.output_v_target = self.get_v_target_from_control()
      self.output_a_target = self.get_a_target_from_control()
    except Exception:
      # Never let an optional comfort feature crash plannerd.
      self.reset()
    finally:
      self.frame += 1
