"""Viewers migrated from the BluePilot Qt panel (statistics / diagnostics / commands).

Qt's C++ sources are missing from bp-4.0, so these are rebuilt on the raylib UI
base using the same data sources: cereal deviceState/modelV2, /data/params/d,
the log files referenced by selfdrive/ui/bluepilot/menus/*.json, and the
command_button catalog from those menus.
"""

from __future__ import annotations

import json
import os
import select
import shlex
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pyray as rl

from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr

OPENPILOT_ROOT = Path(__file__).resolve().parents[3]

# Fonts are loaded from a restricted keyboard-layout codepoint set in application.py.
# Keep arbitrary file/param contents inside that safe ASCII subset to avoid blank glyphs.
SAFE_EXTRA = "–✓°"
DIALOG_MARGIN = 50
TITLE_HEIGHT = 110
CLOSE_WIDTH = 160
BUTTON_HEIGHT = 130
TEXT_COLOR = rl.Color(228, 228, 228, 255)
DIM_COLOR = rl.Color(150, 150, 150, 255)
TITLE_COLOR = rl.Color(255, 255, 255, 255)
BACKGROUND_COLOR = rl.Color(27, 27, 27, 255)
OVERLAY_COLOR = rl.Color(0, 0, 0, 180)


def safe_text(text: str) -> str:
  """Keep printable ASCII, CJK glyphs (loaded in Chinese locale) and safe extras."""
  return "".join(
    ch if (32 <= ord(ch) <= 126 or ch in SAFE_EXTRA or
           "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef")
    else "?" for ch in str(text)
  )


def wrap_plain(text: str, max_chars: int) -> list[str]:
  lines: list[str] = []
  for raw in safe_text(text).splitlines() or [""]:
    while len(raw) > max_chars:
      lines.append(raw[:max_chars])
      raw = raw[max_chars:]
    lines.append(raw)
  return lines


def recent_changes_text() -> str:
  path = OPENPILOT_ROOT / "BP_CHANGES.json"
  try:
    data = json.load(open(path, encoding="utf-8"))
    versions = data.get("versions", {})
    if not versions:
      return tr("No recent changes available.")
    version = max(versions, key=lambda v: tuple(int(p) for p in v.split(".") if p.isdigit()))
    entry = versions[version]
    lines = [f"BluePilot {version}"]
    for section in ("changes", "fixes"):
      items = entry.get(section, [])
      if items:
        lines.append("")
        lines.append(section.upper() + ":")
        lines.extend(f"- {item}" for item in items)
    return "\n".join(lines)
  except Exception as e:
    return tr("Failed to load changes data: {err}").format(err=safe_text(str(e)))


