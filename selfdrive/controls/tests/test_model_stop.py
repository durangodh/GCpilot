"""The model's braking for a stop of its own let up while it is more than the stop takes (model_stop.py)"""
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.model_stop import AT_LEAD_FRAMES, HOLD_BP, RELIEF_MAX, ModelStop
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_planner, moving_sm, no_lead

STOP_DISTANCE = 5.5


def plan(x_end, v_end=0.):
  return SimpleNamespace(position=SimpleNamespace(x=[0., x_end]), velocity=SimpleNamespace(x=[8., v_end]))


def lead(d, v=0., status=True, radar=True):
  return SimpleNamespace(status=status, dRel=d, vLead=v, radar=radar)


def settle(v_ego, a_model, model, leads=()):
  """the point given stays where it is seen from the car: only the level it settles at"""
  stop = ModelStop(DT_MDL)
  for _ in range(60):
    stop.point = None
    a = stop.update(v_ego, a_model, model, leads, STOP_DISTANCE)
  return a


def test_more_braking_than_the_stop_takes_is_let_up():
  a = settle(8., -1., plan(70.))  # 0.6 m/s^2 takes it there
  assert -1. + RELIEF_MAX[0] - 1e-6 <= a + 1e-6 and a < -.45


@pytest.mark.parametrize("a_model", [.8, .1, -.3])
def test_no_more_braking_and_no_gas(a_model):
  a = settle(8., a_model, plan(70.))
  assert a_model <= a <= max(a_model, 0.)


@pytest.mark.parametrize("v_ego, model, leads", [
  (8., plan(35.), ()),                 # the stop is near: it takes 1.3
  (12., plan(75.), ()),
  (8., plan(70.), (lead(30.),)),       # a car stands before the stop point
  (8., plan(70.), (lead(90.), lead(30.))),
  (1.9, plan(20.), ()),                # the last of the stop
  (8., plan(70., v_end=6.), ()),       # not a stop
  (8., SimpleNamespace(position=SimpleNamespace(x=[]), velocity=SimpleNamespace(x=[])), ()),
])
def test_else_the_models_own(v_ego, model, leads):
  assert settle(v_ego, -1., model, leads) == pytest.approx(-1.)


def test_a_lead_past_the_stop_point_or_gone_changes_nothing():
  a = settle(8., -1., plan(70.))
  assert settle(8., -1., plan(70.), (lead(90.),)) == pytest.approx(a)
  assert settle(8., -1., plan(70.), (lead(0., status=False),)) == pytest.approx(a)


def test_the_brake_is_back_at_once_when_something_is_near():
  stop = ModelStop(DT_MDL)
  for _ in range(40):
    stop.update(8., -1., plan(70.), (), STOP_DISTANCE)
  assert stop.relief > .3
  for _ in range(6):  # 0.3 s
    a = stop.update(8., -3., plan(15.), (), STOP_DISTANCE)
  assert a == pytest.approx(-3.)


@pytest.mark.parametrize("front", [1.3, 1.6, 2.])
@pytest.mark.parametrize("seen_past", [0., 12.])
def test_the_car_still_stops_there(front, seen_past):
  """the model brakes more than needed and its plan ends past the place until the last 25 m"""
  def drive(on):
    stop, x, v, a, asked = ModelStop(DT_MDL), 0., 9., 0., [0.] * 9
    lows = []
    for _ in range(1000):
      left = 80. - x
      a_model = -front * v ** 2 / (2 * max(left, .5)) if v > 1. else -.4
      past = seen_past * float(np.clip(left / 25., 0., 1.))
      asked.append(max(stop.update(v, a_model, plan(max(left + past, .5)), (), STOP_DISTANCE) if on else a_model, -3.7))
      a += (asked[-9] - a) * DT_MDL / .2
      v, x = max(0., v + a * DT_MDL), x + v * DT_MDL
      lows.append(asked[-1])
      if v <= 0.:
        break
    return x, min(lows), len(lows) * DT_MDL
  x, hardest, _ = drive(True)
  x0, hardest0, _ = drive(False)
  assert x0 - .5 <= x < 81.
  assert hardest > hardest0 - .5


