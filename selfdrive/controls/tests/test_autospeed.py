"""The Autospeed option off: the driving model takes no part in the speed, the car ahead and the set speed alone"""
from types import SimpleNamespace

import pytest

from cereal import car
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc_np import LongitudinalPlanSource
from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp
from openpilot.selfdrive.controls.neokii.speed_controller import SpeedController
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_sm


@pytest.fixture(autouse=True)
def clean():
  Params().remove("Autospeed")
  yield
  Params().remove("Autospeed")


def run(planner, model_stop, seconds=2., **kw):
  for _ in range(int(seconds * 20)):
    sm = make_sm(model_stop)
    sm['carState'].vEgo, sm['carState'].standstill = kw.get('v', 15.), kw.get('v', 15.) == 0.
    sm['radarState'].leadOne.status = kw.get('lead', False)
    planner.update(sm, green=kw.get('green', False))


def make_planner():
  return LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))


def test_on_by_default_stops_with_the_model():
  planner = make_planner()
  run(planner, True)
  assert planner.output_should_stop and planner.output_a_target < -.5 and planner.mpc.source == LongitudinalPlanSource.e2e


def test_off_goes_on_past_the_models_stop():
  Params().put_bool("Autospeed", False)
  planner = make_planner()
  run(planner, True)
  assert not planner.output_should_stop and planner.output_a_target > 0. and planner.mpc.source != LongitudinalPlanSource.e2e
  assert planner.curve_kph == 0.


def test_off_brakes_for_the_car_ahead():
  Params().put_bool("Autospeed", False)
  planner = make_planner()
  for _ in range(40):
    sm = make_sm(False)
    sm['carState'].vEgo, sm['carState'].standstill = 15., False
    lead = sm['radarState'].leadOne
    lead.dRel, lead.vLead, lead.vLeadK, lead.aLeadK = 25., 5., 5., 0.
    planner.update(sm)
  assert planner.output_a_target < -1.


def test_turned_off_while_starting_at_green():
  planner = make_planner()
  run(planner, True, v=0., green=True)
  assert planner.early_start
  Params().put_bool("Autospeed", False)
  run(planner, True, v=0., green=True)
  assert not planner.early_start and not planner.start_handover


@pytest.mark.parametrize("op_long, autospeed, slows", [(True, True, False), (True, False, True), (False, True, True), (False, False, True)])
def test_who_slows_for_curves(op_long, autospeed, slows):
  Params().put_bool("Autospeed", autospeed)
  Params().put("CurveSpeedMode", 0)
  c = SimpleNamespace(params=Params(), CP=SimpleNamespace(openpilotLongitudinalControl=op_long))
  SpeedController.update_curve_flags(c)
  assert bool(c.slow_on_curves) == slows
