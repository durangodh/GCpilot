"""The cruise accel from the predicted speed: little swing around the set speed, and hardly slower uphill."""
from collections import deque

import numpy as np
import pytest

from openpilot.selfdrive.controls.lib.longitudinal_planner_np import CRUISE_HILL_MAX, CruiseSpeed
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_planner, make_sm

G = 9.81


def drive(v0, set_kph, seconds, delay=0.4, lag=0.3, grade=lambda t: 0., atc=False, model_accel=1.0):
  """no lead; the car follows the plan late. Returns times, speeds (km/h) and the planned accels"""
  planner = make_planner()
  dt, steps = 0.01, 5
  v, a_car, a = v0 / 3.6, 0., 0.
  queue = deque([0.] * int(delay / dt))
  out = []
  for i in range(int(seconds / dt)):
    t = i * dt
    if i % steps == 0:
      sm = make_sm(False)
      sm['carState'].vEgo, sm['carState'].aEgo, sm['carState'].standstill = v, a, v < 0.01
      sm['carState'].vCruise = float(set_kph(t))
      sm['radarState'].leadOne.status = False
      sm['modelV2'].action.desiredAcceleration = model_accel
      if i == 0:
        sm['controlsState'].longControlState = 'off'
      planner.update(sm, atc_slowdown=atc)
      out.append((t, v * 3.6, planner.output_a_target))
    queue.append(planner.output_a_target)
    a_car += (queue.popleft() - a_car) * dt / (lag + dt)
    a = a_car - G * grade(t)
    v = max(0., v + a * dt)
  return np.array(out).T


@pytest.mark.parametrize('v0, v1, atc, most', [(60., 80., False, 2.), (80., 60., False, 1.5), (60., 30., True, 2.5)])
def test_little_swing_at_a_new_set_speed(v0, v1, atc, most):
  t, v, _ = drive(v0, lambda t: v0 if t < 2. else v1, 40., atc=atc)
  past = (v - v1) * np.sign(v1 - v0)
  assert past.max() < most
  assert np.abs(v[t > 30.] - v1).max() < 0.3


def test_hardly_slower_uphill():
  t, v, _ = drive(80., lambda t: 80., 60., grade=lambda t: 0.04 if t > 10. else 0.)
  assert v.min() > 76.5
  assert v[t > 40.].min() > 78.5
  assert v.max() < 80.5


def test_downhill_stays_near_the_set_speed():
  t, v, _ = drive(80., lambda t: 80., 60., grade=lambda t: -0.04 if t > 10. else 0.)
  assert v.max() < 83.5
  assert v[t > 40.].max() < 81.5


def test_the_same_as_measured_when_the_car_follows():
  speed = CruiseSpeed(0.05)
  speed.reset(20.)
  v = 20.
  for _ in range(400):
    predicted, a_hill = speed.update(v)
    speed.follow(1., 1.)
    v += 0.05
  assert predicted == pytest.approx(v, abs=0.1)
  assert abs(a_hill) < 0.02


def test_the_hill_part_is_limited():
  speed = CruiseSpeed(0.05)
  speed.reset(20.)
  for _ in range(2000):
    predicted, a_hill = speed.update(20.)
    speed.follow(2., 2.)
  assert a_hill <= CRUISE_HILL_MAX
  speed.reset(10.)
  assert speed.update(10.) == (10., 0.)
