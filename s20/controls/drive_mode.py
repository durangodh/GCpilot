"""
Driving mode (S20DriveMode), separate from the cruise gap (cruise_gap.py): 1 ECO, 2 SAFE, 3 NORM (default), 4 FAST.
MAD's GAP held 1 s steps it 1 -> 2 -> 3 -> 4 -> 1 (card, s20Mad.driveMode, an alert names the new one); the settings
app sets it too. The gap keeps choosing the following distance, the mode shapes openpilot longitudinal around it:
  ECO   acceleration x0.9, following time x1.1
  SAFE  acceleration x0.8, following time x1.2, comfort brake x0.9 (plans the braking for a lead earlier and softer)
  NORM  as is
  FAST  acceleration x1.2 toward the set speed and from the model; the lead's plan (MPC) stays the limit
Only positive accelerations are scaled. A longer following time applies at once, a shorter one eases in
(FOLLOW_RELEASE per s). The stock SCC keeps its own behaviour.
"""
import time

ECO, SAFE, NORM, FAST = 1, 2, 3, 4
NAMES = {ECO: "ECO", SAFE: "SAFE", NORM: "NORM", FAST: "FAST"}
DEFAULT = NORM
PARAM = "S20DriveMode"
ACCEL = {ECO: 0.9, SAFE: 0.8, NORM: 1.0, FAST: 1.2}
FOLLOW = {ECO: 1.1, SAFE: 1.2, NORM: 1.0, FAST: 1.0}
BRAKE = {ECO: 1.0, SAFE: 0.9, NORM: 1.0, FAST: 1.0}
FOLLOW_RELEASE = 0.05  # following time factor per s while it comes down (SAFE -> NORM: 4 s)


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


class DriveMode:
  """the planner's side: the mode from card (s20Mad.driveMode) or, without it, S20DriveMode read once a second"""

  def __init__(self, get_int=None):
    if get_int is None:
      from s20.navi import params_extra
      get_int = params_extra.get_int
    self.get_int = get_int
    self.mode = DEFAULT
    self.follow = 1.0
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
    target = FOLLOW[self.mode]
    self.follow = target if target >= self.follow else max(target, self.follow - FOLLOW_RELEASE * dt)
    return self.mode

  def t_follow(self, t_follow: float) -> float:
    return t_follow * self.follow

  def comfort_brake(self, brake: float) -> float:
    return brake * BRAKE[self.mode]

  def accel(self, a: float, lead_plan: bool = False) -> float:
    """a positive acceleration x the mode's factor; FAST leaves the lead's plan (lead_plan) as it is"""
    f = ACCEL[self.mode]
    if a <= 0. or (lead_plan and f > 1.):
      return a
    return a * f
