"""BluePilot background helper resource policy.

Layers, from hardest to softest:
  1. BLOCK (manager.py) decides whether an auxiliary process runs at all.
  2. Affinity / nice / ionice / oom_score_adj (always on by default): pin the
     auxiliary group to the little cores and lower its CPU/IO priority.
  3. Optional cgroup backend (auto-detected v2 or v1): cpuset, CPU quota,
     CPU/IO weight and a soft memory limit. Applied only when a usable cgroup
     hierarchy is found; otherwise layers 1-2 still work.

Core driving / display / logging processes are never in the auxiliary list.
All settings are environment variables (defaults mirror launch_env.sh):
  BP_BG_LIMIT=1            0 disables the whole policy (rollback switch)
  BP_BG_PROCS=...          comma separated override of the auxiliary list
  BP_BG_CPUS=0,2           CPU list/range for affinity and cpuset
  BP_BG_NICE=10            nice increment (0 disables)
  BP_BG_IONICE=2:7         ionice class:level (2 = best-effort, 7 = lowest)
  BP_BG_OOM_SCORE_ADJ=500  /proc/self/oom_score_adj (0 disables)
  BP_BG_CGROUP=auto        auto | 1/on | 0/off
  BP_BG_CPU_QUOTA_PCT=200  cgroup CPU quota in percent of one core (0=off)
  BP_BG_CPU_WEIGHT=10      cgroup v2 cpu.weight / v1 cpu.shares
  BP_BG_IO_WEIGHT=10       cgroup v2 io.weight / v1 blkio.weight
  BP_BG_MEM_HIGH_MB=384    soft memory limit (0=off)
  BP_BG_MEM_MAX_MB=0       hard memory limit (0=off, default off to avoid OOM kills)
"""
from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys

# Auxiliary processes that may run in the background but are not required for
# driving, display, logging or SSH. Names match process_config.py / launcher.
# athenad and sunnylinkd are spawned by manage_athenad / manage_sunnylinkd via
# launcher(name=...), so they must be listed explicitly.
DEFAULT_BG_PROCS = frozenset({
  "manage_athenad",
  "athenad",
  "uploader",
  "statsd",
  "deleter",
  "updated",
  "models_manager",
  "manage_sunnylinkd",
  "sunnylinkd",
  "sunnylink_registration_manager",
  "sunnylink_uploader",
  "backup_manager",
  "mapd",
  "mapd_manager",
  "navd",
  "github_runner_start",
})

DEFAULT_CPUS = "0,2"
DEFAULT_NICE = 10
DEFAULT_IONICE = "2:7"
DEFAULT_OOM_SCORE_ADJ = 500
DEFAULT_CPU_QUOTA_PCT = 200
DEFAULT_CPU_PERIOD_US = 100000
DEFAULT_CPU_WEIGHT = 10
DEFAULT_IO_WEIGHT = 10
DEFAULT_MEM_HIGH_MB = 384
DEFAULT_MEM_MAX_MB = 0

CGROUP_NAME = "bp_background"

_RUNTIME_READY = False
_RUNTIME: dict | None = None


def _env(env: dict | None, key: str, default: str) -> str:
  if env is None:
    env = os.environ
  val = env.get(key)
  if val is None or str(val).strip() == "":
    return default
  return str(val).strip()


def _env_bool(env: dict | None, key: str, default: bool) -> bool:
  raw = _env(env, key, "1" if default else "0").lower()
  if raw in ("1", "true", "yes", "on", "enable", "enabled"):
    return True
  if raw in ("0", "false", "no", "off", "disable", "disabled"):
    return False
  return default


def _int_env(env: dict | None, key: str, default: int, lo: int, hi: int) -> int:
  try:
    value = int(_env(env, key, str(default)))
  except ValueError:
    return default
  return max(lo, min(hi, value))


def bg_enabled(env: dict | None = None) -> bool:
  return _env_bool(env, "BP_BG_LIMIT", True)


