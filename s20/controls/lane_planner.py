"""
Lane line mode (S20LaneLines, off by default): openpilot's lateral MPC (lateral_mpc_lib, from before the model gave
the curvature itself) follows the centre between the lane lines the model sees, blended with the model's own path by
how sure the lines are; controlsd then steers by the MPC's plan instead of the model's desired curvature.

  LanePath     the lane centre: both lines' probabilities, cut when a line is unsure (std > 0.15..0.3 m) or the lane
               looks too wide (4..5 m, a merge or an exit), a learned lane width (30 readings of both lines, 2.5..4 m)
               for a single line; faded out during a lane change (the model's laneChangeState) like the desire
               helper's lane line probability; LatOffsetCm shifts the path to the side modeld's curvature bias moves the
               car to (that bias is not used here). The model's frame: x forward, y right; curvature + = right
  LanePlanner  plannerd: the MPC on that path at 20 Hz while the setting is on, s20LanePlan for controlsd
  lag_adjusted_curvature  controlsd: the curvature the plan wants after the steering delay

Without lines (laneProb 0) the MPC follows the model's path. Steering, alerts and the curvature limits after it are
controlsd's as without it (and S20PathFactor, NooRouteSteer on top).
"""
import os
import time

import numpy as np

from openpilot.cereal import log
from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.drive_helpers import (CONTROL_N, MAX_CURVATURE, MAX_LATERAL_ACCEL_NO_ROLL,
                                                            MAX_LATERAL_JERK, MIN_SPEED, clamp)
from openpilot.selfdrive.modeld.constants import ModelConstants

LaneChangeState = log.LaneChangeState
TRAJECTORY_SIZE = 33

PATH_COST = 1.0
LATERAL_MOTION_COST = 0.11
LATERAL_ACCEL_COST = 0.0
LATERAL_JERK_COST = 0.04
STEERING_RATE_COST = 700.0

LANE_WIDTH_DEFAULT = 3.7
LANE_WIDTH_RANGE = (2.5, 4.0)
LANE_WIDTH_READINGS = 30
LANE_WIDTH_EVERY = 20       # frames between readings while both lines are sure
WIDE_LANE = ([4.0, 5.0], [1.0, 0.0])
LINE_STD = ([.15, .3], [1.0, 0.0])


class LanePath:
  def __init__(self):
    self.ll_t = np.zeros((TRAJECTORY_SIZE,))
    self.ll_x = np.zeros((TRAJECTORY_SIZE,))
    self.lll_y = np.zeros((TRAJECTORY_SIZE,))
    self.rll_y = np.zeros((TRAJECTORY_SIZE,))
    self.lll_prob = 0.
    self.rll_prob = 0.
    self.lll_std = 0.
    self.rll_std = 0.
    self.d_prob = 0.
    self.lane_width = LANE_WIDTH_DEFAULT
    self.readings: list[float] = []
    self.frame = 0
    self.lane_change_ll_prob = 1.0

  def parse_model(self, md):
    lines = md.laneLines
    if len(lines) == 4 and len(lines[0].t) == TRAJECTORY_SIZE:
      self.ll_t = (np.array(lines[1].t) + np.array(lines[2].t)) / 2
      self.ll_x = np.array(lines[1].x)  # left and right lines share x
      self.lll_y = np.array(lines[1].y)
      self.rll_y = np.array(lines[2].y)
      self.lll_prob = md.laneLineProbs[1]
      self.rll_prob = md.laneLineProbs[2]
      self.lll_std = md.laneLineStds[1]
      self.rll_std = md.laneLineStds[2]
    # the desire helper's lane line probability: out while changing lanes, back in after
    state = md.meta.laneChangeState
    if state == LaneChangeState.laneChangeStarting:
      self.lane_change_ll_prob = max(self.lane_change_ll_prob - 2 * DT_MDL, 0.0)
    elif state == LaneChangeState.laneChangeFinishing:
      self.lane_change_ll_prob = min(self.lane_change_ll_prob + DT_MDL, 1.0)
    else:
      self.lane_change_ll_prob = 1.0
    if state in (LaneChangeState.laneChangeStarting, LaneChangeState.laneChangeFinishing):
      self.lll_prob *= self.lane_change_ll_prob
      self.rll_prob *= self.lane_change_ll_prob

  def get_d_path(self, v_ego, path_t, path_xyz, offset_m=0.0):
    """path_xyz with its y moved toward the lane centre (by d_prob), plus offset_m (y + = right, as modeld's
    LatOffsetCm curvature bias: + curvature = toward + y)"""
    l_prob, r_prob = self.lll_prob, self.rll_prob
    width_pts = self.rll_y - self.lll_y
    mod = min(float(np.interp(np.interp(t * (v_ego + 7), self.ll_x, width_pts), *WIDE_LANE)) for t in (0.0, 1.5, 3.0))
    l_prob *= mod * float(np.interp(self.lll_std, *LINE_STD))
    r_prob *= mod * float(np.interp(self.rll_std, *LINE_STD))

    if l_prob > 0.5 and r_prob > 0.5:
      self.frame += 1
      if self.frame > LANE_WIDTH_EVERY:
        self.frame = 0
        self.readings.append(float(np.clip(abs(self.rll_y[0] - self.lll_y[0]), *LANE_WIDTH_RANGE)))
        if len(self.readings) > LANE_WIDTH_READINGS:
          self.readings.pop(0)
        self.lane_width = float(np.mean(self.readings))

    if abs(self.rll_y[0] - self.lll_y[0]) > self.lane_width:  # wider than usual: lean on the left line
      r_prob = r_prob / float(np.interp(l_prob, [0, 1], [1, 3]))

    half = min(LANE_WIDTH_RANGE[1], self.lane_width) / 2.0
    path_from_left_lane = self.lll_y + half
    path_from_right_lane = self.rll_y - half

    self.d_prob = l_prob + r_prob - l_prob * r_prob
    if self.d_prob > 0.65:
      self.d_prob = min(self.d_prob * 1.3, 1.0)

    path_xyz = np.array(path_xyz, dtype=np.float64)
    lane_path_y = (l_prob * path_from_left_lane + r_prob * path_from_right_lane) / (l_prob + r_prob + 0.0001)
    safe_idxs = np.isfinite(self.ll_t)
    if safe_idxs[0]:
      lane_path_y_interp = np.interp(path_t, self.ll_t[safe_idxs], lane_path_y[safe_idxs])
      path_xyz[:, 1] = self.d_prob * lane_path_y_interp + (1.0 - self.d_prob) * path_xyz[:, 1]
    path_xyz[:, 1] += offset_m
    return path_xyz


