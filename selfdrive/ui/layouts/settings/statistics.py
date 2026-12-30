"""Statistics cards migrated from statistics_menu.json (Qt System/Connectivity/Storage)."""

from __future__ import annotations

import os
import socket
import time

import pyray as rl

from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

CARD_MARGIN = 30
CARD_PADDING = 30
CARD_TITLE_HEIGHT = 100
ROW_HEIGHT = 62
TITLE_FONT_SIZE = 52
LABEL_FONT_SIZE = 40
VALUE_FONT_SIZE = 40
CARD_COLOR = rl.Color(41, 41, 41, 255)
CARD_BORDER_COLOR = rl.Color(65, 65, 65, 255)
LABEL_COLOR = rl.Color(160, 160, 160, 255)
VALUE_COLOR = rl.Color(238, 238, 238, 255)
TITLE_COLOR = rl.Color(255, 255, 255, 255)
REFRESH_INTERVAL = 1.0
ROUTE_DATA_CACHE_SECONDS = 30.0

_prev_cpu: tuple[float, tuple[int, ...]] | None = None
_route_data_cache: tuple[float, str] | None = None


def _fmt_bytes(value: float) -> str:
  for unit in ("B", "KB", "MB", "GB", "TB"):
    if value < 1024:
      return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
    value /= 1024
  return f"{value:.1f} PB"


def _safe_device_state():
  try:
    from openpilot.selfdrive.ui.ui_state import UIState

    sm = UIState().sm
    if sm.alive["deviceState"] and sm.valid["deviceState"]:
      return sm["deviceState"]
  except Exception:
    pass
  return None


def _cpu_usage_from_proc() -> float:
  global _prev_cpu
  try:
    line = open("/proc/stat", encoding="ascii").readline().split()
    fields = tuple(int(x) for x in line[1:9])
    total = sum(fields)
    idle = fields[3] + fields[4]
    if _prev_cpu is not None:
      prev_total, prev_fields = _prev_cpu
      prev_idle = prev_fields[3] + prev_fields[4]
      d_total, d_idle = total - prev_total, idle - prev_idle
      _prev_cpu = (total, fields)
      if d_total > 0:
        return max(0.0, min(100.0, 100.0 * (d_total - d_idle) / d_total))
    _prev_cpu = (total, fields)
  except (OSError, ValueError, IndexError):
    pass
  return 0.0


def _mem_usage_from_proc() -> float:
  try:
    values = {}
    for line in open("/proc/meminfo", encoding="ascii"):
      parts = line.split(":")
      if len(parts) == 2:
        values[parts[0]] = int(parts[1].split()[0])
    total = values.get("MemTotal", 0)
    avail = values.get("MemAvailable", values.get("MemFree", 0))
    if total > 0:
      return 100.0 * (total - avail) / total
  except (OSError, ValueError, IndexError):
    pass
  return 0.0


def _as_float_list(value) -> list[float]:
  """bp-4.0's DeviceState mixes scalar and list thermal fields."""
  if value is None:
    return []
  if isinstance(value, (int, float)):
    return [float(value)]
  try:
    return [float(x) for x in value]
  except (TypeError, ValueError):
    return []