def bg_procs(env: dict | None = None) -> frozenset[str]:
  if env is None:
    env = os.environ
  raw = str(env.get("BP_BG_PROCS", "") or "").strip()
  if raw:
    return frozenset(p.strip() for p in raw.split(",") if p.strip())
  return DEFAULT_BG_PROCS


def bg_cgroup_mode(env: dict | None = None) -> str:
  raw = _env(env, "BP_BG_CGROUP", "auto").lower()
  if raw in ("0", "false", "no", "off", "disable", "disabled"):
    return "off"
  if raw in ("1", "true", "yes", "on", "force"):
    return "on"
  return "auto"


def parse_cpu_list(raw: str) -> frozenset[int]:
  cpus: set[int] = set()
  for part in raw.split(","):
    part = part.strip()
    if not part:
      continue
    if "-" in part:
      a, b = part.split("-", 1)
      lo, hi = int(a), int(b)
      if lo > hi:
        raise ValueError(f"bad cpu range: {part}")
      cpus.update(range(lo, hi + 1))
    else:
      cpus.add(int(part))
  return frozenset(c for c in cpus if 0 <= c < 256)


def bg_cpus(env: dict | None = None) -> frozenset[int]:
  raw = _env(env, "BP_BG_CPUS", DEFAULT_CPUS)
  if raw.lower() in ("none", "off", "-"):
    return frozenset()
  try:
    return parse_cpu_list(raw)
  except ValueError:
    return parse_cpu_list(DEFAULT_CPUS)


def parse_ionice(raw: str) -> tuple[int | None, int | None]:
  try:
    cls_s, level_s = raw.split(":", 1)
    cls, level = int(cls_s), int(level_s)
  except (ValueError, AttributeError):
    cls, level = int(DEFAULT_IONICE.split(":")[0]), int(DEFAULT_IONICE.split(":")[1])
  if not (0 <= cls <= 3 and 0 <= level <= 7):
    cls, level = int(DEFAULT_IONICE.split(":")[0]), int(DEFAULT_IONICE.split(":")[1])
  return cls, level


def build_cgroup_plan(env: dict | None = None) -> dict:
  quota_pct = _int_env(env, "BP_BG_CPU_QUOTA_PCT", DEFAULT_CPU_QUOTA_PCT, 0, 800)
  mem_high_mb = _int_env(env, "BP_BG_MEM_HIGH_MB", DEFAULT_MEM_HIGH_MB, 0, 16384)
  mem_max_mb = _int_env(env, "BP_BG_MEM_MAX_MB", DEFAULT_MEM_MAX_MB, 0, 16384)
  return {
    "cpus": sorted(bg_cpus(env)),
    "cpu_period_us": DEFAULT_CPU_PERIOD_US,
    "cpu_quota_us": (quota_pct * DEFAULT_CPU_PERIOD_US) // 100 if quota_pct > 0 else 0,
    "cpu_weight": _int_env(env, "BP_BG_CPU_WEIGHT", DEFAULT_CPU_WEIGHT, 1, 10000),
    "io_weight": _int_env(env, "BP_BG_IO_WEIGHT", DEFAULT_IO_WEIGHT, 1, 1000),
    "mem_high_bytes": mem_high_mb * 1024 * 1024,
    "mem_max_bytes": mem_max_mb * 1024 * 1024,
  }


# --- cgroup helpers ---------------------------------------------------------

V1_MARKERS = {
  "cpuset": "cpuset.cpus",
  "cpu": "cpu.cfs_quota_us",
  "memory": "memory.limit_in_bytes",
  "blkio": "blkio.weight",
}


def _write(path: str, value: str) -> bool:
  try:
    with open(path, "w", encoding="ascii") as f:
      f.write(str(value))
    return True
  except OSError:
    return False


