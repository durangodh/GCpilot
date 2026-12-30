"""The model's braking for a stop, let up while it is more than the stop takes.

On the way to a stop the model often brakes 1.3..2 times what the stop takes, far ahead, and the car then rolls the last
metres slowly and stops well before the car ahead; nTune's stop distance only moves the lead MPC. The model's braking is let
up towards the constant one that ends at the place to stop:
- behind a car that stands (measured by the radar) nTune's stop distance behind it, once the model's own stop point was
  at that car (the boundary of the start behind a lead), less and less the farther it comes before it (HOLD_BP). A stop
  point farther before the car is a stop of its own (a red light with a car beyond it) and stays the model's;
- else (a red light, a queue, a lead still rolling) the model's stop point, not taken at its word: the plan often ends past
  the place and comes nearer on the way, so only POINT_PART of the way counts, and a nearer lead counts.
Only ever lets the model's braking up. The lead MPC brakes as before, and a stop that takes hard braking is the model's.
"""
import numpy as np

STOP_V_END = [3.0, 5.0]     # m/s, the plan's speed in 10 s: a stop .. not one
END_DECEL = 1.0             # m/s^2, from that speed on to the stop
POINT_PART, MARGIN = 0.85, 3.0  # m, the part of the way to the plan's stop point to stop in, less this
NEED_BP = [0.40, 0.70]      # m/s^2, the constant braking the stop takes: early on, lighter still ..
EARLY_BRAKE = [0.15, 0.70]  # m/s^2, .. up to that much, and the needed one after that
NEAR_BP = [10.0, 20.0]      # m to the place behind a car: the needed one all along, else the brake goes and comes back
RELIEF_RATE_UP = 0.8        # m/s^2 per s, letting up on the model's braking
RELIEF_RATE_DOWN = 2.0      # m/s^2 per s, back to it
POINT_TAU_NEAR, POINT_TAU_FAR = 0.2, 1.0  # s, a nearer stop point counts sooner than a farther one
LEAD_BRAKE = 2.5            # m/s^2, a rolling lead's
# (the model's stop point, a standing car): the most to let up, where the model's comes back by the braking needed / by speed
RELIEF_MAX = [0.5, 1.0]     # m/s^2; more at a red light brakes hard at the end where the stop point comes nearer late
HARD_BP = ([0.8, 1.1], [1.1, 1.5])  # m/s^2
V_BP = ([2.0, 4.0], [0.3, 1.0])     # m/s
STANDS_V = [0.5, 1.5]       # m/s, the lead stands .. rolls
AT_LEAD_FRAMES = 10         # the model's stop point is at the lead
AT_LEAD_MAX = 2.0           # m before it, the reference's boundary
HOLD_BP = [6.0, 12.0]       # m before it, once it was there: still all for the car .. a stop of its own; not cut at one
                            # distance, the brake would jump
DELAY = 0.25                # s, until the brake follows


class ModelStop:
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.point = None  # m ahead, the smoothed stop point
    self.need = 0.0
    self.relief = 0.0
    self.at_lead_frames = 0
    self.lead_d = None

  def update_point(self, v_ego, point):
    if self.point is None:
      self.point = point
      return
    self.point -= v_ego * self.dt
    tau = POINT_TAU_NEAR if point < self.point else POINT_TAU_FAR
    self.point += (point - self.point) * self.dt / (tau + self.dt)

  def update_at_lead(self, lead, x_end):
    """how much the model stops for this car (0..1): its plan ended there, and has not come much nearer since"""
    ok = lead is not None and lead.status and lead.radar
    if ok and self.lead_d is not None and abs(lead.dRel - self.lead_d) > 4.0:
      self.at_lead_frames = 0  # another car
    self.lead_d = lead.dRel if ok else None
    before = lead.dRel - x_end if ok else np.inf
    held = self.at_lead_frames >= AT_LEAD_FRAMES
    if before < AT_LEAD_MAX:
      self.at_lead_frames = min(self.at_lead_frames + 1, AT_LEAD_FRAMES)
    elif not (held and before < HOLD_BP[1]):
      self.at_lead_frames = 0
    return float(np.interp(before, HOLD_BP, [1.0, 0.0])) if self.at_lead_frames >= AT_LEAD_FRAMES else 0.0

  def relief_to(self, i, v_ego, a_model, left):
    need = v_ego ** 2 / (2 * max(left, 0.1))
    self.need = need
    brake = float(np.interp(need, NEED_BP, EARLY_BRAKE)) if need < NEED_BP[1] else need
    if i == 1:
      brake += (need - brake) * float(np.interp(left, NEAR_BP, [1.0, 0.0]))
    weight = float(np.interp(need, HARD_BP[i], [1.0, 0.0]) * np.interp(v_ego, V_BP[i], [0.0, 1.0]))
    return float(np.clip(-brake - a_model, 0.0, RELIEF_MAX[i])) * weight

  def wanted_relief(self, v_ego, a_model, x_end, v_end, leads, stop_distance):
    lead_left = [lead.dRel + max(lead.vLead, 0.0) ** 2 / (2 * LEAD_BRAKE) - stop_distance for lead in leads if lead.status]
    # the model's stop point
    own = 0.0
    v_end = max(v_end, 0.0)
    stopping = float(np.interp(v_end, STOP_V_END, [1.0, 0.0]))
    if stopping <= 0.0:
      self.point = None
    else:
      self.update_point(v_ego, x_end + v_end ** 2 / (2 * END_DECEL))
      own = stopping * self.relief_to(0, v_ego, a_model, min([self.point * POINT_PART - MARGIN, *lead_left]))
    # behind a car that stands
    lead = leads[0] if leads else None
    at_lead = self.update_at_lead(lead, x_end)
    if at_lead > 0.0:
      stands = at_lead * float(np.interp(lead.vLead, STANDS_V, [1.0, 0.0]))
      if stands > 0.0:
        own += stands * (self.relief_to(1, v_ego, a_model, min(lead_left) - v_ego * DELAY) - own)
    return own

  def update(self, v_ego, a_model, model, leads, stop_distance):
    """the model's accel, its braking for a stop let up"""
    pos, vel = model.position.x, model.velocity.x
    wanted = self.wanted_relief(v_ego, a_model, pos[-1], vel[-1], leads, stop_distance) if len(pos) and len(vel) else 0.0
    self.relief = float(np.clip(wanted, self.relief - RELIEF_RATE_DOWN * self.dt, self.relief + RELIEF_RATE_UP * self.dt))
    self.relief = min(self.relief, max(-a_model, 0.0))  # never turns braking into gas
    return a_model + self.relief
