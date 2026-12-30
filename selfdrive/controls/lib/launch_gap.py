"""SPORT, from a standstill behind a lead: a shorter following time until the car is up to speed, so that it stays with the
lead that drives off; the plan otherwise builds the whole following distance while both speed up. From BACK_V on it goes
back to the set one, slowly, so that the car hardly has to fall back for it, and at once when the lead brakes. Only the time to a moving lead: the stop distance and how
the lead's braking is answered stay.
"""
import numpy as np

from cereal import log

PART = 0.25               # of the following time that is left out
T_MIN = 1.0               # s, the closest distance button setting: never shorter than that by this
BACK_V = [25 / 3.6, 55 / 3.6]  # m/s: all of it up to the first, none from the second on
RATE = 0.06               # s per s, how it goes back
RATE_BRAKING = 0.4        # while the lead brakes
LEAD_BRAKES = -0.5        # m/s^2


class LaunchGap:
  def __init__(self, dt):
    self.dt = dt
    self.on = False
    self.cut = 0.0        # s, what is left out now

  def update(self, t_follow, v_ego, standstill, lead, personality, reset):
    """the following time to plan with"""
    sport = personality == log.LongitudinalPersonality.aggressive
    if standstill:
      self.on = bool(sport and lead.status)
    braking = lead.status and lead.aLeadK < LEAD_BRAKES
    self.on = bool(self.on and sport and lead.status and not reset and (standstill or not braking))
    want = 0.0
    if self.on:
      want = max(0.0, min(PART * t_follow, t_follow - T_MIN)) * float(np.interp(v_ego, BACK_V, [1.0, 0.0]))
    if standstill:
      self.cut = want     # it means nothing while the car stands
    else:                 # it never grows on the way
      self.cut = min(self.cut, max(want, self.cut - (RATE_BRAKING if braking else RATE) * self.dt))
    return t_follow - self.cut
