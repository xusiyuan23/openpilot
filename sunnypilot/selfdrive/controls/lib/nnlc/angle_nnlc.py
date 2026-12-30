"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
from collections import deque
import numpy as np

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.nnlc.helpers import MOCK_MODEL_PATH
from openpilot.sunnypilot.selfdrive.controls.lib.nnlc.model import NNTorqueModel

LOW_SPEED_X = [0, 10, 20, 30]
LOW_SPEED_Y = [12, 3, 1, 0]

# Angle-steering platforms that steer via a curvature request (Ford LKA) use the NNLC model
# output as a curvature correction (1/m) rather than a steering torque request.
MAX_CURVATURE_CORRECTION = 0.003


def roll_pitch_adjust(roll, pitch):
  return roll * math.cos(pitch)


class NeuralNetworkLateralControlAngle:
  """Neural network lateral control extension for curvature-commanded angle platforms (Ford)."""

  def __init__(self, CP, CP_SP):
    self.params = Params()
    self.enabled = self.params.get_bool("NeuralNetworkLateralControl")
    model_path = CP_SP.neuralNetworkLateralControl.model.path
    self.has_nn_model = model_path != MOCK_MODEL_PATH
    self.model = NNTorqueModel(model_path) if self.has_nn_model else None

    self.pitch = FirstOrderFilter(0.0, 0.5, 0.01)
    self.pitch_last = 0.0
    self.correction_filter = FirstOrderFilter(0.0, 0.3, 0.01)

    self.future_times = [0.3, 0.6, 1.0, 1.5]
    self.desired_lat_jerk_time = CP.steerActuatorDelay
    self.nn_future_times = [t + self.desired_lat_jerk_time for t in self.future_times]

    self.past_times = [-0.3, -0.2, -0.1]
    history_check_frames = [int(abs(t) * 100) for t in self.past_times]
    self.history_frame_offsets = [history_check_frames[0] - i for i in history_check_frames]
    self.lateral_accel_desired_deque = deque(maxlen=history_check_frames[0])
    self.roll_deque = deque(maxlen=history_check_frames[0])

    self.model_v2 = None
    self.model_valid = False
    self._correction = 0.0

  def update_model_v2(self, model_v2) -> None:
    self.model_v2 = model_v2
    self.model_valid = self.model_v2 is not None and len(self.model_v2.orientation.x) >= 17

  def update_lateral_lag(self, lag: float) -> None:
    self.desired_lat_jerk_time = max(0.01, lag)
    self.nn_future_times = [t + self.desired_lat_jerk_time for t in self.future_times]

  def reset(self) -> None:
    self._correction = 0.0
    self.correction_filter = FirstOrderFilter(0.0, 0.3, 0.01)

  def update(self, active: bool, CS, VM, params, desired_curvature: float, calibrated_pose) -> float:
    if not active or not self.enabled or not self.has_nn_model or not self.model_valid or CS.steeringPressed:
      self.reset()
      return desired_curvature

    desired_lateral_accel = desired_curvature * CS.vEgo ** 2
    actual_curvature = -VM.calc_curvature(math.radians(CS.steeringAngleDeg - params.angleOffsetDeg), CS.vEgo, params.roll)
    actual_lateral_accel = actual_curvature * CS.vEgo ** 2

    low_speed_factor = float(np.interp(CS.vEgo, LOW_SPEED_X, LOW_SPEED_Y)) ** 2
    setpoint = desired_lateral_accel + low_speed_factor * desired_curvature
    measurement = actual_lateral_accel + low_speed_factor * actual_curvature
    error = setpoint - measurement

    roll = params.roll
    if calibrated_pose is not None:
      pitch = self.pitch.update(calibrated_pose.orientation.pitch)
      roll = roll_pitch_adjust(roll, pitch)
      self.pitch_last = pitch
    self.roll_deque.append(roll)
    self.lateral_accel_desired_deque.append(desired_lateral_accel)

    adjusted_future_times = [t + 0.5 * CS.aEgo * (t / max(CS.vEgo, 1.0)) for t in self.nn_future_times]
    past_rolls = [self.roll_deque[min(len(self.roll_deque) - 1, i)] for i in self.history_frame_offsets]
    future_rolls = [roll_pitch_adjust(np.interp(t, ModelConstants.T_IDXS, self.model_v2.orientation.x) + roll,
                                      np.interp(t, ModelConstants.T_IDXS, self.model_v2.orientation.y) + self.pitch_last)
                    for t in adjusted_future_times]
    past_desired = [self.lateral_accel_desired_deque[min(len(self.lateral_accel_desired_deque) - 1, i)]
                    for i in self.history_frame_offsets]
    future_planned = [np.interp(t, ModelConstants.T_IDXS, self.model_v2.acceleration.y) for t in adjusted_future_times]

    nn_input = [CS.vEgo, desired_lateral_accel, 0.7 * error, roll] \
               + past_desired + future_planned + past_rolls + future_rolls
    raw_correction = self.model.evaluate(nn_input)
    raw_correction = float(np.clip(raw_correction, -MAX_CURVATURE_CORRECTION, MAX_CURVATURE_CORRECTION))
    self._correction = float(self.correction_filter.update(raw_correction))

    return float(desired_curvature + self._correction)
