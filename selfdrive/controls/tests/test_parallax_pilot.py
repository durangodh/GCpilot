"""parallax_pilot.py, parallax_auto.py: when the small network drives, and what may come of it"""
import math
from types import SimpleNamespace as NS

import numpy as np
import pytest

from cereal import car, log
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.selfdrive.controls.lib.parallax_auto import ACTIVE, CROSSING, CURVE, GREEN, NO_FORECAST, NONE, OFF, READY, RED, SECTION, \
  STOPPED_LEAD, Plan
from openpilot.selfdrive.controls.lib.parallax_pilot import LaneAssist, ParallaxPilot, ParallaxSteering, TRIM_MAX, read_switch
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.parallax import AUTO, RECORD, SPEED, STEER
from openpilot.selfdrive.modeld.parallax import OFF as MODE_OFF

Desire = log.Desire


class Scene(dict):
  def __init__(self, mode=AUTO, v=15.):
    super().__init__(carControl=car.CarControl.new_message(enabled=True, longActive=True, latActive=True),
                     carState=car.CarState.new_message(canValid=True, gearShifter='drive', vEgo=v),
                     livePose=log.LivePose.new_message(inputsOK=True, sensorsOK=True, posenetOK=True),
                     radarState=log.RadarState.new_message(), modelV2=log.ModelDataV2.new_message(big=True, frameId=100),
                     s20Parallax=NS(mode=mode, frameId=99, accel=-1., curvature=.01, shouldStop=False, jetson=True))
    self['livePose'].angularVelocityDevice.valid = True
    self.valid, self.alive, self.seen = (dict.fromkeys(self, True) for _ in range(3))
    self.mode, self.on, self.autospeed = mode, True, True
    self.pilot, self.plan, self.now = ParallaxPilot(), Plan(), 10.

  def step(self, seconds=.05):
    for _ in range(round(seconds / .05)):
      self.now += .05
      self.logMonoTime = dict.fromkeys(self, int(self.now * 1e9))
      self.out = self.pilot.update(self, self.now, self.mode, self.on, self.autospeed, self.plan)
    return self.pilot.state

  def slowing(self):
    v = self['carState'].vEgo
    self['modelV2'].velocity.t = [0., 2., 4., 6., 8.]
    self['modelV2'].velocity.x = [v, v - 2., v - 5., v - 8., v - 9.]


def test_it_only_slows_down_and_stops():
  sm = Scene(SPEED)
  sm.plan.a_target = .5
  assert sm.step() == ACTIVE and sm.out == (-1., False) and sm.pilot.lower and not sm.pilot.steer
  sm['s20Parallax'].accel = 1.5
  sm.step()
  assert sm.out == (.5, False) and not sm.pilot.lower  # never faster than the plan
  sm['s20Parallax'].accel = -3.5
  sm.step()
  assert sm.out[0] == pytest.approx(-3.5)
  sm['s20Parallax'].accel, sm['s20Parallax'].shouldStop = 0., True
  sm.step()
  assert sm.out == (0., True)


def test_the_plan_that_brakes_harder_stays():
  sm = Scene(SPEED)
  sm.plan.a_target, sm.plan.should_stop = -2.5, True
  sm.step()
  assert sm.out == (-2.5, True) and not sm.pilot.lower


@pytest.mark.parametrize('change, state', [
  (dict(on=False), OFF), (dict(autospeed=False), OFF), (dict(mode=RECORD), NONE), (dict(mode=MODE_OFF), NONE),
  (dict(frame=90), NO_FORECAST), (dict(big=False), NO_FORECAST), (dict(valid=False), NO_FORECAST), (dict(accel=-4.), NO_FORECAST),
  (dict(gasPressed=True), READY), (dict(brakePressed=True), READY), (dict(gearShifter='reverse'), READY), (dict(longActive=False), READY)])
