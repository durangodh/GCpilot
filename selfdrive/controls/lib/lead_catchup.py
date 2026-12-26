"""Behind a radar lead that has pulled away, a light acceleration where the driving model only holds its speed.

The plan takes the lowest of the lead's, the set speed's and the model's acceleration. In tunnels the model asked for
about 0 while the lead went 3-5 km/h faster, and the gap grew from 42 to 97 m in 90 s (2026-12-26). The model's braking,
its stops and its slowing plan are left alone: any of them ends this at once.
"""
import numpy as np

V_MIN = 40 / 3.6         # m/s, the car and the lead
GAP_ON, GAP_OFF = 10., 3.  # m more than the following distance
ON_S = 1.0               # s, with the same lead
D_MAX = 150.             # m
A_MAX = 0.3              # m/s^2
JERK = 0.3               # m/s^3, how it comes on
CLOSE_GAIN, CLOSE_MAX = 0.04, 1.5  # m/s faster than the lead per m too far, and at most
SPEED_GAIN = 0.5         # m/s^2 per m/s
MODEL_BRAKE = -0.12      # m/s^2, the model slows down
MODEL_SLOWER = -1.5      # m/s, the end of the model's speed plan below the speed now


class LeadCatchup:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.a = 0.0
    self.t = 0.0
    self.on = False
    self.track = None

  def update(self, a_e2e, a_model, model_stop, v_plan, v_ego, lead, follow_distance, a_others, allowed):
    """the model's acceleration, or more behind such a lead; a_others: the lead's and the set speed's"""
    track = lead.radarTrackId if lead.status and lead.radar else None
    ok = (allowed and track is not None and track == self.track and lead.dRel < D_MAX and min(v_ego, lead.vLead) > V_MIN
          and not model_stop and a_model > MODEL_BRAKE and len(v_plan) > 0 and v_plan[-1] - v_plan[0] > MODEL_SLOWER)
    self.track = track
    excess = lead.dRel - follow_distance
    if not ok or excess < GAP_OFF:
      self.a, self.t, self.on = 0.0, 0.0, False
      return a_e2e
    self.t = self.t + self.dt if excess > GAP_ON else 0.0
    self.on = self.on or self.t >= ON_S - 1e-6
    if not self.on:
      return a_e2e
    v_close = np.clip(CLOSE_GAIN * excess, 0.0, CLOSE_MAX)
    target = np.clip(SPEED_GAIN * (lead.vLead + v_close - v_ego), 0.0, A_MAX)
    self.a = float(min(target, self.a + JERK * self.dt))
    return max(a_e2e, min(self.a, a_others)) if self.a > 0.0 else a_e2e
