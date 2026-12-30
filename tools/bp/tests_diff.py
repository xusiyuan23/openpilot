#!/usr/bin/env python3
"""Screenshot diff regression (bp-7.1 tests/diff style, pure stdlib + Pillow optional).

Compares every PNG in --current against the same-named PNG in --baseline and
reports mean absolute pixel difference plus the ratio of changed pixels.
Exits non-zero when any image exceeds the threshold, so it can be used in CI
or before/after a UI change.

Usage:
  python3 tools/bp/tests_diff.py --baseline shots/before --current shots/after
  python3 tools/bp/tests_diff.py --baseline a --current b --threshold 2.0 --out report.json --diff-dir diffs
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import zlib


def _read_png(path: str):
  """Return (width, height, channels, bytes) for 8-bit non-interlaced PNG."""
  try:
    from PIL import Image  # type: ignore
    with Image.open(path) as im:
      rgb = im.convert("RGB")
      return rgb.width, rgb.height, 3, rgb.tobytes()
  except Exception:
    pass
  with open(path, "rb") as f:
    data = f.read()
  if data[:8] != b"\x89PNG\r\n\x1a\n":
    raise ValueError(f"not a PNG: {path}")
  pos = 8
  width = height = bit_depth = color_type = None
  idat = bytearray()
  while pos < len(data):
    length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
    chunk = data[pos + 8:pos + 8 + length]
    pos += 12 + length
    if ctype == b"IHDR":
      width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
      if bit_depth != 8 or interlace != 0 or color_type not in (2, 6):
        raise ValueError("unsupported PNG (need 8-bit RGB/RGBA, non-interlaced)")
    elif ctype == b"IDAT":
      idat.extend(chunk)
    elif ctype == b"IEND":
      break
  channels = 4 if color_type == 6 else 3
  raw = zlib.decompress(bytes(idat))
  stride = width * channels
  out = bytearray(width * height * 3)
  prev = bytearray(stride)
  src = 0
  for y in range(height):
    filt = raw[src]
    src += 1
    line = bytearray(raw[src:src + stride])
    src += stride
    if filt == 1:
      for i in range(channels, stride):
        line[i] = (line[i] + line[i - channels]) & 0xFF
    elif filt == 2:
      for i in range(stride):
        line[i] = (line[i] + prev[i]) & 0xFF
    elif filt == 3:
      for i in range(stride):
        a = line[i - channels] if i >= channels else 0
        line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
    elif filt == 4:
      for i in range(stride):
        a = line[i - channels] if i >= channels else 0
        b = prev[i]
        c = prev[i - channels] if i >= channels else 0
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
        line[i] = (line[i] + pr) & 0xFF
    prev = line
    row_out = y * width * 3
    if channels == 3:
      out[row_out:row_out + width * 3] = line
    else:
      for x in range(width):
        s = x * 4
        d = row_out + x * 3
        out[d:d + 3] = line[s:s + 3]
  return width, height, 3, bytes(out)


def _write_diff_png(path: str, w: int, h: int, base, cur) -> None:
  """Save an amplified difference image (white = identical, red = changed)."""
  rows = bytearray()
  for y in range(h):
    rows.append(0)
    off = y * w * 3
    for x in range(w * 3):
      d = abs(base[off + x] - cur[off + x])
      rows.append(min(255, 255 - d * 3))
  def chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
  ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
  with open(path, "wb") as f:
    f.write(b"\x89PNG\r\n\x1a\n")
    f.write(chunk(b"IHDR", ihdr))
    f.write(chunk(b"IDAT", zlib.compress(bytes(rows), 6)))
    f.write(chunk(b"IEND", b""))


def compare(base_path: str, cur_path: str, changed_threshold: int = 8):
  bw, bh, bc, bdata = _read_png(base_path)
  cw, ch, cc, cdata = _read_png(cur_path)
  if (bw, bh) != (cw, ch):
    return {"error": f"size mismatch {bw}x{bh} vs {cw}x{ch}", "mean_diff": 255.0, "changed_ratio": 1.0}
  total = bw * bh * 3
  if bc != 3:
    raise ValueError("expected RGB")
  sum_diff = 0
  changed_px = 0
  for p in range(0, total, 3):
    d0 = abs(bdata[p] - cdata[p])
    d1 = abs(bdata[p + 1] - cdata[p + 1])
    d2 = abs(bdata[p + 2] - cdata[p + 2])
    sum_diff += d0 + d1 + d2
    if max(d0, d1, d2) > changed_threshold:
      changed_px += 1
  pixels = bw * bh
  return {
    "width": bw,
    "height": bh,
    "mean_diff": round(sum_diff / total, 4),
    "changed_ratio": round(changed_px / pixels, 6),
    "_base": bdata,
    "_cur": cdata,
  }


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--baseline", required=True, help="directory with reference PNGs")
  parser.add_argument("--current", required=True, help="directory with new PNGs")
  parser.add_argument("--threshold", type=float, default=1.0, help="max mean abs diff (0-255)")
  parser.add_argument("--changed-threshold", type=int, default=12, help="per-pixel channel delta counted as changed")
  parser.add_argument("--out", default="", help="optional JSON report path")
  parser.add_argument("--diff-dir", default="", help="optional directory to write diff PNGs into")
  args = parser.parse_args(argv)

  names = sorted(f for f in os.listdir(args.current) if f.lower().endswith(".png"))
  report = {"threshold": args.threshold, "images": {}, "failed": []}
  if not names:
    print("No PNG files found in", args.current)
    return 2
  for name in names:
    cur_path = os.path.join(args.current, name)
    base_path = os.path.join(args.baseline, name)
    if not os.path.isfile(base_path):
      report["images"][name] = {"error": "missing baseline"}
      report["failed"].append(name)
      print(f"MISSING {name}")
      continue
    res = compare(base_path, cur_path, args.changed_threshold)
    base_data = res.pop("_base", None)
    cur_data = res.pop("_cur", None)
    ok = "error" not in res and res["mean_diff"] <= args.threshold
    res["ok"] = ok
    report["images"][name] = res
    if not ok:
      report["failed"].append(name)
    print(f"{'PASS' if ok else 'FAIL'} {name} "
          f"mean_diff={res.get('mean_diff')} changed={res.get('changed_ratio')}")
    if args.diff_dir and base_data is not None and not ok:
      os.makedirs(args.diff_dir, exist_ok=True)
      _write_diff_png(os.path.join(args.diff_dir, name), res["width"], res["height"], base_data, cur_data)

  if args.out:
    with open(args.out, "w", encoding="utf-8") as f:
      json.dump(report, f, indent=2)
  print(f"\n{len(names) - len(report['failed'])}/{len(names)} images within threshold")
  return 0 if not report["failed"] else 1


if __name__ == "__main__":
  sys.exit(main())
