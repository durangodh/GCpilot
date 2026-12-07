#!/usr/bin/env python3
"""
sensord for the Galaxy S20 FE: accelerometer/gyroscope from the Android bridge (s20cam, /s20share/imu.ring) published as
openpilot's `accelerometer` and `gyroscope` messages, in comma's sensor frame: locationd turns a reading v into the device
frame (x forward, y right, z down) as [-v[2], -v[1], -v[0]], so v is [up, left, back] and at rest the accelerometer reads
[+9.81, 0, 0] (comma's own sensord gives the same). Until 2026-12 this sent the device frame itself ([0, 0, -9.81] at
rest): locationd then took gravity for forward (the phone pitched 90 deg), a turn for a roll and the roll rate for the
yaw rate, and paramsd learned a wrong steer ratio and a jumping road roll ('vehicle parameter identification' errors).
Timestamps are moved into openpilot's clock (s20/clock.py).

The readings come as the phone ROM's sensord takes them: the native IMU program (s20/android/imu/s20imu) pushes each one
on an abstract unix socket (@s20-sensors, s20/android/imu/stream.h) the moment the sensor service hands it over, and
this publishes it at once (a blocking read, no polling). Without that stream (an older s20imu, or the Java bridge) the
readings are taken from imu.ring every 5 ms as before, and the stream is tried again every STREAM_RETRY_S.

The phone is mounted in landscape with the back camera looking forward, so forward is -Z of the Android sensor frame.
Which of Android X/Y points up depends on which way the phone is turned: it is found from gravity on the first second
of data (keep the phone still at start) and kept in /s20share/imu_mount.json. Fine tilt is left to calibrationd.
"""
import json, mmap, os, socket, struct, time
import numpy as np

from openpilot.cereal import messaging, log
from s20.clock import openpilot_ns

SHARE = os.getenv("S20_SHARE", "/s20share")
RING, MOUNT = os.path.join(SHARE, "imu.ring"), os.path.join(SHARE, "imu_mount.json")
MAGIC, HDR, REC = 0x49303253, 64, 32
TYPE_ACCEL, TYPE_GYRO, TYPE_GYRO_UNCAL = 1, 4, 16
# locationd drops a reading more than 100 ms from its log time and counts it as a bad input; past ~10 of them it shows
# "locationd temporary error" and openpilot disengages. On the phone the accelerometer's readings come from Android
# late now and then (2026-12-06: 3460 accelerometer, 71 gyroscope readings dropped in ~30 min, the alert on and off):
# readings that late are not sent at all (10 ms margin for the time until the message is stamped), the others are as
# they were. How late they come is printed every STATS_S.
MAX_AGE_NS = 90_000_000
STATS_S = 60.0
# the sensor stream (s20/android/imu/stream.h)
STREAM = b"\0s20-sensors"
STREAM_MAGIC, STREAM_VERSION = 0x53303253, 1
STREAM_HEADER = struct.Struct("<II")
STREAM_EVENT = struct.Struct("<iiq3f3f")  # type reserved timestamp v[3] bias[3]
STREAM_RETRY_S = 5.0


class ImuRing:
  def __init__(self, path):
    self.f = open(path, "rb")
    self.mm = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)
    magic, ver, rec, self.cap = struct.unpack_from("<4I", self.mm, 0)
    assert magic == MAGIC and ver == 1 and rec == REC, f"{path}: not an s20 imu ring"
    self.next = self.count()

  def count(self) -> int:
    return struct.unpack_from("<Q", self.mm, 16)[0]

  def read_new(self):
    """Yield (type, xyz, timestamp_ns) for records written since the last call; skip what was overwritten."""
    end = self.count()
    if end < self.next:  # the bridge restarted (camera bridge exit) and wrote the ring anew from 0: follow it
      self.next = 0
    self.next = max(self.next, end - self.cap + 16)
    while self.next < end:
      off = HDR + (self.next % self.cap) * REC
      seq, typ, x, y, z, ts = struct.unpack_from("<QI3fq", self.mm, off)
      if seq == self.next + 1:
        yield typ, (x, y, z), ts
      self.next += 1


