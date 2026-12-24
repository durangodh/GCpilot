"""How quickly the car starts behind a lead that moves away (LeadStartLevel, nTune): 5 at once with the car's whole start
accel, down to 1 the calmest, 3 by default. Only a start from a standstill behind a lead; a start with no lead, stopping and driving
are the same at every level.

level: (s from the lead moving away to the start, the part of the car's start accel)
"""
import math

LEAD_START_LEVELS = {1: (1.2, 0.6), 2: (0.9, 0.7), 3: (0.6, 0.8), 4: (0.3, 0.9), 5: (0.0, 1.0)}
LEAD_START_DEFAULT = 3
LEAD_START_V = 0.2  # m/s, the lead moves away


def read_lead_start(params):
  """(wait, part of the start accel) at the LeadStartLevel; the default's when missing or out of range"""
  try:
    level = int(float(params.get("LeadStartLevel", return_default=True)))
  except (TypeError, ValueError):
    level = LEAD_START_DEFAULT
  return LEAD_START_LEVELS.get(level, LEAD_START_LEVELS[LEAD_START_DEFAULT])


class LeadStartWait:
  """longcontrol: how long the lead has been moving away, against the level's wait"""
  def __init__(self, dt):
    self.dt = dt
    self.wait = LEAD_START_LEVELS[LEAD_START_DEFAULT][0]
    self.t = 0.0

  def update(self, lead):
    if lead is not None and lead.status:
      self.t = self.t + self.dt if lead.vLeadK > LEAD_START_V else 0.0
    elif 0.0 < self.t < self.wait:
      self.t += self.dt  # the radar lost the lead for a moment: the wait goes on
    else:
      self.t = 0.0

  def behind_lead(self, lead):
    return bool((lead is not None and lead.status) or self.t > 0.0)

  def waiting(self, lead):
    return self.behind_lead(lead) and self.t < self.wait


class LeadStartCap:
  """planner: the most accel from a standstill behind a lead, held until the wheels turn and let up at the jerk after
  that; none at the quickest level"""
  def __init__(self):
    self.a = math.inf

  def update(self, a_target, a_start, part, lead_status, standstill, car_off, reset, jerk_step):
    if reset or part >= 1.0:
      self.a = math.inf
    elif standstill:
      self.a = a_start * part if lead_status else math.inf
    elif car_off:
      self.a += jerk_step
      if self.a >= a_target:
        self.a = math.inf
    return min(a_target, self.a)
