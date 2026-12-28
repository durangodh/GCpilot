"""nTune's start behind a lead in five levels (lead_start.py): 5 at once, lower waits and pushes off less"""
import math
from types import SimpleNamespace

import pytest

from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.lead_start import LEAD_START_LEVELS, LeadStartCap, read_lead_start
from openpilot.selfdrive.controls.lib.longcontrol import GO_HOLD_S, LongControl, LongCtrlState
from openpilot.selfdrive.controls.tests.test_longcontrol_hyundai_tuning import make_cp, make_cs, make_radar
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_planner, make_sm, moving_sm, no_lead

GO = SimpleNamespace(aTarget=.5, jTargetNow=0., shouldStop=False)
STOP = SimpleNamespace(aTarget=-.2, jTargetNow=0., shouldStop=True)
LIMITS = (-3.5, 2.)


@pytest.fixture
def level():
  yield lambda n: Params().put("LeadStartLevel", n)
  Params().remove("LeadStartLevel")


def stopped_control():
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.stopping
  control.last_output_accel = -.5
  return control


def step(control, lead, v_ego=0., plan=GO):
  return control.update(True, make_cs(v_ego=v_ego, a_ego=0.), plan, LIMITS, 0., lead)[0]


def start_after(control, lead, limit=300):
  for i in range(limit):
    if step(control, lead) > 0.:
      return i * 0.01
  return None


def test_the_levels(level):
  Params().remove("LeadStartLevel")
  assert read_lead_start(Params()) == LEAD_START_LEVELS[3]  # the default
  for n, want in LEAD_START_LEVELS.items():
    level(n)
    assert read_lead_start(Params()) == want
  for bad in (0, 6, -1):
    level(bad)
    assert read_lead_start(Params()) == LEAD_START_LEVELS[3]


@pytest.mark.parametrize("n", LEAD_START_LEVELS)
def test_the_start_waits_and_pushes_off_by_the_level(level, n):
  level(n)
  control = stopped_control()
  for _ in range(200):  # a stopped lead does not use up the wait
    assert step(control, make_radar(status=True, v_lead_k=.1)) < 0.
  lead = make_radar(status=True, v_lead_k=1.)
  wait, part = LEAD_START_LEVELS[n]
  assert start_after(control, lead) == pytest.approx(wait, abs=0.021)
  assert step(control, lead) == pytest.approx(part)


def test_the_lead_stopping_again_starts_the_wait_over(level):
  level(1)
  control = stopped_control()
  for _ in range(100):
    assert step(control, make_radar(status=True, v_lead_k=1.)) < 0.
  for _ in range(50):
    assert step(control, make_radar(status=True, v_lead_k=0.)) < 0.
  assert start_after(control, make_radar(status=True, v_lead_k=1.)) == pytest.approx(1.2, abs=0.021)


def test_a_radar_dropout_does_not_cut_the_wait(level):
  level(1)
  control = stopped_control()
  for i in range(110):
    assert step(control, make_radar(status=i % 20 < 15, v_lead_k=1.)) < 0.


def test_no_lead_starts_once_the_go_lasts_with_the_whole_accel(level):
  level(1)
  control = stopped_control()
  out = [step(control, make_radar()) for _ in range(round(GO_HOLD_S / DT_CTRL) + 1)]
  assert max(out[:-2]) < 0. and out[-1] == 1.0


def test_a_wobble_at_a_red_light_keeps_the_brake(level):
  level(1)
  control = stopped_control()
  for _ in range(5):  # a go for a moment, over and over
    assert all(step(control, make_radar()) < 0. for _ in range(round(GO_HOLD_S / DT_CTRL) - 5))
    assert step(control, make_radar(), plan=STOP) < 0.


def test_a_rolling_car_does_not_wait(level):
  # driving on behind a lead just picked up: never the stopping brake because of the wait
  level(1)
  for v_ego in (.3, 20.):
    control = LongControl(make_cp())
    step(control, make_radar(status=True, v_lead_k=15.), v_ego=v_ego)
    assert control.long_control_state != LongCtrlState.stopping


@pytest.mark.parametrize("n", LEAD_START_LEVELS)
def test_the_plan_asks_no_more_than_the_level_until_the_wheels_turn(level, n):
  level(n)
  part = LEAD_START_LEVELS[n][1]
  planner = make_planner()
  for _ in range(40):
    planner.update(make_sm(True), 60., True)
  assert planner.output_a_target == pytest.approx(part)
  for _ in range(20):  # the model lets go and asks for 1.0
    planner.update(moving_sm(False, v_ego=.2), 60., True)
  assert planner.output_a_target == pytest.approx(part) if n < 5 else planner.output_a_target >= 1.
  last = planner.output_a_target
  for i in range(40):  # past 1 km/h the model's own comes back within a second and without a jump
    planner.update(moving_sm(False, v_ego=.5), 60., True)
    if n < 5:
      assert planner.output_a_target - last < 1.6 * .05 + 1e-3
    last = planner.output_a_target
    if i == 19:
      assert last >= 1.
  assert planner.lead_start_cap.a == math.inf and last >= 1.


def test_braking_is_never_held_back(level):
  level(1)
  planner = make_planner()
  for _ in range(40):
    planner.update(make_sm(True), 60., True)
  sm = moving_sm(False, v_ego=.5)
  sm['modelV2'].action.desiredAcceleration = -1.
  planner.update(sm, 60., True)
  assert planner.output_a_target < -.5


def test_the_green_start_is_the_same_at_every_level(level):
  level(1)
  planner = make_planner()
  for _ in range(40):
    planner.update(no_lead(make_sm(True)), 60., False, True)
  assert planner.output_a_target == 1.0


def test_the_gas_pedal_ends_the_cap():
  cap = LeadStartCap()
  assert cap.update(1., 1., .6, True, True, False, False, .08) == .6
  assert cap.update(1., 1., .6, True, False, False, True, .08) == 1.
  assert cap.update(1., 1., .6, True, False, False, False, .08) == 1.
