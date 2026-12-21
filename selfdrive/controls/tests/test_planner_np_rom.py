"""The phone ROM planner as the phone ROM: the car's set speed, the model's stop always a candidate."""
import cereal.messaging as messaging
from cereal import car, log

from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp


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
  planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True))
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
    planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True))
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
    planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True))
    for _ in range(40):
      sm = make_sm(False)
      sm['carState'].vEgo, sm['carState'].standstill, sm['carState'].vCruise = 15., False, 100.
      sm['radarState'].leadOne.status = False
      planner.update(sm, v_cap)
    out.append(planner.a_cruise)
  assert out[0] > 0. > out[1]
