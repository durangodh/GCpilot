#!/usr/bin/env python3
"""
s20: what happened at each SET / RES press of a drive (wheel-button cruise), from the phone's own logs.

  cd /root/openpilot && PYTHONPATH=$PWD .venv/bin/python3 -m s20.tools.cruisediag            # the newest drive
  cd /root/openpilot && PYTHONPATH=$PWD .venv/bin/python3 -m s20.tools.cruisediag --list     # the drives
  cd /root/openpilot && PYTHONPATH=$PWD .venv/bin/python3 -m s20.tools.cruisediag ROUTE      # one of them

For every SET / RES release: the speed, standstill, brake, gas, MAIN, steering engaged, then 0.1 / 0.5 / 1.0 s later
card's longitudinal (s20Mad), controlsd's longActive, the set speed, the panda's steering permission and blocked
messages, openpilot's SCC12 to the car (sent, ACCMode, StopReq, accel) and the radar's own SCC12 (AEB / VSM fields:
while set, openpilot's SCC12 is not sent and the radar's passes).
"""
import argparse
import glob
import os
import re
import sys

from openpilot.common.hardware.hw import Paths

SEG_RE = re.compile(r"^(?P<route>[0-9a-f]{8}--[0-9a-f]{10})--(?P<seg>\d+)$")
CHECKS = (0.1, 0.5, 1.0)
CLU11, SCC12 = 0x4F1, 0x421
BUTTONS = {1: "RES", 2: "SET", 3: "GAP", 4: "CANCEL"}


def bits(dat: bytes, start: int, size: int) -> int:
  """Intel (little-endian) signal"""
  v = int.from_bytes(dat[:8].ljust(8, b"\0"), "little")
  return (v >> start) & ((1 << size) - 1)


def scc12(dat: bytes) -> dict:
  return {"mode": bits(dat, 13, 2), "stop": bits(dat, 15, 1), "vsm": bits(dat, 16, 8),
          "accel": round(bits(dat, 24, 11) * 0.01 - 10.23, 2), "aeb": bits(dat, 54, 1), "aeb_stop": bits(dat, 55, 1)}


def routes(root: str) -> dict[str, list[tuple[int, str]]]:
  out: dict[str, list[tuple[int, str]]] = {}
  for d in os.listdir(root) if os.path.isdir(root) else []:
    m = SEG_RE.match(d)
    if m:
      out.setdefault(m["route"], []).append((int(m["seg"]), os.path.join(root, d)))
  for segs in out.values():
    segs.sort()
  return out


def seg_log(seg_dir: str) -> str | None:
  for name in ("rlog.zst", "rlog", "rlog.bz2", "qlog.zst", "qlog", "qlog.bz2"):
    p = os.path.join(seg_dir, name)
    if os.path.isfile(p):
      return p
  return None


class State:
  def __init__(self):
    self.v = 0.
    self.standstill = False
    self.brake = self.gas = self.main = False
    self.lat = self.long_active = False
    self.mad_long = self.armed = False
    self.v_cruise = 0.
    self.panda_ok = False
    self.tx_blocked = 0
    self.sd_state = "?"
    self.events: list[str] = []
    self.op_scc12 = 0         # openpilot's SCC12 sent to the car (count)
    self.op_last: dict = {}
    self.radar_last: dict = {}
    self.clu11_bus0 = 0       # the wheel's cruise button on the car's bus (what the panda sees)

  def snap(self) -> dict:
    return dict(long=int(self.mad_long), armed=int(self.armed), longActive=int(self.long_active), lat=int(self.lat),
                set=round(self.v_cruise), panda=int(self.panda_ok), txBlocked=self.tx_blocked, sd=self.sd_state,
                opScc12=self.op_scc12, op=dict(self.op_last), radar=dict(self.radar_last), events=list(self.events))


def fmt_snap(s: dict, base: dict) -> str:
  op = s["op"]
  op_txt = f"op SCC12 +{s['opScc12'] - base['opScc12']} mode={op.get('mode', '-')} stop={op.get('stop', '-')} " \
           f"a={op.get('accel', '-')}"
  r = s["radar"]
  radar_txt = f"radar mode={r.get('mode', '-')} vsm={r.get('vsm', '-')} aeb={r.get('aeb', '-')}/{r.get('aeb_stop', '-')}"
  ev = ",".join(e for e in s["events"] if e) or "-"
  return (f"long={s['long']} armed={s['armed']} longActive={s['longActive']} lat={s['lat']} set={s['set']} "
          f"panda={s['panda']} txBlocked+{s['txBlocked'] - base['txBlocked']} sd={s['sd']} | {op_txt} | {radar_txt} "
          f"| ev={ev}")


