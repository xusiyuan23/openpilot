import atexit
import cffi
import platform
import os
import time
import pyray as rl
import threading
from collections.abc import Callable
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from enum import IntEnum
from typing import NamedTuple
from importlib.resources import as_file, files
from openpilot.common.swaglog import cloudlog
from openpilot.system.hardware import HARDWARE, PC
from openpilot.common.realtime import Ratekeeper
from openpilot.system.ui.lib import text_render

text_render.install()

# The camera streams update at 20 Hz, so rendering faster than that only draws
# duplicate frames and burns CPU/GPU. On device cap the target at 20 FPS (was
# 30) so the UI leaves more headroom for modeld on comma 3. PC preview keeps 60.
DEFAULT_FPS = int(os.getenv("FPS", "60" if PC else "20"))
# Off-road screens are mostly static; once there has been no touch for a
# moment, only redraw a few times per second (touch still wakes the loop within
# one short sleep slice, so input latency stays low).
IDLE_FPS = int(os.getenv("IDLE_FPS", "2"))
IDLE_AFTER = float(os.getenv("IDLE_AFTER", "1.0"))
FPS_LOG_INTERVAL = 5  # Seconds between logging FPS drops
FPS_DROP_THRESHOLD = 0.9  # FPS drop threshold for triggering a warning
FPS_CRITICAL_THRESHOLD = 0.5  # Critical threshold for triggering strict actions
MOUSE_THREAD_RATE = 50  # 50Hz touch sampling is enough for a 20 FPS UI and cuts wakeups
# Smaller CJK glyph atlas reduces startup CPU/VRAM cost on comma 3.
# 64pt keeps glyphs crisp with the 1.456 text scale while still fitting the
# 4096x2048 atlas (80pt would double VRAM to 4096x4096).
CJK_ATLAS_SIZE = int(os.getenv("CJK_ATLAS_SIZE", "64"))
CLICK_MAX_DRIFT = 24  # px between press and release for a tap to count as a click

GL_VERSION = """
#version 300 es
precision highp float;
"""
if platform.system() == "Darwin":
  GL_VERSION = """
    #version 330 core
  """

ENABLE_VSYNC = os.getenv("ENABLE_VSYNC", "0") == "1"
SHOW_FPS = os.getenv("SHOW_FPS") == "1"
SHOW_TOUCHES = os.getenv("SHOW_TOUCHES") == "1"
STRICT_MODE = os.getenv("STRICT_MODE") == "1"
DEBUG_IDLE = os.getenv("BP_UI_DEBUG_IDLE", "0") == "1"
SCALE = float(os.getenv("SCALE", "1.0"))
_PROCESS_T0 = time.monotonic()

DEFAULT_TEXT_SIZE = 60
DEFAULT_TEXT_COLOR = rl.WHITE

ASSETS_DIR = files("openpilot.selfdrive").joinpath("assets")
FONT_DIR = ASSETS_DIR.joinpath("fonts")


class FontWeight(IntEnum):
  THIN = 0
  EXTRA_LIGHT = 1
  LIGHT = 2
  NORMAL = 3
  MEDIUM = 4
  SEMI_BOLD = 5
  BOLD = 6
  EXTRA_BOLD = 7
  BLACK = 8


@dataclass
class ModalOverlay:
  overlay: object = None
  callback: Callable | None = None


class MousePos(NamedTuple):
  x: float
  y: float


class MouseEvent(NamedTuple):
  pos: MousePos
  left_pressed: bool
  left_released: bool
  left_down: bool
  t: float


