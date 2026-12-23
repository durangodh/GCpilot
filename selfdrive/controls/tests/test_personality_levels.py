from cereal import log
from openpilot.selfdrive.controls.lib.accel_boost import get_accel_boost
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc_np import get_jerk_factor
from openpilot.selfdrive.selfdrived.selfdrived import PERSONALITY_LEVELS, read_personality
from s20.hud.remote_hud import PERSONALITY_HUD, PERSONALITY_NAMES

P = log.LongitudinalPersonality
SPORT, NORMAL, ECO = P.aggressive, P.standard, P.relaxed


class FakeParams:
  def __init__(self, v):
    self.v = v

  def get(self, key, return_default=False):
    return self.v


def test_sport_keeps_the_sport_values():
  assert get_jerk_factor(SPORT) == 0.5
  assert get_accel_boost(SPORT) == (0.3, 0.2)


def test_eco_is_the_phone_roms_standard():
  assert get_jerk_factor(ECO) == 1.0
  assert get_accel_boost(ECO) == (0.15, 0.1)


def test_normal_is_halfway():
  assert get_jerk_factor(NORMAL) == (get_jerk_factor(SPORT) + get_jerk_factor(ECO)) / 2
  for n, s, e in zip(get_accel_boost(NORMAL), get_accel_boost(SPORT), get_accel_boost(ECO), strict=True):
    assert abs(n - (s + e) / 2) < 1e-9


def test_three_levels_on_the_screen_and_hud():
  assert PERSONALITY_LEVELS == 3
  assert [read_personality(FakeParams(v)) for v in (0, 1, 2, 3, None)] == [0, 1, 2, 1, 1]
  assert PERSONALITY_NAMES == {0: "SPORT", 1: "NORM", 2: "ECO"}  # the HUD app's box
  assert PERSONALITY_HUD == {0: 4, 1: 3, 2: 2}  # the HUD app's FAST red, NORM grey, ECO green
