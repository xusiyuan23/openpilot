# BPFS:HudLayoutScale 布局框与纵向中心按 1.3 倍字号适配
import os
import time  # BP71OPT:HudOpt / HudThrottle
from datetime import datetime, timedelta, timezone
import pyray as rl
from openpilot.common.params import Params
from dataclasses import dataclass
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.onroad.exp_button import ExpButton
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.text_render import no_text_scale
from openpilot.common.conversions import Conversions as CV
from openpilot.system.ui.lib.widget import Widget

# Classic HUD is drawn inside no_text_scale(), so it does not inherit the
# global 1.456 UI text scale. Scale the whole classic HUD (fonts, boxes,
# paddings and anchors) by 30% here, while prompt-box font sizes get another +30% via TEXT_SCALE.
# Override with BP_HUD_SCALE (e.g. 1.0 restores the old size, 1.5 = +50%).
HUD_SCALE = max(1.0, float(os.getenv("BP_HUD_SCALE", "1.3")))
# Prompt-box / label text gets one more +30% on top of the HUD_SCALE layout
# (1.3 x 1.3 = 1.69 vs. the original bp-4.0) so MAX, set-speed, speed-limit,
# road name, km/h unit and chevron captions are readable on the comma 3 panel.
TEXT_SCALE = max(1.0, float(os.getenv("BP_HUD_TEXT_SCALE", "1.69")))


def _px(value: float) -> int:
  return int(round(value * HUD_SCALE))


def _fs(value: float) -> int:
  return int(round(value * TEXT_SCALE))

# Constants
SET_SPEED_NA = 255
# 地图限速单位：True = liveMapDataSP.speedLimit 是 km/h；False = 是 m/s
# mapd 写入的 MapSpeedLimit 为 m/s（与 sunnypilot 7.1 一致），需乘 3.6 转 km/h
MAP_LIMIT_IS_KPH = False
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
# 经典 HUD 导航卡片配色（与新版 HUD 导航卡保持一致，浅色描边 + 青色强调）
NAV_CARD_BG = rl.Color(10, 22, 34, 205)
NAV_CARD_BORDER = rl.Color(120, 175, 205, 110)
NAV_ACCENT = rl.Color(96, 208, 236, 255)
NAV_WARN = rl.Color(230, 195, 70, 255)
BEIJING_TZ = timezone(timedelta(hours=8))


def _as_text(value) -> str:
  if isinstance(value, str):
    return value
  if isinstance(value, bytes):
    return value.decode("utf-8", "replace")
  return ""


def _maneuver_arrow(action: str) -> str:
  a = (action or "").lower()
  if "掉头" in a or "uturn" in a:
    return "⤴"
  if "左" in a or "left" in a:
    return "↖"
  if "右" in a or "right" in a:
    return "↗"
  if "直" in a or "straight" in a or "continue" in a:
    return "↑"
  if "并入" in a or "merge" in a:
    return "⇧"
  return "↑"


def classic_nav_card_rect(rect: rl.Rectangle) -> rl.Rectangle:
  """Classic HUD navigation card: right column, below the exp button."""
  w = _px(420)
  h = _px(192)
  return rl.Rectangle(rect.x + rect.width - _px(30) - w, rect.y + _px(246), w, h)


def classic_nav_eta_rect(rect: rl.Rectangle) -> rl.Rectangle:
  """Classic HUD arrival/remaining card directly below the nav card."""
  card = classic_nav_card_rect(rect)
  return rl.Rectangle(card.x, card.y + card.height + _px(10), card.width, _px(90))


@dataclass(frozen=True)
class UIConfig:
  header_height: int = _px(420)
  border_size: int = _px(30)
  button_size: int = _px(192)
  set_speed_width_metric: int = _px(260)
  set_speed_width_imperial: int = _px(224)
  set_speed_height: int = _px(265)
  wheel_icon_size: int = _px(144)


