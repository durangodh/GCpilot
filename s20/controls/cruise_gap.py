"""
g_blinker's cruise gap (MAD with openpilot longitudinal): the GAP button cycles 1 -> 2 -> 3 -> 4 -> 1 (select_software_gap),
kept in PrevCruiseGap (default 4), shown on the cluster (SCC11 TauGapSet) as 1..4 bars. The following time per gap is
g_blinker's TFollowGap1..4 default (1.1 / 1.2 / 1.4 / 1.6 s), stretched from x1 at 40 km/h to x1.2 at 100 km/h
(TFollowSpeedRatio 120), and like apilot's update_gap_tf it is not lowered while slowing down (a gap change applies at
once); a lower value is eased in at 0.3 s per second, a higher one applies at once (release_t_follow).
"""
import numpy as np

GAP_T_FOLLOW = (1.1, 1.2, 1.4, 1.6)   # TFollowGap1..4 defaults (s)
SPEED_RATIO = 1.2                     # TFollowSpeedRatio
RATIO_BP_KPH = (0., 40., 100.)
T_FOLLOW_MIN = 0.6
RELEASE_RATE = 0.3                    # T_FOLLOW_RELEASE_RATE, s per s
DEFAULT_GAP = 4
PARAM = "PrevCruiseGap"


def clip_gap(gap) -> int:
  try:
    gap = int(gap)
  except (TypeError, ValueError):
    return DEFAULT_GAP
  return gap if 1 <= gap <= 4 else DEFAULT_GAP


def next_gap(gap) -> int:
  gap = clip_gap(gap)
  return gap + 1 if gap < 4 else 1


def read_gap() -> int:
  from s20.navi import params_extra
  try:
    return clip_gap(params_extra.get_int(PARAM))
  except Exception:
    return DEFAULT_GAP


def save_gap(gap: int) -> None:
  from s20.navi import params_extra
  try:
    params_extra.put_int(PARAM, clip_gap(gap))
  except Exception:
    pass


def gap_personality(gap: int) -> int:
  """the driving personality linked to a gap: 1 aggressive (FAST), 2-3 standard (NORM), 4 relaxed (SAFE)
  (log.LongitudinalPersonality: aggressive 0, standard 1, relaxed 2)"""
  return {1: 0, 2: 1, 3: 1, 4: 2}[clip_gap(gap)]


def gap_target(gap: int, v_ego: float) -> float:
  tf = GAP_T_FOLLOW[clip_gap(gap) - 1]
  return max(T_FOLLOW_MIN, float(np.interp(v_ego * 3.6, RATIO_BP_KPH, (tf, tf, tf * SPEED_RATIO))))


class GapTFollow:
  """the following time the planner uses for a gap (g_blinker LongitudinalMpc.update_gap_tf)"""
  def __init__(self):
    self.t_follow = None
    self.gap_prev = None
    self.v_prev = 0.

  def update(self, gap: int, v_ego: float, dt: float) -> float:
    gap = clip_gap(gap)
    if self.t_follow is None or v_ego >= self.v_prev or gap != self.gap_prev:
      target = gap_target(gap, v_ego)
      if self.t_follow is not None and target < self.t_follow:
        target = max(target, self.t_follow - RELEASE_RATE * dt)
      self.t_follow = target
    self.gap_prev = gap
    self.v_prev = v_ego
    return self.t_follow