def test_the_plan_is_given_back(change, state):
  sm = Scene(STEER)
  assert sm.step() == ACTIVE and sm.pilot.steer
  for k, v in change.items():
    if k in ('on', 'autospeed', 'mode'):
      setattr(sm, k, v)
    elif k == 'frame':
      sm['s20Parallax'].frameId = v
    elif k == 'big':
      sm['modelV2'].big = v
    elif k == 'valid':
      sm.valid['s20Parallax'] = v
    elif k == 'accel':
      sm['s20Parallax'].accel = v
    elif k == 'longActive':
      sm['carControl'].longActive = v
    else:
      setattr(sm['carState'], k, v)
  assert sm.step() == state and sm.out == (0., False) and not sm.pilot.steer


@pytest.mark.parametrize('mode', [SPEED, STEER, AUTO])
def test_the_choice_is_kept_and_the_button_is_for_one_drive(mode):
  params = Params()
  params.put('ParallaxMode', mode)
  params.remove('ParallaxOn')
  assert read_switch(params) == (mode, True)
  params.put_bool('ParallaxOn', False)
  assert read_switch(params) == (mode, False)
  params.clear_all(ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION)  # the next start
  assert read_switch(params) == (mode, True)


def test_an_error_leaves_the_plan():
  sm = Scene(STEER)
  sm.step()
  sm.plan.a_target = -.3
  sm['radarState'] = sm['modelV2'] = None
  assert sm.step() == NO_FORECAST and sm.out == (-.3, False) and not sm.pilot.steer


@pytest.mark.parametrize('kind, sign', [(1, 1), (2, -1)])
def test_auto_through_a_turn(kind, sign):
  sm = Scene()
  sm.plan = Plan(route=True, turn_info=kind, turn_dist=200., atc_type='turn left' if kind == 1 else 'turn right')
  assert sm.step(1.) == READY and sm.out[0] == 0.
  sm.plan.turn_dist = 80.
  assert sm.step(.1) == READY
  assert sm.step(.3) == SECTION and sm.out[0] == -1. and sm.pilot.steer
  sm.plan.turn_dist = 5.
  sm.step()
  sm.plan.turn_dist, sm['carState'].vEgo = -3., 6.
  sm['carState'].steeringAngleDeg = sign * 60.
  sm['livePose'].angularVelocityDevice.z = -sign * math.radians(15.)
  assert sm.step(2.) == SECTION
  sm['carState'].steeringAngleDeg = 0.
  sm['livePose'].angularVelocityDevice.z = 0.
  assert sm.step(.8) == READY  # straight again


def test_auto_not_for_a_canceled_turn_or_without_the_guide():
  for change in (dict(atc_type='turn left canceled'), dict(atc_type='turn left prepare'), dict(route=False), dict(turn_info=5)):
    sm = Scene()
    sm.plan = Plan(route=True, turn_info=1, turn_dist=50., atc_type='turn left')
    for k, v in change.items():
      setattr(sm.plan, k, v)
    assert sm.step(1.) == READY


def test_auto_at_a_red_light_and_over_the_junction():
  sm = Scene(v=8.)
  sm.plan = Plan(traffic=RED, color=RED, x_state=3)
  assert sm.step(.5) == SECTION and sm.out[0] == -1.
  sm['carState'].vEgo, sm['carState'].standstill = 0., True
  sm.plan.x_state, sm.plan.should_stop = 5, True
  assert sm.step(2.) == SECTION
  sm.plan = Plan(traffic=GREEN, color=GREEN)
  assert sm.step(.5) == READY  # it never makes the start
  sm['carState'].standstill, sm['carState'].vEgo = False, 3.
  assert sm.step(.4) == CROSSING and sm.pilot.steer
  sm['carState'].vEgo = 10.
  assert sm.step(6.) == READY  # past it, straight


def test_auto_a_green_by_itself_is_nothing():
  sm = Scene()
  sm.plan = Plan(traffic=GREEN, color=GREEN)
  assert sm.step(2.) == READY


