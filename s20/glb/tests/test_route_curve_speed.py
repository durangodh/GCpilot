"""s20: the route curve decel (noo_speed.py) with g_blinker's
NavigationRouteData on a route file as s20navid writes it (guidance + route polyline + vehicle position)."""
import json, math, os, tempfile, time, unittest

from s20.navi import params_extra
from s20.glb.navigation_route import NavigationRouteData
from s20.glb.noo_speed import NooSpeed
from s20.glb.params import Params

LAT0, LON0 = 37.2, 127.05
M_LAT = 1 / 111320.0
M_LON = 1 / (111320.0 * math.cos(math.radians(LAT0)))


def right_turn_route(turn_at_m=40.0, radius=15.0):
  """north for turn_at_m, a quarter circle to the right, then east"""
  pts = [(0.0, y) for y in range(0, int(turn_at_m), 2)]
  for i in range(0, 91, 5):
    a = math.radians(i)
    pts.append((radius - radius * math.cos(a), turn_at_m + radius * math.sin(a)))
  pts += [(radius + x, turn_at_m + radius) for x in range(2, 150, 2)]
  return [{"lat": LAT0 + n * M_LAT, "lon": LON0 + e * M_LON} for e, n in pts]


def write_route(path, distance=40.0, turn_type=13, v_kph=30.0, text="우회전"):
  now = int(time.time() * 1000)
  root = {"source": "tmap", "updated_at_ms": now,
          "stream_updated_at_ms": {k: now for k in ("guidance_current", "route", "vehicle", "navigation_status")},
          "guidance_current": {"turn_type": turn_type, "distance_m": distance, "main_text": text},
          "route": {"remain_distance_m": 2000, "polyline": right_turn_route(distance)},
          "vehicle": {"lat": LAT0, "lon": LON0, "heading": 0.0, "speed_kph": v_kph},
          "navigation_status": {"guidance_active": True}}
  with open(path, "w") as f:
    json.dump(root, f)


class Base(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    params_extra._dir = os.path.join(self.tmp.name, "params")
    os.makedirs(params_extra._dir)
    self.route_file = os.path.join(self.tmp.name, "route.json")
    self.p = Params()

  def tearDown(self):
    params_extra._dir = None
    self.tmp.cleanup()

  def put(self, **kv):
    for k, v in kv.items():
      self.p.put(k, str(v))


class TestNooSpeed(Base):
  def speed(self):
    return NooSpeed(NavigationRouteData(self.route_file), self.p)

  def test_route_curve(self):
    self.put(CurveSpeedMode=3)  # route curve (map)
    write_route(self.route_file, distance=40.0, turn_type=11)  # keep going, the road itself bends
    kph, decel, src = self.speed().cap(70 / 3.6, False)
    self.assertEqual(src, "route")
    self.assertLess(kph, 70)
    self.assertGreaterEqual(kph, 30)  # AutoCurveSpeedLowerLimit

  def test_route_curve_from_the_curve_slowdown_choice(self):
    write_route(self.route_file, distance=40.0, turn_type=13)
    sp = self.speed()
    self.assertEqual(sp.cap(70 / 3.6, False)[0], None)  # CurveSpeedMode 1 model (default)
    self.assertFalse(sp.map_ok)
    for mode in (2, 3):
      self.put(CurveSpeedMode=mode)
      sp = self.speed()
      kph, _, src = sp.cap(70 / 3.6, False)
      self.assertEqual(src, "route")
      self.assertLess(kph, 70)
      self.assertTrue(sp.map_ok)

  def test_model_and_off_have_no_route_curve(self):
    write_route(self.route_file, distance=40.0, turn_type=13)
    for mode in (0, 1):
      self.put(CurveSpeedMode=mode)
      self.assertEqual(self.speed().cap(70 / 3.6, False)[0], None)

  def test_model_and_map_only_near_a_maneuver(self):
    """CurveSpeedMode 2: the route curve within 500 m of a turn; on a plain road (keep going) none"""
    self.put(CurveSpeedMode=2)
    write_route(self.route_file, distance=40.0, turn_type=11, text="직진")
    sp = self.speed()
    sp.after_turn_m = 600.0  # well past the last maneuver
    self.assertEqual(sp.cap(70 / 3.6, False)[0], None)
    self.assertFalse(sp.map_ok)
    self.put(CurveSpeedMode=3)  # map: everywhere on the route
    self.assertEqual(self.speed().cap(70 / 3.6, False)[2], "route")

  def test_near_turn_window(self):
    sp = self.speed()
    turn = {"fresh": True, "kind": "turn", "distance": 600.0}
    plain = {"fresh": False, "kind": "none", "distance": 600.0}
    # from the start as just past a maneuver: near for the first 500 m
    self.assertTrue(sp.near_turn(plain, 0.0, now=-30.0))
    sp.after_turn_m = 600.0
    self.assertFalse(sp.near_turn(turn, 20.0, now=0.0))  # 600 m before
    self.assertTrue(sp.near_turn(dict(turn, distance=499.0), 20.0, now=0.1))
    self.assertTrue(sp.near_turn(dict(turn, distance=10.0), 20.0, now=0.2))  # at the point
    # past it, the guidance moves on to a far one: still near for 500 m driven after the point
    t, ok = 0.2, True
    for _ in range(25):  # 25 s at 20 m/s = 500 m, 490 m after the point (10 m before it)
      t += 1.0
      ok = ok and sp.near_turn(plain, 20.0, now=t)
    self.assertTrue(ok)
    t += 1.0
    self.assertFalse(sp.near_turn(plain, 20.0, now=t))  # 510 m after
    self.assertFalse(sp.near_turn(plain, 20.0, now=t + 1.0))
    for flag in ("tollgate", "arrive"):
      self.assertTrue(NooSpeed(NavigationRouteData(self.route_file), self.p).near_turn(
        {"fresh": False, "kind": "none", "distance": 300.0, flag: True}, 20.0, now=0.0))

  def test_no_route_no_map(self):
    self.put(CurveSpeedMode=3)
    sp = self.speed()
    self.assertEqual(sp.cap(70 / 3.6, False)[0], None)
    self.assertFalse(sp.map_ok)

if __name__ == "__main__":
  unittest.main()