class MouseState:
  def __init__(self):
    self._events: deque[MouseEvent] = deque(maxlen=MOUSE_THREAD_RATE)  # bound event list
    self._prev_mouse_event: MouseEvent | None = None
    self._was_down = False

    self._rk = Ratekeeper(MOUSE_THREAD_RATE)
    self._lock = threading.Lock()
    self._exit_event = threading.Event()
    self._thread = None

  def get_events(self) -> list[MouseEvent]:
    with self._lock:
      events = list(self._events)
      self._events.clear()
    return events

  def has_pending(self) -> bool:
    """True if touch events arrived since the last frame (used to wake idle UI)."""
    return bool(self._events)

  def start(self):
    self._exit_event.clear()
    if self._thread is None or not self._thread.is_alive():
      self._thread = threading.Thread(target=self._run_thread, daemon=True)
      self._thread.start()

  def stop(self):
    self._exit_event.set()
    if self._thread is not None and self._thread.is_alive():
      self._thread.join()

  def _run_thread(self):
    while not self._exit_event.is_set():
      rl.poll_input_events()
      self._handle_mouse_event()
      self._rk.keep_time()

  def _handle_mouse_event(self):
    mouse_pos = rl.get_mouse_position()
    # Derive press/release edges ourselves instead of using raylib's
    # is_mouse_button_pressed/released flags: those are reset by every
    # PollInputEvents call, and both the input thread and the render thread
    # (EndDrawing) poll raylib, which used to swallow taps at low frame rates.
    down = rl.is_mouse_button_down(rl.MouseButton.MOUSE_BUTTON_LEFT)
    pressed = down and not self._was_down
    released = self._was_down and not down
    self._was_down = down
    ev = MouseEvent(
      MousePos(mouse_pos.x, mouse_pos.y),
      pressed,
      released,
      down,
      time.monotonic(),
    )
    # Only add changes
    if self._prev_mouse_event is None or ev[:-1] != self._prev_mouse_event[:-1] or pressed or released:
      with self._lock:
        self._events.append(ev)
      self._prev_mouse_event = ev


