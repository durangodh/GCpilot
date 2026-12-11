"""
The distance button's gap (cruiseState.leadDistanceBars 1..4) sets the driving personality in 4 steps: how quickly
the plan reacts (jerk factor) and the accel added to the model's with Autospeed on (accel_boost.py).
  1 the phone ROM's aggressive, 2 halfway between aggressive and standard, 3 the phone ROM's standard (the default),
  4 upstream's relaxed (no added accel), softer than standard.
Shown on the S20 screen by GAP_NAMES.

The following time is set by the speed (AutoGap, on request), in the phone ROM's 4 steps (CRUISE_GAP_V): up to
30 km/h 1, 31-60 km/h 2, 61-110 km/h 3, from 111 km/h 4; a step goes down 3 km/h under where it went up, and the
time moves 0.3 s a second. The S20 screen's gap bars show its step.
"""
import numpy as np

from cereal import log

GAP_T_FOLLOW = (1.0, 1.2, 1.5, 1.8)  # s, the phone ROM's
GAP_JERK = (0.5, 0.75, 1.0, 1.0)  # get_jerk_factor: aggressive 0.5, standard / relaxed 1.0
# accel_boost.get_accel_boost (m/s^2 added, extra fraction of the model's accel): aggressive (0.3, 0.2), standard
# (0.15, 0.1), relaxed (0, 0)
GAP_ACCEL_BOOST = ((0.3, 0.2), (0.225, 0.15), (0.15, 0.1), (0.0, 0.0))
GAP_PERSONALITY = (log.LongitudinalPersonality.aggressive, log.LongitudinalPersonality.standard,
                   log.LongitudinalPersonality.standard, log.LongitudinalPersonality.relaxed)
GAP_NAMES = ("민첩", "경쾌", "표준", "편안")
GAP_DEFAULT = 3  # the phone ROM's standard

AUTO_GAP_UP_KPH = (30.5, 60.5, 110.5)  # above it the next step: 31, 61, 111 km/h
AUTO_GAP_HYST_KPH = 3.0
T_FOLLOW_RATE = 0.3  # s per s


def cruise_gap(lead_distance_bars) -> int:
  """1..4; none (0) is standard"""
  try:
    g = int(lead_distance_bars)
  except (TypeError, ValueError):
    g = 0
  return min(4, max(1, g)) if g > 0 else GAP_DEFAULT


def gap_t_follow(lead_distance_bars) -> float:
  return GAP_T_FOLLOW[cruise_gap(lead_distance_bars) - 1]


def gap_jerk_factor(lead_distance_bars) -> float:
  return GAP_JERK[cruise_gap(lead_distance_bars) - 1]


def gap_accel_boost(lead_distance_bars) -> tuple[float, float]:
  return GAP_ACCEL_BOOST[cruise_gap(lead_distance_bars) - 1]


def gap_personality(lead_distance_bars):
  return GAP_PERSONALITY[cruise_gap(lead_distance_bars) - 1]


class AutoGap:
  """the following time's step by the speed (km/h), with the time moving smoothly to the step's"""
  def __init__(self):
    self.step = 1
    self.t_follow = None

  def update(self, v_kph: float, dt: float) -> float:
    while self.step < 4 and v_kph > AUTO_GAP_UP_KPH[self.step - 1]:
      self.step += 1
    while self.step > 1 and v_kph < AUTO_GAP_UP_KPH[self.step - 2] - AUTO_GAP_HYST_KPH:
      self.step -= 1
    target = GAP_T_FOLLOW[self.step - 1]
    if self.t_follow is None:
      self.t_follow = target
    else:
      self.t_follow += float(np.clip(target - self.t_follow, -T_FOLLOW_RATE * dt, T_FOLLOW_RATE * dt))
    return self.t_follow
