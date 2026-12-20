"""
The S20 app's mount angle screen (MountMath.java) against openpilot's own transformations: a phone turned by a known
calibration rpy (rot_from_euler, as rpyCalib) gives a gravity reading; the app must find the same pitch, the physical
roll, and draw the horizon where openpilot's camera model puts it. The limits must be calibrationd's. Needs javac.
"""
import os, re, shutil, subprocess, tempfile, unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "app")
CALIBRATIOND = os.path.join(HERE, "..", "..", "openpilot", "selfdrive", "locationd", "calibrationd.py")
G = 9.81


def android_gravity(rpy, up_sign):
  """the Android gravity reading of a phone turned by calibration rpy (pitch > 0 = pointed down), in landscape with its
  back camera forward (-Z) and +X (up_sign 1) or -X (up_sign -1) up"""
  from openpilot.common.transformations.orientation import rot_from_euler
  up_dev = rot_from_euler(rpy) @ np.array([0.0, 0.0, -1.0])  # device frame: x forward, y right, z down
  fwd, right, down = up_dev * G
  # Android axes: forward = -Z, up = up_sign * X, right = forward x up = -up_sign * Y
  return np.array([-up_sign * down, -up_sign * right, -fwd])


def openpilot_horizon(rpy, xs):
  """y of the horizon at frame xs: level calib-frame directions through openpilot's camera model"""
  from openpilot.common.transformations.orientation import rot_from_euler
  from openpilot.common.transformations.camera import view_frame_from_device_frame, DEVICE_CAMERAS
  K = DEVICE_CAMERAS[("pc", "unknown")].narrow_road.intrinsics
  M = K @ view_frame_from_device_frame @ rot_from_euler(rpy)
  pts = []
  for t in np.linspace(-1.0, 1.0, 41):
    p = M @ np.array([1.0, t, 0.0])
    pts.append(p[:2] / p[2])
  pts = np.array(pts)
  return np.interp(xs, pts[:, 0], pts[:, 1])


def openpilot_ahead_x(yaw):
  from openpilot.common.transformations.orientation import rot_from_euler
  from openpilot.common.transformations.camera import view_frame_from_device_frame, DEVICE_CAMERAS
  K = DEVICE_CAMERAS[("pc", "unknown")].narrow_road.intrinsics
  p = K @ view_frame_from_device_frame @ rot_from_euler([0.0, 0.0, yaw]) @ np.array([1.0, 0.0, 0.0])
  return p[0] / p[2]


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "needs a JDK")
class TestMountMath(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    subprocess.run(["javac", "-d", cls.tmp.name, os.path.join(APP, "src", "ai", "s20", "ui", "MountMath.java"),
                    os.path.join(APP, "test", "ai", "s20", "ui", "MountMathCheck.java")], check=True, capture_output=True)

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def java(self, lines):
    r = subprocess.run(["java", "-cp", self.tmp.name, "ai.s20.ui.MountMathCheck"], input="\n".join(lines) + "\n",
                       capture_output=True, text=True, check=True)
    return r.stdout.split("\n")[:len(lines)]

  def test_limits_are_calibrationds(self):
    src = open(CALIBRATIOND).read()
    pitch = [float(v) for v in re.search(r"else:\s*\n\s*PITCH_LIMITS = np.array\(\[([^\]]+)\]\)", src).group(1).split(",")]
    yaw = [float(v) for v in re.search(r"YAW_LIMITS = np.array\(\[([^\]]+)\]\)", src).group(1).split(",")]
    f, cx, cy, up_max, down_max, yaw_max = map(float, self.java(["const"])[0].split())
    self.assertEqual((f, cx, cy), (2648.0, 964.0, 604.0))
    self.assertAlmostEqual(up_max, -np.degrees(pitch[0]), places=6)
    self.assertAlmostEqual(down_max, np.degrees(pitch[1]), places=6)
    self.assertAlmostEqual(yaw_max, np.degrees(yaw[1]), places=6)

  def test_pitch_roll_horizon_match_openpilot(self):
    cases = [(r, p) for r in (-4.0, -1.0, 0.0, 0.7, 3.0) for p in (-6.0, -2.0, 0.0, 2.5, 9.0)]
    for up_sign in (1, -1):
      out = self.java(["g %.12f %.12f %.12f" % tuple(android_gravity(np.radians([r, p, 0.0]), up_sign)) for r, p in cases])
      for (r, p), line in zip(cases, out, strict=True):
        pitch, roll, y0, ym, y1 = map(float, line.split())
        with self.subTest(up=up_sign, roll=r, pitch=p):
          # openpilot's sign: > 0 = pointed down. The app's pitch is the camera axis' own tilt, rpyCalib's pitch comes after
          # the roll (rot_from_euler): the same without roll, apart by second order with it (0.02 deg at 4 deg roll)
          self.assertAlmostEqual(pitch, p, delta=1e-6 if r == 0 else 0.05)
          self.assertAlmostEqual(roll, -r, delta=0.05)  # physical: > 0 = right side lower (calib roll > 0 = right side up)
          ref = openpilot_horizon(np.radians([r, p, 0.0]), [0.0, 964.0, 1928.0])
          np.testing.assert_allclose([y0, ym, y1], ref, atol=0.05)

  def test_limit_lines_match_openpilot(self):
    pitches = [-5.2, 0.0, 2.27, 9.74]
    out = self.java(["hp %f" % p for p in pitches] + ["ay %f" % y for y in (-3.96, 3.96)])
    for p, line in zip(pitches, out, strict=False):
      self.assertAlmostEqual(float(line), openpilot_horizon(np.radians([0.0, p, 0.0]), [964.0])[0], places=3)
    for y, line in zip((-3.96, 3.96), out[len(pitches):], strict=True):
      self.assertAlmostEqual(float(line), openpilot_ahead_x(np.radians(y)), places=3)
    # pointed left: straight ahead is right of the middle
    self.assertGreater(float(out[-1]), 964.0)

  def test_flat_or_no_gravity(self):
    self.assertEqual(self.java(["g 0 0 9.81", "g 0 0 0", "g 0.1 0.1 0.1"]), ["none", "none", "none"])


if __name__ == "__main__":
  unittest.main()
