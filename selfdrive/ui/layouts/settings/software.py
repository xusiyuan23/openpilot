import datetime
import json
import subprocess
import time

from openpilot.common.params import Params
from openpilot.common.time_helpers import system_time_valid
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.list_view import ListItem, ToggleAction, button_item, text_item
from openpilot.system.ui.lib.scroller import Scroller
from openpilot.system.ui.lib.widget import Widget, DialogResult
from openpilot.system.ui.widgets.confirm_dialog import confirm_dialog
from openpilot.system.ui.widgets.option_dialog import MultiOptionDialog
from openpilot.bluepilot.ui.lib.i18n import tr

UPDATED_TIMEOUT = 10  # seconds to wait for updated to respond

FIREHOSE_DESC = (
  "Firehose Mode maximizes training data uploads to improve openpilot's driving models. "
  "It is active when connected to an unmetered network and this switch is on. "
  "Turn it off to stop this device from participating in Firehose Mode."
)

STATE_TO_DISPLAY_TEXT = {
  "checking...": "checking...",
  "downloading...": "downloading...",
  "finalizing update...": "finalizing update...",
}


def _time_ago(date: datetime.datetime | None) -> str:
  if not date:
    return tr("never")
  if not system_time_valid():
    return date.strftime("%a %b %d %Y")
  now = datetime.datetime.now(datetime.UTC)
  if date.tzinfo is None:
    date = date.replace(tzinfo=datetime.UTC)
  diff_seconds = int((now - date).total_seconds())
  if diff_seconds < 60:
    return tr("now")
  if diff_seconds < 3600:
    m = diff_seconds // 60
    return tr("{} minute ago").format(m) if m == 1 else tr("{} minutes ago").format(m)
  if diff_seconds < 86400:
    h = diff_seconds // 3600
    return tr("{} hour ago").format(h) if h == 1 else tr("{} hours ago").format(h)
  if diff_seconds < 604800:
    d = diff_seconds // 86400
    return tr("{} day ago").format(d) if d == 1 else tr("{} days ago").format(d)
  return date.strftime("%a %b %d %Y")


def _get_str(params: Params, key: str, default: str = "") -> str:
  value = params.get(key, encoding="utf-8")
  if isinstance(value, bytes):
    value = value.decode("utf-8", errors="replace")
  return str(value) if value else default


