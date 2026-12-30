"""Manual vehicle platform selector (merged into the BluePilot panel)."""

from __future__ import annotations

import json
import os
import re
import time

import pyray as rl

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.list_view import ListItem
from openpilot.system.ui.widgets.confirm_dialog import alert_dialog, confirm_dialog
from openpilot.system.ui.widgets.keyboard import Keyboard
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.bluepilot.ui.lib.bp_actions import value_button_item
from openpilot.bluepilot.ui.lib.i18n import tr

UNRECOGNIZED = "Unrecognized Vehicle"
BLUE_PLATFORM = rl.Color(70, 140, 255, 255)
GREEN_PLATFORM = rl.Color(51, 171, 76, 255)
YELLOW_PLATFORM = rl.Color(255, 213, 0, 255)

CAR_LIST_PATHS = (
  "sunnypilot/selfdrive/car/car_list.json",
  "opendbc_repo/opendbc/sunnypilot/car/car_list.json",
)


def _normalize(text: str) -> str:
  return re.sub(r"[^a-zA-Z0-9\s]", "", str(text).lower())


class VehicleSelector:
  """Builds one BluePilot list item that lets the user force a platform fingerprint."""

  def __init__(self, params: Params | None = None):
    self._params = params or Params()
    self._platforms: dict[str, dict] | None = None
    self._keyboard = Keyboard(min_text_size=0)
    self._dialog: MultiOptionDialog | None = None
    self._matches: list[str] = []
    self._has_bundle = False
    self._platform_name = ""
    self._platform_color = YELLOW_PLATFORM
    self._last_refresh = 0.0
    self._reload_bundle()
    self.item = value_button_item(
      tr("Manual Vehicle Selector"), lambda: self._platform_name,
      lambda: tr("REMOVE") if self._has_bundle else tr("SEARCH"),
      description=tr("Select vehicle to force fingerprint manually. Colors represent fingerprint status: "
                     "green = fingerprinted automatically, blue = manually selected, yellow = not fingerprinted."),
      callback=self._on_vehicle_clicked,
      value_color=self._platform_color,
    )

  def refresh(self) -> None:
    now = time.monotonic()
    if now - self._last_refresh >= 2.0:
      self._last_refresh = now
      self._reload_bundle()

  def _reload_bundle(self) -> None:
    raw = self._params.get("CarPlatformBundle", encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    name = ""
    if raw:
      try:
        bundle = json.loads(raw)
        if isinstance(bundle, dict):
          name = str(bundle.get("name", "") or "")
      except (ValueError, TypeError):
        name = ""
    if name:
      self._has_bundle = True
      self._platform_name = name
      self._platform_color = BLUE_PLATFORM
    else:
      self._has_bundle = False
      fingerprint = self._auto_fingerprint()
      if fingerprint and fingerprint != "MOCK":
        self._platform_name = fingerprint
        self._platform_color = GREEN_PLATFORM
      else:
        self._platform_name = tr(UNRECOGNIZED)
        self._platform_color = YELLOW_PLATFORM
    if getattr(self, "item", None) is not None:
      self.item.action_item.value_color = self._platform_color

  def _auto_fingerprint(self) -> str:
    try:
      from cereal import car

      raw = self._params.get("CarParamsPersistent")
      if not raw:
        return ""
      if isinstance(raw, str):
        raw = raw.encode("latin1")
      with car.CarParams.from_bytes(raw) as cp:
        return str(cp.carFingerprint)
    except Exception:
      return ""

  def _load_platforms(self) -> dict[str, dict]:
    if self._platforms is not None:
      return self._platforms
    self._platforms = {}
    paths = list(CAR_LIST_PATHS)
    env_path = os.environ.get("BP_CAR_LIST")
    if env_path:
      paths.insert(0, env_path)
    for rel in paths:
      path = rel if os.path.isabs(rel) else os.path.join(BASEDIR, rel)
      try:
        with open(path, encoding="utf-8") as f:
          data = json.load(f)
        if isinstance(data, dict) and data:
          self._platforms = data
          break
      except (OSError, ValueError):
        continue
    return self._platforms

  def _on_vehicle_clicked(self) -> None:
    if self._has_bundle:
      try:
        self._params.remove("CarPlatformBundle")
      except Exception:
        pass
      self._reload_bundle()
      return
    self._keyboard.clear()
    self._keyboard.set_title(tr("Search your vehicle"),
                             tr("Enter model year (e.g., 2021) and model name (Toyota Corolla):"))
    gui_app.set_modal_overlay(self._keyboard, callback=self._on_search_submitted)

  def _search_platforms(self, query: str) -> list[str]:
    platforms = self._load_platforms()
    tokens = query.lower().split()
    search_year: int | None = None
    terms: list[str] = []
    for token in tokens:
      if token.isdigit() and 1900 <= int(token) <= 2100:
        search_year = int(token)
      else:
        terms.append(token)
    matches: list[str] = []
    for platform_name, info in platforms.items():
      if not isinstance(info, dict):
        continue
      if search_year is not None:
        years = info.get("year", []) or []
        if not any(str(y) == str(search_year) for y in years):
          continue
      make = _normalize(info.get("make", ""))
      model = _normalize(info.get("model", ""))
      ok = True
      for term in terms:
        norm_term = _normalize(term)
        if not norm_term:
          continue
        if norm_term in make:
          continue
        if re.search(r"[a-z]\d|\d[a-z]", norm_term):
          if norm_term.replace(" ", "") in model.replace(" ", ""):
            continue
        elif norm_term in model:
          continue
        ok = False
        break
      if ok:
        matches.append(str(platform_name))
    matches.sort()
    return matches

  def _on_search_submitted(self, result: int) -> None:
    if result != 1:
      return
    query = self._keyboard.text.strip()
    if not query:
      return
    matches = self._search_platforms(query)
    if not matches:
      gui_app.set_modal_overlay(
        lambda: alert_dialog(tr("No vehicles found for query: %1").replace("%1", query)))
      return
    self._matches = matches
    self._dialog = MultiOptionDialog(tr("Select a vehicle"), matches)
    gui_app.set_modal_overlay(self._dialog, callback=self._on_platform_selected)

  def _on_platform_selected(self, result: int) -> None:
    dialog = self._dialog
    self._dialog = None
    if result != 1 or dialog is None or not dialog.selection:
      return
    selected = dialog.selection
    platforms = self._load_platforms()
    info = platforms.get(selected)
    if not isinstance(info, dict):
      return
    offroad_msg = tr("This setting will take effect immediately.")
    message = f"{tr('Vehicle Selector')}\n\n{selected}\n\n{offroad_msg}"
    gui_app.set_modal_overlay(lambda: confirm_dialog(message, tr("Confirm"), tr("Cancel")),
                              callback=lambda res: self._apply_platform(selected, res))

  def _apply_platform(self, selected: str, result: int) -> None:
    if result != 1:
      return
    platforms = self._load_platforms()
    info = platforms.get(selected)
    if not isinstance(info, dict):
      return
    years = info.get("year", []) or []
    bundle = {
      "platform": str(info.get("platform", "") or ""),
      "name": selected,
      "make": str(info.get("make", "") or ""),
      "brand": str(info.get("brand", "") or ""),
      "model": str(info.get("model", "") or ""),
      "package": str(info.get("package", "") or ""),
      "year": [str(y) for y in years],
    }
    try:
      self._params.put("CarPlatformBundle", json.dumps(bundle, separators=(",", ":")))
    except Exception:
      pass
    self._reload_bundle()


# Kept for callers that import the old name.
def vehicle_selector_item(params: Params | None = None) -> ListItem:
  return VehicleSelector(params).item
