"""
g_blinker's steering-wheel buttons on master (MadModeEnabled, Genesis DH with the SCC harness and openpilot
longitudinal). Lateral and longitudinal are engaged separately. Longitudinal follows g_blinker's CruiseHelper with the
settings of its Cruise panel (s20/navi/params_extra.py CRUISE_KEYS, settings app "크루즈"; defaults as g_blinker):

  cruise MAIN on   -> steering only (selfdrived), MAIN off -> everything off, auto-resume disarmed
  SET / RES        -> released: also longitudinal (SET: current speed, RES: the highest of the current speed, the
                      speed before the last pause and the last set speed; min CruiseSpeedMin). While longitudinal:
                      CruiseButtonMode 0: +-CruiseSpeedUnitBasic / 1: RES up to the next CruiseSpeedUnit step, SET
                      -CruiseSpeedUnit / 2: as 1, SET to the current speed when faster / 3: as 2, RES through the
                      CruiseSpeed1..5 table (CruiseSpeed1 0: the road's limit).
                      Held CruiseButtonLongDelay: set speed to the next 10 km/h up / down (from the last set speed, or
                      the current speed when there is none yet), longitudinal on, again every CruiseButtonLongDelay
  CANCEL           -> longitudinal only off, auto-resume disarmed (until SET / RES)
  brake            -> longitudinal paused, steering stays, auto-resume stays armed
  gas (armed)      -> AutoResumeFromGas 1/2, at >= AutoGasTokSpeed with the wheel < 20 deg (AutoGasResumeGuard: no
                      blinker, no lead closer than max(5 m, 0.8 s)), not at a signal stop: longitudinal resumes at the
                      AutoResumeFromGasSpeedMode speed. Below AutoGasCancelSpeed it pauses longitudinal. Faster than
                      the set speed (> AutoGasTokSpeed) raises it. A tap (< 0.6 s) while longitudinal: set speed +
                      AutoGasTapSpeedIncrement; AutoResumeFromGas 2: a tap also resumes
  brake -> gas     -> longitudinal was on before the brake: when the gas is released within 15 s with a radar lead
                      between max(5 m, 0.8 s) and 60 m (wheel < 20 deg, no blinker) it resumes at the set speed
  brake release    -> AutoResumeFromBrakeRelease (with the panda's S20_MAD_BRAKE_RESUME, set at the drive's start):
                      at >= AutoResumeFromBrakeCarSpeed with a lead beyond AutoResumeFromBrakeReleaseDist, or no lead
                      (or a signal stop that still fits at 2.5 m/s^2 under 70 km/h)
  SccSmootherSyncGasPressed -> while the gas is held (no button) the set speed follows the speed + 3
  road limit       -> AutoRoadSpeedAdjust / AutoRoadSpeedLimitOffset on a change of the navigation's road limit,
                      AutoSpeedUptoRoadSpeedLimit: up to that % of it behind a faster lead (SET held pauses, RES again)
  SpeedFromPCM 1   -> the stock SCC's set speed is taken when it comes on (2: only while openpilot has none)
  steering off     -> longitudinal off (armed stays, as in g_blinker)
  GAP              -> short press: gap 1 -> 2 -> 3 -> 4 -> 1 (PrevCruiseGap, s20/controls/cruise_gap.py), held 1 s:
                      driving mode ECO -> SAFE -> NORM -> FAST -> ECO (S20DriveMode, s20/controls/drive_mode.py; then
                      no gap change, auto mode off for this drive); also with MAIN off or steering off

This class runs in card (100 Hz, it has the buttons and the set speed); controlsd only gates CC.longActive with
`long_engaged` (sent as s20Mad). The panda (opendbc_s20.patch, HyundaiSafetyFlags.S20_MAD) checks the same: MAIN
allows steering, SET/RES longitudinal (armed), brake / CANCEL take longitudinal away, the gas gives it back when armed,
and the brake release too with S20_MAD_BRAKE_RESUME.
"""
from typing import NamedTuple

from opendbc.car.structs import car
from openpilot.common.constants import CV
from s20.controls.cruise_gap import next_gap, read_gap, save_gap
from s20.controls.drive_mode import SAFE, AutoSafe, clip_mode, next_mode, read_auto, read_mode, save_mode

ButtonType = car.CarState.ButtonEvent.Type

