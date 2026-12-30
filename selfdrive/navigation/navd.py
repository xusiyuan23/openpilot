#!/usr/bin/env python3
"""Optional AMap Web Service v5 driving navigation publisher (navd).

Only runs when OnlineNavigationEnabled=1 and NavAmapKey is configured. Publishes
the standard cereal navInstruction / navRoute services so the UI stays agnostic
of the data source. No map tiles, no trajectory upload: only origin/destination
coordinates are sent to AMap.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import requests

from cereal import messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.system.hardware import PC

AMAP_URL = "https://restapi.amap.com/v5/direction/driving"
AMAP_PLACE_URL = "https://restapi.amap.com/v5/place/text"
AMAP_GEOCODE_URL = "https://restapi.amap.com/v3/geocode/geo"
WEB_PORT = 8765
HTTP_TIMEOUT = 3.0
RECALC_INTERVAL = 45.0
DEDUP_INTERVAL = 20.0
OFFROUTE_M = 45.0
OFFROUTE_CONFIRM_S = 3.0
BACKOFFS = (5.0, 15.0, 60.0)
MAX_ROUTE_POINTS = 240
GPS_CACHE_PATH = "/data/last_gps.json"
GPS_CACHE_MAX_AGE = 48 * 3600  # seconds
PUBLISH_INTERVAL = 1.0
ARRIVE_RADIUS_M = 25.0
PROGRESS_WINDOW = 400  # route vertices scanned ahead of the last position

# GCJ-02 <-> WGS-84 conversion (AMap uses GCJ-02, GPS/cereal uses WGS-84)
_A = 6378245.0
_EE = 0.00669342162296594323


def _out_of_china(lon: float, lat: float) -> bool:
  return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x: float, y: float) -> float:
  ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
  ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
  ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
  ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
  return ret


def _transform_lon(x: float, y: float) -> float:
  ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
  ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
  ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
  ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
  return ret


def wgs_to_gcj(lon: float, lat: float) -> tuple[float, float]:
  if _out_of_china(lon, lat):
    return lon, lat
  dlat = _transform_lat(lon - 105.0, lat - 35.0)
  dlon = _transform_lon(lon - 105.0, lat - 35.0)
  rad = lat / 180.0 * math.pi
  magic = 1.0 - _EE * math.sin(rad) ** 2
  sqrt_magic = math.sqrt(magic)
  dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrt_magic) * math.pi)
  dlon = (dlon * 180.0) / (_A / sqrt_magic * math.cos(rad) * math.pi)
  return lon + dlon, lat + dlat


def gcj_to_wgs(lon: float, lat: float) -> tuple[float, float]:
  if _out_of_china(lon, lat):
    return lon, lat
  g_lon, g_lat = wgs_to_gcj(lon, lat)
  return 2 * lon - g_lon, 2 * lat - g_lat


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
  r = 6371000.0
  p1, p2 = math.radians(lat1), math.radians(lat2)
  dp, dl = p2 - p1, math.radians(lon2 - lon1)
  a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
  return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _num(value, default: float = 0.0) -> float:
  try:
    return float(value)
  except (TypeError, ValueError):
    return default


def _decode_destination(raw: str | None) -> tuple[float, float, str] | None:
  if not raw:
    return None
  try:
    data = json.loads(raw)
    # Settings UI writes lon/lat/name; athenad setNavDestination used
    # longitude/latitude/place_name, accept both spellings.
    lon = float(data["lon"] if "lon" in data else data["longitude"])
    lat = float(data["lat"] if "lat" in data else data["latitude"])
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
      return None
    name = data.get("name") or data.get("place_name") or ""
    return lon, lat, str(name)
  except Exception:
    return None


def _decode_destination_request(raw: str | None) -> dict | None:
  """Parse NavDestination into either resolved lon/lat or a place-name query.

  Accepted forms:
    * {"lon": 121.4, "lat": 31.2, "name": "公司"}  (settings/web picker)
    * {"longitude": ..., "latitude": ..., "place_name": ...}  (athenad)
    * "121.4,31.2[,名称]" plain coordinates
    * "北京南站" / {"name": "北京南站"} / {"query": "..."} -> geocoded by AMap
  """
  if not raw:
    return None
  dest = _decode_destination(raw)
  if dest is not None:
    return {"lon": dest[0], "lat": dest[1], "name": dest[2]}
  text = raw.strip()
  if not text:
    return None
  try:
    data = json.loads(text)
    if isinstance(data, dict):
      for key in ("query", "keyword", "address", "name", "place_name"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
          return {"query": value.strip()}
      return None
  except Exception:
    pass
  parts = [p.strip() for p in text.split(",")]
  if len(parts) >= 2:
    try:
      lon, lat = float(parts[0]), float(parts[1])
    except ValueError:
      lon = lat = None
    if lon is not None and -180 <= lon <= 180 and -90 <= lat <= 90:
      name = parts[2] if len(parts) > 2 and parts[2] else f"{lon:.5f},{lat:.5f}"
      return {"lon": lon, "lat": lat, "name": name}
    if len(parts) >= 2 and _looks_numeric(parts[0]):
      return None  # malformed coordinates, do not treat as a place name
  if 1 <= len(text) <= 80:
    return {"query": text}
  return None


def _looks_numeric(text: str) -> bool:
  try:
    float(text)
    return True
  except (TypeError, ValueError):
    return False


def _str_field(value) -> str:
  return value.strip() if isinstance(value, str) else ""


def _parse_location(value) -> tuple[float, float] | None:
  if isinstance(value, str):
    parts = value.split(",")
  elif isinstance(value, (list, tuple)) and len(value) >= 2:
    parts = list(value[:2])
  else:
    return None
  if len(parts) < 2:
    return None
  try:
    lon, lat = float(parts[0]), float(parts[1])
  except (TypeError, ValueError):
    return None
  if not (-180 <= lon <= 180 and -90 <= lat <= 90):
    return None
  if abs(lon) < 1e-6 and abs(lat) < 1e-6:
    return None
  return lon, lat


def parse_place_response(payload: dict, source: str = "poi") -> list[dict]:
  """Normalize AMap POI (v5/place/text) or geocode (v3/geocode/geo) JSON."""
  if str(payload.get("status")) != "1":
    raise RuntimeError(f"AMap error: {payload.get('info', payload.get('errcode', 'unknown'))}")
  results: list[dict] = []
  if source == "geocode":
    for item in payload.get("geocodes", []) or []:
      if not isinstance(item, dict):
        continue
      loc = _parse_location(item.get("location"))
      if loc is None:
        continue
      name = (_str_field(item.get("formatted_address")) or _str_field(item.get("address"))
              or _str_field(item.get("name")))
      if not name:
        name = " ".join(v for v in (_str_field(item.get("province")),
                                    _str_field(item.get("city")),
                                    _str_field(item.get("district"))) if v)
      if not name:
        continue
      results.append({
        "name": name, "lon": loc[0], "lat": loc[1],
        "address": _str_field(item.get("address")),
        "city": _str_field(item.get("city")),
        "district": _str_field(item.get("district")),
      })
  else:
    for item in payload.get("pois", []) or []:
      if not isinstance(item, dict):
        continue
      loc = _parse_location(item.get("location"))
      if loc is None:
        continue
      name = _str_field(item.get("name"))
      if not name:
        continue
      results.append({
        "name": name, "lon": loc[0], "lat": loc[1],
        "address": _str_field(item.get("address")),
        "city": _str_field(item.get("cityname")),
        "district": _str_field(item.get("adname")),
      })
  return results


def search_places(key: str, query: str) -> list[dict]:
  """Resolve a Chinese/English place name or address to GCJ-02 candidates."""
  q = (query or "").strip()
  if not q:
    return []
  k = (key or "").strip()
  if not k:
    raise RuntimeError("missing AMap key")
  poi_error: Exception | None = None
  try:
    resp = requests.get(
      AMAP_PLACE_URL,
      params={"key": k, "keywords": q, "page_size": 10, "page_num": 1},
      timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    results = parse_place_response(resp.json(), "poi")
    if results:
      return results
  except Exception as e:
    poi_error = e
  try:
    resp = requests.get(
      AMAP_GEOCODE_URL,
      params={"key": k, "address": q, "output": "json"},
      timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    results = parse_place_response(resp.json(), "geocode")
    if results:
      return results
  except Exception as e:
    if poi_error is None:
      poi_error = e
  if poi_error is not None:
    raise RuntimeError(str(poi_error))
  return []


def validate_web_destination(data: dict) -> tuple[float, float, str]:
  """Validate a destination picked in the phone/PC web page."""
  if not isinstance(data, dict):
    raise ValueError("invalid payload")
  lon = float(data["lon"])
  lat = float(data["lat"])
  if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
    raise ValueError("coordinates out of range")
  name = str(data.get("name") or "").strip()
  if not name:
    name = f"{lon:.5f},{lat:.5f}"
  return lon, lat, name[:80]


WEB_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>高德导航目的地</title>
<style>
body{margin:0;padding:18px;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:#0f1720;color:#e8f1f5}
h1{font-size:20px;margin:4px 0 14px}
.row{display:flex;gap:8px}
input{flex:1;font-size:17px;padding:12px 14px;border-radius:10px;border:1px solid #314555;background:#16232f;color:#fff;outline:none}
button{font-size:16px;padding:12px 16px;border-radius:10px;border:1px solid #314555;background:#1f6f89;color:#fff;cursor:pointer}
button.ghost{background:#1a2a36}
#status{margin:12px 0;color:#9fc4d4;font-size:14px;min-height:20px}
.item{display:block;width:100%;text-align:left;margin:8px 0;padding:12px;background:#16232f;border:1px solid #2b4354;border-radius:10px;color:#e8f1f5}
.item b{display:block;font-size:17px}
.item span{display:block;font-size:13px;color:#9fb2c0;margin-top:4px}
</style></head><body>
<h1>设置高德导航目的地</h1>
<div class="row"><input id="q" placeholder="输入中文地名或地址，如：北京南站" autofocus onkeydown="if(event.key==='Enter')search()"><button onclick="search()">搜索</button></div>
<div id="status">用手机输入法输入中文地名，点选搜索结果即可。</div>
<div id="list"></div>
<script>
let results=[];
function status(t){document.getElementById('status').textContent=t;}
async function search(){
  const q=document.getElementById('q').value.trim();
  if(!q){status('请输入地名');return;}
  status('搜索中…');document.getElementById('list').innerHTML='';
  try{
    const r=await fetch('/search?q='+encodeURIComponent(q));
    const d=await r.json();
    if(!d.ok){status('搜索失败：'+d.error);return;}
    results=d.results||[];
    if(!results.length){status('没有找到结果，换个关键词试试');return;}
    status('找到 '+results.length+' 个结果，点选一个设为目的地');
    for(let i=0;i<results.length;i++){
      const p=results[i], b=document.createElement('button');
      b.className='item';
      const t=document.createElement('b');t.textContent=p.name;b.appendChild(t);
      const a=document.createElement('span');a.textContent=(p.district||'')+(p.address?(' '+p.address):'');b.appendChild(a);
      b.onclick=()=>setDest(i);document.getElementById('list').appendChild(b);
    }
  }catch(e){status('请求失败：'+e);}
}
async function setDest(i){
  const p=results[i];
  status('设置中…');
  try{
    const r=await fetch('/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(p)});
    const d=await r.json();
    status(d.ok?('已设为目的地：'+p.name):('设置失败：'+d.error));
  }catch(e){status('请求失败：'+e);}
}
</script></body></html>
"""


