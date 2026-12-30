from __future__ import annotations

from enum import IntEnum

from openpilot.bluepilot.ui.lib.int_enum_param import get_int_enum_param

PARAM_KEY = "BPDMStylingChoice"


class DMIconStyle(IntEnum):
  COMMA_4 = 0
  COMMA_3X = 1


def get_dm_icon_style(params, default: DMIconStyle = DMIconStyle.COMMA_3X) -> DMIconStyle:
  return get_int_enum_param(params, PARAM_KEY, DMIconStyle, default)
