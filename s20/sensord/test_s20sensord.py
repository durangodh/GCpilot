import os
import struct
import tempfile
import unittest

from s20.sensord.s20sensord import HDR, MAGIC, REC, TYPE_ACCEL, ImuRing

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


if __name__ == "__main__":
  unittest.main()
