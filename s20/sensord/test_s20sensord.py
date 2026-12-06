import os
import struct
import tempfile
import unittest

import numpy as np

from s20.sensord.s20sensord import HDR, MAGIC, REC, TYPE_ACCEL, ImuRing, mount_from_gravity, sensor_frame

CAP = 64


class Writer:
  """the Android side (Sensors.java): a new ring starts at count 0 in the same file"""
  def __init__(self, path):
    self.path = path
    self.reset()

  def reset(self):
    with open(self.path, "wb") as f:
      f.write(struct.pack("<4IQ", MAGIC, 1, REC, CAP, 0).ljust(HDR, b"\0") + b"\0" * (CAP * REC))
    self.n = 0

  def write(self, k):
    with open(self.path, "r+b") as f:
      for _ in range(k):
        f.seek(HDR + (self.n % CAP) * REC)
        f.write(struct.pack("<QI3fq", self.n + 1, TYPE_ACCEL, 0.0, 0.0, -9.8, self.n).ljust(REC, b"\0"))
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
