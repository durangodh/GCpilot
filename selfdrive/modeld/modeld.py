#!/usr/bin/env python3
import os
import threading
import time
import numpy as np
import cereal.messaging as messaging
from cereal import car, log
from cereal.messaging import PubMaster, SubMaster
from msgq.visionipc import VisionIpcClient, VisionStreamType
from opendbc.car.car_helpers import get_demo_car_params
from openpilot.common.swaglog import cloudlog
from openpilot.common.params import Params
from openpilot.common.ref_params import RefParams
from openpilot.common.stopping_params import get_stopping_speed
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import config_realtime_process, DT_MDL
from openpilot.common.transformations.camera import DEVICE_CAMERAS, npilot_road_camera_shift
from openpilot.common.transformations.model import get_warp_matrix, get_road_shift
from openpilot.system.hardware import NPILOT
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.selfdrive.controls.lib.desire_lib.boundary_observer import BoundaryObserver
from openpilot.selfdrive.controls.lib.drive_helpers import get_accel_from_plan, get_accel_from_plan_rom, should_stop, smooth_value, \
  get_curvature_from_plan
from openpilot.selfdrive.modeld import big_model, driving_models
from openpilot.selfdrive.modeld.runners.driving_model import DrivingModel
from openpilot.selfdrive.modeld.fill_model_msg import fill_model_msg, fill_pose_msg, PublishState
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.navigation.map_client import MapInput
from openpilot.selfdrive.navigation.odin import encode_nav_instruction

from openpilot.selfdrive.controls.ntune import ntune_common_get, ntune_scc_get
PROCESS_NAME = "selfdrive.modeld.modeld"
SEND_RAW_PRED = os.getenv('SEND_RAW_PRED')

LAT_SMOOTH_SECONDS = 0.0
LONG_SMOOTH_SECONDS = 0.3
MIN_LAT_CONTROL_SPEED = 0.3


# the phone ROM's: the action curvature (lateral accel / v^2) wobbles more at low speed than the older models did;
# a ~1 Hz low pass (0.16 s) at low speed only: all of it at 5 m/s and below, none from 8 m/s, in between in proportion
ACTION_LAT_SMOOTH_SPEEDS = [5., 8.]
ACTION_LAT_SMOOTH_SECONDS = 0.16


def get_action_from_model(model_output: dict[str, np.ndarray], prev_action: log.ModelDataV2.Action,
                          lat_action_t: float, long_action_t: float, v_ego: float,
                          vEgoStopping: float) -> log.ModelDataV2.Action:
    # longitudinal part as the phone ROM: the accel from the plan (or the action), stop near standstill; the plan's
    # speed field as the reference (its blended mode)
    plan = model_output['plan'][0]
    _, _, _, desired_velocity_now = get_accel_from_plan(plan[:,Plan.VELOCITY][:,0], plan[:,Plan.ACCELERATION][:,0],
                                                        ModelConstants.T_IDXS, action_t=long_action_t,
                                                        vEgoStopping=vEgoStopping)
    desired_accel = get_accel_from_plan_rom(plan[:,Plan.VELOCITY][:,0], plan[:,Plan.ACCELERATION][:,0],
                                            ModelConstants.T_IDXS, action_t=long_action_t)
    if 'action' not in model_output:
      desired_curvature = get_curvature_from_plan(plan[:,Plan.T_FROM_CURRENT_EULER][:,2],
                                                  plan[:,Plan.ORIENTATION_RATE][:,2],
                                                  ModelConstants.T_IDXS,
                                                  v_ego,
                                                  lat_action_t)
    else:
      # 모델의 action 출력(action_t 입력 시점의 곡률·가속)을 그대로 쓴다: [0]은 횡가속(곡률 * v^2), [1]은 가속
      desired_accel = model_output['action'][0,1]
      desired_curvature = model_output['action'][0,0] / (max(2.5, v_ego))**2
    desired_accel = smooth_value(desired_accel, prev_action.desiredAcceleration, LONG_SMOOTH_SECONDS)
    stop = should_stop(v_ego, desired_accel)
    desired_velocity_now = smooth_value(desired_velocity_now, prev_action.desiredVelocity, LONG_SMOOTH_SECONDS)

    if v_ego > MIN_LAT_CONTROL_SPEED:
      lat_smooth = LAT_SMOOTH_SECONDS
      if 'action' in model_output:
        lat_smooth += float(np.interp(v_ego, ACTION_LAT_SMOOTH_SPEEDS, [ACTION_LAT_SMOOTH_SECONDS, 0.]))
      desired_curvature = smooth_value(desired_curvature, prev_action.desiredCurvature, lat_smooth)
    else:
      desired_curvature = prev_action.desiredCurvature

    return log.ModelDataV2.Action(desiredCurvature=float(desired_curvature),
                                  desiredAcceleration=float(desired_accel),
                                  shouldStop=bool(stop),
                                  desiredVelocity=float(desired_velocity_now))