class TextViewerDialog(Widget):
  """Scrollable read-only modal text viewer with a Close button."""

  def __init__(self, title: str, text: str = "", subtitle: str = "",
               font_size: int = 34, line_height: int = 50,
               refresh: Callable[[], str] | None = None):
    super().__init__()
    self.title = safe_text(tr(title))
    self.subtitle = safe_text(tr(subtitle))
    self.text = text
    self.font_size = font_size
    self.line_height = line_height
    self.refresh = refresh
    self._scroll = GuiScrollPanel()
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._title_font = gui_app.font(FontWeight.BOLD)
    self._wrap_cache_key: tuple[str, int] | None = None
    self._wrap_cache_lines: list[str] = []

  def set_text(self, text: str) -> None:
    if text != self.text:
      self.text = text

  def _wrapped_lines(self, max_chars: int) -> list[str]:
    key = (self.text, max_chars)
    if key != self._wrap_cache_key:
      self._wrap_cache_lines = wrap_plain(self.text, max_chars)
      self._wrap_cache_key = key
    return self._wrap_cache_lines

  def _refresh_content(self) -> None:
    if self.refresh is not None:
      self.set_text(self.refresh())

  def _render(self, rect: rl.Rectangle) -> int:
    rl.draw_rectangle_rec(rect, OVERLAY_COLOR)
    dialog = rl.Rectangle(rect.x + DIALOG_MARGIN, rect.y + DIALOG_MARGIN,
                          rect.width - 2 * DIALOG_MARGIN, rect.height - 2 * DIALOG_MARGIN)
    rl.draw_rectangle_rounded(dialog, 0.02, 20, BACKGROUND_COLOR)

    # Title bar + close button
    close_rect = rl.Rectangle(dialog.x + dialog.width - CLOSE_WIDTH - 30, dialog.y + 25,
                              CLOSE_WIDTH, TITLE_HEIGHT - 50)
    if gui_button(close_rect, tr("X"), button_style=ButtonStyle.NORMAL):
      return 0
    title_rect = rl.Rectangle(dialog.x + 40, dialog.y + 25,
                              dialog.width - CLOSE_WIDTH - 110, TITLE_HEIGHT - 50)
    rl.draw_text_ex(self._title_font, self.title,
                    rl.Vector2(title_rect.x, title_rect.y + 12), 62, 0, TITLE_COLOR)

    top = dialog.y + TITLE_HEIGHT
    if self.subtitle:
      rl.draw_text_ex(self._font, self.subtitle, rl.Vector2(dialog.x + 40, top + 5), 34, 0, DIM_COLOR)
      top += 55

    bottom = dialog.y + dialog.height - BUTTON_HEIGHT - 30
    view_rect = rl.Rectangle(dialog.x + 30, top, dialog.width - 60, max(100, bottom - top))
    char_width = self.font_size * 0.62
    max_chars = max(40, int(view_rect.width / char_width))
    lines = self._wrapped_lines(max_chars)
    content_height = max(view_rect.height, len(lines) * self.line_height + 20)
    content_rect = rl.Rectangle(view_rect.x, view_rect.y, view_rect.width, content_height)
    offset = self._scroll.handle_scroll(view_rect, content_rect)

    rl.begin_scissor_mode(int(view_rect.x), int(view_rect.y),
                          int(view_rect.width), int(view_rect.height))
    for i, line in enumerate(lines):
      y = view_rect.y + i * self.line_height + offset.y
      if y + self.line_height < view_rect.y or y > view_rect.y + view_rect.height:
        continue
      rl.draw_text_ex(self._font, line, rl.Vector2(view_rect.x + 10, y), self.font_size, 0, TEXT_COLOR)
    rl.end_scissor_mode()

    if self.refresh is not None:
      refresh_rect = rl.Rectangle(dialog.x + 40, bottom + 20, 300, BUTTON_HEIGHT - 30)
      if gui_button(refresh_rect, tr("Refresh"), button_style=ButtonStyle.LIST_ACTION):
        self._refresh_content()
    return -1


