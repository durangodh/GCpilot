from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.controls.lib.curve_display import CurveDisplay
from openpilot.selfdrive.modeld.constants import ModelConstants

DT = 0.05
T = np.array(ModelConstants.T_IDXS)


def model(v_now, v_curve, lat_accel, curve_t=4.):
  """the plan slows to v_curve by curve_t, where the curve is at its sharpest"""
  v = np.interp(T, [0., curve_t], [v_now, v_curve])
  yaw_rate = lat_accel * np.exp(-((T - curve_t) / 2) ** 2) / np.maximum(v, 1.)
  return SimpleNamespace(position=SimpleNamespace(t=T.tolist()), velocity=SimpleNamespace(x=v.tolist()),
                         orientationRate=SimpleNamespace(z=yaw_rate.tolist()))


def run(display, m, v_ego, a_target, by_model=True, seconds=1.):
  for _ in range(int(seconds / DT)):
    speed = display.update(m, 0., v_ego, a_target, by_model)
  return speed


@pytest.mark.parametrize("sign", [1, -1])
def test_curve_shown_and_gone(sign):
  display = CurveDisplay(DT)
  assert run(display, model(17., 11., sign * 2.5), 17., -.5) == pytest.approx(11., abs=.5)
  # in the curve, the plan no slower than now: still shown, not over the car's own speed
  assert run(display, model(11., 11.5, sign * 2.5, .5), 11., 0., seconds=3.) == pytest.approx(11., abs=.5)
  assert run(display, model(12., 16., 0.), 12., .6, seconds=1.2) == 0.


@pytest.mark.parametrize("m, v_ego, a_target, by_model", [
  (model(17., 11., .3), 17., -.5, True),    # slowing on a straight road
  (model(17., 16.8, 2.), 17., -.2, True),   # a curve at a steady speed
  (model(17., 11., 2.5), 17., .1, True),    # not slowing yet
  (model(17., 11., 2.5), 17., -.5, False),  # for a lead
  (model(5., 3., 2.5), 5., -.5, True),      # a turn at a crossing
], ids=["straight", "steady", "no_brake", "lead", "crossing"])
def test_not_shown(m, v_ego, a_target, by_model):
  assert run(CurveDisplay(DT), m, v_ego, a_target, by_model, seconds=3.) == 0.


def test_no_plan():
  empty = SimpleNamespace(position=SimpleNamespace(t=[]), velocity=SimpleNamespace(x=[]), orientationRate=SimpleNamespace(z=[]))
  assert CurveDisplay(DT).update(empty, 0., 17., -.5, True) == 0.
