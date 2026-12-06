#!/usr/bin/env python3
import os
import time
import threading

import openpilot.cereal.messaging as messaging

from openpilot.cereal import log
from opendbc.car.structs import car

from openpilot.common.params import Params
from openpilot.common.realtime import config_realtime_process, Priority, Ratekeeper
from openpilot.common.swaglog import cloudlog, ForwardingHandler

from opendbc.car import DT_CTRL, structs
from opendbc.car.can_definitions import CanData, CanRecvCallable, CanSendCallable
from opendbc.car.carlog import carlog
from opendbc.car.fw_versions import ObdCallback
from opendbc.car.car_helpers import get_car, interfaces
from opendbc.car.interfaces import CarInterfaceBase, RadarInterfaceBase
from openpilot.selfdrive.pandad import can_capnp_to_list, can_list_to_can_capnp
from openpilot.selfdrive.car.cruise import VCruiseHelper
from s20.controls.mad import MadLong, mad_enabled, read_navi, read_settings, set_safety_flag  # s20: g_blinker MAD buttons
from s20.hud.mcan_hud import McanHudSender, mcan_hud_enabled, set_mcan_safety_flag  # s20: stock HUD TBT (M-CAN)
from s20.controls import scc_bus  # s20: radar (SCC) on bus 2, learned onroad
from s20.controls.scc_speed import SccSpeedSender, scc_speed_supported  # s20: the stock SCC's set speed by buttons

REPLAY = "REPLAY" in os.environ

EventName = log.OnroadEvent.EventName

# forward
carlog.addHandler(ForwardingHandler(cloudlog))


def obd_callback(params: Params) -> ObdCallback:
  def set_obd_multiplexing(obd_multiplexing: bool):
    if params.get_bool("ObdMultiplexingEnabled") != obd_multiplexing:
      cloudlog.warning(f"Setting OBD multiplexing to {obd_multiplexing}")
      params.remove("ObdMultiplexingChanged")
      params.put_bool("ObdMultiplexingEnabled", obd_multiplexing, block=True)
      params.get_bool("ObdMultiplexingChanged", block=True)
      cloudlog.warning("OBD multiplexing set successfully")
  return set_obd_multiplexing


def can_comm_callbacks(logcan: messaging.SubSocket, sendcan: messaging.PubSocket) -> tuple[CanRecvCallable, CanSendCallable]:
  def can_recv(wait_for_one: bool = False) -> list[list[CanData]]:
    """
    wait_for_one: wait the normal logcan socket timeout for a CAN packet, may return empty list if nothing comes

    Returns: CAN packets comprised of CanData objects for easy access
    """
    ret = []
    for can in messaging.drain_sock(logcan, wait_for_one=wait_for_one):
      ret.append([CanData(msg.address, msg.dat, msg.src) for msg in can.can])
    return ret

  def can_send(msgs: list[CanData]) -> None:
    sendcan.send(can_list_to_can_capnp(msgs, msgtype='sendcan'))

  return can_recv, can_send


