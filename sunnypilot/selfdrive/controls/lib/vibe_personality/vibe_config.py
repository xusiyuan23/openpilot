"""Shared Vibe personality defaults, parameter keys and tuning helpers.

This module deliberately has no cereal/numpy imports so it can be used by both
the longitudinal controller and the raylib UI.
"""

# Optional explicit following-distance personality. When unset/empty the
# following distance follows the regular LongitudinalPersonality param.
FOLLOW_PERSONALITY_PARAM = "VibeFollowPersonality"

# Personality values match the cereal enums:
#   LongitudinalPersonality: aggressive=0, standard=1, relaxed=2
#   AccelerationPersonality: sport=0, normal=1, eco=2
PERSONALITY_VALUES = (0, 1, 2)
ACCEL_PERSONALITY_VALUES = (0, 1, 2)

# Following time gaps (seconds): (low speed <= 19.7 m/s, high speed >= 22.2 m/s)
FOLLOW_DEFAULTS = {
  0: (1.20, 1.30),  # aggressive
  1: (1.35, 1.40),  # standard
  2: (1.40, 1.65),  # relaxed
}
FOLLOW_KEYS = {
  0: ("VibeFollowAggressive", "VibeFollowAggressiveHigh"),
  1: ("VibeFollowStandard", "VibeFollowStandardHigh"),
  2: ("VibeFollowRelaxed", "VibeFollowRelaxedHigh"),
}
FOLLOW_RANGE = (1.0, 2.5)
FOLLOW_STEP = 0.05

# Braking limit (m/s^2) per LongitudinalPersonality
BRAKE_DEFAULTS = {
  0: -1.40,  # aggressive
  1: -1.30,  # standard
  2: -1.20,  # relaxed
}
BRAKE_KEYS = {
  0: "VibeBrakeAggressive",
  1: "VibeBrakeStandard",
  2: "VibeBrakeRelaxed",
}
BRAKE_RANGE = (-2.5, -0.5)
BRAKE_STEP = 0.05

# Reference max acceleration (m/s^2, value at the 9 m/s breakpoint) per
# AccelerationPersonality. The rest of the acceleration curve is scaled
# proportionally around the stock profile shape.
ACCEL_REF_DEFAULTS = {
  0: 1.52,  # sport
  1: 1.42,  # normal
  2: 1.32,  # eco
}
ACCEL_KEYS = {
  0: "VibeAccelSport",
  1: "VibeAccelNormal",
  2: "VibeAccelEco",
}
ACCEL_RANGE = (0.5, 2.5)
ACCEL_STEP = 0.05

MAX_ACCEL_BREAKPOINTS = [0., 6., 9., 11., 16., 20., 25., 30., 55.]
MAX_ACCEL_BASE_PROFILES = {
  0: [2.00, 2.00, 1.52, 1.40, .80, .70, .53, .46, .20],   # sport
  1: [2.00, 2.00, 1.42, 1.10, .65, .56, .43, .36, .12],   # normal
  2: [2.00, 2.00, 1.32, 0.85, .58, .46, .365, .317, .089],  # eco
}
MIN_ACCEL_BREAKPOINTS = [0., 50.]
FOLLOW_X_VEL = [0., 19.7, 22.2, 40.]


def _raw_str(params, key: str):
  try:
    value = params.get(key, encoding="utf-8")
  except TypeError:
    value = params.get(key)
  if isinstance(value, bytes):
    value = value.decode("utf-8", "replace")
  return value


def param_float(params, key: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
  try:
    raw = _raw_str(params, key)
    value = float(default) if raw in (None, "") else float(raw)
  except (TypeError, ValueError):
    value = float(default)
  if lo is not None:
    value = max(lo, value)
  if hi is not None:
    value = min(hi, value)
  return value


def param_int(params, key: str, default: int, allowed: tuple[int, ...] | None = None) -> int:
  try:
    raw = _raw_str(params, key)
    value = default if raw in (None, "") else int(raw)
  except (TypeError, ValueError):
    value = default
  if allowed is not None and value not in allowed:
    value = default
  return value


def follow_personality(params, fallback: int = 1) -> int:
  return param_int(params, FOLLOW_PERSONALITY_PARAM, int(fallback), PERSONALITY_VALUES)


def follow_times(params, personality: int) -> tuple[float, float]:
  p = int(personality)
  low_default, high_default = FOLLOW_DEFAULTS.get(p, FOLLOW_DEFAULTS[1])
  keys = FOLLOW_KEYS.get(p, FOLLOW_KEYS[1])
  low = param_float(params, keys[0], low_default, *FOLLOW_RANGE)
  high = param_float(params, keys[1], high_default, *FOLLOW_RANGE)
  return low, high


def brake_limit(params, personality: int) -> float:
  p = int(personality)
  return param_float(params, BRAKE_KEYS.get(p, BRAKE_KEYS[1]), BRAKE_DEFAULTS.get(p, BRAKE_DEFAULTS[1]), *BRAKE_RANGE)


def accel_reference(params, accel_personality: int) -> float:
  p = int(accel_personality)
  return param_float(params, ACCEL_KEYS.get(p, ACCEL_KEYS[1]),
                     ACCEL_REF_DEFAULTS.get(p, ACCEL_REF_DEFAULTS[1]), *ACCEL_RANGE)


def accel_profile(params, accel_personality: int) -> list[float]:
  p = int(accel_personality)
  base = MAX_ACCEL_BASE_PROFILES.get(p, MAX_ACCEL_BASE_PROFILES[1])
  base_ref = ACCEL_REF_DEFAULTS.get(p, ACCEL_REF_DEFAULTS[1])
  ratio = accel_reference(params, p) / base_ref
  # Low-speed entries (0-6 m/s) stay at the vehicle cap; scale the rest.
  return [base[0], base[1]] + [v * ratio for v in base[2:]]
