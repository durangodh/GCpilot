"""s20: openpilot longitudinal (alpha) on the Genesis DH: tuning and the behaviour around stops.

- ClusterRatio: the DH's speedometer reads a few % above the real speed. The stock SCC holds the speed the cluster shows
  as the set speed, so the cruise speed is scaled by real / cluster speed (learnt while cruising steadily).
- obstacle_shift: S20StopDistance / S20ComfortBrake move the MPC's obstacles: its cost is built (acados, generated code)
  with master's 6 m stop distance and 2.5 m/s^2 comfort brake, so a different stop distance or ego braking term is a
  shift of the obstacle positions, and the leads' stopping distance uses the new brake directly.
- hold_stop: standing behind a stopped lead, stay stopped until it pulls away; crawling up to a stopped lead within 3 m,
  stop.
- BrakeComp: when the car brakes less than asked (the request from one actuator delay ago against the measured
  deceleration), up to 0.5 m/s^2 more is asked; it fades out when not braking.
- StartBoost: from standstill 1.0 m/s^2 is asked until the car moves (at most 1.5 s), so it doesn't creep off.
"""
import time

import numpy as np

STOP_DISTANCE_MASTER = 6.0
COMFORT_BRAKE_MASTER = 2.5


class ClusterRatio:
  """real speed / cluster speed, low-passed; only learnt between 30 and 150 km/h with little acceleration"""
  TAU = 10.0
  LO, HI = 0.90, 1.0

  def __init__(self, dt: float):
    self.dt = dt
    self.ratio = 1.0
    self.k = 1. - np.exp(-dt / self.TAU)

  def update(self, v_ego: float, v_cluster: float, a_ego: float) -> float:
    if 8.3 < v_ego < 42. and v_cluster > 1. and abs(a_ego) < 0.3:
      r = float(np.clip(v_ego / v_cluster, self.LO, self.HI))
      self.ratio += self.k * (r - self.ratio)
    return self.ratio


class Tuning:
  """S20StopDistance (0.1 m) / S20ComfortBrake (0.01 m/s^2), read once a second"""

  def __init__(self, get_int=None):
    if get_int is None:
      from s20.navi import params_extra
      get_int = params_extra.get_int
    self.get_int = get_int
    self.stop_distance, self.comfort_brake = STOP_DISTANCE_MASTER, COMFORT_BRAKE_MASTER
    self.last = 0.

  def update(self, now: float | None = None) -> tuple[float, float]:
    now = time.monotonic() if now is None else now
    if now - self.last > 1.0:
      self.last = now
      try:
        self.stop_distance = self.get_int("S20StopDistance") / 10.
        self.comfort_brake = self.get_int("S20ComfortBrake") / 100.
      except Exception:
        pass
    return self.stop_distance, self.comfort_brake


def obstacle_shift(v_ego_traj: np.ndarray, stop_distance: float, comfort_brake: float) -> np.ndarray:
  """m to add to the MPC's obstacle positions (per node) so its built-in desired distance (master's stop distance and
  comfort brake) becomes the one with these. v_ego_traj: the last solution's speeds."""
  v2 = np.asarray(v_ego_traj, dtype=float) ** 2
  return (STOP_DISTANCE_MASTER - stop_distance) + v2 / (2 * COMFORT_BRAKE_MASTER) - v2 / (2 * comfort_brake)


def hold_stop(v_ego: float, lead) -> bool:
  """lead: radarState.leadOne. True: stay / come to a stop"""
  if lead is None or not lead.present:
    return False
  if v_ego < 0.3 and lead.dRel < 10. and (lead.vLeadK < 0.5 or lead.dRel < 4.):
    return True  # standing behind it: wait until it pulls away
  return v_ego < 1.0 and lead.dRel < 3. and lead.vLeadK < 0.5  # crawling up to it


class BrakeComp:
  KI = 0.5        # (m/s^2 per s) per m/s^2 short
  MAX = 0.5       # m/s^2 extra braking at most
  DECAY_TAU = 1.0

  def __init__(self, dt: float, delay: float):
    self.dt = dt
    self.hist = [0.] * max(1, int(round(delay / dt)))
    self.comp = 0.

  def reset(self):
    self.hist = [0.] * len(self.hist)
    self.comp = 0.

  def update(self, a_request: float, a_ego: float, v_ego: float, active: bool) -> float:
    """-> extra accel (<= 0) to add to the request"""
    delayed = self.hist[0]
    self.hist = self.hist[1:] + [a_request]
    if active and v_ego > 2. and delayed < -0.5 and a_request < -0.3:
      short = a_ego - delayed  # > 0: braking less than asked
      self.comp = float(np.clip(self.comp - self.KI * short * self.dt, -self.MAX, 0.))
    else:
      self.comp *= float(np.exp(-self.dt / self.DECAY_TAU))
    return self.comp


class StartBoost:
  ACCEL = 1.0
  MOVING = 0.5    # m/s
  MAX_TIME = 1.5  # s

  def __init__(self, dt: float):
    self.dt = dt
    self.t = None  # time since the start began

  def update(self, stopped_before: bool, pid_active: bool, v_ego: float, a_target: float, output: float) -> float:
    if stopped_before and pid_active and v_ego < self.MOVING and a_target > 0.1:
      self.t = 0.
    if self.t is None:
      return output
    if not pid_active or v_ego >= self.MOVING or self.t > self.MAX_TIME or a_target <= 0.1:
      self.t = None
      return output
    self.t += self.dt
    return max(output, self.ACCEL)
