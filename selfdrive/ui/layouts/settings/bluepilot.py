"""BluePilot control panel for the raylib UI.

Rebuilt from the Qt control panel definition
``selfdrive/ui/bluepilot/menus/bp_dev_2_menu.json``: 5 tabs (Preferences,
Lat. Tuning, Utilities, Debug, Info), conditional visibility
(paramValueEquals), per-group reset buttons, segmented controls, selection
dialogs, command buttons with confirmation, file/param viewers and the extra
custom parameters from bluepilot/params/params.json.
"""

from __future__ import annotations

import time

import pyray as rl

from openpilot.common.params import Params, UnknownKeyName
from openpilot.system.ui.lib.button import gui_button, ButtonStyle
from openpilot.system.ui.lib.application import gui_app, FontWeight, MousePos
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, button_item, text_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget, DialogResult
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog
from openpilot.bluepilot.ui.lib.bp_settings_spec import (
  TABS,
  TABS_BY_NAME,
  PARAM_CONTROLS,
  ControlSpec,
  GroupSpec,
  decode_bool,
  encode_bool,
  load_param_defaults,
)
from openpilot.bluepilot.ui.lib.bp_widgets import (
  GroupHeader,
  float_item,
  segmented_item,
)
from openpilot.bluepilot.ui.lib.bp_viewers import (
  CommandOutputDialog,
  FileViewerDialog,
  LiveParametersDialog,
  ModelDataDialog,
  ParamListDialog,
  TextViewerDialog,
  recent_changes_text,
)
from openpilot.selfdrive.ui.layouts.settings.vehicle import VehicleSelector
from openpilot.bluepilot.ui.lib.i18n import tr

TAB_BAR_HEIGHT = 130
TAB_SPACING = 16
TAB_FONT_SIZE = 42
TAB_BUTTON_STYLE = ButtonStyle.NORMAL
CACHE_TTL = 1.0  # seconds between Params refreshes for condition checks


class BluePilotLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._active_tab = TABS[0]
    self._dialog: MultiOptionDialog | None = None
    self._tab_rects: dict[str, rl.Rectangle] = {}
    self._font = gui_app.font(FontWeight.MEDIUM)
    self._defaults = load_param_defaults()
    self._cache: dict[str, str] = {}
    self._cache_time = 0.0
    self._vehicle_selector: VehicleSelector | None = None
    self._refresh_cache(force=True)
    self._scroller = Scroller(self._build_items(self._active_tab), line_separator=True, spacing=0)

  # ------------------------------------------------------------------ cache
  def _refresh_cache(self, force: bool = False) -> None:
    now = time.monotonic()
    if not force and (now - self._cache_time) < CACHE_TTL:
      return
    self._cache_time = now
    for spec in PARAM_CONTROLS:
      try:
        value = self._params.get(spec.param, encoding="utf-8")
      except Exception:
        value = None
      if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
      self._cache[spec.param] = "" if value is None else str(value)

  def _update_state(self):
    self._refresh_cache()

  def _get(self, name: str, default: str = "") -> str:
    value = self._cache.get(name)
    if value is None or value == "":
      # Fall back to the params.json default so conditional visibility works
      # before the parameter has ever been written to /data/params/d.
      fallback = self._defaults.get(name)
      if fallback is not None and fallback != "":
        return fallback
      return default if value is None or value == "" else value
    return value

  def _put(self, name: str, value: str) -> None:
    try:
      self._params.put(name, value)
    except UnknownKeyName:
      # UI can start before the custom param registration has completed.
      try:
        self._params.register_key(name, 0x02)  # PERSISTENT
        self._params.put(name, value)
      except Exception:
        pass
    self._cache[name] = value

  # ------------------------------------------------------------- visibility
  def _control_visible(self, ctrl: ControlSpec) -> bool:
    if ctrl.hidden:
      return False
    for param, expected in ctrl.requires:
      if self._get(param) != expected:
        return False
    return True

  # ----------------------------------------------------------------- render
  def _render(self, rect: rl.Rectangle):
    tab_rect = rl.Rectangle(rect.x, rect.y, rect.width, TAB_BAR_HEIGHT)
    content_rect = rl.Rectangle(rect.x, rect.y + TAB_BAR_HEIGHT + 20,
                                rect.width, rect.height - TAB_BAR_HEIGHT - 20)
    self._draw_tabs(tab_rect)
    if self._vehicle_selector is not None:
      self._vehicle_selector.refresh()
    self._scroller.render(content_rect)

  def _draw_tabs(self, rect: rl.Rectangle):
    n = len(TABS)
    button_width = (rect.width - TAB_SPACING * (n - 1)) / n
    for i, tab in enumerate(TABS):
      button_rect = rl.Rectangle(rect.x + i * (button_width + TAB_SPACING), rect.y, button_width, TAB_BAR_HEIGHT - 20)
      self._tab_rects[tab] = button_rect
      style = ButtonStyle.PRIMARY if tab == self._active_tab else TAB_BUTTON_STYLE
      gui_button(button_rect, tr(tab), button_style=style, font_size=TAB_FONT_SIZE)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    for tab, button_rect in self._tab_rects.items():
      if rl.check_collision_point_rec(mouse_pos, button_rect) and tab != self._active_tab:
        self._active_tab = tab
        self._refresh_cache(force=True)
        self._scroller = Scroller(self._build_items(tab), line_separator=True, spacing=0)
        return True
    return False

  # ------------------------------------------------------------------ items
  def _build_items(self, tab: str) -> list[Widget]:
    tab_spec = TABS_BY_NAME[tab]
    items: list[Widget] = []
    for group in tab_spec.groups:
      controls = [c for c in group.controls if not c.hidden]
      widgets: list[Widget] = []
      for ctrl in controls:
        widget = self._item_for_control(ctrl)
        if ctrl.requires:
          widget.set_visible(lambda c=ctrl: self._control_visible(c))
        widgets.append(widget)
      if not widgets:
        continue
      reset_cb = (lambda g=group: self._reset_group(g)) if group.reset else None
      header = GroupHeader(group.title, reset_callback=reset_cb)
      if any(c.requires for c in controls):
        header.set_visible(lambda ws=widgets: any(w.is_visible for w in ws))
      items.append(header)
      items.extend(widgets)
    return items

  def _item_for_control(self, ctrl: ControlSpec) -> Widget:
    ctype = ctrl.ctype
    if ctype == "toggle":
      default = self._defaults.get(ctrl.param, "0")
      initial = decode_bool(self._get(ctrl.param, default))
      action = ToggleAction(initial_state=initial, enabled=not ctrl.readonly)
      action.callback = lambda a=action, name=ctrl.param: self._put(name, encode_bool(a.state))
      return ListItem(title=tr(ctrl.title), description=tr(ctrl.desc), action_item=action)

    if ctype == "float":
      assert ctrl.min_val is not None and ctrl.max_val is not None
      default = float(self._defaults.get(ctrl.param, "0") or 0.0)
      try:
        value = float(self._get(ctrl.param, str(default)))
      except ValueError:
        value = default
      value = max(ctrl.min_val, min(ctrl.max_val, value))
      label_fn = None
      if ctrl.suffix:
        label_fn = lambda v, suffix=ctrl.suffix: f"{v:.0f}{tr(suffix)}"
      return float_item(
        tr(ctrl.title), tr(ctrl.desc), value, ctrl.min_val, ctrl.max_val,
        callback=lambda v, name=ctrl.param: self._put(name, self._format_float(v)),
        enabled=not ctrl.readonly, step=ctrl.increment, label_fn=label_fn,
      )

    if ctype == "selection":
      return button_item(
        tr(ctrl.title), lambda c=ctrl: self._selection_label(c), tr(ctrl.desc),
        callback=lambda c=ctrl: self._show_selection_dialog(c),
        enabled=not ctrl.readonly,
      )

    if ctype == "segmented":
      default = self._defaults.get(ctrl.param, ctrl.options[0][1] if ctrl.options else "")
      current = self._get(ctrl.param, default)
      return segmented_item(
        tr(ctrl.title), tr(ctrl.desc), ctrl.options, current,
        callback=lambda v, name=ctrl.param: self._put(name, v),
        enabled=not ctrl.readonly,
      )

    if ctype == "vehicle_selector":
      selector = VehicleSelector(self._params)
      self._vehicle_selector = selector
      return selector.item

    if ctype == "model_viewer":
      return button_item(tr(ctrl.title), tr(ctrl.button_text or "VIEW"), tr(ctrl.desc),
                         callback=lambda: gui_app.set_modal_overlay(ModelDataDialog()))

    if ctype == "param_list_viewer":
      return button_item(tr(ctrl.title), tr(ctrl.button_text or "VIEW"), tr(ctrl.desc),
                         callback=lambda: gui_app.set_modal_overlay(ParamListDialog()))

    if ctype == "param_viewer":
      return button_item(tr(ctrl.title), tr(ctrl.button_text or "VIEW"), tr(ctrl.desc),
                         callback=lambda: gui_app.set_modal_overlay(LiveParametersDialog()))

    if ctype == "file_viewer":
      return button_item(
        tr(ctrl.title), tr(ctrl.button_text or "VIEW"), tr(ctrl.desc),
        callback=lambda c=ctrl: gui_app.set_modal_overlay(FileViewerDialog(c.title, c.path, c.header or None)),
      )

    if ctype == "recent_changes":
      return button_item(
        tr(ctrl.title), tr(ctrl.button_text or "VIEW"), tr(ctrl.desc),
        callback=lambda: gui_app.set_modal_overlay(
          TextViewerDialog("Recent Changes", recent_changes_text(), subtitle="BP_CHANGES.json")),
      )

    if ctype == "command":
      return button_item(tr(ctrl.title), tr(ctrl.button_text or "Run"), tr(ctrl.desc),
                         callback=lambda c=ctrl: self._run_command(c))

    return text_item(tr(ctrl.title), lambda name=ctrl.param: self._get(name) or tr("N/A"), tr(ctrl.desc))

  # -------------------------------------------------------------- selection
  def _selection_label(self, ctrl: ControlSpec) -> str:
    default = self._defaults.get(ctrl.param, ctrl.options[0][1] if ctrl.options else "")
    raw = self._get(ctrl.param, default)
    for name, value in ctrl.options:
      if value == raw:
        return tr(name)
    if ctrl.options:
      return tr(ctrl.options[0][0])
    return tr("N/A")

  def _show_selection_dialog(self, ctrl: ControlSpec):
    options = [tr(name) for name, _ in ctrl.options]
    self._dialog = MultiOptionDialog(tr(ctrl.title), options, current=self._selection_label(ctrl))
    gui_app.set_modal_overlay(self._dialog, callback=lambda result: self._handle_selection_result(ctrl, result))

  def _handle_selection_result(self, ctrl: ControlSpec, result: int):
    if result == 1 and self._dialog is not None and self._dialog.selection:
      for name, value in ctrl.options:
        if tr(name) == self._dialog.selection:
          self._put(ctrl.param, value)
          break
    self._dialog = None

  # ------------------------------------------------------------------ reset
  def _reset_group(self, group: GroupSpec):
    for ctrl in group.controls:
      if ctrl.readonly or ctrl.ctype not in ("toggle", "float", "selection", "segmented"):
        continue
      default = self._defaults.get(ctrl.param)
      if default is not None:
        self._put(ctrl.param, default)
    old_offset = self._scroller.scroll_panel._offset.y
    self._scroller = Scroller(self._build_items(self._active_tab), line_separator=True, spacing=0)
    self._scroller.scroll_panel._offset.y = old_offset

  # ---------------------------------------------------------------- command
  @staticmethod
  def _format_float(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"

  def _run_command(self, ctrl: ControlSpec):
    spec = {
      "title": ctrl.title,
      "desc": ctrl.desc,
      "command": ctrl.command,
      "working_dir": ctrl.working_dir,
      "allow_shell": ctrl.allow_shell,
      "only_on_device": ctrl.only_on_device,
      "timeout": ctrl.timeout,
    }
    if not ctrl.confirm:
      gui_app.set_modal_overlay(CommandOutputDialog(spec))
      return
    message = ctrl.confirm_text or "Are you sure you want to execute this command?"
    gui_app.set_modal_overlay(
      lambda: confirm_dialog(message, ctrl.confirm_button_text, ctrl.cancel_button_text),
      callback=lambda result, s=spec: gui_app.set_modal_overlay(CommandOutputDialog(s))
      if result == DialogResult.CONFIRM else None,
    )