def detect_cgroup(root: str = "/sys/fs/cgroup") -> tuple[str | None, dict]:
  """Return (version, mounts) for an existing cgroup hierarchy, without mounting anything."""
  root = os.fspath(root)
  if not os.path.isdir(root):
    return None, {}
  if os.path.isfile(os.path.join(root, "cgroup.controllers")):
    return "v2", {"unified": root}

  dirs = [root]
  try:
    for entry in os.scandir(root):
      if entry.is_dir():
        dirs.append(entry.path)
  except OSError:
    pass

  mounts: dict[str, str] = {}
  for ctrl, marker in V1_MARKERS.items():
    for d in dirs:
      if os.path.isfile(os.path.join(d, marker)):
        mounts[ctrl] = d
        break
  if mounts:
    return "v1", mounts
  return None, {}


def _setup_v2(env: dict | None, root: str, plan: dict) -> dict | None:
  cg = os.path.join(root, CGROUP_NAME)

  # Enable the controllers we need at the root (ignore what the hierarchy does not expose).
  try:
    with open(os.path.join(root, "cgroup.controllers"), encoding="ascii") as f:
      available = set(f.read().split())
  except OSError:
    available = set()
  wanted = [c for c in ("cpuset", "cpu", "memory", "io") if c in available]
  if wanted:
    try:
      with open(os.path.join(root, "cgroup.subtree_control"), encoding="ascii") as f:
        current = set(f.read().split())
    except OSError:
      current = set()
    to_add = [f"+{c}" for c in wanted if c not in current]
    if to_add:
      _write(os.path.join(root, "cgroup.subtree_control"), " ".join(to_add))

  try:
    os.makedirs(cg, exist_ok=True)
  except OSError:
    return None

  if plan["cpus"]:
    _write(os.path.join(cg, "cpuset.cpus"), ",".join(str(c) for c in plan["cpus"]))
  cpu_max_path = os.path.join(cg, "cpu.max")
  if plan["cpu_quota_us"] > 0:
    _write(cpu_max_path, f"{plan['cpu_quota_us']} {plan['cpu_period_us']}")
  elif os.path.exists(cpu_max_path):
    _write(cpu_max_path, f"max {plan['cpu_period_us']}")
  _write(os.path.join(cg, "cpu.weight"), str(plan["cpu_weight"]))
  if not _write(os.path.join(cg, "io.weight"), f"default {plan['io_weight']}"):
    _write(os.path.join(cg, "io.weight"), str(plan["io_weight"]))
  mem_high_path = os.path.join(cg, "memory.high")
  if plan["mem_high_bytes"] > 0:
    _write(mem_high_path, str(plan["mem_high_bytes"]))
  elif os.path.exists(mem_high_path):
    _write(mem_high_path, "max")
  mem_max_path = os.path.join(cg, "memory.max")
  if plan["mem_max_bytes"] > 0:
    _write(mem_max_path, str(plan["mem_max_bytes"]))
  elif os.path.exists(mem_max_path):
    _write(mem_max_path, "max")

  return {
    "backend": "v2",
    "group_path": cg,
    "procs_paths": [os.path.join(cg, "cgroup.procs")],
  }


