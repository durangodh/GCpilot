"""
The distance button's gap (cruiseState.leadDistanceBars 1..4) is the driving personality, as carrot's
(LongitudinalPersonality + 1): 1 aggressive, 2 standard, 3 relaxed, 4 moreRelaxed. carrot_functions.py takes from it
the following time (TFollowGap1..4, 1.10 / 1.20 / 1.40 / 1.60 s) and how quickly the plan reacts (jerk factor
0.5 / 0.7 / 1.0 / 1.0). Shown on the S20 screen by GAP_NAMES.
"""

from cereal import log

P = log.LongitudinalPersonality
GAP_PERSONALITY = (P.aggressive, P.standard, P.relaxed, P.moreRelaxed)
GAP_NAMES = ("민첩", "경쾌", "표준", "편안")
GAP_DEFAULT = 3


def cruise_gap(lead_distance_bars) -> int:
  """1..4; none (0) is GAP_DEFAULT"""
  try:
    g = int(lead_distance_bars)
  except (TypeError, ValueError):
    g = 0
  return min(4, max(1, g)) if g > 0 else GAP_DEFAULT


def gap_personality(lead_distance_bars):
  return GAP_PERSONALITY[cruise_gap(lead_distance_bars) - 1]