class Car:
  CI: CarInterfaceBase
  RI: RadarInterfaceBase
  CP: car.CarParams

  def __init__(self, CI=None, RI=None) -> None:
    self.can_sock = messaging.sub_sock('can', timeout=20)
    self.sm = messaging.SubMaster(['pandaStates', 'carControl', 'onroadEvents', 'radarState'])
    self.pm = messaging.PubMaster(['sendcan', 'carState', 'carParams', 'carOutput', 'radarTracks', 's20Mad'])

    self.can_rcv_cum_timeout_counter = 0

    self.CC_prev = car.CarControl.new_message()
    self.CS_prev = car.CarState.new_message()
    self.initialized_prev = False

    self.last_actuators_output = structs.CarControl.Actuators()

    self.params = Params()

    self.can_callbacks = can_comm_callbacks(self.can_sock, self.pm.sock['sendcan'])

    is_release = self.params.get_bool("IsReleaseBranch")

    if CI is None:
      # wait for one pandaState and one CAN packet
      print("Waiting for CAN messages...")
      while True:
        can = messaging.recv_one_retry(self.can_sock)
        if len(can.can) > 0:
          break

      alpha_long_allowed = self.params.get_bool("AlphaLongitudinalEnabled")

      cached_params = None
      cached_params_raw = self.params.get("CarParamsCache")
      if cached_params_raw is not None:
        with car.CarParams.from_bytes(cached_params_raw) as _cached_params:
          cached_params = _cached_params

      # s20: the relay is open while fingerprinting (bus 0 and 2 joined): the radar learned on bus 2 is shown there only
      can_recv = scc_bus.fingerprint_can_recv(self.can_callbacks[0], self.params.get_bool(scc_bus.PARAM))
      self.CI = get_car(can_recv, self.can_callbacks[1], obd_callback(self.params), alpha_long_allowed, is_release, cached_params)
      self.RI = interfaces[self.CI.CP.carFingerprint].RadarInterface(self.CI.CP)
      self.CP = self.CI.CP

      # continue onto next fingerprinting step in pandad
      self.params.put_bool("FirmwareQueryDone", True, block=True)
    else:
      assert RI is not None
      self.CI, self.CP = CI, CI.CP
      self.RI = RI

    self.CP.alternativeExperience = 0
    openpilot_enabled_toggle = self.params.get_bool("OpenpilotEnabledToggle")
    controller_available = self.CI.CC is not None and openpilot_enabled_toggle and not self.CP.dashcamOnly
    self.CP.passive = not controller_available or self.CP.dashcamOnly
    if self.CP.passive:
      safety_config = structs.CarParams.SafetyConfig()
      safety_config.safetyModel = structs.CarParams.SafetyModel.noOutput
      self.CP.safetyConfigs = [safety_config]

    if self.CP.secOcRequired:
      # Copy user key if available
      try:
        with open("/cache/params/SecOCKey") as f:
          user_key = f.readline().strip()
          if len(user_key) == 32:
            self.params.put("SecOCKey", user_key, block=True)
      except Exception:
        pass

      secoc_key = self.params.get("SecOCKey")
      if secoc_key is not None:
        saved_secoc_key = bytes.fromhex(secoc_key.strip())
        if len(saved_secoc_key) == 16:
          self.CP.secOcKeyAvailable = True
          self.CI.CS.secoc_key = saved_secoc_key
          if controller_available:
            self.CI.CC.secoc_key = saved_secoc_key
        else:
          cloudlog.warning("Saved SecOC key is invalid")

    # s20: where the radar (SCC) really is, seen onroad with the relay closed (s20/controls/scc_bus.py)
    self.scc_bus = scc_bus.SccBusLearner() if scc_bus.applies(self.CP) else None

    # s20: g_blinker MAD buttons (MadModeEnabled): the panda allows steering by cruise MAIN, longitudinal by SET/RES
    self.mad = mad_enabled(self.CP)
    # s20: g_blinker's Cruise panel (s20/navi/params_extra.py CRUISE_KEYS); the panda's brake-release resume is fixed
    # for the drive (AutoResumeFromBrakeRelease at its start)
    try:
      from s20.navi import params_extra
      params_extra.migrate()
      self.cruise_settings = read_settings()
    except Exception:
      self.cruise_settings = {}
    self.mad_brake_resume = bool(self.cruise_settings.get("AutoResumeFromBrakeRelease", 0))
    if self.mad:
      set_safety_flag(self.CP, self.mad_brake_resume)
    self.navi_road_limit, self.navi_x_stop = 0., 0.  # s20: from plannerd's navi hook (params_thread)
    # s20: g_blinker stock HUD turn-by-turn on the M-CAN (McanHudTbt): the panda makes bus 1 live for it
    self.mcan_hud = McanHudSender() if mcan_hud_enabled(self.CP) else None
    if self.mcan_hud is not None:
      set_mcan_safety_flag(self.CP)
    # s20: the stock SCC's set speed by RES+ / SET- (speed cameras, curves, the gas; s20/controls/scc_speed.py)
    self.scc_speed = None
    if scc_speed_supported(self.CP):
      from opendbc.can.packer import CANPacker
      from opendbc.car import Bus
      from opendbc.car.hyundai.values import DBC
      self.scc_speed = SccSpeedSender(self.CP, CANPacker(DBC[self.CP.carFingerprint][Bus.pt]))
    # s20: g_blinker Bluetooth remote (BtRemoteEnabled): its RES/SET/CANCEL/GAP presses join the wheel buttons
    from s20.glb.params import Params as GlbParams
    self.remote_buttons = None
    if GlbParams().get_bool("BtRemoteEnabled"):
      from s20.glb.hud_remote import RemoteButtonSource
      self.remote_buttons = RemoteButtonSource()

    # Write previous route's CarParams
    prev_cp = self.params.get("CarParamsPersistent")
    if prev_cp is not None:
      self.params.put("CarParamsPrevRoute", prev_cp, block=True)

    # Write CarParams for controls and radard
    cp_bytes = self.CP.to_bytes()
    self.params.put("CarParams", cp_bytes, block=True)
    self.params.put("CarParamsCache", cp_bytes)
    self.params.put("CarParamsPersistent", cp_bytes)

    self.v_cruise_helper = VCruiseHelper(self.CP)

    self.is_metric = self.params.get_bool("IsMetric")
    self.mad_long = MadLong(self.is_metric, settings=self.cruise_settings, brake_resume=self.mad_brake_resume)  # s20
    self.initial_cruise_speed = self.params.get("InitialCruiseSpeedKph", return_default=True)

    # card is driven by can recv, expected at 100Hz
    self.rk = Ratekeeper(100, print_delay_threshold=None)

  def _merge_remote_buttons(self, CS) -> None:
    """s20: remote presses look exactly like wheel-button transitions (g_blinker hyundai interface). With openpilot
    longitudinal, the panda starts longitudinal only on a real SET/RES on the car's bus, so a remote RES/SET is used
    only while longitudinal is already on (set speed); CANCEL and GAP always."""
    extra = self.remote_buttons.button_events(allowed=CS.canValid and not CS.buttonEvents)
    if not extra:
      return
    if self.CP.openpilotLongitudinalControl:
      long_on = self.mad_long.long_engaged if self.mad else self.sm['carControl'].enabled
      if not long_on:
        start = (structs.CarState.ButtonEvent.Type.accelCruise, structs.CarState.ButtonEvent.Type.decelCruise)
        extra = [e for e in extra if getattr(e.type, "raw", e.type) not in start]
    if extra:
      CS.buttonEvents = list(CS.buttonEvents) + extra

  def state_update(self) -> tuple[car.CarState, structs.RadarDataT | None]:
    """carState update loop, driven by can"""

    can_strs = messaging.drain_sock_raw(self.can_sock, wait_for_one=True)
    can_list = can_capnp_to_list(can_strs)

    # Update carState from CAN
    CS = self.CI.update(can_list)
    if self.remote_buttons is not None:
      self._merge_remote_buttons(CS)

    # Update radar tracks from CAN
    RD: structs.RadarDataT | None = self.RI.update(can_list)

    self.sm.update(0)

    if self.scc_bus is not None:
      self._scc_bus_update(can_list)

    can_rcv_valid = len(can_strs) > 0

    # Check for CAN timeout
    if not can_rcv_valid:
      self.can_rcv_cum_timeout_counter += 1

    if can_rcv_valid and REPLAY:
      self.can_log_mono_time = messaging.log_from_bytes(can_strs[0]).logMonoTime

    if self.mad and self.CP.openpilotLongitudinalControl:
      # s20: g_blinker buttons: steering (selfdrived) and longitudinal (here, SET/RES) engage separately
      lead = self.sm['radarState'].leadOne
      has_lead = self.sm.alive['radarState'] and lead.present
      lead_mode = (lead.dRel, lead.vLead, lead.aLeadK, lead.radarTrackId) if has_lead else None  # auto driving mode
      lead = (lead.dRel, lead.radar, lead.vRel, lead.vLeadK) if has_lead else None
      traffic = 0  # g_blinker trafficState: 1 signal stop, 2 signal go (selfdrived, s20/controls/signal_stop.py)
      if self.sm.alive['onroadEvents']:
        for e in self.sm['onroadEvents']:
          if e.name == EventName.s20SignalStop:
            traffic = 1
          elif e.name == EventName.s20SignalGo and traffic == 0:
            traffic = 2
      self.mad_long.update(CS, self.sm['carControl'].enabled, lead, lead_mode, traffic, self.navi_x_stop,
                           self.navi_road_limit)
      CS.vCruise = CS.vCruiseCluster = float(self.mad_long.v_cruise_out)
    else:
      self.v_cruise_helper.update_v_cruise(CS, self.sm['carControl'].enabled, self.is_metric)
      if self.sm['carControl'].enabled and not self.CC_prev.enabled:
        # Use CarState w/ buttons from the step selfdrived enables on
        self.v_cruise_helper.initialize_v_cruise(self.CS_prev, self.initial_cruise_speed)

      # TODO: mirror the carState.cruiseState struct?
      CS.vCruise = float(self.v_cruise_helper.v_cruise_kph)
      CS.vCruiseCluster = float(self.v_cruise_helper.v_cruise_cluster_kph)

    return CS, RD

  def _scc_bus_update(self, can_list) -> None:
    """s20: store where the radar is; when it is not where this fingerprint put it, fingerprint again (onroad cycle)"""
    ps = self.sm['pandaStates']
    relay_closed = self.sm.seen['pandaStates'] and len(ps) > 0 and str(ps[0].safetyModel) not in scc_bus.RELAY_OPEN_SAFETY
    bus2 = self.scc_bus.update(can_list, relay_closed)
    if bus2 is None:
      return
    self.params.put_bool(scc_bus.PARAM, bus2)
    if bus2 != bool(self.CP.flags & scc_bus.CAMERA_SCC):
      cloudlog.warning(f"s20: radar (SCC) found on bus {2 if bus2 else 0}, fingerprinting again")
      if not self.sm['carControl'].enabled:
        self.params.put_bool("OnroadCycleRequested", True)

  def state_publish(self, CS: car.CarState, RD: structs.RadarDataT | None):
    """carState and carParams publish loop"""

    # carParams - logged every 50 seconds (> 1 per segment)
    if self.sm.frame % int(50. / DT_CTRL) == 0:
      cp_send = messaging.new_message('carParams')
      cp_send.valid = True
      cp_send.carParams = self.CP
      self.pm.send('carParams', cp_send)

    # s20: MAD state for controlsd (longitudinal gate) and the UI
    mad_send = messaging.new_message('s20Mad')
    mad_send.valid = True
    m = mad_send.s20Mad
    m.enabled = self.mad
    m.mainOn = CS.cruiseState.available
    if self.mad and self.CP.openpilotLongitudinalControl:
      m.longEngaged = self.mad_long.long_engaged
      m.autoResumeArmed = self.mad_long.armed
      m.cruiseGap = self.mad_long.gap
      m.driveMode = self.mad_long.drive_mode_out
      m.driveModeSet = self.mad_long.drive_mode
      m.driveModeAuto = self.mad_long.auto_active
    else:  # stock SCC: it is engaged by itself
      m.longEngaged = CS.cruiseState.enabled
    m.vCruiseKph = float(CS.vCruise)
    self.pm.send('s20Mad', mad_send)

    # publish new carOutput
    co_send = messaging.new_message('carOutput')
    co_send.valid = self.sm.all_checks(['carControl'])
    co_send.carOutput.actuatorsOutput = self.last_actuators_output
    self.pm.send('carOutput', co_send)

    # kick off controlsd step while we actuate the latest carControl packet
    cs_send = messaging.new_message('carState')
    cs_send.valid = CS.canValid
    cs_send.carState = CS
    cs_send.carState.canErrorCounter = self.can_rcv_cum_timeout_counter
    cs_send.carState.cumLagMs = -self.rk.remaining * 1000.
    self.pm.send('carState', cs_send)

    if RD is not None:
      tracks_msg = messaging.new_message('radarTracks')
      # only CAN errors are invalid like carState, selfdrived handles the radar's own errors
      tracks_msg.valid = not RD.errors.canError
      tracks_msg.radarTracks = RD
      self.pm.send('radarTracks', tracks_msg)

  def controls_update(self, CS: car.CarState, CC: car.CarControl):
    """control update loop, driven by carControl"""

    if not self.initialized_prev:
      # Initialize CarInterface, once controls are ready
      # TODO: this can make us miss at least a few cycles when doing an ECU knockout
      self.CI.init(self.CP, *self.can_callbacks)
      # signal pandad to switch to car safety mode
      self.params.put_bool("ControlsReady", True)

    if self.sm.all_alive(['carControl']):
      # send car controls over can
      now_nanos = self.can_log_mono_time if REPLAY else int(time.monotonic() * 1e9)
      self.last_actuators_output, can_sends = self.CI.apply(CC, now_nanos)
      if self.mcan_hud is not None:  # s20: stock HUD turn-by-turn frames on bus 1
        lead = self.sm['radarState'].leadOne
        lead_d = lead.dRel if self.sm.alive['radarState'] and lead.present else None
        events = self.sm['onroadEvents'] if self.sm.alive['onroadEvents'] else None  # signal stop / go text
        can_sends = list(can_sends) + self.mcan_hud.update(CS.vEgo, lead_d, events)
      if self.scc_speed is not None:  # s20: the stock SCC's set speed (CLU11 RES+ / SET- to the radar)
        ics = self.CI.CS
        driver_button = bool(ics.cruise_buttons[-1]) or bool(ics.main_buttons[-1])
        busy = CC.cruiseControl.cancel or CC.cruiseControl.resume
        can_sends = list(can_sends) + self.scc_speed.update(CS, getattr(ics, "clu11", None), driver_button, busy)
      self.pm.send('sendcan', can_list_to_can_capnp(can_sends, msgtype='sendcan', valid=CS.canValid))

      self.CC_prev = CC

  def step(self):
    CS, RD = self.state_update()

    self.state_publish(CS, RD)

    initialized = (not any(e.name == EventName.selfdriveInitializing for e in self.sm['onroadEvents']) and
                   self.sm.seen['onroadEvents'])
    if not self.CP.passive and initialized:
      self.controls_update(CS, self.sm['carControl'])

    self.initialized_prev = initialized
    self.CS_prev = CS

  def params_thread(self, evt):
    n = 0
    while not evt.is_set():
      self.is_metric = self.params.get_bool("IsMetric")
      self.initial_cruise_speed = self.params.get("InitialCruiseSpeedKph", return_default=True)
      self.mad_long.is_metric = self.is_metric  # s20
      if self.mad and self.CP.openpilotLongitudinalControl:  # s20: g_blinker's Cruise panel, the navigation's road limit
        if n % 2 == 0:
          self.navi_road_limit, self.navi_x_stop = read_navi()
        if n % 10 == 0:
          try:
            self.mad_long.set_settings(read_settings())
          except Exception:
            pass
      n += 1
      time.sleep(0.1)

  def card_thread(self):
    e = threading.Event()
    t = threading.Thread(target=self.params_thread, args=(e, ))
    try:
      t.start()
      while True:
        self.step()
        self.rk.monitor_time()
    finally:
      e.set()
      t.join()


def main():
  config_realtime_process(4, Priority.CTRL_HIGH)
  car = Car()
  car.card_thread()


if __name__ == "__main__":
  main()
