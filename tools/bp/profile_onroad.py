#!/usr/bin/env python3
"""Summarize BluePilot UI startup / render profiling from swaglog output.

Enable on device (Settings -> Debug -> Startup Profiling / Render Profiling,
or params BPStartupProfile=1 / BPRenderProfile=1, or env BP_STARTUP_PROFILE=1
/ BP_RENDER_PROFILE=1), drive for a while, then run this script on the device
or copy the log file to a PC:

  python3 tools/bp/profile_onroad.py                    # auto-detect /data/logs/swaglog*
  python3 tools/bp/profile_onroad.py --log /path/to/log
  python3 tools/bp/profile_onroad.py --log log.txt --json out.json

Looked-for log lines:
  BP_STARTUP_PROFILE <label>: <ms> ms
  BP_RENDER_PROFILE avg=<ms> ms max=<ms> ms frames=<n> fps=<f> idle=<bool> top_only=<bool>
  BP_UI [<component>] ...        (only when BPUIDebugLog is enabled)
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

STARTUP_RE = re.compile(r"BP_STARTUP_PROFILE\s+([^:]+):\s*([0-9.]+)\s*ms")
RENDER_RE = re.compile(
  r"BP_RENDER_PROFILE\s+avg=([0-9.]+)\s*ms\s+max=([0-9.]+)\s*ms\s+frames=(\d+)\s+fps=([0-9.]+)\s+idle=(\w+)\s+top_only=(\w+)"
)
UI_DEBUG_RE = re.compile(r"BP_UI\s+(\[[^\]]+\])\s*(.*)")


def auto_logs() -> list[str]:
  candidates = sorted(glob.glob("/data/logs/swaglog*")) + sorted(glob.glob("/data/logs/swaglog.log*"))
  candidates += sorted(glob.glob("/data/logs/ui/swaglog*"))
  # prefer plain text files / newest first
  files = [p for p in candidates if os.path.isfile(p)]
  files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
  return files[:4]


def summarize(paths: list[str]) -> dict:
  startup: dict[str, list[float]] = {}
  render: list[dict] = []
  ui_events = 0
  for path in paths:
    try:
      with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
          m = STARTUP_RE.search(line)
          if m:
            startup.setdefault(m.group(1).strip(), []).append(float(m.group(2)))
            continue
          m = RENDER_RE.search(line)
          if m:
            render.append({
              "avg_ms": float(m.group(1)),
              "max_ms": float(m.group(2)),
              "frames": int(m.group(3)),
              "fps": float(m.group(4)),
              "idle": m.group(5) == "True",
              "top_only": m.group(6) == "True",
            })
            continue
          if UI_DEBUG_RE.search(line):
            ui_events += 1
    except OSError as e:
      print(f"warning: cannot read {path}: {e}", file=sys.stderr)
  summary = {
    "files": paths,
    "startup": {},
    "render": {},
    "ui_debug_lines": ui_events,
  }
  for label, values in sorted(startup.items()):
    summary["startup"][label] = {
      "count": len(values),
      "avg_ms": round(sum(values) / len(values), 1),
      "max_ms": round(max(values), 1),
      "last_ms": round(values[-1], 1),
    }
  active = [r for r in render if not r["idle"]]
  if render:
    avgs = [r["avg_ms"] for r in active] or [r["avg_ms"] for r in render]
    fps = [r["fps"] for r in active] or [r["fps"] for r in render]
    summary["render"] = {
      "samples": len(render),
      "active_samples": len(active),
      "avg_ms": round(sum(avgs) / len(avgs), 2),
      "worst_avg_ms": round(max(avgs), 2),
      "worst_frame_ms": round(max(r["max_ms"] for r in render), 2),
      "avg_fps": round(sum(fps) / len(fps), 1),
      "min_fps": round(min(fps), 1),
    }
  return summary


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--log", action="append", default=[], help="log file(s) to read (repeatable)")
  parser.add_argument("--json", default="", help="write JSON summary to this path")
  args = parser.parse_args(argv)

  paths = args.log or auto_logs()
  if not paths:
    print("No swaglog files found. Pass --log /path/to/log (enable BPStartupProfile / BPRenderProfile first).")
    return 2
  summary = summarize(paths)
  print("Files:")
  for p in paths:
    print(" ", p)
  if summary["startup"]:
    print("\nStartup profile (ms):")
    for label, s in summary["startup"].items():
      print(f"  {label:<24} avg={s['avg_ms']:>8}  max={s['max_ms']:>8}  last={s['last_ms']:>8}  n={s['count']}")
  else:
    print("\nNo BP_STARTUP_PROFILE lines found (enable BPStartupProfile).")
  if summary["render"]:
    r = summary["render"]
    print("\nRender profile:")
    print(f"  samples={r['samples']} active={r['active_samples']} "
          f"avg={r['avg_ms']} ms worst_avg={r['worst_avg_ms']} ms worst_frame={r['worst_frame_ms']} ms "
          f"avg_fps={r['avg_fps']} min_fps={r['min_fps']}")
  else:
    print("\nNo BP_RENDER_PROFILE lines found (enable BPRenderProfile).")
  if summary["ui_debug_lines"]:
    print(f"\nBP_UI debug lines: {summary['ui_debug_lines']} (BPUIDebugLog enabled)")
  if args.json:
    with open(args.json, "w", encoding="utf-8") as f:
      json.dump(summary, f, indent=2)
    print("JSON written to", args.json)
  return 0


if __name__ == "__main__":
  sys.exit(main())
