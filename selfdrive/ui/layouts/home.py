import time
import pyray as rl
from collections.abc import Callable
from enum import IntEnum
from openpilot.common.params import Params
from openpilot.selfdrive.ui.widgets.offroad_alerts import UpdateAlert, OffroadAlert
from openpilot.selfdrive.ui.widgets.exp_mode_button import ExperimentalModeButton
from openpilot.selfdrive.ui.widgets.style_card import StyleCard
from openpilot.selfdrive.ui.widgets.trip_stats_card import TripStatsCard
from openpilot.selfdrive.ui.widgets.system_stats_card import SystemStatsCard
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.application import gui_app, FontWeight, DEFAULT_TEXT_COLOR
from openpilot.system.ui.lib.widget import Widget
from openpilot.sunnypilot.selfdrive.controls.lib.vibe_personality import vibe_config as vc
from openpilot.bluepilot.ui.lib.i18n import tr

HEADER_HEIGHT = 80
HEAD_BUTTON_FONT_SIZE = 40
CONTENT_MARGIN = 40
SPACING = 25
RIGHT_COLUMN_WIDTH = 750
REFRESH_INTERVAL = 10.0

DRIVING_STYLE_OPTIONS = (("Aggressive", 0), ("Standard", 1), ("Relaxed", 2))
ACCEL_STYLE_OPTIONS = (("Sport", 0), ("Normal", 1), ("Eco", 2))


class HomeLayoutState(IntEnum):
  HOME = 0
  UPDATE = 1
  ALERTS = 2