def collect_system_rows() -> list[tuple[str, str]]:
  ds = _safe_device_state()
  if ds is not None:
    cores = _as_float_list(ds.cpuUsagePercent)
    cpu = f"{sum(cores) / len(cores):.0f}% ({len(cores)} cores)" if cores else "N/A"
    temps = [(name, _as_float_list(getattr(ds, name, None))) for name in ("cpuTempC", "gpuTempC", "memoryTempC", "nvmeTempC", "modemTempC", "pmicTempC")]
    rows = [
      (tr("CPU Usage"), cpu),
      (tr("Memory Usage"), f"{ds.memoryUsagePercent}%"),
      (tr("CPU Temp"), f"{temps[0][1][0]:.1f} C" if temps[0][1] else "N/A"),
    ]
    for label, (key, values) in zip(
      (tr("GPU Temp"), tr("Memory Temp"), tr("NVME Temp"), tr("Modem Temp"), tr("PMIC Temp")), temps[1:]
    ):
      if values:
        rows.append((label, f"{values[0]:.1f} C"))
    if ds.maxTempC > 0:
      rows.append((tr("Max Temp"), f"{ds.maxTempC:.1f} C"))
    if ds.fanSpeedPercentDesired:
      rows.append((tr("Fan Speed"), f"{ds.fanSpeedPercentDesired}%"))
    if ds.powerDrawW > 0:
      rows.append((tr("Power Draw"), f"{ds.powerDrawW:.1f} W"))
    return rows

  uptime = "N/A"
  try:
    seconds = float(open("/proc/uptime", encoding="ascii").readline().split()[0])
    h, rem = divmod(int(seconds), 3600)
    uptime = f"{h}h {rem // 60}m"
  except (OSError, ValueError, IndexError):
    pass
  return [
    (tr("CPU Usage"), f"{_cpu_usage_from_proc():.0f}%"),
    (tr("Memory Usage"), f"{_mem_usage_from_proc():.0f}%"),
    (tr("Uptime"), uptime),
  ]


def _local_ip() -> str:
  try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      s.connect(("8.8.8.8", 80))
      return s.getsockname()[0]
  except OSError:
    return "No IP"


def _net_dev_bytes() -> tuple[int, int]:
  rx = tx = 0
  try:
    for line in open("/proc/net/dev", encoding="ascii").read().splitlines()[2:]:
      if ":" not in line:
        continue
      name, fields = line.split(":", 1)
      if name.strip() in ("lo", "sit0"):
        continue
      parts = fields.split()
      rx += int(parts[0])
      tx += int(parts[8])
  except (OSError, ValueError, IndexError):
    pass
  return rx, tx


def collect_connectivity_rows() -> list[tuple[str, str]]:
  ds = _safe_device_state()
  rows: list[tuple[str, str]] = []
  if ds is not None:
    rows.append((tr("Network Type"), str(ds.networkType)))
    rows.append((tr("Signal Strength"), str(ds.networkStrength)))
    info = ds.networkInfo
    if info.extra:
      rows.append((tr("Network"), info.extra))
    if info.state:
      rows.append((tr("State"), info.state))
    if ds.networkStats.wwanRx or ds.networkStats.wwanTx:
      rows.append((tr("Cellular RX"), _fmt_bytes(ds.networkStats.wwanRx)))
      rows.append((tr("Cellular TX"), _fmt_bytes(ds.networkStats.wwanTx)))
    rows.append((tr("Metered"), tr("Yes") if ds.networkMetered else tr("No")))
  rx, tx = _net_dev_bytes()
  rows.append((tr("RX Data"), _fmt_bytes(rx)))
  rows.append((tr("TX Data"), _fmt_bytes(tx)))
  rows.append((tr("IP Address"), _local_ip()))
  return rows


def _statvfs_rows(path: str, label: str) -> list[tuple[str, str]]:
  try:
    if hasattr(os, "statvfs"):
      st = os.statvfs(path)
      total = st.f_blocks * st.f_frsize
      free = st.f_bavail * st.f_frsize
    else:
      import shutil

      usage = shutil.disk_usage(path)
      total, free = usage.total, usage.free
    used = max(0, total - free)
    pct = 100.0 * used / total if total > 0 else 0.0
    return [
      (tr(f"{label} Free Space"), _fmt_bytes(free)),
      (tr(f"{label} Total Size"), _fmt_bytes(total)),
      (tr(f"{label} Used"), f"{pct:.1f}% ({_fmt_bytes(used)})"),
    ]
  except OSError:
    return []