def _setup_v1(env: dict | None, root: str, plan: dict) -> dict | None:
  version, mounts = detect_cgroup(root)
  if version != "v1" or not mounts:
    return None

  procs_paths: list[str] = []
  group_paths: list[str] = []
  for ctrl, mount in mounts.items():
    cg = os.path.join(mount, CGROUP_NAME)
    try:
      os.makedirs(cg, exist_ok=True)
    except OSError:
      continue
    group_paths.append(cg)

    if ctrl == "cpuset":
      if plan["cpus"]:
        _write(os.path.join(cg, "cpuset.cpus"), ",".join(str(c) for c in plan["cpus"]))
      try:
        with open(os.path.join(mount, "cpuset.mems"), encoding="ascii") as f:
          parent_mems = f.read().strip()
      except OSError:
        parent_mems = ""
      _write(os.path.join(cg, "cpuset.mems"), parent_mems or "0")
    elif ctrl == "cpu":
      _write(os.path.join(cg, "cpu.cfs_period_us"), str(plan["cpu_period_us"]))
      if plan["cpu_quota_us"] > 0:
        _write(os.path.join(cg, "cpu.cfs_quota_us"), str(plan["cpu_quota_us"]))
      elif os.path.exists(os.path.join(cg, "cpu.cfs_quota_us")):
        _write(os.path.join(cg, "cpu.cfs_quota_us"), "-1")
      _write(os.path.join(cg, "cpu.shares"), str(plan["cpu_weight"]))
    elif ctrl == "memory":
      if plan["mem_high_bytes"] > 0:
        _write(os.path.join(cg, "memory.soft_limit_in_bytes"), str(plan["mem_high_bytes"]))
      if plan["mem_max_bytes"] > 0:
        _write(os.path.join(cg, "memory.limit_in_bytes"), str(plan["mem_max_bytes"]))
    elif ctrl == "blkio":
      _write(os.path.join(cg, "blkio.weight"), str(plan["io_weight"]))

    procs_file = os.path.join(cg, "cgroup.procs")
    if not os.path.exists(procs_file):
      procs_file = os.path.join(cg, "tasks")
    procs_paths.append(procs_file)

  if not procs_paths:
    return None
  return {
    "backend": "v1",
    "group_path": group_paths[0] if group_paths else "",
    "procs_paths": procs_paths,
  }


def setup_cgroup(env: dict | None = None, root: str = "/sys/fs/cgroup") -> dict | None:
  version, mounts = detect_cgroup(root)
  plan = build_cgroup_plan(env)
  if version == "v2":
    return _setup_v2(env, mounts["unified"], plan)
  if version == "v1":
    return _setup_v1(env, root, plan)
  return None


def attach_to_cgroup(pid: int, runtime: dict | None) -> int:
  if not runtime:
    return 0
  ok = 0
  for path in runtime.get("procs_paths", []):
    if _write(path, str(pid)):
      ok += 1
    elif path.endswith("cgroup.procs"):
      alt = os.path.join(os.path.dirname(path), "tasks")
      if _write(alt, str(pid)):
        ok += 1
  return ok


# --- policy application -----------------------------------------------------

def _log(logger, level: str, msg: str) -> None:
  if logger is None:
    try:
      from openpilot.common.swaglog import cloudlog
      logger = cloudlog
    except Exception:
      return
  try:
    fn = getattr(logger, level, None) or getattr(logger, "info", None)
    if fn is not None:
      fn(msg)
  except Exception:
    pass


def reset_runtime_cache() -> None:
  global _RUNTIME_READY, _RUNTIME
  _RUNTIME_READY = False
  _RUNTIME = None


def init_background_policy(env: dict | None = None, root: str = "/sys/fs/cgroup", logger=None) -> dict | None:
  """Set up the shared cgroup once (called by manager before spawning processes)."""
  global _RUNTIME_READY, _RUNTIME
  _RUNTIME_READY = True
  _RUNTIME = None
  if not bg_enabled(env):
    _log(logger, "info", "background resource policy disabled (BP_BG_LIMIT=0)")
    return None

  mode = bg_cgroup_mode(env)
  if mode != "off":
    try:
      _RUNTIME = setup_cgroup(env, root)
    except Exception as e:
      _RUNTIME = None
      _log(logger, "warning", f"background cgroup setup failed: {e}")
  else:
    _RUNTIME = None

  plan = build_cgroup_plan(env)
  cpus = ",".join(str(c) for c in bg_cpus(env)) or "none"
  summary = (
    f"background resource policy: procs={len(bg_procs(env))} cpus={cpus} "
    f"nice={_env(env, 'BP_BG_NICE', str(DEFAULT_NICE))} "
    f"cgroup={_RUNTIME['backend'] if _RUNTIME else 'off'} "
    f"mem_high_mb={plan['mem_high_bytes'] // (1024 * 1024)} "
    f"mem_max_mb={plan['mem_max_bytes'] // (1024 * 1024)}"
  )
  _log(logger, "info", summary)
  return _RUNTIME


