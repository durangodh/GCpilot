# GC pilot: carrot's laneless low-speed curvature smoothing (carrot-wip's test_lateral_startup_control.py test), here
# fading out fully toward 30 km/h
import pytest

from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.drive_helpers import laneless_curvature_smooth_tau, smooth_value


def test_laneless_low_speed_smooth_tau_damps_straight_wobble_only():
  assert laneless_curvature_smooth_tau(30.0 / 3.6, 0.001, 0.001) == 0.0
  assert laneless_curvature_smooth_tau(25.0, 0.001, 0.001) == 0.0
  assert laneless_curvature_smooth_tau(25.0, 0.030, 0.030) == 0.0
  assert laneless_curvature_smooth_tau(3.0, 0.002, 0.001) == pytest.approx(0.26)
  mid_tau = laneless_curvature_smooth_tau(20.0 / 3.6, 0.002, 0.002)
  assert 0.10 < mid_tau < 0.15
  assert laneless_curvature_smooth_tau(3.0, 0.020, 0.005) == pytest.approx(0.10)
  assert laneless_curvature_smooth_tau(3.0, 0.002, -0.020) == pytest.approx(0.10)


def test_no_smoothing_above_30_kmh():
  assert smooth_value(0.004, 0.0, laneless_curvature_smooth_tau(20.0, 0.004, 0.0), DT_CTRL) == 0.004


def test_controlsd_rate_smoothing_reaches_the_target():
  # 100 Hz, tau 0.26 s: 1 s later the target is about 98% reached
  prev = 0.0
  for _ in range(100):
    prev = smooth_value(0.004, prev, laneless_curvature_smooth_tau(3.0, 0.004, prev), DT_CTRL)
  assert 0.0039 < prev <= 0.004
