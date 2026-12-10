# GC pilot: g_blinker's very low speed wobble filter in the torque controller
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque


def make():
  c = object.__new__(LatControlTorque)
  c.dt = DT_CTRL
  c.low_speed_curv_filtered = 0.0
  return c


def test_straight_jitter_is_smoothed_at_a_crawl():
  c = make()
  out = [c.low_speed_filter(True, 0.5, 0.005 if i % 10 < 5 else -0.005) for i in range(200)]
  assert max(abs(x) for x in out[100:]) < 0.002


def test_no_filter_above_2_5_ms():
  c = make()
  assert c.low_speed_filter(True, 3.0, 0.005) == 0.005


def test_turn_goes_through_as_is():
  c = make()
  assert c.low_speed_filter(True, 0.5, 0.05) == 0.05


def test_not_active_follows_the_target():
  c = make()
  assert c.low_speed_filter(False, 0.5, 0.01) == 0.01
  assert c.low_speed_curv_filtered == 0.01


def test_filtered_value_catches_up():
  c = make()
  for _ in range(300):
    x = c.low_speed_filter(True, 1.0, 0.01)
  assert abs(x - 0.01) < 1e-4
