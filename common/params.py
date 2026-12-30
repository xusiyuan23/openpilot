import json
from pathlib import Path

from openpilot.common.params_pyx import Params, ParamKeyType, UnknownKeyName
assert Params
assert ParamKeyType
assert UnknownKeyName


def _register_bluepilot_keys():
  """Register BluePilot custom params with the precompiled Cython key whitelist.

  bp-4.0 ships a prebuilt params_pyx.so whose compiled keys (params_keys.h) predate
  bluepilot/params/params.json. Register missing keys at runtime so the Python
  raylib UI can read the same params as the prebuilt Qt UI without rebuilding Cython.
  """
  spec = Path(__file__).resolve().parents[1] / "bluepilot/params/params.json"
  if not spec.is_file():
    return
  try:
    entries = json.loads(spec.read_text()).get("params", [])
  except (OSError, ValueError):
    return
  p = Params()
  for entry in entries:
    if not isinstance(entry, dict):
      continue
    name = entry.get("name")
    if not name:
      continue
    try:
      p.check_key(name)
    except UnknownKeyName:
      flags = 0
      for flag in entry.get("flags", ["PERSISTENT"]):
        flags |= getattr(ParamKeyType, flag, 0)
      p.register_key(name, flags)

  # Internal cumulative counters used by the raylib trip statistics panel.
  for name in (
    "BPTripTotalDistanceKm",
    "BPTripTotalDriveTimeS",
    "BPTripTotalEngagedDistanceKm",
    "BPTripTotalEngagedTimeS",
    "BPTripCurrentDistanceKm",
    "BPTripCurrentDriveTimeS",
    "BPTripCurrentEngagedDistanceKm",
    "BPTripCurrentEngagedTimeS",
    "BPTripCurrentMaxSpeedKph",
  ):
    try:
      p.check_key(name)
    except UnknownKeyName:
      p.register_key(name, ParamKeyType.PERSISTENT | ParamKeyType.BACKUP)


_register_bluepilot_keys()

if __name__ == "__main__":
  import sys

  params = Params()
  key = sys.argv[1]
  assert params.check_key(key), f"unknown param: {key}"

  if len(sys.argv) == 3:
    val = sys.argv[2]
    print(f"SET: {key} = {val}")
    params.put(key, val)
  elif len(sys.argv) == 2:
    print(f"GET: {key} = {params.get(key)}")
