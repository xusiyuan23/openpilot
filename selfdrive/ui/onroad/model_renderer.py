import math  # BPFS:BlindspotRedLane
import colorsys
import time
import numpy as np
import pyray as rl
from cereal import messaging, car
from dataclasses import dataclass, field
from openpilot.common.params import Params
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.onroad.hud_renderer import use_new_hud
from openpilot.system.ui.lib.application import DEFAULT_FPS, gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.shader_polygon import draw_polygon
from openpilot.system.ui.lib.widget import Widget
from openpilot.selfdrive.locationd.calibrationd import HEIGHT_INIT
from openpilot.bluepilot.ui.lib.model_path_color_bp import (
  PARAM_KEY as MODEL_PATH_COLOR_PARAM,
  RAINBOW_VALUE,
  STOCK_VALUE,
  model_path_gradient,
  normalize_model_path_color,
  rainbow_gradient,
)
from openpilot.bluepilot.ui.lib.theme_pack import get_active_pack

CLIP_MARGIN = 500
MIN_DRAW_DISTANCE = 10.0
MAX_DRAW_DISTANCE = 100.0
PATH_COLOR_TRANSITION_DURATION = 0.5  # Seconds for color transition animation
PATH_BLEND_INCREMENT = 1.0 / (PATH_COLOR_TRANSITION_DURATION * DEFAULT_FPS)

MAX_POINTS = 200

THROTTLE_COLORS = [
  rl.Color(13, 248, 122, 102),   # HSLF(148/360, 0.94, 0.51, 0.4)
  rl.Color(114, 255, 92, 89),    # HSLF(112/360, 1.0, 0.68, 0.35)
  rl.Color(114, 255, 92, 0),     # HSLF(112/360, 1.0, 0.68, 0.0)
]

NO_THROTTLE_COLORS = [
  rl.Color(242, 242, 242, 102), # HSLF(148/360, 0.0, 0.95, 0.4)
  rl.Color(242, 242, 242, 89),  # HSLF(112/360, 0.0, 0.95, 0.35)
  rl.Color(242, 242, 242, 0),   # HSLF(112/360, 0.0, 0.95, 0.0)
]


@dataclass
class ModelPoints:
  raw_points: np.ndarray = field(default_factory=lambda: np.empty((0, 3), dtype=np.float32))
  projected_points: np.ndarray = field(default_factory=lambda: np.empty((0, 2), dtype=np.float32))


@dataclass
class LeadVehicle:
  glow: list[float] = field(default_factory=list)
  chevron: list[float] = field(default_factory=list)
  fill_alpha: int = 0
  d_rel: float = 0.0
  v_lead: float = 0.0
  v_rel: float = 0.0
  is_radar: bool = False


