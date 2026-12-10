import math
import numpy as np
from collections import deque

from cereal import log
from opendbc.car.lateral import get_friction
from openpilot.common.constants import ACCELERATION_DUE_TO_GRAVITY
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.controls.lib.latcontrol import LatControl
from openpilot.common.pid import PIDController
from openpilot.selfdrive.controls.ntune import nTune

# At higher speeds (25+mph) we can assume:
# Lateral acceleration achieved by a specific car correlates to
# torque applied to the steering rack. It does not correlate to
# wheel slip, or to speed.

# This controller applies torque to achieve desired lateral
# accelerations. To compensate for the low speed effects the
# proportional gain is increased at low speeds by the PID controller.
# Additionally, there is friction in the steering wheel that needs
# to be overcome to move it at all, this is compensated for too.

KP = 0.8
KI = 0.15

INTERP_SPEEDS = [1, 1.5, 2.0, 3.0, 5, 7.5, 10, 15, 30]
KP_INTERP = [250, 120, 65, 30, 11.5, 5.5, 3.5, 2.0, KP]

LP_FILTER_CUTOFF_HZ = 1.2
JERK_LOOKAHEAD_SECONDS = 0.19
JERK_GAIN = 0.3
FRICTION_THRESHOLD = 0.3  # npilot: kept, opendbc lowered its FRICTION_THRESHOLD to 0.2 (#2915)
LAT_ACCEL_REQUEST_BUFFER_SECONDS = 1.0
# npilot: 피드포워드는 횡가속(곡률 x 속도^2) 기준이라 저속에서는 거의 0이고(0~15 km/h에서 F/P 약 0.1) 추종을 P가 맡는다.
# P가 lat_delay만큼 늦춘 목표와 비교하면 목표에서 실제 곡률까지 지연이 고속의 두 배(0.6~0.65초 대 0.3초)가 되어
# 모델의 헤딩 되먹임이 5~7초 주기로 핑퐁한다. 저속에서는 P가 쓰는 목표의 지연을 줄인다.
# 5 m/s 이하는 지연 없음, 12 m/s 이상은 lat_delay 그대로, 그 사이는 비례.
SETPOINT_DELAY_SPEEDS = [5., 12.]
# GC pilot: g_blinker's very low speed wobble filter (v3, its latcontrol_torque.py 2026-11-24, LatLowSpeedCurvTauMs 300):
# at a stop and a start, up to 1.5 m/s (5 km/h), fading out by 2.5 m/s, the target curvature goes through a 0.3 s low
# pass while it is about straight (target and filtered under 0.02, a 50 m radius). In a turn the target goes through
# as it is (g_blinker's v2 filtered up to 14 km/h and understeered in right turns at junctions).
LOW_SPEED_FILTER_X = [1.5, 2.5]
LOW_SPEED_FILTER_CURV_MAX = 0.02
LOW_SPEED_CURV_TAU = 0.30  # s
VERSION = 1

