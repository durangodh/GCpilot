import json, os, tempfile, time, unittest

from s20.navi import params_extra, planner_hook, speed


class TestPlannerHook(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    params_extra._dir = self.tmp.name
    self.guide = os.path.join(self.tmp.name, "guide.json")
    planner_hook.CTRL_FILE = os.path.join(self.tmp.name, "ctrl.json")
    speed.GUIDE_FILE = self.guide
    with open(self.guide, "w") as f:
      json.dump({"speed": {"sdi": {"type": 1, "distance_m": 300, "speed_limit_kph": 50}},
                 "stream_updated_at_ms": {"speed": time.time() * 1000}}, f)

  def tearDown(self):
    self.tmp.cleanup()

  def hook(self):
    h = planner_hook.NaviPlannerHook()
    h.guide = speed.GuideReader(self.guide)
    return h

  def test_on_by_default(self):
    v, a_min = self.hook().apply(100 / 3.6, 90 / 3.6, True, -0.5)
    self.assertLess(v, 100 / 3.6)  # the camera's cap
    self.assertLess(a_min, -0.5)
    self.assertTrue(json.load(open(planner_hook.CTRL_FILE))["active"])

  def test_off_shows_only(self):
    params_extra.put_int("S20NaviSpeedCtrl", 0)
    v, a_min = self.hook().apply(100 / 3.6, 90 / 3.6, True, -0.5)
    self.assertAlmostEqual(v, 100 / 3.6)
    self.assertEqual(a_min, -0.5)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertEqual(info["source"], "cam")  # still shown on the screen
    self.assertFalse(info["active"])

  def test_lead_slowdown_setting(self):
    h = self.hook()
    self.assertTrue(h.lead_slowdown())  # on by default
    params_extra.put_int("S20LeadSlowdown", 0)
    h.last_settings = 0.0
    h.apply(100 / 3.6, 90 / 3.6, True, -0.5)
    self.assertFalse(h.lead_slowdown())

  def test_signal_stop_go_setting(self):
    h = self.hook()
    self.assertTrue(h.signal_stop_go())  # on by default: comma's model decides the speed
    params_extra.put_int("S20SignalStopGo", 0)
    h.last_settings = 0.0
    h.apply(100 / 3.6, 90 / 3.6, True, -0.5)
    self.assertFalse(h.signal_stop_go())

  def test_planner_leaves_the_light_stop_out_when_off(self):
    try:
      import numpy as np
      from openpilot.cereal import messaging
      from opendbc.car.toyota.values import CAR
      from opendbc.car.toyota.interface import CarInterface
      from openpilot.selfdrive.controls.lib import longitudinal_planner as lp
    except Exception as e:  # noqa: BLE001  (needs the native build)
      raise unittest.SkipTest(f"planner not importable: {e}") from None
    CP = CarInterface.get_non_essential_params(CAR.TOYOTA_COROLLA_TSS2)
    CP.openpilotLongitudinalControl = True
    saved = lp.S20
    lp.S20 = True
    try:
      planner = lp.LongitudinalPlanner(CP)
    finally:
      lp.S20 = saved
    planner.s20_navi = self.hook()
    sm = {k: messaging.new_message(k) for k in ("carState", "controlsState", "radarState", "modelV2", "selfdriveState",
                                                 "vehicleParameters", "s20Mad")}
    sm["carState"].carState.vEgo = 10.
    sm["carState"].carState.vCruise = 80.
    md = sm["modelV2"].modelV2
    md.action.desiredAcceleration = -2.0  # the model stops for a red light
    md.action.shouldStop = True
    for f in ("position", "velocity", "acceleration", "orientation", "orientationRate"):
      getattr(md, f).x = getattr(md, f).y = getattr(md, f).z = np.linspace(0, 10, 33).tolist()
      getattr(md, f).t = np.linspace(0, 10, 33).tolist()
    t = np.linspace(0, 10, 33)
    md.position.x = (60. * (1 - (1 - t / 10) ** 2)).tolist()  # a stop 60 m ahead, no lead: a red light
    md.position.y = np.zeros(33).tolist()
    md.velocity.x = np.maximum(12. * (1 - t / 10), 0.5).tolist()
    md.init("leadsV3", 3)

    class SM(dict):
      alive = {"s20Mad": False, "modelV2": True}
      valid = {"modelV2": True}
    s = SM({k: getattr(v, k) for k, v in sm.items()})
    planner.update(s)
    self.assertLess(planner.output_a_target, -1.0)
    params_extra.put_int("S20SignalStopGo", 0)
    planner.s20_navi.last_settings = 0.0
    for _ in range(20):
      planner.update(s)
    self.assertGreater(planner.output_a_target, -0.6)  # the light left out (the curve offset at most -0.5)
    md.position.y = np.linspace(0, 30, 33).tolist()    # the same slowing into a turn: not a light, the model stays
    planner.s20_skip.reset()
    for _ in range(5):
      planner.update(s)
    self.assertLess(planner.output_a_target, -1.0)

  def test_on_caps_and_widens_decel(self):
    params_extra.put_int("S20NaviSpeedCtrl", 1)
    v, a_min = self.hook().apply(100 / 3.6, 90 / 3.6, True, -0.5)
    cap = speed.calculate_navi_speed(300, 52.5, 7, 0.8)
    self.assertAlmostEqual(v, cap / 3.6, places=3)
    self.assertAlmostEqual(a_min, -1.2)

  def test_noo_turn_decel(self):
    from s20.glb.tests.test_noo_speed_steer import write_route
    from s20.glb.navigation_route import NavigationRouteData
    route = os.path.join(self.tmp.name, "route.json")
    write_route(route, distance=40.0)
    for k, v in (("NavigationOnOpenpilot", 1), ("NooMode", 0)):
      params_extra.put_int(k, v)
    h = self.hook()
    h.noo.route = NavigationRouteData(route)
    v, a_min = h.apply(80 / 3.6, 50 / 3.6, True, -0.5)
    self.assertLess(v, 50 / 3.6)  # slows for the turn 40 m ahead
    self.assertAlmostEqual(a_min, -1.4)  # g_blinker NOO_TURN_DECEL 1.2 + 0.2
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertEqual(info["noo_source"], "noo")
    self.assertEqual(info["apply_source"], "noo")
    self.assertAlmostEqual(info["apply_kph"], v * 3.6, places=1)
    v, _ = h.apply(80 / 3.6, 50 / 3.6, False, -0.5)  # stock longitudinal: nothing
    self.assertAlmostEqual(v, 80 / 3.6)
    h.noo.next_read = 0.0
    v, _ = h.apply(80 / 3.6, 50 / 3.6, True, -0.5, brake_pressed=True)
    self.assertAlmostEqual(v, 80 / 3.6)  # braking: the driver decides

  def test_slowdown_reason(self):
    # the camera's cap: the speed it holds to and "cam" for next to the set speed
    v, _ = self.hook().apply(100 / 3.6, 90 / 3.6, True, -0.5)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertEqual(info["apply_source"], "cam")
    self.assertAlmostEqual(info["apply_kph"], v * 3.6, places=1)
    # the lead slowdown lower than the camera: "lead"
    self.hook().apply(100 / 3.6, 90 / 3.6, True, -0.5, lead_kph=40.0)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertEqual((info["apply_source"], info["apply_kph"]), ("cam", round(v * 3.6, 1)))  # passed in lowered
    self.hook().apply(40 / 3.6, 90 / 3.6, True, -0.5, lead_kph=40.0)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertEqual((info["apply_source"], info["apply_kph"]), ("lead", 40.0))
    # nothing lowers it: no reason
    params_extra.put_int("S20NaviSpeedCtrl", 0)
    self.hook().apply(100 / 3.6, 90 / 3.6, True, -0.5)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertEqual(info["apply_source"], "")
    self.assertIsNone(info["apply_kph"])

  def test_slowdown_reason_stock_scc(self):
    # the stock SCC: the lowest cap its set speed goes to (scc_speed), the lead slowdown is not used
    self.hook().apply(100 / 3.6, 90 / 3.6, False, -0.5, lead_kph=40.0)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertFalse(info["active"])
    self.assertEqual(info["apply_source"], "cam")
    self.assertEqual(info["apply_kph"], info["cap_all_kph"])

  def test_not_without_openpilot_long(self):
    params_extra.put_int("S20NaviSpeedCtrl", 1)
    v, a_min = self.hook().apply(100 / 3.6, 90 / 3.6, False, -0.5)
    self.assertAlmostEqual(v, 100 / 3.6)


if __name__ == "__main__":
  unittest.main()