class ModelRenderer(Widget):
  def __init__(self):
    super().__init__()
    self._longitudinal_control = False
    self._experimental_mode = False
    self._blend_factor = 1.0
    self._prev_allow_throttle = True
    self._lane_line_probs = np.zeros(4, dtype=np.float32)
    self._road_edge_stds = np.zeros(2, dtype=np.float32)
    self._lead_vehicles = [LeadVehicle(), LeadVehicle()]
    self._path_offset_z = HEIGHT_INIT[0]

    # BluePilot: 7.1 model-path color preset, cached and refreshed at 1 Hz
    # (never read Params on the 60 fps render path).
    self._params = Params()
    self._custom_path_gradient = None
    self._custom_path_color_value = None
    self._path_color_frame = 0

    # Visuals panel features (BlindSpot warnings / ChevronInfo), also cached at 1 Hz.
    self._blind_spot_enabled = False
    self._chevron_info = 0
    self._radar_lead_overlay = True
    self._radar_overlay_size = 1
    self._feature_frame = 0
    self._theme_colors: dict = {}
    self._theme_gradient = None
    self._enable_bsm = False
    self._left_blindspot = False
    self._right_blindspot = False
    self._font_medium = gui_app.font(FontWeight.MEDIUM)
    self._font_bold = gui_app.font(FontWeight.BOLD)

    # Initialize ModelPoints objects
    self._path = ModelPoints()
    self._lane_lines = [ModelPoints() for _ in range(4)]
    self._road_edges = [ModelPoints() for _ in range(2)]
    self._acceleration_x = np.empty((0,), dtype=np.float32)

    # Transform matrix (3x3 for car space to screen space)
    self._car_space_transform = np.zeros((3, 3), dtype=np.float32)
    self._transform_dirty = True
    self._clip_region = None

    self._exp_gradient = {
      'start': (0.0, 1.0),  # Bottom of path
      'end': (0.0, 0.0),  # Top of path
      'colors': [],
      'stops': [],
    }

    # Get longitudinal control setting from car parameters
    if car_params := Params().get("CarParams"):
      try:
        cp = messaging.log_from_bytes(car_params, car.CarParams)
        self._longitudinal_control = cp.openpilotLongitudinalControl
        self._enable_bsm = bool(cp.enableBsm)
      except Exception:
        pass

  def set_transform(self, transform: np.ndarray):
    self._car_space_transform = transform.astype(np.float32)
    self._transform_dirty = True

  def _render(self, rect: rl.Rectangle):
    sm = ui_state.sm

    # Check if data is up-to-date
    if (sm.recv_frame["liveCalibration"] < ui_state.started_frame or
        sm.recv_frame["modelV2"] < ui_state.started_frame):
      return

    # Set up clipping region
    self._clip_region = rl.Rectangle(
      rect.x - CLIP_MARGIN, rect.y - CLIP_MARGIN, rect.width + 2 * CLIP_MARGIN, rect.height + 2 * CLIP_MARGIN
    )

    # Update state
    self._experimental_mode = sm['selfdriveState'].experimentalMode

    live_calib = sm['liveCalibration']
    self._path_offset_z = live_calib.height[0] if live_calib.height else HEIGHT_INIT[0]

    if sm.updated['carParams']:
      try:
        self._longitudinal_control = sm['carParams'].openpilotLongitudinalControl
        self._enable_bsm = bool(sm['carParams'].enableBsm)
      except Exception:
        pass

    self._refresh_features()

    car_state = sm['carState'] if sm.valid['carState'] else None
    if car_state is not None:
      try:
        self._left_blindspot = bool(car_state.leftBlindspot)
        self._right_blindspot = bool(car_state.rightBlindspot)
      except Exception:
        self._left_blindspot = False
        self._right_blindspot = False
    else:
      self._left_blindspot = False
      self._right_blindspot = False

    model = sm['modelV2']
    radar_state = sm['radarState'] if sm.valid['radarState'] else None
    lead_one = radar_state.leadOne if radar_state else None
    # radard fuses radar tracks with vision leads even on stock-longitudinal cars,
    # so the lead overlay must not be gated on openpilotLongitudinalControl.
    render_lead_indicator = radar_state is not None

    # Update model data when needed
    model_updated = sm.updated['modelV2']
    if model_updated or sm.updated['radarState'] or self._transform_dirty:
      if model_updated:
        self._update_raw_points(model)

      path_x_array = self._path.raw_points[:, 0]
      if path_x_array.size == 0:
        return

      self._update_model(lead_one, path_x_array)
      if render_lead_indicator:
        self._update_leads(radar_state, path_x_array)
      self._transform_dirty = False

    # Draw elements
    self._draw_lane_lines()
    self._draw_path(sm)

    if render_lead_indicator and radar_state:
      self._draw_lead_indicator(sm)

    if self._blind_spot_enabled and self._enable_bsm and (self._left_blindspot or self._right_blindspot):
      self._draw_blind_spot_warnings()

  @staticmethod
  def _set_points(target: np.ndarray, src: np.ndarray) -> np.ndarray:
    # BP71OPT:ModelPrealloc 同形状时原地拷贝，避免每帧分配新数组
    if isinstance(target, np.ndarray) and target.shape == src.shape and target.dtype == src.dtype:
      np.copyto(target, src)
      return target
    return src

  def _update_raw_points(self, model):
    """Update raw 3D points from model data"""
    self._path.raw_points = self._set_points(self._path.raw_points, np.array([model.position.x, model.position.y, model.position.z], dtype=np.float32).T)  # BP71OPT:ModelPrealloc

    for i, lane_line in enumerate(model.laneLines):
      self._lane_lines[i].raw_points = self._set_points(self._lane_lines[i].raw_points, np.array([lane_line.x, lane_line.y, lane_line.z], dtype=np.float32).T)  # BP71OPT:ModelPrealloc

    for i, road_edge in enumerate(model.roadEdges):
      self._road_edges[i].raw_points = self._set_points(self._road_edges[i].raw_points, np.array([road_edge.x, road_edge.y, road_edge.z], dtype=np.float32).T)  # BP71OPT:ModelPrealloc

    self._lane_line_probs = self._set_points(self._lane_line_probs, np.array(model.laneLineProbs, dtype=np.float32))  # BP71OPT:ModelPrealloc
    self._road_edge_stds = self._set_points(self._road_edge_stds, np.array(model.roadEdgeStds, dtype=np.float32))  # BP71OPT:ModelPrealloc
    self._acceleration_x = self._set_points(self._acceleration_x, np.array(model.acceleration.x, dtype=np.float32))  # BP71OPT:ModelPrealloc

  def _update_leads(self, radar_state, path_x_array):
    """Update positions of lead vehicles"""
    self._lead_vehicles = [LeadVehicle(), LeadVehicle()]
    leads = [radar_state.leadOne, radar_state.leadTwo]

    for i, lead_data in enumerate(leads):
      if lead_data and lead_data.status:
        d_rel, y_rel, v_rel = lead_data.dRel, lead_data.yRel, lead_data.vRel
        idx = self._get_path_length_idx(path_x_array, d_rel)

        # Get z-coordinate from path at the lead vehicle position
        z = self._path.raw_points[idx, 2] if idx < len(self._path.raw_points) else 0.0
        point = self._map_to_screen(d_rel, -y_rel, z + self._path_offset_z)
        if point:
          self._lead_vehicles[i] = self._update_lead_vehicle(d_rel, v_rel, lead_data.vLead, point, self._rect,
                                                            bool(getattr(lead_data, "radar", False)), v_rel)

  def _update_model(self, lead, path_x_array):
    """Update model visualization data based on model message"""
    max_distance = np.clip(path_x_array[-1], MIN_DRAW_DISTANCE, MAX_DRAW_DISTANCE)
    max_idx = self._get_path_length_idx(self._lane_lines[0].raw_points[:, 0], max_distance)

    # Update lane lines using raw points
    for i, lane_line in enumerate(self._lane_lines):
      lane_line.projected_points = self._map_line_to_polygon(
        lane_line.raw_points, 0.025 * self._lane_line_probs[i], 0.0, max_idx
      )

    # Update road edges using raw points
    for road_edge in self._road_edges:
      road_edge.projected_points = self._map_line_to_polygon(road_edge.raw_points, 0.025, 0.0, max_idx)

    # Update path using raw points
    if lead and lead.status:
      lead_d = lead.dRel * 2.0
      max_distance = np.clip(lead_d - min(lead_d * 0.35, 10.0), 0.0, max_distance)

    max_idx = self._get_path_length_idx(path_x_array, max_distance)
    self._path.projected_points = self._map_line_to_polygon(
      self._path.raw_points, 0.9, self._path_offset_z, max_idx, allow_invert=False
    )

    self._update_experimental_gradient(self._rect.height)

  def _update_experimental_gradient(self, height):
    """Pre-calculate experimental mode gradient colors"""
    if not self._experimental_mode:
      return

    max_len = min(len(self._path.projected_points) // 2, len(self._acceleration_x))

    segment_colors = []
    gradient_stops = []

    i = 0
    while i < max_len:
      track_idx = max_len - i - 1  # flip idx to start from bottom right
      track_y = self._path.projected_points[track_idx][1]
      if track_y < 0 or track_y > height:
        i += 1
        continue

      # Calculate color based on acceleration
      lin_grad_point = (height - track_y) / height

      # speed up: 120, slow down: 0
      path_hue = max(min(60 + self._acceleration_x[i] * 35, 120), 0)
      path_hue = int(path_hue * 100 + 0.5) / 100

      saturation = min(abs(self._acceleration_x[i] * 1.5), 1)
      lightness = self._map_val(saturation, 0.0, 1.0, 0.95, 0.62)
      alpha = self._map_val(lin_grad_point, 0.75 / 2.0, 0.75, 0.4, 0.0)

      # Use HSL to RGB conversion
      color = self._hsla_to_color(path_hue / 360.0, saturation, lightness, alpha)

      gradient_stops.append(lin_grad_point)
      segment_colors.append(color)

      # Skip a point, unless next is last
      i += 1 + (1 if (i + 2) < max_len else 0)

    # Store the gradient in the path object
    self._exp_gradient['colors'] = segment_colors
    self._exp_gradient['stops'] = gradient_stops

  def _update_lead_vehicle(self, d_rel, v_rel, v_lead, point, rect, is_radar: bool = False, v_rel_mps: float = 0.0):
    speed_buff, lead_buff = 10.0, 40.0

    # Calculate fill alpha
    fill_alpha = 0
    if d_rel < lead_buff:
      fill_alpha = 255 * (1.0 - (d_rel / lead_buff))
      if v_rel < 0:
        fill_alpha += 255 * (-1 * (v_rel / speed_buff))
      fill_alpha = min(fill_alpha, 255)

    # Calculate size and position (FordPrefRadarOverlaySize: 0=small, 1=default, 2=large)
    size_scale = (0.8, 1.0, 1.25)[max(0, min(2, self._radar_overlay_size))]
    sz = np.clip((25 * 30) / (d_rel / 3 + 30), 15.0, 30.0) * 2.35 * size_scale
    x = np.clip(point[0], 0.0, rect.width - sz / 2)
    y = min(point[1], rect.height - sz * 0.6)

    g_xo = sz / 5
    g_yo = sz / 10

    glow = [(x + (sz * 1.35) + g_xo, y + sz + g_yo), (x, y - g_yo), (x - (sz * 1.35) - g_xo, y + sz + g_yo)]
    chevron = [(x + (sz * 1.25), y + sz), (x, y), (x - (sz * 1.25), y + sz)]

    return LeadVehicle(glow=glow, chevron=chevron, fill_alpha=int(fill_alpha),
                       d_rel=float(d_rel), v_lead=float(v_lead), v_rel=float(v_rel_mps), is_radar=is_radar)

  def _draw_lane_lines(self):
    """Draw lane lines and road edges"""
    # BPFS:BlindspotRedLane 盲区有车时对应侧车道线与路沿高亮红色（参考原版 UI）
    _bs_sm = ui_state.sm
    _bs_left = bool(_bs_sm.valid['carState'] and _bs_sm['carState'].leftBlindspot)
    _bs_right = bool(_bs_sm.valid['carState'] and _bs_sm['carState'].rightBlindspot)
    _bs_pulse = 0.85 + 0.15 * (0.5 + 0.5 * math.sin(time.monotonic() * 8.0))
    theme_lane = self._theme_colors.get("LaneLines")
    theme_edge = self._theme_colors.get("RoadEdges")
    lane_rgb = (theme_lane.r, theme_lane.g, theme_lane.b) if theme_lane is not None else (255, 255, 255)
    edge_rgb = (theme_edge.r, theme_edge.g, theme_edge.b) if theme_edge is not None else (255, 0, 0)
    for i, lane_line in enumerate(self._lane_lines):
      if lane_line.projected_points.size == 0:
        continue

      alpha = np.clip(self._lane_line_probs[i], 0.0, 0.7)
      if (i < 2 and _bs_left) or (i >= 2 and _bs_right):  # BPFS:BlindspotRedLane
        color = rl.Color(255, 40, 40, int(min(1.0, max(alpha, 0.80 * _bs_pulse)) * 255))
      else:
        color = rl.Color(*lane_rgb, int(alpha * 255))
      draw_polygon(self._rect, lane_line.projected_points, color)

    for i, road_edge in enumerate(self._road_edges):
      if road_edge.projected_points.size == 0:
        continue

      alpha = np.clip(1.0 - self._road_edge_stds[i], 0.0, 1.0)
      if (i == 0 and _bs_left) or (i == 1 and _bs_right):  # BPFS:BlindspotRedLane
        alpha = max(alpha, 0.90 * _bs_pulse)
        rgb = (255, 0, 0)
      else:
        rgb = edge_rgb
      color = rl.Color(*rgb, int(alpha * 255))
      draw_polygon(self._rect, road_edge.projected_points, color)

  def _refresh_custom_path_color(self):
    """Refresh the 7.1 custom path color at 1 Hz, avoiding per-frame Params reads."""
    if self._path_color_frame > 0:
      self._path_color_frame -= 1
      return
    self._path_color_frame = DEFAULT_FPS
    value = self._params.get(MODEL_PATH_COLOR_PARAM)
    if value == self._custom_path_color_value:
      return
    self._custom_path_color_value = value
    gradient = model_path_gradient(value)
    self._custom_path_gradient = gradient.as_dict() if gradient is not None else None

  def _draw_path(self, sm):
    """Draw path with dynamic coloring based on mode and throttle state."""
    if not self._path.projected_points.size:
      return

    self._refresh_custom_path_color()
    if self._custom_path_gradient is not None:
      if normalize_model_path_color(self._custom_path_color_value) == RAINBOW_VALUE:
        # Animate the hue cycle along the path while Rainbow is selected.
        gradient = rainbow_gradient((time.monotonic() * 0.35) % 1.0).as_dict()
        draw_polygon(self._rect, self._path.projected_points, gradient=gradient)
      else:
        draw_polygon(self._rect, self._path.projected_points, gradient=self._custom_path_gradient)
      return

    # Theme pack path gradient applies only when CustomModelPathColor is Stock.
    if self._theme_gradient is not None:
      draw_polygon(self._rect, self._path.projected_points, gradient=self._theme_gradient)
      return

    if self._experimental_mode:
      # Draw with acceleration coloring
      if len(self._exp_gradient['colors']) > 2:
        draw_polygon(self._rect, self._path.projected_points, gradient=self._exp_gradient)
      else:
        draw_polygon(self._rect, self._path.projected_points, rl.Color(255, 255, 255, 30))
    else:
      # Draw with throttle/no throttle gradient
      allow_throttle = sm['longitudinalPlan'].allowThrottle or not self._longitudinal_control

      # Start transition if throttle state changes
      if allow_throttle != self._prev_allow_throttle:
        self._prev_allow_throttle = allow_throttle
        self._blend_factor = max(1.0 - self._blend_factor, 0.0)

      # Update blend factor
      if self._blend_factor < 1.0:
        self._blend_factor = min(self._blend_factor + PATH_BLEND_INCREMENT, 1.0)

      begin_colors = NO_THROTTLE_COLORS if allow_throttle else THROTTLE_COLORS
      end_colors = THROTTLE_COLORS if allow_throttle else NO_THROTTLE_COLORS

      # Blend colors based on transition
      blended_colors = self._blend_colors(begin_colors, end_colors, self._blend_factor)
      gradient = {
        'start': (0.0, 1.0),  # Bottom of path
        'end': (0.0, 0.0),  # Top of path
        'colors': blended_colors,
        'stops': [0.0, 0.5, 1.0],
      }
      draw_polygon(self._rect, self._path.projected_points, gradient=gradient)

  def _draw_lead_indicator(self, sm):
    # Draw lead vehicles if available. BluePilot "Show Radar Lead Vehicle Overlay":
    # blue = radar-fused lead, yellow = vision-only lead (off: stock yellow/red chevron).
    for lead in self._lead_vehicles:
      if not lead.glow or not lead.chevron:
        continue

      theme_marker = self._theme_colors.get("LeadMarker")
      marker_rgb = (theme_marker.r, theme_marker.g, theme_marker.b) if theme_marker is not None else (218, 202, 37)
      if self._radar_lead_overlay:
        glow_color = rl.Color(45, 140, 255, 255) if lead.is_radar else rl.Color(*marker_rgb, 255)
        chevron_color = rl.Color(45, 140, 255, lead.fill_alpha) if lead.is_radar else rl.Color(*marker_rgb, lead.fill_alpha)
      else:
        glow_color = rl.Color(*marker_rgb, 255)
        chevron_color = rl.Color(201, 34, 49, lead.fill_alpha)
      rl.draw_triangle_fan(lead.glow, len(lead.glow), glow_color)
      rl.draw_triangle_fan(lead.chevron, len(lead.chevron), chevron_color)
      # New HUD renders its own right-side lead card; avoid duplicate metrics overlay.
      if self._chevron_info > 0 and lead.d_rel > 0.0 and not use_new_hud():
        self._draw_lead_metrics(lead, sm)

  def _refresh_features(self):
    if self._feature_frame > 0:
      self._feature_frame -= 1
      return
    self._feature_frame = DEFAULT_FPS
    try:
      self._blind_spot_enabled = self._params.get_bool("BlindSpot")
    except Exception:
      self._blind_spot_enabled = False
    try:
      self._radar_lead_overlay = self._params.get_bool("FordPrefShowRadarLeadOverlay")
    except Exception:
      self._radar_lead_overlay = True
    try:
      self._radar_overlay_size = max(0, min(2, int(self._params.get("FordPrefRadarOverlaySize", encoding="utf-8") or 1)))
    except Exception:
      self._radar_overlay_size = 1
    try:
      value = self._params.get("ChevronInfo", encoding="utf-8")
      self._chevron_info = max(0, min(4, int(value or 0)))
    except Exception:
      self._chevron_info = 0
    self._refresh_theme()

  def _refresh_theme(self):
    """Refresh the active theme-pack colours at 1 Hz (never per frame)."""
    try:
      pack = get_active_pack()
      if pack is None:
        self._theme_colors = {}
        self._theme_gradient = None
        return
      colors = pack.rl_colors()
      self._theme_colors = colors
      path = colors.get("Path")
      if path is None:
        self._theme_gradient = None
        return
      edge = colors.get("PathEdge", path)
      self._theme_gradient = {
        "start": (0.0, 1.0),
        "end": (0.0, 0.0),
        "colors": [
          rl.Color(edge.r, edge.g, edge.b, 190),
          rl.Color(path.r, path.g, path.b, 150),
          rl.Color(path.r, path.g, path.b, 30),
        ],
        "stops": [0.0, 0.5, 1.0],
      }
    except Exception:
      self._theme_colors = {}
      self._theme_gradient = None

  def _draw_lead_metrics(self, lead: LeadVehicle, sm):
    """Draw distance / speed / time-gap metrics below the lead chevron."""
    metric = ui_state.is_metric
    d = max(0.0, lead.d_rel)
    v_lead = max(0.0, lead.v_lead)

    if metric:
      dist_text = f"{d:.0f} m" if d < 1000.0 else f"{d / 1000.0:.1f} km"
      speed_text = f"{round(v_lead * 3.6)} km/h"
    else:
      d_ft = d * 3.28084
      dist_text = f"{d_ft:.0f} ft" if d_ft < 5280.0 else f"{d_ft / 5280.0:.1f} mi"
      speed_text = f"{round(v_lead * 2.23694)} mph"

    v_ego = 0.0
    try:
      if sm.valid['carState']:
        v_ego = float(sm['carState'].vEgo)
    except Exception:
      v_ego = 0.0
    gap = d / max(v_ego, 1.0)
    time_text = f"{gap:.1f} s"

    mode = self._chevron_info
    rel = max(-999.0, min(999.0, lead.v_rel)) * (3.6 if metric else 2.23694)
    rel_text = f"{rel:+.0f} km/h" if metric else f"{rel:+.0f} mph"
    if mode == 1:
      text = dist_text
    elif mode == 2:
      text = speed_text
    elif mode == 3:
      text = time_text
    else:
      text = f"{dist_text}  {speed_text}  {rel_text}  {time_text}"

    # Close / fast-closing lead highlights the metric pill in warning colours.
    close = d < 12.0 or lead.v_rel < -3.0

    # chevron[1] is the top vertex (centre x, top y); chevron[0] is bottom-right.
    cx = lead.chevron[1][0]
    bottom_y = lead.chevron[0][1]
    # Match the classic HUD +69% scale so the metrics pill is readable on c3.
    font_size = 51
    size = measure_text_cached(self._font_medium, text, font_size)
    pad_x, pad_y = 22, 10
    x = cx - size.x / 2
    y = bottom_y + 10
    bg = rl.Rectangle(x - pad_x, y - pad_y, size.x + pad_x * 2, size.y + pad_y * 2)
    bg_color = rl.Color(120, 20, 20, 185) if close else rl.Color(0, 0, 0, 150)
    rl.draw_rectangle_rounded(bg, 0.35, 12, bg_color)
    if close:
      rl.draw_rectangle_rounded_lines_ex(bg, 0.35, 12, 2, rl.Color(255, 90, 90, 220))
    rl.draw_text_ex(self._font_medium, text, rl.Vector2(x, y), font_size, 0, rl.Color(255, 255, 255, 235))

  def _draw_blind_spot_warnings(self):
    """Draw pulsing red warning badges on the side with a detected vehicle."""
    # BPOPT:BlindspotFastPath 无盲区/关闭时直接返回，跳过每帧盲区提示绘制
    if not getattr(self, '_blind_spot_enabled', True):
      return
    try:
      _bs_cs = ui_state.sm['carState']
      if not (getattr(_bs_cs, 'leftBlindspot', False) or getattr(_bs_cs, 'rightBlindspot', False)):
        return
    except Exception:
      pass
    rect = self._rect
    pulse = 0.5 + 0.5 * np.sin(time.monotonic() * 6.0)
    alpha = int(120 + 90 * pulse)
    w = max(90.0, rect.width * 0.075)
    h = max(140.0, rect.height * 0.20)
    y = rect.y + rect.height * 0.50

    def draw_badge(x: float, side: int):
      badge = rl.Rectangle(x, y, w, h)
      rl.draw_rectangle_rounded(badge, 0.22, 16, rl.Color(214, 48, 49, alpha))
      rl.draw_rectangle_rounded_lines_ex(badge, 0.22, 16, 4, rl.Color(255, 255, 255, 220))
      # SP MICI-style warning triangle with an exclamation mark.
      cx = x + w / 2.0
      cy = y + h * 0.5
      tri = max(w * 0.64, 56.0)
      th = tri * 0.86
      rl.draw_triangle(
        rl.Vector2(cx, cy - th * 0.58),
        rl.Vector2(cx + tri * 0.5, cy + th * 0.45),
        rl.Vector2(cx - tri * 0.5, cy + th * 0.45),
        rl.Color(255, 255, 255, 245),
      )
      mark = "!"
      font_size = max(24, int(th * 0.62))
      size = measure_text_cached(self._font_bold, mark, font_size)
      rl.draw_text_ex(self._font_bold, mark, rl.Vector2(cx - size.x / 2, cy - th * 0.12),
                      font_size, 0, rl.Color(200, 30, 40, 255))
      # Side sweep hint (toward the vehicle's flank).
      ax = x + (w - 14 if side < 0 else 14)
      for k in range(2):
        off = 10 + k * 12
        rl.draw_line_ex(rl.Vector2(ax - side * off, y + h * 0.16),
                        rl.Vector2(ax, y + h * 0.28), 4, rl.Color(255, 255, 255, 200))
        rl.draw_line_ex(rl.Vector2(ax, y + h * 0.28),
                        rl.Vector2(ax - side * off, y + h * 0.40), 4, rl.Color(255, 255, 255, 200))

    if self._left_blindspot:
      draw_badge(rect.x + 36, -1)
    if self._right_blindspot:
      draw_badge(rect.x + rect.width - 36 - w, 1)

  @staticmethod
  def _get_path_length_idx(pos_x_array: np.ndarray, path_height: float) -> int:
    """Get the index corresponding to the given path height"""
    if len(pos_x_array) == 0:
      return 0
    indices = np.where(pos_x_array <= path_height)[0]
    return indices[-1] if indices.size > 0 else 0

  def _map_to_screen(self, in_x, in_y, in_z):
    """Project a point in car space to screen space"""
    input_pt = np.array([in_x, in_y, in_z])
    pt = self._car_space_transform @ input_pt

    if abs(pt[2]) < 1e-6:
      return None

    x, y = pt[0] / pt[2], pt[1] / pt[2]

    clip = self._clip_region
    if not (clip.x <= x <= clip.x + clip.width and clip.y <= y <= clip.y + clip.height):
      return None

    return (x, y)

  def _map_line_to_polygon(self, line: np.ndarray, y_off: float, z_off: float, max_idx: int, allow_invert: bool = True) -> np.ndarray:
    """Convert 3D line to 2D polygon for rendering."""
    if line.shape[0] == 0:
      return np.empty((0, 2), dtype=np.float32)

    # Slice points and filter non-negative x-coordinates
    points = line[:max_idx + 1]
    points = points[points[:, 0] >= 0]
    if points.shape[0] == 0:
      return np.empty((0, 2), dtype=np.float32)

    N = points.shape[0]
    # Generate left and right 3D points in one array using broadcasting
    # BP71OPT:ModelPrealloc 复用偏移数组
    if not hasattr(self, '_poly_offsets'):
      self._poly_offsets = np.empty((2, 3), dtype=np.float32)
    self._poly_offsets[0] = (0, -y_off, z_off)
    self._poly_offsets[1] = (0, y_off, z_off)
    offsets = self._poly_offsets
    points_3d = points[None, :, :] + offsets[:, None, :]  # Shape: 2xNx3
    points_3d = points_3d.reshape(2 * N, 3)  # Shape: (2*N)x3

    # Transform all points to projected space in one operation
    proj = self._car_space_transform @ points_3d.T  # Shape: 3x(2*N)
    proj = proj.reshape(3, 2, N)
    left_proj = proj[:, 0, :]
    right_proj = proj[:, 1, :]

    # Filter points where z is sufficiently large
    valid_proj = (np.abs(left_proj[2]) >= 1e-6) & (np.abs(right_proj[2]) >= 1e-6)
    if not np.any(valid_proj):
      return np.empty((0, 2), dtype=np.float32)

    # Compute screen coordinates
    left_screen = left_proj[:2, valid_proj] / left_proj[2, valid_proj][None, :]
    right_screen = right_proj[:2, valid_proj] / right_proj[2, valid_proj][None, :]

    # Define clip region bounds
    clip = self._clip_region
    x_min, x_max = clip.x, clip.x + clip.width
    y_min, y_max = clip.y, clip.y + clip.height

    # Filter points within clip region
    left_in_clip = (
      (left_screen[0] >= x_min) & (left_screen[0] <= x_max) &
      (left_screen[1] >= y_min) & (left_screen[1] <= y_max)
    )
    right_in_clip = (
      (right_screen[0] >= x_min) & (right_screen[0] <= x_max) &
      (right_screen[1] >= y_min) & (right_screen[1] <= y_max)
    )
    both_in_clip = left_in_clip & right_in_clip

    if not np.any(both_in_clip):
      return np.empty((0, 2), dtype=np.float32)

    # Select valid and clipped points
    left_screen = left_screen[:, both_in_clip]
    right_screen = right_screen[:, both_in_clip]

    # Handle Y-coordinate inversion on hills
    if not allow_invert and left_screen.shape[1] > 1:
      y = left_screen[1, :]  # y-coordinates
      keep = y == np.minimum.accumulate(y)
      if not np.any(keep):
        return np.empty((0, 2), dtype=np.float32)
      left_screen = left_screen[:, keep]
      right_screen = right_screen[:, keep]

    return np.vstack((left_screen.T, right_screen[:, ::-1].T)).astype(np.float32)

  @staticmethod
  def _map_val(x, x0, x1, y0, y1):
    x = np.clip(x, x0, x1)
    ra = x1 - x0
    rb = y1 - y0
    return (x - x0) * rb / ra + y0 if ra != 0 else y0

  @staticmethod
  def _hsla_to_color(h, s, l, a):
    rgb = colorsys.hls_to_rgb(h, l, s)
    return rl.Color(
      int(rgb[0] * 255),
      int(rgb[1] * 255),
      int(rgb[2] * 255),
      int(a * 255)
    )

  @staticmethod
  def _blend_colors(begin_colors, end_colors, t):
    if t >= 1.0:
      return end_colors
    if t <= 0.0:
      return begin_colors

    inv_t = 1.0 - t
    return [rl.Color(
      int(inv_t * start.r + t * end.r),
      int(inv_t * start.g + t * end.g),
      int(inv_t * start.b + t * end.b),
      int(inv_t * start.a + t * end.a)
    ) for start, end in zip(begin_colors, end_colors, strict=True)]
