import platform
from dataclasses import dataclass, field
import pyray as rl
import numpy as np
from typing import Any, Optional, cast
from openpilot.system.ui.lib.application import gui_app

MAX_GRADIENT_COLORS = 20  # includes stops as well

VERSION = """
#version 300 es
precision highp float;
"""
if platform.system() == "Darwin":
  VERSION = """
    #version 330 core
  """
GL_VERSION = VERSION


# BluePilot: compatibility shim for 7.1 UI modules migrated onto bp-4.0's shader base.
@dataclass
class Gradient:
  """7.1-compatible gradient descriptor; draw_polygon also consumes dict via as_dict()."""
  start: tuple[float, float]
  end: tuple[float, float]
  colors: list[Any] = field(default_factory=list)
  stops: list[float] = field(default_factory=list)

  def __post_init__(self):
    if len(self.colors) > MAX_GRADIENT_COLORS:
      self.colors = self.colors[:MAX_GRADIENT_COLORS]
    if len(self.stops) > MAX_GRADIENT_COLORS:
      self.stops = self.stops[:MAX_GRADIENT_COLORS]
    if not len(self.stops):
      color_count = min(len(self.colors), MAX_GRADIENT_COLORS)
      self.stops = [i / max(1, color_count - 1) for i in range(color_count)]

  def as_dict(self) -> dict:
    return {
      'start': self.start,
      'end': self.end,
      'colors': self.colors[:MAX_GRADIENT_COLORS],
      'stops': self.stops[:MAX_GRADIENT_COLORS],
    }


# BP71OPT:TriangleStripShader
# The old bp-4.0 shader drew a bounding-box quad and ran isPointInsidePolygon()
# plus distanceToEdge() (up to 100 points each) *per fragment* on Adreno 630.
# bp7.1 only rasterizes the ribbon's actual triangle strip, so the fragment
# shader is O(1) and GPU fill rate drops by one to two orders of magnitude.
FRAGMENT_SHADER = GL_VERSION + """
in vec2 fragTexCoord;
out vec4 finalColor;

uniform vec4 fillColor;

// Gradient line defined in *screen pixels*
uniform int useGradient;
uniform vec2 gradientStart;
uniform vec2 gradientEnd;
uniform vec4 gradientColors[20];
uniform float gradientStops[20];
uniform int gradientColorCount;

vec4 getGradientColor(vec2 p) {
  vec2 d = gradientStart - gradientEnd;
  float len2 = max(dot(d, d), 1e-6);
  float t = clamp(dot(p - gradientEnd, d) / len2, 0.0, 1.0);

  float t0 = gradientStops[0];
  float tn = gradientStops[gradientColorCount - 1];
  if (t <= t0) return gradientColors[0];
  if (t >= tn) return gradientColors[gradientColorCount - 1];

  for (int i = 0; i < gradientColorCount - 1; i++) {
    float a = gradientStops[i];
    float b = gradientStops[i + 1];
    if (t >= a && t <= b) {
      float k = (t - a) / max(b - a, 1e-6);
      return mix(gradientColors[i], gradientColors[i + 1], k);
    }
  }

  return gradientColors[gradientColorCount - 1];
}

void main() {
  finalColor = useGradient == 1 ? getGradientColor(gl_FragCoord.xy) : fillColor;
}
"""

VERTEX_SHADER = GL_VERSION + """
in vec3 vertexPosition;
in vec2 vertexTexCoord;
out vec2 fragTexCoord;
uniform mat4 mvp;

void main() {
  fragTexCoord = vertexTexCoord;
  gl_Position = mvp * vec4(vertexPosition, 1.0);
}
"""

UNIFORM_INT = rl.ShaderUniformDataType.SHADER_UNIFORM_INT
UNIFORM_FLOAT = rl.ShaderUniformDataType.SHADER_UNIFORM_FLOAT
UNIFORM_VEC2 = rl.ShaderUniformDataType.SHADER_UNIFORM_VEC2
UNIFORM_VEC4 = rl.ShaderUniformDataType.SHADER_UNIFORM_VEC4


class ShaderState:
  _instance: Any = None

  @classmethod
  def get_instance(cls):
    if cls._instance is None:
      cls._instance = cls()
    return cls._instance

  def __init__(self):
    if ShaderState._instance is not None:
      raise Exception("This class is a singleton. Use get_instance() instead.")

    self.initialized = False
    self.shader = None

    # Shader uniform locations
    self.locations = {
      'fillColor': None,
      'useGradient': None,
      'gradientStart': None,
      'gradientEnd': None,
      'gradientColors': None,
      'gradientStops': None,
      'gradientColorCount': None,
      'mvp': None,
    }

    # Pre-allocated FFI objects
    self.fill_color_ptr = rl.ffi.new("float[]", [0.0, 0.0, 0.0, 0.0])
    self.use_gradient_ptr = rl.ffi.new("int[]", [0])
    self.color_count_ptr = rl.ffi.new("int[]", [0])
    self.gradient_colors_ptr = rl.ffi.new("float[]", MAX_GRADIENT_COLORS * 4)
    self.gradient_stops_ptr = rl.ffi.new("float[]", MAX_GRADIENT_COLORS)

    # Pre-allocated triangle-strip vertex buffer (avoids per-frame FFI alloc)
    self._strip_capacity = 0
    self._strip_buf = None
    self._strip_ffi = None

  def initialize(self):
    if self.initialized:
      return

    self.shader = rl.load_shader_from_memory(VERTEX_SHADER, FRAGMENT_SHADER)

    # Cache all uniform locations
    for uniform in self.locations.keys():
      self.locations[uniform] = rl.get_shader_location(self.shader, uniform)

    # Orthographic MVP (origin top-left, vertex positions in screen pixels)
    proj = rl.matrix_ortho(0, gui_app.width, gui_app.height, 0, -1, 1)
    rl.set_shader_value_matrix(self.shader, self.locations['mvp'], proj)

    self.initialized = True

  def cleanup(self):
    if not self.initialized:
      return
    if self.shader:
      rl.unload_shader(self.shader)
      self.shader = None

    self.initialized = False


