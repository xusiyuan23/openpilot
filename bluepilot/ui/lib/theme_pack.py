"""BluePilot theme pack loader (trimmed port from bp-7.1 for bp-4.0 raylib UI).

Packs are plain directories with no code:

  <pack>/colors/colors.json    RGBA entries: Path, PathEdge, LaneLines, LeadMarker,
                               RoadEdges, Accent, Background
  <pack>/sounds/<name>.wav     optional overrides for matching alert sounds
  <pack>/steering_wheel/wheel.png  optional steering wheel icon override
  <pack>/season.json           optional auto-seasonal window (fixed MM-DD or anchor)

Packs live in BUNDLED_DIR (shipped with this repo) and USER_DIR (/data/bp_themes,
drop extra packs over SSH). The string param BPThemePack selects a pack; when
BPThemeAutoSeasonal is enabled, the seasonal pack matching today's date wins.

This module is also imported by soundd, so pyray is only imported lazily inside
the colour / texture helpers, never at module level.
"""

from __future__ import annotations

import datetime
import json
import os
import time

PARAM_KEY = "BPThemePack"
AUTO_PARAM_KEY = "BPThemeAutoSeasonal"
STOCK = "Stock"
RAD_RACER = "8-bit-racer"
USER_DIR = os.environ.get("BP_THEME_USER_DIR", "/data/bp_themes")
_PARAM_POLL_S = 2.0

COLOR_KEYS = ("Path", "PathEdge", "LaneLines", "LeadMarker", "RoadEdges", "Accent", "Background")

# Directory name -> human readable label for the settings selector.
PACK_LABELS: dict[str, str] = {
  STOCK: "Stock",
  RAD_RACER: "8-Bit Racer",
  "christmas-week": "Christmas Week",
  "halloween-week": "Halloween Week",
  "valentines-day": "Valentine's Day",
  "st-patricks-day": "St. Patrick's Day",
  "easter-week": "Easter Week",
  "new-years": "New Year's",
  "independence-day": "Independence Day",
  "thanksgiving-week": "Thanksgiving Week",
  "cinco-de-mayo": "Cinco de Mayo",
  "veterans-day": "Veterans Day",
}


def _bundled_dir() -> str:
  env = os.environ.get("BP_THEMES_DIR")
  if env:
    return env
  try:
    from openpilot.common.basedir import BASEDIR
    candidate = os.path.join(BASEDIR, "selfdrive", "assets", "bp_themes")
    if os.path.isdir(candidate):
      return candidate
  except Exception:
    pass
  # .../repo/bluepilot/bluepilot/ui/lib/theme_pack.py -> repo root
  repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
  return os.path.join(repo_root, "selfdrive", "assets", "bp_themes")


BUNDLED_DIR = _bundled_dir()