def scan(files: list[str]) -> None:
  from openpilot.tools.lib.logreader import _LogFileReader
  st = State()
  probes: list[dict] = []
  t0 = None
  presses = 0
  for fn in files:
    print(f"# {fn}", flush=True)
    try:
      lr = _LogFileReader(fn)
    except Exception as e:  # a segment being written or broken
      print(f"  (skip: {e})")
      continue
    for m in lr:
      w = m.which()
      t = m.logMonoTime * 1e-9
      if t0 is None:
        t0 = t
      if w == "carState":
        cs = m.carState
        st.v, st.standstill = cs.vEgo * 3.6, cs.standstill
        st.brake, st.gas, st.main = cs.brakePressed, cs.gasPressed, cs.cruiseState.available
        st.v_cruise = cs.vCruise
        for be in cs.buttonEvents:
          name = str(be.type)
          if name in ("accelCruise", "decelCruise") and not be.pressed:
            presses += 1
            probes.append({"t": t, "name": "RES" if name == "accelCruise" else "SET", "left": list(CHECKS),
                           "pre": (round(st.v, 1), int(st.standstill), int(st.brake), int(st.gas), int(st.main),
                                   int(st.lat)), "base": st.snap(), "out": []})
      elif w == "carControl":
        st.lat, st.long_active = m.carControl.enabled, m.carControl.longActive
      elif w == "s20Mad":
        st.mad_long, st.armed = m.s20Mad.longEngaged, m.s20Mad.autoResumeArmed
      elif w == "pandaStates" and len(m.pandaStates):
        ps = m.pandaStates[0]
        st.panda_ok, st.tx_blocked = ps.controlsAllowed, ps.safetyTxBlocked
      elif w == "selfdriveState":
        st.sd_state = str(m.selfdriveState.state)
      elif w == "onroadEvents":
        st.events = [str(e.name) for e in m.onroadEvents]
      elif w == "sendcan":
        for c in m.sendcan:
          if c.address == SCC12 and c.src == 0:
            st.op_scc12 += 1
            st.op_last = scc12(bytes(c.dat))
      elif w == "can":
        for c in m.can:
          if c.address == SCC12 and c.src == 2:
            st.radar_last = scc12(bytes(c.dat))
          elif c.address == CLU11 and c.src == 0:
            b = bits(bytes(c.dat), 0, 3)
            if b != st.clu11_bus0:
              if b in BUTTONS or st.clu11_bus0 in BUTTONS:
                print(f"  {t - t0:8.2f}s CLU11 bus0 button {BUTTONS.get(st.clu11_bus0, st.clu11_bus0)} -> "
                      f"{BUTTONS.get(b, b)}")
              st.clu11_bus0 = b
      # the checkpoints after each press
      for p in probes:
        while p["left"] and t - p["t"] >= p["left"][0]:
          p["out"].append((p["left"].pop(0), st.snap()))
      done = [p for p in probes if not p["left"]]
      for p in done:
        v, ss, br, gas, main, lat = p["pre"]
        print(f"{p['t'] - t0:8.2f}s {p['name']} released: v={v} standstill={ss} brake={br} gas={gas} MAIN={main} "
              f"steering={lat}")
        print(f"      before: {fmt_snap(p['base'], p['base'])}")
        for dt, s in p["out"]:
          print(f"      +{dt:.1f}s: {fmt_snap(s, p['base'])}")
        probes.remove(p)
  print(f"# {presses} SET/RES releases")


def main(argv=None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("route", nargs="?", help="route name (default: the newest)")
  ap.add_argument("--root", default=Paths.log_root())
  ap.add_argument("--list", action="store_true", help="list the drives")
  ap.add_argument("--last", type=int, default=0, help="only the last N segments")
  a = ap.parse_args(argv)

  rs = routes(a.root)
  if not rs:
    print(f"no drives in {a.root}")
    return 1
  newest = sorted(rs, key=lambda r: max(os.path.getmtime(d) for _, d in rs[r]))
  if a.list:
    for r in newest:
      print(f"{r}  {len(rs[r])} segments")
    return 0
  route = a.route or newest[-1]
  if route not in rs:
    print(f"no drive {route}")
    return 1
  segs = rs[route][-a.last:] if a.last > 0 else rs[route]
  files = [f for f in (seg_log(d) for _, d in segs) if f]
  print(f"# {route}: {len(files)} segments")
  scan(files)
  return 0


if __name__ == "__main__":
  sys.exit(main())
