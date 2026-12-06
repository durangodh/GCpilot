"""
g_blinker's steering-wheel buttons on master (MadModeEnabled, Genesis DH with the SCC harness and openpilot
longitudinal). Lateral and longitudinal are engaged separately. Longitudinal follows g_blinker's CruiseHelper with its
default settings (CruiseButtonMode 0, AutoResumeFromGas 1, AutoGasResumeGuard 1, AutoResumeFromGasSpeedMode 0,
AutoResumeFromBrakeRelease 0):

  cruise MAIN on   -> steering only (selfdrived), MAIN off -> everything off, auto-resume disarmed
  SET / RES        -> released: also longitudinal (SET: current speed, RES: the highest of the current speed, the
                      speed before the last pause and the last set speed; min 30). While longitudinal: +-1.
                      Held 0.4 s: set speed to the next 10 km/h up / down (from the last set speed, or the current
                      speed when there is none yet), longitudinal on, again every 0.4 s
  CANCEL           -> longitudinal only off, auto-resume disarmed (until SET / RES)
  brake            -> longitudinal paused, steering stays, auto-resume stays armed
  gas (armed)      -> at >= 30 km/h with the wheel < 20 deg, no blinker and no lead closer than max(5 m, 0.8 s):
                      longitudinal resumes at the current speed. Below 30 km/h it pauses longitudinal. Faster than
                      the set speed (> 30 km/h) raises it. A tap (< 0.6 s) while longitudinal: set speed + 5
  brake -> gas     -> longitudinal was on before the brake: when the gas is released within 15 s with a radar lead
                      between max(5 m, 0.8 s) and 60 m (wheel < 20 deg, no blinker) it resumes at the set speed
  steering off     -> longitudinal off (armed stays, as in g_blinker)
  GAP              -> short press: gap 1 -> 2 -> 3 -> 4 -> 1 (PrevCruiseGap, s20/controls/cruise_gap.py), held 1 s:
                      driving mode ECO -> SAFE -> NORM -> FAST -> ECO (S20DriveMode, s20/controls/drive_mode.py; then
                      no gap change, auto mode off for this drive); also with MAIN off or steering off

This class runs in card (100 Hz, it has the buttons and the set speed); controlsd only gates CC.longActive with
`long_engaged` (sent as s20Mad). The panda (opendbc_s20.patch, HyundaiSafetyFlags.S20_MAD) checks the same: MAIN
allows steering, SET/RES longitudinal (armed), brake / CANCEL take longitudinal away, the gas gives it back when armed.
"""
from opendbc.car.structs import car
from openpilot.common.constants import CV
from s20.controls.cruise_gap import next_gap, read_gap, save_gap
from s20.controls.drive_mode import SAFE, AutoSafe, clip_mode, next_mode, read_auto, read_mode, save_mode

ButtonType = car.CarState.ButtonEvent.Type

V_CRUISE_UNSET = 255
SPEED_MIN, SPEED_MAX = 30, 145      # km/h (g_blinker CruiseSpeedMin, V_CRUISE_MAX)
LONG_PRESS = 40                     # frames at 100 Hz (CruiseButtonLongDelay)
PENDING_START = 50                  # a SET/RES release may engage steering first: start long when it comes
GAS_RESUME_KPH = 30                 # AutoGasTokSpeed
GAS_CANCEL_KPH = 30                 # AutoGasCancelSpeed
GAS_TAP_FRAMES = 60                 # quick tap < 0.6 s
GAS_TAP_INCREMENT = 5               # AutoGasTapSpeedIncrement
RESUME_MAX_STEER_DEG = 20.
BRAKE_GAS_RESUME_FRAMES = 1500      # 15 s (BRAKE_GAS_RESUME_WINDOW)
LEAD_RESUME_MAX_M = 60.
GAP_LONG_PRESS = 100                # 1 s at 100 Hz: GAP held steps the driving mode
MODE_READ_FRAMES = 100              # S20DriveMode / S20DriveModeAuto read again once a second (the settings app)
DT = 0.01


