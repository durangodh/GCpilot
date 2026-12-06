"""
pandad.py's extra step on the S20 before each connection to the panda (an external USB red panda):

- the panda's state is written down every time it (re)connects: car on/off (ignition line / CAN), safety mode,
  heartbeat lost (openpilot went away while the panda ran), resets (SOM / NMI / hardfault), voltage, uptime, faults.
  One line each in /s20share/log/panda_connect.log (last 300 kept), the manager log and cloudlog: for why a panda
  dropped out (e.g. not back after the car was started again). A lost heartbeat also sets PandaHeartbeatLost, which
  master checks only for an internal panda.
- with it, the panda's phone 5 V kick: how often it cut its USB 5 V before the phone connected, and when the phone did
  (for a phone that stays off when the car starts; board/drivers/s20_phone_kick.h in s20/patches/panda_s20.patch).
- on the first connection after pandad starts, the panda is reset (like comma's older pandad, which reset each panda
  on its first run), so it starts clean whatever an earlier run left it in. Only with the car off: a reset with the car
  on switches the harness relay and the car chimes a warning.
"""
import os
import struct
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


KICK_STATES = {0: "waiting", 1: "cutting now", 2: "phone connected", 3: "no phone after 10 min"}


def kick_summary(b: bytes) -> str:
  """the panda's phone 5 V kick (control request 0xc7, board/drivers/s20_phone_kick.h): cuts of its USB 5 V while no
  phone has connected since it powered up / the ignition came on. "" for firmware without it or a board without it"""
  if len(b) < 16 or b[0] != 1 or b[2] not in KICK_STATES:
    return ""
  cuts, state = b[1], b[2]
  host, start, last, before, cut, now = struct.unpack_from("<6H", b, 4)
  s = f"phone 5V cut {cuts}x"
  if cuts:
    s += f" (last {last} s, 5VOUT_S {before}->{cut} mV)"
  s += f", phone USB at {host} s" if host != 0xFFFF else f", {KICK_STATES[state]}"
  return s + f" after panda up {start} s, 5VOUT_S {now} mV"


def read_kick(p) -> str:
  try:
    return kick_summary(bytes(p._handle.controlRead(p.REQUEST_IN, 0xc7, 0, 0, 16)))
  except Exception:
    return ""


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
      kick = read_kick(p)
      if kick:
        line += f", {kick}"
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