def _web_param(key: str, default: str = "") -> str:
  try:
    value = Params().get(key, encoding="utf-8")
    if isinstance(value, bytes):
      value = value.decode("utf-8", "replace")
    return value if value else default
  except Exception:
    return default


class _NavWebHandler(BaseHTTPRequestHandler):
  def log_message(self, fmt, *args):
    pass

  def _send_bytes(self, code: int, body: bytes, ctype: str):
    try:
      self.send_response(code)
      self.send_header("Content-Type", ctype)
      self.send_header("Content-Length", str(len(body)))
      self.send_header("Cache-Control", "no-store")
      self.end_headers()
      self.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
      pass

  def _send_json(self, payload: dict, code: int = 200):
    self._send_bytes(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                     "application/json; charset=utf-8")

  def do_GET(self):
    parsed = urlparse(self.path)
    if parsed.path in ("/", "/index.html"):
      self._send_bytes(200, WEB_HTML.encode("utf-8"), "text/html; charset=utf-8")
      return
    if parsed.path == "/search":
      query = (parse_qs(parsed.query).get("q") or [""])[0].strip()
      if not query:
        self._send_json({"ok": False, "error": "empty query"})
        return
      key = _web_param("NavAmapKey")
      if not key.strip():
        self._send_json({"ok": False, "error": "AMap key not set"})
        return
      try:
        results = search_places(key, query)
        self._send_json({"ok": True, "results": results[:8]})
      except Exception as e:
        cloudlog.warning(f"navd: web place search failed: {e}")
        self._send_json({"ok": False, "error": str(e)})
      return
    self._send_json({"ok": False, "error": "not found"}, 404)

  def do_POST(self):
    if urlparse(self.path).path != "/set":
      self._send_json({"ok": False, "error": "not found"}, 404)
      return
    try:
      length = int(self.headers.get("Content-Length", "0") or 0)
      if length <= 0 or length > 8192:
        raise ValueError("bad length")
      data = json.loads(self.rfile.read(length).decode("utf-8"))
      lon, lat, name = validate_web_destination(data)
    except Exception as e:
      self._send_json({"ok": False, "error": str(e)})
      return
    try:
      Params().put("NavDestination", json.dumps({"lon": lon, "lat": lat, "name": name}, ensure_ascii=False))
      # Reset any cached text-query resolution in the main loop on next step.
      self._send_json({"ok": True, "name": name, "lon": lon, "lat": lat})
    except Exception as e:
      self._send_json({"ok": False, "error": str(e)})


