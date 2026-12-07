"""
s20imu (s20/android/imu, the native IMU program): its ring writer (ring.h) built for this machine and read back with
s20sensord's own reader, against the layout the Java bridge (Sensors.java) writes; and the committed arm64 binary,
built again from the sources as they are now (imu/s20imu.src.sha256).
"""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest

from s20.sensord.s20sensord import HDR, MAGIC, REC, ImuRing

HERE = os.path.dirname(os.path.abspath(__file__))
IMU = os.path.join(HERE, "..", "imu")
BIN = os.path.join(IMU, "s20imu")
JAVA = os.path.join(HERE, "..", "src", "s20cam", "Sensors.java")

DRIVER = r"""
#include <stdlib.h>
#include "ring.h"
int main(int argc, char **argv) {
  s20_ring r = {0};
  if (argc < 3 || s20_ring_open(&r, argv[1])) return 1;
  int n = atoi(argv[2]);
  for (int i = 0; i < n; i++) {
    float v[3] = {(float)i, (float)-i, i * 0.5f};
    s20_ring_put(&r, i % 2 ? 16 : 1, v, 1000000000LL + i);
  }
  s20_ring_close(&r);
  return 0;
}
"""


@unittest.skipUnless(shutil.which("gcc"), "needs gcc")
class TestRing(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    src = os.path.join(cls.tmp.name, "driver.c")
    with open(src, "w") as f:
      f.write(DRIVER)
    cls.exe = os.path.join(cls.tmp.name, "driver")
    subprocess.run(["gcc", "-std=c11", "-D_GNU_SOURCE", "-O2", "-Wall", "-Wextra", "-Werror", "-I", IMU, "-o", cls.exe, src], check=True)

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def setUp(self):
    self.ring = os.path.join(self.tmp.name, "imu.ring")
    if os.path.exists(self.ring):
      os.remove(self.ring)

  def write(self, n):
    subprocess.run([self.exe, self.ring, str(n)], check=True)

  def header(self):
    with open(self.ring, "rb") as f:
      return struct.unpack("<4I3Q", f.read(40))

  def test_same_layout_as_the_java_bridge(self):
    with open(JAVA) as f:
      java = f.read()
    self.assertEqual(int(re.search(r"MAGIC = (0x[0-9a-fA-F]+)", java).group(1), 16), MAGIC)
    cap, rec, hdr = map(int, re.search(r"CAP = (\d+), REC = (\d+), HDR = (\d+)", java).groups())
    self.write(10)
    self.assertEqual(self.header(), (MAGIC, 1, REC, cap, 10, 5, 5))
    self.assertEqual((rec, hdr), (REC, HDR))
    self.assertEqual(os.path.getsize(self.ring), HDR + cap * REC)
    self.assertEqual(os.stat(self.ring).st_mode & 0o777, 0o644)

  def test_read_by_s20sensord(self):
    self.write(0)
    r = ImuRing(self.ring)
    self.write(10)  # the program started again: the ring made anew, count from 0
    got = list(r.read_new())
    self.assertEqual(len(got), 10)
    for i, (typ, v, ts) in enumerate(got):
      self.assertEqual(typ, 16 if i % 2 else 1)
      self.assertEqual(v, (float(i), float(-i), i * 0.5))
      self.assertEqual(ts, 1000000000 + i)
    # restarted again with fewer records than read: the reader follows from 0
    self.write(3)
    self.assertEqual([ts for _, _, ts in r.read_new()], [1000000000, 1000000001, 1000000002])

  def test_wraps_around(self):
    self.write(5000)
    r = ImuRing(self.ring)
    r.next = 0
    got = list(r.read_new())
    cap = self.header()[3]
    first = 5000 - cap + 16  # what s20sensord skips: overwritten, or about to be
    self.assertEqual(len(got), 5000 - first)
    self.assertEqual(got[0][2], 1000000000 + first)
    self.assertEqual(got[-1], (16, (4999.0, -4999.0, 2499.5), 1000000000 + 4999))
    self.assertEqual(self.header()[4:], (5000, 2500, 2500))


class TestBinary(unittest.TestCase):
  def test_arm64_android_executable(self):
    with open(BIN, "rb") as f:
      elf = f.read(64)
    self.assertEqual(elf[:4], b"\x7fELF")
    self.assertEqual(elf[4], 2)  # 64-bit
    self.assertEqual(struct.unpack_from("<H", elf, 18)[0], 183)  # AArch64
    self.assertTrue(os.access(BIN, os.X_OK))
    with open(BIN, "rb") as f:
      self.assertIn(b"/system/bin/linker64", f.read())

  def test_built_from_these_sources(self):
    h = hashlib.sha256()
    for name in ("s20imu.c", "ring.h", "stream.h"):
      with open(os.path.join(IMU, name), "rb") as f:
        h.update(f.read())
    with open(BIN + ".src.sha256") as f:
      self.assertEqual(f.read().strip(), h.hexdigest(), "sources changed: NDK=... bash s20/android/imu/build.sh")


if __name__ == "__main__":
  unittest.main()


STREAM_DRIVER = r"""
#include <stdio.h>
#include <stdlib.h>
#include "stream.h"
int main(int argc, char **argv) {
  if (argc < 3) return 1;
  int lfd = s20_stream_listen(argv[1]);
  if (lfd < 0) return 1;
  printf("ready\n");
  fflush(stdout);
  int fd = s20_stream_accept(lfd);
  if (fd < 0) return 2;
  int n = atoi(argv[2]);
  for (int i = 0; i < n; i++) {
    s20_event e = {.type = i % 2 ? 16 : 1, .timestamp = 1000000000LL + i, .v = {(float)i, (float)-i, i * 0.5f},
                   .bias = {0.25f, 0.f, 0.f}};
    if (s20_stream_send(fd, &e) < 0) return 3;
  }
  close(fd);
  return 0;
}
"""


@unittest.skipUnless(shutil.which("gcc"), "needs gcc")
class TestStream(unittest.TestCase):
  """stream.h (the sensor stream s20imu serves) read by s20sensord's SensorStream"""
  def test_events_in_order(self):
    from s20.sensord.s20sensord import SensorStream
    with tempfile.TemporaryDirectory() as tmp:
      src, exe = os.path.join(tmp, "stream.c"), os.path.join(tmp, "stream")
      with open(src, "w") as f:
        f.write(STREAM_DRIVER)
      subprocess.run(["gcc", "-std=c11", "-D_GNU_SOURCE", "-O2", "-Wall", "-Wextra", "-Werror", "-I", IMU, "-o", exe, src],
                     check=True)
      name = f"s20-sensors-test-{os.getpid()}"
      p = subprocess.Popen([exe, name, "500"], stdout=subprocess.PIPE, text=True)
      try:
        self.assertEqual(p.stdout.readline().strip(), "ready")
        s = SensorStream(b"\0" + name.encode())
        self.assertTrue(s.connect())
        got = list(s.events())
      finally:
        self.assertEqual(p.wait(timeout=10), 0)
    self.assertEqual(len(got), 500)
    self.assertEqual(got[0], (1, (0.0, -0.0, 0.0), 1000000000))
    self.assertEqual(got[499], (16, (499.0, -499.0, 249.5), 1000000499))

  def test_no_stream(self):
    from s20.sensord.s20sensord import SensorStream
    self.assertFalse(SensorStream(b"\0s20-sensors-none-" + str(os.getpid()).encode()).connect())
