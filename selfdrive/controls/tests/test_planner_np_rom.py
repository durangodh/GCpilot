"""The phone ROM planner: the car's set speed, the model's stop always a candidate except when starting from a standstill
behind a lead before the model's stop point (the lead alone decides) or at green with no lead."""
from types import SimpleNamespace

import pytest

import cereal.messaging as messaging
from cereal import car, log
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp
from openpilot.selfdrive.modeld.constants import ModelConstants


def make_sm(model_stop):
  sm = {}
  for name in ('carState', 'radarState', 'modelV2', 'selfdriveState', 'controlsState', 'liveParameters'):
    sm[name] = getattr(messaging.new_message(name), name)
  sm['carState'].vEgo = 0.
  sm['carState'].vCruise = 60.
  sm['carState'].standstill = True
  sm['controlsState'].longControlState = car.CarControl.Actuators.LongControlState.pid
  sm['selfdriveState'].personality = log.LongitudinalPersonality.aggressive
  sm['selfdriveState'].enabled = True
  lead = sm['radarState'].leadOne
  lead.status, lead.dRel, lead.vLead, lead.vLeadK, lead.aLeadK, lead.aLeadTau = True, 30., 5., 5., 1., 1.5
  leads = sm['modelV2'].init('leadsV3', 3)
  for lead_v3 in leads:
    lead_v3.prob = 0.
    for name in ('x', 'v', 'a', 'xStd', 'vStd', 'aStd', 't'):
      setattr(lead_v3, name, [0.] * 6)
  sm['modelV2'].action.shouldStop = model_stop
  sm['modelV2'].action.desiredAcceleration = -1. if model_stop else 1.
  return sm


def run(model_stop=True, v_cruise=60.):
  planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
  for _ in range(20):
    sm = make_sm(model_stop)
    sm['carState'].vCruise = v_cruise
    planner.update(sm)
  return planner


def test_the_model_stop_holds_behind_a_lead():
  assert run().output_should_stop


def test_goes_with_the_model():
  assert not run(model_stop=False).output_should_stop


def test_set_speed_is_the_cars():
  # moving, no lead, the model asks for more: the cruise accel follows the car's set speed
  fast, slow = [], []
  for v_cruise, out in ((100., fast), (20., slow)):
    planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
    for _ in range(40):
      sm = make_sm(False)
      sm['carState'].vEgo, sm['carState'].standstill, sm['carState'].vCruise = 15., False, v_cruise
      sm['radarState'].leadOne.status = False
      planner.update(sm)
    out.append(planner.a_cruise)
  assert fast[0] > 0. > slow[0]


def test_nav_cap_holds_the_set_speed_down():
  # the nav app's cap / the auto turn control's slowdown (plannerd's v_cap_kph) below the car's set speed
  out = []
  for v_cap in (145., 20.):
    planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
    for _ in range(40):
      sm = make_sm(False)
      sm['carState'].vEgo, sm['carState'].standstill, sm['carState'].vCruise = 15., False, 100.
      sm['radarState'].leadOne.status = False
      planner.update(sm, v_cap)
    out.append(planner.a_cruise)
  assert out[0] > 0. > out[1]


def slowest(atc_slowdown, v_cap=20.):
  planner = make_planner()
  for _ in range(100):
    sm = make_sm(False)
    sm['carState'].vEgo, sm['carState'].standstill = 15., False
    sm['radarState'].leadOne.status = False
    planner.update(sm, v_cap, atc_slowdown=atc_slowdown)
  return planner.output_a_target


def test_only_the_auto_turn_slowdown_brakes_harder():
  # a camera's cap or a lower set speed: the phone ROM's -0.5
  assert slowest(False) == pytest.approx(-.5)
  assert slowest(True) == pytest.approx(-1.2)