def read_file_tail(path: str | Path, max_bytes: int = 128 * 1024, max_lines: int = 300) -> str:
  try:
    with open(path, "rb") as f:
      f.seek(0, os.SEEK_END)
      size = f.tell()
      f.seek(max(0, size - max_bytes), os.SEEK_SET)
      data = f.read()
    lines = data.decode("utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:]) or tr("(empty file)")
  except OSError as e:
    return f"Unable to read file: {safe_text(str(e))}"


class FileViewerDialog(TextViewerDialog):
  """Reads a log/changelog file described by a Qt file_viewer control."""

  def __init__(self, title: str, path: str, header: str | None = None):
    self.path = Path(path) if os.path.isabs(path) else OPENPILOT_ROOT / path
    self.header = header or title
    super().__init__(
      title,
      self._load(),
      subtitle=safe_text(str(self.path)),
      font_size=32,
      line_height=46,
      refresh=self._load,
    )

  def _load(self) -> str:
    return read_file_tail(self.path)


def read_all_params() -> str:
  from openpilot.common.params import Params, UnknownKeyName

  try:
    params = Params()
    keys = sorted(k.decode("utf-8", errors="replace") if isinstance(k, bytes) else str(k)
                  for k in params.all_keys())
    rows = []
    for key in keys:
      try:
        val = params.get(key, encoding="utf-8")
      except UnknownKeyName:
        continue
      rows.append(f"{key} = {safe_text(val) if val is not None else '<empty>'}")
    return "\n".join(rows) if rows else tr("No parameters available.")
  except Exception as e:
    return f"Params unavailable: {safe_text(str(e))}"


class ParamListDialog(TextViewerDialog):
  """Qt param_list_viewer: browse every key in /data/params/d (read-only)."""

  def __init__(self, title: str = "All Parameters"):
    super().__init__(tr(title), read_all_params(), subtitle=tr("Read-only view of /data/params/d"),
                     font_size=30, line_height=44, refresh=read_all_params)


class ModelDataDialog(TextViewerDialog):
  """Qt model_data_viewer: live snapshot of cereal modelV2 at 2 Hz."""

  def __init__(self, title: str = "Model Data Viewer"):
    super().__init__(tr(title), tr("Waiting for modelV2..."), subtitle=tr("Live modelV2 diagnostics (2 Hz)"),
                     font_size=30, line_height=44)
    self._last_update = 0.0

  def _snapshot(self) -> str:
    try:
      from openpilot.selfdrive.ui.ui_state import UIState

      sm = UIState().sm
      if not sm.alive["modelV2"]:
        return tr("modelV2 is not available (car must be powered on).")
      m = sm["modelV2"]
      rows = [
        f"frameId: {m.frameId}  frameAge: {m.frameAge} ms  frameDrop: {m.frameDropPerc:.1f}%",
        f"modelExecutionTime: {m.modelExecutionTime:.1f} ms",
      ]
      for i, p in enumerate(m.laneLineProbs):
        std = m.laneLineStds[i] if i < len(m.laneLineStds) else 0.0
        rows.append(f"laneLine[{i}] prob={p:.3f} std={std:.3f}")
      for i, lead in enumerate(m.leadsV3):
        prob = lead.prob
        t = lead.t[0] if len(lead.t) > 0 else 0.0
        drel = lead.dRel[0] if len(lead.dRel) > 0 else 0.0
        vrel = lead.vRel[0] if len(lead.vRel) > 0 else 0.0
        rows.append(f"leadV3[{i}] prob={prob:.3f} t={t:.2f}s dRel={drel:.1f}m vRel={vrel:.1f}m/s")
      if not m.leadsV3:
        for i, lead in enumerate(m.leads):
          xyva = lead.xyva if len(lead.xyva) >= 4 else [0.0] * 4
          rows.append(f"lead[{i}] prob={lead.prob:.3f} t={lead.t:.2f}s x={xyva[0]:.1f}m y={xyva[1]:.1f}m")
      if len(m.position.x) > 0:
        rows.append(f"position[0] x={m.position.x[0]:.2f}m y={m.position.y[0]:.2f}m z={m.position.z[0]:.2f}m")
      if len(m.velocity.x) > 0:
        rows.append(f"velocity[0] x={m.velocity.x[0]:.2f}m/s y={m.velocity.y[0]:.2f}m/s")
      return "\n".join(rows)
    except Exception as e:
      return f"modelV2 unavailable: {safe_text(str(e))}"

  def _render(self, rect: rl.Rectangle) -> int:
    now = time.monotonic()
    if now - self._last_update >= 0.5:
      self.set_text(self._snapshot())
      self._last_update = now
    return super()._render(rect)


class LiveParametersDialog(TextViewerDialog):
  """Qt param_viewer: liveParameters decoded from Params (LiveParametersV2)."""

  def __init__(self):
    super().__init__("Live Parameters", tr("Loading..."), subtitle=tr("Read-only view of liveParameters"),
                     font_size=30, line_height=44, refresh=self._snapshot)
    self._last_update = 0.0
    self.set_text(self._snapshot())

  def _snapshot(self) -> str:
    try:
      from openpilot.common.params import Params

      params = Params()
      rows: list[str] = []
      raw_v2 = params.get("LiveParametersV2")
      if raw_v2:
        try:
          from cereal import log
          with log.Event.from_bytes(raw_v2) as event:
            lp = event.liveParameters
            for field in ("valid", "steerRatio", "stiffnessFactor", "angleOffsetAverageDeg",
                          "steerRatioStd", "stiffnessFactorStd", "angleOffsetAverageStd", "angleOffsetFastStd"):
              try:
                value = getattr(lp, field)
                rows.append(f"{field}: {value:.4f}" if isinstance(value, float) else f"{field}: {value}")
              except Exception:
                pass
        except Exception as e:
          rows.append(f"LiveParametersV2 decode failed: {safe_text(str(e))}")
      raw_old = params.get("LiveParameters")
      if raw_old:
        if isinstance(raw_old, bytes):
          raw_old = raw_old.decode("utf-8", errors="replace")
        try:
          data = json.loads(raw_old)
          rows.append("")
          rows.append("LiveParameters (legacy JSON):")
          for k, v in data.items():
            rows.append(f"{k}: {v}")
        except Exception:
          rows.append(safe_text(str(raw_old)))
      if not rows:
        return tr("No live parameters available yet.")
      return "\n".join(rows)
    except Exception as e:
      return tr("Failed to read live parameters: {err}").format(err=safe_text(str(e)))

  def _render(self, rect: rl.Rectangle) -> int:
    now = time.monotonic()
    if now - self._last_update >= 1.0:
      self.set_text(self._snapshot())
      self._last_update = now
    return super()._render(rect)


# Command catalog migrated from utilities_menu.json / bp_dev_2_menu.json.
# No user-supplied string ever reaches the shell; only these fixed repo entries are allowed.
COMMANDS: list[dict] = [
  {
    "title": "Get Network Info", "button_text": "Get Info",
    "command": "ifconfig", "working_dir": "/data/openpilot",
    "desc": "Get network info using ifconfig", "confirm": False,
  },
  {
    "title": "View Launch Log", "button_text": "View Log",
    "command": "tail -n 200 /tmp/launch_log", "working_dir": "/data/openpilot",
    "desc": "View the launch log", "confirm": False,
  },
  {
    "title": "Test Command", "button_text": "Test Command",
    "command": 'echo "Starting process..." && for i in {1..5}; do echo "[$(date +%H:%M:%S)] Processing batch $i/5..."; sleep 1; echo "  -> Completed subtask $i"; sleep 1; done && echo "All tasks completed successfully!"',
    "working_dir": "/data/openpilot", "desc": "Test Command", "confirm": True,
    "confirm_text": "Are you sure you want to run this command?",
    "confirm_button_text": "Run", "cancel_button_text": "Cancel",
    "allow_shell": True, "timeout": 20.0,
  },
  {
    "title": "Install Comma Utility", "button_text": "Install",
    "command": "wget https://raw.githubusercontent.com/tonesto7/op-utilities/main/CommaUtility.sh && chmod +x /data/CommaUtility.sh",
    "working_dir": "/data", "desc": "Install Comma Utility", "confirm": False,
    "allow_shell": True, "only_on_device": True, "timeout": 60.0,
  },
  {
    "title": "Joystick Control", "button_text": "Start Joystick",
    "command": "python3 joystick_control.py", "working_dir": "/data/openpilot/tools/joystick",
    "desc": "Joystick Control", "confirm": True,
    "confirm_text": "Are you sure you want to start Joystick Control?",
    "confirm_button_text": "Start", "cancel_button_text": "Cancel",
    "only_on_device": True, "timeout": 3600.0,
  },
  {
    "title": "Test Force Update (Dry Run)", "button_text": "Test Update",
    "command": "/data/openpilot/scripts/force_branch_update.sh --test bp-5.0-beta",
    "working_dir": "/data/openpilot", "desc": "Simulate force update without changes",
    "confirm": False, "only_on_device": True, "timeout": 120.0,
  },
  {
    "title": "Force Update to bp-5.0-beta", "button_text": "Force Update",
    "command": "/data/openpilot/scripts/force_branch_update.sh bp-5.0-beta",
    "working_dir": "/data/openpilot",
    "desc": "Force update by cloning fresh bp-5.0-beta branch. Replaces /data/openpilot with automatic rollback on failure. Reboot required after completion.",
    "confirm": True,
    "confirm_text": "This will force update to bp-5.0-beta by cloning a fresh copy. Your device will need to reboot after the update completes. Continue?",
    "confirm_button_text": "Yes, Force Update", "cancel_button_text": "Cancel",
    "only_on_device": True, "timeout": 300.0,
  },
]


class CommandOutputDialog(Widget):
  """Runs a catalog command and displays its live output with Stop / Close."""

  MAX_LINES = 300
  POLL_INTERVAL = 0.1

  def __init__(self, spec: dict, timeout: float | None = None):
    super().__init__()
    self.spec = spec
    self.title = safe_text(tr(spec["title"]))
    self.lines: list[str] = [f"$ {spec['command']}", tr("Command is Running...")]
    self.returncode: int | None = None
    self._started = time.monotonic()
    self._last_poll = 0.0
    self._timeout = timeout if timeout is not None else float(spec.get("timeout", 15.0))
    self._proc: subprocess.Popen | None = None
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._title_font = gui_app.font(FontWeight.BOLD)
    self._scroll = GuiScrollPanel()
    self._wrap_key: tuple[int, int, int] | None = None
    self._wrap_lines: list[str] = []
    self._start()

  def _start(self) -> None:
    if self.spec.get("only_on_device") and os.path.isfile("/TICI") is False and os.path.isfile("/AGNOS") is False:
      self.lines.append(tr("Skipped: only available on comma devices."))
      self.returncode = -1
      return
    try:
      use_shell = bool(self.spec.get("allow_shell", False))
      argv = self.spec["command"] if use_shell else shlex.split(self.spec["command"])
      cwd = self.spec.get("working_dir")
      if cwd and not os.path.isdir(cwd):
        cwd = None
      self._proc = subprocess.Popen(
        argv, shell=use_shell, cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
      )
    except Exception as e:
      self.lines.append(f"Failed to start command: {safe_text(str(e))}")
      self.returncode = -1

  def _poll(self) -> None:
    if self._proc is None or self._proc.poll() is not None:
      if self._proc is not None and self.returncode is None:
        self.returncode = self._proc.returncode
        self.lines.append(tr("Command finished with code {code}.").format(code=self.returncode))
        self._proc = None
      return
    out = self._proc.stdout
    if out is not None:
      try:
        readable, _, _ = select.select([out], [], [], 0)
        if readable:
          chunk = out.readline()
          if chunk:
            self.lines.append(safe_text(chunk).rstrip())
            if len(self.lines) > self.MAX_LINES:
              self.lines = self.lines[-self.MAX_LINES:]
      except (OSError, ValueError):
        pass
    if time.monotonic() - self._started > self._timeout:
      self.stop(tr("Command timed out."))
    elif self._proc.poll() is not None:
      self.returncode = self._proc.returncode
      self.lines.append(tr("Command finished with code {code}.").format(code=self.returncode))
      self._proc = None

  def stop(self, reason: str = "Stopped by user.") -> None:
    if self._proc is not None and self._proc.poll() is None:
      try:
        self._proc.terminate()
        self._proc.wait(timeout=2)
      except Exception:
        self._proc.kill()
      self.lines.append(tr(reason))
    self.returncode = self._proc.returncode if self._proc is not None else -1
    self._proc = None

  def _render(self, rect: rl.Rectangle) -> int:
    now = time.monotonic()
    if now - self._last_poll >= self.POLL_INTERVAL:
      self._poll()
      self._last_poll = now

    rl.draw_rectangle_rec(rect, OVERLAY_COLOR)
    dialog = rl.Rectangle(rect.x + DIALOG_MARGIN, rect.y + DIALOG_MARGIN,
                          rect.width - 2 * DIALOG_MARGIN, rect.height - 2 * DIALOG_MARGIN)
    rl.draw_rectangle_rounded(dialog, 0.02, 20, BACKGROUND_COLOR)
    rl.draw_text_ex(self._title_font, self.title,
                    rl.Vector2(dialog.x + 40, dialog.y + 25), 62, 0, TITLE_COLOR)

    bottom = dialog.y + dialog.height - BUTTON_HEIGHT - 40
    view_rect = rl.Rectangle(dialog.x + 30, dialog.y + TITLE_HEIGHT,
                             dialog.width - 60, bottom - (dialog.y + TITLE_HEIGHT))
    line_height = 40
    max_chars = max(40, int(view_rect.width / (30 * 0.62)))
    wrap_key = (len(self.lines), self.lines[-1] if self.lines else "", max_chars)
    if wrap_key != self._wrap_key:
      self._wrap_lines = wrap_plain("\n".join(self.lines[-self.MAX_LINES:]), max_chars)
      self._wrap_key = wrap_key
    display_lines = self._wrap_lines
    content_height = max(view_rect.height, len(display_lines) * line_height + 20)
    offset = self._scroll.handle_scroll(view_rect, rl.Rectangle(view_rect.x, view_rect.y,
                                                                view_rect.width, content_height))
    rl.begin_scissor_mode(int(view_rect.x), int(view_rect.y),
                          int(view_rect.width), int(view_rect.height))
    for i, line in enumerate(display_lines):
      y = view_rect.y + i * line_height + offset.y
      if y + line_height < view_rect.y or y > view_rect.y + view_rect.height:
        continue
      rl.draw_text_ex(self._font, line, rl.Vector2(view_rect.x + 10, y), 30, 0, TEXT_COLOR)
    rl.end_scissor_mode()

    button_y = bottom + 20
    if self._proc is not None:
      stop_rect = rl.Rectangle(dialog.x + 40, button_y, 400, BUTTON_HEIGHT - 30)
      if gui_button(stop_rect, tr("Stop"), button_style=ButtonStyle.DANGER):
        self.stop()
    close_rect = rl.Rectangle(dialog.x + dialog.width - 440, button_y, 400, BUTTON_HEIGHT - 30)
    if gui_button(close_rect, tr("Close"), button_style=ButtonStyle.PRIMARY):
      self.stop(tr("Command stopped by user."))
      return 0
    return -1
