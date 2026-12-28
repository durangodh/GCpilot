"""the phone ROM's longcontrol on the Hyundai: its PID, its stopping ramp and its start behind a lead"""
from types import SimpleNamespace

import pytest

from cereal import log

import openpilot.selfdrive.controls.lib.longcontrol as longcontrol_module
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.longcontrol import GO_HOLD_S, LongControl, LongCtrlState


@pytest.fixture(autouse=True)
def start_at_once():
  """the start behind a lead at its quickest level (the levels: test_lead_start.py)"""
  Params().put("LeadStartLevel", 5)
  yield
  Params().remove("LeadStartLevel")


def make_cp():
  return SimpleNamespace(
    brand="hyundai",
    flags=0, openpilotLongitudinalControl=True,
    longitudinalTuning=SimpleNamespace(kiBP=[0.0], kiV=[0.0]),
    startingState=True,
    vEgoStarting=0.1,
    startAccel=1.0,
    stopAccel=-2.0,
  )


def make_cs(v_ego=10., a_ego=-.5, standstill=False):
  return SimpleNamespace(vEgo=v_ego, aEgo=a_ego, brakePressed=False, cruiseState=SimpleNamespace(standstill=standstill),
                         exState=SimpleNamespace(aBasis=0., aBasisValid=False))


def make_radar(status=False, v_lead_k=0.):
  return SimpleNamespace(leadOne=SimpleNamespace(status=status, dRel=5., vLeadK=v_lead_k))


def test_pid_is_the_phone_roms():
  """accel error with the car's ki only, the plan's accel as feedforward, the Hyundai brake compensation"""
  control = LongControl(make_cp())
  assert control.pid.k_p == 0.0 and control.pid.k_i == 0.0
  assert control.brake_comp_enabled
  control.long_control_state = LongCtrlState.pid
  cs = make_cs()
  plan = SimpleNamespace(aTarget=-1., jTargetNow=0., shouldStop=False)
  accel, a_target, _ = control.update(True, cs, plan, (-3.5, 2.), 0., make_radar())
  assert a_target == -1.
  assert accel == pytest.approx(-1., abs=0.01)
  for _ in range(200):  # the car brakes less than asked: more braking builds up
    accel, _, _ = control.update(True, cs, plan, (-3.5, 2.), 0., make_radar())
  assert -1.5 <= accel < -1.


@pytest.mark.parametrize("initial", [-2.5, -.3, 0.])
def test_stopping_ramps_down_to_the_hold(initial):
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.pid
  control.last_output_accel = initial
  plan = SimpleNamespace(aTarget=-.5, jTargetNow=0., shouldStop=True)
  previous = initial
  for _ in range(300):
    accel, _, _ = control.update(True, make_cs(v_ego=.1, a_ego=0.), plan, (-3.5, 2.), 0., make_radar())
    assert control.long_control_state == LongCtrlState.stopping
    assert previous - longcontrol_module.STOPPING_DECEL_RATE * longcontrol_module.DT_CTRL - 1e-9 <= accel <= previous
    previous = accel
  # stronger braking is kept, lighter goes down to the -0.5 hold
  assert accel == pytest.approx(min(initial, longcontrol_module.STOPPING_ACCEL), abs=0.009)


def test_start_waits_for_the_lead_to_move():
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.stopping
  plan = SimpleNamespace(aTarget=.5, jTargetNow=0., shouldStop=False)
  cs = make_cs(v_ego=0., a_ego=0.)
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(status=True, v_lead_k=0.1))
  assert control.long_control_state == LongCtrlState.stopping
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(status=True, v_lead_k=0.3))
  assert control.long_control_state == LongCtrlState.starting
  control.long_control_state = LongCtrlState.stopping
  for _ in range(round(GO_HOLD_S * 100) + 1):
    control.update(True, cs, plan, (-3.5, 2.), 0., make_radar())
  assert control.long_control_state == LongCtrlState.starting


