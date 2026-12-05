"""Read-only: why 'paramsd Temporary Error' (차량 학습 일시 오류) shows. paramsd's vehicleParameters.valid is false when
one of these is out of range (selfdrive/locationd/paramsd.py):
  angle offset (average / total)  |deg| < 10 (8 to come back)   steering angle sensor offset learned while driving
  roll                            |deg| < 10 (8 to come back)   road tilt from the phone's IMU and the calibration
  roll std                        < 0.35 deg (not in the message: 'roll std?' when nothing else explains it)
  steer ratio                     within the car's range        stiffness  0.2 .. 5
Prints every change of valid with the values then, and a summary per reason.
  bash /root/openpilot/s20/tests/params_stat.sh [seconds=120]
"""
import math
import sys
import time
from collections import Counter

from openpilot.cereal import messaging

ROLL_MAX, ROLL_LOWERED = 10.0, 8.0


def reasons(vp, roll_was_valid: bool) -> list[str]:
  r = []
  if not vp.angleOffsetAverageValid:
    r.append(f"avg angle offset {vp.angleOffsetAverageDeg:+.1f} deg")
  if not vp.angleOffsetValid:
    r.append(f"angle offset {vp.angleOffsetDeg:+.1f} deg")
  roll = math.degrees(vp.roll)
  if abs(roll) >= (ROLL_MAX if roll_was_valid else ROLL_LOWERED):
    r.append(f"roll {roll:+.1f} deg")
  if not vp.steerRatioValid:
    r.append(f"steer ratio {vp.steerRatio:.2f}")
  if not vp.stiffnessFactorValid:
    r.append(f"stiffness {vp.stiffnessFactor:.2f}")
  return r or ["roll std? (filter unsure of the road tilt)"]


def main(secs: float) -> None:
  sm = messaging.SubMaster(["vehicleParameters", "carState", "extrinsicsCalibration"])
  print(f"listening {secs:.0f} s (nothing is sent)...")
  end, t0 = time.monotonic() + secs, time.monotonic()
  n = bad = 0
  last_valid, roll_valid = None, True
  why: Counter = Counter()
  while time.monotonic() < end:
    sm.update(100)
    if not sm.updated["vehicleParameters"]:
      continue
    vp = sm["vehicleParameters"]
    n += 1
    if not vp.valid:
      bad += 1
      rs = reasons(vp, roll_valid)
      why.update(" ".join(w for w in r.split(" ") if w[0] not in "+-0123456789" and w != "deg") for r in rs)
    if vp.valid != last_valid:
      cs, cal = sm["carState"], sm["extrinsicsCalibration"]
      rpy = ", ".join(f"{math.degrees(a):+.1f}" for a in cal.rpyCalib) if len(cal.rpyCalib) else "-"
      state = "valid" if vp.valid else "INVALID: " + "; ".join(reasons(vp, roll_valid))
      vals = (f"offset avg {vp.angleOffsetAverageDeg:+.1f} total {vp.angleOffsetDeg:+.1f}, roll {math.degrees(vp.roll):+.1f},"
              + f" SR {vp.steerRatio:.2f}, stiff {vp.stiffnessFactor:.2f}, steer {cs.steeringAngleDeg:+.1f} deg,"
              + f" v {cs.vEgo * 3.6:.0f} km/h, calib rpy [{rpy}]")
      print(f"{time.monotonic() - t0:6.1f} s {state} | {vals}")
      last_valid = vp.valid
    roll_valid = abs(math.degrees(vp.roll)) < (ROLL_MAX if roll_valid else ROLL_LOWERED)
  if not n:
    print("no vehicleParameters: openpilot is not driving")
    return
  print(f"vehicleParameters {n}, invalid {bad} ({100 * bad / n:.1f} %)" + (": " + ", ".join(f"{k} {v}" for k, v in why.most_common()) if why else ""))


if __name__ == "__main__":
  main(float(sys.argv[1]) if len(sys.argv) > 1 else 120.0)