V_CRUISE_UNSET = 255
SPEED_MIN, SPEED_MAX = 30, 145      # km/h (g_blinker V_CRUISE_MIN = MIN_SET_SPEED_KPH, V_CRUISE_MAX)
LONG_PRESS = 40                     # frames at 100 Hz (CruiseButtonLongDelay default)
PENDING_START = 50                  # a SET/RES release may engage steering first: start long when it comes
GAS_TAP_S = 0.6                     # quick tap < 0.6 s
RESUME_MAX_STEER_DEG = 20.
BRAKE_GAS_RESUME_S = 15.            # BRAKE_GAS_RESUME_WINDOW
LEAD_RESUME_MAX_M = 60.
BRAKE_RELEASE_SIGNAL_MAX_KPH = 70.  # brake release during a signal stop (aPilot c2/c3 check_brake_cruise_on)
BRAKE_RELEASE_SIGNAL_DECEL = 2.5    # m/s^2, the stop must still fit at this decel
SYNC_MARGIN = 3.0                   # SccSmootherSyncGasPressed: set speed = speed + this
AUTO_SPEED_UP_RATE = 5.0            # km/h per s (longitudinal_limits AUTO_SPEED_UP_RATE_KPH_S)
GAP_LONG_PRESS = 100                # 1 s at 100 Hz: GAP held steps the driving mode
MODE_READ_FRAMES = 100              # S20DriveMode / S20DriveModeAuto read again once a second (the settings app)
DT = 0.01

# g_blinker's Cruise panel defaults (manager.py default_params); card refreshes them from the params (set_settings)
CRUISE_DEFAULTS = {
  "CruiseSpeedMin": 30, "SpeedFromPCM": 2, "AutoGasTokSpeed": 30, "AutoGasCancelSpeed": 30,
  "AutoGasTapSpeedIncrement": 5, "CruiseButtonMode": 0, "CruiseSpeedUnit": 10, "CruiseSpeedUnitBasic": 1,
  "CruiseButtonLongDelay": LONG_PRESS, "CruiseSpeed1": 30, "CruiseSpeed2": 50, "CruiseSpeed3": 70, "CruiseSpeed4": 90,
  "CruiseSpeed5": 110, "AutoSpeedUptoRoadSpeedLimit": 0, "AutoRoadSpeedAdjust": 0, "AutoRoadSpeedLimitOffset": 0,
  "AutoNaviSpeedSafetyFactor": 105, "AutoGasResumeGuard": 1, "SccSmootherSyncGasPressed": 0, "AutoResumeFromGas": 1,
  "AutoResumeFromGasSpeedMode": 0, "AutoResumeFromBrakeRelease": 0, "AutoResumeFromBrakeCarSpeed": 30,
  "AutoResumeFromBrakeReleaseDist": 10,
}


class Lead(NamedTuple):
  """radarState's leadOne (g_blinker get_lead: valid radarState with a lead)"""
  d_rel: float
  radar: bool = False
  v_rel: float = 0.
  v_lead_k: float = 0.


def _lead(lead) -> Lead | None:
  return None if lead is None else Lead(*(float(v) if i != 1 else bool(v) for i, v in enumerate(lead)))


def _clip(v, lo, hi):
  return max(lo, min(hi, v))


