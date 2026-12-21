"""
Settings -> Mount angle (selfdrive/ui/qt/offroad/mount_math.h) against openpilot's own transformations: a phone turned by
a known calibration rpy (rot_from_euler, as rpyCalib) gives an accelerometer reading; the screen must find the same
pitch, the physical roll, and draw the horizon where openpilot's camera model puts it on the S20 road frame
(1920x1440, the focal length the road view uses). The limits must be calibrationd's. Needs a C++ compiler.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = os.path.join(HERE, "..", "qt", "offroad", "mount_math.h")
CALIBRATIOND = os.path.join(HERE, "..", "..", "locationd", "calibrationd.py")
G = 9.81
F, CX, CY = 3000.0 * 1920 / 4032 * 4 / 3, 960.0, 720.0  # the road view's fallback focal length, frame centre
K = np.array([[F, 0, CX], [0, F, CY], [0, 0, 1.0]])
# common/transformations/camera.py view_frame_from_device_frame (device x forward, y right, z down -> view x right,
# y down, z forward), not imported: camera.py pulls in the hardware module
VIEW_FROM_DEVICE = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]])

CHECK = r"""
#include <cstdio>
#include <cstring>
#include "mount_math.h"
using namespace mount_math;
int main() {
  char cmd[16];
  double a, b, c, f, cx, cy;
  while (scanf("%15s", cmd) == 1) {
    if (!strcmp(cmd, "g")) {
      scanf("%lf %lf %lf %lf %lf %lf", &a, &b, &c, &f, &cx, &cy);
      double u[3];
      if (!upInCamera(a, b, c, u)) { printf("none\n"); continue; }
      printf("%.9f %.9f %.9f %.9f %.9f\n", pitch(u), roll(u), horizonY(u, 0, f, cx, cy), horizonY(u, cx, f, cx, cy),
             horizonY(u, 2 * cx, f, cx, cy));
    } else if (!strcmp(cmd, "hp")) {
      scanf("%lf %lf %lf", &a, &f, &cy);
      printf("%.9f\n", horizonYAtPitch(a, f, cy));
    } else if (!strcmp(cmd, "ay")) {
      scanf("%lf %lf %lf", &a, &f, &cx);
      printf("%.9f\n", aheadXAtYaw(a, f, cx));
    } else if (!strcmp(cmd, "const")) {
      printf("%.12f %.12f %.12f %.12f\n", PITCH_UP_MAX, PITCH_DOWN_MAX, YAW_MAX, PITCH_MID);
    }
  }
}
"""


def accel_reading(rpy, up_sign):
  """the accelerometer of a phone turned by calibration rpy (pitch > 0 = pointed down), in landscape with its rear
  camera forward (-z) and +x (up_sign 1) or -x (up_sign -1) up"""
  from openpilot.common.transformations.orientation import rot_from_euler
  up_dev = rot_from_euler(rpy) @ np.array([0.0, 0.0, -1.0])  # device frame: x forward, y right, z down
  fwd, right, down = up_dev * G
  # Android axes: forward = -z, up = up_sign * x, right = forward x up = -up_sign * y
  return np.array([-up_sign * down, -up_sign * right, -fwd])


def openpilot_horizon(rpy, xs):
  """y of the horizon at frame xs: level calib-frame directions through openpilot's camera model"""
  from openpilot.common.transformations.orientation import rot_from_euler
  M = K @ VIEW_FROM_DEVICE @ rot_from_euler(rpy)
  pts = np.array([(M @ np.array([1.0, t, 0.0]))[:2] / (M @ np.array([1.0, t, 0.0]))[2] for t in np.linspace(-1.0, 1.0, 41)])
  return np.interp(xs, pts[:, 0], pts[:, 1])


def openpilot_ahead_x(yaw):
  from openpilot.common.transformations.orientation import rot_from_euler
  p = K @ VIEW_FROM_DEVICE @ rot_from_euler([0.0, 0.0, yaw]) @ np.array([1.0, 0.0, 0.0])
  return p[0] / p[2]


@unittest.skipUnless(shutil.which("g++"), "needs g++")
class TestMountMath(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    src = os.path.join(cls.tmp.name, "check.cc")
    with open(src, "w") as f:
      f.write(CHECK)
    cls.exe = os.path.join(cls.tmp.name, "check")
    subprocess.run(["g++", "-std=c++17", "-O1", "-I", os.path.dirname(HEADER), src, "-o", cls.exe], check=True)

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def run_check(self, lines):
    out = subprocess.run([self.exe], input="\n".join(lines) + "\n", capture_output=True, text=True, check=True).stdout
    return out.strip().splitlines()

  def test_limits_are_calibrationd(self):
    src = open(CALIBRATIOND).read()
    pitch = re.search(r"else:\s*\n\s*PITCH_LIMITS = np\.array\(\[([^\]]+)\]\)", src).group(1)
    yaw = re.search(r"YAW_LIMITS = np\.array\(\[([^\]]+)\]\)", src).group(1)
    up, down = (float(v) for v in pitch.split(","))
    yaw_max = float(yaw.split(",")[1])
    got = [float(v) for v in self.run_check(["const"])[0].split()]
    self.assertAlmostEqual(got[0], -np.degrees(up), places=9)
    self.assertAlmostEqual(got[1], np.degrees(down), places=9)
    self.assertAlmostEqual(got[2], np.degrees(yaw_max), places=9)
    self.assertAlmostEqual(got[3], (np.degrees(down) + np.degrees(up)) / 2, places=9)

  def test_pitch_roll_horizon(self):
    cases = [(r, p, s) for r in (-4.0, -1.0, 0.0, 0.5, 3.0) for p in (-6.0, -2.0, 0.0, 2.3, 5.0, 9.0) for s in (1, -1)]
    lines = []
    for r, p, s in cases:
      g = accel_reading(np.radians([r, p, 0.0]), s)
      lines.append(f"g {g[0]:.12f} {g[1]:.12f} {g[2]:.12f} {F} {CX} {CY}")
    for (r, p, s), out in zip(cases, self.run_check(lines), strict=True):
      with self.subTest(roll=r, pitch=p, up_sign=s):
        pitch, roll, y0, y1, y2 = (float(v) for v in out.split())
        # rot_from_euler turns pitch after roll: the same pitch with no roll, a second-order difference with it
        self.assertAlmostEqual(pitch, p, delta=1e-6 if r == 0 else 0.05)
        self.assertAlmostEqual(roll, -r, delta=0.05)  # calibration roll > 0 = right side up
        want = openpilot_horizon(np.radians([r, p, 0.0]), [0.0, CX, 2 * CX])
        np.testing.assert_allclose([y0, y1, y2], want, atol=0.05)

  def test_limit_lines(self):
    for p in (-5.2, 0.0, 2.27, 9.74):
      want = openpilot_horizon(np.radians([0.0, p, 0.0]), [CX])[0]
      self.assertAlmostEqual(float(self.run_check([f"hp {p} {F} {CY}"])[0]), want, delta=0.01)
    for yaw in (-3.96, 0.0, 3.96):
      self.assertAlmostEqual(float(self.run_check([f"ay {yaw} {F} {CX}"])[0]), openpilot_ahead_x(np.radians(yaw)), delta=0.01)

  def test_no_reading(self):
    self.assertEqual(self.run_check([f"g 0 0 0 {F} {CX} {CY}", f"g 0 0 9.81 {F} {CX} {CY}", f"g 30 0 0 {F} {CX} {CY}"]),
                     ["none", "none", "none"])


if __name__ == "__main__":
  unittest.main()
