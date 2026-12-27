from types import SimpleNamespace

import numpy as np
import pytest

from cereal import car
from openpilot.common.params import Params
from openpilot.selfdrive.controls.lib.curve_center import DEADBAND, LAT_ACCEL_MAX, CurveCenter
from openpilot.selfdrive.controls.lib.lead_catchup import A_MAX, LeadCatchup
from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp
from openpilot.selfdrive.controls.lib.tunnel import Tunnel
from openpilot.selfdrive.controls.ntune import ntune_scc_get
from openpilot.selfdrive.controls.tests.test_planner_np_rom import make_sm

DT = 0.05


# ---- tunnel
def run_tunnel(tunnel, seconds, dark, gps_age, v=25.):
  for _ in range(int(seconds / DT)):
    tunnel.update(dark, gps_age, v)
  return tunnel.inside


def test_tunnel_in_and_out():
  tunnel = Tunnel(DT)
  assert not run_tunnel(tunnel, 5, 0., .5)
  assert not run_tunnel(tunnel, 2, 1., 2.)  # dark, the fix still fresh
  assert run_tunnel(tunnel, 1, 1., 4.)
  assert run_tunnel(tunnel, 60, 1., 60.)
  assert run_tunnel(tunnel, .5, .1, 60.)    # a bright spot
  assert not run_tunnel(tunnel, 2, .1, 60.)


@pytest.mark.parametrize("dark, gps_age, v", [(1., .5, 25.), (0., 30., 25.), (1., 30., 3.)], ids=["night", "no_sky", "car_park"])
def test_no_tunnel(dark, gps_age, v):
  tunnel = Tunnel(DT)
  run_tunnel(tunnel, 1, 0., .5)
  assert not run_tunnel(tunnel, 30, dark, gps_age, v)


def test_no_tunnel_without_gps_since_the_start():
  assert not run_tunnel(Tunnel(DT), 30, 1., None)
  assert not run_tunnel(Tunnel(DT), 30, 1., 40.)


def test_night_tunnel_ends_with_the_gps():
  tunnel = Tunnel(DT)
  run_tunnel(tunnel, 1, 1., .5)
  assert run_tunnel(tunnel, 4, 1., 5.)
  assert not run_tunnel(tunnel, 2, 1., .5)


@pytest.mark.parametrize("percent", [0, 5, 20, 50])
def test_tunnel_distance(percent):
  """the planner's following time in the tunnel and after it: percent more of the whole distance, the gap button as it was"""
  Params().put("TunnelGapPercent", percent)
  planner = LongitudinalPlannerNp(car.CarParams.new_message(openpilotLongitudinalControl=True, startAccel=1.0))
  sm = make_sm(False)
  sm['carState'].vEgo, sm['carState'].standstill, sm['carState'].vCruise = 25., False, 100.
  sm['radarState'].leadOne.dRel, sm['radarState'].leadOne.vLead = 45., 25.
  used = []
  update = planner.mpc.update
  planner.mpc.update = lambda model, radar, t_follow: (used.append(t_follow), update(model, radar, t_follow))
  gap = None
  for tunnel, seconds in ((False, 1), (True, 25), (False, 25)):
    for _ in range(int(seconds / DT)):
      planner.update(sm, tunnel=tunnel)
    gap = gap or planner.gap
    assert planner.gap == gap
    used.append(None)
  normal, inside, after = (used[i - 1] for i, t in enumerate(used) if t is None)
  stop = ntune_scc_get('stopDistance')
  assert (inside * 25. + stop) / (normal * 25. + stop) == pytest.approx(1. + percent / 100., abs=1e-3)
  assert after == pytest.approx(normal)
  times = [t for t in used if t is not None]
  assert max(abs(b - a) for a, b in zip(times, times[1:], strict=False)) <= 0.05 * DT + 1e-9  # slowly


# ---- the lead that pulls away
def lead(d=70., v=26., track=0, radar=True):
  return SimpleNamespace(status=True, radar=radar, radarTrackId=track, dRel=d, vLead=v)