def lag_adjusted_curvature(v_ego, psis, curvatures, distances, roll, delay):
  """the plan's curvature after the steering delay (psi over the distance travelled), limited like clip_curvature
  around the plan's current curvature; -> (curvature, limited)"""
  if len(psis) != CONTROL_N or len(curvatures) != CONTROL_N or len(distances) != CONTROL_N:
    psis = curvatures = distances = [0.0] * CONTROL_N
  v_ego = max(MIN_SPEED, v_ego)
  t = ModelConstants.T_IDXS[:CONTROL_N]
  # the MPC can plan to turn the wheel and back before the delay is over, so some corrections would never be sent:
  # a linearization over psi instead
  current = curvatures[0]
  delay = max(delay, t[1])  # no delay known (yet): psi / distance at 0 is 0 / 0
  psi = float(np.interp(delay, t, psis))
  distance = max(float(np.interp(delay, t, distances)), 0.001)
  desired = 2 * psi / distance - current

  max_curvature_rate = MAX_LATERAL_JERK / v_ego ** 2
  new = float(np.clip(desired, current - max_curvature_rate * DT_MDL, current + max_curvature_rate * DT_MDL))
  roll_compensation = roll * ACCELERATION_DUE_TO_GRAVITY
  new, limited_accel = clamp(new, (-MAX_LATERAL_ACCEL_NO_ROLL + roll_compensation) / v_ego ** 2,
                             (MAX_LATERAL_ACCEL_NO_ROLL + roll_compensation) / v_ego ** 2)
  new, limited_max = clamp(new, -MAX_CURVATURE, MAX_CURVATURE)
  return float(new), limited_accel or limited_max


class Settings:
  """S20LaneLines and LatOffsetCm (plain param files), read at most once a second"""
  def __init__(self, enabled: bool | None = None):
    self.enabled = os.getenv("S20") is not None if enabled is None else enabled
    self.lane_lines = False
    self.offset_cm = 0
    self.next_read = 0.0

  def update(self):
    now = time.monotonic()
    if self.enabled and now >= self.next_read:
      self.next_read = now + 1.0
      try:
        from s20.navi import params_extra
        self.lane_lines = params_extra.get_int("S20LaneLines") > 0
        self.offset_cm = params_extra.get_int("LatOffsetCm")
      except Exception:
        pass
    return self