def test_auto_a_standing_car_ahead_only_adds_a_little():
  sm = Scene()
  sm.plan.a_target, sm.plan.has_lead = -.5, True
  lead = sm['radarState'].leadOne
  lead.status, lead.radar, lead.radarTrackId, lead.dRel, lead.vLead, lead.vRel = True, True, 3, 60., 0., -15.
  assert sm.step(1.) == READY  # the big model does not slow yet
  sm.slowing()
  sm['s20Parallax'].accel = -3.
  assert sm.step(.6) == STOPPED_LEAD and not sm.pilot.steer
  assert -.6 < sm.out[0] < -.5
  sm.step(2.)
  assert sm.out[0] == pytest.approx(-.5 - TRIM_MAX)
  sm['s20Parallax'].accel = -.2
  assert sm.step() == READY and sm.out[0] == -.5


def test_auto_in_a_curve():
  sm = Scene()
  sm.slowing()
  sm.plan.turn_speed = -45.
  assert sm.step(.6) == CURVE and not sm.pilot.steer
  sm['carState'].leftBlinker = True
  assert sm.step() == READY


def lanes(sm, offset, prob=.9):
  x = np.array(ModelConstants.X_IDXS)
  for line, y in zip(sm['modelV2'].init('laneLines', 4), (-5., -1.7, 1.7, 5.), strict=True):
    line.x, line.y = x.tolist(), np.full(len(x), y + offset).tolist()
  sm['modelV2'].laneLineProbs = [prob] * 4


@pytest.mark.parametrize('offset, v, prob, wanted', [(.5, 27., .9, .15), (-.5, 27., .9, -.15), (1.4, 27., .9, .3), (.5, 15., .9, 0.), (.5, 27., .3, 0.)])
def test_to_the_middle_of_the_lane_on_a_motorway(offset, v, prob, wanted):
  sm = Scene(STEER, v)
  lanes(sm, offset, prob)
  sm.step(5.)
  assert sm.pilot.lane_curvature * v ** 2 == pytest.approx(wanted, abs=2e-3)
  sm['carState'].leftBlinker = True
  sm.step(.6)
  assert sm.pilot.lane_curvature == 0.
  assert LaneAssist().update(sm['carState'], sm['modelV2'], False) == 0.


def test_the_wheel_goes_to_it_and_back():
  s, cs, meta = ParallaxSteering(), NS(steeringPressed=False), NS(desire=Desire.none, laneChangeState='off')
  meta.laneChangeState = log.LaneChangeState.off
  assert s.select(1., cs, meta, True, 0., .01, True)
  assert not s.select(1., cs, meta, False, 0., .01, True) and not s.select(1., cs, meta, True, 0., .01, False)
  cs.steeringPressed = True
  assert not s.select(2., cs, meta, True, 0., .01, True)
  cs.steeringPressed = False
  assert not s.select(2.5, cs, meta, True, 0., .01, True) and s.select(2.8, cs, meta, True, 0., .01, True)
  meta.laneChangeState = log.LaneChangeState.laneChangeStarting
  assert not s.select(3., cs, meta, True, 0., .01, True)


def test_not_into_the_same_turn_again():
  s, cs, meta = ParallaxSteering(), NS(steeringPressed=False), NS(desire=Desire.turnRight, laneChangeState=log.LaneChangeState.off)
  assert s.select(1., cs, meta, True, .05, .05, True)
  meta.desire = Desire.none
  assert s.select(1.1, cs, meta, True, .03, .05, True)     # the big model still turns
  assert not s.select(2., cs, meta, True, -.001, .05, True)
  assert not s.select(3., cs, meta, True, .001, .05, True) and s.select(7.2, cs, meta, True, .001, .001, True)


def test_the_filter_only_on_a_fast_straight_road():
  cs = NS(vEgo=15., leftBlinker=False, rightBlinker=False)
  meta = NS(desire=Desire.none, laneChangeState=log.LaneChangeState.off)
  target = ParallaxSteering.target
  assert target(cs, meta, .001, 0., .01) == .001
  cs.vEgo = 30.
  assert 0. < target(cs, meta, .0002, 0., .01) < .0001
  assert target(cs, meta, .01, 0., .01) == .01
