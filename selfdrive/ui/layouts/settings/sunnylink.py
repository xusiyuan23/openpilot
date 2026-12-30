"""sunnylink settings panel ported from sunnypilot's SunnylinkPanel."""

from __future__ import annotations

import pyray as rl

from openpilot.common.params import Params
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, button_item, text_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog, alert_dialog
from openpilot.bluepilot.ui.lib.bp_actions import value_button_item
from openpilot.bluepilot.ui.lib.i18n import tr

ENABLE_DESC = "This is the master switch, it will allow you to cutoff any sunnylink requests should you want to do that."
UPLOADER_DESC = ("Enable sunnylink uploader to allow sunnypilot to upload your driving data to sunnypilot servers. "
                 "(only for highest tiers, and does NOT bring ANY benefit to you. We are just testing data volume.)")
BACKUP_DESC = "Back up your sunnypilot settings to sunnylink."
RESTORE_DESC = "Restore the last backed up sunnypilot settings from sunnylink."


class SunnylinkLayout(Widget):
  def __init__(self):
    super().__init__()
    self._params = Params()
    self._scroller = Scroller(self._build_items(), line_separator=True, spacing=0)

  def _dongle_id(self) -> str:
    value = self._params.get("SunnylinkDongleId", encoding="utf-8")
    if isinstance(value, bytes):
      value = value.decode("utf-8", "replace")
    value = str(value or "").strip()
    if not value or value == "UnregisteredDevice":
      return "N/A"
    return value

  def _enabled(self) -> bool:
    return self._params.get_bool("SunnylinkEnabled")

  def _build_items(self) -> list[Widget]:
    enable_action = ToggleAction(initial_state=self._params.get_bool("SunnylinkEnabled"))
    enable_action.callback = lambda a=enable_action: self._params.put_bool("SunnylinkEnabled", a.state)
    uploader_action = ToggleAction(initial_state=self._params.get_bool("EnableSunnylinkUploader"))
    uploader_action.callback = lambda a=uploader_action: self._params.put_bool("EnableSunnylinkUploader", a.state)

    return [
      ListItem(title="sunnylink", description=tr("For secure backup, restore, and remote configuration")),
      ListItem(title=tr("Enable sunnylink"), description=tr(ENABLE_DESC), action_item=enable_action),
      text_item(tr("Device ID"), lambda: self._dongle_id()),
      value_button_item(
        tr("Sponsor Status"), lambda: tr("Not Sponsor"), tr("SPONSOR"),
        description=tr("Become a sponsor of sunnypilot to get early access to sunnylink features when they become available."),
        callback=self._on_sponsor, enabled=self._enabled,
      ),
      value_button_item(
        tr("Pair GitHub Account"), lambda: tr("Not Paired"), tr("PAIR"),
        description=tr("Pair your GitHub account to grant your device sponsor benefits, including API access on sunnylink."),
        callback=self._on_pair, enabled=self._enabled,
      ),
      ListItem(title=tr("Enable sunnylink uploader (infrastructure test)"), description=tr(UPLOADER_DESC),
               action_item=uploader_action),
      button_item(tr("Backup Settings"), tr("BACK UP"), tr(BACKUP_DESC), callback=self._backup_prompt,
                  enabled=self._enabled),
      button_item(tr("Restore Settings"), tr("RESTORE"), tr(RESTORE_DESC), callback=self._restore_prompt,
                  enabled=self._enabled),
    ]

  def _on_sponsor(self) -> None:
    gui_app.set_modal_overlay(lambda: alert_dialog(
      tr("Sponsorship isn't required for basic backup/restore. Click the sponsor button for more details.")))

  def _on_pair(self) -> None:
    if self._dongle_id() == "N/A":
      gui_app.set_modal_overlay(lambda: alert_dialog(tr(
        "sunnylink Dongle ID not found. This may be due to weak internet connection or sunnylink registration issue. "
        "Please reboot and try again.")))
      return
    gui_app.set_modal_overlay(lambda: alert_dialog(
      tr("Pair your GitHub account to grant your device sponsor benefits, including API access on sunnylink.")))

  def _backup_prompt(self) -> None:
    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Are you sure you want to backup sunnypilot settings?"), tr("Back Up"), tr("Cancel")),
      callback=self._backup_confirmed)

  def _backup_confirmed(self, result: int) -> None:
    if result != 1:
      return
    try:
      self._params.put_bool("BackupManager_CreateBackup", True)
    except Exception:
      pass
    gui_app.set_modal_overlay(lambda: alert_dialog(tr("Settings backup requested.")))

  def _restore_prompt(self) -> None:
    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Are you sure you want to restore the last backed up sunnypilot settings?"),
                             tr("Restore"), tr("Cancel")),
      callback=self._restore_confirmed)

  def _restore_confirmed(self, result: int) -> None:
    if result != 1:
      return
    try:
      self._params.put("BackupManager_RestoreVersion", "latest")
    except Exception:
      pass
    gui_app.set_modal_overlay(lambda: alert_dialog(tr("Settings restore requested.")))

  def _render(self, rect: rl.Rectangle):
    self._scroller.render(rect)
