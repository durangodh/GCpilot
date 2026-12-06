"""
pandad.py's extra step on the S20 before each connection to the panda (an external USB red panda):

- the panda's state is written down every time it (re)connects: car on/off (ignition line / CAN), safety mode,
  heartbeat lost (openpilot went away while the panda ran), resets (SOM / NMI / hardfault), voltage, uptime, faults.
  One line each in /s20share/log/panda_connect.log (last 300 kept), the manager log and cloudlog: for why a panda
  dropped out (e.g. not back after the car was started again). A lost heartbeat also sets PandaHeartbeatLost, which
  master checks only for an internal panda.
- on the first connection after pandad starts, the panda is reset (like comma's older pandad, which reset each panda
  on its first run), so it starts clean whatever an earlier run left it in. Only with the car off: a reset with the car
  on switches the harness relay and the car chimes a warning.
"""
import os
import time

from openpilot.common.swaglog import cloudlog

LOG = os.path.join(os.getenv("S20_SHARE", "/s20share"), "log", "panda_connect.log")
KEEP = 300


def summary(h: dict) -> str:
  resets = [k for k in ("som_reset_triggered", "nmi_reset", "hardfault_reset") if h.get(k)]
  return (f"ignition line {int(h['ignition_line'])} can {int(h['ignition_can'])}, safety {h['safety_mode']}"
          f" param {h['safety_param']}, heartbeat lost {int(h['heartbeat_lost'])}, {h['voltage'] / 1000:.1f} V,"
          f" up {h['uptime']} s, faults {h['faults']:#x}, harness {h['car_harness_status']}"
          + (f", resets {' '.join(resets)}" if resets else ""))


def write_log(line: str, path: str = LOG) -> None:
  try:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = []
    if os.path.exists(path):
      with open(path) as f:
        lines = f.readlines()[-(KEEP - 1):]
    lines.append(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    with open(path + ".tmp", "w") as f:
      f.writelines(lines)
    os.replace(path + ".tmp", path)
  except OSError:
    pass


def on_connect(first: bool, panda_cls=None, params=None, log_path: str = LOG) -> None:
  """before running ./pandad: write the panda's state down, and reset it on pandad's first connection if the car is off"""
  try:
    if panda_cls is None:
      from panda import Panda as panda_cls
    with panda_cls(cli=False) as p:
      h = p.health()
      line = ("first connection: " if first else "connected again: ") + summary(h)
      if h["heartbeat_lost"]:
        if params is None:
          from openpilot.common.params import Params
          params = Params()
        params.put_bool("PandaHeartbeatLost", True)
      car_on = h["ignition_line"] or h["ignition_can"]
      if first and not car_on:
        line += " -> reset (car off)"
        p.reset(reconnect=True)
      elif first:
        line += " -> not reset (car on: the relay would switch)"
    print(f"pandad: {line}", flush=True)
    cloudlog.event("s20.panda_connect", first=first, health=h)
    write_log(line, log_path)
  except Exception as e:
    cloudlog.exception("s20.panda_connect")
    write_log(f"panda check failed: {e}", log_path)
