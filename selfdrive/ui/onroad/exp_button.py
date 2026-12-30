import math
import time
import pyray as rl
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.widget import Widget
from openpilot.common.params import Params
from openpilot.bluepilot.ui.lib.steering_wheel_style import (
  PARAM_KEY as STEERING_STYLE_PARAM,
  SteeringWheelIconStyle,
  get_steering_wheel_icon_style,
)
from openpilot.bluepilot.ui.lib.theme_pack import get_active_pack


class ExpButton(Widget):
  def __init__(self, button_size: int, icon_size: int):
    super().__init__()
    self._params = Params()
    self._experimental_mode: bool = False
    self._engageable: bool = False
    self._icon_size = icon_size

    # State hold mechanism
    self._hold_duration = 2.0  # seconds
    self._held_mode: bool | None = None
    self._hold_end_time: float | None = None

    # Wheel style / theme / animation (cached at 1 Hz)
    self._steer_style = SteeringWheelIconStyle.COMMA_3X
    self._animate_wheel = False
    self._wheel_angle_deg = 0.0
    self._style_ts = 0.0
    self._theme_wheel_tex = None
    self._show_lateral_mode = False
    self._lateral_mode = ""

    self._font_bold = gui_app.font(FontWeight.BOLD)
    self._white_color: rl.Color = rl.Color(255, 255, 255, 255)
    self._black_bg: rl.Color = rl.Color(0, 0, 0, 166)
    self._txt_wheel: rl.Texture = gui_app.texture('icons/chffr_wheel.png', icon_size, icon_size)
    self._txt_exp: rl.Texture = gui_app.texture('icons/experimental.png', icon_size, icon_size)
    self._rect = rl.Rectangle(0, 0, button_size, button_size)
    self._refresh_style(force=True)

  def set_rect(self, rect: rl.Rectangle) -> None:
    self._rect.x, self._rect.y = rect.x, rect.y

  def _refresh_style(self, force: bool = False) -> None:
    now = time.monotonic()
    if not force and now - self._style_ts < 1.0:
      return
    self._style_ts = now
    try:
      self._steer_style = get_steering_wheel_icon_style(self._params)
    except Exception:
      self._steer_style = SteeringWheelIconStyle.COMMA_3X
    try:
      self._animate_wheel = bool(self._params.get_bool("BPAnimateSteeringWheel") or
                                 self._params.get_bool("FordPrefShowAnimatedWheelAngle"))
    except Exception:
      self._animate_wheel = False
    try:
      pack = get_active_pack()
      self._theme_wheel_tex = pack.wheel_texture(self._icon_size) if pack is not None else None
    except Exception:
      self._theme_wheel_tex = None
    try:
      self._show_lateral_mode = bool(self._params.get_bool("BpShowLateralControl", True))
    except Exception:
      self._show_lateral_mode = True
    try:
      cs = ui_state.sm["controlsState"]
      lat_active = bool(getattr(ui_state.sm["carControl"], "latActive", False))
      which = cs.lateralControlState.which() if lat_active else ""
      self._lateral_mode = which
    except Exception:
      self._lateral_mode = ""

  def _update_state(self) -> None:
    self._refresh_style()
    selfdrive_state = ui_state.sm["selfdriveState"]
    self._experimental_mode = selfdrive_state.experimentalMode
    self._engageable = selfdrive_state.engageable or selfdrive_state.enabled
    if self._animate_wheel:
      try:
        # Match bp-7.1's SteeringWheelBP: steeringAngleDeg is positive for left
        # lock, so negate it for raylib's clockwise-positive screen rotation.
        # Read without the `valid` gate so the wheel tracks steering even when
        # carState is temporarily stale (e.g. PC preview / startup).
        angle = float(getattr(ui_state.sm["carState"], "steeringAngleDeg", 0.0))
        self._wheel_angle_deg = -angle if math.isfinite(angle) else 0.0
      except Exception:
        self._wheel_angle_deg = 0.0
    else:
      self._wheel_angle_deg = 0.0

  def handle_mouse_event(self) -> bool:
    if rl.check_collision_point_rec(rl.get_mouse_position(), self._rect):
      if (rl.is_mouse_button_released(rl.MouseButton.MOUSE_BUTTON_LEFT) and
          self._is_toggle_allowed()):
        new_mode = not self._experimental_mode
        self._params.put_bool("ExperimentalMode", new_mode)

        # Hold new state temporarily
        self._held_mode = new_mode
        self._hold_end_time = time.time() + self._hold_duration
      return True
    return False

  def _draw_procedural_wheel(self, cx: float, cy: float, tint: rl.Color) -> None:
    """Comma 4 style steering wheel icon (ring + three spokes), drawn rotated."""
    r = self._icon_size * 0.46
    ang = math.radians(self._wheel_angle_deg)
    rl.draw_circle_lines(int(cx), int(cy), r, tint)
    rl.draw_circle_lines(int(cx), int(cy), r - 5, tint)
    hub_r = r * 0.24
    rl.draw_circle(int(cx), int(cy), hub_r, tint)
    # Three spokes: left, right and bottom relative to the rotated wheel.
    for base in (0.0, math.pi, math.pi * 0.5):
      a = ang + base
      x0, y0 = cx + math.cos(a) * hub_r, cy + math.sin(a) * hub_r
      x1, y1 = cx + math.cos(a) * r, cy + math.sin(a) * r
      rl.draw_line_ex(rl.Vector2(x0, y0), rl.Vector2(x1, y1), 7, tint)

  def _render(self, rect: rl.Rectangle) -> None:
    center_x = int(self._rect.x + self._rect.width // 2)
    center_y = int(self._rect.y + self._rect.height // 2)

    mouse_over = rl.check_collision_point_rec(rl.get_mouse_position(), self._rect)
    mouse_down = rl.is_mouse_button_down(rl.MouseButton.MOUSE_BUTTON_LEFT) and self._is_pressed
    self._white_color.a = 180 if (mouse_down and mouse_over) or not self._engageable else 255

    r = self._rect.width / 2
    rl.draw_circle(center_x, center_y, r, self._black_bg)

    # Experimental mode keeps a visible orange badge but still shows the
    # rotating steering wheel (bp-7.1 behaviour); the old code replaced the
    # wheel with the static experimental icon so it never turned.
    experimental = bool(self._held_or_actual_mode())
    if experimental:
      rl.draw_circle_lines(center_x, center_y, r - 2, rl.Color(255, 150, 40, 220))

    # Theme pack wheel icon takes precedence over the style selector.
    if self._theme_wheel_tex is not None:
      self._draw_texture_rotated(self._theme_wheel_tex, center_x, center_y, self._white_color)
    elif self._steer_style == SteeringWheelIconStyle.COMMA_4:
      self._draw_procedural_wheel(center_x, center_y, self._white_color)
    else:
      self._draw_texture_rotated(self._txt_wheel, center_x, center_y, self._white_color)

    if experimental:
      badge_r = max(20.0, self._rect.width * 0.18)
      bx = center_x + r * 0.62
      by = center_y - r * 0.62
      rl.draw_circle(int(bx), int(by), badge_r, rl.Color(15, 18, 22, 235))
      rl.draw_circle_lines(int(bx), int(by), badge_r, rl.Color(255, 150, 40, 235))
      icon = self._txt_exp
      sz = int(badge_r * 1.45)
      rl.draw_texture_pro(icon, rl.Rectangle(0, 0, float(icon.width), float(icon.height)),
                          rl.Rectangle(bx, by, float(sz), float(sz)),
                          rl.Vector2(sz / 2.0, sz / 2.0), 0.0, self._white_color)

    # bp-7.1 lateral control mode badge (A=angle, C=curvature, OP=other)
    if self._show_lateral_mode and self._lateral_mode:
      mode = self._lateral_mode
      if mode == "angleState":
        letter, color = "A", rl.Color(70, 140, 255, 235)
      elif mode in ("curvatureStateDEPRECATED", "pidState"):
        letter, color = "C", rl.Color(255, 175, 40, 235)
      elif mode == "torqueState":
        letter, color = "T", rl.Color(190, 120, 255, 235)
      else:
        letter, color = "OP", rl.Color(150, 160, 165, 235)
      badge_r = max(20.0, self._rect.width * 0.18)
      lx = center_x - r * 0.62
      ly = center_y + r * 0.62
      rl.draw_circle(int(lx), int(ly), badge_r, rl.Color(15, 18, 22, 235))
      rl.draw_circle_lines(int(lx), int(ly), badge_r, color)
      size = int(badge_r * (1.2 if len(letter) == 2 else 1.5))
      tw = rl.measure_text_ex(self._font_bold, letter, size, 0).x
      rl.draw_text_ex(self._font_bold, letter,
                      rl.Vector2(lx - tw / 2.0, ly - size * 0.55), size, 0, color)

  def _draw_texture_rotated(self, texture: rl.Texture, cx: float, cy: float, tint: rl.Color) -> None:
    w, h = float(texture.width), float(texture.height)
    src = rl.Rectangle(0, 0, w, h)
    # raylib DrawTexturePro translates to dest, then rotates around -origin,
    # so with origin=(w/2,h/2) the texture centre lands exactly at dest=(cx,cy).
    # Previously dest was (cx-w/2, cy-h/2), shifting the wheel up-left by half
    # its size out of the dark background circle.
    dst = rl.Rectangle(cx, cy, w, h)
    origin = rl.Vector2(w / 2, h / 2)
    rl.draw_texture_pro(texture, src, dst, origin, self._wheel_angle_deg, tint)

  def _held_or_actual_mode(self):
    now = time.time()
    if self._hold_end_time and now < self._hold_end_time:
      return self._held_mode

    if self._hold_end_time and now >= self._hold_end_time:
      self._hold_end_time = self._held_mode = None

    return self._experimental_mode

  def _is_toggle_allowed(self):
    if not self._params.get_bool("ExperimentalModeConfirmed"):
      return False

    car_params = ui_state.sm["carParams"]
    if car_params.alphaLongitudinalAvailable:
      return self._params.get_bool("AlphaLongitudinalEnabled")
    else:
      return car_params.openpilotLongitudinalControl