class SensorStream:
  """the sensor stream's reader: connect() once, then events() blocks for each reading as it comes"""
  def __init__(self, address=STREAM):
    self.address = address
    self.sock = None
    self.f = None

  def connect(self) -> bool:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
      sock.connect(self.address)
      f = sock.makefile("rb")
      hdr = f.read(STREAM_HEADER.size)
      if len(hdr) != STREAM_HEADER.size or STREAM_HEADER.unpack(hdr) != (STREAM_MAGIC, STREAM_VERSION):
        raise ConnectionError(f"bad sensor stream header {hdr!r}")
    except OSError:
      sock.close()
      return False
    self.sock, self.f = sock, f
    return True

  def events(self):
    """(type, (x, y, z), timestamp ns) per reading until the stream closes"""
    try:
      while True:
        data = self.f.read(STREAM_EVENT.size)
        if len(data) != STREAM_EVENT.size:
          return
        typ, _, ts, x, y, z, *_bias = STREAM_EVENT.unpack(data)
        yield typ, (x, y, z), ts
    except OSError:
      return
    finally:
      self.close()

  def close(self):
    for c in (self.f, self.sock):
      try:
        if c is not None:
          c.close()
      except OSError:
        pass
    self.sock = self.f = None


def mount_from_gravity(g: np.ndarray) -> np.ndarray:
  """Rotation (rows: device x fwd, y right, z down in Android coordinates) from mean accelerometer reading g."""
  axis = int(np.argmax(np.abs(g[:2])))           # X or Y carries gravity in landscape
  up = np.zeros(3); up[axis] = np.sign(g[axis])  # the specific force points up at rest
  fwd = np.array([0.0, 0.0, -1.0])               # back camera looks along -Z
  down = -up
  right = np.cross(down, fwd)
  return np.stack([fwd, right, down])


def sensor_frame(dev) -> list[float]:
  """a device-frame vector (x forward, y right, z down) as comma's sensors report it (locationd: [-v[2], -v[1], -v[0]]).
  Plain floats: capnp refuses numpy's float64 ("unsupported type"), and s20sensord died at its first sample."""
  return [float(-dev[2]), float(-dev[1]), float(-dev[0])]


def too_late(t_ns: int, now_ns: int) -> bool:
  """a reading locationd would drop (and count as a bad input): too far from now, either way"""
  return abs(now_ns - t_ns) > MAX_AGE_NS


class AgeStats:
  """how late each sensor's readings come (ms) and how many were too late, printed every STATS_S"""
  def __init__(self):
    self.ages, self.late, self.t0 = {"accel": [], "gyro": []}, {"accel": 0, "gyro": 0}, time.monotonic()

  def add(self, typ: int, age_ns: int, late: bool):
    k = "accel" if typ == TYPE_ACCEL else "gyro"
    self.ages[k].append(age_ns / 1e6)
    self.late[k] += late

  def report(self, now: float):
    if now - self.t0 < STATS_S:
      return None
    parts = []
    for k, a in self.ages.items():
      if a:
        p50, p95 = np.percentile(a, [50, 95])
        parts.append(f"{k} {len(a)} readings, late ms p50 {p50:.0f} p95 {p95:.0f} max {max(a):.0f} min {min(a):.0f}, "
                     f"{self.late[k]} not sent (> {MAX_AGE_NS / 1e6:.0f} ms)")
    self.__init__()
    return "s20sensord: " + "; ".join(parts) if parts else None


def make_msg(typ: int, v, t_ns: int, R: np.ndarray):
  """(service, message) for one ring record (t_ns: its time in openpilot's clock), or None for a type openpilot does
  not take"""
  vec = sensor_frame(R @ np.asarray(v, dtype=np.float64))
  if typ == TYPE_ACCEL:
    msg = messaging.new_message("accelerometer", valid=True)
    e = msg.accelerometer
    e.init("acceleration").v = vec
    service = "accelerometer"
  elif typ in (TYPE_GYRO, TYPE_GYRO_UNCAL):
    msg = messaging.new_message("gyroscope", valid=True)
    e = msg.gyroscope
    e.init("gyroUncalibrated").v = vec
    service = "gyroscope"
  else:
    return None
  e.timestamp = t_ns
  e.source = log.SensorEventData.SensorSource.android
  return service, msg


