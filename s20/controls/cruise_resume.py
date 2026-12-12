"""
Cruise auto-resume on the phone ROM (SCC on bus 2 + "openpilot controls cruise state"), g_blinker's three pedal
resumes (CruiseHelper _update_pedal_cruise, as s20_dev's s20/controls/mad.py), on top of the ROM's own cruise state
(selfdrive/controls/neokii/cruise_state_manager.py: SET / RES start it, the brake and CANCEL end it):

  gas            AutoResumeFromGas 1: while the gas is held at >= AutoGasTokSpeed with the wheel under 20 deg
                 (AutoGasResumeGuard: no blinker, no lead closer than max(5 m, 0.8 s)), cruise comes back at the
                 AutoResumeFromGasSpeedMode speed (0 the current speed, 1 the set speed before the brake, 2 that set
                 speed when following a lead at least as fast within 60 m). AutoResumeFromGas 2: a quick tap
                 (< 0.6 s) brings it back too.
  gas tap        AutoGasTapSpeedIncrement (0 off): with cruise on, a quick gas tap (< 0.6 s, pressed while moving and
                 cruise still on at the release) sets the set speed to the one at the press + this many km/h
                 (g_blinker's gas_tap_cruise_active / gas_tap_set_speed_kph).
  brake -> gas   cruise was on before the brake: when the gas is released within 15 s with a radar lead between
                 max(5 m, 0.8 s) and 60 m (wheel under 20 deg, no blinker), it comes back at the set speed.
  brake release  AutoResumeFromBrakeRelease (off by default): at >= AutoResumeFromBrakeCarSpeed with a lead beyond
                 AutoResumeFromBrakeReleaseDist, or no lead, it comes back at the AutoResumeFromGasSpeedMode speed.

  lead near    AutoCruiseOnLead (off by default; carrot cruise.py "Cruise on (fcw)" / "Cruise on (fcw dist)", which
                 carrot runs with its AutoCruiseControl): with cruise off and both pedals released while moving, a
                 radar lead that ego could not stop behind at 1.5 m/s^2 with 4 m to spare (lead distance - v_ego^2 / 3
                 - v_rel^2 / 3 < 4 m), or one closer than CruiseOnDist (cm, carrot's 400), brings cruise back at the
                 set speed or the speed now, whichever is higher (wheel under 70 deg).

Only after cruise was started by SET / RES in this drive (armed); CANCEL and cruise main off disarm it. As before
carrot's signal stop came, g_blinker's signal-stop exceptions and speed mode 3 (the model's stop point) are left out: mode 3
acts as 0.
"""
import time

from s20.navi import params_extra

KEYS = ("AutoResumeFromGas", "AutoResumeFromGasSpeedMode", "AutoGasTokSpeed", "AutoGasResumeGuard",
        "AutoGasTapSpeedIncrement", "AutoResumeFromBrakeRelease", "AutoResumeFromBrakeCarSpeed", "AutoResumeFromBrakeReleaseDist",
        "AutoCruiseOnLead", "CruiseOnDist")
SPEED_MIN, SPEED_MAX = 5., 145.  # km/h, the set speed range (cruise_state_manager V_CRUISE_MIN_CRUISE_STATE .. V_CRUISE_MAX)
RESUME_MAX_STEER_DEG = 20.
GAS_TAP_S = 0.6
STANDSTILL_MS = 0.3
BRAKE_GAS_RESUME_S = 15.
# carrot cruise.py _check_safe_stop(CS, 4): stopping at 1.5 m/s^2, 4 m to spare; no cruise on past 70 deg of wheel
LEAD_ON_DECEL, LEAD_ON_SPARE_M, LEAD_ON_MAX_STEER_DEG, LEAD_ON_MIN_MS = 1.5, 4.0, 70., 0.02
LEAD_RESUME_MAX_M = 60.
SETTINGS_S = 1.0


def read_settings() -> dict:
  return {k: params_extra.get_int(k) for k in KEYS}


