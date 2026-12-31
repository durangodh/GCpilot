import time, unittest

from s20.navi.params_extra import DEFAULTS
from s20.navi.speed import NaviSpeed, speed_events, calculate_navi_speed, BUMP_PASS_HOLD_DIST, REAR_CAMERA_HOLD_DIST


def root(speed, age=0.0):
  return {"speed": speed, "stream_updated_at_ms": {"speed": (time.time() - age) * 1000}}


def drive(ns, make_speed, v_kph, start_m, steps, dt=0.05):
  """Drive toward a point at v_kph; the app reports the true distance; returns [(dist, cap)]."""
  out, d, t = [], start_m, 100.0
  for _ in range(steps):
    ev = speed_events(root(make_speed(d)), time.time()) if d > 0 else speed_events(root({}), time.time())
    cap, _, _ = ns.cap(ev, v_kph / 3.6, t)
    out.append((d, cap))
    d -= v_kph / 3.6 * dt
    t += dt
  return out


class TestNaviSpeed(unittest.TestCase):
  def test_formula(self):
    self.assertEqual(calculate_navi_speed(100, 63, 7, 0.8), 63)  # inside the safe distance: the target itself
    v = calculate_navi_speed(500, 63, 7, 0.8)
    self.assertAlmostEqual(v, (((63 / 3.6) ** 2 + 2 * 0.8 * (500 - 63 / 3.6 * 7)) ** 0.5) * 3.6, places=3)

  def approach(self, speed_reads=1.0, wrong_at=None, late_s=1.0, v_kph=50, start=1000.0, settings=DEFAULTS, kind="camera"):
    """to a 50 camera at its speed, the app's distance once a second and late_s old -> m before it where the limit ended (< 0 after)"""
    ns, d, t, i, told, v = NaviSpeed(settings), start, 100.0, 0, start, v_kph / 3.6
    while d > -100:
      if i % 20 == 0:
        told = round(d + v * late_s)
        if wrong_at is not None and abs(d - wrong_at) < v:
          told -= 80  # one wrong value
      ev = {"camera": {"type": 1, "distance": told, "limit": 50, "rear": False} if told > 0 and kind == "camera" else None,
            "section": {"distance": told, "limit": 50, "average": 0.0} if told > 0 and kind == "section" else None, "motorway": False}
      if ns.cap(ev, v * speed_reads, t)[0] is None:
        return d
      d, t, i = d - v * 0.05, t + 0.05, i + 1
    return d

  def test_the_limit_lasts_until_the_camera(self):
    for kind in ("camera", "section"):
      self.assertLess(abs(self.approach(kind=kind)), 20)
      self.assertLess(self.approach(speed_reads=1.05, kind=kind), 20)  # ran out 50 m before
      self.assertLess(self.approach(wrong_at=400, kind=kind), 20)  # ran out 80 m before
      self.assertGreater(self.approach(late_s=2.0, kind=kind), -30)  # and not long after it

  def test_a_release_before_the_camera_by_choice_stays(self):
    self.assertAlmostEqual(self.approach(settings=dict(DEFAULTS, AutoNaviSpeedReleaseDist=50), late_s=0.0), 50, delta=8)

  def test_camera_approach(self):
    ns = NaviSpeed(DEFAULTS)
    cam = lambda d: {"road_limit_kph": 60, "sdi": {"type": 1, "distance_m": d, "speed_limit_kph": 60}}
    trace = drive(ns, cam, 100, 900, 640)  # 1.20 m/s^2, 6 s by default (the reference): starts about 300 m before
    caps = [c for _, c in trace]
    self.assertTrue(all(c is not None for c in caps))
    self.assertGreater(caps[0], 100)  # far: no slowing yet
    self.assertTrue(all(b <= a + 1e-6 for a, b in zip(caps, caps[1:])))  # only goes down while approaching
    near = [c for d, c in trace if d < 60 / 3.6 * 1.05 * DEFAULTS["AutoNaviSpeedCtrlEnd"]]
    self.assertTrue(near and all(abs(c - 63) < 0.01 for c in near))

  def test_bump_as_the_reference(self):
    # 60 km/h to a bump: at 35 km/h 1 s before it (no 2 s floor), slowing from about 86 m at 1.20 m/s^2
    ns = NaviSpeed(DEFAULTS)
    bump = lambda d: {"sdi": {"type": 22, "distance_m": d}}
    trace = drive(ns, bump, 60, 200, 235)
    first = max(d for d, c in trace if c is not None and c < 60)
    self.assertAlmostEqual(first, 86, delta=2)
    at_speed = [d for d, c in trace if c is not None and d > 0 and abs(c - 35) < 0.01]
    self.assertAlmostEqual(max(at_speed), 35 / 3.6, delta=1.5)

  def test_bump_hold_after_passing(self):
    ns = NaviSpeed(DEFAULTS)
    bump = lambda d: {"sdi": {"type": 22, "distance_m": d}}
    trace = drive(ns, bump, 35, 40, 120)
    after = [c for d, c in trace if -BUMP_PASS_HOLD_DIST + 1 < d <= 0]
    self.assertTrue(after and all(c == 35 for c in after))  # held over the bump
    self.assertIsNone(trace[-1][1])  # released afterwards

  def test_section(self):
    ns = NaviSpeed(dict(DEFAULTS, AutoNaviSectionBoost=0))
    sec = {"section": {"active": True, "speed_limit_kph": 80, "remaining_distance_m": 3000}}
    cap, decel, info = ns.cap(speed_events(root(sec), time.time()), 20, 1.0)
    self.assertAlmostEqual(cap, 84.0)
    self.assertEqual(info["source"], "section")
    self.assertAlmostEqual(decel, DEFAULTS["AutoNaviSpeedDecelRate"] * 0.01)

  def test_section_boost_when_average_low(self):
    ns = NaviSpeed(DEFAULTS)
    t = 0.0
    for i in range(300):  # 15 s, app reports a 40 km/h average with 1.5 km left: needs ~87 km/h to reach 78 on average
      sec = {"section": {"active": True, "speed_limit_kph": 80, "remaining_distance_m": 1500 - i * 0.55, "average_speed_kph": 40}}
      cap, _, info = ns.cap(speed_events(root(sec), time.time()), 40 / 3.6, t)
      t += 0.05
    self.assertEqual(info["source"], "boost")
    self.assertGreater(cap, 84.0)
    self.assertLessEqual(cap, 94.0)  # 84 + AutoNaviSectionBoost (10)

  def test_stale_or_off_route_ignored(self):
    ns = NaviSpeed(DEFAULTS)
    cam = {"sdi": {"type": 1, "distance_m": 300, "speed_limit_kph": 50}}
    self.assertIsNone(ns.cap(speed_events(root(cam, age=10), time.time()), 20, 0)[0])
    off = dict(root(cam), navigation_status={"off_route": True})
    self.assertIsNone(ns.cap(speed_events(off, time.time()), 20, 0)[0])

  def test_rear_camera_held_after_passing(self):
    ns = NaviSpeed(DEFAULTS)
    rear = lambda d: {"sdi": {"type": 1, "distance_m": d, "speed_limit_kph": 50, "rear": True}}
    trace = drive(ns, rear, 50, 30, 120)
    after = [c for d, c in trace if -REAR_CAMERA_HOLD_DIST + 5 < d < -1]
    self.assertTrue(after and all(abs(c - 52.5) < 0.01 for c in after))

  def test_rear_camera_hold_setting(self):
    # AutoNaviRearCameraHoldDistance (the reference's, default 100 m): 0 does not keep it, 200 keeps it longer
    rear = lambda d: {"sdi": {"type": 1, "distance_m": d, "speed_limit_kph": 50, "rear": True}}
    ns = NaviSpeed(dict(DEFAULTS, AutoNaviRearCameraHoldDistance=0))
    trace = drive(ns, rear, 50, 30, 120)
    self.assertTrue(all(c is None for d, c in trace if d < -2))
    ns = NaviSpeed(dict(DEFAULTS, AutoNaviRearCameraHoldDistance=200))
    trace = drive(ns, rear, 50, 30, 300)
    self.assertTrue(any(abs(c - 52.5) < 0.01 for d, c in trace if c is not None and -200 < d < -150))
    self.assertEqual(DEFAULTS["AutoNaviRearCameraHoldDistance"], REAR_CAMERA_HOLD_DIST)

  def test_secondary_camera_used(self):
    sp = {"sdi": {"type": 99, "distance_m": 100}, "sdi_secondary": {"type": 1, "distance_m": 400, "speed_limit_kph": 70}}
    ev = speed_events(root(sp), time.time())
    self.assertEqual(ev["camera"]["limit"], 70)

  def motorway_root(self, speed, category, lane_age=0.0):
    r = root(speed)
    r["lane_current"] = {"road_category": category}
    r["stream_updated_at_ms"]["lane_current"] = (time.time() - lane_age) * 1000
    return r

  def test_mobile_camera_ignored(self):
    # the reference's default (AutoNaviSpeedCtrlMode 2): no slowing for a mobile camera (TMAP SDI 7), the next one used
    mob = {"sdi": {"type": 7, "distance_m": 200, "speed_limit_kph": 50},
           "sdi_secondary": {"type": 1, "distance_m": 600, "speed_limit_kph": 80}}
    ev = speed_events(root(mob), time.time())
    self.assertEqual((ev["camera"]["type"], ev["camera"]["limit"]), (1, 80))
    self.assertIsNone(speed_events(root({"sdi": {"type": 7, "distance_m": 200, "speed_limit_kph": 50}}), time.time())["camera"])

  def test_bump_ignored_on_motorway_only(self):
    bump = {"sdi": {"type": 22, "distance_m": 60}}
    for category, stale, ignored in ((0, 0, True), (1, 0, True), (3, 0, False), (0, 30, False)):
      ev = speed_events(self.motorway_root(bump, category, stale), time.time())
      self.assertEqual(ev["camera"] is None, ignored, (category, stale))
    self.assertIsNotNone(speed_events(root(bump), time.time())["camera"])  # no road category: slowed for, as the reference
    # a camera on a motorway still counts
    cam = {"sdi": {"type": 1, "distance_m": 400, "speed_limit_kph": 100}}
    self.assertEqual(speed_events(self.motorway_root(cam, 0), time.time())["camera"]["limit"], 100)

  def test_no_bump_hold_when_on_motorway(self):
    ns = NaviSpeed(DEFAULTS)
    t = 0.0
    for d in (60, 40, 25):  # a bump close ahead on a local road
      ns.cap(speed_events(root({"sdi": {"type": 22, "distance_m": d}}), time.time()), 35 / 3.6, t)
      t += 0.05
    # then the road category says motorway: the bump is dropped without the lost-guidance hold
    cap, _, _ = ns.cap(speed_events(self.motorway_root({"sdi": {"type": 22, "distance_m": 20}}, 0), time.time()), 35 / 3.6, t + 0.05)
    self.assertIsNone(cap)


if __name__ == "__main__":
  unittest.main()
