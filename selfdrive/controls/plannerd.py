#!/usr/bin/env python3
"""Longitudinal plannerd, following the reference loop.

Adaptations for this car and phone ROM:
- Radar track mode stays off (the reference default EnableRadarTracks 0), so
  the planner runs on the modelV2 clock only; the liveTracks fast path, the
  signal model shadow log and runtime diagnostics are left out.
- The plan is the phone ROM's planner (longitudinal_planner_np.py), stopping included, on the car's set speed held
  down by the nav app's cap and the auto turn control's slowdown; the reference planner still runs for those and the
  nav and signal fields it publishes.
- Navigation comes from the nav app's guide (s20/navi) instead of the reference navigation services; the auto
  turn control's gcMan goes out from here for the lane change helper.
"""
import time

import numpy as np

from cereal import car
from openpilot.common.params import Params
from openpilot.common.realtime import Priority, config_realtime_process
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.controls.lib.ldw import LaneDepartureWarning
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner
from openpilot.selfdrive.controls.lib.longitudinal_planner_np import LongitudinalPlannerNp, CONTROL_N_T_IDX
from openpilot.selfdrive.controls.ntune import ntune_scc_get
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_stopping_lead import StoppingLeadFilter
from openpilot.selfdrive.controls.lib.parallax_auto import GREEN, RED, YELLOW, Plan
from openpilot.selfdrive.controls.lib.parallax_pilot import ParallaxPilot, read_switch
from openpilot.selfdrive.controls.lib.tunnel import Tunnel
import cereal.messaging as messaging
from openpilot.selfdrive.controls.lib.signal_light import SignalLight
from openpilot.selfdrive.controls.lib.signal_start import GREEN as START_GREEN, NAV_NEAR_M, RED as START_RED, SignalStart, read_signal_start
from openpilot.selfdrive.gc.gc_functions import GcPlanner, TrafficState
from openpilot.selfdrive.modeld.signal_light import read_mode as read_signal_camera
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX
PARALLAX_READ_FRAMES = 5  # how often its setting and button are read


class RadarStateOverride:
  """SubMaster view that substitutes only radarState for one planner pass."""

  def __init__(self, sm, radar_state):
    self._sm = sm
    self._radar_state = radar_state

  def __getitem__(self, service):
    if service == "radarState":
      return self._radar_state
    return self._sm[service]

  def __getattr__(self, name):
    return getattr(self._sm, name)


def get_gps_age(sm):
  """seconds from the last GPS fix to the model's frame, None before the first one"""
  if not sm.seen['gpsLocationExternal']:
    return None
  if not sm['gpsLocationExternal'].hasFix:
    return float('inf')
  return (sm.logMonoTime['modelV2'] - sm.logMonoTime['gpsLocationExternal']) / 1e9


PUBLISHED = ('output_a_target', 'output_should_stop', 'v_desired_trajectory', 'a_desired_trajectory',
             'j_desired_trajectory', 'fcw', 'output_v_target_now', 'output_j_target_now', 'v_cruise_kph')


def parallax_plan(ref, rom, sm, gc, hold=False):
  """this cycle's plan, light and route for the small network beside the big model"""
  traffic = RED if hold else {TrafficState.red: RED, TrafficState.green: GREEN}.get(gc.trafficState, 0)
  atc = ref.atc
  return Plan(a_target=float(rom.output_a_target), should_stop=bool(rom.output_should_stop), fcw=bool(rom.fcw),
              has_lead=bool(sm['radarState'].leadOne.status), x_state=gc.xState.value, traffic=traffic,
              color={1: RED, 2: YELLOW, 3: GREEN}.get(ref.nav_signal, traffic), signal_off=bool(gc.signal_suspended),
              route=atc is not None and atc.active, turn_info=atc.xTurnInfo if atc is not None else -1,
              turn_dist=float(atc.xDistToTurn) if atc is not None else 0., atc_type=atc.atcType if atc is not None else "none",
              turn_speed=ref.v_turn_speed)


def publish_rom_plan(ref, rom, sm, pm, gc, planner_execution_time, v_cruise_kph, accel=None, should_stop=None):
  """the phone ROM's plan, published with the reference planner's message (its set speed, nav and signal fields);
  the reference planner starts its next plan from what was sent. accel, should_stop: in place of the plan's"""
  kept = {k: getattr(ref, k) for k in PUBLISHED}
  action_t = ntune_scc_get('longActuatorDelay') + DT_MDL
  ref.output_a_target = float(rom.output_a_target if accel is None else accel)
  ref.output_should_stop = bool(rom.output_should_stop if should_stop is None else should_stop)
  ref.v_desired_trajectory = rom.v_desired_trajectory
  ref.a_desired_trajectory = rom.a_desired_trajectory
  ref.j_desired_trajectory = rom.j_desired_trajectory
  ref.fcw = bool(rom.fcw)
  ref.output_v_target_now = float(np.interp(action_t, CONTROL_N_T_IDX, rom.v_desired_trajectory))
  ref.output_j_target_now = float(rom.j_desired_trajectory[0])
  ref.gap = rom.gap
  ref.curve_kph = rom.curve_kph
  ref.v_cruise_kph = v_cruise_kph  # the set speed the plan drives to
  source = ref.mpc.source
  ref.mpc.source = rom.mpc.source
  try:
    ref.publish(sm, pm, gc, planner_execution_time=planner_execution_time)
  finally:
    ref.mpc.source = source
    for k, v in kept.items():
      setattr(ref, k, v)
  ref.a_desired = float(np.interp(DT_MDL, CONTROL_N_T_IDX, rom.a_desired_trajectory))


