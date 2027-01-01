"""Where a light in the recognition's picture is, by the camera's calibrated place: a traffic light hangs high, a car's lamps do not."""
import math

import numpy as np

from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.modeld.signal_light import GREEN
from s20.jetson.light.wire import FOCAL, HEIGHT, WIDTH

CALIB_AGE_S, LEAD_AGE_S = 2., .5
CAMERA_HEIGHT = 1.22     # m, where the calibration does not tell
# of a traffic light over the horizon, measured by others with the camera that the recognition is made for: none of 46 was lower than half a
# degree, and no red one of 471 had less than 0.21 degrees for each pixel of its height. At night this phone draws lamps larger: less is asked
MIN_DEG = .5
RED_DEG_PER_PX = .10
RADAR_TO_CAMERA = 1.52   # m
CAR_SIDE, CAR_TOP = 1.3, 1.8  # m, of the car ahead: from its middle, from the road to its highest lamp


def ray(u, v, rpy):
  """the direction of a pixel from the car, 1 m ahead (y right, z down); None: not ahead"""
  r = rot_from_euler(rpy).T @ np.array([1., (u - WIDTH / 2) / FOCAL, (v - HEIGHT / 2) / FOCAL])
  return r / r[0] if r[0] > 0 else None


def lamp(box, color):
  """the lit one's pixel: red is the left end, green the right one"""
  return box[0] + (.875 if color == GREEN else .125) * (box[2] - box[0]), (box[1] + box[3]) / 2


class Place:
  """of this picture's camera, and of the cars ahead"""
  def __init__(self, rpy=None, height=CAMERA_HEIGHT, leads=()):
    self.rpy, self.height, self.leads = rpy, height, leads

  @classmethod
  def read(cls, sm, fresh):
    """fresh(sm, service, seconds)"""
    calib = sm['liveCalibration']
    rpy = list(calib.rpyCalib)
    if not fresh(sm, 'liveCalibration', CALIB_AGE_S) or calib.calStatus != 'calibrated' or len(rpy) != 3 or not np.isfinite(rpy).all():
      return cls()
    height = list(calib.height)
    leads = ()
    if fresh(sm, 'radarState', LEAD_AGE_S):
      leads = tuple((lead.dRel + RADAR_TO_CAMERA, -lead.yRel) for lead in (sm['radarState'].leadOne, sm['radarState'].leadTwo)
                    if lead.status and math.isfinite(lead.dRel) and math.isfinite(lead.yRel) and lead.dRel > 0.)
    return cls(rpy, height[0] if height and .8 < height[0] < 2. else CAMERA_HEIGHT, leads)

  def is_car_lamp(self, box, color):
    """as low as the lamps of cars, or on the car ahead. Not known without the calibration"""
    if self.rpy is None:
      return False
    r = ray(*lamp(box, color), self.rpy)
    if r is None:
      return True
    up = math.degrees(math.atan2(-r[2], math.hypot(1., r[1])))
    if up < max(MIN_DEG, 0. if color == GREEN else RED_DEG_PER_PX * (box[3] - box[1])):
      return True
    return any(abs(r[1] * d - y) < CAR_SIDE and self.height - r[2] * d < CAR_TOP for d, y in self.leads)
