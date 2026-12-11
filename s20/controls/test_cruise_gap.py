from cereal import log

from s20.controls.cruise_gap import cruise_gap, gap_accel_boost, gap_jerk_factor, gap_personality, gap_t_follow, GAP_NAMES
from openpilot.selfdrive.controls.lib.accel_boost import get_accel_boost
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_jerk_factor

P = log.LongitudinalPersonality


def test_gaps():
  assert [gap_t_follow(g) for g in (1, 2, 3, 4)] == [1.0, 1.2, 1.5, 1.8]
  assert [gap_jerk_factor(g) for g in (1, 2, 3, 4)] == [0.5, 0.75, 1.0, 1.0]
  assert [gap_personality(g) for g in (1, 2, 3, 4)] == [P.aggressive, P.standard, P.standard, P.relaxed]


def test_four_personality_steps():
  # 1 aggressive, 3 standard, 4 relaxed exactly; 2 halfway between aggressive and standard
  assert gap_accel_boost(1) == get_accel_boost(P.aggressive) and gap_jerk_factor(1) == get_jerk_factor(P.aggressive)
  assert gap_accel_boost(3) == get_accel_boost(P.standard) and gap_jerk_factor(3) == get_jerk_factor(P.standard)
  assert gap_accel_boost(4) == get_accel_boost(P.relaxed) and gap_jerk_factor(4) == get_jerk_factor(P.relaxed)
  mid = [(a + s) / 2 for a, s in zip(get_accel_boost(P.aggressive), get_accel_boost(P.standard), strict=True)]
  assert gap_accel_boost(2) == tuple(round(m, 3) for m in mid)
  assert gap_jerk_factor(2) == (get_jerk_factor(P.aggressive) + get_jerk_factor(P.standard)) / 2
  assert GAP_NAMES == ("FAST", "NORM", "ECO", "SAFE")


def test_no_gap_is_the_longest():
  assert cruise_gap(0) == 4 and cruise_gap(None) == 4 and cruise_gap(7) == 4 and cruise_gap(-1) == 4