class LanePlanner:
  def __init__(self, CP, settings: Settings | None = None):
    from openpilot.selfdrive.controls.lib.lateral_mpc_lib.lat_mpc import LateralMpc, N
    self.N = N
    self.settings = settings or Settings()
    self.LP = LanePath()
    self.factor1 = CP.wheelbase - CP.centerToFront
    self.factor2 = CP.centerToFront / (CP.wheelbase * CP.tireStiffnessRearPerMass)
    self.solution_invalid_cnt = 0
    self.x_sol = np.zeros((N + 1, 4))
    self.path_xyz = np.zeros((TRAJECTORY_SIZE, 3))
    self.plan_yaw = np.zeros((TRAJECTORY_SIZE,))
    self.plan_yaw_rate = np.zeros((TRAJECTORY_SIZE,))
    self.t_idxs = np.array(ModelConstants.T_IDXS)
    self.y_pts = np.zeros((N + 1,))
    self.v_plan = np.full((TRAJECTORY_SIZE,), MIN_SPEED)
    self.v_ego = MIN_SPEED
    self.active = False
    self.last_warning_t = 0.0
    self.lat_mpc = LateralMpc()
    self.lat_mpc.set_weights(PATH_COST, LATERAL_MOTION_COST, LATERAL_ACCEL_COST, LATERAL_JERK_COST, STEERING_RATE_COST)
    self.reset_mpc()

  def reset_mpc(self, x0=None):
    self.x0 = np.zeros(4) if x0 is None else x0
    self.lat_mpc.reset(x0=self.x0)

  def update(self, sm):
    s = self.settings.update()
    measured_curvature = sm['controlsState'].curvature
    if not s.lane_lines:
      self.active = False
      return
    md = sm['modelV2']
    self.LP.parse_model(md)
    if len(md.position.x) == TRAJECTORY_SIZE and len(md.orientation.x) == TRAJECTORY_SIZE:
      self.path_xyz = np.column_stack([md.position.x, md.position.y, md.position.z])
      self.t_idxs = np.array(md.position.t)
      self.plan_yaw = np.array(md.orientation.z)
      self.plan_yaw_rate = np.array(md.orientationRate.z)
      speed = np.linalg.norm(np.column_stack([md.velocity.x, md.velocity.y, md.velocity.z]), axis=1)
      self.v_plan = np.clip(speed, MIN_SPEED, np.inf)
      self.v_ego = float(self.v_plan[0])
    if not self.active:  # just on: start from the wheel
      self.reset_mpc(np.array([0., 0., 0., measured_curvature * self.v_ego]))
      self.active = True

    d_path_xyz = self.LP.get_d_path(self.v_ego, self.t_idxs, self.path_xyz, s.offset_cm / 100.0)
    N = self.N
    self.y_pts = d_path_xyz[:N + 1, 1]
    lateral_factor = np.clip(self.factor1 - self.factor2 * self.v_plan ** 2, 0.0, np.inf)
    p = np.column_stack([self.v_plan, lateral_factor])
    self.lat_mpc.run(self.x0, p, self.y_pts, self.plan_yaw[:N + 1], self.plan_yaw_rate[:N + 1])
    # the next start: the plan's yaw rate one model step on, so x0[3] is what lat control should follow
    self.x0[3] = float(np.interp(DT_MDL, self.t_idxs[:N + 1], self.lat_mpc.x_sol[:, 3]))

    mpc_nans = bool(np.isnan(self.lat_mpc.x_sol[:, 3]).any())
    if mpc_nans or self.lat_mpc.solution_status != 0:
      self.reset_mpc()
      self.x0[3] = measured_curvature * self.v_ego
      t = time.monotonic()
      if t > self.last_warning_t + 5.0:
        self.last_warning_t = t
        from openpilot.common.swaglog import cloudlog
        cloudlog.warning(f"lane planner: lateral mpc reset (nan {mpc_nans}, status {self.lat_mpc.solution_status})")
    self.solution_invalid_cnt = self.solution_invalid_cnt + 1 if (self.lat_mpc.cost > 1e6 or mpc_nans) else 0
    self.x_sol = self.lat_mpc.x_sol

  def publish(self, sm, pm):
    import openpilot.cereal.messaging as messaging
    msg = messaging.new_message('s20LanePlan')
    msg.valid = sm.all_checks(['carState', 'controlsState', 'modelV2'])
    plan = msg.s20LanePlan
    plan.useLaneLines = self.active
    if self.active:
      plan.laneProb = float(self.LP.d_prob)
      plan.laneWidth = float(self.LP.lane_width)
      plan.dPathPoints = self.y_pts.tolist()
      plan.psis = self.x_sol[0:CONTROL_N, 2].tolist()
      plan.distances = self.x_sol[0:CONTROL_N, 0].tolist()
      plan.curvatures = (self.x_sol[0:CONTROL_N, 3] / self.v_plan[0:CONTROL_N]).tolist()
      plan.mpcSolutionValid = self.solution_invalid_cnt < 2
      plan.solverExecutionTime = float(self.lat_mpc.solve_time)
    pm.send('s20LanePlan', msg)
