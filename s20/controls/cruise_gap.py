"""
The distance button's gap (cruiseState.leadDistanceBars 1..4) sets the following time (the phone ROM's CRUISE_GAP_V),
and the driving personality in 4 steps: how quickly the plan reacts (jerk factor) and the accel added to the model's
with Autospeed on (accel_boost.py).
  1 the phone ROM's aggressive, 2 halfway between aggressive and standard, 3 the phone ROM's standard,
  4 upstream's relaxed (no added accel), softer than standard.
Shown on the S20 screen and the HUD as 1 FAST, 2 NORM, 3 ECO, 4 SAFE.
"""
from cereal import log

GAP_T_FOLLOW = (1.0, 1.2, 1.5, 1.8)  # s, the phone ROM's
GAP_JERK = (0.5, 0.75, 1.0, 1.0)  # get_jerk_factor: aggressive 0.5, standard / relaxed 1.0
# accel_boost.get_accel_boost (m/s^2 added, extra fraction of the model's accel): aggressive (0.3, 0.2), standard
# (0.15, 0.1), relaxed (0, 0)
GAP_ACCEL_BOOST = ((0.3, 0.2), (0.225, 0.15), (0.15, 0.1), (0.0, 0.0))
GAP_PERSONALITY = (log.LongitudinalPersonality.aggressive, log.LongitudinalPersonality.standard,
                   log.LongitudinalPersonality.standard, log.LongitudinalPersonality.relaxed)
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


def gap_accel_boost(lead_distance_bars) -> tuple[float, float]:
  return GAP_ACCEL_BOOST[cruise_gap(lead_distance_bars) - 1]


def gap_personality(lead_distance_bars):
  return GAP_PERSONALITY[cruise_gap(lead_distance_bars) - 1]
