from types import SimpleNamespace as N

import numpy as np

from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed


def model(yaw_rate, v=20.0):
  t = np.linspace(0, 10, 33)
  yaw = np.where((t > 2) & (t < 5), yaw_rate, 0.0)
  return N(position=N(t=t), velocity=N(x=np.full(33, v)), orientationRate=N(z=yaw))


def test_curve_speed_shown_while_slowing():
  c = CurveSpeed(0.05)
  for _ in range(40):
    off = c.update(model(0.2), 0.0)  # 100 m radius at 72 km/h: 2.8 m/s^2 sideways at about 60 km/h
  assert off < 0
  assert abs(c.target_kph - 60.2) < 0.5


def test_none_on_a_straight_or_a_gentle_curve():
  c = CurveSpeed(0.05)
  for _ in range(40):
    c.update(model(0.0), 0.0)
  assert c.target_kph == 0.0
  for _ in range(40):
    c.update(model(0.05), 0.0)  # 1.0 m/s^2 sideways: no slowdown, nothing shown
  assert c.target_kph == 0.0
