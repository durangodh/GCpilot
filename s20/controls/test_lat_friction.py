from types import SimpleNamespace

import numpy as np
import pytest

from s20.controls.lat_friction import (LatFriction, T_IDXS, center_jerk_deadzone, lookahead_value)


def _model(acc_y, frame_id=1):
  return SimpleNamespace(acceleration=SimpleNamespace(y=list(acc_y)), frameId=frame_id)


class FakeParams:
  def __init__(self, values):
    self.values = values

  def get(self, key):
    return self.values.get(key)


def test_lookahead_value_same_sign_takes_smallest():
  assert lookahead_value([0.5, 0.3, 0.8], 0.4) == 0.3
  assert lookahead_value([], 0.4) == 0.4


def test_lookahead_value_sign_flip_is_zero():
  assert lookahead_value([0.5, -0.1, 0.8], 0.4) == 0.0


def test_center_deadzone_gone_in_a_curve():
  assert center_jerk_deadzone(20.0, 0.0) > 0.1
  assert center_jerk_deadzone(20.0, 0.5) == 0.0


def test_curve_entry_gives_positive_jerk():
  # lateral accel ramping up to the left at 1 m/s^3: a curve coming
  acc_y = np.clip(T_IDXS * 1.0, 0, 2.0)
  f = LatFriction()
  jerk = f.lookahead_jerk(_model(acc_y), 20.0, 0.0, 0.3)
  assert jerk is not None and jerk > 0.5


def test_curve_exit_gives_negative_jerk():
  # in a 2 m/s^2 curve that unwinds at 1 m/s^3: the wheel should come back early
  acc_y = np.clip(2.0 - T_IDXS * 1.0, 0, 2.0)
  f = LatFriction()
  jerk = f.lookahead_jerk(_model(acc_y), 20.0, 2.0, 0.3)
  assert jerk is not None and jerk < -0.5


def test_straight_small_jerk_is_cut():
  acc_y = T_IDXS * 0.02
  f = LatFriction()
  assert f.lookahead_jerk(_model(acc_y), 20.0, 0.0, 0.3) == 0.0


def test_no_model_falls_back():
  f = LatFriction()
  assert f.lookahead_jerk(None, 20.0, 0.0, 0.3) is None
  assert f.lookahead_jerk(_model([0.0] * 5), 20.0, 0.0, 0.3) is None
  assert f.lookahead_jerk(_model([float("nan")] * len(T_IDXS)), 20.0, 0.0, 0.3) is None


def test_params_defaults_and_clip():
  f = LatFriction()
  f.read_params(FakeParams({}))
  assert (f.accel_factor, f.jerk_factor) == pytest.approx((0.7, 0.4))
  f.read_params(FakeParams({"LatAccelFrictionFactor": 250, "LatJerkFrictionFactor": "0"}))
  assert (f.accel_factor, f.jerk_factor) == pytest.approx((1.0, 0.0))
  assert f.friction_input(1.0, 2.0) == pytest.approx(1.0)
