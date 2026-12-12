"""s20: NOO turn decel / route curve decel (noo_speed.py) with g_blinker's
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


def write_route(path, distance=40.0, turn_type=13, v_kph=30.0):
  now = int(time.time() * 1000)
  root = {"source": "tmap", "updated_at_ms": now,
          "stream_updated_at_ms": {k: now for k in ("guidance_current", "route", "vehicle", "navigation_status")},
          "guidance_current": {"turn_type": turn_type, "distance_m": distance, "main_text": "우회전"},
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

  def test_turn_decel_only_with_noo_and_mode(self):
    write_route(self.route_file, distance=40.0)
    v = 50 / 3.6
    self.assertEqual(self.speed().cap(v, False)[0], None)  # NOO off
    self.put(NavigationOnOpenpilot=1, NooMode=1)
    self.assertEqual(self.speed().cap(v, False)[0], None)  # mode 1: steering without decel
    self.put(NooMode=0, NooTurnSpeed=30)
    kph, decel, src = self.speed().cap(v, False)
    self.assertEqual(src, "noo")
    self.assertEqual(decel, 0.75)  # NooTurnDecel default (StarPilot's ordinary turn approach)
    self.assertLess(kph, 50)
    self.assertGreaterEqual(kph, 30)
    self.assertEqual(self.speed().cap(v, True)[0], None)  # braking: g_blinker leaves it to the driver
    self.put(NooMode=3)
    self.assertEqual(self.speed().cap(v, False)[2], "noo")

  def test_turn_decel_setting(self):
    # 0.75 m/s^2 slows earlier and softer than g_blinker's 1.2: at the same distance the cap is lower
    self.put(NavigationOnOpenpilot=1, NooMode=0, NooTurnSpeed=30, NooTurnEndTime=6)
    write_route(self.route_file, distance=150.0)
    v = 60 / 3.6
    soft, decel, _ = self.speed().cap(v, False)
    self.assertEqual(decel, 0.75)
    # sqrt(t^2 + 2 a (d - t T)), t 30 km/h, T 6 s, d 150 m (the route's distance to the turn)
    t = 30 / 3.6
    self.assertAlmostEqual(soft, math.sqrt(t * t + 2 * 0.75 * (150.0 - t * 6)) * 3.6, delta=1.0)
    self.put(NooTurnDecel=120)
    hard, decel, _ = self.speed().cap(v, False)
    self.assertEqual(decel, 1.2)
    self.assertGreater(hard, soft + 5)
    self.put(NooTurnDecel=10)
    self.assertEqual(self.speed().cap(v, False)[1], 0.3)  # clipped to 0.30

  def test_far_turn_limits_less(self):
    self.put(NavigationOnOpenpilot=1, NooMode=0)
    write_route(self.route_file, distance=40.0)
    near = self.speed().cap(60 / 3.6, False)[0]
    write_route(self.route_file, distance=300.0)
    far = self.speed().cap(60 / 3.6, False)[0]
    self.assertTrue(far is None or far > near)

  def test_route_curve(self):
    self.put(NavigationOnOpenpilot=1, NooMode=2, CurveSpeedSource=1)  # lanes only + route curve (map)
    write_route(self.route_file, distance=40.0, turn_type=11)  # keep going, the road itself bends
    kph, decel, src = self.speed().cap(70 / 3.6, False)
    self.assertEqual(src, "route")
    self.assertLess(kph, 70)
    self.assertGreaterEqual(kph, 30)  # AutoCurveSpeedLowerLimit

  def test_route_curve_from_the_curve_slowdown_choice_without_noo(self):
    write_route(self.route_file, distance=40.0, turn_type=11)
    sp = self.speed()
    self.assertEqual(sp.cap(70 / 3.6, False)[0], None)  # CurveSpeedSource 0 model, NOO off
    self.assertFalse(sp.map_ok)
    for source in (1, 2):
      self.put(CurveSpeedSource=source)
      sp = self.speed()
      kph, _, src = sp.cap(70 / 3.6, False)
      self.assertEqual(src, "route")
      self.assertLess(kph, 70)
      self.assertTrue(sp.map_ok)
    self.put(NooMode=0, NooTurnSpeed=30)  # NOO turn decel still needs NOO
    self.assertEqual(self.speed().cap(70 / 3.6, False)[2], "route")

  def test_model_choice_has_no_route_curve(self):
    self.put(NavigationOnOpenpilot=1, NooMode=2, CurveSpeedSource=0)
    write_route(self.route_file, distance=40.0, turn_type=11)
    self.assertEqual(self.speed().cap(70 / 3.6, False)[0], None)

  def test_no_route_no_map(self):
    self.put(CurveSpeedSource=1)
    sp = self.speed()
    self.assertEqual(sp.cap(70 / 3.6, False)[0], None)
    self.assertFalse(sp.map_ok)


if __name__ == "__main__":
  unittest.main()
