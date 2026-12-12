from cereal import log

from s20.controls.cruise_gap import GAP_DEFAULT, GAP_NAMES, cruise_gap, gap_personality
from openpilot.selfdrive.carrot.carrot_functions import CarrotPlanner

P = log.LongitudinalPersonality


def test_gap_is_carrot_personality():
  # the gap is LongitudinalPersonality + 1
  assert [gap_personality(g) for g in (1, 2, 3, 4)] == [P.aggressive, P.standard, P.relaxed, P.moreRelaxed]
  assert GAP_NAMES == ("민첩", "경쾌", "표준", "편안")


def test_no_gap_is_default():
  assert GAP_DEFAULT == 3
  assert cruise_gap(0) == 3 and cruise_gap(None) == 3 and cruise_gap(-1) == 3 and cruise_gap(7) == 4 and cruise_gap("x") == 3


def test_gap_t_follow_and_jerk():
  # TFollowGap1..4 defaults 1.10 / 1.20 / 1.40 / 1.60 s, jerk factor 0.5 / 0.7 / 1.0 / 1.0
  carrot = CarrotPlanner()
  for _ in range(20):  # the reference planner reads TFollowGap1..4 on its 20th update
    carrot._params_update()
  tfs, jerks = [], []
  for g in (1, 2, 3, 4):
    tfs.append(round(carrot._get_base_t_follow(gap_personality(g), 20.0), 2))
    jerks.append(carrot.jerk_factor)
  assert tfs == [1.1, 1.2, 1.4, 1.6]
  assert jerks == [0.5, 0.7, 1.0, 1.0]