@pytest.mark.parametrize('atc_kph, nav_kph, set_kph, expected', [
  (30., 250., 60., True),   # a turn ahead
  (250., 250., 60., False), # none
  (30., 25., 60., False),   # a camera's cap is lower
  (30., 250., 25., False),  # the set speed is lower
])
def test_whose_slowdown_it_is(atc_kph, nav_kph, set_kph, expected):
  planner = LongitudinalPlanner(car.CarParams.new_message(openpilotLongitudinalControl=True))
  planner.signal_display = None
  planner.s20_navi = SimpleNamespace(apply=lambda set_ms, *args: (min(set_ms, nav_kph / 3.6), -1.4))
  planner.atc = SimpleNamespace(update=lambda cs, highway, model: atc_kph, atcType='none', xDistToTurn=0., xTurnInfo=-1, active=False)
  sm = messaging.SubMaster(['carState', 'modelV2'])
  planner.update_nav(sm, SimpleNamespace(), set_kph)
  assert planner.atc_slowdown is expected
  assert planner.nav_a_min == (-1.4 if nav_kph < set_kph else 0.0)
  assert planner.nav_cap_kph == pytest.approx(min(atc_kph, nav_kph)) or not expected


def make_planner():
  return LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))


def moving_sm(model_stop=True, v_ego=1.):
  sm = make_sm(model_stop)
  sm['carState'].vEgo, sm['carState'].standstill = v_ego, False
  return sm


def started_behind_the_lead():
  planner = make_planner()
  for _ in range(5):
    planner.update(make_sm(True), 60., True)
  assert planner.early_start and not planner.output_should_stop and planner.output_a_target > 0.
  return planner


def test_starts_with_the_lead_and_keeps_going_once_moving():
  planner = started_behind_the_lead()
  planner.update(moving_sm(), 60., True)
  assert planner.early_start and not planner.output_should_stop


def test_a_stopped_lead_holds_the_model_stop():
  planner = make_planner()
  sm = make_sm(True)
  sm['radarState'].leadOne.vLead = sm['radarState'].leadOne.vLeadK = 0.
  planner.update(sm, 60., True)
  assert not planner.early_start and planner.output_should_stop


def test_stopping_behind_a_lead_keeps_the_model_stop():
  # moving, not started from a standstill: as the phone ROM
  planner = make_planner()
  for _ in range(5):
    planner.update(moving_sm(), 60., True)
  assert not planner.early_start and planner.output_should_stop


def test_the_lead_past_the_stop_point_gives_the_stop_back_to_the_model():
  planner = started_behind_the_lead()
  planner.update(moving_sm(), 60., False)
  assert not planner.early_start and planner.output_should_stop


def test_the_model_takes_over_after_it_lets_go():
  planner = started_behind_the_lead()
  planner.update(moving_sm(False), 60., True)
  assert not planner.early_start and not planner.output_should_stop
  planner.update(moving_sm(True), 60., True)
  assert not planner.early_start and planner.output_should_stop


def test_the_brake_ends_the_lead_start():
  planner = started_behind_the_lead()
  sm = moving_sm()
  sm['carState'].brakePressed = True
  planner.update(sm, 60., True)
  assert not planner.early_start


def test_the_start_accel_stays_until_the_car_is_off_then_comes_down():
  planner = make_planner()
  for _ in range(40):
    planner.update(no_lead(make_sm(True)), 60., False, True)
  assert planner.output_a_target == 1.0
  for _ in range(20):  # the model lets go with little accel, the car starts to roll
    sm = no_lead(moving_sm(False, v_ego=.5))
    sm['modelV2'].action.desiredAcceleration = .2
    planner.update(sm, 60., False, True)
    assert planner.output_a_target == 1.0
  last = 1.0
  for _ in range(40):
    sm = no_lead(moving_sm(False, v_ego=2.))
    sm['modelV2'].action.desiredAcceleration = .2
    planner.update(sm, 60., False, True)
    assert last - 1.6 * .05 - 1e-3 < planner.output_a_target
    last = planner.output_a_target
  assert not planner.start_handover and last < .5


