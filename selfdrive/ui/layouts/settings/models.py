"""Models settings panel ported from sunnypilot's ModelsPanel.

Adds a model browser (list/status/download progress), cache size and last-sync
info on top of the original current-model / refresh / clear-cache controls.
"""

from __future__ import annotations

import json
import os
import time

import pyray as rl
from cereal import messaging

from openpilot.common.params import Params
from openpilot.system.hardware.hw import Paths
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, button_item, text_item
from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.widget import Widget
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog, alert_dialog
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.bluepilot.ui.lib.bp_widgets import float_item
from openpilot.bluepilot.ui.lib.i18n import tr

LAGD_DESC = ("Enable this for the car to learn and adapt its steering response time. Disable to use a fixed steering "
             "response time. Keeping this on provides the stock openpilot experience. The Current value is updated "
             "automatically when the vehicle is Onroad.")
LAGD_DELAY_DESC = ("Adjust the software delay when Live Learning Steer Delay is toggled off. "
                   "The default software delay value is 0.2")
CLEAR_CACHE_MSG = ("This will delete ALL downloaded models from the cache except the currently active model. "
                   "Are you sure you want to continue?")
SELECT_MODEL_DESC = "Select a driving model from the online model list."
NO_MODELS_MSG = "No models available yet. Tap Refresh Model List to fetch the latest list."
DOWNLOAD_STARTED_MSG = "Model download has started in the background."
AVAILABLE_MODELS_DESC = "Browse available models, download progress and model status."
DOWNLOAD_INDEX_KEY = "ModelManager_DownloadIndex"
MODELS_CACHE_KEY = "ModelManager_ModelsCache"
LAST_SYNC_KEY = "ModelManager_LastSyncTime"
ACTIVE_BUNDLE_KEY = "ModelManager_ActiveBundle"

# Must match sunnypilot/models/helpers.py so the cached list shows the same bundles.
MIN_SELECTOR_VERSION = 8
MAX_SELECTOR_VERSION = 8

# custom.ModelManagerSP.DownloadStatus
DS_NOT_DOWNLOADING = 0
DS_DOWNLOADING = 1
DS_DOWNLOADED = 2
DS_CACHED = 3
DS_FAILED = 4

RUNNER_NAMES = {0: "SNPE", 1: "Tinygrad", 2: "Stock"}

# Visually matched to the existing dialogs / settings panel.
DIALOG_MARGIN = 46
ROW_HEIGHT = 162
ROW_GAP = 16
TITLE_HEIGHT = 96
STATUS_COLORS = {
  "active": rl.Color(80, 220, 130, 255),
  "available": rl.Color(180, 180, 180, 255),
  "downloading": rl.Color(105, 175, 255, 255),
  "downloaded": rl.Color(80, 220, 130, 255),
  "failed": rl.Color(235, 90, 90, 255),
}


def _safe_str(value) -> str:
  if isinstance(value, bytes):
    return value.decode("utf-8", "replace")
  return value if isinstance(value, str) else ""


def _safe_int(value, default: int = 0) -> int:
  if isinstance(value, bool):
    return default
  if isinstance(value, (int, float)):
    return int(value)
  try:
    return int(str(value))
  except (TypeError, ValueError):
    return default


def _safe_float(value, default: float = 0.0) -> float:
  if isinstance(value, bool):
    return default
  if isinstance(value, (int, float)):
    return float(value)
  try:
    return float(str(value))
  except (TypeError, ValueError):
    return default


def _enum_raw(value, default: int = 0) -> int:
  raw = getattr(value, "raw", value)
  return _safe_int(raw, default)


def _as_list(value) -> list:
  if isinstance(value, (list, tuple)):
    return list(value)
  try:
    return list(value)
  except TypeError:
    return []


def _model_dir() -> str:
  override = os.environ.get("BP_MODEL_DIR")
  if override:
    return override
  try:
    return Paths.model_root()
  except Exception:
    return os.path.join(os.environ.get("BP_DATA_DIR", "/data"), "models")


