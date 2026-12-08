from cereal import log

from s20.controls.cruise_gap import cruise_gap, gap_jerk_factor, gap_personality, gap_t_follow, GAP_NAMES

P = log.LongitudinalPersonality


def test_gaps():
  assert [gap_t_follow(g) for g in (1, 2, 3, 4)] == [1.1, 1.2, 1.4, 1.6]
  assert [gap_jerk_factor(g) for g in (1, 2, 3, 4)] == [0.5, 0.7, 1.0, 1.0]
  assert [gap_personality(g) for g in (1, 2, 3, 4)] == [P.aggressive, P.standard, P.relaxed, P.relaxed]
  assert GAP_NAMES == ("FAST", "NORM", "ECO", "SAFE")


def test_no_gap_is_the_longest():
  assert cruise_gap(0) == 4 and cruise_gap(None) == 4 and cruise_gap(7) == 4 and cruise_gap(-1) == 4
