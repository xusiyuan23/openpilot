from __future__ import annotations

from enum import IntEnum


def get_int_enum_param(params, key: str, enum_cls, default):
  """Read an int-backed enum param without touching the disk on invalid values."""
  try:
    raw = params.get(key, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    if raw is None or str(raw).strip() == "":
      return default
    return enum_cls(int(str(raw).strip()))
  except Exception:
    return default


def ensure_int_enum_param_initialized(params, key: str, enum_cls, default):
  """Read the enum param and persist the default when missing/invalid."""
  value = get_int_enum_param(params, key, enum_cls, default)
  try:
    raw = params.get(key, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    if raw is None or str(raw).strip() != str(int(value)):
      params.put(key, str(int(value)))
  except Exception:
    pass
  return value
