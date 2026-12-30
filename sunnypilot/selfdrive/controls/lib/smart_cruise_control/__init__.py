"""Smart Cruise Control helpers ported to BluePilot bp-4.0.

Only the vision based predictive curve slowdown is included here.  The map
controller and the Speed Limit Assist pieces depend on bp-7.1-only messages
(``longitudinalPlanSP.smartCruiseControl`` / ``speedLimit``) that do not exist
in bp-4.0, so they are intentionally omitted.
"""

from openpilot.common.conversions import Conversions as CV

MIN_V = 20 * CV.KPH_TO_MS  # Do not operate under 20 km/h
