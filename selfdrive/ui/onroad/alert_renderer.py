import time
import pyray as rl
from dataclasses import dataclass
from cereal import messaging, log
from openpilot.system.hardware import TICI
from openpilot.system.ui.lib.application import gui_app, FontWeight, DEFAULT_FPS
from openpilot.system.ui.lib.label import gui_text_box
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.text_render import no_text_scale
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.lib.widget import Widget
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.bluepilot.ui.lib.ui_debug_logger import bp_ui_log

ALERT_MARGIN = 40
ALERT_PADDING = 60
ALERT_LINE_SPACING = 45
ALERT_BORDER_RADIUS = 30

ALERT_FONT_SMALL = 66
ALERT_FONT_MEDIUM = 74
ALERT_FONT_BIG = 88
ALERT_FONT_MIN = 28

ALERT_FADE_IN_S = 0.14
ALERT_FADE_OUT_S = 0.18

SELFDRIVE_STATE_TIMEOUT = 5  # Seconds
SELFDRIVE_UNRESPONSIVE_TIMEOUT = 10  # Seconds

# Constants
ALERT_COLORS = {
  log.SelfdriveState.AlertStatus.normal: rl.Color(0, 0, 0, 235),  # Black
  log.SelfdriveState.AlertStatus.userPrompt: rl.Color(0xFE, 0x8C, 0x34, 235),  # Orange
  log.SelfdriveState.AlertStatus.critical: rl.Color(0xC9, 0x22, 0x31, 235),  # Red
}


@dataclass
class Alert:
  text1: str = ""
  text2: str = ""
  size: int = 0
  status: int = 0


# Pre-defined alert instances
ALERT_STARTUP_PENDING = Alert(
  text1="openpilot Unavailable",
  text2="Waiting to start",
  size=log.SelfdriveState.AlertSize.mid,
  status=log.SelfdriveState.AlertStatus.normal,
)

ALERT_CRITICAL_TIMEOUT = Alert(
  text1="TAKE CONTROL IMMEDIATELY",
  text2="System Unresponsive",
  size=log.SelfdriveState.AlertSize.full,
  status=log.SelfdriveState.AlertStatus.critical,
)

ALERT_CRITICAL_REBOOT = Alert(
  text1="System Unresponsive",
  text2="Reboot Device",
  size=log.SelfdriveState.AlertSize.full,
  status=log.SelfdriveState.AlertStatus.critical,
)