def load_big_model(params, small):
  """comma's big model on the Jetson (big_model.py), loaded before the drive as comma's modeld does; None: the phone's
  model drives"""
  params.put_bool("BigModelLoading", True)
  model, link = None, False

  def load():
    nonlocal model, link
    try:
      link = big_model.wait_for_link()
      if not link:
        cloudlog.error("big model: no LAN link to the Jetson")
        return
      m = big_model.BigModel(small)
      m.warmup()
      model = m
    except Exception:
      cloudlog.exception("big model load failed")

  loader = threading.Thread(target=load, daemon=True)
  loader.start()
  loader.join(big_model.LINK_TIMEOUT + big_model.LOAD_TIMEOUT)
  loaded = model
  if loaded is None and link and not params.get_bool("BigModelRetry"):
    # the Jetson can still be starting, retry once with an onroad cycle
    cloudlog.error("big model load failed, cycling onroad to retry")
    params.put_bool("BigModelRetry", True)
    params.put_bool("OnroadCycleRequested", True)
  else:
    params.put_bool("BigModelActive", loaded is not None)
  params.put_bool("BigModelLoading", False)
  return loaded


class FrameMeta:
  frame_id: int = 0
  timestamp_sof: int = 0
  timestamp_eof: int = 0

  def __init__(self, vipc=None):
    if vipc is not None:
      self.frame_id, self.timestamp_sof, self.timestamp_eof = vipc.frame_id, vipc.timestamp_sof, vipc.timestamp_eof

