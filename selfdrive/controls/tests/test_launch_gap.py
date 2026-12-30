from types import SimpleNamespace

import pytest

from cereal import car, log
from openpilot.selfdrive.controls.lib.launch_gap import LaunchGap
from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_sm

DT = 0.05
SPORT, NORMAL, ECO = (log.LongitudinalPersonality.aggressive, log.LongitudinalPersonality.standard, log.LongitudinalPersonality.relaxed)


def lead(status=True, a=0.5):
  return SimpleNamespace(status=status, aLeadK=a)


def drive(gap, speeds, t_follow=1.8, personality=SPORT, there=None, reset=False):
  """from a standstill through the speeds, km/h, one a step"""
  gap.update(t_follow, 0., True, there or lead(), personality, False)
  return [gap.update(t_follow, v / 3.6, False, there or lead(), personality, reset) for v in speeds]


def test_shorter_while_it_drives_off_and_back_slowly():
  ramp = [i * .3 for i in range(1, 240)]  # to 72 km/h in 12 s
  told = drive(LaunchGap(DT), ramp + [72.] * 400)
  assert all(t == pytest.approx(1.35) for t, v in zip(told, ramp, strict=False) if v < 25)
  assert max(b - a for a, b in zip(told, told[1:], strict=False)) <= .06 * DT + 1e-9 and min(b - a for a, b in zip(told, told[1:], strict=False)) >= -1e-9
  assert told[-1] == pytest.approx(1.8)


@pytest.mark.parametrize("t_follow, shortest", [(1.0, 1.0), (1.2, 1.0), (1.5, 1.125), (1.8, 1.35), (0.7, 0.7)])
def test_never_closer_than_the_closest_setting(t_follow, shortest):
  assert drive(LaunchGap(DT), [10.], t_follow)[0] == pytest.approx(shortest)


@pytest.mark.parametrize("what", [dict(personality=NORMAL), dict(personality=ECO), dict(there=lead(False))])
def test_only_in_sport_behind_a_lead(what):
  assert drive(LaunchGap(DT), [10., 20.], **what) == [1.8, 1.8]


def test_not_while_driving_along():
  gap = LaunchGap(DT)
  assert [gap.update(1.8, v / 3.6, False, lead(), SPORT, False) for v in (60., 30., 10., 20.)] == [1.8] * 4


def test_back_soon_when_the_lead_brakes_and_when_the_driver_takes_over():
  gap = LaunchGap(DT)
  drive(gap, [20.] * 10)
  for _ in range(int(1.2 / DT)):
    told = gap.update(1.8, 20 / 3.6, False, lead(a=-2.), SPORT, False)
  assert told == pytest.approx(1.8)
  assert gap.update(1.8, 20 / 3.6, False, lead(), SPORT, False) == pytest.approx(1.8)  # and it does not come on again on the way
  gap = LaunchGap(DT)
  drive(gap, [20.] * 10)
  told = [gap.update(1.8, 20 / 3.6, False, lead(), SPORT, i == 0) for i in range(200)]
  assert told[0] < 1.4 and told[-1] == pytest.approx(1.8)


@pytest.mark.parametrize("personality, part", [(SPORT, .75), (NORMAL, 1.)])
def test_the_planner_goes_by_it(personality, part):
  planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
  sm = make_sm(False)
  sm['selfdriveState'].personality = personality
  sm['radarState'].leadOne.dRel, sm['radarState'].leadOne.vLead, sm['radarState'].leadOne.aLeadK = 6., 3., 1.
  used = []
  update = planner.mpc.update
  planner.mpc.update = lambda model, radar, t_follow: (used.append(t_follow), update(model, radar, t_follow))
  for v, standstill in ((0., True), (0., True), (2., False), (4., False)):
    sm['carState'].vEgo, sm['carState'].standstill, sm['carState'].vCruise = v, standstill, 80.
    planner.update(sm)
  assert used[-1] == pytest.approx(max(planner.t_follow_gap * part, min(1., planner.t_follow_gap)))
