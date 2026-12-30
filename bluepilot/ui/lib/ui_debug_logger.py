from __future__ import annotations

"""BluePilot UI debug logger (ported from bp-7.1, transition-only logging).

Only logs when a tracked value changes (visibility, state, events), so it is
essentially free when disabled (single bool check + 3 s param poll).
Enabled via the BPUIDebugLog param.

Usage:
  from openpilot.bluepilot.ui.lib.ui_debug_logger import bp_ui_log
  bp_ui_log.state("TurnSignals", "left", True)
"""

import time

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog


class BPUIDebugLogger:
  """Singleton logger emitting only on state transitions."""

  _instance = None

  def __new__(cls):
    if cls._instance is None:
      cls._instance = super().__new__(cls)
      cls._instance._initialized = False
    return cls._instance

  def __init__(self):
    if getattr(self, "_initialized", False):
      return
    self._initialized = True
    self._enabled = False
    self._params = None
    self._last_param_check = 0.0
    self._visibility_state: dict[str, bool] = {}
    self._value_state: dict[str, object] = {}
    self._refresh_enabled()

  def _params_obj(self):
    if self._params is None:
      try:
        self._params = Params()
      except Exception:
        self._params = False
    return self._params or None

  def _refresh_enabled(self):
    self._last_param_check = time.monotonic()
    params = self._params_obj()
    if params is None:
      self._enabled = False
      return
    try:
      self._enabled = bool(params.get_bool("BPUIDebugLog"))
    except Exception:
      self._enabled = False

  def tick(self):
    """Call once per rendered frame; refreshes the enabled param every ~1 s."""
    now = time.monotonic()
    if now - self._last_param_check >= 1.0:
      self._refresh_enabled()

  @property
  def enabled(self) -> bool:
    return self._enabled

  def visibility(self, component: str, visible: bool, reason: str = ""):
    if not self._enabled:
      return
    prev = self._visibility_state.get(component)
    if prev == visible:
      return
    self._visibility_state[component] = visible
    state_str = "VISIBLE" if visible else "HIDDEN"
    reason_str = f" ({reason})" if reason else ""
    cloudlog.warning(f"BP_UI [{component}] {state_str}{reason_str}")

  def state(self, component: str, key: str, new_value):
    if not self._enabled:
      return
    full_key = f"{component}.{key}"
    prev = self._value_state.get(full_key)
    if prev == new_value:
      return
    self._value_state[full_key] = new_value
    cloudlog.warning(f"BP_UI [{component}] {key}: {prev} -> {new_value}")

  def scissor(self, component: str, action: str, x: int = 0, y: int = 0, w: int = 0, h: int = 0):
    if not self._enabled:
      return
    if action == "begin":
      cloudlog.warning(f"BP_UI [{component}] scissor begin x={x} y={y} w={w} h={h}")
    else:
      cloudlog.warning(f"BP_UI [{component}] scissor {action}")

  def event(self, component: str, message: str):
    if not self._enabled:
      return
    cloudlog.warning(f"BP_UI [{component}] {message}")


bp_ui_log = BPUIDebugLogger()
