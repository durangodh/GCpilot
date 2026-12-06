"""camera_offset: the warp that takes the camera's sideways position out of the model's view."""
import os, tempfile, unittest
import numpy as np

from openpilot.common.transformations.camera import DEVICE_CAMERAS, view_frame_from_device_frame
from openpilot.common.transformations.model import get_warp_matrix, medmodel_frame_from_calib_frame
from s20.controls.camera_offset import CameraOffset, read_offset, warp_matrix

K = DEVICE_CAMERAS[("tici", "ar0231")].narrow_road.intrinsics
EULER = np.zeros(3)


def pixel(m, x):
  p = m @ x
  return p[:2] / p[2]


class TestCameraOffset(unittest.TestCase):
  def test_zero_is_comma(self):
    np.testing.assert_allclose(warp_matrix(EULER, K, False, 0.0), get_warp_matrix(EULER, K, False))

  def test_road_points_seen_from_the_shifted_camera(self):
    # camera 10 cm left of the centre line: a road point is seen from there, the model input shows it from the centre
    w = warp_matrix(EULER, K, False, 10.0)
    cam = np.array([0.0, -0.10, 0.0])
    for x in ([8.0, 0.0, 1.22], [20.0, 1.8, 1.22], [60.0, -1.8, 1.22]):
      x = np.array(x)
      model_px = medmodel_frame_from_calib_frame[:, :3] @ x
      want = pixel(K @ view_frame_from_device_frame, x - cam)  # where the real camera sees it
      np.testing.assert_allclose(pixel(w, model_px), want, atol=1e-6)
    # without the shift the near point would land elsewhere by several pixels
    near = medmodel_frame_from_calib_frame[:, :3] @ np.array([8.0, 0.0, 1.22])
    self.assertGreater(abs(pixel(get_warp_matrix(EULER, K, False), near)[0] - pixel(w, near)[0]), 20)

  def test_far_points_stay(self):
    w0, w = get_warp_matrix(EULER, K, True), warp_matrix(EULER, K, True, 20.0)
    horizon = np.array([1.0, 0.1, 0.0])  # a ray along the road's horizon
    p = np.linalg.inv(w0) @ (K @ view_frame_from_device_frame @ horizon)
    np.testing.assert_allclose(pixel(w, p), pixel(w0, p), atol=1e-6)

  def test_conf(self):
    with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
      f.write("widef=608\ncamera_offset_cm = 4.5  # left\n")
    try:
      self.assertEqual(read_offset(f.name), 4.5)
      self.assertEqual(CameraOffset(f.name).get(), 4.5)
      with open(f.name, "w") as g:
        g.write("camera_offset_cm=-99\n")
      self.assertEqual(read_offset(f.name), -30.0)
    finally:
      os.unlink(f.name)
    self.assertEqual(read_offset("/nonexistent"), 0.0)


if __name__ == "__main__":
  unittest.main()