def catch_up(seconds=5, a_model=0., stop=False, v_plan=(25., 25.), v_ego=25., follow=45., others=.5, allowed=True, c=None, **kw):
  c = c or LeadCatchup(DT)
  for _ in range(int(seconds / DT)):
    a = c.update(a_model, a_model, stop, v_plan, v_ego, lead(**kw), follow, others, allowed)
  return a


def test_catches_up_lightly():
  assert 0.2 < catch_up() <= A_MAX
  assert catch_up(d=51.) > 0.  # from 5 m more than the following distance
  assert catch_up(others=.1) == pytest.approx(.1)  # never more than the lead's and the set speed's


@pytest.mark.parametrize("kw", [dict(a_model=-.2), dict(stop=True), dict(v_plan=(25., 20.)), dict(d=49.), dict(radar=False),
                                dict(v=20.), dict(v_ego=10.), dict(allowed=False)])
def test_the_model_or_the_lead_keeps_it_off(kw):
  assert catch_up(**kw) == kw.get('a_model', 0.)


def test_the_model_braking_ends_it_at_once():
  c = LeadCatchup(DT)
  assert catch_up(c=c) > 0.2
  assert c.update(-.5, -.5, False, (25., 24.), 25., lead(), 45., .5, True) == -.5


def test_another_lead_starts_over():
  c = LeadCatchup(DT)
  catch_up(c=c)
  assert c.update(0., 0., False, (25., 25.), 25., lead(track=3), 45., .5, True) == 0.


# ---- the middle in curves
X = np.linspace(0., 60., 33)


def make_model(inside, curvature=1 / 135., width=3.5, probs=(.5, .9, .9, .5)):
  """right curves positive; the car and its path are inside of the middle"""
  y = -np.sign(curvature) * inside
  lines = [SimpleNamespace(x=X, y=np.full(33, y + off)) for off in (-1.5 * width, -width / 2, width / 2, 1.5 * width)]
  return SimpleNamespace(action=SimpleNamespace(desiredCurvature=curvature), laneLines=lines, laneLineProbs=probs,
                         position=SimpleNamespace(x=X, y=np.zeros(33)))


def center(model, allowed=True, v=18., seconds=4, c=None):
  c = c or CurveCenter(.01)
  k = 0.
  for i in range(round(seconds / .01)):
    k = c.update(model, i % 5 == 0, v, allowed)
  return k * v ** 2


@pytest.mark.parametrize("curvature", [1 / 135., -1 / 135.])
def test_pushes_out_of_the_inside(curvature):
  a = center(make_model(.7, curvature))
  assert np.sign(a) == -np.sign(curvature) and .2 < abs(a) <= LAT_ACCEL_MAX + 1e-6
  assert abs(center(make_model(2., curvature))) <= LAT_ACCEL_MAX + 1e-6


@pytest.mark.parametrize("model", [make_model(DEADBAND - .05), make_model(-.8), make_model(.7, 1 / 1000.), make_model(.7, probs=(.5, .3, .9, .5)),
                                   make_model(.7, probs=(.5, .9, .7, .5)), make_model(.7, width=5.)],
                         ids=["near_middle", "outside", "straight", "no_outside_line", "weak_inside_line", "wide"])
def test_no_push(model):
  assert center(model) == 0.


def test_a_wide_lane_does_not_pull_further_out():
  assert center(make_model(.6, width=4.2)) == 0.  # 1.5 m from the inside line, within the deadband of a 3.5 m lane


def test_slow_and_not_allowed():
  assert center(make_model(.7), v=5.) == 0.
  assert center(make_model(.7), allowed=False) == 0.
  c = CurveCenter(.01)
  assert center(make_model(.7), c=c) != 0.
  assert center(make_model(.7), allowed=False, seconds=.3, c=c) == pytest.approx(0.)  # the hands on the wheel
