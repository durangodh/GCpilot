"""the nav app's map picture on the driving screen (s20/ui/navi_map.py, ShowMapboxMap / ShowRouteMapAlways)"""
import os
import tempfile
import unittest

from s20.ui import navi_map as nm

NOW = 1_800_000_000.0


def guide(dist=150.0, turn=12, text="좌회전", remain=5000.0, age=0.5):
  t = (NOW - age) * 1000
  return {"guidance_current": {"distance_m": dist, "turn_type": turn, "main_text": text},
          "route": {"remain_distance_m": remain}, "stream_updated_at_ms": {"guidance_current": t, "route": t}}


ON = {"ShowMapboxMap": 1, "ShowRouteMapAlways": 0, "NavigationOnOpenpilot": 1}


class TestKind(unittest.TestCase):
  def test_kinds(self):
    self.assertEqual(nm.navigation_kind(12, ""), "turn")
    self.assertEqual(nm.navigation_kind(19, ""), "turn")
    self.assertEqual(nm.navigation_kind(7, ""), "fork")
    self.assertEqual(nm.navigation_kind(124, ""), "fork")
    self.assertEqual(nm.navigation_kind(14, ""), "uturn")
    self.assertEqual(nm.navigation_kind(135, ""), "rotary")
    self.assertEqual(nm.navigation_kind(0, "300m 앞 유턴"), "uturn")
    self.assertEqual(nm.navigation_kind(0, "오른쪽 방향 진출"), "fork")
    self.assertEqual(nm.navigation_kind(0, "우회전"), "turn")
    self.assertEqual(nm.navigation_kind(11, "직진"), "")

  def test_start_distance(self):
    self.assertEqual(nm.start_distance(0, "turn"), 200.0)   # unknown limit: 50
    self.assertEqual(nm.start_distance(30, "turn"), 160.0)
    self.assertEqual(nm.start_distance(80, "fork"), 290.0)
    self.assertEqual(nm.start_distance(120, "turn"), 350.0)  # capped at 100
    self.assertEqual(nm.start_distance(60, "uturn"), 1000.0)


class TestRequest(unittest.TestCase):
  def test_near_a_turn_with_noo(self):
    self.assertEqual(nm.map_request(guide(150), 50, ON, NOW), (True, True))
    self.assertEqual(nm.map_request(guide(250), 50, ON, NOW), (True, False))      # too far
    self.assertEqual(nm.map_request(guide(250), 80, ON, NOW), (True, True))       # faster road: earlier
    self.assertEqual(nm.map_request(guide(150, 11, "직진"), 50, ON, NOW), (True, False))  # not a turn
    self.assertEqual(nm.map_request(guide(150), 50, dict(ON, NavigationOnOpenpilot=0), NOW), (True, False))
    self.assertEqual(nm.map_request(guide(150, age=5), 50, ON, NOW), (True, False))  # old guidance

  def test_always_and_off(self):
    always = dict(ON, ShowRouteMapAlways=1, NavigationOnOpenpilot=0)
    self.assertEqual(nm.map_request(guide(3000, 11, "직진"), 50, always, NOW), (True, True))
    self.assertEqual(nm.map_request(guide(150), 50, dict(always, ShowMapboxMap=0), NOW), (True, False))
    self.assertEqual(nm.map_request(guide(150, remain=0, age=40), 50, always, NOW), (False, False))  # no route
    self.assertEqual(nm.map_request(None, 50, always, NOW), (False, False))


class TestNaviMap(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.src, self.dst = os.path.join(self.tmp.name, "src.jpg"), os.path.join(self.tmp.name, "dst.jpg")
    self.m = nm.NaviMap(self.src, self.dst)

  def tearDown(self):
    self.tmp.cleanup()

  def picture(self, data=b"\xff\xd8map\xff\xd9", t=NOW):
    with open(self.src, "wb") as f:
      f.write(data)
    os.utime(self.src, (t, t))

  def test_enter_copy_exit(self):
    self.picture()
    g = guide(150)
    self.assertIsNone(self.m.update(g, 50, ON, NOW, 10.0))       # 0.2 s before it comes
    out = self.m.update(g, 50, ON, NOW, 10.25)
    self.assertEqual(out, {"t": int(NOW * 1000)})
    self.assertEqual(open(self.dst, "rb").read(), b"\xff\xd8map\xff\xd9")
    self.picture(b"\xff\xd8new\xff\xd9", NOW + 0.1)               # a new picture, copied at most 3 times a second
    self.assertEqual(self.m.update(g, 50, ON, NOW + 0.1, 10.3), out)
    self.assertEqual(self.m.update(g, 50, ON, NOW + 0.4, 10.6), {"t": int((NOW + 0.1) * 1000)})
    self.assertEqual(open(self.dst, "rb").read(), b"\xff\xd8new\xff\xd9")
    far = guide(800)                                              # past the turn: stays 5 s
    self.assertIsNotNone(self.m.update(far, 50, ON, NOW + 1, 11.0))
    self.assertIsNotNone(self.m.update(far, 50, ON, NOW + 1, 15.9))
    self.assertIsNone(self.m.update(far, 50, ON, NOW + 1, 16.1))

  def test_stale_picture_or_off(self):
    self.picture(t=NOW - 3)
    always = dict(ON, ShowRouteMapAlways=1)
    self.m.update(guide(), 50, always, NOW, 0.0)
    self.assertIsNone(self.m.update(guide(), 50, always, NOW, 0.5))  # older than 2.5 s
    self.picture()
    self.assertIsNotNone(self.m.update(guide(), 50, always, NOW, 1.0))
    self.assertIsNone(self.m.update(guide(), 50, dict(always, ShowMapboxMap=0), NOW, 1.1))  # off: right away


if __name__ == "__main__":
  unittest.main()