class LatControlTorque(LatControl):
  def __init__(self, CP, CI, dt):
    super().__init__(CP, CI, dt)
    self.torque_params = CP.lateralTuning.torque.as_builder()
    self.torque_from_lateral_accel = CI.torque_from_lateral_accel()
    self.lateral_accel_from_torque = CI.lateral_accel_from_torque()
    self.pid = PIDController([INTERP_SPEEDS, KP_INTERP], KI, rate=1/self.dt)
    self.update_limits()
    self.use_live_torque = False  # controlsd가 torqued 학습값을 넣는 중
    self.steering_angle_deadzone_deg = self.torque_params.steeringAngleDeadzoneDeg
    self.lat_accel_request_buffer_len = int(LAT_ACCEL_REQUEST_BUFFER_SECONDS / self.dt)
    self.lat_accel_request_buffer = deque([0.] * self.lat_accel_request_buffer_len , maxlen=self.lat_accel_request_buffer_len)
    self.lookahead_frames = int(JERK_LOOKAHEAD_SECONDS / self.dt)
    self.jerk_filter = FirstOrderFilter(0.0, 1 / (2 * np.pi * LP_FILTER_CUTOFF_HZ), self.dt)
    self.low_speed_curv_filtered = 0.0

    self.tune = nTune(CP, self)

  def update_live_torque_params(self, latAccelFactor, latAccelOffset, friction):
    self.torque_params.latAccelFactor = latAccelFactor
    self.torque_params.latAccelOffset = latAccelOffset
    self.torque_params.friction = friction
    self.update_limits()

  def update_limits(self):
    self.pid.set_limits(self.lateral_accel_from_torque(self.steer_max, self.torque_params),
                        self.lateral_accel_from_torque(-self.steer_max, self.torque_params))

  def low_speed_filter(self, active, v_ego, desired_curvature):
    tau = float(np.interp(v_ego, LOW_SPEED_FILTER_X, [LOW_SPEED_CURV_TAU, 0.]))
    straight = abs(desired_curvature) < LOW_SPEED_FILTER_CURV_MAX and abs(self.low_speed_curv_filtered) < LOW_SPEED_FILTER_CURV_MAX
    if active and tau > 0. and straight:
      self.low_speed_curv_filtered += self.dt / (tau + self.dt) * (desired_curvature - self.low_speed_curv_filtered)
    else:
      self.low_speed_curv_filtered = desired_curvature
    return self.low_speed_curv_filtered

  def update(self, active, CS, VM, params, steer_limited_by_safety, desired_curvature, curvature_limited, lat_delay):
    self.tune.updateTorque()
    pid_log = log.ControlsState.LateralTorqueState.new_message()
    pid_log.version = VERSION
    pid_log.latAccelFactor = float(self.torque_params.latAccelFactor)
    pid_log.friction = float(self.torque_params.friction)
    desired_curvature = self.low_speed_filter(active, CS.vEgo, desired_curvature)
    measured_curvature = -VM.calc_curvature(math.radians(CS.steeringAngleDeg - params.angleOffsetDeg), CS.vEgo, params.roll)
    measurement = measured_curvature * CS.vEgo ** 2
    future_desired_lateral_accel = desired_curvature * CS.vEgo ** 2
    self.lat_accel_request_buffer.append(future_desired_lateral_accel)

    roll_compensation = params.roll * ACCELERATION_DUE_TO_GRAVITY
    curvature_deadzone = abs(VM.calc_curvature(math.radians(self.steering_angle_deadzone_deg), CS.vEgo, 0.0))
    lateral_accel_deadzone = curvature_deadzone * CS.vEgo ** 2

    setpoint_delay = lat_delay * float(np.interp(CS.vEgo, SETPOINT_DELAY_SPEEDS, [0., 1.]))
    setpoint_delay_frames = int(np.clip(setpoint_delay / self.dt + 1, 1, self.lat_accel_request_buffer_len))
    expected_lateral_accel = self.lat_accel_request_buffer[-setpoint_delay_frames]
    setpoint = expected_lateral_accel
    error = setpoint - measurement

    # 저크도 comma처럼 setpoint 위치에서 JERK_LOOKAHEAD_SECONDS 앞을 본다(저속에서 줄인 setpoint 지연 기준)
    lookahead_idx = int(np.clip(-setpoint_delay_frames + self.lookahead_frames, -self.lat_accel_request_buffer_len+1, -2))
    raw_lateral_jerk = (self.lat_accel_request_buffer[lookahead_idx+1] - self.lat_accel_request_buffer[lookahead_idx-1]) / (2 * self.dt)
    desired_lateral_jerk = self.jerk_filter.update(raw_lateral_jerk)
    gravity_adjusted_future_lateral_accel = future_desired_lateral_accel - roll_compensation
    ff = gravity_adjusted_future_lateral_accel
    # latAccelOffset corrects roll compensation bias from device roll misalignment relative to car roll
    ff -= self.torque_params.latAccelOffset
    ff += get_friction(error + JERK_GAIN * desired_lateral_jerk, lateral_accel_deadzone, FRICTION_THRESHOLD, self.torque_params)

    if not active:
      output_torque = 0.0
      pid_log.active = False
      angle_steers_des = 0.0
    else:
      # do error correction in lateral acceleration space, convert at end to handle non-linear torque responses correctly
      pid_log.error = float(error)

      freeze_integrator = steer_limited_by_safety or CS.steeringPressed or CS.vEgo < 5
      output_lataccel = self.pid.update(pid_log.error, speed=CS.vEgo, feedforward=ff, freeze_integrator=freeze_integrator)
      output_torque = self.torque_from_lateral_accel(output_lataccel, self.torque_params)

      pid_log.active = True
      pid_log.p = float(self.pid.p)
      pid_log.i = float(self.pid.i)
      pid_log.d = float(self.pid.d)
      pid_log.f = float(self.pid.f)
      pid_log.output = float(-output_torque) # TODO: log lat accel?
      pid_log.actualLateralAccel = float(measurement)
      pid_log.desiredLateralAccel = float(setpoint)
      pid_log.desiredLateralJerk = float(desired_lateral_jerk)
      pid_log.saturated = bool(self._check_saturation(self.steer_max - abs(output_torque) < 1e-3, CS, steer_limited_by_safety, curvature_limited))
      angle_steers_des = float(math.degrees(VM.get_steer_from_curvature(-desired_curvature, CS.vEgo, params.roll)) + params.angleOffsetDeg)

    # TODO left is positive in this convention
    return -output_torque, angle_steers_des, pid_log
