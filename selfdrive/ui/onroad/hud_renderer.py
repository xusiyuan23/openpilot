import pyray as rl
from dataclasses import dataclass
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.onroad.exp_button import ExpButton
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.common.conversions import Conversions as CV
from openpilot.system.ui.lib.widget import Widget

# Constants
SET_SPEED_NA = 255
# 地图限速单位：True = liveMapDataSP.speedLimit 是 km/h；False = 是 m/s
MAP_LIMIT_IS_KPH = True
# 中文字形缺失：True = 只保留 ASCII 字符，避免中文路名显示成方块
ROAD_NAME_ASCII_ONLY = False
ROAD_NAME_MAX_LEN = 36
# 路名显示位置：'top_center'=顶部正中(车速大字上方) / 'top_left'=左上角MAX框上方 / 'bottom'=屏幕底部居中
# 默认 top_center：与车速(居中y≈180)、单位(y≈290)完全错开，不再重叠
ROAD_NAME_POSITION = 'top_center'
# 地图限速牌额外下移量（若仍被状态栏遮挡可调大，如 40）
MAP_SIGN_Y_OFFSET = 0
# 调试：True = 强制显示一个"88"测试牌，用来确认限速牌位置（确认后务必改回 False）
#   若开 True 能看到测试牌、关 False 看不到 → 说明代码/位置没问题，是没有地图数据(见 README)
FORCE_SHOW_SPEED_SIGN = False
KM_TO_MILE = 0.621371
CRUISE_DISABLED_CHAR = '–'


@dataclass(frozen=True)
class UIConfig:
  header_height: int = 300
  border_size: int = 30
  button_size: int = 192
  set_speed_width_metric: int = 200
  set_speed_width_imperial: int = 172
  set_speed_height: int = 204
  wheel_icon_size: int = 144


@dataclass(frozen=True)
class FontSizes:
  current_speed: int = 176
  speed_unit: int = 66
  max_speed: int = 40
  set_speed: int = 90
  road_name: int = 44


@dataclass(frozen=True)
class Colors:
  white: rl.Color = rl.Color(255, 255, 255, 255)
  disengaged: rl.Color = rl.Color(145, 155, 149, 255)
  override: rl.Color = rl.Color(145, 155, 149, 255)
  engaged: rl.Color = rl.Color(128, 216, 166, 255)
  disengaged_bg: rl.Color = rl.Color(0, 0, 0, 153)
  override_bg: rl.Color = rl.Color(145, 155, 149, 204)
  engaged_bg: rl.Color = rl.Color(128, 216, 166, 204)
  grey: rl.Color = rl.Color(166, 166, 166, 255)
  dark_grey: rl.Color = rl.Color(114, 114, 114, 255)
  black_translucent: rl.Color = rl.Color(0, 0, 0, 166)
  white_translucent: rl.Color = rl.Color(255, 255, 255, 200)
  border_translucent: rl.Color = rl.Color(255, 255, 255, 75)
  header_gradient_start: rl.Color = rl.Color(0, 0, 0, 114)
  header_gradient_end: rl.Color = rl.Color(0, 0, 0, 0)


UI_CONFIG = UIConfig()
FONT_SIZES = FontSizes()
COLORS = Colors()


