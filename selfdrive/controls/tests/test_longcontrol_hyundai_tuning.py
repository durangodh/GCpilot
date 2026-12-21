"""the phone ROM's longcontrol on the Hyundai: its PID, its stopping ramp and its start behind a lead"""
from types import SimpleNamespace

import pytest

from cereal import log

import openpilot.selfdrive.controls.lib.longcontrol as longcontrol_module
from openpilot.selfdrive.controls.lib.longcontrol import LongControl, LongCtrlState


def make_cp():
  return SimpleNamespace(
    brand="hyundai",
    flags=0, openpilotLongitudinalControl=True,
    longitudinalTuning=SimpleNamespace(kiBP=[0.0], kiV=[0.0]),
    startingState=False,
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
def test_stopping_ramps_down_to_stop_accel(initial):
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
  assert accel == pytest.approx(min(initial, -2.0), abs=0.011)


def test_start_waits_for_the_lead_to_move():
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.stopping
  plan = SimpleNamespace(aTarget=.5, jTargetNow=0., shouldStop=False)
  cs = make_cs(v_ego=0., a_ego=0.)
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(status=True, v_lead_k=0.1))
  assert control.long_control_state == LongCtrlState.stopping
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(status=True, v_lead_k=0.3))
  assert control.long_control_state == LongCtrlState.pid
  control.long_control_state = LongCtrlState.stopping
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar())
  assert control.long_control_state == LongCtrlState.pid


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
  assert control.long_control_state == LongCtrlState.pid
  # no lead: the plan alone starts it
  control.long_control_state = LongCtrlState.stopping
  control.update(True, cs, plan, (-3.5, 2.), 0., make_radar(), log.LongitudinalPersonality.aggressive)
  assert control.long_control_state == LongCtrlState.pid


def test_sport_stops_lighter_as_the_reference():
  sport = log.LongitudinalPersonality.aggressive
  stop = SimpleNamespace(aTarget=-1., jTargetNow=0., shouldStop=True)
  # still braking harder than the stopping accel: keeps following the plan
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.pid
  control.update(True, make_cs(v_ego=.2, a_ego=-1.), stop, (-3.5, 2.), 0., make_radar(), sport)
  assert control.long_control_state == LongCtrlState.pid
  # down to it after a light plan: stopping, held at the reference's -0.5 instead of the car's stop accel
  light = SimpleNamespace(aTarget=-.3, jTargetNow=0., shouldStop=False)
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.pid
  control.update(True, make_cs(v_ego=.1, a_ego=-.3), light, (-3.5, 2.), 0., make_radar(), sport)
  control.update(True, make_cs(v_ego=.1, a_ego=-.3), stop, (-3.5, 2.), 0., make_radar(), sport)
  assert control.long_control_state == LongCtrlState.stopping
  for _ in range(500):
    accel, _, _ = control.update(True, make_cs(v_ego=0., a_ego=0.), stop, (-3.5, 2.), 0., make_radar(), sport)
  assert -0.52 < accel <= -0.5
  # standard: straight to stopping, down to the car's stop accel
  control = LongControl(make_cp())
  control.long_control_state = LongCtrlState.pid
  control.update(True, make_cs(v_ego=.2, a_ego=-1.), stop, (-3.5, 2.), 0., make_radar())
  assert control.long_control_state == LongCtrlState.stopping
  for _ in range(500):
    accel, _, _ = control.update(True, make_cs(v_ego=0., a_ego=0.), stop, (-3.5, 2.), 0., make_radar())
  assert accel < -1.5
