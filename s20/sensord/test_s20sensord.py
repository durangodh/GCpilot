import os
import struct
import tempfile
import unittest

import numpy as np

from s20.sensord.s20sensord import (HDR, MAGIC, MAX_AGE_NS, REC, STATS_S, TYPE_ACCEL, TYPE_GYRO, AgeStats, ImuRing,
                                    load_or_find_mount, make_msg, mount_from_gravity, read_mount, save_mount,
                                    sensor_frame, too_late)

CAP = 64


class Writer:
  """the Android side (Sensors.java): a new ring starts at count 0 in the same file"""
  def __init__(self, path, cap=CAP, v=(0.0, 0.0, -9.8)):
    self.path, self.cap, self.v = path, cap, v
    self.reset()

  def reset(self):
    with open(self.path, "wb") as f:
      f.write(struct.pack("<4IQ", MAGIC, 1, REC, self.cap, 0).ljust(HDR, b"\0") + b"\0" * (self.cap * REC))
    self.n = 0

  def write(self, k):
    with open(self.path, "r+b") as f:
      for _ in range(k):
        f.seek(HDR + (self.n % self.cap) * REC)
        f.write(struct.pack("<QI3fq", self.n + 1, TYPE_ACCEL, *self.v, self.n).ljust(REC, b"\0"))
        self.n += 1
      f.seek(16)
      f.write(struct.pack("<Q", self.n))


class TestImuRing(unittest.TestCase):
  def setUp(self):
    self.path = os.path.join(tempfile.mkdtemp(), "imu.ring")
    self.w = Writer(self.path)

  def test_reads_new(self):
    r = ImuRing(self.path)
    self.w.write(5)
    self.assertEqual(len(list(r.read_new())), 5)
    self.assertEqual(list(r.read_new()), [])

  def test_follows_bridge_restart(self):
    r = ImuRing(self.path)
    self.w.write(200)
    list(r.read_new())
    self.w.reset()  # camera bridge restarted: the ring starts again from 0
    self.w.write(10)
    self.assertEqual(len(list(r.read_new())), 10)
    self.w.write(3)
    self.assertEqual(len(list(r.read_new())), 3)


class TestMount(unittest.TestCase):
  """the saved mount: a broken file (0 bytes after a power loss) is found from gravity again, not a crash"""
  def setUp(self):
    d = tempfile.mkdtemp()
    self.path = os.path.join(d, "imu_mount.json")
    self.w = Writer(os.path.join(d, "imu.ring"), cap=256, v=(0.0, 9.8, 0.0))  # landscape: gravity on Android Y
    self.R = mount_from_gravity(np.array([0.0, 9.8, 0.0]))

  def test_saved_mount_read_back(self):
    save_mount(self.path, self.R, np.array([0.0, 9.8, 0.0]))
    np.testing.assert_allclose(read_mount(self.path), self.R)

  def test_broken_mount_found_again(self):
    for bad in (b"\0" * 120, b"", b'{"R": [[1, 0], [0, 1]]}', b'{"R": [[2, 0, 0], [0, 2, 0], [0, 0, 2]]}', b"{not json"):
      with open(self.path, "wb") as f:
        f.write(bad)
      self.assertIsNone(read_mount(self.path), bad)
    ring = ImuRing(self.w.path)
    self.w.write(120)
    R = load_or_find_mount(ring, self.path)
    np.testing.assert_allclose(R, self.R)
    np.testing.assert_allclose(read_mount(self.path), R)


class TestMessages(unittest.TestCase):
  """the messages s20sensord sends, built as in its loop (capnp refused numpy floats: it died at the first sample)"""
  def setUp(self):
    self.R = mount_from_gravity(np.array([9.88, 0.08, 0.62]))  # the phone's saved mount, 2026-12-06

  def test_accelerometer(self):
    service, msg = make_msg(TYPE_ACCEL, (9.88, 0.08, 0.62), 10**9, self.R)
    self.assertEqual(service, "accelerometer")
    v = list(msg.accelerometer.acceleration.v)
    np.testing.assert_allclose(v, [9.88, 0.08, 0.62], atol=1e-5)  # at rest: [+g, 0, 0] like comma's sensord
    self.assertGreater(msg.accelerometer.timestamp, 0)
    self.assertTrue(msg.valid)

  def test_gyroscope(self):
    service, msg = make_msg(TYPE_GYRO, (0.01, 0.0, -0.01), 10**9, self.R)
    self.assertEqual(service, "gyroscope")
    self.assertEqual(len(msg.gyroscope.gyroUncalibrated.v), 3)

  def test_other_types_skipped(self):
    self.assertIsNone(make_msg(99, (0.0, 0.0, 0.0), 10**9, self.R))