def main(demo=False):
  cloudlog.warning("modeld init")

  config_realtime_process(7, 54)
  params = Params()
  # GC pilot: the model chosen in Settings > Software (driving_models.py); the default when it is not built for this runtime
  selected = driving_models.selected(params)
  try:
    model = DrivingModel(selected)
  except Exception:
    if selected == driving_models.DEFAULT:
      raise
    cloudlog.exception(f"driving model {selected} could not be loaded, using the default")
    model = DrivingModel()
  model.warmup()
  small_model = model
  params.put_bool("BigModelLoading", False)
  params.remove("BigModelActive")
  if params.get_bool("BigModelEnabled"):
    model = load_big_model(params, small_model) or small_model
  params.put("DrivingModelActive", model.key)
  cloudlog.warning(f"driving model: {model.key}")

  # visionipc clients
  while True:
    available_streams = VisionIpcClient.available_streams("camerad", block=False)
    if available_streams:
      use_extra_client = VisionStreamType.VISION_STREAM_WIDE_ROAD in available_streams and VisionStreamType.VISION_STREAM_ROAD in available_streams
      main_wide_camera = VisionStreamType.VISION_STREAM_ROAD not in available_streams
      break
    time.sleep(.1)

  vipc_client_main_stream = VisionStreamType.VISION_STREAM_WIDE_ROAD if main_wide_camera else VisionStreamType.VISION_STREAM_ROAD
  vipc_client_main = VisionIpcClient("camerad", vipc_client_main_stream, True)
  vipc_client_extra = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD, False)
  cloudlog.warning(f"vision stream set up, main_wide_camera: {main_wide_camera}, use_extra_client: {use_extra_client}")

  while not vipc_client_main.connect(False):
    time.sleep(0.1)
  while use_extra_client and not vipc_client_extra.connect(False):
    time.sleep(0.1)

  cloudlog.warning(f"connected main cam with buffer size: {vipc_client_main.buffer_len} ({vipc_client_main.width} x {vipc_client_main.height})")
  if use_extra_client:
    cloudlog.warning(f"connected extra cam with buffer size: {vipc_client_extra.buffer_len} ({vipc_client_extra.width} x {vipc_client_extra.height})")

  # messaging
  pm = PubMaster(["modelV2", "drivingModelData", "cameraOdometry", "s20Noo"])
  sm = SubMaster(["deviceState", "carState", "roadCameraState", "wideRoadCameraState", "liveCalibration", "driverMonitoringState", "carControl",
                  "controlsState", "liveDelay", "carrotMan", "radarState", "livePose", "navInstruction"])

  publish_state = PublishState()
  map_input = MapInput()  # the K-model Nav route map (selfdrive/navigation/mapsd.py)

  # setup filter to track dropped frames
  frame_dropped_filter = FirstOrderFilter(0., 10., 1. / ModelConstants.MODEL_FREQ)
  frame_id = 0
  last_vipc_frame_id = 0
  run_count = 0
  param_frame = 0  # the reference's own loop count for the param refresh (a camera frameId can skip 100s)

  model_transform_main = np.zeros((model.transform_rows, 3), dtype=np.float32)
  model_transform_extra = np.zeros((model.transform_rows, 3), dtype=np.float32)
  live_calib_seen = False
  buf_main, buf_extra = None, None
  meta_main = FrameMeta()
  meta_extra = FrameMeta()


  if demo:
    CP = get_demo_car_params()
  else:
    CP = messaging.log_from_bytes(params.get("CarParams", block=True), car.CarParams)
  cloudlog.info("modeld got CarParams: %s", CP.brand)

  # TODO this needs more thought, use .2s extra for now to estimate other delays
  # TODO Move smooth seconds to action function
  long_delay = CP.longitudinalActuatorDelay + LONG_SMOOTH_SECONDS
  prev_action = log.ModelDataV2.Action()
  ref_params = RefParams()
  v_ego_stopping = get_stopping_speed(ref_params)

  # the reference's lane change helper (auto turn control, remote lane change); the HUD / Bluetooth remote's lane
  # press comes in as its remote command, and its ATC lamp goes out on s20Noo for the ESP32 blinker
  from s20.glb.modeld_hook import RemoteLaneReader, fill_blinker_bridge

  def make_desire_helper():
    dh = DesireHelper(fingerprint=CP.carFingerprint, boundary_indicator_supported=not CP.passive)
    dh.bluetooth_commands = RemoteLaneReader()
    return dh
  DH = make_desire_helper()
  boundary_observer = BoundaryObserver(cloudlog.event) if DH.boundary_indicator_supported else None

  # nPilotOS: where the S20 main camera sits, from nTune cameraOffset (cm left of the car's centre line, 0: no shift).
  # nTune reloads its file when it changes (SIGIO), so a new value reaches the next frame's warp
  camera_offset_applied = None
  road_height = 1.22

  while True:
    if not vipc_client_main.is_connected() or (use_extra_client and not vipc_client_extra.is_connected()):
      while not vipc_client_main.connect(False):
        time.sleep(.1)
      while use_extra_client and not vipc_client_extra.connect(False):
        time.sleep(.1)
      model.reset()
      publish_state = PublishState()
      DH = make_desire_helper()
      prev_action = log.ModelDataV2.Action()
      last_vipc_frame_id = 0
      run_count = 0
      frame_dropped_filter.x = 0.
      meta_main, meta_extra = FrameMeta(), FrameMeta()
    buf_main = vipc_client_main.recv()
    if buf_main is not None:
      meta_main = FrameMeta(vipc_client_main)
    # Keep receiving frames until we are at least 1 frame ahead of previous extra frame
    while buf_main is not None and meta_main.timestamp_sof < meta_extra.timestamp_sof + 25000000:
      buf_main = vipc_client_main.recv()
      meta_main = FrameMeta(vipc_client_main)
      if buf_main is None:
        break

    if buf_main is None:
      cloudlog.debug("vipc_client_main no frame")
      continue

    if use_extra_client:
      # Keep receiving extra frames until frame id matches main camera
      while True:
        buf_extra = vipc_client_extra.recv()
        meta_extra = FrameMeta(vipc_client_extra)
        if buf_extra is None or meta_main.timestamp_sof < meta_extra.timestamp_sof + 25000000:
          break

      if buf_extra is None:
        cloudlog.debug("vipc_client_extra no frame")
        continue

      if abs(meta_main.timestamp_sof - meta_extra.timestamp_sof) > 10000000:
        cloudlog.error(f"frames out of sync! main: {meta_main.frame_id} ({meta_main.timestamp_sof / 1e9:.5f}),\
                         extra: {meta_extra.frame_id} ({meta_extra.timestamp_sof / 1e9:.5f})")

    else:
      # Use single camera
      buf_extra = buf_main
      meta_extra = meta_main

    sm.update(0)
    desire = DH.desire
    is_rhd = sm["driverMonitoringState"].isRHD
    frame_id = sm["roadCameraState"].frameId
    v_ego = max(sm["carState"].vEgo, 0.)
    param_frame += 1
    if param_frame % 100 == 0:
      v_ego_stopping = get_stopping_speed(ref_params)
    lat_delay = sm["liveDelay"].lateralDelay + LAT_SMOOTH_SECONDS
    calib_updated = sm.updated["liveCalibration"] and sm.seen['roadCameraState'] and sm.seen['deviceState']
    if calib_updated:
      device_from_calib_euler = np.array(sm["liveCalibration"].rpyCalib, dtype=np.float32)
      dc = DEVICE_CAMERAS[(str(sm['deviceState'].deviceType), str(sm['roadCameraState'].sensor))]
      model_transform_main[:3] = get_warp_matrix(device_from_calib_euler, dc.ecam.intrinsics if main_wide_camera else dc.fcam.intrinsics, False)
      road_height = sm["liveCalibration"].height[0] if len(sm["liveCalibration"].height) else 1.22
      # without a wide stream the road frame is the wide input (nPilotOS without its wide bridge)
      model_transform_extra[:3] = get_warp_matrix(device_from_calib_euler, (dc.ecam if use_extra_client else dc.fcam).intrinsics, True)
      live_calib_seen = True
    camera_offset = float(ntune_common_get('cameraOffset')) if NPILOT else 0.
    if live_calib_seen and (calib_updated or camera_offset != camera_offset_applied):
      camera_offset_applied = camera_offset
      if camera_offset != 0. and model.transform_rows == 5:
        # both inputs seen from where the comma 4's road camera sits (common/transformations/camera.py)
        road_camera_shift = np.array(npilot_road_camera_shift(camera_offset))
        model_transform_main[3:] = get_road_shift(device_from_calib_euler, dc.ecam.intrinsics if main_wide_camera else dc.fcam.intrinsics, False,
                                                  road_camera_shift, road_height)
        model_transform_extra[3:] = get_road_shift(device_from_calib_euler, (dc.ecam if use_extra_client else dc.fcam).intrinsics, True,
                                                   road_camera_shift, road_height)
      else:
        model_transform_main[3:] = 0
        model_transform_extra[3:] = 0

    traffic_convention = np.zeros(2)
    traffic_convention[int(is_rhd)] = 1

    vec_desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    if desire >= 0 and desire < ModelConstants.DESIRE_LEN:
      vec_desire[desire] = 1

    # tracked dropped frames
    vipc_dropped_frames = max(0, meta_main.frame_id - last_vipc_frame_id - 1)
    frames_dropped = frame_dropped_filter.update(min(vipc_dropped_frames, 10))
    if run_count < 10: # let frame drops warm up
      frame_dropped_filter.x = 0.
      frames_dropped = 0.
    run_count = run_count + 1

    frame_drop_ratio = frames_dropped / (1 + frames_dropped)
    if last_vipc_frame_id and meta_main.frame_id <= last_vipc_frame_id:
      model.reset()
      publish_state = PublishState()
      DH = make_desire_helper()
      prev_action = log.ModelDataV2.Action()
      vipc_dropped_frames = 0
      frame_drop_ratio = 0.
      frame_dropped_filter.x = 0.
    # the reference: a frame after dropped camera frames does not run the model and publishes nothing, so no
    # invalid camera odometry reaches locationd; the next frame runs as usual
    prepare_only = vipc_dropped_frames > 0
    if prepare_only:
      cloudlog.error(f"camera dropped {vipc_dropped_frames} frames; advancing model history")
    model.validate_camera(vipc_client_main)
    if use_extra_client:
      model.validate_camera(vipc_client_extra)

    # comma modeld와 같이: 모델 입력 action_t와 곡률·가속 계산 시점에 프레임 지연(DT_MDL)과 출력 간격의 절반(DT_MDL / 2)을 더한다
    # 세로 지연은 nTune longActuatorDelay에 LONG_SMOOTH_SECONDS를 더한다 (폰 롬과 같이)
    long_delay = ntune_scc_get('longActuatorDelay') + LONG_SMOOTH_SECONDS
    frame_delay = DT_MDL  # compensate for time passed since the frame was captured: current_time - timestamp_eof is 50ms on average
    action_delay = DT_MDL / 2  # middle of the interval between model output (current state) and next frame (expected state)
    lat_action_t = lat_delay + frame_delay + action_delay
    long_action_t = long_delay + frame_delay + action_delay

    # the reference's K-model Nav inputs (its map_client): the nav app's next maneuver while it is under 2 s old,
    # and the route map (selfdrive/navigation/mapsd.py)
    k_navigation = None
    nav_fresh = sm.valid['navInstruction'] and 0 <= time.monotonic() - sm.recv_time['navInstruction'] < 2
    if model.k_navigation and nav_fresh:
      ni = sm['navInstruction']
      k_navigation = encode_nav_instruction(ni.maneuverType, ni.maneuverModifier, float(ni.maneuverDistance),
                                            distance_mode='log1p', include_destination=True)
    nav_map = map_input.update(model, nav_fresh)

    mt1 = time.perf_counter()
    try:
      model_output = model.run([buf_main.data, buf_extra.data], np.stack([model_transform_main, model_transform_extra]),
                               vec_desire, traffic_convention, np.array([lat_action_t, long_action_t], dtype=np.float32), vision_buffers=True,
                               night=(sm["roadCameraState"].measuredGreyFraction,
                                      (sm["wideRoadCameraState"] if use_extra_client else sm["roadCameraState"]).measuredGreyFraction),
                               navigation=k_navigation, nav_map=nav_map, prepare_only=prepare_only)
    except Exception:
      if model is small_model:
        raise
      # comma: fall back to the small model for the rest of the drive
      cloudlog.exception("big model failed, fall back to small")
      params.put_bool("BigModelActive", False)
      model.close()
      model = small_model
      params.put("DrivingModelActive", model.key)
      run_count = 0
      model_output = None
    mt2 = time.perf_counter()
    model_execution_time = mt2 - mt1

    if model_output is not None:
      modelv2_send = messaging.new_message('modelV2')
      drivingdata_send = messaging.new_message('drivingModelData')
      posenet_send = messaging.new_message('cameraOdometry')

      if not sm['carControl'].latActive:
        prev_action.desiredCurvature = sm['controlsState'].curvature
      action = get_action_from_model(model_output, prev_action, lat_action_t, long_action_t, v_ego, v_ego_stopping)
      prev_action = action
      fill_model_msg(drivingdata_send, modelv2_send, model_output, action,
                     publish_state, meta_main.frame_id, meta_extra.frame_id, frame_id,
                     frame_drop_ratio, meta_main.timestamp_eof, model_execution_time, live_calib_seen)

      desire_state = modelv2_send.modelV2.meta.desireState
      l_lane_change_prob = desire_state[log.Desire.laneChangeLeft]
      r_lane_change_prob = desire_state[log.Desire.laneChangeRight]
      lane_change_prob = l_lane_change_prob + r_lane_change_prob
      indicator_now = time.monotonic()
      indicator_valid = modelv2_send.valid and all(
        sm.valid[k] and sm.alive[k] and 0 <= indicator_now-sm.recv_time[k] < .35
        for k in ('carState', 'carControl'))
      turn_hold_allowed, turn_pose = False, None
      pose = sm['livePose']
      indicator_yaw_rate = (pose.angularVelocityDevice.z if sm.valid['livePose'] and sm.alive['livePose'] and
                            0 <= indicator_now-sm.recv_time['livePose'] < .2 and pose.inputsOK and pose.sensorsOK and
                            0 <= time.clock_gettime_ns(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)) -
                            sm.logMonoTime['livePose'] < 200_000_000 and
                            pose.posenetOK and pose.angularVelocityDevice.valid else None)
      DH.update(sm['carState'], modelv2_send.modelV2, sm['carControl'].latActive, lane_change_prob, sm['carrotMan'], sm['radarState'],
                indicator_valid=indicator_valid, indicator_curvature=sm['carControl'].actuators.curvature,
                indicator_yaw_rate=indicator_yaw_rate,
                assistant_valid=indicator_valid and sm.valid['radarState'] and sm.alive['radarState'] and
                0 <= indicator_now-sm.recv_time['radarState'] < .35,
                atc_valid=indicator_valid and all(sm.valid[k] and sm.alive[k] and
                  0 <= indicator_now-sm.recv_time[k] < .35 for k in ('carrotMan', 'radarState')),
                turn_hold_allowed=turn_hold_allowed, turn_pose=turn_pose)
      meta = modelv2_send.modelV2.meta
      meta.laneChangeState = DH.lane_change_state
      meta.laneChangeDirection = DH.lane_change_direction
      meta.atcLaneChange = DH.atc_lane_change
      meta.desireLog = DH.desireLog
      meta.laneChangeBlinkerHold = DH.blinker_hold_direction
      meta.leverTurn = DH.lever_turn
      meta.autoTurnSignal = DH.auto_turn_signal
      meta.autoTurnSignalLaneChange = DH.auto_turn_signal_lane_change
      meta.assistantLaneSignalId = DH.assistant_lane.signal_id
      meta.assistantLaneSignalRoute = DH.assistant_lane.signal_route
      meta.autoTurnSignalDirection = DH.auto_signal_direction
      meta.autoTurnSignalRequestId = DH.auto_signal_request_id
      meta.manualLaneIndicator = DH.boundary_indicator.request_direction
      meta.manualLaneIndicatorMonoTime = int(DH.boundary_indicator.request_time * 1e9)
      observation = DH.model_indicator.active
      meta.observedIndicator = observation.direction if observation else 0
      meta.observedIndicatorMonoTime = int(DH.model_indicator.request_time * 1e9)
      meta.observedIndicatorSource = DH.model_indicator.reason
      meta.indicatorIsolationMask = DH.boundary_indicator.blocked
      meta.indicatorJournalMonoTime = int(DH.indicator_journal_time * 1e9)
      preparation = DH.model_indicator.candidate
      if preparation and not (DH.model_path_indicator_enabled if preparation[1] == 'model_path' else DH.model_desire_indicator_enabled):
        preparation = None
      if DH.boundary_indicator_enabled and DH.boundary_indicator.episode:
        preparation = (DH.boundary_indicator.episode['direction'], 'manual')
      if DH.manual_turn_indicator_enabled and DH.model_indicator.manual_turn.candidate:
        preparation = DH.model_indicator.manual_turn.candidate
      meta.indicatorPrepareDirection = preparation[0] if preparation and not observation else 0
      meta.indicatorPrepareSource = preparation[1] if preparation and not observation else ''
      if boundary_observer is not None:
        # Read-only experiment: independent of navigation freshness, no request/desire assignment.
        boundary_observer.observe(indicator_now, sm['carState'], modelv2_send.modelV2,
          enabled=DH.boundary_indicator_enabled,
          valid=modelv2_send.valid and sm.valid['carState'] and sm.alive['carState'] and
                0 <= indicator_now-sm.recv_time['carState'] < .35,
          busy=DH.lane_change_state in (log.LaneChangeState.laneChangeStarting, log.LaneChangeState.laneChangeFinishing),
          legacy_direction=DH.boundary_indicator.request_direction)

      drivingdata_send.drivingModelData.meta.laneChangeState = DH.lane_change_state
      drivingdata_send.drivingModelData.meta.laneChangeDirection = DH.lane_change_direction

      meta.laneWidthLeft = float(DH.left.lane_width)
      meta.laneWidthRight = float(DH.right.lane_width)
      meta.distanceToRoadEdgeLeft = float(DH.left.dist_to_edge)
      meta.distanceToRoadEdgeRight = float(DH.right.dist_to_edge)
      meta.desire = DH.desire
      meta.laneChangeProb = DH.lane_change_ll_prob
      # Retain the wire field for older log/replay readers; this limiter is retired.
      meta.modelTurnSpeed = 200.0
      meta.laneChangeAvailableLeft = DH.lane_change_available_left
      meta.laneChangeAvailableRight = DH.lane_change_available_right

      fill_pose_msg(posenet_send, model_output, meta_main.frame_id, vipc_dropped_frames, meta_main.timestamp_eof, live_calib_seen)
      pm.send('modelV2', modelv2_send)
      pm.send('drivingModelData', drivingdata_send)
      pm.send('cameraOdometry', posenet_send)
      noo_send = messaging.new_message('s20Noo')
      fill_blinker_bridge(noo_send.s20Noo, DH)
      pm.send('s20Noo', noo_send)
    last_vipc_frame_id = meta_main.frame_id


if __name__ == "__main__":
  try:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--demo', action='store_true', help='A boolean for demo mode.')
    args = parser.parse_args()
    main(demo=args.demo)
  except KeyboardInterrupt:
    cloudlog.warning("got SIGINT")