class GuiApplication:
  def __init__(self, width: int, height: int):
    self._fonts: dict[FontWeight, rl.Font] = {}
    self._width = width
    self._height = height
    self._scale = SCALE
    self._scaled_width = int(self._width * self._scale)
    self._scaled_height = int(self._height * self._scale)
    self._render_texture: rl.RenderTexture | None = None
    self._textures: dict[str, rl.Texture] = {}
    self._target_fps: int = DEFAULT_FPS
    self._last_fps_log_time: float = time.monotonic()
    self._window_close_requested = False
    self._trace_log_callback = None
    self._modal_overlay = ModalOverlay()
    # BP71OPT:MainTopOnly when set, only the top widget is rendered (skips home/sidebar)
    self._top_widget = None
    # BP71OPT:UIAwakeHook set False by Device._set_awake when the display sleeps
    self._should_render = True

    self._mouse = MouseState()
    self._mouse_events: list[MouseEvent] = []
    # Tap/click tracking shared by every widget (event-driven, frame scoped).
    self._press_pos: MousePos | None = None
    self._click_pos: MousePos | None = None
    self._click_suppressed = False

    # Idle frame throttling (off-road only, enabled via set_idle_callback)
    self._idle_callback: Callable[[], bool] | None = None
    self._use_custom_pacing = False
    self._last_input_time = time.monotonic()
    self._frame_start = time.monotonic()
    self._is_idle = False
    self._last_debug_log = 0.0

    # Debug variables
    self._mouse_history: deque[MousePos] = deque(maxlen=MOUSE_THREAD_RATE)

    # Profiling (bp7.1 _startup_profile_context / _output_render_profile)
    self._profile_params = None
    self._profile_cache: dict[str, tuple[bool, float]] = {}
    self._render_profile_count = 0
    self._render_profile_sum = 0.0
    self._render_profile_max = 0.0
    self._render_profile_last_log = time.monotonic()

  def _profile_flag(self, param: str, env: str) -> bool:
    """Profiling switch from env (immediate) or persistent params (2 s cache)."""
    if os.getenv(env) == "1":
      return True
    now = time.monotonic()
    cached = self._profile_cache.get(param)
    if cached is not None and now - cached[1] < 2.0:
      return cached[0]
    val = False
    try:
      if self._profile_params is None:
        from openpilot.common.params import Params
        self._profile_params = Params()
      val = bool(self._profile_params.get_bool(param))
    except Exception:
      val = False
    self._profile_cache[param] = (val, now)
    return val

  @contextmanager
  def _startup_profile_context(self, label: str):
    """Log the duration of a startup phase when profiling is enabled."""
    t0 = time.monotonic()
    try:
      yield
    finally:
      elapsed_ms = (time.monotonic() - t0) * 1000.0
      if self._profile_flag("BPStartupProfile", "BP_STARTUP_PROFILE"):
        cloudlog.warning(f"BP_STARTUP_PROFILE {label}: {elapsed_ms:.1f} ms")

  def _output_render_profile(self, render_time: float) -> None:
    """Aggregate frame render cost and log a summary every FPS_LOG_INTERVAL s."""
    self._render_profile_count += 1
    self._render_profile_sum += max(0.0, render_time)
    self._render_profile_max = max(self._render_profile_max, render_time)
    now = time.monotonic()
    if now - self._render_profile_last_log < FPS_LOG_INTERVAL:
      return
    if self._profile_flag("BPRenderProfile", "BP_RENDER_PROFILE"):
      n = max(1, self._render_profile_count)
      avg_ms = self._render_profile_sum / n * 1000.0
      max_ms = self._render_profile_max * 1000.0
      cloudlog.warning(
        f"BP_RENDER_PROFILE avg={avg_ms:.1f} ms max={max_ms:.1f} ms frames={self._render_profile_count} "
        f"fps={rl.get_fps():.1f} idle={self._is_idle} top_only={self._top_widget is not None}"
      )
    self._render_profile_count = 0
    self._render_profile_sum = 0.0
    self._render_profile_max = 0.0
    self._render_profile_last_log = now

  def request_close(self):
    self._window_close_requested = True

  def set_idle_callback(self, callback: Callable[[], bool] | None):
    """Callback returning True when the screen may drop to IDLE_FPS."""
    self._idle_callback = callback
    self._use_custom_pacing = (not PC) and callback is not None

  def init_window(self, title: str, fps: int = DEFAULT_FPS):
    atexit.register(self.close)  # Automatically call close() on exit

    HARDWARE.set_display_power(True)
    HARDWARE.set_screen_brightness(65)

    self._set_log_callback()
    rl.set_trace_log_level(rl.TraceLogLevel.LOG_WARNING)

    # 4x MSAA at 2160x1080 is expensive on comma 3's Adreno GPU; keep it on PC
    # for preview quality, disable by default on device (ENABLE_MSAA=1 to force).
    flags = 0
    if os.getenv("ENABLE_MSAA", "1" if PC else "0") == "1":
      flags = rl.ConfigFlags.FLAG_MSAA_4X_HINT
    if ENABLE_VSYNC:
      flags |= rl.ConfigFlags.FLAG_VSYNC_HINT
    rl.set_config_flags(flags)

    rl.init_window(self._scaled_width, self._scaled_height, title)
    if self._scale != 1.0:
      with self._startup_profile_context("render_texture"):
        rl.set_mouse_scale(1 / self._scale, 1 / self._scale)
        self._render_texture = rl.load_render_texture(self._width, self._height)
        rl.set_texture_filter(self._render_texture.texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
    if self._use_custom_pacing:
      # Pacing is done in _pace_frame() so idle waits can be interrupted by touch.
      rl.set_target_fps(0)
    else:
      rl.set_target_fps(fps)

    self._target_fps = fps
    with self._startup_profile_context("set_styles"):
      self._set_styles()
    with self._startup_profile_context("load_fonts"):
      self._load_fonts()

    if not PC:
      self._mouse.start()
    if self._profile_flag("BPStartupProfile", "BP_STARTUP_PROFILE"):
      cloudlog.warning(f"BP_STARTUP_PROFILE window_ready_total: {(time.monotonic() - _PROCESS_T0) * 1000.0:.1f} ms")

  def set_modal_overlay(self, overlay, callback: Callable | None = None):
    self._modal_overlay = ModalOverlay(overlay=overlay, callback=callback)

  def set_top_widget(self, widget):
    self._top_widget = widget

  def clear_top_widget(self):
    self._top_widget = None

  def set_should_render(self, should_render: bool):
    """Skip all drawing while the display is off (bp7.1 UIAwakeHook)."""
    self._should_render = should_render

  def texture(self, asset_path: str, width: int, height: int, alpha_premultiply=False, keep_aspect_ratio=True):
    cache_key = f"{asset_path}_{width}_{height}_{alpha_premultiply}{keep_aspect_ratio}"
    if cache_key in self._textures:
      return self._textures[cache_key]

    with as_file(ASSETS_DIR.joinpath(asset_path)) as fspath:
      texture_obj = self._load_texture_from_image(fspath.as_posix(), width, height, alpha_premultiply, keep_aspect_ratio)
    self._textures[cache_key] = texture_obj
    return texture_obj

  def _load_texture_from_image(self, image_path: str, width: int, height: int, alpha_premultiply=False, keep_aspect_ratio=True):
    """Load and resize a texture, storing it for later automatic unloading."""
    image = rl.load_image(image_path)

    if alpha_premultiply:
      rl.image_alpha_premultiply(image)

    # Resize with aspect ratio preservation if requested
    if keep_aspect_ratio:
      orig_width = image.width
      orig_height = image.height

      scale_width = width / orig_width
      scale_height = height / orig_height

      # Calculate new dimensions
      scale = min(scale_width, scale_height)
      new_width = int(orig_width * scale)
      new_height = int(orig_height * scale)

      rl.image_resize(image, new_width, new_height)
    else:
      rl.image_resize(image, width, height)

    texture = rl.load_texture_from_image(image)
    # Set texture filtering to smooth the result
    rl.set_texture_filter(texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)

    rl.unload_image(image)
    return texture

  def close(self):
    if not rl.is_window_ready():
      return

    for texture in self._textures.values():
      rl.unload_texture(texture)
    self._textures = {}

    for font in set(self._fonts.values()):
      rl.unload_font(font)
    self._fonts = {}

    if self._render_texture is not None:
      rl.unload_render_texture(self._render_texture)
      self._render_texture = None

    if not PC:
      self._mouse.stop()

    rl.close_window()

  @property
  def mouse_events(self) -> list[MouseEvent]:
    return self._mouse_events

  def suppress_click(self) -> None:
    """Mark the current tap as a drag/scroll so widgets ignore its release."""
    self._click_suppressed = True

  @property
  def click_suppressed(self) -> bool:
    return self._click_suppressed

  def begin_frame_input(self) -> None:
    """Consume queued mouse events and compute this frame's click candidate."""
    if PC:
      # Thread is not used on PC, need to manually add mouse events
      self._mouse._handle_mouse_event()

    self._mouse_events = self._mouse.get_events()
    self._click_suppressed = False
    self._click_pos = None
    for ev in self._mouse_events:
      if ev.left_pressed:
        self._press_pos = ev.pos
      elif ev.left_released:
        if self._press_pos is not None and abs(ev.pos.x - self._press_pos.x) <= CLICK_MAX_DRIFT \
            and abs(ev.pos.y - self._press_pos.y) <= CLICK_MAX_DRIFT:
          self._click_pos = ev.pos
        self._press_pos = None

  def clicked_in(self, rect: rl.Rectangle) -> bool:
    """True once on the frame a tap (not a drag) is released inside rect."""
    return (self._click_pos is not None and not self._click_suppressed
            and rl.check_collision_point_rec(self._click_pos, rect))

  def pressed_in(self, rect: rl.Rectangle) -> bool:
    """True once on the frame a tap starts inside rect."""
    for ev in self._mouse_events:
      if ev.left_pressed and rl.check_collision_point_rec(ev.pos, rect):
        return True
    return False

  def press_pos_in(self, rect: rl.Rectangle) -> MousePos | None:
    for ev in self._mouse_events:
      if ev.left_pressed and rl.check_collision_point_rec(ev.pos, rect):
        return ev.pos
    return None

  def render(self):
    try:
      while not (self._window_close_requested or rl.window_should_close()):
        self._frame_start = time.monotonic()
        self.begin_frame_input()
        if self._mouse_events:
          self._last_input_time = time.monotonic()

        # BP71OPT:UIAwakeHook display off: skip begin_drawing/end_drawing entirely.
        # UIAwakeHook (via Device._update_wakefulness -> ui_state.update) can flip
        # _should_render back on the next loop iteration; watchdog keeps ticking.
        if not self._should_render:
          self._is_idle = True
          if PC:
            rl.poll_input_events()
          # Check wakefulness at IDLE_FPS (2 Hz) instead of full target FPS;
          # touch events wake the loop immediately via the input thread.
          deadline = time.monotonic() + 1.0 / max(1, IDLE_FPS)
          while not self._should_render and not self._mouse.has_pending():
            rem = deadline - time.monotonic()
            if rem <= 0:
              break
            time.sleep(min(rem, 0.05))
          yield False, 0.0, 0.0
          continue

        if self._render_texture:
          rl.begin_texture_mode(self._render_texture)
          rl.clear_background(rl.BLACK)
        else:
          rl.begin_drawing()
          rl.clear_background(rl.BLACK)

        # Handle modal overlay rendering and input processing
        if self._modal_overlay.overlay:
          if hasattr(self._modal_overlay.overlay, 'render'):
            result = self._modal_overlay.overlay.render(rl.Rectangle(0, 0, self.width, self.height))
          elif callable(self._modal_overlay.overlay):
            result = self._modal_overlay.overlay()
          else:
            raise Exception

          if result >= 0:
            # Execute callback with the result and clear the overlay. A callback
            # may chain a new overlay (e.g. confirm -> command output dialog);
            # in that case keep the new one.
            current_overlay = self._modal_overlay
            if current_overlay.callback is not None:
              current_overlay.callback(result)
            if self._modal_overlay is current_overlay:
              self._modal_overlay = ModalOverlay()
        else:
          yield True, rl.get_frame_time(), time.monotonic() - self._frame_start

        if self._render_texture:
          rl.end_texture_mode()
          rl.begin_drawing()
          rl.clear_background(rl.BLACK)
          src_rect = rl.Rectangle(0, 0, float(self._width), -float(self._height))
          dst_rect = rl.Rectangle(0, 0, float(self._scaled_width), float(self._scaled_height))
          rl.draw_texture_pro(self._render_texture.texture, src_rect, dst_rect, rl.Vector2(0, 0), 0.0, rl.WHITE)

        if SHOW_FPS:
          rl.draw_fps(10, 10)

        if SHOW_TOUCHES:
          for mouse_event in self._mouse_events:
            if mouse_event.left_pressed:
              self._mouse_history.clear()
            self._mouse_history.append(mouse_event.pos)

          if self._mouse_history:
            mouse_pos = self._mouse_history[-1]
            rl.draw_circle(int(mouse_pos.x), int(mouse_pos.y), 15, rl.RED)
            for idx, mouse_pos in enumerate(self._mouse_history):
              perc = idx / len(self._mouse_history)
              color = rl.Color(min(int(255 * (1.5 - perc)), 255), int(min(255 * (perc + 0.5), 255)), 50, 255)
              rl.draw_circle(int(mouse_pos.x), int(mouse_pos.y), 5, color)

        rl.end_drawing()
        # Measure total frame cost (draw calls happen between the yield and here).
        self._output_render_profile(time.monotonic() - self._frame_start)
        if self._use_custom_pacing:
          self._is_idle = self._compute_idle()
        if DEBUG_IDLE and (time.monotonic() - self._last_debug_log >= 2.0):
          self._last_debug_log = time.monotonic()
          last_ev = self._mouse_events[-1] if self._mouse_events else None
          ev_str = (f"{last_ev.pos.x:.1f},{last_ev.pos.y:.1f},p={int(last_ev.left_pressed)},"
                    f"r={int(last_ev.left_released)},d={int(last_ev.left_down)}") if last_ev else "none"
          cloudlog.warning(
            f"idle debug: pc={PC} pacing={self._use_custom_pacing} idle={self._is_idle} "
            f"pending={self._mouse.has_pending()} events={len(self._mouse_events)} "
            f"age={time.monotonic() - self._last_input_time:.2f} "
            f"cb={self._idle_callback() if self._idle_callback else None} "
            f"overlay={self._modal_overlay.overlay is not None} last={ev_str}"
          )
        self._monitor_fps()
        if self._use_custom_pacing:
          self._pace_frame()
    except KeyboardInterrupt:
      pass

  def _compute_idle(self) -> bool:
    if self._idle_callback is None or self._modal_overlay.overlay is not None:
      return False
    try:
      if not self._idle_callback():
        return False
    except Exception:
      return False
    if self._mouse.has_pending():
      return False
    return (time.monotonic() - self._last_input_time) >= IDLE_AFTER

  def _pace_frame(self) -> None:
    """Sleep until the next frame is due; touch wakes an idle wait early."""
    if self._is_idle:
      period = 1.0 / max(1, IDLE_FPS)
    else:
      period = 1.0 / max(1, self._target_fps)
    remaining = period - (time.monotonic() - self._frame_start)
    if remaining <= 0:
      return
    if not self._is_idle:
      time.sleep(remaining)
      return
    deadline = time.monotonic() + remaining
    while not self._mouse.has_pending():
      rem = deadline - time.monotonic()
      if rem <= 0:
        break
      time.sleep(min(rem, 0.016))

  def font(self, font_weight: FontWeight = FontWeight.NORMAL):
    return self._fonts[font_weight]

  @property
  def width(self):
    return self._width

  @property
  def height(self):
    return self._height

  def _load_fonts(self):
    # In Chinese locales the bundled Inter font has no CJK glyphs; load Noto
    # Sans SC so translated labels (and Chinese road names) render properly.
    try:
      from openpilot.bluepilot.ui.lib.i18n import cjk_codepoints, cjk_font_path, is_chinese

      if is_chinese():
        font_path = cjk_font_path()
        if font_path:
          from openpilot.system.ui.widgets.keyboard import KEYBOARD_LAYOUTS
          all_chars = set()
          for layout in KEYBOARD_LAYOUTS.values():
            all_chars.update(key for row in layout for key in row)
          all_chars.update("–✓°")
          all_chars.update(cjk_codepoints())
          count = rl.ffi.new("int *", 1)
          cps = rl.load_codepoints("".join(all_chars), count)
          # Bake the CJK atlas at CJK_ATLAS_SIZE pt. draw_text_ex scales glyphs
          # to the requested size via font.baseSize, so UI text keeps its
          # on-screen size with bilinear filtering.
          _t0 = time.monotonic()
          font = rl.load_font_ex(font_path, CJK_ATLAS_SIZE, cps, count[0])
          _elapsed_ms = (time.monotonic() - _t0) * 1000.0
          rl.unload_codepoints(cps)
          rl.set_texture_filter(font.texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
          cloudlog.info(f"Loaded CJK atlas: {count[0]} glyphs at {CJK_ATLAS_SIZE}pt, "
                        f"{font.texture.width}x{font.texture.height}, {_elapsed_ms:.1f} ms")
          self._fonts = {weight: font for weight in FontWeight}
          rl.gui_set_font(font)
          return
    except Exception as e:
      cloudlog.warning(f"Failed to load CJK font: {e}")

    font_files = (
      "Inter-Thin.ttf",
      "Inter-ExtraLight.ttf",
      "Inter-Light.ttf",
      "Inter-Regular.ttf",
      "Inter-Medium.ttf",
      "Inter-SemiBold.ttf",
      "Inter-Bold.ttf",
      "Inter-ExtraBold.ttf",
      "Inter-Black.ttf",
    )

    # Create a character set from our keyboard layouts
    from openpilot.system.ui.widgets.keyboard import KEYBOARD_LAYOUTS
    all_chars = set()
    for layout in KEYBOARD_LAYOUTS.values():
      all_chars.update(key for row in layout for key in row)
    all_chars = "".join(all_chars)
    all_chars += "–✓°"

    codepoint_count = rl.ffi.new("int *", 1)
    codepoints = rl.load_codepoints(all_chars, codepoint_count)

    for index, font_file in enumerate(font_files):
      with as_file(FONT_DIR.joinpath(font_file)) as fspath:
        font = rl.load_font_ex(fspath.as_posix(), 200, codepoints, codepoint_count[0])
        rl.set_texture_filter(font.texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
        self._fonts[index] = font

    rl.unload_codepoints(codepoints)
    rl.gui_set_font(self._fonts[FontWeight.NORMAL])

  def _set_styles(self):
    rl.gui_set_style(rl.GuiControl.DEFAULT, rl.GuiControlProperty.BORDER_WIDTH, 0)
    rl.gui_set_style(rl.GuiControl.DEFAULT, rl.GuiDefaultProperty.TEXT_SIZE, DEFAULT_TEXT_SIZE)
    rl.gui_set_style(rl.GuiControl.DEFAULT, rl.GuiDefaultProperty.BACKGROUND_COLOR, rl.color_to_int(rl.BLACK))
    rl.gui_set_style(rl.GuiControl.DEFAULT, rl.GuiControlProperty.TEXT_COLOR_NORMAL, rl.color_to_int(DEFAULT_TEXT_COLOR))
    rl.gui_set_style(rl.GuiControl.DEFAULT, rl.GuiControlProperty.BASE_COLOR_NORMAL, rl.color_to_int(rl.Color(50, 50, 50, 255)))

  def _set_log_callback(self):
    ffi_libc = cffi.FFI()
    ffi_libc.cdef("""
      int vasprintf(char **strp, const char *fmt, void *ap);
      void free(void *ptr);
    """)
    libc = ffi_libc.dlopen(None)

    @rl.ffi.callback("void(int, char *, void *)")
    def trace_log_callback(log_level, text, args):
      try:
        text_addr = int(rl.ffi.cast("uintptr_t", text))
        args_addr = int(rl.ffi.cast("uintptr_t", args))
        text_libc = ffi_libc.cast("char *", text_addr)
        args_libc = ffi_libc.cast("void *", args_addr)

        out = ffi_libc.new("char **")
        if libc.vasprintf(out, text_libc, args_libc) >= 0 and out[0] != ffi_libc.NULL:
          text_str = ffi_libc.string(out[0]).decode("utf-8", "replace")
          libc.free(out[0])
        else:
          text_str = rl.ffi.string(text).decode("utf-8", "replace")
      except Exception as e:
        text_str = f"[Log decode error: {e}]"

      if log_level == rl.TraceLogLevel.LOG_ERROR:
        cloudlog.error(f"raylib: {text_str}")
      elif log_level == rl.TraceLogLevel.LOG_WARNING:
        cloudlog.warning(f"raylib: {text_str}")
      elif log_level == rl.TraceLogLevel.LOG_INFO:
        cloudlog.info(f"raylib: {text_str}")
      elif log_level == rl.TraceLogLevel.LOG_DEBUG:
        cloudlog.debug(f"raylib: {text_str}")
      else:
        cloudlog.error(f"raylib: Unknown level {log_level}: {text_str}")

    # Store callback reference
    self._trace_log_callback = trace_log_callback
    rl.set_trace_log_callback(self._trace_log_callback)

  def _monitor_fps(self):
    # Idle off-road frames intentionally run below target FPS.
    if self._is_idle:
      return
    fps = rl.get_fps()

    # Log FPS drop below threshold at regular intervals
    if fps < self._target_fps * FPS_DROP_THRESHOLD:
      current_time = time.monotonic()
      if current_time - self._last_fps_log_time >= FPS_LOG_INTERVAL:
        cloudlog.warning(f"FPS dropped below {self._target_fps}: {fps}")
        self._last_fps_log_time = current_time

    # Strict mode: terminate UI if FPS drops too much
    if STRICT_MODE and fps < self._target_fps * FPS_CRITICAL_THRESHOLD:
      cloudlog.error(f"FPS dropped critically below {fps}. Shutting down UI.")
      os._exit(1)


gui_app = GuiApplication(2160, 1080)