def main():
  config_realtime_process(5, Priority.CTRL_LOW)

  cloudlog.info("plannerd is waiting for CarParams")
  params = Params()
  CP = messaging.log_from_bytes(params.get("CarParams", block=True), car.CarParams)
  cloudlog.info("plannerd got CarParams: %s", CP.brand)

  ldw = LaneDepartureWarning()
  longitudinal_planner = LongitudinalPlanner(CP)
  planner_np = LongitudinalPlannerNp(CP)
  longitudinal_planner.parallax = parallax = ParallaxPilot()
  parallax_mode, parallax_on = 0, False
  signal_start, signal_start_mode = SignalStart(), read_signal_start(params)
  longitudinal_planner.signal_light = signal_light = SignalLight()
  signal_camera_mode = read_signal_camera(params)
  stopping_lead_filter = StoppingLeadFilter()
  tunnel = Tunnel(DT_MDL)

  pm = messaging.PubMaster(['longitudinalPlan', 'driverAssistance', 'gcMan'])
  sm = messaging.SubMaster(['carControl', 'carState', 'controlsState', 'liveParameters', 'radarState', 'modelV2', 'selfdriveState',
                            'livePose', 'roadCameraState', 'gpsLocationExternal', 's20Parallax', 's20SignalLight', 'liveCalibration'],
                           poll='modelV2', ignore_avg_freq=['radarState'])
  gc = GcPlanner()
  model_frame = 0

  while True:
    sm.update()

    if sm.updated['modelV2']:
      planner_start = time.monotonic()
      stopping_radar_state = stopping_lead_filter.update(
        sm['radarState'],
        stopping=(
          CP.openpilotLongitudinalControl
          and sm['controlsState'].longControlState == car.CarControl.Actuators.LongControlState.stopping
          and not sm['selfdriveState'].experimentalMode
          and getattr(gc, 'mode', 'acc') == 'acc'
          and not sm['carState'].gasPressed
        ),
        v_ego=sm['carState'].vEgo,
        mono_time_ns=sm.logMonoTime['radarState'],
        valid=(
          sm.valid['radarState'] and sm.alive['radarState']
          and sm.valid['carState'] and sm.alive['carState']
        ),
      )
      planner_sm = RadarStateOverride(sm, stopping_radar_state)

      longitudinal_planner.update(planner_sm, gc)
      # the car's set speed with the nav app's cap and the auto turn control's slowdown (no vision curve, no eco)
      v_cruise_kph = min(sm['carState'].vCruise, longitudinal_planner.nav_cap_kph, V_CRUISE_MAX)
      # the start from a standstill, before the model lets go: behind a lead before the model's stop point, or with no
      # lead at the reference's green (its start conditions; not with a blinker on)
      green = (gc.trafficState == TrafficState.green and not gc.gc_stay_stop
               and not (sm['carState'].leftBlinker or sm['carState'].rightBlinker))
      red = signal_light.update(sm, gc, signal_camera_mode, planner_np.autospeed, planner_np.output_a_target, planner_np.output_should_stop,
                                longitudinal_planner.nav_signal == START_GREEN and 0. < longitudinal_planner.nav_signal_distance <= NAV_NEAR_M)
      hold = signal_start.update(signal_start_mode, sm['carState'], sm['carControl'].longActive and planner_np.autospeed, sm['radarState'].leadOne,
                                 not sm['modelV2'].action.shouldStop or green, longitudinal_planner.nav_signal, longitudinal_planner.nav_signal_distance,
                                 START_RED if red else START_GREEN if signal_light.green else 0) or red
      longitudinal_planner.hold_signal_alert(hold, signal_start.ready, sm['carState'], red)
      planner_np.update(sm, v_cruise_kph, gc.lead_in_stop_range, green, longitudinal_planner.atc_slowdown,
                        tunnel.update(sm['roadCameraState'].measuredGreyFraction, get_gps_age(sm), sm['carState'].vEgo),
                        longitudinal_planner.nav_a_min, hold, signal_light.a_max)
      if model_frame % PARALLAX_READ_FRAMES == 0:
        parallax_mode, parallax_on = read_switch(params)
        signal_start_mode = read_signal_start(params)
        signal_camera_mode = read_signal_camera(params)
      # after the plan, which does not go on from it
      accel, should_stop = parallax.update(sm, time.monotonic(), parallax_mode, parallax_on, planner_np.autospeed,
                                           parallax_plan(longitudinal_planner, planner_np, sm, gc, hold))
      planner_execution_time = time.monotonic() - planner_start
      publish_rom_plan(longitudinal_planner, planner_np, planner_sm, pm, gc, planner_execution_time, v_cruise_kph, accel, should_stop)
      gc_man = messaging.new_message('gcMan')
      gc_man.valid = True
      longitudinal_planner.fill_gc_man(gc_man.gcMan)
      pm.send('gcMan', gc_man)

      model_frame += 1
      ldw.update(model_frame, sm['modelV2'], sm['carState'], sm['carControl'])
      msg = messaging.new_message('driverAssistance')
      msg.valid = sm.all_checks(['carState', 'carControl', 'modelV2', 'liveParameters'])
      msg.driverAssistance.leftLaneDeparture = ldw.left
      msg.driverAssistance.rightLaneDeparture = ldw.right
      pm.send('driverAssistance', msg)


if __name__ == "__main__":
  main()
