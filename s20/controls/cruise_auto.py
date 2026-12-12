"""
carrot's road speed limit set speed (carrot-wip selfdrive/car/cruise.py VCruiseCarrot._auto_speed_up, afc25184a) on the
phone ROM's cruise state (selfdrive/controls/neokii/cruise_state_manager.py), the road limit from the nav app's guide
file (s20navid, s20/navi/speed.py speed_events). Off by default, as carrot (AutoSpeedUptoRoadSpeedLimit 0):

  AutoSpeedUptoRoadSpeedLimit  % of the road limit (0 off): following a radar lead within 60 m going faster than the set
                               speed - 5, the set speed goes up to the road limit x this % (carrot: + 5 km/h a frame
                               at 100 Hz, so at once; the planner's accel limits make the ride). Paused by
                               the brake until the gas is pressed or the car stops.
  AutoRoadSpeedAdjust          when the road limit changes: -1 the set speed becomes the new limit (+ the offset below,
                               or x AutoNaviSpeedSafetyFactor with no offset), 0 kept, 1..100 % of the way down to a
                               lower limit (50: halfway); a higher limit leaves it
  AutoRoadSpeedLimitOffset     km/h over the road limit (-1 off): RES after the brake brings the limit + this back
"""
import time

from s20.navi import params_extra
from s20.navi.speed import GuideReader, speed_events

KEYS = ("AutoSpeedUptoRoadSpeedLimit", "AutoRoadSpeedLimitOffset", "AutoRoadSpeedAdjust", "AutoNaviSpeedSafetyFactor")
SETTINGS_S = 1.0
LEAD_MAX_M = 60.      # carrot: self.d_rel < 60
LEAD_MARGIN_KPH = 5.  # carrot: self.v_lead_kph + 5 > v_cruise_kph
STEP_KPH = 5.         # carrot: v_cruise_kph + 5
STOPPED_MS = 0.1


def read_settings() -> dict:
  return {k: params_extra.get_int(k) for k in KEYS}


class CruiseAuto:
  def __init__(self, settings: dict | None = None, road_limit=None):
    self.fixed = settings is not None  # tests: no params reads
    self.cfg = dict(settings) if settings is not None else read_settings()
    self.last_read = time.monotonic()
    self.guide = GuideReader() if road_limit is None else None
    self.road_limit_fn = road_limit
    self.paused = False
    self.gas_prev = False
    self.limit_last = 30.  # carrot nRoadLimitSpeed_last
    self.limit = 0.

  def road_limit(self) -> float:
    if self.road_limit_fn is not None:
      return float(self.road_limit_fn())
    try:
      return float(speed_events(self.guide.read(), time.time())["road_limit_kph"] or 0.)
    except Exception:
      return 0.

  def res_speed(self) -> float | None:
    """carrot _v_cruise_kph_at_brake: RES brings the road limit + AutoRoadSpeedLimitOffset back (offset > 0)"""
    cfg = self.cfg
    if cfg["AutoSpeedUptoRoadSpeedLimit"] > 0 and cfg["AutoRoadSpeedLimitOffset"] > 0 and self.limit > 0.:
      return self.limit + cfg["AutoRoadSpeedLimitOffset"]
    return None

  def update(self, CS, enabled: bool, set_kph: float, lead_d: float, lead_v_kph: float, now: float | None = None):
    """-> the new set speed (km/h), None: unchanged"""
    now = time.monotonic() if now is None else now
    if not self.fixed and now - self.last_read > SETTINGS_S:
      self.last_read = now
      try:
        self.cfg = read_settings()
      except Exception:
        pass
    cfg = self.cfg
    gas_start = bool(CS.gasPressed) and not self.gas_prev
    self.gas_prev = bool(CS.gasPressed)
    if gas_start or CS.vEgo < STOPPED_MS:
      self.paused = False
    elif CS.brakePressed:
      self.paused = True

    self.limit = limit = self.road_limit()
    road_limit_kph = limit * cfg["AutoSpeedUptoRoadSpeedLimit"] / 100.
    if road_limit_kph < 1.:
      return None
    v = set_kph
    adjust, offset = cfg["AutoRoadSpeedAdjust"], cfg["AutoRoadSpeedLimitOffset"]
    if not self.paused and lead_v_kph + LEAD_MARGIN_KPH > v and v < road_limit_kph and 0. < lead_d < LEAD_MAX_M:
      v = min(v + STEP_KPH, road_limit_kph)
    elif adjust < 0 and limit != self.limit_last:
      v = limit * cfg["AutoNaviSpeedSafetyFactor"] / 100. if offset < 0 else limit + offset
    elif limit < self.limit_last and adjust > 0:
      a = adjust / 100.
      v = min(v, limit * a + v * (1. - a))
    self.limit_last = limit
    return v if enabled and abs(v - set_kph) > 1e-3 else None
