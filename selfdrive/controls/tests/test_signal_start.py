"""The start from a stop for a light (signal_start.py), and that the plan keeps it"""
from types import SimpleNamespace

import pytest
from cereal import car, log

from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp
from openpilot.selfdrive.controls.lib.signal_start import AUTO, GREEN, NOTICE, RED, YELLOW, SignalStart
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_sm
from openpilot.common.realtime import DT_MDL

NO_LEAD = SimpleNamespace(status=False, dRel=0.)


def cs(v=0., gas=False, right=False):
  return SimpleNamespace(vEgo=v, standstill=v < .01, gasPressed=gas, rightBlinker=right)


class Light:
  def __init__(self, mode=AUTO):
    self.start, self.mode = SignalStart(), mode

  def __call__(self, seconds, go=False, active=True, lead=NO_LEAD, nav=0, far=20., **car_state):
    """-> s until the car may start, None: held all the time"""
    for i in range(round(seconds / DT_MDL)):
      if not self.start.update(self.mode, cs(**car_state), active, lead, go, nav, far if nav else -1.):
        if go:
          return i * DT_MDL
    return None


@pytest.fixture
def light():
  light = Light()
  light(3.)
  return light


def test_the_model_has_to_want_it_for_a_second(light):
  assert light(.9, go=True) is None and light(.1) is None  # a pedestrian light that looks green for a moment
  assert light(5., go=True) == pytest.approx(.95, abs=.06)


def test_once_let_go_it_is_not_held_again(light):
  light(1.5, go=True)
  assert light(2., go=True) == 0. and not light.start.hold


@pytest.mark.parametrize('color', [RED, YELLOW])
def test_the_nav_apps_red_holds_it_straight_on(light, color):
  assert light(30., go=True, nav=color) is None
  assert light(1., go=True, nav=GREEN) == 0.


def test_the_nav_apps_light_of_another_junction_does_not(light):
  assert light(5., go=True, nav=RED, far=250.) is not None


def test_to_the_right_the_nav_apps_red_does_not_count(light):
  assert light(5., go=True, nav=RED, right=True) is not None


def test_notice_only_waits_for_the_gas():
  light = Light(NOTICE)
  light(3.)
  assert light(20., go=True) is None and light.start.ready
  light(.3, go=True, gas=True)
  assert light(1., go=True) == 0.


def test_notice_only_says_nothing_at_a_red():
  light = Light(NOTICE)
  light(3.)
  light(5., go=True, nav=RED)
  assert not light.start.ready


def test_the_gas_lets_it_go_at_any_color(light):
  light(.3, go=True, nav=RED, gas=True)
  assert light(1., go=True, nav=RED) == 0.


def test_behind_a_car_nothing_changes():
  light, lead = Light(NOTICE), SimpleNamespace(status=True, dRel=5.)
  light(5., lead=lead)
  light(.3)  # the radar loses it for a moment
  assert light(1., go=True, lead=lead) == 0.


def test_a_car_that_crosses_does_not_end_it(light):
  light(.4, lead=SimpleNamespace(status=True, dRel=8.))
  assert light(.5, go=True) is None


def test_a_car_beyond_the_junction_is_no_car_to_start_behind():
  light = Light()
  light(3., lead=SimpleNamespace(status=True, dRel=45.))
  assert light(.5, go=True, lead=SimpleNamespace(status=True, dRel=45.)) is None


@pytest.mark.parametrize('state', [dict(v=5.), dict(active=False)])
def test_not_while_it_drives_or_the_driver_does(light, state):
  light(1., **state)
  assert light(1., go=True, **state) == 0.


def plan(hold, planner=None, green=True):
  planner = planner or LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
  for _ in range(20):
    sm = make_sm(False)
    sm['radarState'].leadOne.status = False
    planner.update(sm, green=green, hold=hold)
  return planner


def test_the_plan_keeps_the_hold_and_starts_after_it():
  planner = plan(True)
  assert planner.output_should_stop and planner.output_a_target <= 0.
  planner = plan(False, planner)
  assert not planner.output_should_stop and planner.output_a_target > .3


def test_the_setting_is_automatic_without_one():
  from openpilot.common.params import Params
  from openpilot.selfdrive.controls.lib.signal_start import read_signal_start
  params = Params()
  params.remove("SignalStart")
  assert read_signal_start(params) == AUTO
  params.put("SignalStart", 1)
  assert read_signal_start(params) == NOTICE
  params.remove("SignalStart")


def test_the_events_are_known():
  from openpilot.selfdrive.selfdrived.events import EVENTS
  assert log.OnroadEvent.EventName.s20SignalReady in EVENTS
