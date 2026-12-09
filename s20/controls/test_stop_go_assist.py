import math
from types import SimpleNamespace as NS

import pytest

from s20.controls.stop_go_assist import (StopGoAssist, DEPART_ACCEL, STOP_GUARD_MIN_ACCEL, SOFT_END_ACCEL, depart_accel,
                                          departure_go, soft_stop, stop_guard, stop_guard_min_accel)


def lead(d_rel, v_lead, a_lead=0.0, radar=True, status=True, track=7):
  return NS(status=status, radar=radar, dRel=d_rel, vLead=v_lead, aLeadK=a_lead, radarTrackId=track if radar else -1)


NO_LEAD = lead(0., 0., status=False, radar=False)


def test_stop_guard_strengthens_weak_low_speed_braking():
  stopped = lead(7.0, 0.0)
  assert stop_guard(-0.2, 2.0, stopped, 5.0) == pytest.approx(-1.0)
  assert stop_guard(-1.4, 2.0, stopped, 5.0) == -1.4
  # a moving lead, a higher speed or planned accel: untouched
  assert stop_guard(-0.2, 2.0, lead(7.0, 1.0), 5.0) == -0.2
  assert stop_guard(-0.2, 3.5, stopped, 5.0) == -0.2
  assert stop_guard(0.1, 2.0, stopped, 5.0) == 0.1


def test_strengths_scale_0_to_10():
  assert stop_guard_min_accel(0) == 0.0
  assert stop_guard_min_accel(1) == pytest.approx(-0.7)
  assert stop_guard_min_accel(5) == pytest.approx(STOP_GUARD_MIN_ACCEL)
  assert stop_guard_min_accel(10) == pytest.approx(-2.5)
  tight = lead(5.5, 0.0)
  assert stop_guard(-0.2, 2.0, tight, 5.0, 0) == -0.2
  assert stop_guard(-0.2, 2.0, tight, 5.0, 5) == pytest.approx(-1.5)
  assert stop_guard(-0.2, 2.0, tight, 5.0, 10) == pytest.approx(-2.5)
  assert depart_accel(0) == 0.0
  assert depart_accel(1) == pytest.approx(0.4)
  assert depart_accel(5) == pytest.approx(DEPART_ACCEL)
  assert depart_accel(10) == pytest.approx(2.2)


def test_soft_stop_eases_but_keeps_the_min_gap():
  assert soft_stop(-1.2, 0.5, lead(5.0, 0.0)) == pytest.approx(SOFT_END_ACCEL)
  assert soft_stop(-1.2, 0.5, lead(2.6, 0.0)) == -1.2


def test_departure_go_needs_a_stable_radar_lead_pulling_away():
  moving = lead(3.5, 1.0, 0.2)
  assert departure_go(0.0, moving, 0.5, True)
  assert not departure_go(0.0, moving, 0.5, False)
  assert not departure_go(0.0, moving, 3.5, True)
  assert not departure_go(0.0, lead(3.5, 1.0, 0.2, radar=False), 0.5, True)
  assert not departure_go(0.0, lead(2.0, 1.0, 0.2), 0.5, True)


def cs(v, standstill=False):
  return NS(vEgo=v, standstill=standstill)


def step(a, mode=2, v=0.0, standstill=False, lead_one=None, frames=1, **kw):
  args = dict(lead_mpc=True, lead_plan=False, v_cruise=10.0, accel_max=2.0, stop_distance=5.0, blocked=False, red_light=False)
  args.update(kw)
  out = None
  for _ in range(frames):
    out = a.update(-0.3, True, cs(v, standstill), lead_one or lead(3.5, 1.0, 0.2), NO_LEAD, **args)
  return out


def test_departure_after_a_standstill_only():
  a = StopGoAssist()
  a.mode = 2
  assert a.since_standstill == math.inf
  # no standstill seen yet: nothing
  assert step(a, frames=5) == (-0.3, True)
  step(a, standstill=True)
  assert step(a, frames=3) == (pytest.approx(DEPART_ACCEL), False)


def test_departure_waits_for_a_tracked_lead_and_skips_red_lights_and_blocks():
  a = StopGoAssist()
  a.mode = 2
  step(a, standstill=True)
  a.track_frames = 0
  assert step(a, frames=1) == (-0.3, True)  # 1 frame of the track
  assert step(a, frames=1) == (-0.3, True)  # 2
  assert step(a, frames=1, red_light=True) == (-0.3, True)
  assert step(a, frames=1, blocked=True) == (-0.3, True)
  assert step(a, frames=1, lead_mpc=False) == (-0.3, True)
  assert step(a, frames=1, v_cruise=0.0) == (-0.3, True)
  assert step(a, frames=1) == (pytest.approx(DEPART_ACCEL), False)


def test_mode_and_strength_gate_each_part():
  a = StopGoAssist()
  a.mode = 1
  step(a, standstill=True)
  assert step(a, frames=3) == (-0.3, True)  # mode 1: no departure
  a.mode, a.start_strength = 2, 0
  assert step(a, frames=1) == (-0.3, True)
  a.mode = 0
  assert a.update(-0.2, False, cs(2.0), lead(7.0, 0.0), NO_LEAD, True, True, 10.0, 2.0, 5.0, False, False) == (-0.2, False)
  a.mode = 1
  assert a.update(-0.2, False, cs(2.0), lead(7.0, 0.0), NO_LEAD, True, True, 10.0, 2.0, 5.0, False, False)[0] == pytest.approx(-1.0)
  a.stop_strength = 0
  assert a.update(-0.2, False, cs(2.0), lead(7.0, 0.0), NO_LEAD, True, True, 10.0, 2.0, 5.0, False, False) == (-0.2, False)


def test_soft_stop_only_at_mode_3_on_the_lead_plan():
  a = StopGoAssist()
  a.mode = 2
  assert a.update(-1.2, True, cs(0.5), lead(5.0, 0.0), NO_LEAD, True, True, 10.0, 2.0, 5.0, False, False)[0] == -1.2
  a.mode = 3
  assert a.update(-1.2, True, cs(0.5), lead(5.0, 0.0), NO_LEAD, True, True, 10.0, 2.0, 5.0, False, False)[0] == pytest.approx(-0.5)
  # the model's plan is lower (lead_plan False): no relief
  assert a.update(-1.2, True, cs(0.5), lead(5.0, 0.0), NO_LEAD, True, False, 10.0, 2.0, 5.0, False, False)[0] == -1.2
  assert a.update(-1.2, True, cs(0.5), lead(5.0, 0.0), lead(20., 0.), True, True, 10.0, 2.0, 5.0, False, False)[0] == -1.2


def test_params_defaults():
  from openpilot.common.params import Params
  p = Params()
  for k in ("StopGoLongAssist", "StopGoStopStrength", "StopGoStartStrength"):
    p.remove(k)
  a = StopGoAssist()
  a.read_params(p)
  assert (a.mode, a.stop_strength, a.start_strength) == (0, 5, 5)