def test_sport_also_waits_for_a_stopped_lead_to_move():
  # stopped behind a stopped lead, the MPC asks to creep up to its stop distance (plan goes, shouldStop False): sport
  # must not start until the lead moves
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.stopping
  plan = SimpleNamespace(aTarget=.12, jTargetNow=0., shouldStop=False)
  cs = make_cs(v_ego=0., a_ego=0.)
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(status=True, v_lead_k=0.1),
                 log.LongitudinalPersonality.aggressive)
  assert control.long_control_state == LongCtrlState.stopping
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(status=True, v_lead_k=0.3),
                 log.LongitudinalPersonality.aggressive)
  assert control.long_control_state == LongCtrlState.starting
  # no lead: the plan alone starts it, once it lasts
  control.long_control_state = LongCtrlState.stopping
  for _ in range(round(GO_HOLD_S * 100) + 1):
    control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(), log.LongitudinalPersonality.aggressive)
  assert control.long_control_state == LongCtrlState.starting


def test_standard_and_sport_stop_the_same():
  stop = SimpleNamespace(aTarget=-1., jTargetNow=0., shouldStop=True)
  results = []
  for personality in (log.LongitudinalPersonality.standard, log.LongitudinalPersonality.aggressive):
    control = LongControl(make_cp())
    control.long_control_state = LongCtrlState.pid
    # braking harder than any stopping accel: straight to stopping all the same
    control.update(True, make_cs(v_ego=.2, a_ego=-1.), stop, (-3.5, 2.), 0., make_radar(), personality)
    assert control.long_control_state == LongCtrlState.stopping
    for _ in range(500):
      accel, _, _ = control.update(True, make_cs(v_ego=0., a_ego=0.), stop, (-3.5, 2.), 0., make_radar(), personality)
    results.append(accel)
  # held at the reference's -0.5 in both, not squeezed down to the car's stop accel
  assert results[0] == results[1]
  assert results[0] == pytest.approx(-0.5, abs=0.009)


def test_last_stop_ramps_gently_to_the_hold():
  # stopping after a light plan: down to -0.5 at 0.8 m/s^2/s and held there
  stop = SimpleNamespace(aTarget=-.2, jTargetNow=0., shouldStop=True)
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.pid
  control.last_output_accel = -.2
  accels = [control.update(True, make_cs(v_ego=.1, a_ego=-.2), stop, (-3.5, 2.), 0., make_radar())[0]
            for _ in range(200)]
  assert control.long_control_state == LongCtrlState.stopping
  assert abs(accels[0] - (-.2 - 0.8 * 0.01)) < 1e-6
  assert -0.51 < accels[-1] <= -0.5


def test_the_genesis_has_the_start_state():
  from opendbc.car.hyundai.interface import CarInterface
  CP = CarInterface.get_non_essential_params("HYUNDAI_GENESIS")
  assert CP.startingState and CP.startAccel == 1.0 and CP.vEgoStarting == pytest.approx(0.1)


def test_the_start_accel_comes_at_once_until_the_car_moves():
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.stopping
  control.last_output_accel = -.5
  plan = SimpleNamespace(aTarget=.3, jTargetNow=0., shouldStop=False)
  lead = make_radar(status=True, v_lead_k=1.)
  accel, _, _ = control.update(True, make_cs(v_ego=0., a_ego=0.), plan, (-3.5, 2.), 0., lead)
  assert accel == 1.0
  control.update(True, make_cs(v_ego=.2, a_ego=.3), plan, (-3.5, 2.), 0., lead)
  assert control.long_control_state == LongCtrlState.pid
  # the lead's plan says stop while still standing: back to the hold
  control.long_control_state = LongCtrlState.starting
  stop = SimpleNamespace(aTarget=-.3, jTargetNow=0., shouldStop=True)
  accel, _, _ = control.update(True, make_cs(v_ego=0., a_ego=0.), stop, (-3.5, 2.), 0., lead)
  assert control.long_control_state == LongCtrlState.stopping and accel <= 0.