def _configure_shader_color(state: ShaderState, color: Optional[rl.Color],  # noqa: UP045
                            gradient: Any, origin_rect: rl.Rectangle):
  if gradient is not None and not isinstance(gradient, dict):
    gradient = gradient.as_dict()  # Accept 7.1 Gradient dataclass
  use_gradient = 1 if gradient else 0
  state.use_gradient_ptr[0] = use_gradient
  rl.set_shader_value(state.shader, state.locations['useGradient'], state.use_gradient_ptr, UNIFORM_INT)

  if use_gradient:
    colors = gradient['colors']
    color_count = min(len(colors), MAX_GRADIENT_COLORS)
    state.color_count_ptr[0] = color_count
    for i, c in enumerate(colors[:color_count]):
      base_idx = i * 4
      state.gradient_colors_ptr[base_idx:base_idx + 4] = [c.r / 255.0, c.g / 255.0, c.b / 255.0, c.a / 255.0]
    rl.set_shader_value_v(state.shader, state.locations['gradientColors'], state.gradient_colors_ptr, UNIFORM_VEC4, color_count)

    stops = gradient.get('stops') or [i / max(1, color_count - 1) for i in range(color_count)]
    stops = np.clip(stops[:color_count], 0.0, 1.0)
    state.gradient_stops_ptr[0:color_count] = stops
    rl.set_shader_value_v(state.shader, state.locations['gradientStops'], state.gradient_stops_ptr, UNIFORM_FLOAT, color_count)
    rl.set_shader_value(state.shader, state.locations['gradientColorCount'], state.color_count_ptr, UNIFORM_INT)

    # Map normalized start/end to screen pixels (matches gl_FragCoord.xy)
    start = rl.Vector2(origin_rect.x + gradient['start'][0] * origin_rect.width,
                       origin_rect.y + gradient['start'][1] * origin_rect.height)
    end = rl.Vector2(origin_rect.x + gradient['end'][0] * origin_rect.width,
                     origin_rect.y + gradient['end'][1] * origin_rect.height)
    rl.set_shader_value(state.shader, state.locations['gradientStart'], start, UNIFORM_VEC2)
    rl.set_shader_value(state.shader, state.locations['gradientEnd'], end, UNIFORM_VEC2)
  else:
    color = color or rl.WHITE
    state.fill_color_ptr[0:4] = [color.r / 255.0, color.g / 255.0, color.b / 255.0, color.a / 255.0]
    rl.set_shader_value(state.shader, state.locations['fillColor'], state.fill_color_ptr, UNIFORM_VEC4)


def triangulate(pts: np.ndarray) -> list[tuple[float, float]]:
  """Only supports simple polygons with two chains (ribbon)."""
  if len(pts) % 2 != 0:
    pts = pts[:-1]

  tri_strip = []
  for i in range(len(pts) // 2):
    tri_strip.append(pts[i])
    tri_strip.append(pts[-i - 1])

  return cast(list, np.array(tri_strip, dtype=np.float32).tolist())


def draw_polygon(origin_rect: rl.Rectangle, points: np.ndarray, color=None, gradient=None):
  """
  Draw a ribbon polygon (two chains) with a triangle strip and gradient.
  - Input must be [L0..Lk-1, Rk-1..R0], even count, no crossings/holes.
  - Compatible with bp-4.0 callers passing dict gradients or Gradient dataclass.
  """
  if len(points) < 3:
    return

  state = ShaderState.get_instance()
  if not state.initialized:
    state.initialize()

  pts = np.ascontiguousarray(points, dtype=np.float32)
  if pts.ndim != 2 or pts.shape[1] != 2:
    return

  _configure_shader_color(state, color, gradient, origin_rect)

  tri_strip = triangulate(pts)
  n = len(tri_strip)
  if n < 3:
    return

  # Reuse a single cffi Vector2 array sized for the largest strip seen so far
  if n > state._strip_capacity:
    state._strip_capacity = n
    state._strip_buf = rl.ffi.new(f"Vector2[{n}]")
    state._strip_ffi = rl.ffi.cast("Vector2 *", state._strip_buf)
  for i in range(n):
    state._strip_buf[i].x, state._strip_buf[i].y = tri_strip[i]

  rl.begin_shader_mode(state.shader)
  rl.draw_triangle_strip(state._strip_ffi, n, rl.WHITE)
  rl.end_shader_mode()


def cleanup_shader_resources():
  state = ShaderState.get_instance()
  state.cleanup()