class _NavHTTPServer(ThreadingHTTPServer):
  daemon_threads = True
  allow_reuse_address = True


def start_web_server(port: int = WEB_PORT) -> ThreadingHTTPServer | None:
  """Start the phone/PC Chinese place-name input page in a daemon thread."""
  try:
    server = _NavHTTPServer(("0.0.0.0", port), _NavWebHandler)
  except OSError as e:
    cloudlog.warning(f"navd: web input server not started on {port}: {e}")
    return None
  thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
  thread.start()
  cloudlog.info(f"navd: phone/PC destination input on http://0.0.0.0:{port}")
  return server


def _parse_polyline(text: str) -> list[tuple[float, float]]:
  """AMap v5 polyline is 'lon,lat;lon,lat;...' in GCJ-02."""
  points = []
  for item in (text or "").split(";"):
    parts = item.strip().split(",")
    if len(parts) >= 2:
      lon, lat = _num(parts[0], 999), _num(parts[1], 999)
      if -180 <= lon <= 180 and -90 <= lat <= 90:
        points.append(gcj_to_wgs(lon, lat))
  return points


def _distance_to_route(lon: float, lat: float, route: list[tuple[float, float]]) -> float:
  if not route:
    return 1e9
  step = max(1, len(route) // 120)
  return min(_haversine_m(lon, lat, rlon, rlat) for rlon, rlat in route[::step])


def _step_speed_limit_kph(step: dict, navi: dict) -> float:
  """Extract a km/h speed limit from an AMap step if the response has one.

  AMap Web Service v5 documents road_name/instruction but not a speed limit;
  some responses/editions include speed_limit (or speedLimit) in the step or
  its navi object, so accept those defensively and validate the range.
  """
  for source in (step, navi):
    if not isinstance(source, dict):
      continue
    for key in ("speed_limit", "speedLimit", "maxspeed", "max_speed"):
      raw = source.get(key)
      if isinstance(raw, dict):
        raw = raw.get("speed_limit") or raw.get("speedLimit") or raw.get("speed") or raw.get("value")
      if raw is None or raw == "":
        continue
      value = _num(raw, -1.0)
      if 5.0 <= value <= 200.0:
        return value
  return 0.0


def parse_amap_response(payload: dict) -> dict:
  """Extract normalized route/steps/navInstruction fields from AMap v5 JSON."""
  if str(payload.get("status")) != "1":
    raise RuntimeError(f"AMap error: {payload.get('info', payload.get('errcode', 'unknown'))}")
  routes = payload.get("route", {}).get("paths", [])
  if not routes:
    raise RuntimeError("AMap returned no driving paths")
  path = routes[0]
  steps = path.get("steps", [])
  if not steps:
    raise RuntimeError("AMap returned no steps")
  distance_m = _num(path.get("distance"))
  cost = path.get("cost", {})
  duration_s = _num(cost.get("duration")) if isinstance(cost, dict) else 0.0
  traffic_lights = _num(path.get("traffic_lights"))

  coords: list[tuple[float, float]] = []
  maneuvers: list[dict] = []
  first = steps[0]
  for step in steps:
    polyline = step.get("polyline", "")
    if isinstance(polyline, str):
      coords.extend(_parse_polyline(polyline))
    elif isinstance(polyline, list):
      for seg in polyline:
        coords.extend(_parse_polyline(str(seg)))
    navi = step.get("navi") or {}
    action = str(navi.get("action") or step.get("assistant_action") or "")
    step_dist = _num(step.get("step_distance"))
    maneuvers.append({
      "distance": step_dist,
      "type": action,
      "modifier": str(navi.get("assistant_action") or ""),
      "instruction": str(step.get("instruction") or ""),
      "road_name": str(step.get("road_name") or ""),
      "speed_limit_kph": _step_speed_limit_kph(step, navi),
      "traffic_lights": _num(step.get("traffic_lights")),
      # Index into the combined polyline where this step ends, used to
      # advance the turn-by-turn instruction as the car moves.
      "end_idx": len(coords),
    })

  first_navi = first.get("navi") or {}
  return {
    "distance_m": distance_m,
    "duration_s": duration_s,
    "traffic_lights": traffic_lights,
    "coords": coords,
    "maneuvers": maneuvers,
    "maneuver_primary": str(first.get("instruction") or ""),
    "maneuver_secondary": str(first.get("road_name") or ""),
    "maneuver_distance": _num(first.get("step_distance")),
    "maneuver_type": str(first_navi.get("action") or ""),
    "maneuver_modifier": str(first_navi.get("assistant_action") or ""),
  }


def request_route(key: str, origin: tuple[float, float], destination: tuple[float, float]) -> dict:
  og_lon, og_lat = wgs_to_gcj(origin[0], origin[1])
  params = {
    "key": key,
    "origin": f"{og_lon:.6f},{og_lat:.6f}",
    "destination": f"{destination[0]:.6f},{destination[1]:.6f}",
    # Only documented AMap v5 show_fields classes: basic fields (steps,
    # instruction, road_name, step_distance) are always returned; cost gives
    # duration, navi gives action/assistant_action, polyline gives geometry.
    "show_fields": "cost,navi,polyline",
    "output": "json",
  }
  resp = requests.get(AMAP_URL, params=params, timeout=HTTP_TIMEOUT)
  resp.raise_for_status()
  return parse_amap_response(resp.json())


class Navd:
  def __init__(self):
    self.params = Params()
    self.pm = messaging.PubMaster(["navInstruction", "navRoute"])
    self.sm = messaging.SubMaster(["gpsLocationExternal", "carState", "deviceState"])
    self.route: dict | None = None
    self.route_coords: list[tuple[float, float]] = []
    self.route_cum: list[float] = []
    self.route_total_m = 0.0
    self.progress_idx = 0
    self.have_progress = False
    self.dest_name = ""
    self.last_gps: tuple[float, float] | None = None
    self.last_request_ts = 0.0
    self.last_request_key = ("", "")
    self.last_publish_ts = 0.0
    self.failures = 0
    self.offroute_since: float | None = None
    self.started_ts = time.monotonic()
    # Text place-name destinations (NavDestination = "北京南站" / {"name": ...})
    self._query_raw: str | None = None
    self._resolved_dest: tuple[float, float, str] | None = None
    self._place_fail_ts = 0.0
    self._place_failures = 0
    self._dest_key_seen: tuple[float, float] | None = None
    # UI-facing current road / speed limit (written only when changed)
    self._last_road_param: str | None = None
    self._last_speed_param: str | None = None
    self._cached_gps: tuple[float, float, float] | None = self._load_gps_cache()
    self._last_cache_write = 0.0

  def _load_gps_cache(self) -> tuple[float, float, float] | None:
    try:
      with open(GPS_CACHE_PATH, "r", encoding="utf-8") as f:
        d = json.load(f)
      lon, lat, ts = float(d["lon"]), float(d["lat"]), float(d["ts"])
      if (-180 <= lon <= 180 and -90 <= lat <= 90 and
          (abs(lon) > 1e-6 or abs(lat) > 1e-6) and time.time() - ts <= GPS_CACHE_MAX_AGE):
        return lon, lat, ts
    except Exception:
      pass
    return None

  def _save_gps_cache(self, lon: float, lat: float) -> None:
    now = time.time()
    if self._cached_gps is not None and now - self._last_cache_write < 30.0:
      return
    try:
      os.makedirs(os.path.dirname(GPS_CACHE_PATH), exist_ok=True)
      tmp = GPS_CACHE_PATH + ".tmp"
      with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"lon": lon, "lat": lat, "ts": now}, f)
      os.replace(tmp, GPS_CACHE_PATH)
      self._cached_gps = (lon, lat, now)
      self._last_cache_write = now
    except Exception as e:
      cloudlog.debug(f"navd: GPS cache write failed: {e}")

  def _gps(self) -> tuple[float, float, bool]:
    try:
      gps = self.sm["gpsLocationExternal"]
      if self.sm.valid["gpsLocationExternal"] and gps.latitude and gps.longitude:
        lon, lat = float(gps.longitude), float(gps.latitude)
        self._save_gps_cache(lon, lat)
        return lon, lat, True
    except Exception:
      pass
    # Ignition off: ubloxd stops, so fall back to the last valid GPS fix
    # to allow a destination to be entered and previewed while parked.
    c = self._cached_gps or self._load_gps_cache()
    if c is not None and time.time() - c[2] <= GPS_CACHE_MAX_AGE:
      self._cached_gps = c
      return c[0], c[1], True
    return 0.0, 0.0, False

  def _car_moving(self) -> bool:
    try:
      return bool(self.sm["deviceState"].started and float(self.sm["carState"].vEgo) > 0.3)
    except Exception:
      return False

  def _should_request(self, origin, dest, now: float) -> bool:
    if self.route is None:
      return True
    if now - self.last_request_ts >= RECALC_INTERVAL and self._car_moving():
      return True
    if self.offroute_since is not None and now - self.offroute_since >= OFFROUTE_CONFIRM_S:
      return True
    return False

  def _build_progress(self) -> None:
    """Pre-compute cumulative distances along the route polyline."""
    coords = self.route["coords"] if self.route else []
    cum = [0.0] * len(coords)
    for i in range(1, len(coords)):
      cum[i] = cum[i - 1] + _haversine_m(coords[i - 1][0], coords[i - 1][1], coords[i][0], coords[i][1])
    self.route_cum = cum
    self.route_total_m = cum[-1] if cum else 0.0
    self.progress_idx = 0
    self.have_progress = False

  def _nearest_index(self, lon: float, lat: float) -> int:
    coords = self.route["coords"] if self.route else []
    n = len(coords)
    if n == 0:
      return 0
    start = max(0, min(self.progress_idx - 5, n - 1))
    end = min(n, start + PROGRESS_WINDOW)
    best_i, best_d = start, 1e18
    for i in range(start, end):
      d = _haversine_m(lon, lat, coords[i][0], coords[i][1])
      if d < best_d:
        best_d, best_i = d, i
    if best_d > 80.0:
      # GPS jumped (tunnel, long stop, off-route): rescan the whole route.
      for i in range(n):
        d = _haversine_m(lon, lat, coords[i][0], coords[i][1])
        if d < best_d:
          best_d, best_i = d, i
    return best_i

  def _progress(self) -> dict:
    """Current-step guidance derived from GPS progress along the route."""
    r = self.route
    if r is None:
      return {}
    coords = r["coords"]
    maneuvers = r.get("maneuvers", [])
    total_m = self.route_total_m
    total_dur = float(r.get("duration_s", 0.0))
    d_now = 0.0
    idx = 0
    if coords and self.route_cum and self.last_gps is not None and self.have_progress:
      lon, lat = self.last_gps
      idx = max(self._nearest_index(lon, lat), self.progress_idx)
      self.progress_idx = idx
      d_now = min(self.route_cum[idx] + _haversine_m(lon, lat, coords[idx][0], coords[idx][1]), total_m)

    cur = len(maneuvers) - 1 if maneuvers else -1
    for i, m in enumerate(maneuvers):
      if idx < int(m.get("end_idx", len(coords) or 1)):
        cur = i
        break
    active = maneuvers[cur] if 0 <= cur < len(maneuvers) else {}

    if self.have_progress and total_m > 0:
      remaining_m = max(0.0, total_m - d_now)
      remaining_s = total_dur * (remaining_m / total_m)
    else:
      remaining_m = max(0.0, float(r.get("distance_m", 0.0)) or total_m)
      remaining_s = total_dur

    if self.have_progress and 0 <= cur < len(maneuvers):
      end_idx = int(active.get("end_idx", len(coords)))
      if self.route_cum and 0 < end_idx <= len(self.route_cum):
        step_remaining = max(0.0, self.route_cum[end_idx - 1] - d_now)
      else:
        step_remaining = float(active.get("distance", 0.0))
    else:
      step_remaining = float(active.get("distance", 0.0))

    action = str(active.get("type") or "")
    assistant = str(active.get("modifier") or "")
    road = str(active.get("road_name") or "")
    speed_limit_kph = float(active.get("speed_limit_kph", 0.0) or 0.0)
    next_road = ""
    if 0 <= cur + 1 < len(maneuvers):
      next_road = str(maneuvers[cur + 1].get("road_name") or "")

    if remaining_m <= ARRIVE_RADIUS_M:
      primary = "到达目的地"
      secondary = self.dest_name
      mtype, mmod = "到达", ""
      step_remaining = 0.0
      road = ""
      speed_limit_kph = 0.0
    elif action:
      # Short action for the big HUD line (e.g. 右转), next road as subtitle.
      primary = action
      if next_road and next_road != road:
        secondary = f"进入{next_road}"
      elif assistant:
        secondary = assistant
      else:
        secondary = road
      mtype, mmod = action, assistant
    else:
      primary = str(active.get("instruction") or r.get("maneuver_primary") or "")
      secondary = road or assistant or (f"进入{next_road}" if next_road else "")
      mtype = str(r.get("maneuver_type") or "")
      mmod = str(r.get("maneuver_modifier") or "")
    if not primary:
      primary = str(r.get("maneuver_primary") or "")
    if not secondary:
      secondary = str(r.get("maneuver_secondary") or "")

    return {
      "primary": primary,
      "secondary": secondary,
      "type": mtype,
      "modifier": mmod,
      "step_distance": max(0.0, step_remaining),
      "remaining_m": max(0.0, remaining_m),
      "remaining_s": max(0.0, remaining_s),
      "step_index": cur,
      "road_name": road,
      "speed_limit_kph": max(0.0, speed_limit_kph),
    }

  def _fetch(self, key: str, origin, dest, now: float) -> bool:
    okey = (round(origin[0], 3), round(origin[1], 3))
    dkey = (round(dest[0], 4), round(dest[1], 4))
    if self.last_request_key == (okey, dkey) and now - self.last_request_ts < DEDUP_INTERVAL:
      return False
    self.last_request_key = (okey, dkey)
    self.last_request_ts = now
    try:
      self.route = request_route(key, origin, dest)
      coords = self.route["coords"]
      step = max(1, len(coords) // MAX_ROUTE_POINTS)
      self.route_coords = coords[::step]
      self._build_progress()
      self.failures = 0
      self.offroute_since = None
      self._publish_route()
      return True
    except Exception as e:
      self.failures += 1
      cloudlog.warning(f"navd: AMap request failed ({self.failures}): {e}")
      self.last_request_ts = now + BACKOFFS[min(self.failures - 1, len(BACKOFFS) - 1)]
      return False

  def _publish_route(self):
    msg = messaging.new_message("navRoute")
    # capnp Python lists must be sized with init() before element assignment
    msg.valid = True
    pts = msg.navRoute.init("coordinates", len(self.route_coords))
    for i, (lon, lat) in enumerate(self.route_coords):
      pts[i].longitude = float(lon)
      pts[i].latitude = float(lat)
    self.pm.send("navRoute", msg)

  def _publish_aux_params(self, road: str, speed_kph: float):
    """Push AMap current road name / speed limit for UI + card consumers.

    Params are only written on change (not every 1 Hz publish) to avoid
    unnecessary flash writes.
    """
    road_text = str(road or "").strip()[:64]
    speed_text = str(int(round(float(speed_kph)))) if float(speed_kph) > 0.5 else ""
    try:
      if road_text != self._last_road_param:
        self._last_road_param = road_text
        self.params.put("NavRoadName", road_text)
    except Exception as e:
      cloudlog.debug(f"navd: NavRoadName update failed: {e}")
    try:
      if speed_text != self._last_speed_param:
        self._last_speed_param = speed_text
        self.params.put("NavSpeedLimit", speed_text)
    except Exception as e:
      cloudlog.debug(f"navd: NavSpeedLimit update failed: {e}")

  def _publish_empty_instruction(self):
    """Clear stale guidance/limit when routing is inactive or has arrived."""
    msg = messaging.new_message("navInstruction")
    msg.valid = True
    ni = msg.navInstruction
    ni.maneuverPrimaryText = ""
    ni.maneuverSecondaryText = ""
    ni.maneuverDistance = 0.0
    ni.maneuverType = ""
    ni.maneuverModifier = ""
    ni.distanceRemaining = 0.0
    ni.timeRemaining = 0.0
    ni.speedLimit = 0.0
    self.pm.send("navInstruction", msg)

  def _publish_instruction(self):
    r = self.route
    if r is None:
      self._publish_aux_params("", 0.0)
      return
    prog = self._progress()
    speed_limit_kph = float(prog.get("speed_limit_kph", 0.0) or 0.0)
    msg = messaging.new_message("navInstruction")
    msg.valid = True
    ni = msg.navInstruction
    ni.maneuverPrimaryText = prog.get("primary", str(r.get("maneuver_primary") or ""))
    ni.maneuverSecondaryText = prog.get("secondary", str(r.get("maneuver_secondary") or ""))
    ni.maneuverDistance = float(prog.get("step_distance", r.get("maneuver_distance", 0.0)))
    ni.maneuverType = prog.get("type", str(r.get("maneuver_type") or ""))
    ni.maneuverModifier = prog.get("modifier", str(r.get("maneuver_modifier") or ""))
    ni.distanceRemaining = float(prog.get("remaining_m", r.get("distance_m", 0.0)))
    ni.timeRemaining = float(prog.get("remaining_s", r.get("duration_s", 0.0)))
    # navInstruction.speedLimit is m/s; AMap's limit is km/h.
    ni.speedLimit = speed_limit_kph / 3.6 if speed_limit_kph > 0.0 else 0.0
    all_maneuvers = r["maneuvers"]
    if all_maneuvers:
      maneuvers = ni.init("allManeuvers", len(all_maneuvers))
      for i, m in enumerate(all_maneuvers):
        maneuvers[i].distance = float(m["distance"])
        maneuvers[i].type = m["type"]
        maneuvers[i].modifier = m["modifier"]
    self.pm.send("navInstruction", msg)
    self._publish_aux_params(str(prog.get("road_name") or ""), speed_limit_kph)

  def step(self) -> float:
    """One control iteration; returns suggested sleep interval."""
    self.sm.update(0)
    now = time.monotonic()
    try:
      enabled = bool(self.params.get_bool("OnlineNavigationEnabled"))
      key = self.params.get("NavAmapKey", encoding="utf-8") or ""
      if isinstance(key, bytes):
        key = key.decode("utf-8", "replace")
      dest_raw = self.params.get("NavDestination", encoding="utf-8")
      if isinstance(dest_raw, bytes):
        dest_raw = dest_raw.decode("utf-8", "replace")
    except Exception:
      enabled, key, dest_raw = False, "", None

    req = _decode_destination_request(dest_raw)
    dest = None
    if req is not None and "query" in req:
      query = req["query"]
      if dest_raw != self._query_raw:
        self._query_raw = dest_raw
        self._resolved_dest = None
        self._place_fail_ts = 0.0
        self._place_failures = 0
        self.last_request_ts = 0.0
        self.last_request_key = ("", "")
        self.offroute_since = None
      if enabled and key.strip() and self._resolved_dest is None and now >= self._place_fail_ts:
        try:
          results = search_places(key.strip(), query)
        except Exception as e:
          self._place_failures += 1
          delay = BACKOFFS[min(self._place_failures - 1, len(BACKOFFS) - 1)]
          self._place_fail_ts = now + delay
          cloudlog.warning(f"navd: AMap place resolve failed ({self._place_failures}): {e}")
        else:
          if results:
            first = results[0]
            self._resolved_dest = (float(first["lon"]), float(first["lat"]),
                                   str(first.get("name") or query))
            self._place_failures = 0
            self._place_fail_ts = 0.0
            cloudlog.info(f"navd: resolved place '{query}' -> {self._resolved_dest[2]} "
                          f"({self._resolved_dest[0]:.6f},{self._resolved_dest[1]:.6f})")
          else:
            self._place_failures += 1
            delay = BACKOFFS[min(self._place_failures - 1, len(BACKOFFS) - 1)]
            self._place_fail_ts = now + delay
            cloudlog.warning(f"navd: no AMap place result for '{query}'")
      dest = self._resolved_dest
    else:
      self._query_raw = None
      self._resolved_dest = None
      dest = (req["lon"], req["lat"], req["name"]) if req is not None else None

    if not enabled or not key.strip() or dest is None:
      self.route = None
      self.route_coords = []
      self.route_cum = []
      self.route_total_m = 0.0
      self.progress_idx = 0
      self.have_progress = False
      self.last_gps = None
      self.offroute_since = None
      self.last_request_ts = 0.0
      self.last_request_key = ("", "")
      self._publish_aux_params("", 0.0)
      if now - self.last_publish_ts >= PUBLISH_INTERVAL:
        self.last_publish_ts = now
        self._publish_empty_instruction()
      return 1.0
    self.dest_name = dest[2]

    dest_key = (round(dest[0], 4), round(dest[1], 4))
    if dest_key != self._dest_key_seen:
      # New destination (coordinate or resolved place name): drop the old
      # route immediately and request the new one on the next GPS fix.
      self._dest_key_seen = dest_key
      self.route = None
      self.route_coords = []
      self.route_cum = []
      self.route_total_m = 0.0
      self.progress_idx = 0
      self.have_progress = False
      self.offroute_since = None
      self.last_request_key = ("", "")
      self.last_request_ts = 0.0
      self._publish_aux_params("", 0.0)

    lon, lat, has_gps = self._gps()
    if has_gps:
      self.last_gps = (lon, lat)

    if self.route is not None and has_gps:
      # Track progress as soon as the route exists, even while stopped.
      self.have_progress = True
      if self.route_coords:
        off = _distance_to_route(lon, lat, self.route_coords) > OFFROUTE_M
        if off and self._car_moving():
          if self.offroute_since is None:
            self.offroute_since = now
        else:
          self.offroute_since = None

    if has_gps and now >= self.last_request_ts:
      # First route is requested even while parked, so guidance is already
      # on screen before pulling away; periodic recalculation only while moving.
      if self.route is None or (self._car_moving() and self._should_request((lon, lat), dest[:2], now)):
        self._fetch(key.strip(), (lon, lat), dest[:2], now)

    if now - self.last_publish_ts >= PUBLISH_INTERVAL:
      self.last_publish_ts = now
      if self.route is None:
        self._publish_aux_params("", 0.0)
        self._publish_empty_instruction()
      else:
        self._publish_instruction()
    return 0.5


def main():
  if not PC:
    try:
      os.nice(10)  # Never compete with driving processes on comma 3
    except OSError:
      pass
  navd = Navd()
  cloudlog.info("navd started (AMap Web Service v5)")
  try:
    start_web_server(WEB_PORT)
  except Exception as e:
    cloudlog.warning(f"navd: web input server error: {e}")
  while True:
    try:
      time.sleep(navd.step())
    except KeyboardInterrupt:
      break
    except Exception as e:
      cloudlog.exception(f"navd error: {e}")
      time.sleep(2.0)


if __name__ == "__main__":
  main()
