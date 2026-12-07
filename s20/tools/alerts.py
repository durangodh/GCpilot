#!/usr/bin/env python3
"""
What was that alert? openpilot's drive logs (rlog, else qlog) of the last minutes: each alert as it came up and each
change of the onroad events, with the gear, the speed, engaged, steering active, the wheel angle, the driver's torque and
the MDPS (s20MdpsNotSteering). Each time locationd's inputs go bad ("위치 추정 일시 오류", deviceMotion.inputsOK) and
back: which of its inputs was not valid (carState / extrinsicsCalibration / cameraOdometry) and how many accelerometer /
gyroscope / cameraOdometry readings it dropped in the 10 s before (timing: too far from their log time or the filter;
sanity: a bad value, for the gyroscope also its yaw rate far from the camera's). In the chroot (Paths.log_root()):
  python s20/tools/alerts.py [minutes=30]
"""
import glob
import os
import re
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


LOC_INPUTS = ("carState", "extrinsicsCalibration", "cameraOdometry")
LOC_WINDOW_NS = 10_000_000_000
LOC_DROP = re.compile(r"Observation (\w+) ignored due to failed (timing|sanity) check")


def loc_reason(drops, valid, now) -> str:
  """locationd's dropped readings in the last LOC_WINDOW_NS and its inputs not valid, as one line"""
  counts: dict[str, int] = {}
  for t, key in drops:
    if now - t <= LOC_WINDOW_NS:
      counts[key] = counts.get(key, 0) + 1
  bad = [s for s in LOC_INPUTS if valid.get(s) is False]
  dropped = ", ".join(f"{k} {n}" for k, n in sorted(counts.items())) or "none"
  return f"invalid inputs: {', '.join(bad) or 'none'}; dropped in 10 s: {dropped}"


def scan(msgs, out=print) -> None:
  cs = None
  loc_ok = None
  loc_drops: list[tuple[int, str]] = []
  loc_valid: dict[str, bool] = {}
  cc_lat = False
  alert_prev, events_prev, t0 = None, None, None
  for m in msgs:
    w = m.which()
    t0 = m.logMonoTime if t0 is None else t0
    if w in LOC_INPUTS:
      loc_valid[w] = m.valid
    if w in ("logMessage", "errorLogMessage"):
      hit = LOC_DROP.search(getattr(m, w))
      if hit:
        loc_drops.append((m.logMonoTime, f"{hit.group(1)} {hit.group(2)}"))
        loc_drops = [d for d in loc_drops if m.logMonoTime - d[0] <= LOC_WINDOW_NS]
    elif w == "deviceMotion":
      ok = (m.deviceMotion.inputsOK, m.deviceMotion.sensorsOK)
      if ok != loc_ok:
        ts = f"{(m.logMonoTime - t0) / 1e9:8.1f} s"
        out(f"{ts}  locationd inputs {'ok' if ok[0] else 'BAD'}, sensors {'ok' if ok[1] else 'BAD'}  | "
            f"{loc_reason(loc_drops, loc_valid, m.logMonoTime)}")
        loc_ok = ok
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
