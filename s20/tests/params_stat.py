"""Read-only: why 'paramsd Temporary Error' (차량 학습 일시 오류) shows. paramsd's vehicleParameters.valid is false when
one of these is out of range (selfdrive/locationd/paramsd.py):
  angle offset (average / total)  |deg| < 10 (8 to come back)   steering angle sensor offset learned while driving
  roll                            |deg| < 10 (8 to come back)   road tilt from the phone's IMU and the calibration
  roll std                        < 0.35 deg (not in the message: 'roll std?' when nothing else explains it)
  steer ratio                     within the car's range        stiffness  0.2 .. 5
Prints every change of valid with the values then, and a summary per reason. Then, from the moments the car moved
(> 18 km/h), what locationd gets to tell road tilt from turning (centripetal acceleration):
  speed      camera odometry and locationd's forward speed / car speed        (about 1.0)
  yaw rate   phone gyro (device z, down) / camera odometry, in turns          (about +1.0; negative = axis flipped)
  lateral    phone accelerometer y / (speed x yaw rate), in turns             (about +1.0)
  time       sensor timestamp - log time, ms                                  (locationd drops readings > 100 ms off)
  bash /root/openpilot/s20/tests/params_stat.sh [seconds=120]
"""
import math
import os
import statistics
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
  sm = messaging.SubMaster(["vehicleParameters", "carState", "extrinsicsCalibration", "deviceMotion", "cameraOdometry",
                            "accelerometer", "gyroscope"])
  ratios: dict[str, list[float]] = {k: [] for k in ("camera speed", "locationd speed", "yaw rate", "lateral")}
  dt_ms: dict[str, list[float]] = {"accelerometer": [], "gyroscope": []}
  turn_roll: list[float] = []
  print(f"listening {secs:.0f} s (nothing is sent)...")
  end, t0 = time.monotonic() + secs, time.monotonic()
  n = bad = 0
  last_valid, roll_valid = None, True
  why: Counter = Counter()
  while time.monotonic() < end:
    sm.update(100)
    for k in dt_ms:
      if sm.updated[k] and sm[k].timestamp:
        dt_ms[k].append((sm[k].timestamp - sm.logMonoTime[k]) / 1e6)
    v = sm["carState"].vEgo
    if sm.updated["cameraOdometry"] and v > 5:
      co, dm = sm["cameraOdometry"], sm["deviceMotion"]
      ratios["camera speed"].append(co.trans[0] / v)
      ratios["locationd speed"].append(dm.velocityDevice.x / v)
      yaw_cam = co.rot[2]
      if abs(yaw_cam) > 0.08:  # turning
        if sm.seen["gyroscope"] and sm["gyroscope"].which() == "gyroUncalibrated":
          # comma's sensor frame (s20sensord): device z (down) is -v[0], device y (right) is -v[1]
          ratios["yaw rate"].append(-sm["gyroscope"].gyroUncalibrated.v[0] / yaw_cam)
        if sm.seen["accelerometer"] and sm["accelerometer"].which() == "acceleration":
          ratios["lateral"].append(-sm["accelerometer"].acceleration.v[1] / (v * yaw_cam))
        turn_roll.append(math.degrees(dm.orientationNED.x))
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
  med = lambda xs: f"{statistics.median(xs):+.2f} ({len(xs)})" if xs else "- (no data)"  # noqa: E731
  print("speed: camera " + med(ratios["camera speed"]) + ", locationd " + med(ratios["locationd speed"]) + "   (about 1.0)")
  print("turns: yaw rate gyro/camera " + med(ratios["yaw rate"]) + ", lateral accel/(v*yaw) " + med(ratios["lateral"])
        + "   (about +1.0)")
  yaw = ratios["yaw rate"]
  if len(yaw) >= 30 and abs(statistics.median(yaw) - 1.0) > 0.08:
    # the camera sees turns r times too slow: its real focal length is 1/r of what the bridge assumed
    cur = 1.0
    try:
      with open(os.path.join(os.getenv("S20_SHARE", "/s20share"), "camera.conf")) as f:
        for line in f:
          k, eq, v = line.split("#", 1)[0].partition("=")
          if eq and k.strip() == "roadfx":
            cur = float(v)
    except (OSError, ValueError):
      pass
    print(f"camera focal length off: in /s20share/camera.conf set roadfx={cur / statistics.median(yaw):.3f} (now {cur:g}),"
          " restart the camera, reset the calibration and drive again")
  if turn_roll:
    print(f"locationd roll in turns: median {statistics.median(turn_roll):+.1f}, max |{max(map(abs, turn_roll)):.1f}| deg")
  for k, xs in dt_ms.items():
    if xs:
      print(f"{k} time - log time: median {statistics.median(xs):+.0f} ms, max |{max(map(abs, xs)):.0f}| ms   (dropped > 100)")


if __name__ == "__main__":
  main(float(sys.argv[1]) if len(sys.argv) > 1 else 120.0)
