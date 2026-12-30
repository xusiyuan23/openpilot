import pyray as rl
from openpilot.system.ui.lib import text_render

text_render.install()

_cache: dict[tuple[int, str, int, int], rl.Vector2] = {}
_CACHE_MAX = 8192


def measure_text_cached(font: rl.Font, text: str, font_size: int, spacing: int = 0) -> rl.Vector2:
  """Caches text measurements to avoid redundant calculations."""
  key = (font.texture.id, text, text_render.scaled_size(font_size), spacing)
  result = _cache.get(key)
  if result is not None:
    return result

  result = rl.measure_text_ex(font, text, font_size, spacing)  # noqa: TID251
  if len(_cache) >= _CACHE_MAX:
    _cache.clear()
  _cache[key] = result
  return result