class HomeLayout(Widget):
  def __init__(self):
    super().__init__()
    self.params = Params()

    self.update_alert = UpdateAlert()
    self.offroad_alert = OffroadAlert()

    self.current_state = HomeLayoutState.HOME
    self.last_refresh = 0
    self.settings_callback: callable | None = None

    self.update_available = False
    self.alert_count = 0
    self._version_text = "openpilot"

    self.header_rect = rl.Rectangle(0, 0, 0, 0)
    self.content_rect = rl.Rectangle(0, 0, 0, 0)
    self.left_column_rect = rl.Rectangle(0, 0, 0, 0)
    self.right_column_rect = rl.Rectangle(0, 0, 0, 0)

    self.update_notif_rect = rl.Rectangle(0, 0, 200, HEADER_HEIGHT - 10)
    self.alert_notif_rect = rl.Rectangle(0, 0, 220, HEADER_HEIGHT - 10)

    self._trip_card = TripStatsCard()
    self._system_card = SystemStatsCard()
    self._driving_card = StyleCard(
      "Driving Style", "LongitudinalPersonality", DRIVING_STYLE_OPTIONS, self._driving_style_subtitle,
      rl.Color(37, 99, 235, 255), rl.Color(14, 165, 233, 255),
    )
    self._accel_card = StyleCard(
      "Acceleration Style", "AccelPersonality", ACCEL_STYLE_OPTIONS, self._accel_style_subtitle,
      rl.Color(22, 163, 74, 255), rl.Color(16, 185, 129, 255),
    )

    self._exp_mode_button = ExperimentalModeButton()
    self._setup_callbacks()

  def _setup_callbacks(self):
    self.update_alert.set_dismiss_callback(lambda: self._set_state(HomeLayoutState.HOME))
    self.offroad_alert.set_dismiss_callback(lambda: self._set_state(HomeLayoutState.HOME))

  def set_settings_callback(self, callback: Callable):
    self.settings_callback = callback

  def _set_state(self, state: HomeLayoutState):
    self.current_state = state

  def _render(self, rect: rl.Rectangle):
    current_time = time.time()
    if current_time - self.last_refresh >= REFRESH_INTERVAL:
      self._refresh()
      self.last_refresh = current_time

    self._handle_input()
    self._render_header()

    # Render content based on current state
    if self.current_state == HomeLayoutState.HOME:
      self._render_home_content()
    elif self.current_state == HomeLayoutState.UPDATE:
      self._render_update_view()
    elif self.current_state == HomeLayoutState.ALERTS:
      self._render_alerts_view()

  def _update_layout_rects(self):
    self.header_rect = rl.Rectangle(
      self._rect.x + CONTENT_MARGIN, self._rect.y + CONTENT_MARGIN, self._rect.width - 2 * CONTENT_MARGIN, HEADER_HEIGHT
    )

    content_y = self._rect.y + CONTENT_MARGIN + HEADER_HEIGHT + SPACING
    content_height = self._rect.height - CONTENT_MARGIN - HEADER_HEIGHT - SPACING - CONTENT_MARGIN

    self.content_rect = rl.Rectangle(
      self._rect.x + CONTENT_MARGIN, content_y, self._rect.width - 2 * CONTENT_MARGIN, content_height
    )

    left_width = self.content_rect.width - RIGHT_COLUMN_WIDTH - SPACING

    self.left_column_rect = rl.Rectangle(self.content_rect.x, self.content_rect.y, left_width, self.content_rect.height)

    self.right_column_rect = rl.Rectangle(
      self.content_rect.x + left_width + SPACING, self.content_rect.y, RIGHT_COLUMN_WIDTH, self.content_rect.height
    )

    self.update_notif_rect.x = self.header_rect.x
    self.update_notif_rect.y = self.header_rect.y + (self.header_rect.height - 60) // 2

    notif_x = self.header_rect.x + (220 if self.update_available else 0)
    self.alert_notif_rect.x = notif_x
    self.alert_notif_rect.y = self.header_rect.y + (self.header_rect.height - 60) // 2

  def _handle_input(self):
    if gui_app.click_suppressed:
      return
    mouse_pos = None
    for ev in gui_app.mouse_events:
      if ev.left_released:
        mouse_pos = ev.pos
    if mouse_pos is None:
      return

    if self.update_available and rl.check_collision_point_rec(mouse_pos, self.update_notif_rect):
      self._set_state(HomeLayoutState.UPDATE)
      return

    if self.alert_count > 0 and rl.check_collision_point_rec(mouse_pos, self.alert_notif_rect):
      self._set_state(HomeLayoutState.ALERTS)
      return

    # Content area input handling
    if self.current_state == HomeLayoutState.UPDATE:
      self.update_alert.handle_input(mouse_pos, True)
    elif self.current_state == HomeLayoutState.ALERTS:
      self.offroad_alert.handle_input(mouse_pos, True)

  def _render_header(self):
    font = gui_app.font(FontWeight.MEDIUM)

    # Update notification button
    if self.update_available:
      # Highlight if currently viewing updates
      highlight_color = rl.Color(255, 140, 40, 255) if self.current_state == HomeLayoutState.UPDATE else rl.Color(255, 102, 0, 255)
      rl.draw_rectangle_rounded(self.update_notif_rect, 0.3, 10, highlight_color)

      text = tr("UPDATE")
      text_width = measure_text_cached(font, text, HEAD_BUTTON_FONT_SIZE).x
      text_x = self.update_notif_rect.x + (self.update_notif_rect.width - text_width) // 2
      text_y = self.update_notif_rect.y + (self.update_notif_rect.height - HEAD_BUTTON_FONT_SIZE) // 2
      rl.draw_text_ex(font, text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    # Alert notification button
    if self.alert_count > 0:
      # Highlight if currently viewing alerts
      highlight_color = rl.Color(255, 70, 70, 255) if self.current_state == HomeLayoutState.ALERTS else rl.Color(226, 44, 44, 255)
      rl.draw_rectangle_rounded(self.alert_notif_rect, 0.3, 10, highlight_color)

      alert_text = tr("{} ALERTS").format(self.alert_count) if self.alert_count > 1 else tr("{} ALERT").format(self.alert_count)
      text_width = measure_text_cached(font, alert_text, HEAD_BUTTON_FONT_SIZE).x
      text_x = self.alert_notif_rect.x + (self.alert_notif_rect.width - text_width) // 2
      text_y = self.alert_notif_rect.y + (self.alert_notif_rect.height - HEAD_BUTTON_FONT_SIZE) // 2
      rl.draw_text_ex(font, alert_text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    # Version text (right aligned)
    version_text = self._version_text
    text_width = measure_text_cached(gui_app.font(FontWeight.NORMAL), version_text, 48).x
    version_x = self.header_rect.x + self.header_rect.width - text_width
    version_y = self.header_rect.y + (self.header_rect.height - 48) // 2
    rl.draw_text_ex(gui_app.font(FontWeight.NORMAL), version_text, rl.Vector2(int(version_x), int(version_y)), 48, 0, DEFAULT_TEXT_COLOR)

  def _render_home_content(self):
    self._render_left_column()
    self._render_right_column()

  def _render_update_view(self):
    self.update_alert.render(self.content_rect)

  def _render_alerts_view(self):
    self.offroad_alert.render(self.content_rect)

  def _render_left_column(self):
    # Two equal cards fill the whole left column, matching the right column layout.
    card_height = max(0.0, (self.left_column_rect.height - SPACING) / 2)
    trip_rect = rl.Rectangle(self.left_column_rect.x, self.left_column_rect.y,
                             self.left_column_rect.width, card_height)
    self._trip_card.render(trip_rect)

    system_rect = rl.Rectangle(self.left_column_rect.x, trip_rect.y + card_height + SPACING,
                               self.left_column_rect.width, card_height)
    self._system_card.render(system_rect)

  @staticmethod
  def _personality_index(params, key: str, default: int = 1) -> int:
    try:
      raw = params.get(key, encoding="utf-8")
      if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
      value = default if raw in (None, "") else int(raw)
    except (TypeError, ValueError):
      value = default
    return max(0, min(2, value))

  def _driving_style_subtitle(self) -> str:
    long_idx = self._personality_index(self.params, "LongitudinalPersonality", 1)
    follow_idx = vc.follow_personality(self.params, long_idx)
    low, high = vc.follow_times(self.params, follow_idx)
    brake = vc.brake_limit(self.params, long_idx)
    return tr("Follow {}-{} s | Brake {} m/s^2").format(f"{low:.2f}", f"{high:.2f}", f"{brake:.2f}")

  def _accel_style_subtitle(self) -> str:
    accel_idx = self._personality_index(self.params, "AccelPersonality", 1)
    ref = vc.accel_reference(self.params, accel_idx)
    return tr("Max accel {} m/s^2").format(f"{ref:.2f}")

  def _render_right_column(self):
    exp_height = 125
    exp_rect = rl.Rectangle(
      self.right_column_rect.x, self.right_column_rect.y, self.right_column_rect.width, exp_height
    )
    self._exp_mode_button.render(exp_rect)

    top = self.right_column_rect.y + exp_height + SPACING
    available = self.right_column_rect.height - exp_height - SPACING
    card_height = max(0.0, (available - SPACING) / 2)
    driving_rect = rl.Rectangle(self.right_column_rect.x, top, self.right_column_rect.width, card_height)
    self._driving_card.render(driving_rect)

    accel_y = top + card_height + SPACING
    accel_rect = rl.Rectangle(self.right_column_rect.x, accel_y, self.right_column_rect.width, card_height)
    self._accel_card.render(accel_rect)

  def _refresh(self):
    # TODO: implement _update_state with a timer
    self.update_available = self.update_alert.refresh()
    self.alert_count = self.offroad_alert.refresh()
    self._version_text = self._get_version_text()
    self._update_state_priority(self.update_available, self.alert_count > 0)

  def _update_state_priority(self, update_available: bool, alerts_present: bool):
    current_state = self.current_state

    if not update_available and not alerts_present:
      self.current_state = HomeLayoutState.HOME
    elif update_available and (current_state == HomeLayoutState.HOME or (not alerts_present and current_state == HomeLayoutState.ALERTS)):
      self.current_state = HomeLayoutState.UPDATE
    elif alerts_present and (current_state == HomeLayoutState.HOME or (not update_available and current_state == HomeLayoutState.UPDATE)):
      self.current_state = HomeLayoutState.ALERTS

  def _get_version_text(self) -> str:
    brand = "openpilot"
    description = self.params.get("UpdaterCurrentDescription", encoding='utf-8')
    return f"{brand} {description}" if description else brand