class MadLong:
  def __init__(self, is_metric=True, gas_resume=True, gap=None, save=True, drive_mode=None, auto=None, settings=None,
               brake_resume=False):
    self.is_metric = is_metric
    self.cfg = dict(CRUISE_DEFAULTS)
    if not gas_resume:
      self.cfg["AutoResumeFromGas"] = 0
    if settings:
      self.cfg.update(settings)
    self.brake_resume = brake_resume  # the panda allows longitudinal on a brake release (S20_MAD_BRAKE_RESUME, this drive)
    self.gap = read_gap() if gap is None else gap
    self.drive_mode = read_mode() if drive_mode is None else clip_mode(drive_mode)  # the chosen mode
    self.auto_on = read_auto() if auto is None else bool(auto)  # S20DriveModeAuto
    self.auto_held = False            # a mode chosen by hand this drive: auto stays off
    self.auto = AutoSafe()
    self.save = save                  # read / write PrevCruiseGap and S20DriveMode (off in tests)
    self.gap_frames = 0               # GAP held (frames), 0: not pressed
    self.mode_switched = False
    self.mode_frames = 0
    self.long_engaged = False
    self.armed = False                # auto-resume allowed (first SET/RES arms it, CANCEL / MAIN off disarm)
    self.v_cruise_kph = float(V_CRUISE_UNSET)
    self.saved_kph = 0.               # set speed before the last pause, for RES (single use)
    self.timers = {ButtonType.accelCruise: 0, ButtonType.decelCruise: 0}
    self.pending = None               # (button, frames left)
    self.frame = 0
    self.brake_prev = False
    self.gas_frames = 0
    self.gas_pressed_frame = 0
    self.gas_tap_active = False
    self.gas_tap_set_kph = 0.
    self.brake_gas_pending = False
    self.brake_gas_frame = 0
    self.slow_frames = 0              # frames below 20 km/h
    self.is_cruise_enabled = False    # the stock SCC is on (SpeedFromPCM)
    self.d_rel = 0.
    self.lead_speed_kph = 0.
    self.traffic_state = 0            # 1: signal stop, 2: signal go (selfdrived's s20SignalStop / s20SignalGo)
    self.x_stop = 0.                  # the model plan's end (m)
    self.last_road_limit = 0.
    self.pause_auto_speed_up = False

  def set_settings(self, settings: dict):
    """g_blinker reads its Cruise panel every few seconds; card's params thread calls this once a second"""
    self.cfg = dict(CRUISE_DEFAULTS, **settings)

  # ---- helpers
  @property
  def speed_min(self) -> float:
    """g_blinker clip(CruiseSpeedMin, MIN_SET_SPEED_KPH 30, MAX): never under 30"""
    return float(_clip(self.cfg["CruiseSpeedMin"], SPEED_MIN, SPEED_MAX))

  @property
  def long_delay(self) -> int:
    return int(_clip(self.cfg["CruiseButtonLongDelay"], 30, 150))

  def _big_step(self):
    return 10. if self.is_metric else 5 * CV.MPH_TO_KPH

  def _clip(self, v):
    return float(_clip(round(v, 1), self.speed_min, SPEED_MAX))

  def _set_kph(self):
    """the last set speed, 0 when none"""
    return self.v_cruise_kph if self.v_cruise_kph < V_CRUISE_UNSET else 0.

  def _resume(self):
    self.long_engaged = True
    self.armed = True
    self.brake_gas_pending = False

  def _pause(self, user_cancel):
    if self.long_engaged and self.speed_min <= self.v_cruise_kph <= SPEED_MAX:
      self.saved_kph = self.v_cruise_kph
    self.long_engaged = False
    if user_cancel:
      self.armed = False
      self.brake_gas_pending = False

  def _start(self, button, v_kph):
    current = self._clip(v_kph)
    if button == ButtonType.accelCruise:  # RES: back to the last speed, never below the current one
      self.v_cruise_kph = self._clip(max(current, self.saved_kph, self._set_kph()))
    else:  # SET: the current speed
      self.v_cruise_kph = current
    self.saved_kph = 0.
    self._resume()

  def speed_table(self) -> list[float]:
    """CruiseButtonMode 3: CruiseSpeed1..5; CruiseSpeed1 0 is the road's limit (+ offset, or x safety factor when the
    offset is negative), entries at 0 are left out"""
    out = []
    for i in range(1, 6):
      v = float(self.cfg[f"CruiseSpeed{i}"])
      if i == 1 and v <= 0. and self.last_road_limit > 0.:
        offset = float(self.cfg["AutoRoadSpeedLimitOffset"])
        v = self.last_road_limit * self.cfg["AutoNaviSpeedSafetyFactor"] * 0.01 if offset < 0. else self.last_road_limit + offset
      if v > 0.:
        out.append(float(_clip(v, self.speed_min, SPEED_MAX)))
    return sorted(set(out))

  def button_speed(self, speed_kph, button, v_ego):
    """g_blinker apply_button_speed, a short press"""
    mode = int(self.cfg["CruiseButtonMode"])
    unit, basic = float(self.cfg["CruiseSpeedUnit"]), float(self.cfg["CruiseSpeedUnitBasic"])
    if button == ButtonType.accelCruise:
      table = self.speed_table() if mode == 3 else []
      if mode == 3 and table:
        speed_kph = next((v for v in table if v > speed_kph + 0.1), ((speed_kph // unit) + 1) * unit)
      elif mode in (1, 2, 3):
        speed_kph = 30 if speed_kph < 30 else ((speed_kph // unit) + 1) * unit
      else:
        speed_kph += basic if self.is_metric else basic * CV.MPH_TO_KPH
    else:
      current_kph = v_ego * CV.MS_TO_KPH
      if mode in (2, 3) and current_kph > speed_kph + 2:
        speed_kph = current_kph
      else:
        step = unit if mode in (1, 2, 3) else basic
        speed_kph -= step if self.is_metric else step * CV.MPH_TO_KPH
    return self._clip(speed_kph)

  def _short(self, button, lat_enabled, v_kph, v_ego):
    if not lat_enabled:
      self.pending = (button, PENDING_START)  # this release may be what engages steering
    elif not self.long_engaged:
      self._start(button, v_kph)
    else:
      self.v_cruise_kph = self.button_speed(self.v_cruise_kph, button, v_ego)
      self.saved_kph = 0.

  def _long_press(self, button, lat_enabled, v_kph):
    if not lat_enabled:
      return
    # from the last set speed; with none yet (MAIN just on) from the current speed, not from 0 (g_blinker would set
    # 30 km/h at any speed then)
    big, v = self._big_step(), self._set_kph() or v_kph
    if button == ButtonType.accelCruise:
      v = (v // big + 1) * big
    else:
      v = (-(-v // big) - 1) * big
    self.v_cruise_kph = self._clip(v)
    self.saved_kph = 0.
    self._resume()

  def _path_clear(self, CS, v_ego, d_rel, require_lead):
    """g_blinker _resume_path_clear (AutoGasResumeGuard: no blinker, no close lead)"""
    if abs(CS.steeringAngleDeg) >= RESUME_MAX_STEER_DEG:
      return False
    if require_lead or self.cfg["AutoGasResumeGuard"]:
      if CS.leftBlinker or CS.rightBlinker:
        return False
      danger = max(5.0, v_ego * 0.8)
      if require_lead:
        return danger < d_rel <= LEAD_RESUME_MAX_M
      if 0. < d_rel < danger:
        return False
    return True

  def _select_resume_speed(self, v_kph):
    """g_blinker _select_resume_speed (AutoResumeFromGasSpeedMode)"""
    current = self._clip(v_kph)
    backup = self.saved_kph if self.speed_min <= self.saved_kph <= SPEED_MAX else current
    mode = int(self.cfg["AutoResumeFromGasSpeedMode"])
    if mode == 1:
      selected = backup
    elif mode == 2:
      selected = backup if 0. < self.d_rel < LEAD_RESUME_MAX_M and self.lead_speed_kph >= current else current
    elif mode == 3:
      selected = backup if self.x_stop > 60. and self.gas_frames * DT > 1.0 else current
    else:
      selected = current
    self.v_cruise_kph = self._clip(selected)
    if selected == backup:
      self.saved_kph = 0.

  def _update_gap(self, CS):
    """g_blinker sync_physical_gap / select_software_gap"""
    for be in CS.buttonEvents:
      if getattr(be.type, "raw", be.type) != ButtonType.gapAdjustCruise:
        continue
      if be.pressed:
        self.gap_frames, self.mode_switched = 1, False
      elif self.gap_frames > 0:
        if not self.mode_switched:
          self.gap = next_gap(self.gap)
          if self.save:
            save_gap(self.gap)
        self.gap_frames, self.mode_switched = 0, False
    if self.gap_frames > 0:
      self.gap_frames += 1
      if self.gap_frames >= GAP_LONG_PRESS and not self.mode_switched:
        self.mode_switched = True
        # auto in SAFE: the step starts from what the screen shows
        self.drive_mode = next_mode(self.drive_mode_out)
        self.auto_held = True
        if self.save:
          save_mode(self.drive_mode)
    elif self.save:
      self.mode_frames += 1
      if self.mode_frames >= MODE_READ_FRAMES:
        self.mode_frames = 0
        mode = read_mode()
        if mode != self.drive_mode:   # chosen in the settings app
          self.drive_mode, self.auto_held = mode, True
        self.set_auto(read_auto())

  def set_auto(self, on: bool):
    """S20DriveModeAuto; turning it on again ends a hand-chosen mode's hold"""
    if on and not self.auto_on:
      self.auto_held = False
    if not on:
      self.auto.reset()
    self.auto_on = on

  @property
  def auto_active(self) -> bool:
    return self.auto_on and not self.auto_held

  @property
  def drive_mode_out(self) -> int:
    """the mode in effect: SAFE while auto finds stopping / slow traffic, else the chosen one"""
    return SAFE if self.auto_active and self.auto.safe else self.drive_mode

  def update_auto(self, v_ego: float, lead):
    """lead: (dRel, vLead, aLeadK, radarTrackId) of radarState's lead, or None"""
    if self.auto_active:
      self.auto.update(v_ego, lead, DT)
    elif self.auto.safe:
      self.auto.reset()

  # ---- 100 Hz
  def update(self, CS, lat_enabled: bool, lead=None, lead_mode=None, traffic_state: int = 0, x_stop: float = 0.,
             road_limit: float = 0.):
    """lead: (distance m, radar-matched[, vRel m/s, vLeadK m/s]) of radarState's lead, or None; lead_mode:
    update_auto's lead; traffic_state: 1 signal stop / 2 signal go; x_stop: the model plan's end (m); road_limit:
    the navigation's road speed limit (km/h, 0 none)"""
    self.frame += 1
    v_kph = (CS.vEgoCluster or CS.vEgo) * CV.MS_TO_KPH
    lead = _lead(lead)
    self.d_rel = lead.d_rel if lead is not None else 0.
    self.lead_speed_kph = v_kph + (lead.v_rel if lead is not None else 0.) * CV.MS_TO_KPH
    self.traffic_state, self.x_stop = int(traffic_state), float(x_stop)
    self._update_gap(CS)
    self.update_auto(CS.vEgo, lead_mode)

    if not CS.cruiseState.available:  # MAIN off: a new start
      self.long_engaged = False
      self.armed = False
      self.brake_gas_pending = False
      self.v_cruise_kph = float(V_CRUISE_UNSET)
      self.pending = None
      self.timers = dict.fromkeys(self.timers, 0)
      self.brake_prev = CS.brakePressed
      self.gas_frames = 0
      self.is_cruise_enabled = False
      self.last_road_limit = float(road_limit)
      return

    self._stock_scc(CS, lat_enabled)
    self._buttons(CS, lat_enabled, v_kph)
    if lat_enabled:
      self._pedals(CS, lead, v_kph)
    else:  # g_blinker: longitudinal off, auto-resume stays armed
      self.long_engaged = False
      self.brake_gas_pending = False
      self.gas_frames = 0
      self.gas_tap_active = False
      self.brake_prev = CS.brakePressed or CS.regenBraking
    self.slow_frames = self.slow_frames + 1 if v_kph < 20. else 0
    self._sync_gas(CS, v_kph)
    self._road_speed(lead, road_limit)

  def _stock_scc(self, CS, lat_enabled):
    """g_blinker update_cruise_speed: the stock SCC's set speed (SpeedFromPCM) and the speed when it goes off"""
    car_set = round(CS.cruiseState.speed * CV.MS_TO_KPH, 1)  # VSetDis in whole km/h (float32 in carState)
    if CS.cruiseState.enabled and 0.5 < car_set < 200.:  # VSetDis 255: none
      if (self.cfg["SpeedFromPCM"] == 1 and (not lat_enabled or not self.is_cruise_enabled)) or \
         not 0. < self.v_cruise_kph <= SPEED_MAX:
        self.v_cruise_kph = float(car_set)
      self.is_cruise_enabled = True
    elif self.is_cruise_enabled:
      self.is_cruise_enabled = False
      if self.speed_min <= self.v_cruise_kph <= SPEED_MAX:
        self.saved_kph = self.v_cruise_kph

  def _buttons(self, CS, lat_enabled, v_kph):
    delay = self.long_delay
    for be in CS.buttonEvents:
      btype = getattr(be.type, "raw", be.type)  # capnp enum -> int
      if btype == ButtonType.cancel and be.pressed:
        self._pause(user_cancel=True)
        self.pending = None
        self.timers = dict.fromkeys(self.timers, 0)
      elif btype in self.timers:
        if be.pressed:
          self.timers = dict.fromkeys(self.timers, 0)
          self.timers[btype] = 1
        else:
          if 0 < self.timers[btype] < delay:
            self._short(btype, lat_enabled, v_kph, CS.vEgo)
          self.timers[btype] = 0
    for b, t in self.timers.items():
      if t > 0:
        self.timers[b] = t + 1
        if self.timers[b] % delay == 0:
          self._long_press(b, lat_enabled, v_kph)

    # a SET/RES release that engaged steering also starts longitudinal
    if self.pending is not None:
      button, left = self.pending
      if lat_enabled:
        self._start(button, v_kph)
        self.pending = None
      else:
        self.pending = (button, left - 1) if left > 1 else None

  def _pedals(self, CS, lead, v_kph):
    """g_blinker _update_pedal_cruise: the brake first, then the gas, then the gas release, then the brake release"""
    cfg = self.cfg
    tok, cancel = float(cfg["AutoGasTokSpeed"]), float(cfg["AutoGasCancelSpeed"])
    brake = CS.brakePressed or CS.regenBraking
    if brake:
      if not self.brake_prev:
        resume_after_gas = self.long_engaged and self.armed
        self.brake_gas_pending = False
        self._pause(user_cancel=False)
        if resume_after_gas:
          self.brake_gas_pending = True
          self.brake_gas_frame = self.frame
      self.gas_tap_active = False
    elif CS.gasPressed:
      if self.gas_frames == 0:
        # a pedal departure from a signal stop is not a set speed command
        self.gas_tap_active = self.long_engaged and self.traffic_state != 1
        self.gas_tap_set_kph = self.v_cruise_kph
      self.gas_frames += 1
      self.gas_pressed_frame = self.frame
      if (not self.long_engaged and cfg["AutoResumeFromGas"] > 0 and self.armed and self.traffic_state != 1 and
          self._path_clear(CS, CS.vEgo, self.d_rel, False) and v_kph >= tok):
        self._select_resume_speed(v_kph)
        self._resume()
      elif self.long_engaged and 0. < cancel and v_kph < cancel:
        self._pause(user_cancel=False)
      if v_kph > tok and v_kph > self._set_kph() > 0.:
        self.v_cruise_kph = self._clip(v_kph)
    elif self.gas_frames > 0:
      quick = self.gas_frames * DT < GAS_TAP_S
      if quick and self.gas_tap_active and self.long_engaged and cfg["AutoGasTapSpeedIncrement"] > 0:
        self.v_cruise_kph = self._clip(self.gas_tap_set_kph + cfg["AutoGasTapSpeedIncrement"])
      elif (quick and cfg["AutoResumeFromGas"] > 1 and not self.long_engaged and self.armed and v_kph >= tok and
            self._path_clear(CS, CS.vEgo, self.d_rel, False)):
        self._select_resume_speed(v_kph)
        self._resume()
      elif not self.long_engaged:
        self._resume_after_brake_gas(CS, lead)
      self.gas_frames = 0
      self.gas_tap_active = False
    elif self.brake_prev:
      self._brake_release(CS, v_kph)
    self.brake_prev = brake

  def _resume_after_brake_gas(self, CS, lead):
    """g_blinker _resume_after_brake_gas_release: one shot, within 15 s of the brake, a radar lead with room"""
    if not self.brake_gas_pending:
      return
    self.brake_gas_pending = False
    age = (self.frame - self.brake_gas_frame) * DT
    d_rel = lead.d_rel if lead is not None and lead.radar else 0.
    configured = self.cfg["AutoResumeFromGas"] > 0 or self.cfg["AutoResumeFromBrakeRelease"]
    if (configured and self.armed and not CS.brakePressed and 0. <= age <= BRAKE_GAS_RESUME_S and
        self._path_clear(CS, CS.vEgo, d_rel, True)):
      self._resume()

  def _brake_release(self, CS, v_kph):
    """g_blinker _brake_release_resume (AutoResumeFromBrakeRelease; the panda must allow it: S20_MAD_BRAKE_RESUME)"""
    cfg = self.cfg
    if not self.armed or not (cfg["AutoResumeFromBrakeRelease"] and self.brake_resume):
      return
    if abs(CS.steeringAngleDeg) >= RESUME_MAX_STEER_DEG:
      return
    car_speed, dist = float(cfg["AutoResumeFromBrakeCarSpeed"]), float(cfg["AutoResumeFromBrakeReleaseDist"])
    if v_kph < car_speed:  # with or without a lead (g_blinker 2026-10-06)
      return
    blinker = CS.leftBlinker or CS.rightBlinker
    d_rel = self.d_rel
    if v_kph < cfg["AutoGasTokSpeed"]:
      gas_wait = 5.0 if self.slow_frames * DT > 10.0 else 0.0
      if (self.frame - self.gas_pressed_frame) * DT < gas_wait:
        return
      if 0. < d_rel < 20. and blinker:
        return
      if d_rel >= dist > 0.:
        self._resume()
      elif d_rel <= 0. and self.traffic_state == 1 and not blinker:
        self._resume()
    elif d_rel > dist > 0.:
      self._select_resume_speed(v_kph)
      self._resume()
    elif d_rel <= 0. and self.traffic_state == 1:
      # braked toward a detected signal stop: hand it back only under 70 km/h when a 2.5 m/s^2 stop still fits
      v = v_kph * CV.KPH_TO_MS
      if v_kph < BRAKE_RELEASE_SIGNAL_MAX_KPH and v ** 2 / (2.0 * BRAKE_RELEASE_SIGNAL_DECEL) < self.x_stop:
        self._resume()
    elif d_rel <= 0. and v_kph >= car_speed > 0.:
      self._select_resume_speed(v_kph)
      self._resume()

  def _button_held(self) -> bool:
    return any(t > 0 for t in self.timers.values()) or self.gap_frames > 0

  def _sync_gas(self, CS, v_kph):
    """g_blinker sync_gas_speed (SccSmootherSyncGasPressed): while the gas is held and no button, set = speed + 3"""
    if not (self.cfg["SccSmootherSyncGasPressed"] and CS.gasPressed and not self._button_held()):
      return
    if not (CS.cruiseState.enabled or self.long_engaged):
      return
    clu = int(v_kph)
    if clu + SYNC_MARGIN <= int(self._set_kph()):
      return
    self.v_cruise_kph = float(_clip(clu + SYNC_MARGIN, int(self.speed_min), SPEED_MAX))

  def _road_speed(self, lead, road_limit):
    """g_blinker auto_speed_up: AutoRoadSpeedAdjust / AutoRoadSpeedLimitOffset on a change of the road's limit,
    AutoSpeedUptoRoadSpeedLimit behind a faster lead"""
    road_limit = float(road_limit)
    if road_limit <= 0.:
      self.last_road_limit = road_limit
      return
    if self.timers[ButtonType.decelCruise] > 0:
      self.pause_auto_speed_up = True
    elif self.timers[ButtonType.accelCruise] > 0:
      self.pause_auto_speed_up = False
    set_kph = self._set_kph()
    if set_kph <= 0.:
      self.last_road_limit = road_limit
      return
    cfg = self.cfg
    if self.last_road_limit > 0. and road_limit != self.last_road_limit:
      adjust, offset = cfg["AutoRoadSpeedAdjust"] * 0.01, float(cfg["AutoRoadSpeedLimitOffset"])
      if adjust < 0.:
        set_kph = road_limit * cfg["AutoNaviSpeedSafetyFactor"] * 0.01 if offset < 0. else road_limit + offset
      elif road_limit < self.last_road_limit and adjust > 0.:
        set_kph = min(set_kph, road_limit * adjust + set_kph * (1.0 - adjust))
      set_kph = float(_clip(set_kph, self.speed_min, SPEED_MAX))
      self.v_cruise_kph = set_kph
    self.last_road_limit = road_limit
    up_to = float(_clip(road_limit * cfg["AutoSpeedUptoRoadSpeedLimit"] * 0.01, 0., SPEED_MAX))
    if self.pause_auto_speed_up or up_to < 1. or lead is None:
      return
    if lead.v_lead_k * CV.MS_TO_KPH + 5 > set_kph and set_kph < up_to and lead.d_rel < LEAD_RESUME_MAX_M:
      self.v_cruise_kph = min(set_kph + AUTO_SPEED_UP_RATE * DT, up_to, float(SPEED_MAX))

  @property
  def v_cruise_out(self) -> float:
    """set speed for carState.vCruise: none shown until longitudinal is engaged (g_blinker)"""
    return self.v_cruise_kph if self.long_engaged else float(V_CRUISE_UNSET)


def mad_supported(CP) -> bool:
  """the Genesis DH (legacy Hyundai) with the SCC harness: MAIN comes from the radar on bus 2, as the panda checks it"""
  try:
    from opendbc.car.hyundai.values import HyundaiFlags
  except ImportError:
    return False
  return (CP.brand == "hyundai" and not CP.passive and bool(CP.flags & HyundaiFlags.LEGACY) and
          bool(CP.flags & HyundaiFlags.CAMERA_SCC))


def mad_enabled(CP) -> bool:
  """always on where supported (no setting, g_blinker MadModeEnabled 1)"""
  return mad_supported(CP)


def set_safety_flag(CP, brake_resume: bool = False) -> None:
  """the panda's MAD check (opendbc_s20.patch): HyundaiSafetyFlags.S20_MAD on the Hyundai safety config;
  brake_resume (AutoResumeFromBrakeRelease at the drive's start): S20_MAD_BRAKE_RESUME, the brake release may allow
  longitudinal again"""
  from opendbc.car.hyundai.values import HyundaiFlags, HyundaiSafetyFlags  # noqa: F401
  from opendbc.car.structs import CarParams
  for cfg in CP.safetyConfigs:
    if cfg.safetyModel == CarParams.SafetyModel.hyundaiLegacy:
      cfg.safetyParam |= HyundaiSafetyFlags.S20_MAD.value
      if brake_resume:
        cfg.safetyParam |= HyundaiSafetyFlags.S20_MAD_BRAKE_RESUME.value


def mad_brake_resume_in_car_params(CP) -> bool:
  """the panda allows a brake release to give longitudinal back this drive"""
  try:
    from opendbc.car.hyundai.values import HyundaiSafetyFlags
  except ImportError:
    return False
  return any(cfg.safetyParam & HyundaiSafetyFlags.S20_MAD_BRAKE_RESUME.value for cfg in CP.safetyConfigs)


def read_settings() -> dict:
  """g_blinker's Cruise panel (plain param files, s20/navi/params_extra.py)"""
  from s20.navi import params_extra
  return params_extra.cruise_values()


NAVI_MAX_AGE = 2.0  # s


def read_navi(path: str | None = None, now: float | None = None) -> tuple[float, float]:
  """(road speed limit km/h, the model plan's end m) as plannerd's navi hook writes them (/dev/shm/s20navi_ctrl.json),
  (0, 0) when missing or old"""
  import json, os, time
  path = path or os.path.join(os.getenv("S20_NAVI_DIR", "/dev/shm"), "s20navi_ctrl.json")
  try:
    with open(path) as f:
      d = json.load(f)
  except (OSError, ValueError):
    return 0., 0.
  now = time.time() if now is None else now
  if now - float(d.get("t", 0.)) > NAVI_MAX_AGE:
    return 0., 0.
  try:
    return float(d.get("road_limit_kph") or 0.), float(d.get("x_stop") or 0.)
  except (TypeError, ValueError):
    return 0., 0.


def mad_in_car_params(CP) -> bool:
  """card turned MAD on for this drive (the panda flag is the authority, so every process agrees)"""
  try:
    from opendbc.car.hyundai.values import HyundaiSafetyFlags
  except ImportError:
    return False
  return any(cfg.safetyParam & HyundaiSafetyFlags.S20_MAD.value for cfg in CP.safetyConfigs)


REVERSE_REENGAGE_KPH = 5.


class MadEvents:
  """selfdrived side of MAD (g_blinker controlsd / interface):
  - cruise MAIN rising edge engages steering; MAIN off disengages everything (master's wrongCarMode)
  - CANCEL and the brake do not disengage (they pause longitudinal in card); a stock SCC turning off neither
  - steering engages and stays with any gear but R, the seatbelt off, a door open, or the brake held at a stop
    (g_blinker's car events have none of these: no "gear not D", no "release the brake first"); reverse, the
    parking brake, ESC off, MAIN off and the steering faults still act as in g_blinker
  - the GAP button is card's (MadLong); a new gap from card shows the gap alert, a new driving mode its alert
  - engaged before reverse: steering re-engages once back in D at 5 km/h with MAIN on"""
  def __init__(self):
    from openpilot.cereal import log
    E = log.OnroadEvent.EventName
    self.E = E
    self.drop = {E.buttonCancel, E.pcmDisable,
                 # master's car events g_blinker does not have (they block or drop the steering engagement)
                 E.doorOpen, E.seatbeltNotLatched, E.wrongGear, E.preEnableStandstill, E.brakeHold}
    self.reverse_pending = False
    self.gap_prev = 0
    self.mode_prev = 0
    self.auto_prev = False

  def filter_car_events(self, events):
    return [e for e in events if e.name.raw not in self.drop]

  def update(self, CS, CS_prev, enabled: bool, gap: int = 0, mode: int = 0, auto: bool = False):
    """-> events to add (gap / mode: card's cruise gap / chosen driving mode, 0 when not known; auto: auto mode on)"""
    from opendbc.car.structs import car
    GearShifter = car.CarState.GearShifter
    out = []
    main, main_prev = CS.cruiseState.available, CS_prev.cruiseState.available
    if main and not main_prev and not enabled:
      out.append(self.E.buttonEnable)

    # reverse re-engage (steering only)
    cancel = any(getattr(b.type, "raw", b.type) == ButtonType.cancel and b.pressed for b in CS.buttonEvents)
    if cancel or CS.gearShifter == GearShifter.park or not main:
      self.reverse_pending = False
    elif CS.gearShifter == GearShifter.reverse:
      if enabled:
        self.reverse_pending = True
    elif (self.reverse_pending and CS.gearShifter == GearShifter.drive and not enabled and
          CS.vEgo * CV.MS_TO_KPH >= REVERSE_REENGAGE_KPH):
      out.append(self.E.buttonEnable)
      self.reverse_pending = False

    if gap and self.gap_prev and gap != self.gap_prev:
      out.append(self.E.personalityChanged)
    if gap:
      self.gap_prev = gap
    # a mode chosen (also the same one again, which ends auto); auto's own switches are silent
    if mode and self.mode_prev and (mode != self.mode_prev or (self.auto_prev and not auto)):
      out.append(self.E.s20DriveMode)
    if mode:
      self.mode_prev, self.auto_prev = mode, auto
    return out