class MadLong:
  def __init__(self, is_metric=True, gas_resume=True, gap=None, save=True, drive_mode=None, auto=None):
    self.is_metric = is_metric
    self.gas_resume = gas_resume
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
    self.brake_prev = False
    self.gas_frames = 0
    self.gas_tap_active = False
    self.gas_tap_set_kph = 0.
    self.brake_gas_pending = False
    self.brake_gas_frames = 0

  # ---- helpers
  def _step(self):
    return 1. if self.is_metric else CV.MPH_TO_KPH

  def _big_step(self):
    return 10. if self.is_metric else 5 * CV.MPH_TO_KPH

  def _clip(self, v):
    return float(min(SPEED_MAX, max(SPEED_MIN, round(v, 1))))

  def _set_kph(self):
    """the last set speed, 0 when none"""
    return self.v_cruise_kph if self.v_cruise_kph < V_CRUISE_UNSET else 0.

  def _resume(self):
    self.long_engaged = True
    self.armed = True
    self.brake_gas_pending = False

  def _pause(self, user_cancel):
    if self.long_engaged and SPEED_MIN <= self.v_cruise_kph <= SPEED_MAX:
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

  def _short(self, button, lat_enabled, v_kph):
    if not lat_enabled:
      self.pending = (button, PENDING_START)  # this release may be what engages steering
    elif not self.long_engaged:
      self._start(button, v_kph)
    else:
      sign = 1 if button == ButtonType.accelCruise else -1
      self.v_cruise_kph = self._clip(self.v_cruise_kph + sign * self._step())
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

  @staticmethod
  def _path_clear(CS, v_ego, d_rel, require_lead):
    """g_blinker _resume_path_clear with AutoGasResumeGuard on"""
    if abs(CS.steeringAngleDeg) >= RESUME_MAX_STEER_DEG or CS.leftBlinker or CS.rightBlinker:
      return False
    danger = max(5.0, v_ego * 0.8)
    if require_lead:
      return danger < d_rel <= LEAD_RESUME_MAX_M
    return not 0. < d_rel < danger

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
  def update(self, CS, lat_enabled: bool, lead=None, lead_mode=None):
    """lead: (distance m, radar-matched) of radarState's lead, or None; lead_mode: update_auto's lead"""
    v_kph = (CS.vEgoCluster or CS.vEgo) * CV.MS_TO_KPH
    d_rel, lead_radar = (float(lead[0]), bool(lead[1])) if lead is not None else (0., False)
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
      return

    # buttons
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
          if 0 < self.timers[btype] < LONG_PRESS:
            self._short(btype, lat_enabled, v_kph)
          self.timers[btype] = 0
    for b, t in self.timers.items():
      if t > 0:
        self.timers[b] = t + 1
        if self.timers[b] % LONG_PRESS == 0:
          self._long_press(b, lat_enabled, v_kph)

    # a SET/RES release that engaged steering also starts longitudinal
    if self.pending is not None:
      button, left = self.pending
      if lat_enabled:
        self._start(button, v_kph)
        self.pending = None
      else:
        self.pending = (button, left - 1) if left > 1 else None

    if not lat_enabled:  # g_blinker: longitudinal off, auto-resume stays armed
      self.long_engaged = False
      self.brake_gas_pending = False
      self.gas_frames = 0
      self.gas_tap_active = False
      self.brake_prev = CS.brakePressed
      return

    if self.brake_gas_pending:
      self.brake_gas_frames += 1

    # pedals: the brake first, then the gas, then the gas release (g_blinker's order)
    brake = CS.brakePressed or CS.regenBraking
    if brake:
      if not self.brake_prev:
        resume_after_gas = self.long_engaged and self.armed
        self._pause(user_cancel=False)
        self.brake_gas_pending = resume_after_gas
        self.brake_gas_frames = 0
      self.gas_tap_active = False
    elif CS.gasPressed:
      if self.gas_frames == 0:
        self.gas_tap_active = self.long_engaged
        self.gas_tap_set_kph = self.v_cruise_kph
      self.gas_frames += 1
      if (not self.long_engaged and self.gas_resume and self.armed and v_kph >= GAS_RESUME_KPH and
          self._path_clear(CS, CS.vEgo, d_rel, False)):
        self.v_cruise_kph = self._clip(v_kph)
        self._resume()
      elif self.long_engaged and v_kph < GAS_CANCEL_KPH:
        self._pause(user_cancel=False)
      if v_kph > GAS_RESUME_KPH and v_kph > self._set_kph() > 0.:
        self.v_cruise_kph = self._clip(v_kph)
    elif self.gas_frames > 0:
      if self.gas_frames < GAS_TAP_FRAMES and self.gas_tap_active and self.long_engaged:
        self.v_cruise_kph = self._clip(self.gas_tap_set_kph + GAS_TAP_INCREMENT)
      elif not self.long_engaged and self.brake_gas_pending:
        self.brake_gas_pending = False
        if (self.gas_resume and self.armed and self.brake_gas_frames <= BRAKE_GAS_RESUME_FRAMES and lead_radar and
            self._path_clear(CS, CS.vEgo, d_rel, True)):
          self._resume()
      self.gas_frames = 0
      self.gas_tap_active = False
    self.brake_prev = brake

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


def set_safety_flag(CP) -> None:
  """the panda's MAD check (opendbc_s20.patch): HyundaiSafetyFlags.S20_MAD on the Hyundai safety config"""
  from opendbc.car.hyundai.values import HyundaiFlags, HyundaiSafetyFlags  # noqa: F401
  from opendbc.car.structs import CarParams
  for cfg in CP.safetyConfigs:
    if cfg.safetyModel == CarParams.SafetyModel.hyundaiLegacy:
      cfg.safetyParam |= HyundaiSafetyFlags.S20_MAD.value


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