@dataclass(frozen=True)
class FontSizes:
  current_speed: int = _px(176)
  speed_unit: int = _fs(66)
  max_speed: int = _fs(40)
  set_speed: int = _fs(90)
  road_name: int = _fs(44)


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


HUD_STYLE_KEY = "OnroadHudStyle"
_hud_style_cache = ("", 0.0)


def hud_style() -> str:
  """Cached HUD skin selection (1 Hz); 'classic' restores the pre-HUD layout."""
  global _hud_style_cache
  now = time.monotonic()
  style, ts = _hud_style_cache
  if now - ts < 1.0:
    return style
  try:
    raw = Params().get(HUD_STYLE_KEY, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", "replace")
    style = str(raw or "new").strip().lower()
  except Exception:
    style = "new"
  _hud_style_cache = (style, now)
  return style


def clear_hud_style_cache() -> None:
  global _hud_style_cache
  _hud_style_cache = ("", 0.0)


def use_new_hud() -> bool:
  return hud_style() != "classic"


def classic_max_box_rect(rect: rl.Rectangle) -> rl.Rectangle:
  """MAX/set-speed box of the classic HUD, scaled by HUD_SCALE."""
  sw = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
  return rl.Rectangle(
    rect.x + _px(60) + (UI_CONFIG.set_speed_width_imperial - sw) // 2,
    rect.y + _px(45), sw, UI_CONFIG.set_speed_height,
  )


class ClassicHudRenderer(Widget):
  def __init__(self):
    super().__init__()
    self.is_cruise_set: bool = False
    self.is_cruise_available: bool = False
    self.set_speed: float = SET_SPEED_NA
    self.speed: float = 0.0
    self.v_ego_cluster_seen: bool = False

    self.map_limit_valid: bool = False
    self.map_limit: float = 0.0
    self.speed_limit_source: str = "none"  # "map" | "vision" | "none"
    self.vision_limit_valid: bool = False
    self.vision_limit: float = 0.0
    self.road_name: str = ""

    # Online guidance (navd / AMap) shown in the right-hand column.
    self.nav_active: bool = False
    self.nav_arrow: str = "↑"
    self.nav_primary: str = ""
    self.nav_secondary: str = ""
    self.nav_distance: float = 0.0
    self.nav_eta: str = "--:--"
    self.nav_remaining: str = ""
    self.nav_progress: float = 0.05
    self._nav_enabled: bool = False
    self._nav_opt_ts: float = -999.0
    self._nav_prev_active: bool = False
    self._nav_initial_distance: float = 0.0
    self._nav_road_param: str = ""
    self.nav_road_name: str = ""
    self.nav_speed_limit_kph: float = 0.0
    self._nav_text_cache: dict[tuple[int, str, int], tuple] = {}

    self._font_semi_bold: rl.Font = gui_app.font(FontWeight.SEMI_BOLD)
    self._font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._font_medium: rl.Font = gui_app.font(FontWeight.MEDIUM)

    self._exp_button = ExpButton(UI_CONFIG.button_size, UI_CONFIG.wheel_icon_size)
    self._show_brake_status = False
    self._brake_ts = 0.0
    # BP71OPT:HudOpt / HudThrottle / HudStaticCache
    self._last_state_ts = 0.0
    self._last_speed_int = None
    self._last_speed_text = ''
    self._last_speed_size = None
    self._static_texture = None
    self._static_key = None


  # BP71OPT:HudStaticCache 静态 HUD 层缓存为离屏纹理，仅在尺寸/单位变化时重建
  def prepare_static(self, rect: rl.Rectangle) -> None:
    key = (int(rect.x), int(rect.y), int(rect.width), bool(ui_state.is_metric))
    if self._static_key == key and self._static_texture is not None:
      return
    if self._static_texture is not None:
      rl.unload_render_texture(self._static_texture)
      self._static_texture = None
    w, h = int(rect.width), int(UI_CONFIG.header_height)
    if w <= 0 or h <= 0:
      return
    tex = rl.load_render_texture(w, h)
    rl.begin_texture_mode(tex)
    with no_text_scale():
      rl.clear_background(rl.BLANK)
      rl.draw_rectangle_gradient_v(0, 0, w, h, COLORS.header_gradient_start, COLORS.header_gradient_end)
      sw = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
      box = rl.Rectangle(_px(60) + (UI_CONFIG.set_speed_width_imperial - sw) // 2, _px(45), sw, UI_CONFIG.set_speed_height)
      rl.draw_rectangle_rounded(box, 0.2, 30, COLORS.black_translucent)
      rl.draw_rectangle_rounded_lines_ex(box, 0.2, 30, 6, COLORS.border_translucent)
      unit_text = "km/h" if ui_state.is_metric else "mph"
      unit_size = measure_text_cached(self._font_medium, unit_text, FONT_SIZES.speed_unit)
      rl.draw_text_ex(self._font_medium, unit_text,
                      rl.Vector2(w / 2 - unit_size.x / 2, _px(365) - int(rect.y) - unit_size.y / 2),
                      FONT_SIZES.speed_unit, 0, COLORS.white_translucent)

    rl.end_texture_mode()
    self._static_texture = tex
    self._static_key = key

  def _draw_static_layer(self, rect: rl.Rectangle) -> None:
    self.prepare_static(rect)
    if self._static_texture is not None:
      rl.draw_texture_pro(
        self._static_texture.texture,  # BP71FIX:HudRenderTexture RenderTexture 需取 .texture
        rl.Rectangle(0, 0, float(self._static_texture.texture.width), -float(self._static_texture.texture.height)),
        rl.Rectangle(rect.x, rect.y, rect.width, UI_CONFIG.header_height),
        rl.Vector2(0, 0), 0.0, rl.WHITE,
      )
    else:
      rl.draw_rectangle_gradient_v(
        int(rect.x), int(rect.y), int(rect.width), UI_CONFIG.header_height,
        COLORS.header_gradient_start, COLORS.header_gradient_end,
      )

  def _update_state(self) -> None:
    """Update HUD state based on car state and controls state."""
    sm = ui_state.sm
    # BP71OPT:HudThrottle HUD 状态（含限速/路名）限制到 10Hz
    now = time.monotonic()
    if now - self._last_state_ts < 0.1:
      return
    self._last_state_ts = now
    if sm.recv_frame["carState"] < ui_state.started_frame:
      self.is_cruise_set = False
      self.set_speed = SET_SPEED_NA
      self.speed = 0.0
      self.map_limit_valid = False
      self.map_limit = 0.0
      self.speed_limit_source = "none"
      self.vision_limit_valid = False
      self.vision_limit = 0.0
      self.road_name = ""
      self._reset_nav()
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

    # 原车视觉识别的限速牌（福特 TSR：carState.cruiseState.speedLimit，单位 m/s）
    vision_valid = False
    vision_limit = 0.0
    try:
      vision_ms = float(getattr(getattr(car_state, "cruiseState", None), "speedLimit", 0.0) or 0.0)
      if 0.5 < vision_ms < 80.0:
        vision_valid = True
        vision_limit = vision_ms * speed_conversion
    except Exception:
      pass
    self.vision_limit_valid = vision_valid
    self.vision_limit = vision_limit

    # AMap online guidance must be read before the map/road-name block so its
    # current road and speed limit take priority over mapd/vision data.
    self._update_nav_state(sm, now)

    # ===== 地图相关全部加保护：mapd 重启/消息异常/字段为 bytes 时绝不拖垮 UI =====
    # 限速牌优先级：高德导航限速 > mapd 地图限速 > 原车视觉识别限速牌 > 不显示
    map_valid = False
    map_limit = 0.0
    road_name_out = ""
    try:
      map_data = sm['liveMapDataSP']
      map_valid = bool(map_data.speedLimitValid) and map_data.speedLimit > 0
      limit = float(map_data.speedLimit)
      if map_valid:
        if MAP_LIMIT_IS_KPH:
          if not ui_state.is_metric:
            limit *= KM_TO_MILE
        else:
          limit *= 3.6 if ui_state.is_metric else CV.MS_TO_MPH
        map_limit = limit

      raw = map_data.roadName or ""
      if isinstance(raw, bytes):
        raw = raw.decode('utf-8', 'ignore')
      road_name = str(raw).strip()
      if ROAD_NAME_ASCII_ONLY:
        road_name = "".join(c for c in road_name if ord(c) < 128).strip()
      if len(road_name) > ROAD_NAME_MAX_LEN:
        # 用三个点代替 …，避免字体缺字形导致渲染异常
        road_name = road_name[:ROAD_NAME_MAX_LEN - 1] + "..."
      road_name_out = road_name
    except Exception:
      # 任何地图数据异常都只让地图限速/路名失效，回退视觉限速牌，UI 主体照常渲染
      map_valid = False
      map_limit = 0.0
      road_name_out = ""

    # AMap current road name overrides mapd's road name while routing is live.
    if self._nav_enabled and self.nav_road_name:
      road_name_out = self.nav_road_name[:ROAD_NAME_MAX_LEN]
    self.road_name = road_name_out

    nav_limit_valid = self._nav_enabled and self.nav_speed_limit_kph > 0.0
    if nav_limit_valid:
      self.map_limit = self.nav_speed_limit_kph if ui_state.is_metric else self.nav_speed_limit_kph * KM_TO_MILE
      self.map_limit_valid = True
      self.speed_limit_source = "map"
    elif map_valid:
      self.map_limit = map_limit
      self.map_limit_valid = True
      self.speed_limit_source = "map"
    elif self.vision_limit_valid:
      self.map_limit = self.vision_limit
      self.map_limit_valid = True
      self.speed_limit_source = "vision"
    else:
      self.map_limit = 0.0
      self.map_limit_valid = False
      self.speed_limit_source = "none"

  def _reset_nav(self) -> None:
    self.nav_active = False
    self.nav_arrow = "↑"
    self.nav_primary = ""
    self.nav_secondary = ""
    self.nav_distance = 0.0
    self.nav_eta = "--:--"
    self.nav_remaining = ""
    self.nav_progress = 0.05
    self.nav_road_name = ""
    self.nav_speed_limit_kph = 0.0
    self._nav_prev_active = False
    self._nav_initial_distance = 0.0

  @staticmethod
  def _eta_clock(seconds: float) -> str:
    if seconds <= 0:
      return "--:--"
    lt = datetime.now(timezone.utc).astimezone(BEIJING_TZ) + timedelta(seconds=seconds)
    return f"{lt.hour:02d}:{lt.minute:02d}"

  def _update_nav_state(self, sm, now: float) -> None:
    """Read navInstruction (published by navd for AMap online guidance)."""
    try:
      if now - self._nav_opt_ts >= 1.0:
        self._nav_opt_ts = now
        try:
          self._nav_enabled = bool(Params().get_bool("OnlineNavigationEnabled"))
        except Exception:
          self._nav_enabled = False
        try:
          raw_road = Params().get("NavRoadName", encoding="utf-8")
          if isinstance(raw_road, bytes):
            raw_road = raw_road.decode("utf-8", "replace")
          self._nav_road_param = str(raw_road or "").strip()
        except Exception:
          self._nav_road_param = ""
      if not self._nav_enabled:
        self._reset_nav()
        return
      nav = sm["navInstruction"]
      alive = bool(sm.alive["navInstruction"]) and bool(sm.valid["navInstruction"])
      if not alive:
        self._reset_nav()
        return

      primary = _as_text(getattr(nav, "maneuverPrimaryText", ""))
      secondary = _as_text(getattr(nav, "maneuverSecondaryText", ""))
      action = _as_text(getattr(nav, "maneuverType", "")) or _as_text(getattr(nav, "maneuverModifier", ""))
      distance = float(getattr(nav, "maneuverDistance", 0.0) or 0.0)
      rem_m = float(getattr(nav, "distanceRemaining", 0.0) or 0.0)
      rem_s = float(getattr(nav, "timeRemaining", 0.0) or 0.0)
      raw_limit_ms = float(getattr(nav, "speedLimit", 0.0) or 0.0)
      nav_limit_kph = raw_limit_ms * 3.6 if 0.5 < raw_limit_ms < 80.0 else 0.0
      self.nav_speed_limit_kph = nav_limit_kph if primary and rem_m > 0 else 0.0
      self.nav_road_name = self._nav_road_param if (primary and rem_m > 0) else ""
      if not primary:
        # navd publishes an empty instruction when no route is active.
        self._reset_nav()
        return

      if not self._nav_prev_active:
        self._nav_initial_distance = 0.0
      self._nav_prev_active = True
      if rem_m > 0 and (self._nav_initial_distance == 0 or rem_m > self._nav_initial_distance):
        self._nav_initial_distance = rem_m

      self.nav_active = bool(primary)
      self.nav_arrow = _maneuver_arrow(action)
      self.nav_primary = primary
      self.nav_secondary = secondary
      self.nav_distance = max(0.0, distance)
      self.nav_eta = self._eta_clock(rem_s)
      if ui_state.is_metric:
        self.nav_remaining = f"{int(round(rem_s / 60))}分钟 · {rem_m / 1000:.1f}公里"
      else:
        self.nav_remaining = f"{int(round(rem_s / 60))}分钟 · {rem_m * KM_TO_MILE / 1000:.1f}英里"
      self.nav_progress = (1.0 - rem_m / self._nav_initial_distance) if self._nav_initial_distance > 0 else 0.05
    except Exception:
      self._reset_nav()

  def _render(self, rect: rl.Rectangle) -> None:
    """Render HUD elements to the screen."""
    # The classic HUD layout is tuned to exact pixel sizes; HUD_SCALE above
    # applies the same sizing factor to every element consistently.
    with no_text_scale():
      self._render_unscaled(rect)

  def _render_unscaled(self, rect: rl.Rectangle) -> None:
    self._draw_static_layer(rect)  # BP71OPT:HudStaticCache

    if self.is_cruise_available:
      self._draw_set_speed(rect)

    # 地图相关的绘制再包一层：即便字体/尺寸计算出问题也只是不画，不让渲染循环崩掉
    try:
      if self.map_limit_valid or FORCE_SHOW_SPEED_SIGN:
        self._draw_map_speed_limit(rect)
      if self.road_name:
        self._draw_road_name(rect)
      if self.nav_active:
        self._draw_navigation(rect)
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
    x = rect.x + _px(60) + (UI_CONFIG.set_speed_width_imperial - set_speed_width) // 2
    y = rect.y + _px(45)

    set_speed_rect = rl.Rectangle(x, y, set_speed_width, UI_CONFIG.set_speed_height)
    # BP71OPT:HudStaticCache MAX 框已缓存进静态纹理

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
      rl.Vector2(x + (set_speed_width - max_text_width) / 2, y + _px(27)),
      FONT_SIZES.max_speed,
      0,
      max_color,
    )

    set_speed_text = CRUISE_DISABLED_CHAR if not self.is_cruise_set else str(round(self.set_speed))
    speed_text_width = measure_text_cached(self._font_bold, set_speed_text, FONT_SIZES.set_speed).x
    rl.draw_text_ex(
      self._font_bold,
      set_speed_text,
      rl.Vector2(x + (set_speed_width - speed_text_width) / 2, y + _px(77)),
      FONT_SIZES.set_speed,
      0,
      set_speed_color,
    )

  def _draw_map_speed_limit(self, rect: rl.Rectangle) -> None:
    """在地图限速有效时，于 MAX 框右侧绘制一个限速牌（白底黑框样式）。"""
    sign_w, sign_h = _px(172), _px(218)
    set_speed_width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    x = rect.x + _px(60) + set_speed_width + _px(28)
    y = rect.y + _px(45 + MAP_SIGN_Y_OFFSET)

    outer = rl.Rectangle(x, y, sign_w, sign_h)
    rl.draw_rectangle_rounded(outer, 0.18, 24, COLORS.white)
    inner = rl.Rectangle(x + 9, y + 9, sign_w - 18, sign_h - 18)
    rl.draw_rectangle_rounded(inner, 0.18, 24, rl.Color(20, 20, 20, 235))

    # 测试模式显示 88 和 TEST 标签，方便确认位置
    value_text = "88" if FORCE_SHOW_SPEED_SIGN else str(int(round(self.map_limit)))
    value_size = measure_text_cached(self._font_bold, value_text, _fs(72))
    rl.draw_text_ex(
      self._font_bold,
      value_text,
      rl.Vector2(x + (sign_w - value_size.x) / 2, y + _px(30)),
      _fs(72),
      0,
      COLORS.white,
    )

    if FORCE_SHOW_SPEED_SIGN:
      label = "TEST"
    elif self.speed_limit_source == "vision":
      label = "CAM"
    else:
      label = "MAP"
    label_size = measure_text_cached(self._font_medium, label, _fs(26))
    rl.draw_text_ex(
      self._font_medium,
      label,
      rl.Vector2(x + (sign_w - label_size.x) / 2, y + sign_h - _px(48)),
      _px(26),
      0,
      COLORS.grey,
    )

  def _draw_road_name(self, rect: rl.Rectangle) -> None:
    """显示当前路名。位置由 ROAD_NAME_POSITION 决定，默认顶部正中、在车速大字上方，
    与当前车速(居中 y≈180)和单位(y≈290)完全错开，避免重叠。"""
    text = self.road_name
    font = self._font_semi_bold
    try:
      from openpilot.bluepilot.ui.lib.i18n import font_for_text, has_cjk

      # Road names can contain glyphs outside the UI translation set; build a
      # small per-name CJK atlas so Chinese road names never render as boxes.
      if has_cjk(text):
        font = font_for_text(text, FONT_SIZES.road_name) or font
    except Exception:
      pass
    font_size = FONT_SIZES.road_name
    text_size = measure_text_cached(font, text, font_size).x
    min_font_size = _fs(30)
    while text_size > rect.width * 0.68 and font_size > min_font_size:
      font_size -= 4
      text_size = measure_text_cached(font, text, font_size).x

    if ROAD_NAME_POSITION == 'top_left':
      # 左上角，MAX 框上方，左对齐
      x = rect.x + _px(60)
      y = rect.y + _px(8)
    elif ROAD_NAME_POSITION == 'bottom':
      # 屏幕底部居中（header 之外，摄像头画面下缘）
      y = rect.y + UI_CONFIG.header_height + _px(30)
      x = rect.x + (rect.width - text_size) / 2
    else:  # top_center —— 默认
      # 顶部正中，车速大字上方，留足间距避免与放大后的车速重叠
      x = rect.x + (rect.width - text_size) / 2
      y = rect.y + _px(18)

    pad_x, pad_y = _px(18), _px(6)
    bg = rl.Rectangle(x - pad_x, y - pad_y, text_size + pad_x * 2, font_size + pad_y * 2)
    rl.draw_rectangle_rounded(bg, 0.35, 16, rl.Color(0, 0, 0, 140))
    rl.draw_text_ex(font, text, rl.Vector2(x, y), font_size, 0, COLORS.white_translucent)

  # --- classic HUD navigation card (AMap / navd) -----------------------------

  @staticmethod
  def _font_key(font) -> int:
    try:
      return int(font.texture.id)
    except Exception:
      return id(font)

  def _nav_font(self, font, text: str, size: int):
    if not text or text.isascii():
      return font
    try:
      from openpilot.bluepilot.ui.lib.i18n import font_for_text, needs_dynamic_font
      if needs_dynamic_font(text):
        return font_for_text(text, size) or font
    except Exception:
      pass
    return font

  def _nav_metrics(self, text: str, font, size: int):
    key = (self._font_key(font), text, size)
    entry = self._nav_text_cache.get(key)
    if entry is None:
      resolved = self._nav_font(font, text, size)
      width = float(measure_text_cached(resolved, text, size).x)
      if len(self._nav_text_cache) >= 96:
        self._nav_text_cache.clear()
      entry = (resolved, width)
      self._nav_text_cache[key] = entry
    return entry

  def _fit_nav_text(self, text: str, font, size: int, max_width: float) -> str:
    if not text:
      return ""
    if self._nav_metrics(text, font, size)[1] <= max_width:
      return text
    ell = "..."
    lo, hi = 0, len(text)
    while lo < hi:
      mid = (lo + hi + 1) // 2
      if self._nav_metrics(text[:mid] + ell, font, size)[1] <= max_width:
        lo = mid
      else:
        hi = mid - 1
    return (text[:lo] + ell) if lo > 0 else ell

  def _draw_nav_text(self, text: str, x: float, y: float, size: int, color: rl.Color,
                     font, align: str = "left") -> float:
    if not text:
      return 0.0
    resolved, width = self._nav_metrics(text, font, size)
    if align == "center":
      x -= width / 2
    elif align == "right":
      x -= width
    rl.draw_text_ex(resolved, text, rl.Vector2(x, y), size, 0, color)
    return width

  def _draw_navigation(self, rect: rl.Rectangle) -> None:
    """Right-column navigation card + arrival card, mirroring the new HUD."""
    if not (self.nav_active and self.nav_primary):
      return
    card = classic_nav_card_rect(rect)
    eta = classic_nav_eta_rect(rect)
    x, y, w = card.x, card.y, card.width

    rl.draw_rectangle_rounded(card, 0.2, 24, NAV_CARD_BG)
    rl.draw_rectangle_rounded_lines_ex(card, 0.2, 24, 3, NAV_CARD_BORDER)
    self._draw_nav_text(self.nav_arrow, x + _px(16), y + _px(8), _fs(58), NAV_ACCENT, self._font_bold)

    tx = x + _px(104)
    max_w = w - _px(104) - _px(14)
    dist = self.nav_distance
    if ui_state.is_metric:
      dist_txt = f"{dist / 1000:.1f}公里" if dist >= 1000 else f"{int(round(dist))}米"
    else:
      ft = dist * 3.28084
      dist_txt = f"{ft / 5280:.1f}英里" if ft >= 5280 else f"{int(round(ft))}英尺"
    self._draw_nav_text(self._fit_nav_text(dist_txt, self._font_bold, _fs(42), max_w),
                        tx, y + _px(8), _fs(42), COLORS.white, self._font_bold)
    self._draw_nav_text(self._fit_nav_text(self.nav_primary, self._font_medium, _fs(30), max_w),
                        tx, y + _px(64), _fs(30), COLORS.white, self._font_medium)
    if self.nav_secondary:
      self._draw_nav_text(self._fit_nav_text(self.nav_secondary, self._font_medium, _fs(24), max_w),
                          tx, y + _px(108), _fs(24), COLORS.grey, self._font_medium)

    track_x, track_y = x + _px(18), y + _px(176)
    track_w, track_h = w - 2 * _px(18), _px(9)
    rl.draw_rectangle_rounded(rl.Rectangle(track_x, track_y, track_w, track_h), 0.5, 6, rl.Color(90, 100, 110, 180))
    fill = max(0.05, min(1.0, self.nav_progress))
    rl.draw_rectangle_rounded(rl.Rectangle(track_x, track_y, track_w * fill, track_h), 0.5, 6, NAV_ACCENT)

    rl.draw_rectangle_rounded(eta, 0.2, 24, NAV_CARD_BG)
    rl.draw_rectangle_rounded_lines_ex(eta, 0.2, 24, 3, NAV_WARN)
    ex, ey = eta.x, eta.y
    self._draw_nav_text(f"{self.nav_eta} 到达", ex + _px(18), ey + _px(8), _fs(30),
                        COLORS.white, self._font_semi_bold)
    if self.nav_remaining:
      rem = self._fit_nav_text(self.nav_remaining, self._font_medium, _fs(23), eta.width - 2 * _px(18))
      self._draw_nav_text(rem, ex + _px(18), ey + _px(52), _fs(23), COLORS.grey, self._font_medium)

  def _draw_current_speed(self, rect: rl.Rectangle) -> None:
    """Draw the current vehicle speed and unit."""
    # BP71OPT:HudTextCache 车速文本/尺寸只在数字变化时重算
    speed_int = round(self.speed)
    if speed_int != self._last_speed_int:
      self._last_speed_int = speed_int
      self._last_speed_text = str(speed_int)
      self._last_speed_size = measure_text_cached(self._font_bold, self._last_speed_text, FONT_SIZES.current_speed)
    speed_text = self._last_speed_text
    speed_text_size = self._last_speed_size
    speed_pos = rl.Vector2(rect.x + rect.width / 2 - speed_text_size.x / 2, _px(194) - speed_text_size.y / 2)
    # bp-7.1 ShowBrakeStatus: turn the speed readout red while braking.
    now = time.monotonic()
    if now - self._brake_ts > 1.0:
      self._brake_ts = now
      try:
        from openpilot.common.params import Params
        self._show_brake_status = Params().get_bool("ShowBrakeStatus", False)
      except Exception:
        self._show_brake_status = False
    speed_color = COLORS.white
    if self._show_brake_status:
      try:
        cs = ui_state.sm["carState"]
        if float(getattr(cs, "brake", 0.0)) > 0.05 or bool(getattr(cs, "brakePressed", False)):
          speed_color = rl.Color(255, 60, 60, 255)
      except Exception:
        pass
    rl.draw_text_ex(self._font_bold, speed_text, speed_pos, FONT_SIZES.current_speed, 0, speed_color)

    # BP71OPT:HudStaticCache 单位文本已缓存进静态纹理


class HudRenderer(Widget):
  """Skin dispatcher: 'new' HUD (default) or 'classic' fallback via OnroadHudStyle."""

  def __init__(self):
    super().__init__()
    self._skin = ClassicHudRenderer() if hud_style() == "classic" else None
    if self._skin is None:
      from openpilot.selfdrive.ui.onroad.hud_renderer_new import NewHudRenderer
      self._skin = NewHudRenderer()

  def _sync_skin(self):
    want_new = hud_style() != "classic"
    if want_new and not isinstance(self._skin, ClassicHudRenderer):
      return
    if not want_new and isinstance(self._skin, ClassicHudRenderer):
      return
    if hasattr(self._skin, "close"):
      self._skin.close()
    if want_new:
      from openpilot.selfdrive.ui.onroad.hud_renderer_new import NewHudRenderer
      self._skin = NewHudRenderer()
    else:
      self._skin = ClassicHudRenderer()

  def prepare_static(self, rect: rl.Rectangle) -> None:
    self._sync_skin()
    if hasattr(self._skin, "prepare_static"):
      self._skin.prepare_static(rect)

  def _render(self, rect: rl.Rectangle) -> None:
    self._sync_skin()
    self._skin.render(rect)

  def handle_mouse_event(self) -> bool:
    return bool(self._skin.handle_mouse_event())

  def close(self) -> None:
    if hasattr(self._skin, "close"):
      self._skin.close()


