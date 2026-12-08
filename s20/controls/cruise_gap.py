"""
The distance button's gap (cruiseState.leadDistanceBars 1..4) sets the following time, how quickly the plan reacts
(jerk factor) and the driving personality, as the reference does with that button (its TFollowGap1..4 defaults, without
its speed / braking / drive mode corrections). Shown on the S20 screen and the HUD as 1 FAST, 2 NORM, 3 ECO, 4 SAFE.
"""
from cereal import log

GAP_T_FOLLOW = (1.1, 1.2, 1.4, 1.6)  # s
GAP_JERK = (0.5, 0.7, 1.0, 1.0)
GAP_PERSONALITY = (log.LongitudinalPersonality.aggressive, log.LongitudinalPersonality.standard,
                   log.LongitudinalPersonality.relaxed, log.LongitudinalPersonality.relaxed)
GAP_NAMES = ("FAST", "NORM", "ECO", "SAFE")


def cruise_gap(lead_distance_bars) -> int:
  """1..4; none (0) is the longest, as the car's default"""
  try:
    g = int(lead_distance_bars)
  except (TypeError, ValueError):
    g = 0
  return min(4, max(1, g)) if g > 0 else 4


def gap_t_follow(lead_distance_bars) -> float:
  return GAP_T_FOLLOW[cruise_gap(lead_distance_bars) - 1]


def gap_jerk_factor(lead_distance_bars) -> float:
  return GAP_JERK[cruise_gap(lead_distance_bars) - 1]


def gap_personality(lead_distance_bars):
  return GAP_PERSONALITY[cruise_gap(lead_distance_bars) - 1]