class HudRenderer(Widget):
  def __init__(self):
    super().__init__()
    self.is_cruise_set: bool = False
    self.is_cruise_available: bool = False
    self.set_speed: float = SET_SPEED_NA
    self.speed: float = 0.0
    self.v_ego_cluster_seen: bool = False

    self.map_limit_valid: bool = False
    self.map_limit: float = 0.0
    self.road_name: str = ""

    self._font_semi_bold: rl.Font = gui_app.font(FontWeight.SEMI_BOLD)
    self._font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._font_medium: rl.Font = gui_app.font(FontWeight.MEDIUM)

    self._exp_button = ExpButton(UI_CONFIG.button_size, UI_CONFIG.wheel_icon_size)

  def _update_state(self) -> None:
    """Update HUD state based on car state and controls state."""
    sm = ui_state.sm
    if sm.recv_frame["carState"] < ui_state.started_frame:
      self.is_cruise_set = False
      self.set_speed = SET_SPEED_NA
      self.speed = 0.0
      self.map_limit_valid = False
      self.road_name = ""
      return

    controls_state = sm['controlsState']
    car_state = sm['carState']

    v_cruise_cluster = car_state.vCruiseCluster
    self.set_speed = (
      controls_state.vCruiseDEPRECATED if v_cruise_cluster == 0.0 else v_cruise_cluster
    )
    self.is_cruise_set = 0 < self.set_speed < SET_SPEED_NA
    self.is_cruise_available = self.set_speed != -1

    if self.is_cruise_set and not ui_state.is_metric:
      self.set_speed *= KM_TO_MILE

    v_ego_cluster = car_state.vEgoCluster
    self.v_ego_cluster_seen = self.v_ego_cluster_seen or v_ego_cluster != 0.0
    v_ego = v_ego_cluster if self.v_ego_cluster_seen else car_state.vEgo
    speed_conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self.speed = max(0.0, v_ego * speed_conversion)

    # ===== 地图相关全部加保护：mapd 重启/消息异常/字段为 bytes 时绝不拖垮 UI =====
    try:
      map_data = sm['liveMapDataSP']
      self.map_limit_valid = bool(map_data.speedLimitValid) and map_data.speedLimit > 0
      limit = float(map_data.speedLimit)
      if self.map_limit_valid:
        if MAP_LIMIT_IS_KPH:
          if not ui_state.is_metric:
            limit *= KM_TO_MILE
        else:
          limit *= 3.6 if ui_state.is_metric else CV.MS_TO_MPH
      self.map_limit = limit

      raw = map_data.roadName or ""
      if isinstance(raw, bytes):
        raw = raw.decode('utf-8', 'ignore')
      road_name = str(raw).strip()
      if ROAD_NAME_ASCII_ONLY:
        road_name = "".join(c for c in road_name if ord(c) < 128).strip()
      if len(road_name) > ROAD_NAME_MAX_LEN:
        # 用三个点代替 …，避免字体缺字形导致渲染异常
        road_name = road_name[:ROAD_NAME_MAX_LEN - 1] + "..."
      self.road_name = road_name
    except Exception:
      # 任何地图数据异常都只让牌子和路名消失，UI 主体照常渲染
      self.map_limit_valid = False
      self.map_limit = 0.0
      self.road_name = ""

  def _render(self, rect: rl.Rectangle) -> None:
    """Render HUD elements to the screen."""
    rl.draw_rectangle_gradient_v(
      int(rect.x),
      int(rect.y),
      int(rect.width),
      UI_CONFIG.header_height,
      COLORS.header_gradient_start,
      COLORS.header_gradient_end,
    )

    if self.is_cruise_available:
      self._draw_set_speed(rect)

    # 地图相关的绘制再包一层：即便字体/尺寸计算出问题也只是不画，不让渲染循环崩掉
    try:
      if self.map_limit_valid or FORCE_SHOW_SPEED_SIGN:
        self._draw_map_speed_limit(rect)
      if self.road_name:
        self._draw_road_name(rect)
    except Exception:
      pass

    self._draw_current_speed(rect)

    button_x = rect.x + rect.width - UI_CONFIG.border_size - UI_CONFIG.button_size
    button_y = rect.y + UI_CONFIG.border_size
    self._exp_button.render(rl.Rectangle(button_x, button_y, UI_CONFIG.button_size, UI_CONFIG.button_size))

  def handle_mouse_event(self) -> bool:
    return bool(self._exp_button.handle_mouse_event())

  def _draw_set_speed(self, rect: rl.Rectangle) -> None:
    """Draw the MAX speed indicator box."""
    set_speed_width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    x = rect.x + 60 + (UI_CONFIG.set_speed_width_imperial - set_speed_width) // 2
    y = rect.y + 45

    set_speed_rect = rl.Rectangle(x, y, set_speed_width, UI_CONFIG.set_speed_height)
    rl.draw_rectangle_rounded(set_speed_rect, 0.2, 30, COLORS.black_translucent)
    rl.draw_rectangle_rounded_lines_ex(set_speed_rect, 0.2, 30, 6, COLORS.border_translucent)

    max_color = COLORS.grey
    set_speed_color = COLORS.dark_grey
    if self.is_cruise_set:
      set_speed_color = COLORS.white
      if ui_state.status == UIStatus.ENGAGED:
        max_color = COLORS.engaged
      elif ui_state.status == UIStatus.DISENGAGED:
        max_color = COLORS.disengaged
      elif ui_state.status == UIStatus.OVERRIDE:
        max_color = COLORS.override

    max_text = "MAX"
    max_text_width = measure_text_cached(self._font_semi_bold, max_text, FONT_SIZES.max_speed).x
    rl.draw_text_ex(
      self._font_semi_bold,
      max_text,
      rl.Vector2(x + (set_speed_width - max_text_width) / 2, y + 27),
      FONT_SIZES.max_speed,
      0,
      max_color,
    )

    set_speed_text = CRUISE_DISABLED_CHAR if not self.is_cruise_set else str(round(self.set_speed))
    speed_text_width = measure_text_cached(self._font_bold, set_speed_text, FONT_SIZES.set_speed).x
    rl.draw_text_ex(
      self._font_bold,
      set_speed_text,
      rl.Vector2(x + (set_speed_width - speed_text_width) / 2, y + 77),
      FONT_SIZES.set_speed,
      0,
      set_speed_color,
    )

  def _draw_map_speed_limit(self, rect: rl.Rectangle) -> None:
    """在地图限速有效时，于 MAX 框右侧绘制一个限速牌（白底黑框样式）。"""
    sign_w, sign_h = 132, 168
    set_speed_width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    x = rect.x + 60 + set_speed_width + 28
    y = rect.y + 45 + MAP_SIGN_Y_OFFSET

    outer = rl.Rectangle(x, y, sign_w, sign_h)
    rl.draw_rectangle_rounded(outer, 0.18, 24, COLORS.white)
    inner = rl.Rectangle(x + 9, y + 9, sign_w - 18, sign_h - 18)
    rl.draw_rectangle_rounded(inner, 0.18, 24, rl.Color(20, 20, 20, 235))

    # 测试模式显示 88 和 TEST 标签，方便确认位置
    value_text = "88" if FORCE_SHOW_SPEED_SIGN else str(int(round(self.map_limit)))
    value_size = measure_text_cached(self._font_bold, value_text, 72)
    rl.draw_text_ex(
      self._font_bold,
      value_text,
      rl.Vector2(x + (sign_w - value_size.x) / 2, y + 30),
      72,
      0,
      COLORS.white,
    )

    label = "TEST" if FORCE_SHOW_SPEED_SIGN else "MAP"
    label_size = measure_text_cached(self._font_medium, label, 26)
    rl.draw_text_ex(
      self._font_medium,
      label,
      rl.Vector2(x + (sign_w - label_size.x) / 2, y + sign_h - 48),
      26,
      0,
      COLORS.grey,
    )

  def _draw_road_name(self, rect: rl.Rectangle) -> None:
    """显示当前路名。位置由 ROAD_NAME_POSITION 决定，默认顶部正中、在车速大字上方，
    与当前车速(居中 y≈180)和单位(y≈290)完全错开，避免重叠。"""
    text = self.road_name
    font_size = FONT_SIZES.road_name
    text_size = measure_text_cached(self._font_semi_bold, text, font_size).x
    while text_size > rect.width * 0.68 and font_size > 30:
      font_size -= 4
      text_size = measure_text_cached(self._font_semi_bold, text, font_size).x

    if ROAD_NAME_POSITION == 'top_left':
      # 左上角，MAX 框上方（y≈8），左对齐
      x = rect.x + 60
      y = rect.y + 8
    elif ROAD_NAME_POSITION == 'bottom':
      # 屏幕底部居中（header 之外，摄像头画面下缘）
      y = rect.y + UI_CONFIG.header_height + 30
      x = rect.x + (rect.width - text_size) / 2
    else:  # top_center —— 默认
      # 顶部正中，车速大字上方。车速文字顶约 y=92，这里 y=18 留足间距
      x = rect.x + (rect.width - text_size) / 2
      y = rect.y + 18

    pad_x, pad_y = 18, 6
    bg = rl.Rectangle(x - pad_x, y - pad_y, text_size + pad_x * 2, font_size + pad_y * 2)
    rl.draw_rectangle_rounded(bg, 0.35, 16, rl.Color(0, 0, 0, 140))
    rl.draw_text_ex(self._font_semi_bold, text, rl.Vector2(x, y), font_size, 0, COLORS.white_translucent)

  def _draw_current_speed(self, rect: rl.Rectangle) -> None:
    """Draw the current vehicle speed and unit."""
    speed_text = str(round(self.speed))
    speed_text_size = measure_text_cached(self._font_bold, speed_text, FONT_SIZES.current_speed)
    speed_pos = rl.Vector2(rect.x + rect.width / 2 - speed_text_size.x / 2, 180 - speed_text_size.y / 2)
    rl.draw_text_ex(self._font_bold, speed_text, speed_pos, FONT_SIZES.current_speed, 0, COLORS.white)

    unit_text = "km/h" if ui_state.is_metric else "mph"
    unit_text_size = measure_text_cached(self._font_medium, unit_text, FONT_SIZES.speed_unit)
    unit_pos = rl.Vector2(rect.x + rect.width / 2 - unit_text_size / 2, 290 - unit_text_size.y / 2)
    rl.draw_text_ex(self._font_medium, unit_text, unit_pos, FONT_SIZES.speed_unit, 0, COLORS.white_translucent)
