"""carrot's lateral smoothing in modeld: the model curvature smoothed over 0.13 s (LatSmoothSec 13)."""
import numpy as np
import pytest
from cereal import log

from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.modeld.modeld import CARROT_LAT_SMOOTH_SECONDS, get_action_from_model


def output(curvature_rate):
  plan = np.zeros((1, ModelConstants.IDX_N, ModelConstants.PLAN_WIDTH), dtype=np.float32)
  plan[0, :, Plan.ORIENTATION_RATE][:, 2] = curvature_rate
  plan[0, :, Plan.T_FROM_CURRENT_EULER][:, 2] = curvature_rate * np.array(ModelConstants.T_IDXS)  # a steady turn
  plan[0, :, Plan.VELOCITY][:, 0] = 20.0
  return {'plan': plan, 'plan_stds': np.zeros_like(plan)}


def test_curvature_follows_with_the_smoothing():
  prev = log.ModelDataV2.Action.new_message()
  out = output(0.2)  # yaw rate 0.2 rad/s at 20 m/s: curvature 0.01
  raw = get_action_from_model(out, prev, 0.5, 0.3, 20.0).desiredCurvature
  smoothed = get_action_from_model(out, prev, 0.5, 0.3, 20.0, lat_smooth_seconds=CARROT_LAT_SMOOTH_SECONDS).desiredCurvature
  assert raw == pytest.approx(0.01, rel=1e-3)
  assert smoothed == pytest.approx(raw * (1 - np.exp(-0.05 / 0.13)), rel=1e-3)  # 32 % of the step in one model frame


def test_low_speed_holds_the_curvature():
  prev = log.ModelDataV2.Action.new_message(desiredCurvature=0.003)
  action = get_action_from_model(output(0.2), prev, 0.5, 0.3, 0.1, lat_smooth_seconds=CARROT_LAT_SMOOTH_SECONDS)
  assert action.desiredCurvature == pytest.approx(0.003)
