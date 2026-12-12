"""
g_blinker's NOO turn decel and route-curve decel (cruise_helper.py, 2026-11-21), as a speed cap for the S20 planner
hook (s20/navi/planner_hook.py):
  - NOO turn: NavigationOnOpenpilot with NooMode 0 or 3, not while braking: speed_limits_kph(NooTurnSpeed,
    NooTurnEndTime, NOO_TURN_DECEL) for the current and the next maneuver ("noo"). GC pilot: also forks, tollgates
    (from the road limit) and the destination (NooTurnSpeed), the distance carried on by the speed since the app's
    value last changed (at most DEAD_RECKON_MAX_S)
  - route curve: CurveSpeedSource (Options panel, curve slowdown) 1 map or 2 both, with or without NOO:
    cached_map_curve_speed_kph(MapTurnSpeedFactor, AutoCurveSpeedLowerLimit, AutoCurveSpeedDecelRate) from the route
    polyline ("route"). With 0 (model) there is no route curve.
    map_ok tells whether the route gave a curve speed this cycle (a fresh route polyline, while route guidance runs).
The functions are g_blinker's NavigationRouteData (s20/glb/navigation_route.py) unchanged.
"""
import time

from s20.glb.navigation_route import NavigationRouteData

# GC pilot: the turn slowdown's decel (m/s^2) from NooTurnDecel (0.01 m/s^2, default 0.75 as StarPilot's ordinary
# turn approach in navigation/intent.py turn_speed; g_blinker cruise_helper used 1.2, later and harder)
NOO_TURN_DECEL = 0.75
# GC pilot: the app's distance to the maneuver carried on by ego's speed since it last changed, as the reference's
# xDistToTurn; the apps resend an unchanged value (TMAP every 0.5 s, Naver 1 s), so the time runs from a change
DEAD_RECKON_MAX_S = 3.0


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
        "noo": p.get_bool("NavigationOnOpenpilot"), "mode": _clip(num("NooMode", 0), 0, 3),
        "turn_speed": _clip(num("NooTurnSpeed", 30), 20, 80), "end_time": float(_clip(num("NooTurnEndTime", 6), 1, 20)),
        "turn_decel": _clip(num("NooTurnDecel", 75), 30, 150) * 0.01,
        "factor": _clip(num("MapTurnSpeedFactor", 90), 50, 150) * 0.01,
        "lower": _clip(num("AutoCurveSpeedLowerLimit", 30), 5, 80),
        "source": _clip(num("CurveSpeedSource", 0), 0, 2),
        # 0: like the camera decel (AutoNaviSpeedDecelRate), as g_blinker
        "curve_decel": (_clip(curve_decel, 10, 300) if curve_decel > 0 else _clip(num("AutoNaviSpeedDecelRate", 80), 10, 300)) * 0.01,
      }
    except Exception:
      self.s = {}

  def cap(self, v_ego, brake_pressed):
    """-> (limit km/h or None, planned decel m/s^2, source "noo" / "route" / "")"""
    self._read()
    self.map_ok = False
    s = self.s
    if not s:
      return None, 0.0, ""
    turn = s["noo"] and s["mode"] in (0, 3) and not brake_pressed
    # GC pilot: the route curve only from the Curve slowdown choice (1 map, 2 both); with 0 (model) there is none
    route_curve = s["source"] in (1, 2)
    if not (turn or route_curve):
      return None, 0.0, ""
    state = self.route.update()
    best, decel, source = None, 0.0, ""
    if route_curve:
      v = self.route.cached_map_curve_speed_kph(state, v_ego * 3.6, s["factor"], s["lower"], s["curve_decel"])
      if v is not None:
        self.map_ok = True
        best, decel, source = v, s["curve_decel"], "route"
    if turn:
      road_limit = state.get("road_limit_kph", 0.0) if state.get("speed_fresh") else 0.0
      limits = [x for x in self.route.speed_limits_kph(self.dead_reckon(state, v_ego), s["turn_speed"], s["end_time"],
                                                       s["turn_decel"], road_limit) if x is not None]
      if limits and (best is None or min(limits) < best):
        best, decel, source = min(limits), s["turn_decel"], "noo"
    return best, decel, source
