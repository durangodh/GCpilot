"""
Driving mode (S20DriveMode), separate from the cruise gap (cruise_gap.py): 1 ECO, 2 SAFE, 3 NORM (default), 4 FAST.
MAD's GAP held 1 s steps it 1 -> 2 -> 3 -> 4 -> 1 (card, s20Mad.driveModeSet, an alert names the new one); the settings
app sets it too. The gap keeps choosing the following distance, the mode shapes openpilot longitudinal around it:
  ECO   acceleration x0.9, following time x1.1
  SAFE  acceleration x0.8, following time x1.2, comfort brake x0.9 (plans the braking for a lead earlier and softer)
  NORM  as is
  FAST  acceleration x1.2 toward the set speed and from the model; the lead's plan (MPC) stays the limit. No signal
        stop: the model's plan to stop at a red light is left out, its other slowing (curves) stays (signal_stop.py)
Only positive accelerations are scaled. A mode change eases in (auto picks SAFE while closing in on stopped traffic,
so no step in the wanted distance or the braking): the acceleration factor at ACCEL_RATE per s, the following time
factor at FOLLOW_RAISE up / FOLLOW_RELEASE down per s, the comfort brake factor at BRAKE_RATE per s. The stock SCC
keeps its own behaviour.

Auto (S20DriveModeAuto, AutoSafe): SAFE in stopping or slow traffic, back to the chosen mode when it flows again; the
switch is silent (the screen chip shows it, with AUTO over it). Choosing a mode by hand (GAP held, the settings app)
leaves auto off until the next drive, or until the setting is turned off and on again.
"""
import math
import time

ECO, SAFE, NORM, FAST = 1, 2, 3, 4
NAMES = {ECO: "ECO", SAFE: "SAFE", NORM: "NORM", FAST: "FAST"}
DEFAULT = NORM
PARAM = "S20DriveMode"
AUTO_PARAM = "S20DriveModeAuto"
ACCEL = {ECO: 0.9, SAFE: 0.8, NORM: 1.0, FAST: 1.2}
FOLLOW = {ECO: 1.1, SAFE: 1.2, NORM: 1.0, FAST: 1.0}
BRAKE = {ECO: 1.0, SAFE: 0.9, NORM: 1.0, FAST: 1.0}
FOLLOW_RAISE = 0.1     # following time factor per s going up (NORM -> SAFE: 2 s)
FOLLOW_RELEASE = 0.05  # following time factor per s coming down (SAFE -> NORM: 4 s)
ACCEL_RATE = 0.4       # acceleration factor per s (SAFE -> NORM: 0.5 s)
BRAKE_RATE = 0.05      # comfort brake factor per s (NORM -> SAFE: 2 s)


def clip_mode(mode) -> int:
  try:
    mode = int(mode)
  except (TypeError, ValueError):
    return DEFAULT
  return mode if ECO <= mode <= FAST else DEFAULT


def next_mode(mode) -> int:
  mode = clip_mode(mode)
  return mode + 1 if mode < FAST else ECO


def read_mode() -> int:
  from s20.navi import params_extra
  try:
    return clip_mode(params_extra.get_int(PARAM))
  except Exception:
    return DEFAULT


def save_mode(mode: int) -> None:
  from s20.navi import params_extra
  try:
    params_extra.put_int(PARAM, clip_mode(mode))
  except Exception:
    pass


def read_auto() -> bool:
  from s20.navi import params_extra
  try:
    return bool(params_extra.get_int(AUTO_PARAM))
  except Exception:
    return False


def _toward(x: float, target: float, up: float, down: float) -> float:
  return min(target, x + up) if target >= x else max(target, x - down)


