#!/usr/bin/env python3
import glob
import os
import time
import pyray as rl
from cereal import messaging
from openpilot.common.watchdog import kick_watchdog
from openpilot.system.hardware import PC
from openpilot.system.ui.lib.application import gui_app
from openpilot.selfdrive.ui.layouts.main import MainLayout
from openpilot.selfdrive.ui.ui_state import ui_state

# When modeld reports dropped frames, extend the UI frame time so the display
# UI yields CPU/GPU back to the driving model until it catches up.
LOAD_GUARD_DROP_PCT = 10.0
LOAD_GUARD_SLEEP = 0.05


def _lower_ui_priority() -> None:
  """Keep the Python UI from starving real-time driving processes.

  The raylib UI shares CPU with modeld/card/controllsd on comma 3. Run it at a
  lower nice value and, when the SoC has big.LITTLE cores, pin it to the
  efficiency cluster so heavy UI redraws never preempt the driving model.
  """
  if PC:
    return
  try:
    os.nice(5)
  except Exception:
    pass
  try:
    max_freqs: dict[int, int] = {}
    for path in glob.glob('/sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq'):
      cpu = int(os.path.basename(os.path.dirname(os.path.dirname(path)))[3:])
      with open(path) as f:
        max_freqs[cpu] = int(f.read().strip())
    if len(set(max_freqs.values())) > 1:
      lowest = min(max_freqs.values())
      little = {cpu for cpu, freq in max_freqs.items() if freq <= lowest * 1.25}
      if 0 < len(little) < len(max_freqs):
        os.sched_setaffinity(0, little)
  except Exception:
    pass


def main():
  _lower_ui_priority()
  # Off-road home/settings screens are mostly static: let them drop to a low
  # redraw rate when untouched so the UI stops burning a core while parked.
  gui_app.set_idle_callback(lambda: not ui_state.started)
  # Device._awake starts False; without an explicit initial gate, _set_awake()
  # only fires on a False->True transition and the UI would render at full speed
  # while the backlight is off. Let UIAwakeHook wake it on ignition or touch.
  gui_app.set_should_render(False)
  gui_app.init_window("UI")
  main_layout = MainLayout()
  main_layout.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
  pm = messaging.PubMaster(['uiDebug'])
  for should_render, frame_time, cpu_time in gui_app.render():
    # Always update state so UIAwakeHook can wake the display when needed.
    ui_state.update()

    if not should_render:
      kick_watchdog()
      continue

    main_layout.render()
    try:
      msg = messaging.new_message('uiDebug')
      msg.uiDebug.drawTimeMillis = float(cpu_time * 1000.0)
      pm.send('uiDebug', msg)
    except Exception:
      pass

    if not PC and ui_state.started:
      try:
        if ui_state.sm['modelV2'].frameDropPerc > LOAD_GUARD_DROP_PCT:
          time.sleep(LOAD_GUARD_SLEEP)
      except Exception:
        pass

    kick_watchdog()


if __name__ == "__main__":
  main()
