"""
g_blinker's route-curve decel (cruise_helper.py, 2026-11-21), as a speed cap for the S20 planner hook
(s20/navi/planner_hook.py); the turn slowdown is the reference's auto turn control (s20/navi/atc.py):
  - route curve: CurveSpeedMode (nTune, Curve: 0 basic, 1 model, 2 model + map, 3 map):
    cached_map_curve_speed_kph(MapTurnSpeedFactor, AutoCurveSpeedLowerLimit, AutoCurveSpeedDecelRate) from the route
    polyline ("route"). 3: always while the route guides; 2: only within MAP_NEAR_TURN_M before or after a maneuver
    (turn, U-turn, fork, rotary, tollgate, destination); 0 / 1: no route curve.
    map_ok tells whether the route gave a curve speed this cycle (a fresh route polyline, while route guidance runs).
The functions are g_blinker's NavigationRouteData (s20/glb/navigation_route.py) unchanged.
"""
import time

from s20.glb.navigation_route import NavigationRouteData

# GC pilot: the app's distance to the maneuver carried on by ego's speed since it last changed, as the reference's
# xDistToTurn; the apps resend an unchanged value (TMAP every 0.5 s, Naver 1 s), so the time runs from a change
DEAD_RECKON_MAX_S = 3.0
# GC pilot: CurveSpeedMode 1 (map near a maneuver) uses the route curve only this far before or after a maneuver point (m)
MAP_NEAR_TURN_M = 500.0
# a maneuver this close (m) marks its point; the distance after it is counted from there
MAP_TURN_PASS_M = 50.0
CURVE_OFF, CURVE_NEAR, CURVE_MAP = 0, 1, 2  # basic (as the phone ROM), map near a maneuver, map


def _clip(v, lo, hi):
  return max(lo, min(hi, v))


class NooSpeed:
  def __init__(self, route=None, params=None):
    self.route = route if route is not None else NavigationRouteData()
    self.params = params
    self.next_read = 0.0
    self.s = {}
    self.map_ok = False
    self.dist_key = None
    self.dist_t = 0.0
    # m driven since the last maneuver point; from the start as just past one (the reference's distance to the turn
    # starts at 0, so the route curve applies for the first MAP_NEAR_TURN_M with no maneuver yet)
    self.after_turn_m = 0.0
    self.after_t = None

  def dead_reckon(self, state, v_ego, now=None):
    """the state with its distance carried on by v_ego since the app's distance last changed"""
    now = time.monotonic() if now is None else now
    distance = float(state.get("distance", -1.0))
    key = (state.get("turn_type"), distance)
    if key != self.dist_key:
      self.dist_key, self.dist_t = key, now
    if distance < 0.0:
      return state
    age = min(DEAD_RECKON_MAX_S, max(0.0, now - self.dist_t))
    return dict(state, distance=max(0.0, distance - max(0.0, v_ego) * age))

  @staticmethod
  def maneuver_distance(state):
    """the distance (m) to the current maneuver point, None when the guidance has none"""
    if not isinstance(state, dict):
      return None
    distance = float(state.get("distance", -1.0))
    if distance < 0.0:
      return None
    if (state.get("fresh") and state.get("kind") in ("turn", "uturn", "fork", "rotary")) or \
       state.get("tollgate") or state.get("arrive"):
      return distance
    return None

  def near_turn(self, state, v_ego, now=None):
    """CurveSpeedMode 1: within MAP_NEAR_TURN_M before the maneuver point or after the last one passed"""
    now = time.monotonic() if now is None else now
    if self.after_turn_m is not None and self.after_t is not None:
      self.after_turn_m += max(0.0, v_ego) * max(0.0, min(1.0, now - self.after_t))
    self.after_t = now
    distance = self.maneuver_distance(state)
    if distance is not None and distance < MAP_TURN_PASS_M:
      self.after_turn_m = -distance  # counts up through 0 at the point
    if distance is not None and distance < MAP_NEAR_TURN_M:
      return True
    return self.after_turn_m is not None and self.after_turn_m < MAP_NEAR_TURN_M

  def _read(self):
    now = time.monotonic()
    if now < self.next_read:
      return
    self.next_read = now + 1.0
    try:
      if self.params is None:
        from s20.glb.params import Params
        self.params = Params()
      p = self.params

      def num(k, d):
        try:
          return int(float(p.get(k, encoding="utf8") or d))
        except (TypeError, ValueError):
          return d
      curve_decel = num("AutoCurveSpeedDecelRate", 0)
      self.s = {
        "factor": _clip(num("MapTurnSpeedFactor", 90), 50, 150) * 0.01,
        "lower": _clip(num("AutoCurveSpeedLowerLimit", 30), 5, 80),
        "curve_mode": _clip(num("CurveSpeedMode", CURVE_OFF), CURVE_OFF, CURVE_MAP),
        # 0: like the camera decel (AutoNaviSpeedDecelRate), as g_blinker
        "curve_decel": (_clip(curve_decel, 10, 300) if curve_decel > 0 else _clip(num("AutoNaviSpeedDecelRate", 80), 10, 300)) * 0.01,
      }
    except Exception:
      self.s = {}

  def cap(self, v_ego, brake_pressed):
    """-> (limit km/h or None, planned decel m/s^2, source "route" / "")"""
    self._read()
    self.map_ok = False
    s = self.s
    if not s:
      return None, 0.0, ""
    # GC pilot: the route curve from the curve slowdown choice (1 map near a maneuver, 2 map)
    route_curve = s["curve_mode"] in (CURVE_NEAR, CURVE_MAP)
    if not route_curve:
      return None, 0.0, ""
    state = self.route.update()
    best, decel, source = None, 0.0, ""
    if route_curve and s["curve_mode"] == CURVE_NEAR:
      route_curve = self.near_turn(self.dead_reckon(state, v_ego), v_ego)
    if route_curve:
      v = self.route.cached_map_curve_speed_kph(state, v_ego * 3.6, s["factor"], s["lower"], s["curve_decel"])
      if v is not None:
        self.map_ok = True
        best, decel, source = v, s["curve_decel"], "route"
    return best, decel, source