class AlertRenderer(Widget):
  def __init__(self):
    super().__init__()
    self.font_regular: rl.Font = gui_app.font(FontWeight.NORMAL)
    self.font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._fade: float = 0.0
    self._alert_key = None
    self._last_alert: Alert | None = None
    self._last_t = time.monotonic()

  def get_alert(self, sm: messaging.SubMaster) -> Alert | None:
    """Generate the current alert based on selfdrive state."""
    ss = sm['selfdriveState']

    # Check if selfdriveState messages have stopped arriving
    if not sm.updated['selfdriveState']:
      recv_frame = sm.recv_frame['selfdriveState']
      time_since_onroad = (sm.frame - ui_state.started_frame) / DEFAULT_FPS

      # 1. Never received selfdriveState since going onroad
      waiting_for_startup = recv_frame < ui_state.started_frame
      if waiting_for_startup and time_since_onroad > 5:
        return ALERT_STARTUP_PENDING

      # 2. Lost communication with selfdriveState after receiving it
      if TICI and not waiting_for_startup:
        ss_missing = time.monotonic() - sm.recv_time['selfdriveState']
        if ss_missing > SELFDRIVE_STATE_TIMEOUT:
          if ss.enabled and (ss_missing - SELFDRIVE_STATE_TIMEOUT) < SELFDRIVE_UNRESPONSIVE_TIMEOUT:
            return ALERT_CRITICAL_TIMEOUT
          return ALERT_CRITICAL_REBOOT

    # No alert if size is none
    if ss.alertSize == 0:
      return None

    # Return current alert
    return Alert(text1=ss.alertText1, text2=ss.alertText2, size=ss.alertSize, status=ss.alertStatus)

  def _render(self, rect: rl.Rectangle) -> bool:
    alert = self.get_alert(ui_state.sm)
    now = time.monotonic()
    dt = min(0.2, max(0.0, now - self._last_t))
    self._last_t = now

    if alert is None:
      if self._last_alert is not None and self._fade > 0.02:
        self._fade = max(0.0, self._fade - dt / ALERT_FADE_OUT_S)
        if self._fade > 0.02:
          self._draw_alert(rect, self._last_alert, self._fade)
          return True
      self._last_alert = None
      self._alert_key = None
      self._fade = 0.0
      bp_ui_log.visibility("Alert", False)
      return False

    key = (alert.text1, alert.text2, alert.size, alert.status)
    if key != self._alert_key:
      self._alert_key = key
      self._fade = 0.0 if self._last_alert is None else max(self._fade, 0.15)
      bp_ui_log.event("Alert", f"show size={alert.size} status={alert.status} text={alert.text1!r}")
    self._last_alert = alert
    self._fade = min(1.0, self._fade + dt / ALERT_FADE_IN_S)

    self._draw_alert(rect, alert, self._fade)
    return True

  def _draw_alert(self, rect: rl.Rectangle, alert: Alert, fade: float) -> None:
    # Alerts use fixed pixel boxes (and must stay legible exactly as designed),
    # so keep them at 1:1 while the rest of the UI uses the global text scale.
    with no_text_scale():
      alert_rect = self._get_alert_rect(rect, alert.size)
      self._draw_background(alert_rect, alert, fade)
      text_rect = rl.Rectangle(
        alert_rect.x + ALERT_PADDING,
        alert_rect.y + ALERT_PADDING,
        alert_rect.width - 2 * ALERT_PADDING,
        alert_rect.height - 2 * ALERT_PADDING
      )
      self._draw_text(text_rect, alert, fade)

  def _get_alert_rect(self, rect: rl.Rectangle, size: int) -> rl.Rectangle:
    if size == log.SelfdriveState.AlertSize.full:
      return rect

    height = (ALERT_FONT_MEDIUM + 2 * ALERT_PADDING if size == log.SelfdriveState.AlertSize.small else
              ALERT_FONT_BIG + ALERT_LINE_SPACING + ALERT_FONT_SMALL + 2 * ALERT_PADDING)

    return rl.Rectangle(
      rect.x + ALERT_MARGIN,
      rect.y + rect.height - ALERT_MARGIN - height,
      rect.width - 2 * ALERT_MARGIN,
      height
    )

  def _draw_background(self, rect: rl.Rectangle, alert: Alert, fade: float = 1.0) -> None:
    base = ALERT_COLORS.get(alert.status, ALERT_COLORS[log.SelfdriveState.AlertStatus.normal])
    color = rl.Color(base.r, base.g, base.b, int(base.a * max(0.0, min(1.0, fade))))

    if alert.size != log.SelfdriveState.AlertSize.full:
      roundness = ALERT_BORDER_RADIUS / (min(rect.width, rect.height) / 2)
      rl.draw_rectangle_rounded(rect, roundness, 10, color)
    else:
      rl.draw_rectangle_rec(rect, color)

  def _draw_text(self, rect: rl.Rectangle, alert: Alert, fade: float = 1.0) -> None:
    alpha = int(255 * max(0.0, min(1.0, fade)))
    color = rl.Color(255, 255, 255, alpha)

    if alert.size == log.SelfdriveState.AlertSize.small:
      self._draw_block(alert.text1, rect, self.font_bold, ALERT_FONT_MEDIUM, color)

    elif alert.size == log.SelfdriveState.AlertSize.mid:
      top_h = rect.height * 0.48
      text2_rect = rl.Rectangle(rect.x, rect.y + top_h, rect.width, rect.height - top_h)
      self._draw_block(alert.text1, rl.Rectangle(rect.x, rect.y, rect.width, top_h),
                       self.font_bold, ALERT_FONT_BIG, color)
      self._draw_block(alert.text2, text2_rect, self.font_regular, ALERT_FONT_SMALL, color)

    else:
      is_long = len(alert.text1) > 15
      base1 = 132 if is_long else 177
      top_rect = rl.Rectangle(rect.x, rect.y, rect.width, rect.height * 0.55)
      bottom_rect = rl.Rectangle(rect.x, rect.y + rect.height * 0.58, rect.width, rect.height * 0.34)
      self._draw_block(alert.text1, top_rect, self.font_bold, base1, color)
      self._draw_block(alert.text2, bottom_rect, self.font_regular, ALERT_FONT_BIG, color)

  def _draw_block(self, text: str, rect: rl.Rectangle, font: rl.Font, base_size: int, color: rl.Color) -> None:
    """Wrap and auto-shrink text so long alert strings still fit their box."""
    if not text or rect.width <= 20 or rect.height <= 20:
      return
    max_w = int(rect.width)
    max_h = int(rect.height)
    size = base_size
    lines: list[str] = wrap_text(font, text, size, max_w)
    while size > ALERT_FONT_MIN:
      line_h = size * 1.16
      if len(lines) * line_h <= max_h:
        break
      size = max(ALERT_FONT_MIN, size - 4)
      lines = wrap_text(font, text, size, max_w)
    line_h = size * 1.16
    total_h = len(lines) * line_h
    y = rect.y + (rect.height - total_h) / 2.0
    for line in lines:
      width = measure_text_cached(font, line, size).x
      x = rect.x + (rect.width - width) / 2.0
      rl.draw_text_ex(font, line, rl.Vector2(x, y + (line_h - size) / 2.0), size, 0, color)
      y += line_h

  def _draw_centered(self, text, rect, font, font_size, center_y=True, color=rl.WHITE) -> None:
    text_size = measure_text_cached(font, text, font_size)
    x = rect.x + (rect.width - text_size.x) / 2
    y = rect.y + ((rect.height - text_size.y) / 2 if center_y else 0)
    rl.draw_text_ex(font, text, rl.Vector2(x, y), font_size, 0, color)