class CruiseResume:
  def __init__(self, settings: dict | None = None):
    self.fixed = settings is not None  # tests: no params reads
    self.cfg = dict(settings) if settings is not None else read_settings()
    self.last_read = time.monotonic()
    self.armed = False
    self.brake_prev = False
    self.gas_start = None             # when the gas was pressed (s), None: not pressed
    self.tap_kph = 0.                 # the set speed when the gas was pressed with cruise on, 0: no tap
    self.brake_gas_pending = False
    self.brake_gas_time = 0.
    self.saved_kph = 0.               # the set speed before the brake
    self.lead_d = 0.                  # radar lead distance (m), 0: none
    self.lead_v_kph = 0.

  def arm(self):
    """cruise started by SET / RES"""
    self.armed = True

  def disarm(self):
    """CANCEL, cruise main off"""
    self.armed = False
    self.brake_gas_pending = False

  def set_lead(self, d_rel: float | None, v_lead_kph: float = 0.):
    self.lead_d = float(d_rel) if d_rel is not None and d_rel > 0. else 0.
    self.lead_v_kph = float(v_lead_kph)

  def _clip(self, v):
    return max(SPEED_MIN, min(SPEED_MAX, v))

  def _path_clear(self, CS, v_ego, require_lead):
    """g_blinker _resume_path_clear"""
    if abs(CS.steeringAngleDeg) >= RESUME_MAX_STEER_DEG:
      return False
    if require_lead or self.cfg["AutoGasResumeGuard"]:
      if CS.leftBlinker or CS.rightBlinker:
        return False
      danger = max(5.0, v_ego * 0.8)
      if require_lead:
        return danger < self.lead_d <= LEAD_RESUME_MAX_M
      if 0. < self.lead_d < danger:
        return False
    return True

  def _resume_speed(self, v_kph, set_kph):
    """g_blinker _select_resume_speed (AutoResumeFromGasSpeedMode; 3 acts as 0 here)"""
    current = self._clip(v_kph)
    backup = self.saved_kph if SPEED_MIN <= self.saved_kph <= SPEED_MAX else (set_kph if SPEED_MIN <= set_kph <= SPEED_MAX else current)
    mode = int(self.cfg["AutoResumeFromGasSpeedMode"])
    if mode == 1:
      return self._clip(backup)
    if mode == 2 and 0. < self.lead_d < LEAD_RESUME_MAX_M and self.lead_v_kph >= current:
      return self._clip(backup)
    return current

  def update(self, CS, enabled: bool, set_kph: float, now: float | None = None) -> float | None:
    """call before the brake turns cruise off; -> the set speed (km/h) to resume at, None: no resume"""
    now = time.monotonic() if now is None else now
    if not self.fixed and now - self.last_read > SETTINGS_S:
      self.last_read = now
      try:
        self.cfg = read_settings()
      except Exception:
        pass
    cfg = self.cfg
    v_kph = CS.vEgoCluster * 3.6 if CS.vEgoCluster > 0. else CS.vEgo * 3.6
    tok = float(cfg["AutoGasTokSpeed"])
    brake = bool(CS.brakePressed)
    out = None

    if brake:
      if not self.brake_prev:
        self.brake_gas_pending = enabled and self.armed
        self.brake_gas_time = now
        if enabled and SPEED_MIN <= set_kph <= SPEED_MAX:
          self.saved_kph = set_kph
      self.gas_start = None
      self.tap_kph = 0.
    elif CS.gasPressed:
      if self.gas_start is None:
        self.gas_start = now
        # g_blinker: a pedal departure from a stop is not a cruise speed command
        self.tap_kph = float(round(set_kph)) if enabled and CS.vEgo > STANDSTILL_MS else 0.
      if (not enabled and cfg["AutoResumeFromGas"] > 0 and self.armed and v_kph >= tok and
          self._path_clear(CS, CS.vEgo, False)):
        out = self._resume_speed(v_kph, set_kph)
    elif self.gas_start is not None:
      quick = now - self.gas_start < GAS_TAP_S
      self.gas_start = None
      tap_kph, self.tap_kph = self.tap_kph, 0.
      inc = float(cfg["AutoGasTapSpeedIncrement"])
      if quick and enabled and tap_kph > 0. and inc > 0.:
        self.brake_prev = brake
        return self._clip(tap_kph + inc)
      if (quick and cfg["AutoResumeFromGas"] > 1 and not enabled and self.armed and v_kph >= tok and
          self._path_clear(CS, CS.vEgo, False)):
        out = self._resume_speed(v_kph, set_kph)
      elif not enabled and self.brake_gas_pending:
        out = self._after_brake_gas(CS, now, set_kph)
    elif self.brake_prev and not enabled:
      out = self._brake_release(CS, v_kph, set_kph)
    elif not enabled:
      out = self._lead_cruise_on(CS, v_kph, set_kph)
    self.brake_prev = brake

    if out is not None:
      self.brake_gas_pending = False
      self.saved_kph = 0.
    return out

  def _after_brake_gas(self, CS, now, set_kph):
    """g_blinker _resume_after_brake_gas_release: one shot, within 15 s of the brake, a radar lead with room"""
    self.brake_gas_pending = False
    configured = self.cfg["AutoResumeFromGas"] > 0 or self.cfg["AutoResumeFromBrakeRelease"]
    if (configured and self.armed and 0. <= now - self.brake_gas_time <= BRAKE_GAS_RESUME_S and
        self._path_clear(CS, CS.vEgo, True)):
      return self._clip(self.saved_kph if self.saved_kph > 0. else set_kph)
    return None

  def _lead_cruise_on(self, CS, v_kph, set_kph):
    """carrot cruise.py: both pedals released, cruise off, moving, closing on a radar lead"""
    cfg = self.cfg
    if not self.armed or not cfg.get("AutoCruiseOnLead", 0) or self.lead_d <= 0. or CS.vEgo <= LEAD_ON_MIN_MS:
      return None
    if abs(CS.steeringAngleDeg) > LEAD_ON_MAX_STEER_DEG:
      return None
    v_rel = self.lead_v_kph / 3.6 - CS.vEgo
    d_final = self.lead_d - CS.vEgo ** 2 / (2 * LEAD_ON_DECEL) - v_rel ** 2 / (2 * LEAD_ON_DECEL)
    if d_final < LEAD_ON_SPARE_M or self.lead_d < cfg.get("CruiseOnDist", 0) / 100.:
      return self._clip(max(set_kph, v_kph))
    return None

  def _brake_release(self, CS, v_kph, set_kph):
    """g_blinker _brake_release_resume (AutoResumeFromBrakeRelease), without its signal-stop cases"""
    cfg = self.cfg
    if not self.armed or not cfg["AutoResumeFromBrakeRelease"]:
      return None
    if abs(CS.steeringAngleDeg) >= RESUME_MAX_STEER_DEG:
      return None
    car_speed, dist = float(cfg["AutoResumeFromBrakeCarSpeed"]), float(cfg["AutoResumeFromBrakeReleaseDist"])
    if v_kph < car_speed:
      return None
    blinker = CS.leftBlinker or CS.rightBlinker
    if v_kph < cfg["AutoGasTokSpeed"]:
      if 0. < self.lead_d < 20. and blinker:
        return None
      if self.lead_d >= dist > 0.:
        return self._clip(self.saved_kph if self.saved_kph > 0. else set_kph)
      return None
    if self.lead_d > dist > 0. or self.lead_d <= 0.:
      return self._resume_speed(v_kph, set_kph)
    return None
