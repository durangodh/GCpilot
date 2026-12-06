"""s20: openpilot longitudinal: a lead closing in lowers the cruise speed early (S20LeadSlowdown, on by default).

While the lead (radarState.leadOne) closes faster than 1 m/s and the gap past 5 m is under 22 s of the closing speed,
the cruise speed is capped at the speed - 1.2 * vRel^2 / gap (twice the deceleration that matches the lead's speed over
the gap, with 20 % margin, for one second), at least 30 km/h. The cap starts at the speed + 3 km/h and follows its
target with a 1 s time constant, so the car eases off (the cruise deceleration stays master's -0.5 m/s^2) before the MPC
has to brake for the lead; the MPC still keeps the distance. When the lead stops closing, the cap comes back up to the
set speed with the same time constant and then lets go. Speeds are the cluster's, like the set speed, before the
cluster ratio scales it (long_tune.ClusterRatio).
"""
import numpy as np

GAP_OFFSET = 5.        # m of the lead's distance not counted
CLOSING_MIN = 1.       # m/s the lead closes at least
LOOKAHEAD_T = 22.      # s of the closing speed the gap is under
FACTOR = 1.2
START_MARGIN = 3. / 3.6  # m/s above the speed the cap starts at
SPEED_MIN = 30. / 3.6    # m/s
TAU = 1.0                # s


def lead_target(v_cluster: float, lead) -> float | None:
  """the cruise speed (m/s) for a closing lead, None when it is not closing in"""
  if lead is None or not lead.present:
    return None
  d = lead.dRel - GAP_OFFSET
  if lead.vRel < -CLOSING_MIN and 0. < d < -lead.vRel * LOOKAHEAD_T:
    return max(v_cluster - FACTOR * lead.vRel ** 2 / d, SPEED_MIN)
  return None


class LeadSlowdown:
  def __init__(self, dt: float):
    self.k = 1. - float(np.exp(-dt / TAU))
    self.reset()

  def reset(self):
    self.cap: float | None = None
    self.limited = False

  def update(self, v_cruise: float, v_cluster: float, lead, enabled: bool = True) -> float:
    """-> the cruise speed (m/s); v_cruise: the set speed (m/s, cluster), v_cluster: carState.vEgoCluster"""
    if not enabled:
      self.reset()
      return v_cruise
    target = lead_target(v_cluster, lead)
    goal = v_cruise
    if target is None:
      self.limited = False
    elif target < v_cruise:
      goal = target
      if not self.limited:
        self.limited = True
        self.cap = min(v_cluster + START_MARGIN, v_cruise)
    if self.cap is None:
      return v_cruise
    self.cap += self.k * (goal - self.cap)
    if not self.limited and self.cap >= v_cruise - 0.05:
      self.cap = None  # back at the set speed
      return v_cruise
    return min(v_cruise, self.cap)
