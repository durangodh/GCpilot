"""
The S20 camera's sideways position, taken out of the model's view (modeld): the model learned comma devices mounted
on the car's centre line, but a phone (and its camera, at one corner of the phone) often sits a few cm to one side.
Calibration fixes the camera's angle, not that shift, so the model sees the lane from beside the centre and the car
keeps to that side.

modeld warps each camera frame into the model's input as if the camera sat on the centre line: for the road surface
(where lanes are) a sideways move is a plane homography, H = I - c n^T / h (c the camera's position from the centre
in the calibrated frame, n the road normal, h the camera's height above the road). Far points (the road's end, the
horizon) do not move; near road points move by the whole shift. Both the road and the wide camera get it.

Set in /s20share/camera.conf: camera_offset_cm=<cm the camera sits LEFT of the car's centre line> (- right, 0 off,
limit 30), read every 2 s. LatOffsetCm (s20/controls/lat_offset.py) is a curvature bias for the same problem; use one
of the two.
"""
import os
import time

import numpy as np

from openpilot.common.transformations.camera import view_frame_from_device_frame
from openpilot.common.transformations.model import calib_from_medmodel, calib_from_sbigmodel, get_warp_matrix
from openpilot.common.transformations.orientation import rot_from_euler

LIMIT_CM = 30.0
CAMERA_HEIGHT = 1.22  # m, openpilot's assumed camera height above the road
KEY = "camera_offset_cm"


def road_shift(offset_cm: float, height: float = CAMERA_HEIGHT) -> np.ndarray:
  """calib frame (x forward, y right, z down) rays from the centre line -> rays from the camera `offset_cm` left of it,
  for points on the road (z = height)"""
  c = np.array([0.0, -offset_cm / 100.0, 0.0])
  n = np.array([0.0, 0.0, 1.0])
  return np.eye(3) - np.outer(c, n) / height


def warp_matrix(device_from_calib_euler: np.ndarray, intrinsics: np.ndarray, bigmodel_frame: bool, offset_cm: float) -> np.ndarray:
  """get_warp_matrix, with the camera's sideways position taken out"""
  if offset_cm == 0:
    return get_warp_matrix(device_from_calib_euler, intrinsics, bigmodel_frame)
  calib_from_model = calib_from_sbigmodel if bigmodel_frame else calib_from_medmodel
  camera_from_calib = intrinsics @ view_frame_from_device_frame @ rot_from_euler(device_from_calib_euler)
  return camera_from_calib @ road_shift(offset_cm) @ calib_from_model


def read_offset(path: str) -> float:
  try:
    with open(path) as f:
      for line in f:
        k, eq, v = line.split("#", 1)[0].partition("=")
        if eq and k.strip() == KEY:
          return max(-LIMIT_CM, min(LIMIT_CM, float(v)))
  except (OSError, ValueError):
    pass
  return 0.0


class CameraOffset:
  def __init__(self, path: str | None = None):
    self.path = path or os.path.join(os.getenv("S20_SHARE", "/s20share"), "camera.conf")
    self.cm, self.next_read = 0.0, 0.0

  def get(self) -> float:
    now = time.monotonic()
    if now >= self.next_read:
      self.next_read = now + 2.0
      self.cm = read_offset(self.path)
    return self.cm