class SoftwareLayout(Widget):
  def __init__(self):
    super().__init__()

    self._params = Params()
    self._branch_dialog: MultiOptionDialog | None = None
    self._waiting_for_updater = False
    self._waiting_start_ts = 0.0

    self._onroad_label = ListItem(title=tr("Updates are only downloaded while the car is off."))
    self._version_item = text_item(
      tr("Current Version"),
      lambda: _get_str(self._params, "UpdaterCurrentDescription"),
      description=lambda: _get_str(self._params, "UpdaterCurrentReleaseNotes"),
    )
    self._download_btn = button_item(
      tr("Download"),
      lambda: self._download_label(),
      description=lambda: self._download_desc(),
      callback=self._on_download_update,
      enabled=lambda: not self._waiting_for_updater,
    )
    self._install_btn = button_item(
      tr("Install Update"),
      lambda: self._install_label(),
      description=lambda: _get_str(self._params, "UpdaterNewDescription"),
      callback=self._on_install_update,
    )
    self._install_btn.set_visible(False)
    self._branch_btn = button_item(
      tr("Target Branch"),
      lambda: self._branch_label(),
      tr("Select the branch to update to"),
      callback=self._on_select_branch,
    )
    self._uninstall_btn = button_item(tr("Uninstall"), tr("UNINSTALL"), callback=self._on_uninstall)

    self._firehose_action = ToggleAction(initial_state=not self._params.get_bool("DisableFirehoseMode"))
    self._firehose_action.callback = lambda a=self._firehose_action: self._params.put_bool(
      "DisableFirehoseMode", not a.state)
    self._firehose_toggle = ListItem(
      title=tr("Firehose Mode"), description=self._firehose_desc, action_item=self._firehose_action)
    self._firehose_status = text_item(tr("Firehose Status"), self._firehose_status_text)
    self._firehose_segments = text_item(tr("Firehose Segments"), self._firehose_segments_text)

    items = [
      self._onroad_label,
      self._version_item,
      self._download_btn,
      self._install_btn,
      self._branch_btn,
      self._uninstall_btn,
      self._firehose_toggle,
      self._firehose_status,
      self._firehose_segments,
    ]
    self._scroller = Scroller(items, line_separator=True, spacing=0)

  def _render(self, rect):
    self._scroller.render(rect)

  def _update_state(self):
    onroad = ui_state.is_onroad()
    self._onroad_label.set_visible(onroad)
    update_available = self._params.get_bool("UpdateAvailable")
    self._install_btn.set_visible(ui_state.is_offroad() and update_available)

    state = _get_str(self._params, "UpdaterState", "idle")
    if state != "idle":
      self._waiting_for_updater = False
    elif self._waiting_for_updater and (time.monotonic() - self._waiting_start_ts > UPDATED_TIMEOUT):
      self._waiting_for_updater = False

  # ------------------------------------------------------------------ firehose
  def _firehose_enabled(self) -> bool:
    return not self._params.get_bool("DisableFirehoseMode")

  def _firehose_status_text(self) -> str:
    if not self._firehose_enabled():
      return tr("DISABLED")
    try:
      ds = ui_state.sm["deviceState"]
      if ds.networkType != 0 and not ds.networkMetered:
        return tr("ACTIVE")
    except Exception:
      pass
    return tr("INACTIVE: connect to an unmetered network")

  def _firehose_desc(self) -> str:
    return f"{tr(FIREHOSE_DESC)}\n\n{tr('Status')}: {self._firehose_status_text()}"

  def _firehose_segments_text(self) -> str:
    raw = _get_str(self._params, "ApiCache_FirehoseStats")
    if not raw:
      return "0"
    try:
      return str(int(json.loads(raw).get("firehose", 0)))
    except (ValueError, TypeError):
      return "0"

  # ------------------------------------------------------------------ labels
  def _download_label(self) -> str:
    state = _get_str(self._params, "UpdaterState", "idle")
    if state != "idle":
      return tr(STATE_TO_DISPLAY_TEXT.get(state, state))
    if self._params.get_bool("UpdaterFetchAvailable") or self._params.get_bool("UpdateAvailable"):
      return tr("DOWNLOAD")
    return tr("CHECK")

  def _download_desc(self) -> str:
    state = _get_str(self._params, "UpdaterState", "idle")
    if state != "idle":
      return tr(STATE_TO_DISPLAY_TEXT.get(state, state))
    failed = self._params.get("UpdateFailedCount")
    try:
      failed_count = int(failed or 0)
    except (TypeError, ValueError):
      failed_count = 0
    if failed_count > 0:
      return tr("failed to check for update")
    if self._params.get_bool("UpdaterFetchAvailable") or self._params.get_bool("UpdateAvailable"):
      return tr("update available")
    last_update = _get_str(self._params, "UpdaterLastFetchTime")
    if last_update:
      try:
        date = datetime.datetime.fromisoformat(last_update)
      except ValueError:
        date = None
      return tr("up to date, last checked {}").format(_time_ago(date))
    return tr("up to date, last checked never")

  def _install_label(self) -> str:
    return tr("INSTALL")

  def _branch_label(self) -> str:
    return _get_str(self._params, "UpdaterTargetBranch") or tr("SELECT")

  # ---------------------------------------------------------------- actions
  def _signal_updater(self, signal_name: str):
    self._waiting_for_updater = True
    self._waiting_start_ts = time.monotonic()
    try:
      subprocess.run(["pkill", f"-{signal_name}", "-f", "system.updated.updated"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except OSError:
      pass

  def _on_download_update(self):
    if self._waiting_for_updater:
      return
    if self._download_label() == tr("CHECK"):
      self._signal_updater("SIGUSR1")
    else:
      self._signal_updater("SIGHUP")

  def _on_install_update(self):
    def handle_result(result: int):
      if result == DialogResult.CONFIRM:
        self._params.put_bool_nonblocking("DoReboot", True)

    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Install this update and reboot?"), tr("Install")),
      callback=handle_result,
    )

  def _on_select_branch(self):
    current_git_branch = _get_str(self._params, "GitBranch")
    branches = [b for b in _get_str(self._params, "UpdaterAvailableBranches").split(",") if b]
    if not branches:
      branches = [b for b in (current_git_branch, "bp-4.0") if b]
    for b in [current_git_branch, "devel-staging", "devel", "nightly", "nightly-dev", "master"]:
      if b and b in branches:
        branches.remove(b)
        branches.insert(0, b)
    current_target = _get_str(self._params, "UpdaterTargetBranch")

    self._branch_dialog = MultiOptionDialog(tr("Select a branch"), branches, current_target)
    gui_app.set_modal_overlay(self._branch_dialog, callback=self._handle_branch_selection)

  def _handle_branch_selection(self, result: int):
    if result == 1 and self._branch_dialog is not None and self._branch_dialog.selection:
      selection = self._branch_dialog.selection
      self._params.put("UpdaterTargetBranch", selection)
      self._signal_updater("SIGUSR1")
    self._branch_dialog = None

  def _on_uninstall(self):
    def handle_uninstall_confirmation(result: int):
      if result == DialogResult.CONFIRM:
        self._params.put_bool("DoUninstall", True)

    gui_app.set_modal_overlay(
      lambda: confirm_dialog(tr("Are you sure you want to uninstall?"), tr("Uninstall")),
      callback=handle_uninstall_confirmation,
    )