class TestLate(unittest.TestCase):
  """readings locationd would drop and count as bad inputs (> 100 ms from their log time) are not sent"""
  def test_too_late(self):
    now = 10**12
    self.assertFalse(too_late(now - 50_000_000, now))
    self.assertFalse(too_late(now - MAX_AGE_NS, now))
    self.assertTrue(too_late(now - MAX_AGE_NS - 1, now))
    self.assertTrue(too_late(now + MAX_AGE_NS + 1, now))  # from the future (a clock off) too
    self.assertLess(MAX_AGE_NS, 100_000_000)  # under locationd's limit

  def test_stats(self):
    st = AgeStats()
    for i in range(100):
      st.add(TYPE_ACCEL, (40 + i) * 1_000_000, i >= 95)
      st.add(TYPE_GYRO, 5_000_000, False)
    self.assertIsNone(st.report(st.t0 + 1))
    line = st.report(st.t0 + STATS_S)
    self.assertIn("accel 100 readings", line)
    self.assertIn("5 not sent", line)
    self.assertIn("gyro 100 readings", line)
    self.assertEqual(st.ages["accel"], [])  # counted anew


class TestSensorFrame(unittest.TestCase):
  """the readings in comma's sensor frame: locationd turns them back into the device frame (x fwd, y right, z down)"""
  def test_locationd_gets_the_device_frame_back(self):
    import openpilot.selfdrive.locationd.locationd as ld
    src = open(ld.__file__).read()
    self.assertEqual(src.count("meas = np.array([-v[2], -v[1], -v[0]])"), 2)  # accelerometer and gyroscope
    d = np.array([0.1, -0.2, 0.3])
    v = sensor_frame(d)
    np.testing.assert_allclose([-v[2], -v[1], -v[0]], d)

  def test_at_rest_like_comma(self):
    # landscape, Android +X up (gravity's reaction along +X): comma's sensord reads about [+9.81, 0, 0] at rest
    g = np.array([9.81, 0.1, 0.2])
    R = mount_from_gravity(g)
    v = sensor_frame(R @ np.array([9.81, 0.0, 0.0]))
    np.testing.assert_allclose(v, [9.81, 0, 0], atol=1e-9)
    # turned the other way round (Android -X up): the same
    R = mount_from_gravity(-g)
    np.testing.assert_allclose(sensor_frame(R @ np.array([-9.81, 0.0, 0.0])), [9.81, 0, 0], atol=1e-9)

  def test_yaw_rate_on_the_device_z(self):
    # the car turning about the vertical: the phone's back camera looks along -Z, +X up, so the turn is about Android X;
    # in the device frame (z down) it must be the z rate, the one locationd checks against the camera's yaw
    R = mount_from_gravity(np.array([9.81, 0.0, 0.0]))
    v = sensor_frame(R @ np.array([0.2, 0.0, 0.0]))  # rad/s about Android +X (up)
    dev = [-v[2], -v[1], -v[0]]
    np.testing.assert_allclose(dev, [0, 0, -0.2], atol=1e-9)  # about up = minus about down


if __name__ == "__main__":
  unittest.main()


class TestSensorStream(unittest.TestCase):
  """the sensor stream (s20/android/imu/stream.h): header, then 40-byte events; a bad header is refused"""
  def serve(self, payload: bytes) -> bytes:
    import socket
    import threading
    name = b"\0s20-sensors-py-" + str(os.getpid()).encode() + str(id(payload)).encode()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(name)
    srv.listen(1)

    def run():
      c, _ = srv.accept()
      c.sendall(payload)
      c.close()
      srv.close()
    threading.Thread(target=run, daemon=True).start()
    return name

  def test_events(self):
    from s20.sensord.s20sensord import STREAM_EVENT, STREAM_HEADER, STREAM_MAGIC, STREAM_VERSION, SensorStream
    payload = STREAM_HEADER.pack(STREAM_MAGIC, STREAM_VERSION) + b"".join(
      STREAM_EVENT.pack(1 if i % 2 == 0 else 16, 0, 100 + i, float(i), 0.0, -9.5, 0.0, 0.0, 0.0) for i in range(10))
    s = SensorStream(self.serve(payload))
    self.assertTrue(s.connect())
    got = list(s.events())
    self.assertEqual(len(got), 10)
    self.assertEqual(got[3], (16, (3.0, 0.0, -9.5), 103))

  def test_bad_header(self):
    from s20.sensord.s20sensord import STREAM_HEADER, SensorStream
    s = SensorStream(self.serve(STREAM_HEADER.pack(0x1234, 1)))
    self.assertFalse(s.connect())
