"""Signal stop / go (S20SignalStopGo, openpilot longitudinal only).

comma's planner lets the driving model decide the speed (0.11.3 "Autospeed": it stops at red lights and goes at green
lights). With the setting on (default) that stays and the driving screen says what it is doing, without a sound:
  "신호 정지"  while the model brings the car to a stop with no lead to stop behind (a red light ahead), and while it
              then waits;
  "신호 출발"  for 2 s when it starts again from such a stop (the light turned green).
With the setting off, or in the FAST driving mode (drive_mode.py), the planner leaves the model's own speed out only
while the model's plan is such a stop (SignalSkip, longitudinal_planner.py), and for OFF_S after: it does not stop at
red lights, while the model's other slowing (curves, merging traffic) stays. Standing still, the model keeps deciding
(it never starts into a red light, e.g. after the lead drove off on amber).

A signal stop: the model's plan ends within STOP_X_MAX m (20 m at a standstill), slow, at least LEAD_GAP m short of a
lead, roughly straight ahead, and the model's own speed is what the planner follows (longitudinalPlanSource e2e).
"""
import math

import numpy as np

STOP_X_MAX_BP = ([60., 80.], [120., 150.])  # km/h -> m: the plan's end must be this close
STOP_V_END = 3.0           # m/s: the plan ends slower than this (or under STOP_V_RATIO of the start)
STOP_V_RATIO = 0.7
STOP_Y_MAX = 5.0           # m: the plan ends roughly straight ahead (not a turn)
STOP_SPEED_MAX = 80. / 3.6
STANDSTILL_V = 0.5         # m/s
STANDSTILL_X = 20.0        # m: at a standstill the plan stays within this while it waits
LEAD_GAP = 3.0             # m: the stop is this far short of the lead (not a stop behind the lead)
GO_V_END = 5.0             # m/s: the plan ends faster than this, or GO_V_GAIN over its start: go
GO_V_GAIN = 2.0
ON_S, OFF_S, GO_CONFIRM_S, GO_SHOW_S = 0.3, 1.0, 0.2, 2.0


def plan_stops(x_end, v_end, y_end, v0, v_ego, lead_x):
  """Does the model's plan stop short of the lead (a signal)?"""
  if not all(math.isfinite(float(v)) for v in (x_end, v_end, y_end, v0, v_ego)):
    return False
  if v_ego < STANDSTILL_V:
    return x_end < min(STANDSTILL_X, lead_x - LEAD_GAP) and v_end < STOP_V_END
  if v_ego >= STOP_SPEED_MAX:
    return False
  x_max = float(np.interp(v0 * 3.6, *STOP_X_MAX_BP))
  return (x_end < min(x_max, lead_x - LEAD_GAP) and (v_end < STOP_V_END or v_end < v0 * STOP_V_RATIO) and
          abs(y_end) < STOP_Y_MAX)


def plan_goes(v_end, v0):
  return math.isfinite(float(v_end)) and (v_end > GO_V_END or v_end > v0 + GO_V_GAIN)


class SignalStopGo:
  """-> "stop" / "go" / None for the driving screen, every selfdrived cycle."""
  def __init__(self, dt):
    self.dt = dt
    self.reset()

  def reset(self):
    self.on_t = self.off_t = self.go_t = 0.0
    self.stopping = False   # "신호 정지" shown
    self.waiting = False    # stopped at it
    self.show_go = 0.0

  def update(self, active, e2e_source, x_end, v_end, y_end, v0, v_ego, lead_x, gas):
    """active: openpilot long controls the speed now and the setting is on. e2e_source: the planner follows the model.
    lead_x: the lead's distance (inf without one)."""
    if not active:
      self.reset()
      return None
    stops = plan_stops(x_end, v_end, y_end, v0, v_ego, lead_x)
    standstill = v_ego < STANDSTILL_V
    if self.show_go > 0.0:
      self.show_go = max(0.0, self.show_go - self.dt)
    if not self.stopping:
      self.on_t = self.on_t + self.dt if stops and e2e_source and not gas else 0.0
      if self.on_t >= ON_S:
        self.stopping, self.off_t, self.go_t, self.show_go = True, 0.0, 0.0, 0.0
    else:
      self.waiting = self.waiting or standstill
      self.go_t = self.go_t + self.dt if (plan_goes(v_end, v0) and not stops) else 0.0
      if self.waiting and self.go_t >= GO_CONFIRM_S:
        self.reset()
        self.show_go = GO_SHOW_S
        return "go"
      if gas:   # the driver drives on
        self.reset()
        return None
      self.off_t = 0.0 if stops else self.off_t + self.dt
      if self.off_t >= OFF_S and not (self.waiting and standstill):
        self.reset()
        return None
      return "stop"
    return "go" if self.show_go > 0.0 else None


class SignalSkip:
  """planner side, signal stop off: True while the model's plan stops short of the lead (a red light), and for OFF_S
  after it no longer does; then the planner leaves the model's speed out (its curve slowing, CurveSpeed, stays)."""
  def __init__(self, dt):
    self.dt = dt
    self.skip = False
    self.off_t = 0.0

  def reset(self):
    self.skip, self.off_t = False, 0.0

  def update(self, x_end, v_end, y_end, v0, v_ego, lead_x) -> bool:
    if v_ego < STANDSTILL_V:  # standing: the model decides when to go
      self.reset()
      return False
    if plan_stops(x_end, v_end, y_end, v0, v_ego, lead_x):
      self.skip, self.off_t = True, 0.0
    elif self.skip:
      self.off_t += self.dt
      if self.off_t >= OFF_S:
        self.reset()
    return self.skip
