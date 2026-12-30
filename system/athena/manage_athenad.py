#!/usr/bin/env python3

import time
from multiprocessing import Process

from openpilot.common.params import Params
from openpilot.system.manager.process import launcher
from openpilot.common.swaglog import cloudlog
from openpilot.system.hardware import HARDWARE
from openpilot.system.version import get_build_metadata

ATHENA_MGR_PID_PARAM = "AthenadPid"
DISABLE_ATHENAD_PARAM = "DisableAthenad"


def main():
  manage_athenad("DongleId", ATHENA_MGR_PID_PARAM, 'athenad', 'system.athena.athenad')


def _stop_daemon(proc: Process) -> None:
  proc.terminate()
  proc.join(timeout=5)
  if proc.is_alive():
    proc.kill()
    proc.join(timeout=1)


def _exitcode(proc: Process) -> int:
  return proc.exitcode if proc.exitcode is not None else -9


def manage_athenad(dongle_id_param, pid_param, process_name, target):
  params = Params()
  dongle_id = params.get(dongle_id_param, encoding='utf-8')
  build_metadata = get_build_metadata()

  cloudlog.bind_global(dongle_id=dongle_id,
                       version=build_metadata.openpilot.version,
                       origin=build_metadata.openpilot.git_normalized_origin,
                       branch=build_metadata.channel,
                       commit=build_metadata.openpilot.git_commit,
                       dirty=build_metadata.openpilot.is_dirty,
                       device=HARDWARE.get_device_type())

  proc: Process | None = None
  disable_logged = False
  try:
    while 1:
      if params.get_bool(DISABLE_ATHENAD_PARAM):
        if proc is not None and proc.is_alive():
          cloudlog.info(f"{process_name} disabled, stopping daemon")
          _stop_daemon(proc)
          cloudlog.event(f"{process_name} exited", exitcode=_exitcode(proc))
        proc = None
        if not disable_logged:
          cloudlog.info(f"{process_name} disabled via {DISABLE_ATHENAD_PARAM}, not starting")
          disable_logged = True
        time.sleep(1)
        continue

      disable_logged = False
      cloudlog.info(f"starting {process_name} daemon")
      proc = Process(name=process_name, target=launcher, args=(target, process_name))
      proc.start()
      # poll so disabling takes effect within seconds instead of waiting for the daemon to exit
      while proc.is_alive() and not params.get_bool(DISABLE_ATHENAD_PARAM):
        proc.join(timeout=1)
      if proc.is_alive():
        cloudlog.info(f"{process_name} disabled, stopping daemon")
        _stop_daemon(proc)
      cloudlog.event(f"{process_name} exited", exitcode=_exitcode(proc))
      if params.get_bool(DISABLE_ATHENAD_PARAM):
        continue
      time.sleep(5)
  except Exception:
    cloudlog.exception(f"manage_{process_name}.exception")
  finally:
    if proc is not None and proc.is_alive():
      _stop_daemon(proc)
    params.remove(pid_param)

if __name__ == '__main__':
  main()
