"""Traffic light detection on, the lead before the model's stop point: the phone ROM planner leaves the model's stop out
(the reference's lead following), so the lead alone decides stopping and starting."""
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


def run(lead_follow, model_stop=True):
  planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True))
  for _ in range(20):
    planner.update(make_sm(model_stop), 60., lead_follow)
  return planner


def test_the_model_stop_holds_without_lead_following():
  assert run(lead_follow=False).output_should_stop


def test_lead_following_leaves_the_model_stop_out():
  planner = run(lead_follow=True)
  assert not planner.output_should_stop
  assert planner.output_a_target > 0.


def test_lead_following_still_goes_with_the_model():
  assert not run(lead_follow=True, model_stop=False).output_should_stop