def test_a_braking_model_ends_the_start_accel_at_once():
  planner = make_planner()
  for _ in range(40):
    planner.update(no_lead(make_sm(True)), 60., False, True)
  sm = no_lead(moving_sm(False, v_ego=.5))
  sm['modelV2'].action.desiredAcceleration = -.5
  planner.update(sm, 60., False, True)
  assert not planner.start_handover and planner.output_a_target < 0.


def test_the_lead_braking_is_not_held_back_by_the_handover():
  # the same braking lead with the handover on and off: the same accel, well under the handover's step
  out = []
  for handover in (True, False):
    planner = started_behind_the_lead()
    if not handover:
      planner.early_start = False
    before = planner.output_a_target
    sm = moving_sm(False, v_ego=5.)
    sm['modelV2'].action.desiredAcceleration = 0.
    lead = sm['radarState'].leadOne
    lead.dRel, lead.vLead, lead.vLeadK, lead.aLeadK = 6., 1., 1., -2.
    planner.update(sm, 60., True)
    out.append(planner.output_a_target)
  assert abs(out[0] - out[1]) < 1e-6
  assert out[0] < before - .2


def no_lead(sm):
  sm['radarState'].leadOne.status = False
  return sm


def test_starts_at_green_with_no_lead():
  planner = make_planner()
  for _ in range(10):
    planner.update(no_lead(make_sm(True)), 60., False, False)
  assert planner.output_should_stop
  for _ in range(10):
    planner.update(no_lead(make_sm(True)), 60., False, True)
  assert planner.early_start and not planner.output_should_stop and planner.output_a_target > 0.
  # the green is gone while the model still stops: stop
  planner.update(no_lead(moving_sm(True)), 60., False, False)
  assert not planner.early_start and planner.output_should_stop


def test_the_green_start_is_bounded_by_the_start_accel():
  planner = make_planner()
  for _ in range(40):  # waiting at the light: the cruise accel winds up
    planner.update(no_lead(make_sm(True)), 60., False, False)
  for _ in range(40):
    planner.update(no_lead(make_sm(True)), 60., False, True)
    assert planner.output_a_target <= 1.0


def test_green_does_not_start_into_a_stopped_lead():
  planner = make_planner()
  for _ in range(10):
    sm = make_sm(True)
    sm['radarState'].leadOne.vLead = sm['radarState'].leadOne.vLeadK = 0.
    planner.update(sm, 60., True, True)
  assert not planner.early_start and planner.output_should_stop


def test_green_while_moving_keeps_the_model_stop():
  planner = make_planner()
  for _ in range(5):
    planner.update(no_lead(moving_sm(True)), 60., False, True)
  assert not planner.early_start and planner.output_should_stop


def stopping_sm(v_ego, plan_v, a):
  sm = moving_sm(False, v_ego=v_ego)
  sm['modelV2'].action.desiredAcceleration = a
  t = ModelConstants.T_IDXS
  sm['modelV2'].velocity.x = [max(v_ego + (plan_v - v_ego) * min(x, 1.), 0.) for x in t]
  sm['modelV2'].acceleration.x = [0.] * len(t)
  lead = sm['radarState'].leadOne
  lead.dRel, lead.vLead, lead.vLeadK, lead.aLeadK = 8., 0., 0., 0.
  return sm


def test_the_last_stop_holds_the_brake_before_the_creep():
  planner = make_planner()
  planner.update(stopping_sm(.45, 0., -.3), 60., True)
  assert planner.output_should_stop
  planner = make_planner()  # still faster: as before
  planner.update(stopping_sm(.8, 0., -.3), 60., True)
  assert not planner.output_should_stop


def test_creeping_on_with_the_traffic_is_not_a_stop():
  planner = make_planner()  # the model's plan speeds up again
  planner.update(stopping_sm(.45, 2., -.05), 60., True)
  assert not planner.output_should_stop