def test_in_the_planner():
  """the planner's own accel at the model's stop, and none of it once the driver takes over"""
  def end(stop_point):
    planner = make_planner()
    for _ in range(40):
      sm = no_lead(moving_sm(False, v_ego=8.))
      sm['modelV2'].action.desiredAcceleration = -1.
      sm['modelV2'].position.x, sm['modelV2'].position.t = [0., stop_point], [0., 10.]
      sm['modelV2'].velocity.x = [8., 0.]
      planner.model_stop.point = None
      planner.update(sm, 60.)
    return planner, planner.output_a_target
  planner, a = end(70.)
  assert -.65 < a < -.45
  assert end(30.)[1] == pytest.approx(-1.)
  sm = no_lead(moving_sm(False, v_ego=8.))
  sm['carState'].brakePressed = True
  planner.update(sm, 60.)
  assert planner.model_stop.relief == 0.


def behind(d, x_end, v_ego=5., a_model=-1., stop_distance=STOP_DISTANCE, first=0., frames=60, **k):
  """a car d m ahead; the model's plan ends `first` m before it and then at x_end"""
  stop = ModelStop(DT_MDL)
  for _ in range(AT_LEAD_FRAMES):
    stop.update(v_ego, a_model, plan(d - first), (lead(d, **k),), stop_distance)
  for _ in range(frames):
    stop.point = None
    a = stop.update(v_ego, a_model, plan(x_end), (lead(d, **k),), stop_distance)
  return a


def test_behind_a_standing_car_to_the_stop_distance():
  # 25 m ahead, the model wants to stop 7 m before it: the braking that ends 5.5 m (4.5 m) before it is lighter
  far, near = behind(25., 18.), behind(25., 18., stop_distance=4.5)
  assert -1. < far < near <= 0.
  # and once it takes more, that much
  need = 25. / (2 * (22. - 5.5 - 5. * .25))
  assert behind(22., 16., a_model=-1.5) == pytest.approx(-need, abs=.01)


@pytest.mark.parametrize("case", [
  dict(x_end=25. - HOLD_BP[1] - 1.),              # the model's stop came far before the car: something else to stop for
  dict(x_end=18., first=5.),                    # it never was at the car: a red light with a car beyond it
  dict(x_end=18., radar=False),                 # a camera lead: its distance is not good enough
])
def test_a_stop_of_the_models_own_before_the_car(case):
  own = settle(5., -1., plan(case['x_end']))
  assert behind(25., **case) == pytest.approx(own, abs=.02)


def test_a_rolling_lead_does_not_move_the_models_stop_point():
  # a red light 16 m ahead, the lead drives on through it
  assert behind(20., 16., v_ego=8., v=9., a_model=-2.5) == pytest.approx(-2.5)


def test_another_car_starts_over():
  stop = ModelStop(DT_MDL)
  for _ in range(20):
    stop.update(5., -1., plan(25.), (lead(25.),), STOP_DISTANCE)
  assert stop.at_lead_frames == AT_LEAD_FRAMES
  stop.update(5., -1., plan(25.), (lead(35.),), STOP_DISTANCE)
  assert stop.at_lead_frames == 0


@pytest.mark.parametrize("stop_distance", [4.5, 5.5])
@pytest.mark.parametrize("short", [2., 6.])
def test_stops_behind_the_car_at_the_stop_distance(stop_distance, short):
  """the whole way: the model front-loads its braking to a place `short` m before the stop distance"""
  def drive(on):
    stop, x, v, a, asked = ModelStop(DT_MDL), 0., 9., 0., [0.] * 5
    for _ in range(1200):
      gap = 60. - x
      left = max(gap - stop_distance - short, .5 * (gap - stop_distance), .3)
      a_model = float(np.interp(v, [.5, 1.5], [-.4, max(-1.5 * v ** 2 / (2 * left), -3.5)]))
      end = left + min(short + stop_distance, .25 * left)
      asked.append(stop.update(v, a_model, plan(end), (lead(gap),), stop_distance) if on else a_model)
      a += (asked[-5] - a) * DT_MDL / .2
      v, x = max(0., v + a * DT_MDL), x + v * DT_MDL
      if v <= 0.:
        break
    return 60. - x, min(asked), _ * DT_MDL, max(abs(p - q) for p, q in zip(asked[15:], asked[20:], strict=False))
  gap, hardest, t, jump = drive(True)
  gap0, hardest0, t0, _ = drive(False)
  assert stop_distance - 1.5 < gap <= gap0 + .2
  assert t <= t0 + (gap0 - gap) / 4.  # it goes farther
  assert hardest >= hardest0 - .3
  assert jump < .4  # in 0.25 s
