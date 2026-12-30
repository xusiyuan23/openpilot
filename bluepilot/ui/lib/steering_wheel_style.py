from __future__ import annotations

from enum import IntEnum

from openpilot.bluepilot.ui.lib.int_enum_param import get_int_enum_param

PARAM_KEY = "BPSteeringWheelIconStyle"


class SteeringWheelIconStyle(IntEnum):
  COMMA_4 = 0
  COMMA_3X = 1


def get_steering_wheel_icon_style(params, default: SteeringWheelIconStyle = SteeringWheelIconStyle.COMMA_3X) -> SteeringWheelIconStyle:
  return get_int_enum_param(params, PARAM_KEY, SteeringWheelIconStyle, default)
