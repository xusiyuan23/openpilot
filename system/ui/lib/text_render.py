"""Global text scaling for the raylib UI.

Labels rendered at their original pixel sizes look small on the 2160x1080
comma 3 panel, so ``draw_text_ex`` / ``measure_text_ex`` are wrapped once to
apply a global ``TEXT_SCALE`` (default 1.456, 1.30x the original 1.12) so the
whole UI reads comfortably larger. Measurement and drawing stay in sync so
centered/right-aligned layouts keep working. Layouts that are tuned to exact
pixels (e.g. the on-road HUD) opt out with ``no_text_scale()``.
"""

from __future__ import annotations

import os

import pyray as rl

TEXT_SCALE = float(os.getenv("TEXT_SCALE", "1.456"))  # 1.12 * 1.30

_installed = False
_scale_enabled = True
_orig_draw_text_ex = None
_orig_measure_text_ex = None


def scaled_size(font_size: float) -> int:
  if not _scale_enabled:
    return max(1, int(round(font_size)))
  return max(1, int(round(font_size * TEXT_SCALE)))


def set_scale(enabled: bool) -> bool:
  global _scale_enabled
  prev = _scale_enabled
  _scale_enabled = enabled
  return prev


class no_text_scale:
  """Temporarily draw/measure text at the exact requested pixel size."""

  def __enter__(self):
    self._prev = set_scale(False)
    return self

  def __exit__(self, *exc):
    set_scale(self._prev)
    return False


def _resolve_font(font, text, size):
  """Use a small per-text CJK atlas for glyphs missing from the main UI font.

  The pre-baked UI font only contains glyphs used by translated labels; dynamic
  strings such as Wi-Fi SSIDs or device names may contain arbitrary Chinese
  characters that would otherwise render as '?'.
  """
  if not text or text.isascii():
    return font
  try:
    from openpilot.bluepilot.ui.lib.i18n import needs_dynamic_font, font_for_text
    if needs_dynamic_font(text):
      dyn = font_for_text(text, max(8, int(size)))
      if dyn is not None:
        return dyn
  except Exception:
    pass
  return font


def _draw_text_ex(font, text, position, font_size, spacing, tint):
  if not text:
    return
  size = scaled_size(font_size)
  _orig_draw_text_ex(_resolve_font(font, text, size), text, position, size, spacing, tint)


def _measure_text_ex(font, text, font_size, spacing):
  size = scaled_size(font_size)
  return _orig_measure_text_ex(_resolve_font(font, text, size), text, size, spacing)


def install() -> None:
  global _installed, _orig_draw_text_ex, _orig_measure_text_ex
  if _installed:
    return
  _orig_draw_text_ex = rl.draw_text_ex
  _orig_measure_text_ex = rl.measure_text_ex
  rl.draw_text_ex = _draw_text_ex
  rl.measure_text_ex = _measure_text_ex
  _installed = True


def clear_cache() -> None:
  """Kept for callers that reset fonts/language; no cached textures to free."""