def read_mount(path: str):
  """The saved mount (3x3 rotation), or None when it is missing or broken (e.g. full of 0 bytes after a power loss: the
  phone has no battery; json.load then raised at every start and no IMU data went out, 'sensor data error')."""
  try:
    with open(path) as f:
      R = np.array(json.load(f)["R"], dtype=np.float64)
  except (OSError, ValueError, KeyError, TypeError):
    return None
  if R.shape != (3, 3) or not np.isfinite(R).all() or not np.allclose(R @ R.T, np.eye(3), atol=1e-3):
    return None
  return R


def save_mount(path: str, R: np.ndarray, g: np.ndarray):
  tmp = path + ".tmp"
  with open(tmp, "w") as f:
    json.dump({"R": R.tolist(), "gravity_android": g.tolist()}, f)
    f.flush()
    os.fsync(f.fileno())  # on the flash before it replaces the old one (no battery)
  os.replace(tmp, path)


def load_or_find_mount(ring: ImuRing, path: str = MOUNT) -> np.ndarray:
  if os.path.exists(path) and not os.getenv("S20_IMU_RECAL"):
    R = read_mount(path)
    if R is not None:
      return R
    print(f"s20sensord: {path} broken, finding the mount from gravity again (keep the phone still)", flush=True)
  # the IMU bridge may be (re)starting: wait for it rather than exit (the manager does not start a process again)
  samples, waited = [], 0
  while len(samples) < 100:
    samples += [v for typ, v, _ in ring.read_new() if typ == TYPE_ACCEL]
    time.sleep(0.01)
    waited += 1
    if waited % 1000 == 0 and len(samples) < 20:
      print("s20sensord: no accelerometer data yet; is the IMU bridge (s20cam imu) running?", flush=True)
  g = np.mean(samples, axis=0)
  R = mount_from_gravity(g)
  save_mount(path, R, g)
  print(f"s20sensord: gravity {np.round(g, 2)} in Android frame -> mount saved to {path}")
  return R


def main():
  # the ring from the IMU bridge; a stale or broken one (no header yet) is waited out, not a crash at every start
  while True:
    try:
      ring = ImuRing(RING)
      break
    except (OSError, ValueError, AssertionError, struct.error) as e:
      if os.path.exists(RING):
        print(f"s20sensord: {RING} not ready ({e}), waiting for the IMU bridge", flush=True)
      time.sleep(1)
  R = load_or_find_mount(ring)
  # like comma's sensord: a small core of its own at real time priority, so busy big cores (modeld, controls) do not
  # delay the samples (locationd drops sensor messages whose timestamps are far from when they arrive)
  from openpilot.common.realtime import config_realtime_process
  config_realtime_process([2], 10)
  pm = messaging.PubMaster(["accelerometer", "gyroscope"])
  print("s20sensord: device frame rows (fwd, right, down) in Android axes:", R.tolist())
  stats = AgeStats()

  def publish(typ, v, ts):
    if typ not in (TYPE_ACCEL, TYPE_GYRO, TYPE_GYRO_UNCAL):
      return
    t = openpilot_ns(ts)
    now = time.monotonic_ns()
    late = too_late(t, now)
    stats.add(typ, now - t, late)
    if not late:
      out = make_msg(typ, v, t, R)
      if out is not None:
        pm.send(*out)
    line = stats.report(time.monotonic())
    if line:
      print(line, flush=True)

  stream = SensorStream()
  while True:
    if stream.connect():
      print("s20sensord: sensor stream connected (readings published as they come)", flush=True)
      for ev in stream.events():
        publish(*ev)
      print("s20sensord: sensor stream closed, imu.ring until it is back", flush=True)
      ring.next = ring.count()  # what the stream already sent is not sent again
    # no stream: imu.ring, polled, and the stream tried again now and then
    retry = time.monotonic() + STREAM_RETRY_S
    while time.monotonic() < retry:
      for ev in ring.read_new():
        publish(*ev)
      time.sleep(0.005)


if __name__ == "__main__":
  main()
