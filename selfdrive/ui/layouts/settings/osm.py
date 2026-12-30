"""Map / OSM settings panel (ported from sunnypilot's OsmPanel)."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
from collections import deque
from datetime import datetime

import pyray as rl
import requests

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.list_view import text_item, ListItem, ToggleAction
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog, alert_dialog
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.bluepilot.ui.lib.bp_actions import value_button_item
from openpilot.bluepilot.ui.lib.i18n import tr

def _text_safe(value) -> str:
  if isinstance(value, str):
    return value
  if isinstance(value, bytes):
    return value.decode("utf-8", "replace")
  return ""


MAP_PATH = "/data/media/0/osm/offline"
NATIONS_URL = "https://raw.githubusercontent.com/pfeiferj/openpilot-mapd/main/nation_bounding_boxes.json"
STATES_URL = "https://raw.githubusercontent.com/pfeiferj/openpilot-mapd/main/us_states_bounding_boxes.json"
CACHE_MAX_AGE = 7 * 24 * 3600
REFRESH_INTERVAL = 1.0
SIZE_REFRESH_INTERVAL = 10.0
NONE_LOCATION = ("== None ==", "")
ALL_STATES = ("All States (~4.8 GB)", "All")
HTTP_TIMEOUT = 15


def _cache_dir() -> str:
  base = os.environ.get("BP_DATA_DIR", "/data")
  path = os.path.join(base, "bp_osm_cache")
  try:
    os.makedirs(path, exist_ok=True)
    return path
  except OSError:
    path = os.path.join(tempfile.gettempdir(), "bp_osm_cache")
    os.makedirs(path, exist_ok=True)
    return path


def _read_str(params, key: str, default: str = "") -> str:
  if params is None:
    return default
  try:
    value = params.get(key, encoding="utf-8")
  except TypeError:
    try:
      value = params.get(key)
    except Exception:
      return default
  except Exception:
    return default
  if isinstance(value, bytes):
    value = value.decode("utf-8", "replace")
  if value is None:
    return default
  return str(value)


def _read_bool(params, key: str, default: bool = False) -> bool:
  if params is None:
    return default
  try:
    return bool(params.get_bool(key))
  except Exception:
    return default


def _read_auto_speed_limit_enabled(params, default: bool = True) -> bool:
  """Missing/empty NavAutoSpeedLimitEnabled defaults to ON."""
  raw = _read_str(params, "NavAutoSpeedLimitEnabled", "").strip().lower()
  if raw == "":
    return default
  return raw in ("1", "true", "yes", "on")


def _local_ip() -> str:
  """Best-effort LAN IP shown to the user for the phone/PC destination page."""
  try:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
      s.connect(("8.8.8.8", 80))
      ip = s.getsockname()[0]
    finally:
      s.close()
    if ip and not ip.startswith("127."):
      return ip
  except Exception:
    pass
  try:
    import socket
    return socket.gethostbyname(socket.gethostname())
  except Exception:
    return ""


def _is_number(text: str) -> bool:
  try:
    float(text)
    return True
  except (TypeError, ValueError):
    return False


def _search_locations(query: str, locations: list[tuple[str, str]]) -> list[tuple[str, str]]:
  if not query:
    return list(locations)
  terms = [t for t in re.sub(r"[^a-zA-Z0-9\s]", " ", query).lower().split() if t]
  if not terms:
    return list(locations)
  return [(title, code) for title, code in locations if all(t in title.lower() for t in terms)]


def _format_time(seconds: float) -> str:
  seconds = max(0, int(seconds))
  minutes, secs = divmod(seconds, 60)
  if minutes > 0:
    return f"{minutes}m {secs}s"
  return f"{secs}s"


def _format_size(size: int | None) -> str:
  if size is None:
    return tr("Calculating...")
  gb = 1024 * 1024 * 1024
  mb = 1024 * 1024
  if size < gb:
    return f"{size / mb:.2f} MB"
  return f"{size / gb:.2f} GB"


def _format_download_status(progress: dict) -> str:
  total = int(progress.get("total_files", 0) or 0)
  downloaded = int(progress.get("downloaded_files", 0) or 0)
  if total <= 0:
    return tr("Ready")
  if downloaded >= total:
    return tr("Downloaded")
  percent = int(100.0 * downloaded / total)
  return f"{downloaded}/{total} ({percent}%)"


class OsmLayout(Widget):
  """Map panel: mapd version, offline map management and country/state download."""

  def __init__(self):
    super().__init__()
    self._params = Params()
    try:
      self._mem_params = Params("/dev/shm/params")
    except Exception:
      self._mem_params = None
    self._keyboard = Keyboard(min_text_size=0)
    self._dialog: MultiOptionDialog | None = None
    self._place_search: dict | None = None
    self._place_results: list[tuple[str, dict]] = []
    self._place_dialog: MultiOptionDialog | None = None
    self._locations: dict[str, list[tuple[str, str]] | None] = {"country": None, "state": None}
    self._fetch: dict | None = None
    self._last_refresh = 0.0
    self._map_size: int | None = None
    self._map_size_ts = 0.0
    self._size_busy = False
    self._deleting = False
    self._rate_history: deque[float] = deque(maxlen=10)
    self._eta_text = ""
    self._eta_update = 0.0
    self._last_dl_ts: float | None = None
    self._state: dict = {
      "version": "Loading...",
      "location_title": "",
      "location_name": "",
      "state_title": "",
      "download_in_progress": False,
      "failed": False,
      "status": "",
      "progress": {},
      "update_button": "UPDATE",
      "download_button": "Calculating...",
    }
    self._items = self._build_items()
    self._refresh_data()
    self._scroller = Scroller(self._items, line_separator=True, spacing=0)

  # --- state helpers -------------------------------------------------------

  def _get_mem(self, key: str) -> str:
    value = _read_str(self._mem_params, key)
    if not value:
      value = _read_str(self._params, key)
    return value

  def _is_metered(self) -> bool:
    try:
      from openpilot.selfdrive.ui.ui_state import UIState

      sm = UIState().sm
      if sm.alive["deviceState"] and sm.valid["deviceState"]:
        return bool(sm["deviceState"].networkMetered)
    except Exception:
      pass
    return False

  def _build_items(self) -> list[Widget]:
    self._version_item = text_item(tr("Mapd Version"), lambda: self._state["version"])
    self._maps_item = value_button_item(
      tr("Downloaded Maps"), lambda: self._state["download_button"], tr("DELETE"),
      callback=self._on_delete_maps)
    self._eta_item = text_item(tr("Offline Maps ETA"), lambda: self._eta_text)
    self._eta_item.set_visible(False)
    self._elapsed_item = text_item(tr("Time Elapsed"), lambda: self._state.get("elapsed", ""))
    self._elapsed_item.set_visible(False)
    self._update_item = value_button_item(
      tr("Database Update"), lambda: self._state["status"], lambda: self._state["update_button"],
      callback=self._on_update_clicked)
    self._country_item = value_button_item(
      tr("Country"), lambda: self._country_value(), tr("SELECT"),
      callback=self._on_country_clicked, enabled=self._country_enabled)
    self._state_item = value_button_item(
      tr("State"), lambda: self._state_value(), tr("SELECT"),
      callback=self._on_state_clicked, enabled=self._state_enabled)
    self._state_item.set_visible(False)

    # HUD skin and AMap online navigation (navd) settings
    self._hud_style_item = value_button_item(
      tr("HUD Style"), self._hud_style_value, tr("SELECT"),
      callback=self._on_hud_style_clicked)
    nav_action = ToggleAction(initial_state=_read_bool(self._params, "OnlineNavigationEnabled"))
    nav_action.callback = lambda a=nav_action: self._params.put_bool("OnlineNavigationEnabled", a.state)
    self._online_nav_item = ListItem(
      title=tr("Online Navigation (AMap)"),
      description=tr("Enable AMap Web Service driving navigation via navd"),
      action_item=nav_action)
    self._amap_key_item = value_button_item(
      tr("AMap Web Service Key"), self._amap_key_value, tr("EDIT"),
      callback=self._on_amap_key_clicked)
    self._nav_dest_item = value_button_item(
      tr("Navigation Destination"), self._nav_dest_value, tr("SET"),
      description=tr("Coordinate format: lon,lat"),
      callback=self._on_nav_dest_clicked)
    self._nav_place_item = value_button_item(
      tr("Search Destination by Place Name"), self._nav_dest_value, tr("SEARCH"),
      description=tr("Search Chinese place names or addresses via AMap"),
      callback=self._on_nav_place_clicked)
    auto_limit_action = ToggleAction(initial_state=_read_auto_speed_limit_enabled(self._params))
    auto_limit_action.callback = lambda a=auto_limit_action: self._params.put_bool(
      "NavAutoSpeedLimitEnabled", a.state)
    self._nav_auto_limit_item = ListItem(
      title=tr("Auto Adjust Max Speed to Map Limit"),
      description=tr("Use the navigation/map speed limit as the maximum set speed; "
                     "fall back to the set speed when no map limit"),
      action_item=auto_limit_action)
    self._nav_web_item = text_item(
      tr("Phone/PC Input URL"), self._nav_web_url,
      description=tr("Open this address on a phone or PC to type Chinese place names"))
    self._nav_home_item = value_button_item(
      tr("Set Home Coordinates"), self._preset_value("NavHome"), tr("SET"),
      callback=lambda: self._prompt_nav_coord("NavHome"))
    self._nav_work_item = value_button_item(
      tr("Set Work Coordinates"), self._preset_value("NavWork"), tr("SET"),
      callback=lambda: self._prompt_nav_coord("NavWork"))
    return [
      self._version_item,
      self._maps_item,
      self._eta_item,
      self._elapsed_item,
      self._update_item,
      self._country_item,
      self._state_item,
      self._hud_style_item,
      self._online_nav_item,
      self._amap_key_item,
      self._nav_dest_item,
      self._nav_place_item,
      self._nav_auto_limit_item,
      self._nav_web_item,
      self._nav_home_item,
      self._nav_work_item,
    ]

  # --- HUD / online navigation helpers -------------------------------------

  def _hud_style_value(self) -> str:
    style = _read_str(self._params, "OnroadHudStyle", "new").lower()
    return tr("Classic HUD") if style == "classic" else tr("New HUD")

  def _on_hud_style_clicked(self):
    options = [tr("New HUD"), tr("Classic HUD")]
    dialog = MultiOptionDialog(tr("HUD Style"), options, current=self._hud_style_value())
    gui_app.set_modal_overlay(dialog, callback=lambda res: self._on_hud_style_selected(dialog, res))

  def _on_hud_style_selected(self, dialog, result: int):
    if result != 1:
      return
    style = "classic" if dialog.selection == tr("Classic HUD") else "new"
    self._params.put("OnroadHudStyle", style)
    from openpilot.selfdrive.ui.onroad.hud_renderer import clear_hud_style_cache
    clear_hud_style_cache()

  def _amap_key_value(self) -> str:
    key = _read_str(self._params, "NavAmapKey")
    return ("*" * min(6, len(key)) + "...") if key else "--"

  def _on_amap_key_clicked(self):
    self._prompt_keyboard(tr("AMap Web Service Key"), "NavAmapKey")

  def _nav_dest_value(self) -> str:
    return self._preset_value("NavDestination")()

  def _preset_value(self, key: str):
    def _value() -> str:
      raw = _read_str(self._params, key)
      if not raw:
        return "--"
      try:
        data = json.loads(raw)
        name = _text_safe(data.get("name"))
        if name:
          return name
        return f"{data.get('lon', '?')},{data.get('lat', '?')}"
      except Exception:
        return raw[:26]
    return _value

  def _nav_web_url(self) -> str:
    port = 8765
    try:
      from openpilot.selfdrive.navigation.navd import WEB_PORT
      port = int(WEB_PORT)
    except Exception:
      pass
    ip = _local_ip()
    return f"http://{ip}:{port}" if ip else f"http://<car-ip>:{port}"

  def _on_nav_dest_clicked(self):
    self._prompt_keyboard(tr("Navigation Destination"), "NavDestination",
                          tr("Coordinates: lon,lat[,name] or place name"))

  def _on_nav_place_clicked(self):
    self._prompt_keyboard(tr("Search Destination by Place Name"), "NavDestination",
                          tr("Coordinates: lon,lat[,name] or place name"))

  def _prompt_nav_coord(self, key: str):
    self._prompt_keyboard(tr("Navigation Destination"), key,
                          tr("Coordinates: lon,lat[,name] or place name"))

  def _prompt_keyboard(self, title: str, key: str, sub_title: str = ""):
    self._keyboard._input_box.text = ""
    self._keyboard.set_title(title, sub_title)
    gui_app.set_modal_overlay(
      self._keyboard,
      callback=lambda result, k=key: self._on_keyboard_result(k, result))

  def _on_keyboard_result(self, key: str, result: int):
    if result != 1:
      return
    value = self._keyboard.text.strip()
    if key == "NavAmapKey":
      if value:
        self._params.put("NavAmapKey", value)
      return
    self._submit_destination_text(key, value)

  def _submit_destination_text(self, key: str, value: str):
    if not value:
      return
    # Coordinate input: lon,lat (optionally name after a second comma)
    parts = [p.strip() for p in value.split(",")]
    if len(parts) >= 2:
      try:
        lon, lat = float(parts[0]), float(parts[1])
      except ValueError:
        lon = lat = None
      if lon is not None:
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
          gui_app.set_modal_overlay(lambda: alert_dialog(tr("Coordinate format: lon,lat")))
          return
        name = parts[2] if len(parts) > 2 and parts[2] else f"{lon:.5f},{lat:.5f}"
        self._save_destination(key, lon, lat, name)
        return
      if _is_number(parts[0]):
        # Numeric first field that failed validation: malformed coordinates.
        gui_app.set_modal_overlay(lambda: alert_dialog(tr("Coordinate format: lon,lat")))
        return
    # Otherwise resolve as a Chinese/English place name or address via AMap.
    self._start_place_search(key, value)

  def _save_destination(self, key: str, lon: float, lat: float, name: str):
    try:
      self._params.put(key, json.dumps({"lon": lon, "lat": lat, "name": name}, ensure_ascii=False))
    except Exception:
      try:
        self._params.put(key, f"{lon:.6f},{lat:.6f},{name}")
      except Exception:
        pass

  def _start_place_search(self, key: str, query: str):
    state = {"key": key, "query": query, "done": False, "results": [], "error": ""}
    self._place_search = state
    gui_app.set_modal_overlay(lambda: alert_dialog(tr("Searching...")))
    threading.Thread(target=self._place_search_worker, args=(state,), daemon=True).start()

  def _place_search_worker(self, state: dict):
    try:
      from openpilot.selfdrive.navigation.navd import search_places
      amap_key = _read_str(self._params, "NavAmapKey").strip()
      if not amap_key:
        raise RuntimeError("AMap key not set")
      results = search_places(amap_key, state["query"])
      state.update(done=True, results=results, error="")
    except Exception as e:
      state.update(done=True, results=[], error=str(e))

  def _poll_place_search(self) -> None:
    state = self._place_search
    if state is None or not state.get("done"):
      return
    self._place_search = None
    query = state.get("query", "")
    error = state.get("error", "")
    results = state.get("results", [])
    if error:
      msg = tr("Place search failed: ") + error
      gui_app.set_modal_overlay(lambda m=msg: alert_dialog(m))
      return
    if not results:
      gui_app.set_modal_overlay(
        lambda q=query: alert_dialog(tr("No results found for keywords: %1").replace("%1", q)))
      return
    results = results[:8]
    labels: list[str] = []
    pairs: list[tuple[str, dict]] = []
    for r in results:
      area = r.get("district") or r.get("city") or ""
      addr = r.get("address") or ""
      extra = " ".join(x for x in (area, addr) if x)
      label = r.get("name", "") + (f" · {extra}" if extra else "")
      label = label[:48]
      if any(label == existing for existing in labels):
        label = f"{label} ({len(labels) + 1})"
      labels.append(label)
      pairs.append((label, r))
    dialog = MultiOptionDialog(tr("Select Destination"), labels)
    self._place_dialog = dialog
    self._place_results = pairs
    gui_app.set_modal_overlay(dialog,
                              callback=lambda res: self._on_place_selected(dialog, res))

  def _on_place_selected(self, dialog, result: int) -> None:
    selection = getattr(dialog, "selection", None)
    pairs = self._place_results
    self._place_results = []
    self._place_dialog = None
    if result != 1 or selection is None:
      return
    pick = None
    for label, item in pairs:
      if label == selection:
        pick = item
        break
    if pick is None:
      return
    self._save_destination(
      "NavDestination",
      float(pick["lon"]), float(pick["lat"]),
      str(pick.get("name") or selection),
    )


  def _country_value(self) -> str:
    if self._fetch is not None and self._fetch["kind"] == "country" and not self._fetch["done"]:
      return tr("Fetching Country list...")
    return self._state["location_title"] or "== None =="

  def _state_value(self) -> str:
    if self._fetch is not None and self._fetch["kind"] == "state" and not self._fetch["done"]:
      return tr("Fetching State list...")
    return self._state["state_title"] or tr("All")

  def _country_enabled(self) -> bool:
    return not self._state["download_in_progress"] and self._fetch is None

  def _state_enabled(self) -> bool:
    return not self._state["download_in_progress"] and self._fetch is None

  # --- periodic refresh ----------------------------------------------------

  def _refresh_data(self) -> None:
    version = _read_str(self._params, "MapdVersion") or "Loading..."
    location_title = _read_str(self._params, "OsmLocationTitle")
    location_name = _read_str(self._params, "OsmLocationName")
    state_title = _read_str(self._params, "OsmStateTitle")
    last_dl_str = _read_str(self._params, "OsmDownloadedDate")

    # Mirror the Qt panel: drop location params when no country is selected.
    if not location_name:
      for key in ("OsmLocal", "OsmLocationName", "OsmLocationTitle", "OsmStateName", "OsmStateTitle"):
        try:
          if _read_str(self._params, key):
            self._params.remove(key)
        except Exception:
          pass
      location_title = ""
      state_title = ""
    elif location_name != "US":
      for key in ("OsmStateName", "OsmStateTitle"):
        try:
          if _read_str(self._params, key):
            self._params.remove(key)
        except Exception:
          pass
      state_title = ""

    try:
      self._last_dl_ts = float(last_dl_str) if last_dl_str else None
    except ValueError:
      self._last_dl_ts = None

    progress_str = _read_str(self._params, "OSMDownloadProgress")
    if not progress_str:
      progress_str = self._get_mem("OSMDownloadProgress")
    progress: dict = {}
    if progress_str:
      try:
        parsed = json.loads(progress_str)
        if isinstance(parsed, dict):
          progress = parsed
      except (ValueError, TypeError):
        progress = {}

    download_locations = self._get_mem("OSMDownloadLocations")
    download_in_progress = bool(download_locations)
    pending = _read_bool(self._params, "OsmDbUpdatesCheck")

    total_files = int(progress.get("total_files", 0) or 0)
    downloaded_files = int(progress.get("downloaded_files", 0) or 0)
    failed = bool(total_files and download_in_progress and self._last_dl_ts is None
                  and downloaded_files < total_files)

    if pending and not download_in_progress and not total_files:
      status = tr("Download starting...")
    elif failed:
      status = tr("Error: Invalid download. Retry.")
    elif download_in_progress and total_files > downloaded_files:
      status = _format_download_status(progress)
    elif download_in_progress and downloaded_files >= total_files:
      status = tr("Download complete!")
    elif self._last_dl_ts is not None:
      try:
        status = datetime.fromtimestamp(self._last_dl_ts).strftime("%Y-%m-%d %H:%M:%S")
      except (OSError, OverflowError, ValueError):
        status = ""
    else:
      status = ""

    elapsed_text = ""
    eta_text = ""
    if download_in_progress and self._last_dl_ts is not None:
      elapsed_text = self._calculate_elapsed(progress)
      eta_text = self._calculate_eta(progress)
      self._eta_text = eta_text

    self._state.update({
      "version": version,
      "location_title": location_title,
      "location_name": location_name,
      "state_title": state_title,
      "download_in_progress": download_in_progress,
      "failed": failed,
      "status": status,
      "progress": progress,
      "elapsed": elapsed_text,
      "update_button": "REFRESH" if (download_in_progress and not failed) else "UPDATE",
      "download_button": tr("Deleting...") if self._deleting else _format_size(self._map_size),
    })
    self._eta_item.set_visible(bool(elapsed_text))
    self._elapsed_item.set_visible(bool(elapsed_text))
    self._state_item.set_visible(location_name == "US")
    if location_name == "US":
      # Keep the US state list warm so the State row responds immediately.
      if self._locations["state"] is None and self._fetch is None:
        self._start_fetch("state")

  def _calculate_elapsed(self, progress: dict) -> str:
    if "total_files" not in progress or "downloaded_files" not in progress:
      return tr("Calculating...")
    total = int(progress.get("total_files", 0) or 0)
    downloaded = int(progress.get("downloaded_files", 0) or 0)
    if downloaded >= total or total <= 0:
      return tr("Downloaded")
    if self._last_dl_ts is None:
      return tr("Calculating...")
    elapsed = time.time() - self._last_dl_ts
    if elapsed <= 0 or downloaded == 0:
      return tr("Calculating...")
    return _format_time(elapsed)

  def _calculate_eta(self, progress: dict) -> str:
    now = time.monotonic()
    if now - self._eta_update < 1.0 and self._eta_text:
      return self._eta_text
    self._eta_update = now
    if "total_files" not in progress or "downloaded_files" not in progress:
      return self._eta_text or tr("Calculating ETA...")
    total = int(progress.get("total_files", 0) or 0)
    downloaded = int(progress.get("downloaded_files", 0) or 0)
    if total <= 0:
      return tr("Ready")
    if downloaded >= total:
      return tr("Downloaded")
    if self._last_dl_ts is None:
      return tr("Calculating ETA...")
    elapsed = time.time() - self._last_dl_ts
    if elapsed <= 0 or downloaded == 0:
      return tr("Calculating ETA...")
    rate = downloaded / float(elapsed)
    self._rate_history.append(rate)
    if len(self._rate_history) < 3:
      return tr("Calculating ETA...")
    weighted = sum(r * (i + 1) for i, r in enumerate(self._rate_history))
    avg_rate = 2.0 * weighted / (len(self._rate_history) * (len(self._rate_history) + 1))
    if avg_rate <= 0:
      return tr("Calculating ETA...")
    remaining = (total - downloaded) / avg_rate
    if remaining <= 0:
      return self._eta_text or tr("Calculating ETA...")
    return tr("Time remaining: ") + _format_time(remaining)

  def _update_map_size(self) -> None:
    if self._size_busy:
      return
    now = time.monotonic()
    if self._map_size is not None and now - self._map_size_ts < SIZE_REFRESH_INTERVAL:
      return
    self._size_busy = True
    threading.Thread(target=self._map_size_worker, daemon=True).start()

  def _map_size_worker(self) -> None:
    total = 0
    try:
      for root, _, files in os.walk(MAP_PATH):
        for name in files:
          try:
            total += os.path.getsize(os.path.join(root, name))
          except OSError:
            pass
    except OSError:
      total = 0
    self._map_size = total
    self._map_size_ts = time.monotonic()
    self._size_busy = False

  # --- actions -------------------------------------------------------------

  def _on_delete_maps(self) -> None:
    if self._deleting:
      return
    gui_app.set_modal_overlay(
      lambda: confirm_dialog(
        tr("This will delete ALL downloaded maps\n\nAre you sure you want to delete all the maps?"),
        tr("Yes, delete all the maps."), tr("Cancel")),
      callback=self._on_delete_confirmed,
    )

  def _on_delete_confirmed(self, result: int) -> None:
    if result != 1:
      return
    self._deleting = True
    self._state["download_button"] = tr("Deleting...")
    threading.Thread(target=self._delete_maps_worker, daemon=True).start()

  def _delete_maps_worker(self) -> None:
    try:
      shutil.rmtree(MAP_PATH, ignore_errors=True)
    except Exception:
      pass
    self._map_size = 0
    self._map_size_ts = 0.0
    self._deleting = False

  def _show_download_confirm(self, message: str = "") -> None:
    metered = self._is_metered()
    msg = message or tr("This will start the download process and it might take a while to complete.")
    if metered:
      msg += "\n\n" + tr("Warning: You are on a metered connection!")
    button = tr("Continue on Metered") if metered else tr("Start Download")
    gui_app.set_modal_overlay(lambda: confirm_dialog(msg, button, tr("Cancel")),
                              callback=self._on_download_confirmed)

  def _on_download_confirmed(self, result: int) -> None:
    if result != 1:
      return
    try:
      self._params.put_bool("OsmDbUpdatesCheck", True)
    except Exception:
      pass
    self._refresh_data()

  def _on_update_clicked(self) -> None:
    if self._state["download_in_progress"] and not self._state["failed"]:
      self._refresh_data()
      return
    self._show_download_confirm()

  # --- location fetching / selection --------------------------------------

  def _start_fetch(self, kind: str) -> None:
    if self._fetch is not None and self._fetch["kind"] == kind and not self._fetch["done"]:
      return
    if self._locations[kind] is not None:
      self._show_search(kind)
      return
    self._fetch = {"kind": kind, "done": False, "error": None, "data": None}
    threading.Thread(target=self._fetch_worker, args=(kind,), daemon=True).start()

  def _fetch_worker(self, kind: str) -> None:
    url = NATIONS_URL if kind == "country" else STATES_URL
    filename = "countries.json" if kind == "country" else "us_states.json"
    cache_path = os.path.join(_cache_dir(), filename)
    data = None
    error = None
    try:
      if os.path.isfile(cache_path) and time.time() - os.path.getmtime(cache_path) < CACHE_MAX_AGE:
        with open(cache_path, encoding="utf-8") as f:
          data = json.load(f)
      if data is None:
        response = requests.get(url, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        try:
          with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        except OSError:
          pass
    except Exception:
      error = "fetch"
      try:
        if os.path.isfile(cache_path):
          with open(cache_path, encoding="utf-8") as f:
            data = json.load(f)
          error = None
      except Exception:
        data = None
    self._fetch.update({"done": True, "error": error, "data": data})

  def _parse_locations(self, kind: str, data: dict) -> list[tuple[str, str]]:
    locations: list[tuple[str, str]] = []
    if isinstance(data, dict):
      for code, info in data.items():
        if isinstance(info, dict):
          full_name = str(info.get("full_name", code))
        else:
          full_name = str(code)
        locations.append((full_name, str(code)))
    locations.sort(key=lambda item: item[0].lower())
    if kind == "country":
      locations.insert(0, NONE_LOCATION)
    else:
      locations.insert(0, ALL_STATES)
    return locations

  def _poll_fetch(self) -> None:
    if self._fetch is None or not self._fetch["done"]:
      return
    fetch = self._fetch
    self._fetch = None
    kind = fetch["kind"]
    if fetch["error"] or not isinstance(fetch["data"], dict):
      gui_app.set_modal_overlay(lambda: alert_dialog(tr("Failed to fetch location list. Check your network connection.")))
      return
    self._locations[kind] = self._parse_locations(kind, fetch["data"])
    self._show_search(kind)

  def _show_search(self, kind: str) -> None:
    self._keyboard.clear()
    if kind == "country":
      self._keyboard.set_title(tr("Search Country"),
                               tr("Enter search keywords, or leave blank to list all countries."))
    else:
      self._keyboard.set_title(tr("Search State"),
                               tr("Enter search keywords, or leave blank to list all states."))
    gui_app.set_modal_overlay(self._keyboard,
                              callback=lambda result: self._on_search_submitted(kind, result))

  def _on_search_submitted(self, kind: str, result: int) -> None:
    if result != 1:
      return
    query = self._keyboard.text.strip()
    locations = self._locations[kind] or []
    matches = _search_locations(query, locations)
    if not matches:
      gui_app.set_modal_overlay(
        lambda: alert_dialog(tr("No results found for keywords: %1").replace("%1", query)))
      return
    titles = [title for title, _ in matches]
    self._dialog = MultiOptionDialog(tr("Select Country") if kind == "country" else tr("Select State"), titles)
    gui_app.set_modal_overlay(self._dialog,
                              callback=lambda res: self._on_location_selected(kind, matches, res))

  def _on_location_selected(self, kind: str, matches: list[tuple[str, str]], result: int) -> None:
    dialog = self._dialog
    self._dialog = None
    if result != 1 or dialog is None or not dialog.selection:
      return
    selection = dialog.selection
    code = ""
    for title, value in matches:
      if title == selection:
        code = value
        break
    if kind == "country":
      try:
        self._params.put("OsmLocal", "1")
        self._params.put("OsmLocationTitle", selection)
        self._params.put("OsmLocationName", code)
      except Exception:
        pass
      if code == "US":
        self._start_fetch("state")
      elif selection != "== None ==":
        self._show_download_confirm()
    else:
      try:
        self._params.put("OsmStateTitle", selection)
        self._params.put("OsmStateName", code)
      except Exception:
        pass
      self._show_download_confirm()
    self._refresh_data()

  def _on_country_clicked(self) -> None:
    if self._state["download_in_progress"]:
      return
    self._start_fetch("country")

  def _on_state_clicked(self) -> None:
    if self._state["download_in_progress"]:
      return
    self._start_fetch("state")

  # --- rendering -----------------------------------------------------------

  def _render(self, rect: rl.Rectangle):
    now = time.monotonic()
    self._poll_fetch()
    self._poll_place_search()
    if now - self._last_refresh >= REFRESH_INTERVAL:
      self._last_refresh = now
      self._refresh_data()
      self._update_map_size()
    self._scroller.render(rect)