def curve_accel(a, yaw_rate, extra=None):
  """the settled target accel in a curve of yaw_rate, the model asking for a; extra: nTune's CurveExtraBrake"""
  Params().remove("CurveExtraBrake") if extra is None else Params().put("CurveExtraBrake", extra)
  sm = moving_sm(False, v_ego=8.)
  sm['radarState'].leadOne.status = False
  t, model = ModelConstants.T_IDXS, sm['modelV2']
  model.action.desiredAcceleration = a
  model.position.t, model.position.x = list(t), [12. * x for x in t]  # speeds up: the accel boost would be on
  model.velocity.x, model.acceleration.x = [12.] * len(t), [0.] * len(t)
  model.orientationRate.z = [yaw_rate] * len(t)
  planner = make_planner()
  for _ in range(60):
    planner.update(sm, 60., True)
  Params().remove("CurveExtraBrake")
  return planner.output_a_target


def test_the_extra_braking_for_a_sharp_curve_is_ntunes():
  for extra, brake in ((None, .5), (50, .5), (20, .2), (0, 0.), (900, .5), (-10, .5)):  # out of range: the phone ROM's
    assert curve_accel(-.1, .3, extra) == pytest.approx(-.1 - brake, abs=1e-3)
  assert curve_accel(.1, .3, 0) == pytest.approx(.1, abs=1e-3)  # the model's own, no accel boost in a sharp curve
  assert curve_accel(.1, 0., 0) > .15  # straight on: the boost as before


def test_speeding_up_is_held_back_in_a_turn():
  # the model asks for more in the middle of a turn: what the sideways pull leaves, and all of it on a straight road
  out = []
  for curvature in (0., 1 / 15.):
    planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
    for _ in range(40):
      sm = make_sm(False)
      sm['carState'].vEgo, sm['carState'].standstill, sm['carState'].vCruise = 5.5, False, 50.
      sm['radarState'].leadOne.status = False
      sm['controlsState'].curvature = sm['controlsState'].desiredCurvature = curvature
      planner.update(sm)
    out.append(planner.output_a_target)
  assert 0. <= out[1] < 0.3 < out[0]


def drive_to_camera(v0, limit, decel, cap_brakes=True):
  """km/h at a camera, and the hardest braking: the camera cap, the planner and a car that follows it 0.35 s late"""
  from s20.navi import params_extra
  from s20.navi.speed import NaviSpeed
  nav = NaviSpeed(dict(params_extra.DEFAULTS, AutoNaviSpeedDecelRate=decel))
  planner, v, a, left, hardest, t = make_planner(), v0 / 3.6, 0., 500., 0., 100.
  while left > 0.:
    camera = {"type": 1, "distance": left, "limit": limit, "rear": False}
    cap, plan_decel, _ = nav.cap({"camera": camera, "section": None, "motorway": False}, v, t)
    sm = moving_sm(False, v)
    sm['radarState'].leadOne.status = False
    sm['carState'].vCruise = float(v0)
    a_min = -(plan_decel + 0.2) if cap_brakes and cap < v0 else 0.0
    planner.update(sm, min(v0, cap), nav_a_min=min(-1.2, a_min) if a_min else 0.0)
    a += (planner.output_a_target - a) * 0.05 / 0.35
    v, left, t, hardest = v + a * 0.05, left - v * 0.05, t + 0.05, min(hardest, a)
  return v * 3.6, hardest


@pytest.mark.parametrize('v0, limit', [(70, 50), (50, 30), (60, 30)])
def test_slow_enough_at_a_camera(v0, limit):
  for decel in (120, 45):
    at, hardest = drive_to_camera(v0, limit, decel)
    assert at < limit * 1.05 + 1.5 and hardest > -1.5, (decel, at, hardest)
  assert drive_to_camera(v0, limit, 120, cap_brakes=False)[0] > limit * 1.05 + 1.5  # as it was