def _format_bytes(size: int) -> str:
  gb = 1024 * 1024 * 1024
  mb = 1024 * 1024
  if size >= gb:
    return f"{size / gb:.2f} GB"
  return f"{size / mb:.1f} MB"


def _format_age(seconds: float) -> str:
  seconds = max(0.0, seconds)
  if seconds < 5:
    return tr("Just now")
  if seconds < 60:
    return tr("{} s ago").format(int(seconds))
  if seconds < 3600:
    return tr("{} minutes ago").format(int(seconds // 60))
  if seconds < 86400:
    return tr("{} hours ago").format(int(seconds // 3600))
  return tr("{} days ago").format(int(seconds // 86400))


class ModelListDialog(Widget):
  """Scrollable model list with active/download status and tap-to-select."""

  def __init__(self, bundles: list[dict], current: str = "Default"):
    super().__init__()
    self.bundles = bundles
    self.current = current
    self.selected_index: int | None = None
    self._scroll = GuiScrollPanel(show_vertical_scroll_bar=True)
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._bold_font = gui_app.font(FontWeight.SEMI_BOLD)
    self._rows: list[dict] = [{
      "index": -1,
      "name": tr("Default"),
      "internal": "",
      "generation": 0,
      "is20hz": False,
      "runner": -1,
      "status": "active" if current == "Default" else "available",
      "progress": 0.0,
      "eta": 0,
      "active": current == "Default",
      "selected": False,
      "status_raw": 0,
    }] + list(bundles)
    self._reached_bottom = False

  def _status_line(self, bundle: dict) -> tuple[str, rl.Color]:
    status = bundle.get("status", "available")
    if status == "active":
      return tr("Active"), STATUS_COLORS["active"]
    if status == "downloading":
      progress = max(0.0, min(100.0, _safe_float(bundle.get("progress"), 0.0)))
      text = f"{tr('Downloading')} {progress:.0f}%"
      eta = _safe_int(bundle.get("eta"), 0)
      if eta > 0:
        text += f" · {tr('ETA')} {eta}s"
      return text, STATUS_COLORS["downloading"]
    if status == "failed":
      return tr("Download failed"), STATUS_COLORS["failed"]
    if status == "downloaded":
      return tr("Downloaded"), STATUS_COLORS["downloaded"]
    return tr("Available"), STATUS_COLORS["available"]

  def _meta_line(self, bundle: dict) -> str:
    parts: list[str] = []
    index = _safe_int(bundle.get("index"), -1)
    if index >= 0:
      parts.append(f"#{index}")
    generation = _safe_int(bundle.get("generation"), 0)
    if generation > 0:
      parts.append(f"Gen {generation}")
    if bundle.get("is20hz"):
      parts.append("20 Hz")
    runner = _safe_int(bundle.get("runner"), -1)
    if runner in RUNNER_NAMES:
      parts.append(RUNNER_NAMES[runner])
    internal = _safe_str(bundle.get("internal"))
    if internal:
      parts.append(internal)
    return " · ".join(parts)

  def _render(self, rect: rl.Rectangle) -> int:
    rl.draw_rectangle_rec(rect, rl.Color(0, 0, 0, 180))
    dialog = rl.Rectangle(rect.x + DIALOG_MARGIN, rect.y + DIALOG_MARGIN,
                          rect.width - 2 * DIALOG_MARGIN, rect.height - 2 * DIALOG_MARGIN)
    rl.draw_rectangle_rounded(dialog, 0.02, 20, rl.Color(27, 27, 27, 255))

    close_rect = rl.Rectangle(dialog.x + dialog.width - 150, dialog.y + 22, 110, TITLE_HEIGHT - 44)
    if gui_button(close_rect, "X", button_style=ButtonStyle.NORMAL, font_size=48):
      return 0
    title_y = dialog.y + 28
    rl.draw_text_ex(self._bold_font, tr("Available Models"),
                    rl.Vector2(dialog.x + 40, title_y), 56, 0, rl.Color(255, 255, 255, 255))

    view_rect = rl.Rectangle(dialog.x + 30, dialog.y + TITLE_HEIGHT + 6,
                             dialog.width - 60, max(100, dialog.height - TITLE_HEIGHT - 36))
    content_h = len(self._rows) * (ROW_HEIGHT + ROW_GAP) + 10
    content_rect = rl.Rectangle(view_rect.x, view_rect.y, view_rect.width, content_h)
    offset = self._scroll.handle_scroll(view_rect, content_rect)
    self._reached_bottom = offset.y <= -(content_h - view_rect.height) + 2

    rl.begin_scissor_mode(int(view_rect.x), int(view_rect.y),
                          int(view_rect.width), int(view_rect.height))
    result = -1
    for i, bundle in enumerate(self._rows):
      row_rect = rl.Rectangle(view_rect.x, view_rect.y + i * (ROW_HEIGHT + ROW_GAP) + offset.y,
                              view_rect.width, ROW_HEIGHT)
      if not rl.check_collision_recs(row_rect, view_rect):
        continue
      active = bool(bundle.get("active"))
      bg = rl.Color(31, 72, 48, 235) if active else rl.Color(50, 50, 50, 235)
      rl.draw_rectangle_rounded(row_rect, 0.10, 12, bg)
      if active:
        rl.draw_rectangle_rounded_lines_ex(row_rect, 0.10, 12, 3, rl.Color(80, 220, 130, 220))

      name = _safe_str(bundle.get("name")) or tr("Default")
      rl.draw_text_ex(self._bold_font, name,
                      rl.Vector2(row_rect.x + 26, row_rect.y + 16), 40, 0, rl.Color(255, 255, 255, 255))
      meta = self._meta_line(bundle)
      rl.draw_text_ex(self._font, meta,
                      rl.Vector2(row_rect.x + 26, row_rect.y + 68), 28, 0, rl.Color(165, 165, 165, 255))

      status_text, status_color = self._status_line(bundle)
      status_size = measure_text_cached(self._font, status_text, 30)
      rl.draw_text_ex(self._font, status_text,
                      rl.Vector2(row_rect.x + row_rect.width - status_size.x - 24, row_rect.y + 24),
                      30, 0, status_color)

      if bundle.get("status") == "downloading":
        bar_x = row_rect.x + 26
        bar_y = row_rect.y + ROW_HEIGHT - 32
        bar_w = row_rect.width - 52
        rl.draw_rectangle_rounded(rl.Rectangle(bar_x, bar_y, bar_w, 12), 0.5, 8, rl.Color(30, 30, 30, 255))
        progress = max(0.0, min(100.0, _safe_float(bundle.get("progress"), 0.0))) / 100.0
        if progress > 0:
          rl.draw_rectangle_rounded(rl.Rectangle(bar_x, bar_y, bar_w * progress, 12), 0.5, 8,
                                    rl.Color(105, 175, 255, 255))

      if gui_app.clicked_in(row_rect):
        self.selected_index = _safe_int(bundle.get("index"), -1)
        result = 1
    rl.end_scissor_mode()
    return result


class ModelsLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._current_model = "Default"
    self._model_sm = messaging.SubMaster(["modelManagerSP"])
    self._dialog: MultiOptionDialog | None = None
    self._model_list_dialog: ModelListDialog | None = None
    self._last_refresh = 0.0
    self._last_poll = 0.0
    self._cache_size_ts = 0.0
    self._cache_size_bytes = 0
    self._available_count = 0
    self._download_active = False
    self._download_text = ""
    self._download_visible = False
    self._last_sync_text = tr("Never")
    self._runner_text = "Stock"
    self._reload_model()
    self._poll_models(force=True)
    self._items = self._build_items()
    self._scroller = Scroller(self._items, line_separator=True, spacing=0)

  # --- model state ---------------------------------------------------------

  def _reload_model(self) -> None:
    raw = self._params.get(ACTIVE_BUNDLE_KEY, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    name = ""
    if raw:
      try:
        bundle = json.loads(raw)
        if isinstance(bundle, dict):
          name = str(bundle.get("displayName", "") or bundle.get("internalName", "") or "")
      except (ValueError, TypeError):
        name = ""
    self._current_model = name or "Default"

  def _read_model_message(self):
    try:
      self._model_sm.update(0)
      return self._model_sm["modelManagerSP"]
    except Exception:
      return None

  def _live_bundles(self, mm) -> tuple[list[dict], dict]:
    """Parse modelManagerSP into normalized bundle dicts plus download info."""
    if mm is None:
      return [], {}
    active = getattr(mm, "activeBundle", None)
    active_internal = _safe_str(getattr(active, "internalName", ""))
    active_display = _safe_str(getattr(active, "displayName", ""))
    active_index = _safe_int(getattr(active, "index", None), -1)

    selected = getattr(mm, "selectedBundle", None)
    sel_internal = _safe_str(getattr(selected, "internalName", ""))
    sel_index = _safe_int(getattr(selected, "index", None), -1)
    sel_status = _enum_raw(getattr(selected, "status", 0), DS_NOT_DOWNLOADING)
    sel_progress = 0.0
    sel_eta = 0
    sel_models = _as_list(getattr(selected, "models", []))
    progresses: list[float] = []
    for model in sel_models:
      artifact = getattr(model, "artifact", None)
      if artifact is None:
        continue
      dp = getattr(artifact, "downloadProgress", None)
      if dp is None:
        continue
      progresses.append(_safe_float(getattr(dp, "progress", 0.0), 0.0))
      sel_eta = max(sel_eta, _safe_int(getattr(dp, "eta", 0), 0))
    if progresses:
      sel_progress = sum(progresses) / len(progresses)

    download_info: dict = {}
    if sel_internal or sel_index >= 0:
      download_info = {
        "internal": sel_internal,
        "index": sel_index,
        "status": sel_status,
        "progress": sel_progress,
        "eta": sel_eta,
      }

    bundles: list[dict] = []
    for b in _as_list(getattr(mm, "availableBundles", [])):
      internal = _safe_str(getattr(b, "internalName", ""))
      name = _safe_str(getattr(b, "displayName", "")) or internal
      index = _safe_int(getattr(b, "index", None), -1)
      if not name or index < 0:
        continue
      is_selected = (sel_internal and internal == sel_internal) or (sel_index >= 0 and index == sel_index)
      status = "available"
      status_raw = _enum_raw(getattr(b, "status", 0), DS_NOT_DOWNLOADING)
      progress = 0.0
      eta = 0
      if is_selected:
        status_raw = sel_status
        progress = sel_progress
        eta = sel_eta
        if sel_status == DS_DOWNLOADING:
          status = "downloading"
        elif sel_status == DS_FAILED:
          status = "failed"
        elif sel_status in (DS_DOWNLOADED, DS_CACHED):
          status = "downloaded"
      elif status_raw == DS_FAILED:
        status = "failed"
      elif status_raw in (DS_DOWNLOADED, DS_CACHED):
        status = "downloaded"
      is_active = bool((active_internal and internal == active_internal) or
                       (active_display and name == active_display) or
                       (active_index >= 0 and index == active_index))
      if is_active:
        status = "active"
      bundles.append({
        "index": index,
        "name": name,
        "internal": internal,
        "generation": _safe_int(getattr(b, "generation", 0), 0),
        "is20hz": bool(getattr(b, "is20hz", False)),
        "runner": _enum_raw(getattr(b, "runner", -1), -1),
        "status": status,
        "status_raw": status_raw,
        "progress": progress,
        "eta": eta,
        "active": is_active,
        "selected": bool(is_selected),
      })
    return bundles, download_info

  def _cached_bundles(self) -> list[dict]:
    raw = self._params.get(MODELS_CACHE_KEY, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    if not raw:
      return []
    try:
      data = json.loads(raw)
    except (ValueError, TypeError):
      return []
    raw_bundles = data.get("bundles", []) if isinstance(data, dict) else []
    bundles: list[dict] = []
    for b in _as_list(raw_bundles):
      if not isinstance(b, dict):
        continue
      min_ver = _safe_int(b.get("minimum_selector_version", b.get("minimumSelectorVersion", 0)), 0)
      if not (MIN_SELECTOR_VERSION <= min_ver <= MAX_SELECTOR_VERSION):
        continue
      index = _safe_int(b.get("index"), -1)
      name = _safe_str(b.get("display_name")) or _safe_str(b.get("short_name"))
      if index < 0 or not name:
        continue
      is_active = name == self._current_model or _safe_str(b.get("short_name")) == self._current_model
      bundles.append({
        "index": index,
        "name": name,
        "internal": _safe_str(b.get("short_name")),
        "generation": _safe_int(b.get("generation"), 0),
        "is20hz": bool(b.get("is_20hz", False)),
        "runner": _safe_int(b.get("runner"), -1) if not isinstance(b.get("runner"), str) else -1,
        "status": "active" if is_active else "available",
        "status_raw": DS_NOT_DOWNLOADING,
        "progress": 0.0,
        "eta": 0,
        "active": is_active,
        "selected": False,
      })
    return bundles

  def _available_bundles(self) -> list[tuple[str, int]]:
    """Return (display name, download index) pairs from modelManagerSP."""
    try:
      self._model_sm.update(0)
      bundles = self._model_sm["modelManagerSP"].availableBundles
      result: list[tuple[str, int]] = []
      for b in bundles:
        name = str(getattr(b, "displayName", "") or getattr(b, "internalName", "") or "").strip()
        index = getattr(b, "index", None)
        if name and index is not None:
          result.append((name, int(index)))
      return result
    except Exception:
      return []

  def _bundle_list(self) -> list[dict]:
    """Full normalized list from live message, falling back to the cached JSON."""
    mm = self._read_model_message()
    live, _ = self._live_bundles(mm)
    if live:
      return live
    pairs = self._available_bundles()
    cached = {b["index"]: b for b in self._cached_bundles()}
    if pairs:
      result = []
      for name, index in pairs:
        info = cached.get(index)
        if info is not None:
          info = dict(info)
          info["name"] = name
          info["active"] = name == self._current_model
          if info["active"]:
            info["status"] = "active"
          result.append(info)
        else:
          active = name == self._current_model
          result.append({
            "index": index,
            "name": name,
            "internal": "",
            "generation": 0,
            "is20hz": False,
            "runner": -1,
            "status": "active" if active else "available",
            "status_raw": DS_NOT_DOWNLOADING,
            "progress": 0.0,
            "eta": 0,
            "active": active,
            "selected": False,
          })
      return result
    return list(cached.values())

  def _refresh_cache_size(self) -> int:
    now = time.monotonic()
    if now - self._cache_size_ts >= 5.0:
      self._cache_size_ts = now
      total = 0
      root = _model_dir()
      try:
        for dirpath, _, filenames in os.walk(root):
          for filename in filenames:
            try:
              total += os.path.getsize(os.path.join(dirpath, filename))
            except OSError:
              pass
      except OSError:
        total = 0
      self._cache_size_bytes = total
    return self._cache_size_bytes

  def _update_sync_text(self) -> None:
    raw = self._params.get(LAST_SYNC_KEY, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    if not raw:
      self._last_sync_text = tr("Never")
      return
    try:
      last_ns = int(float(raw))
    except (TypeError, ValueError):
      self._last_sync_text = tr("Never")
      return
    if last_ns <= 0:
      self._last_sync_text = tr("Never")
      return
    age_s = max(0.0, (time.monotonic_ns() - last_ns) / 1e9)
    # Values written before a reboot can be in the future relative to monotonic time.
    if age_s > 365 * 86400:
      self._last_sync_text = tr("Recently")
    else:
      self._last_sync_text = _format_age(age_s)

  def _update_runner_text(self, bundles: list[dict]) -> None:
    runner = -1
    for b in bundles:
      if b.get("active"):
        runner = _safe_int(b.get("runner"), -1)
        break
    if runner < 0:
      try:
        raw = self._params.get("ModelRunnerTypeCache", encoding="utf-8")
        if isinstance(raw, bytes):
          raw = raw.decode("utf-8", "replace")
        runner = int(str(raw))
      except (TypeError, ValueError):
        runner = -1
    if runner in RUNNER_NAMES:
      self._runner_text = RUNNER_NAMES[runner]
    else:
      self._runner_text = "Stock"

  def _poll_models(self, force: bool = False) -> None:
    now = time.monotonic()
    if not force and now - self._last_poll < 1.0:
      return
    self._last_poll = now
    if now - self._last_refresh >= 2.0 or force:
      self._last_refresh = now
      self._reload_model()

    mm = self._read_model_message()
    live, download_info = self._live_bundles(mm)
    if live:
      self._available_count = len(live)
    else:
      self._available_count = len(self._bundle_list())

    self._download_visible = False
    self._download_active = False
    self._download_text = ""
    if download_info:
      status = download_info["status"]
      progress = max(0.0, min(100.0, download_info["progress"]))
      eta = download_info["eta"]
      if status == DS_DOWNLOADING:
        self._download_visible = True
        self._download_active = True
        self._download_text = f"{tr('Downloading')} {progress:.0f}%"
        if eta > 0:
          self._download_text += f" · {tr('ETA')} {eta}s"
      elif status == DS_FAILED:
        self._download_visible = True
        self._download_text = tr("Download failed")
      elif status in (DS_DOWNLOADED, DS_CACHED):
        self._download_visible = True
        self._download_text = tr("Download complete")
    else:
      raw_index = self._params.get(DOWNLOAD_INDEX_KEY, encoding="utf-8")
      if isinstance(raw_index, bytes):
        raw_index = raw_index.decode("utf-8", "replace")
      if raw_index:
        self._download_visible = True
        self._download_active = True
        self._download_text = tr("Preparing download...")

    self._update_sync_text()
    self._update_runner_text(live)
    self._refresh_cache_size()

  # --- items ---------------------------------------------------------------

  def _build_items(self) -> list[Widget]:
    lagd_action = ToggleAction(initial_state=self._params.get_bool("LagdToggle"))
    lagd_action.callback = lambda a=lagd_action: self._params.put_bool("LagdToggle", a.state)
    lagd_item = ListItem(title=tr("Live Learning Steer Delay"), description=tr(LAGD_DESC), action_item=lagd_action)

    try:
      delay_val = float(self._params.get("LagdToggledelay", encoding="utf-8") or 0.2)
    except (TypeError, ValueError):
      delay_val = 0.2
    self._delay_item = float_item(
      tr("Adjust Software Delay"), tr(LAGD_DELAY_DESC),
      value=delay_val, min_val=0.05, max_val=0.50, step=0.01,
      callback=lambda v: self._params.put("LagdToggledelay", f"{v:.2f}"),
      label_fn=lambda v: f"{v:.2f}s",
    )
    self._delay_item.set_visible(lambda: not self._params.get_bool("LagdToggle"))

    self._download_item = text_item(tr("Model Download Status"), self._download_status_text)
    self._download_item.set_visible(lambda: self._download_visible)
    self._cache_item = text_item(tr("Model Cache Size"), self._cache_size_text)
    self._sync_item = text_item(tr("Last Model Sync"), self._last_sync_text_value)
    self._runner_item = text_item(tr("Active Model Runner"), self._runner_text_value)

    return [
      button_item(tr("Current Model"), tr("SELECT"), lambda: self._current_model,
                  callback=self._select_model),
      button_item(tr("Available Models"), tr("VIEW"),
                  lambda: self._available_models_desc(), callback=self._show_model_list),
      self._download_item,
      self._cache_item,
      self._sync_item,
      self._runner_item,
      button_item(tr("Refresh Model List"), tr("REFRESH"),
                  tr("Request the latest model list from the server."), callback=self._refresh_models),
      button_item(tr("Clear Model Cache"), tr("CLEAR"), tr(CLEAR_CACHE_MSG), callback=self._clear_cache_prompt),
      lagd_item,
      self._delay_item,
    ]

  def _available_models_desc(self) -> str:
    base = tr(AVAILABLE_MODELS_DESC)
    if self._available_count > 0:
      return f"{base} ({self._available_count})"
    return base

  def _download_status_text(self) -> str:
    return self._download_text

  def _cache_size_text(self) -> str:
    return _format_bytes(self._cache_size_bytes)

  def _last_sync_text_value(self) -> str:
    return self._last_sync_text

  def _runner_text_value(self) -> str:
    return self._runner_text

  # --- model browser -------------------------------------------------------

  def _show_model_list(self) -> None:
    self._poll_models(force=True)
    bundles = self._bundle_list()
    if not bundles:
      gui_app.set_modal_overlay(lambda: alert_dialog(tr(NO_MODELS_MSG)))
      return
    self._model_list_dialog = ModelListDialog(bundles, current=self._current_model)
    gui_app.set_modal_overlay(self._model_list_dialog, callback=self._on_model_list_selected)

  def _on_model_list_selected(self, result: int) -> None:
    dialog, self._model_list_dialog = self._model_list_dialog, None
    if result != 1 or dialog is None or dialog.selected_index is None:
      return
    if dialog.selected_index < 0:
      self._params.remove(ACTIVE_BUNDLE_KEY)
      self._reload_model()
      return
    self._params.put(DOWNLOAD_INDEX_KEY, str(dialog.selected_index))
    gui_app.set_modal_overlay(lambda: alert_dialog(tr(DOWNLOAD_STARTED_MSG)))

  # --- existing actions ----------------------------------------------------

  def _select_model(self) -> None:
    bundles = self._available_bundles()
    if not bundles:
      gui_app.set_modal_overlay(lambda: alert_dialog(tr(NO_MODELS_MSG)))
      return
    options = [tr("Default")] + [name for name, _ in bundles]
    self._dialog = MultiOptionDialog(tr("Select a Model"), options, current=self._current_model)
    gui_app.set_modal_overlay(self._dialog, callback=self._handle_model_selected)

  def _handle_model_selected(self, result: int) -> None:
    dialog, self._dialog = self._dialog, None
    if result != 1 or dialog is None or not dialog.selection:
      return
    if dialog.selection == tr("Default"):
      self._params.remove(ACTIVE_BUNDLE_KEY)
      self._reload_model()
      return
    for name, index in self._available_bundles():
      if name == dialog.selection:
        self._params.put(DOWNLOAD_INDEX_KEY, str(index))
        gui_app.set_modal_overlay(lambda: alert_dialog(tr(DOWNLOAD_STARTED_MSG)))
        break

  def _refresh_models(self) -> None:
    try:
      self._params.put(LAST_SYNC_KEY, "0")
    except Exception:
      pass
    gui_app.set_modal_overlay(lambda: alert_dialog(tr("Fetching Latest Models")))

  def _clear_cache_prompt(self) -> None:
    gui_app.set_modal_overlay(lambda: confirm_dialog(tr(CLEAR_CACHE_MSG), tr("Clear Cache"), tr("Cancel")),
                              callback=self._clear_cache_confirmed)

  def _clear_cache_confirmed(self, result: int) -> None:
    if result != 1:
      return
    try:
      self._params.put_bool("ModelManager_ClearCache", True)
      self._cache_size_ts = 0.0
    except Exception:
      pass

  def _render(self, rect: rl.Rectangle):
    self._poll_models()
    self._scroller.render(rect)