def _route_data_size() -> str:
  """Cache the recursive route-size scan: walking realdata every second stalls the UI."""
  global _route_data_cache
  now = time.monotonic()
  if _route_data_cache is not None and now - _route_data_cache[0] < ROUTE_DATA_CACHE_SECONDS:
    return _route_data_cache[1]
  realdata = "/data/media/0/realdata"
  total = 0
  try:
    for root, _, files in os.walk(realdata):
      for name in files:
        try:
          total += os.path.getsize(os.path.join(root, name))
        except OSError:
          pass
  except OSError:
    pass
  result = _fmt_bytes(total)
  _route_data_cache = (now, result)
  return result


def collect_storage_rows() -> list[tuple[str, str]]:
  rows = _statvfs_rows("/data", "Data")
  if os.path.isdir("/"):
    rows += _statvfs_rows("/", "System")
  if os.path.isdir("/data/media/0/realdata"):
    rows.append((tr("Route Data"), _route_data_size()))
  if not rows:
    rows.append((tr("Storage"), tr("No storage devices found")))
  return rows


class StatCard(Widget):
  def __init__(self, title: str, rows: list[tuple[str, str]]):
    super().__init__()
    self.title = title
    self.rows = rows
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._title_font = gui_app.font(FontWeight.BOLD)
    self.set_rect(rl.Rectangle(0, 0, 0, self._height()))

  def _height(self) -> int:
    return CARD_TITLE_HEIGHT + len(self.rows) * ROW_HEIGHT + CARD_PADDING

  def set_parent_rect(self, parent_rect: rl.Rectangle) -> None:
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width

  def update_rows(self, rows: list[tuple[str, str]]) -> None:
    if rows != self.rows:
      self.rows = rows
      self._rect.height = self._height()

  def _render(self, _):
    rl.draw_rectangle_rounded(self._rect, 0.02, 20, CARD_COLOR)
    rl.draw_rectangle_rounded_lines_ex(self._rect, 0.02, 20, 2, CARD_BORDER_COLOR)
    x = self._rect.x + CARD_PADDING
    w = self._rect.width - 2 * CARD_PADDING
    rl.draw_text_ex(self._title_font, self.title,
                    rl.Vector2(x, self._rect.y + 18), TITLE_FONT_SIZE, 0, TITLE_COLOR)
    rl.draw_line(int(x), int(self._rect.y + CARD_TITLE_HEIGHT - 8),
                 int(x + w), int(self._rect.y + CARD_TITLE_HEIGHT - 8), CARD_BORDER_COLOR)
    for i, (label, value) in enumerate(self.rows):
      y = self._rect.y + CARD_TITLE_HEIGHT + i * ROW_HEIGHT + 6
      rl.draw_text_ex(self._font, label, rl.Vector2(x, y), LABEL_FONT_SIZE, 0, LABEL_COLOR)
      value_size = measure_text_cached(self._font, value, VALUE_FONT_SIZE)
      rl.draw_text_ex(self._font, value,
                      rl.Vector2(x + w - value_size.x, y), VALUE_FONT_SIZE, 0, VALUE_COLOR)
    return None


class StatisticsLayout(Widget):
  """Three statistics cards, refreshed at 1 Hz (matching statistics_menu.json)."""

  def __init__(self):
    super().__init__()
    # Defer all data collection until this panel is actually opened: scanning
    # /data/media/0/realdata during UI startup stalls first boot.
    self._cards = [
      StatCard(tr("System Resources"), []),
      StatCard(tr("Connectivity"), []),
      StatCard(tr("Storage"), []),
    ]
    self._scroller = Scroller(self._cards, spacing=24)
    self._last_refresh = 0.0

  def _render(self, rect: rl.Rectangle):
    now = time.monotonic()
    if now - self._last_refresh >= REFRESH_INTERVAL:
      collect_system = collect_system_rows()
      collect_connectivity = collect_connectivity_rows()
      collect_storage = collect_storage_rows()
      self._cards[0].update_rows(collect_system)
      self._cards[1].update_rows(collect_connectivity)
      self._cards[2].update_rows(collect_storage)
      self._last_refresh = now
    self._scroller.render(rl.Rectangle(rect.x + CARD_MARGIN, rect.y,
                                       rect.width - 2 * CARD_MARGIN, rect.height))
