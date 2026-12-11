from cereal import log

from s20.controls.cruise_gap import AutoGap, cruise_gap, gap_accel_boost, gap_jerk_factor, gap_personality, gap_t_follow, GAP_NAMES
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
  assert GAP_NAMES == ("민첩", "경쾌", "표준", "편안")


def test_no_gap_is_standard():
  assert cruise_gap(0) == 3 and cruise_gap(None) == 3 and cruise_gap(-1) == 3 and cruise_gap(7) == 4


def run(g, kph, seconds=0.05):
  for _ in range(max(1, int(round(seconds / 0.05)))):
    g.update(kph, 0.05)
  return g.step


def test_auto_gap_steps_by_speed():
  for kph, step in ((0, 1), (30, 1), (31, 2), (60, 2), (61, 3), (110, 3), (111, 4), (150, 4)):
    assert run(AutoGap(), kph) == step, kph


def test_auto_gap_goes_down_3_kph_lower():
  g = AutoGap()
  assert run(g, 31) == 2
  assert run(g, 29) == 2 and run(g, 27.6) == 2
  assert run(g, 27.4) == 1
  g = AutoGap()
  assert run(g, 112) == 4 and run(g, 108) == 4 and run(g, 107) == 3


def test_auto_gap_time_moves_smoothly():
  g = AutoGap()
  run(g, 20)
  assert g.t_follow == 1.0
  run(g, 40, 0.5)  # 0.3 s a second
  assert 1.14 < g.t_follow < 1.16
  run(g, 40, 2.0)
  assert g.t_follow == 1.2