class DriveMode:
  """the planner's side: the mode from card (s20Mad.driveMode) or, without it, S20DriveMode read once a second"""

  def __init__(self, get_int=None):
    if get_int is None:
      from s20.navi import params_extra
      get_int = params_extra.get_int
    self.get_int = get_int
    self.mode = DEFAULT
    self.follow = self.accel_f = self.brake_f = 1.0  # the factors in effect, eased toward the mode's
    self.last = -1e9

  def update(self, card_mode: int, dt: float, now: float | None = None) -> int:
    if card_mode:
      self.mode = clip_mode(card_mode)
    else:
      now = time.monotonic() if now is None else now
      if now - self.last > 1.0:
        self.last = now
        try:
          self.mode = clip_mode(self.get_int(PARAM))
        except Exception:
          pass
    self.follow = _toward(self.follow, FOLLOW[self.mode], FOLLOW_RAISE * dt, FOLLOW_RELEASE * dt)
    self.accel_f = _toward(self.accel_f, ACCEL[self.mode], ACCEL_RATE * dt, ACCEL_RATE * dt)
    self.brake_f = _toward(self.brake_f, BRAKE[self.mode], BRAKE_RATE * dt, BRAKE_RATE * dt)
    return self.mode

  def t_follow(self, t_follow: float) -> float:
    return t_follow * self.follow

  def comfort_brake(self, brake: float) -> float:
    return brake * self.brake_f

  def accel(self, a: float, lead_plan: bool = False) -> float:
    """a positive acceleration x the mode's factor; FAST leaves the lead's plan (lead_plan) as it is"""
    f = self.accel_f
    if a <= 0. or (lead_plan and f > 1.):
      return a
    return a * f


class AutoSafe:
  """Auto: SAFE for traffic that stops or crawls, the chosen mode when it flows again (card, 100 Hz).
  Enter: a stopped lead (< STOP_LEAD_V) within NEAR_M for STOP_S, or following a lead within NEAR_M below SLOW_KPH
  for SLOW_S. Leave: the lead pulls away (aLeadK > LEAD_ACCEL for LEAD_ACCEL_S), the traffic flows (ego and lead at
  FLOW_KPH or more for FLOW_S), or no lead at CLEAR_KPH or more for CLEAR_S. A new lead restarts the leaving timers."""
  NEAR_M = 40.
  STOP_LEAD_V = 1.0       # m/s
  STOP_S = 0.3
  SLOW_KPH, SLOW_S = 30., 8.0
  LEAD_ACCEL, LEAD_ACCEL_S = 1.0, 0.5
  FLOW_KPH, FLOW_S = 40., 3.0
  CLEAR_KPH, CLEAR_S = 15., 4.0

  def __init__(self):
    self.reset()

  def reset(self):
    self.safe = False
    self.stop_t = self.slow_t = self.accel_t = self.flow_t = self.clear_t = 0.
    self.track = None

  def update(self, v_ego: float, lead, dt: float) -> bool:
    """lead: (dRel, vLead, aLeadK, radarTrackId) of radarState's lead, None without one -> SAFE now"""
    if lead is not None and not all(math.isfinite(float(x)) for x in lead[:3]):
      lead = None
    if not math.isfinite(v_ego):
      return self.safe
    kph = max(0., v_ego) * 3.6
    if lead is None:
      self.stop_t = self.slow_t = self.accel_t = self.flow_t = 0.
      self.track = None
      self.clear_t = self.clear_t + dt if kph >= self.CLEAR_KPH else 0.
      if self.safe and self.clear_t >= self.CLEAR_S:
        self.safe = False
      return self.safe
    d_rel, v_lead, a_lead, track = float(lead[0]), float(lead[1]), float(lead[2]), lead[3]
    self.clear_t = 0.
    if track != self.track:
      self.accel_t = self.flow_t = 0.
      self.track = track
    near = 0. < d_rel < self.NEAR_M
    if not self.safe:
      self.stop_t = self.stop_t + dt if near and v_lead < self.STOP_LEAD_V else 0.
      self.slow_t = self.slow_t + dt if near and kph < self.SLOW_KPH else 0.
      if self.stop_t >= self.STOP_S or self.slow_t >= self.SLOW_S:
        self.safe = True
        self.accel_t = self.flow_t = 0.
      return self.safe
    self.stop_t = self.slow_t = 0.
    self.accel_t = self.accel_t + dt if a_lead > self.LEAD_ACCEL and v_lead >= self.STOP_LEAD_V else 0.
    self.flow_t = self.flow_t + dt if kph >= self.FLOW_KPH and v_lead * 3.6 >= self.FLOW_KPH else 0.
    if self.accel_t >= self.LEAD_ACCEL_S or self.flow_t >= self.FLOW_S:
      self.safe = False
      self.accel_t = self.flow_t = 0.
    return self.safe