def _ensure_runtime(env: dict | None, root: str, logger) -> dict | None:
  if not _RUNTIME_READY:
    init_background_policy(env, root=root, logger=logger)
  return _RUNTIME


def _set_ioprio(pid: int, cls: int, level: int) -> bool:
  """Best-effort ioprio_set(2) without spawning a helper process."""
  if not sys.platform.startswith("linux"):
    return False
  syscall_nr = {"x86_64": 251, "amd64": 251, "aarch64": 30, "arm64": 30}.get(platform.machine().lower())
  if syscall_nr is None:
    return False
  try:
    libc = ctypes.CDLL(None, use_errno=True)
    ioprio = (cls << 13) | level
    rc = libc.syscall(ctypes.c_long(syscall_nr), ctypes.c_int(1), ctypes.c_int(pid), ctypes.c_int(ioprio))
    return int(rc) == 0
  except Exception:
    return False


def apply_background_policy(name: str, env: dict | None = None,
                            root: str = "/sys/fs/cgroup", logger=None) -> dict:
  """Apply affinity/nice/ionice/oom/cgroup to the current process if it is auxiliary.

  Never raises: resource policy must never prevent a managed process from starting.
  Returns a small dict describing what was applied (empty for non-auxiliary processes).
  """
  try:
    if not bg_enabled(env):
      return {}
    if name not in bg_procs(env):
      return {}

    pid = os.getpid()
    applied: dict = {}

    cpus = bg_cpus(env)
    if cpus and hasattr(os, "sched_setaffinity"):
      try:
        available = os.cpu_count() or 256
        valid = sorted(c for c in cpus if 0 <= c < available)
        if valid:
          os.sched_setaffinity(0, set(valid))
          applied["cpus"] = valid
      except OSError:
        pass

    nice_val = _int_env(env, "BP_BG_NICE", DEFAULT_NICE, 0, 19)
    if nice_val > 0:
      try:
        # Use an absolute nice value so nested launchers (e.g. manage_athenad ->
        # athenad) do not stack the increment past the configured value.
        if hasattr(os, "setpriority") and hasattr(os, "PRIO_PROCESS"):
          os.setpriority(os.PRIO_PROCESS, 0, nice_val)
          applied["nice"] = nice_val
        elif hasattr(os, "nice"):
          os.nice(nice_val)
          applied["nice"] = nice_val
      except OSError:
        pass

    adj = _int_env(env, "BP_BG_OOM_SCORE_ADJ", DEFAULT_OOM_SCORE_ADJ, -1000, 1000)
    if adj != 0:
      try:
        with open("/proc/self/oom_score_adj", "w", encoding="ascii") as f:
          f.write(str(adj))
        applied["oom_score_adj"] = adj
      except OSError:
        pass

    cls, level = parse_ionice(_env(env, "BP_BG_IONICE", DEFAULT_IONICE))
    if cls is not None and level is not None:
      if _set_ioprio(pid, cls, level):
        applied["ionice"] = f"{cls}:{level}"
      else:
        exe = shutil.which("ionice")
        if exe:
          try:
            subprocess.run([exe, "-c", str(cls), "-n", str(level), "-p", str(pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=2, check=False)
            applied["ionice"] = f"{cls}:{level}"
          except Exception:
            pass

    runtime = _ensure_runtime(env, root, logger)
    if runtime and attach_to_cgroup(pid, runtime):
      applied["cgroup"] = runtime.get("backend")

    return applied
  except Exception as e:
    _log(logger, "warning", f"background policy for {name} failed: {e}")
    return {}
