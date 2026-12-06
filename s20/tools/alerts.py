#!/usr/bin/env python3
"""
What was that alert? openpilot's drive logs (rlog, else qlog) of the last minutes: each alert as it came up and each
change of the onroad events, with the gear, the speed, engaged, steering active, the wheel angle, the driver's torque and
the MDPS (s20MdpsNotSteering). In the chroot (openpilot's logs, Paths.log_root()):
  python s20/tools/alerts.py [minutes=30]
"""
import glob
import os
import sys
import time

from openpilot.common.hardware.hw import Paths


def segments(minutes: float, root: str | None = None) -> list[str]:
  root = root or Paths.log_root()
  since = time.time() - minutes * 60
  out = []
  for d in glob.glob(os.path.join(root, "*--*")):
    log = next((os.path.join(d, f) for f in ("rlog.zst", "rlog", "qlog.zst", "qlog") if os.path.exists(os.path.join(d, f))), None)
    if log and os.path.getmtime(log) >= since:
      out.append(log)
  return sorted(out, key=os.path.getmtime)


def event_name(e) -> str:
  return str(e.name)


def scan(msgs, out=print) -> None:
  cs = None
  cc_lat = False
  alert_prev, events_prev, t0 = None, None, None
  for m in msgs:
    w = m.which()
    t0 = m.logMonoTime if t0 is None else t0
    if w == "carState":
      cs = m.carState
    elif w == "carControl":
      cc_lat = m.carControl.latActive
    elif w in ("selfdriveState", "onroadEvents"):
      if cs is None:
        continue
      state = (f"{str(cs.gearShifter):7s} {cs.vEgo * 3.6:5.1f} km/h, steer {'on ' if cc_lat else 'off'}, "
               f"wheel {cs.steeringAngleDeg:6.1f} deg, driver {'yes' if cs.steeringPressed else 'no '}, "
               f"MDPS not steering {'YES' if cs.s20MdpsNotSteering else 'no'}")
      ts = f"{(m.logMonoTime - t0) / 1e9:8.1f} s"  # from the segment's start
      if w == "selfdriveState":
        ss = m.selfdriveState
        alert = (ss.alertType, ss.alertText1, ss.alertText2)
        if alert != alert_prev:
          if ss.alertType:
            out(f"{ts}  ALERT {ss.alertType} \"{ss.alertText1}\" \"{ss.alertText2}\" (engaged {int(ss.enabled)})  | {state}")
          elif alert_prev and alert_prev[0]:
            out(f"{ts}  alert gone  | {state}")
          alert_prev = alert
      else:
        names = sorted(event_name(e) for e in m.onroadEvents)
        if names != events_prev:
          out(f"{ts}  events {', '.join(names) or '-'}  | {state}")
          events_prev = names


def main() -> None:
  minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 30.
  logs = segments(minutes)
  if not logs:
    print(f"no drive logs from the last {minutes:g} minutes in {Paths.log_root()}")
    return
  from openpilot.tools.lib.logreader import LogReader
  for log in logs:
    print(f"== {log}")
    scan(LogReader(log, sort_by_time=True))


if __name__ == "__main__":
  main()