class ThemePack:
  def __init__(self, name: str, root: str):
    self.name = name
    self.root = root
    self.colors: dict[str, tuple[int, int, int, int]] = {}
    self._rl_colors: dict | None = None
    self._wheel_textures: dict[int, object] = {}

    colors_path = os.path.join(root, "colors", "colors.json")
    if os.path.isfile(colors_path):
      try:
        with open(colors_path, encoding="utf-8") as f:
          data = json.load(f)
        for key, v in data.items():
          if key in COLOR_KEYS and isinstance(v, dict):
            self.colors[key] = (int(v["red"]), int(v["green"]), int(v["blue"]), int(v["alpha"]))
      except (OSError, ValueError, KeyError, TypeError):
        self.colors = {}

  @property
  def wheel_png(self) -> str | None:
    p = os.path.join(self.root, "steering_wheel", "wheel.png")
    return p if os.path.isfile(p) else None

  def rl_colors(self) -> dict:
    """Colours as rl.Color, built once. UI processes only."""
    if self._rl_colors is None:
      import pyray as rl
      self._rl_colors = {k: rl.Color(*v) for k, v in self.colors.items()}
    return self._rl_colors

  def wheel_texture(self, size: int):
    """Steering wheel icon resized to size x size, or None. UI processes only."""
    size = int(size)
    if size not in self._wheel_textures:
      self._wheel_textures[size] = None
      if self.wheel_png is not None:
        try:
          import pyray as rl
          img = rl.load_image(self.wheel_png)
          if img.width > 0:
            rl.image_resize(img, size, size)
            tex = rl.load_texture_from_image(img)
            rl.set_texture_filter(tex, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
            self._wheel_textures[size] = tex
          rl.unload_image(img)
        except Exception:
          self._wheel_textures[size] = None
    return self._wheel_textures[size]


def list_packs() -> list[str]:
  """Directory names of all discoverable packs."""
  names: list[str] = []
  for base in (BUNDLED_DIR, USER_DIR):
    try:
      if not os.path.isdir(base):
        continue
      for entry in sorted(os.listdir(base)):
        if entry not in names and os.path.isdir(os.path.join(base, entry)):
          names.append(entry)
    except OSError:
      continue
  return names


def _resolve(name: str) -> ThemePack | None:
  if not name or name == STOCK:
    return None
  for base in (USER_DIR, BUNDLED_DIR):
    root = os.path.join(base, name)
    if os.path.isdir(root) and os.path.basename(root) == name:
      return ThemePack(name, root)
  return None


def _easter(year: int) -> datetime.date:
  """Gregorian Easter Sunday (Anonymous Gregorian algorithm)."""
  a = year % 19
  b, c = divmod(year, 100)
  d, e = divmod(b, 4)
  g = (8 * b + 13) // 25
  h = (19 * a + b - d - g + 15) % 30
  i, k = divmod(c, 4)
  ell = (32 + 2 * e + 2 * i - h - k) % 7
  m = (a + 11 * h + 22 * ell) // 451
  month, day = divmod(h + ell - 7 * m + 114, 31)
  return datetime.date(year, month, day + 1)


def _thanksgiving(year: int) -> datetime.date:
  """US Thanksgiving: fourth Thursday of November."""
  first = datetime.date(year, 11, 1)
  return first + datetime.timedelta(days=(3 - first.weekday()) % 7 + 21)


_ANCHORS = {"easter": _easter, "us_thanksgiving": _thanksgiving}


def _season_window(root: str, year: int) -> tuple[datetime.date, datetime.date] | None:
  path = os.path.join(root, "season.json")
  try:
    with open(path, encoding="utf-8") as f:
      data = json.load(f)
    anchor = data.get("anchor")
    if anchor is not None:
      day = _ANCHORS[anchor](year)
      return (day + datetime.timedelta(days=int(data.get("offset_start", 0))),
              day + datetime.timedelta(days=int(data.get("offset_end", 0))))
    sm, sd = (int(v) for v in str(data["start"]).split("-"))
    em, ed = (int(v) for v in str(data["end"]).split("-"))
    start = datetime.date(year, sm, sd)
    end = datetime.date(year, em, ed)
    if end < start:  # wraps the year boundary (e.g. New Year's 12-28 .. 01-03)
      end = datetime.date(year + 1, em, ed)
    return start, end
  except (OSError, ValueError, KeyError, TypeError, AttributeError):
    return None


def seasonal_pack(today: datetime.date | None = None) -> str:
  """Name of the pack whose season.json window contains today, else ''."""
  today = today or datetime.date.today()
  best: tuple[int, str] | None = None
  for name in list_packs():
    for year in (today.year - 1, today.year):
      window = _season_window(os.path.join(BUNDLED_DIR, name), year) if os.path.isdir(os.path.join(BUNDLED_DIR, name)) else None
      if window is None:
        window = _season_window(os.path.join(USER_DIR, name), year)
      if window is None:
        continue
      start, end = window
      if start <= today <= end:
        span = (end - start).days
        cand = (span, name)
        if best is None or cand < best:
          best = cand
  return best[1] if best else ""


def _get_str(params, key: str, default: str = "") -> str:
  try:
    raw = params.get(key, encoding="utf-8")
    if isinstance(raw, bytes):
      raw = raw.decode("utf-8", errors="replace")
    return str(raw if raw is not None else default).strip()
  except Exception:
    return default


def _get_bool(params, key: str, default: bool = False) -> bool:
  try:
    return bool(params.get_bool(key))
  except Exception:
    return default


def _effective_name(params) -> str:
  if _get_bool(params, AUTO_PARAM_KEY, False):
    season = seasonal_pack()
    if season:
      return season
  value = _get_str(params, PARAM_KEY, STOCK)
  if value in PACK_LABELS:
    return value
  # Tolerate label values / legacy capitalised names.
  for key, label in PACK_LABELS.items():
    if value.lower() == label.lower() or value.lower() == key.lower():
      return key
  return STOCK


_pack_cache: tuple[ThemePack | None, str, float] = (None, "", 0.0)


def get_active_pack(force: bool = False) -> ThemePack | None:
  """Active ThemePack (cached ~2 s), or None for Stock/unknown."""
  global _pack_cache
  now = time.monotonic()
  pack, name, ts = _pack_cache
  if not force and now - ts < _PARAM_POLL_S:
    return pack
  try:
    from openpilot.common.params import Params
    params = Params()
    target = _effective_name(params)
  except Exception:
    target = STOCK
  if target != name:
    pack = _resolve(target)
    name = target
  _pack_cache = (pack, name, now)
  return pack


def active_pack_name(force: bool = False) -> str:
  get_active_pack(force=force)
  return _pack_cache[1]


def clear_theme_cache() -> None:
  global _pack_cache
  _pack_cache = (None, "", 0.0)


def selector_entries() -> list[tuple[str, str]]:
  """(label, stored value) list for the settings selector."""
  entries: list[tuple[str, str]] = [(PACK_LABELS[STOCK], STOCK)]
  for name in list_packs():
    entries.append((PACK_LABELS.get(name, name.replace("-", " ").title()), name))
  return entries
