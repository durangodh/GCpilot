"""
The distance button's gap (cruiseState.leadDistanceBars 1..4) sets the driving personality in 4 steps: how quickly
the plan reacts (jerk factor) and the accel added to the model's with Autospeed on (accel_boost.py).
  1 the phone ROM's aggressive, 2 halfway between aggressive and standard, 3 the phone ROM's standard (the default),
  4 upstream's relaxed (no added accel), softer than standard.
Shown on the S20 screen by GAP_NAMES.

Gap auto mode (GapAutoMode, on by default): the following time is set by the speed (AutoGap), in 4 steps: up to
30 km/h 1, 31-60 km/h 2, 61-110 km/h 3, from 111 km/h 4; a step goes down 3 km/h under where it went up. The time
gets shorter 0.3 s a second; it gets longer only 0.1 s a second, and only as far as the lead is already away (the
MPC's desired distance with the longer time), so a longer step never slows the car down to open the gap.
The S20 screen's gap bars show its step. Off: the distance button sets the following time's step and the Options
panel's GcPersonality the personality. AutoGapTime1..4 are the steps' times in both.
"""

from cereal import log

GAP_T_FOLLOW = (1.0, 1.2, 1.5, 1.8)  # s, the phone ROM's
# get_jerk_factor: aggressive 0.5, standard / relaxed 1.0; on request (2026-12-12) 0.1 quicker for all but relaxed
GAP_JERK = (0.4, 0.65, 0.9, 1.0)
# accel_boost.get_accel_boost (m/s^2 added, extra fraction of the model's accel): aggressive (0.3, 0.2), standard
# (0.15, 0.1), relaxed (0, 0); on request (2026-12-12) the fraction 0.1 more for all but relaxed (the model's accel
# from a stop or with no lead felt slow): 30 / 25 / 20 %, the added accel unchanged
GAP_ACCEL_BOOST = ((0.3, 0.3), (0.225, 0.25), (0.15, 0.2), (0.0, 0.0))
GAP_PERSONALITY = (log.LongitudinalPersonality.aggressive, log.LongitudinalPersonality.standard,
                   log.LongitudinalPersonality.standard, log.LongitudinalPersonality.relaxed)
GAP_NAMES = ("민첩", "경쾌", "표준", "편안")
GAP_DEFAULT = 3  # the phone ROM's standard

AUTO_GAP_UP_KPH = (30.5, 60.5, 110.5)  # above it the next step: 31, 61, 111 km/h
AUTO_GAP_HYST_KPH = 3.0
T_FOLLOW_RATE = 0.3        # s per s, shorter
T_FOLLOW_WIDEN_RATE = 0.1  # s per s, longer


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


def lead_t_follow(d_rel: float, v_ego: float, v_lead: float, stop_distance: float, comfort_brake: float) -> float:
  """the following time the lead's distance gives now (long_mpc's desired distance solved for the time)"""
  if v_ego < 1.0:
    return float('inf')
  return (d_rel - stop_distance - (v_ego ** 2 - v_lead ** 2) / (2 * comfort_brake)) / v_ego


class AutoGap:
  """the following time's step by the speed (km/h), with the time moving smoothly to the step's"""
  def __init__(self):
    self.step = 1
    self.t_follow = None
    self.times = list(GAP_T_FOLLOW)  # s a step, the Options panel's AutoGapTime1..4 (read_params)

  def read_params(self, params):
    """AutoGapTime1..4, x0.01 s (0.7-3.0 s)"""
    for i in range(4):
      try:
        v = int(params.get(f"AutoGapTime{i + 1}", return_default=True) or 0)
      except (TypeError, ValueError):
        v = 0
      self.times[i] = min(3.0, max(0.7, v / 100.)) if v > 0 else GAP_T_FOLLOW[i]

  def update(self, v_kph: float, dt: float, lead_room: float = float('inf'), step: int | None = None) -> float:
    """lead_room: lead_t_follow of the lead, inf with none. step: a fixed step 1..4 (gap auto mode off), else by the
    speed"""
    if step is not None:
      self.step = min(4, max(1, int(step)))
    while step is None and self.step < 4 and v_kph > AUTO_GAP_UP_KPH[self.step - 1]:
      self.step += 1
    while step is None and self.step > 1 and v_kph < AUTO_GAP_UP_KPH[self.step - 2] - AUTO_GAP_HYST_KPH:
      self.step -= 1
    target = self.times[self.step - 1]
    if self.t_follow is None:
      self.t_follow = target
    elif target < self.t_follow:
      self.t_follow = max(target, self.t_follow - T_FOLLOW_RATE * dt)
    elif target > self.t_follow:
      self.t_follow = float(min(target, self.t_follow + T_FOLLOW_WIDEN_RATE * dt, max(self.t_follow, lead_room)))
    return self.t_follow


def personality_step(gap_auto: bool, lead_distance_bars, ui_personality) -> int:
  """the driving personality 1..4: the distance button's with gap auto mode, else the Options panel's"""
  if gap_auto:
    return cruise_gap(lead_distance_bars)
  return cruise_gap(ui_personality)
