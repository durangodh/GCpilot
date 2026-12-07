"""
Smoke test of s20uid against master's message schema (no msgq needed): a fake SubMaster hands out real cereal
messages (empty, then with a path, leads, calibration, plan), Params is stubbed, and the main loop runs ~200
iterations writing ui.json. Catches renamed services / fields (liveTorqueParameters -> lateralTorqueParameters,
LeadData.status -> present), which otherwise kill s20uid on the phone and leave the app on its spinner.
"""
import json, os, sys, tempfile, time, types, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class FakeParams:
  def __init__(self, d=""): pass
  def get(self, k, **kw): return None
  def get_bool(self, k): return False
  def put(self, *a, **k): pass
  def put_bool(self, *a, **k): pass
  def remove(self, k): pass
  def get_param_path(self, k=""): return PARAMS_DIR
  def all_keys(self): return []


class SM:
  def __init__(self, services, **kw):
    from openpilot.cereal import log
    self.data = {s: [] if s == "pandaStates" else getattr(log.Event.new_message(**{s: {}}), s) for s in services}
    self.seen = {s: True for s in services}; self.alive = dict(self.seen); self.updated = dict(self.seen)
    import time
    self.recv_time = {s: time.monotonic() for s in services}

  def update(self, t=0):
    import numpy as np
    m = self.data["modelV2"]
    xs = np.linspace(0, 100, 33).tolist()
    m.position.x, m.position.y, m.position.z = xs, [0.0] * 33, [0.0] * 33
    m.laneLineProbs = [0.5] * 4
    m.roadEdgeStds = [0.3] * 2
    for lines, y in ((m.init("laneLines", 4), 1.8), (m.init("roadEdges", 2), 3.0)):
      for l in lines:
        l.x, l.y, l.z = xs, [y] * 33, [0.0] * 33
    lv = m.init("leadsV3", 1); lv[0].prob = 0.9; lv[0].x = [30.0]
    r = self.data["radarState"]
    r.leadOne.present, r.leadOne.dRel, r.leadOne.radar = True, 30, True
    r.leadTwo.present, r.leadTwo.dRel = True, 50
    c = self.data["extrinsicsCalibration"]; c.rpyCalib = [0.0, 0.0, 0.0]; c.height = [1.22]
    self.data["longitudinalPlan"].accels = [0.3]
    ss = self.data["selfdriveState"]  # master's alert -> g_blinker's words on the screen
    ss.alertType, ss.alertText1, ss.alertSize = "laneChange/warning", "Changing Lanes", "small"

  def __getitem__(self, k):
    return self.data[k]


def side_message(name):
  """what s20uid's side sockets (hud_extra.Latest / CanChips: controlsState, can) read"""
  from openpilot.cereal import log
  if name == "controlsState":
    e = log.Event.new_message(controlsState={})
    e.controlsState.desiredCurvature = 0.002
    return e.as_reader()
  if name == "can":
    from opendbc.can.packer import CANPacker
    p = CANPacker("hyundai_can_generated")
    frames = [p.make_can_msg("TCS13", 0, {"BrakeLight": 1})]
    e = log.Event.new_message(can=[{"address": a, "dat": d, "src": b} for a, d, b in frames])
    return e.as_reader()
  return None


class OnroadSM(SM):
  """driving (ignition), engaged, a Genesis; selfdriveState comes for the first 15 updates, then stops"""
  def __init__(self, services, **kw):
    super().__init__(services, **kw)
    from opendbc.car.hyundai.interface import CarInterface
    self.data["carParams"] = CarInterface.get_non_essential_params("HYUNDAI_GENESIS").as_reader()
    self.data["deviceState"].started = True
    self.data["carState"].vEgo = 20.0
    self.data["carState"].steeringAngleDeg = 3.0
    vp = self.data["vehicleParameters"]
    vp.stiffnessFactor, vp.steerRatio, vp.roll, vp.angleOffsetDeg, vp.angleOffsetAverageDeg = 0.95, 15.5, 0.01, 0.5, 0.4
    self.data["lateralDelay"].lateralDelay = 0.18
    self.n = 0

  def update(self, t=0):
    super().update(t)
    import time
    self.data["selfdriveState"].enabled = True
    self.n += 1
    if self.n <= 15:
      self.recv_time["selfdriveState"] = time.monotonic()


class TestS20uid(unittest.TestCase):
  def run_loop(self, sm_cls=SM, ticks=200):
    """s20uid's main loop for `ticks` clock reads (each one second later), the ui.json it wrote last"""
    global PARAMS_DIR
    tmp = tempfile.TemporaryDirectory()
    PARAMS_DIR = os.path.join(tmp.name, "params"); os.makedirs(PARAMS_DIR)
    share, shm = os.path.join(tmp.name, "share"), os.path.join(tmp.name, "shm")
    os.makedirs(share); os.makedirs(shm)
    saved_env = {k: os.environ.get(k) for k in ("S20_SHARE", "S20_NAVI_DIR")}
    os.environ["S20_SHARE"], os.environ["S20_NAVI_DIR"] = share, shm
    fake = types.ModuleType("openpilot.cereal.messaging"); fake.SubMaster = sm_cls
    fake.sub_sock = lambda name, **kw: name
    fake.recv_one_or_none = side_message
    P = types.ModuleType("openpilot.common.params"); P.Params = FakeParams
    saved = {k: sys.modules.get(k) for k in ("openpilot.cereal.messaging", "openpilot.common.params", "s20.ui.s20uid")}
    sys.modules["openpilot.cereal.messaging"], sys.modules["openpilot.common.params"] = fake, P
    sys.modules.pop("s20.ui.s20uid", None)
    import openpilot.cereal as oc
    import s20.ui as s20ui_pkg
    saved_attr, saved_uid = oc.__dict__.get("messaging"), s20ui_pkg.__dict__.get("s20uid")
    try:
      oc.messaging = fake
      import s20.ui.s20uid as u
      t0 = time.time()
      json.dump({"t": t0, "psi": [35, 36, 30, 34]}, open(os.path.join(shm, "s20_tpms.json"), "w"))
      n, mono = {"i": 0}, u.time.monotonic
      def tick():
        n["i"] += 1
        if n["i"] > ticks:
          raise StopIteration
        return mono() + n["i"]
      u.time.monotonic = tick
      try:
        with self.assertRaises(StopIteration):
          u.main()
      finally:
        u.time.monotonic = mono
      self.meta = json.load(open(os.path.join(share, "settings_meta.json")))
      return json.load(open(os.path.join(share, "ui.json")))
    finally:
      # put the real modules back: later tests in the same session (openpilot processes) use them
      for k, v in saved.items():
        if v is None:
          sys.modules.pop(k, None)
        else:
          sys.modules[k] = v
      if saved_attr is None:
        oc.__dict__.pop("messaging", None)
      else:
        oc.messaging = saved_attr
      # the package attribute too: `import s20.ui.s20uid as u` in a later test would get the one built on the fakes
      if saved_uid is None:
        s20ui_pkg.__dict__.pop("s20uid", None)
      else:
        s20ui_pkg.s20uid = saved_uid
      for k, v in saved_env.items():
        if v is None:
          os.environ.pop(k, None)
        else:
          os.environ[k] = v
      tmp.cleanup()

  def test_loop_writes_hud(self):
    d = self.run_loop()
    h = d["hud"]
    self.assertTrue(h["lead1"]["radar"])
    self.assertIsNotNone(h["lead2"])
    self.assertTrue(h["path_l"] and h["path_r"])
    self.assertEqual(h["vision_d"], 30.0)
    self.assertEqual(h["tpms"], [35, 36, 30, 34])
    self.assertEqual(d["alert"], ["차선변경중", ""])
    self.assertEqual(h["alert_size"], "small")
    # the model runs without ignition (demo mode): no selfdrived timeout alert; an empty CarParams: no steering target
    self.assertTrue(d["onroad"] and not d["started"])
    self.assertIsNone(h["steer_target"])
    self.assertTrue(h["brake_lights"])  # read from `can` while onroad
    self.assertNotIn("autohold", h)
    self.assertIn("battery", d)
    self.assertEqual(self.meta["defaults"]["S20StopDistance"], 60)  # settings screen defaults

  def test_onroad_extras_and_unresponsive_takeover(self):
    d = self.run_loop(OnroadSM, ticks=60)
    h = d["hud"]
    # selfdriveState stopped coming while engaged: the full-screen red takeover replaces its alert
    self.assertEqual(d["alert"], ["즉시 운전하세요", "시스템 응답 없음"])
    self.assertEqual((d["alert_status"], h["alert_size"], d["alert_type"]), ("critical", "full", "selfdriveUnresponsive"))
    self.assertEqual(d["alert_sound"], "warningImmediateSystem")
    # target angle: desiredCurvature 0.002 at 20 m/s on the Genesis' vehicle model (latcontrol_angle's formula)
    from opendbc.car.hyundai.interface import CarInterface
    from opendbc.car.vehicle_model import VehicleModel
    import math
    vm = VehicleModel(CarInterface.get_non_essential_params("HYUNDAI_GENESIS"))
    vm.update_params(0.95, 15.5)  # paramsd's stiffness and SR (the steer ratio settings at their defaults)
    want = math.degrees(vm.get_steer_from_curvature(-0.002, 20.0, 0.01)) + 0.5
    self.assertAlmostEqual(h["steer_target"], want, delta=0.051)
    self.assertEqual(d["steer"], 3.0)
    self.assertEqual((h["ao"], h["sad"]), ([0.5, 0.4], 0.18))
    self.assertTrue(h["brake_lights"])
    self.assertEqual(h["lad"], 0.5)


PARAMS_DIR = ""

if __name__ == "__main__":
  unittest.main()


class TestCalibInfo(unittest.TestCase):
  def test_stored_and_live_calibration(self):
    try:
      import openpilot.cereal.messaging  # noqa: F401  (s20uid needs msgq built)
    except ImportError:
      raise unittest.SkipTest("needs msgq built") from None
    import math
    from openpilot.cereal import log
    import s20.ui.s20uid as u

    def msg(which, fill):
      e = log.Event.new_message()
      fill(e.init(which))
      return e.to_bytes()

    def calib(c):
      c.calStatus = log.ExtrinsicsCalibration.Status.calibrated
      c.calPerc = 100
      c.rpyCalib = [0.0, math.radians(2.5), math.radians(-1.2)]  # 2.5 deg down, 1.2 deg right

    def lag(d):
      d.calPerc = 40

    def torque(t):
      t.useParams = True
      t.calPerc = 100

    stored = {"CalibrationParams": msg("extrinsicsCalibration", calib), "LiveDelay": msg("lateralDelay", lag),
              "LiveTorqueParameters": msg("lateralTorqueParameters", torque)}

    class P:
      def get(self, k):
        return stored.get(k)

    u._calib_cache.update(t=0.0, v={})
    info = u.calib_info(P())
    self.assertEqual(info["calib_status"], "calibrated")
    self.assertEqual(info["calib_rpy"], [0.0, 2.5, -1.2])
    self.assertEqual((info["lag_perc"], info["torque_perc"]), (40, 100))
    live = log.Event.new_message().init("extrinsicsCalibration")
    live.calStatus = log.ExtrinsicsCalibration.Status.uncalibrated
    live.calPerc = 30
    info = u.calib_info(P(), live)  # openpilot running: the live values
    self.assertEqual((info["calib_status"], info["calib_perc"]), ("uncalibrated", 30))


class TestLastCar(unittest.TestCase):
  def test_last_recognised_car(self):
    try:
      import openpilot.cereal.messaging  # noqa: F401  (s20uid needs msgq built)
    except ImportError:
      raise unittest.SkipTest("needs msgq built") from None
    import s20.ui.s20uid as u
    from opendbc.car.structs import car
    cp = car.CarParams.new_message()
    cp.carFingerprint = "HYUNDAI_GENESIS"
    stored = {"CarParamsPersistent": cp.to_bytes()}

    class P:
      def get(self, k):
        return stored.get(k)
    u._car_cache.update(t=0.0, v="")
    self.assertEqual(u.last_car(P()), "HYUNDAI_GENESIS")
    u._car_cache.update(t=0.0, v="")
    stored.clear()
    self.assertEqual(u.last_car(P()), "")


class TestRouteSummary(unittest.TestCase):
  """the bottom-right navi panel: only while a route is guided"""

  def summary(self, g, r=None):
    import s20.ui.s20uid as u
    now = time.time() * 1000
    return u.route_summary({"guidance_current": g, "route": r or {}, "stream_updated_at_ms": {"guidance_current": now}})

  def test_no_destination_no_panel(self):
    self.assertIsNone(self.summary({"main_text": " ", "turn_type": 0}))
    self.assertIsNone(self.summary({"main_text": "", "distance_m": 0}, {"remain_distance_m": 0}))

  def test_guided_route_panel(self):
    s = self.summary({"main_text": "우회전", "turn_type": 13, "distance_m": 250}, {"remain_distance_m": 4200})
    self.assertEqual((s["title"], s["dist"], s["remain_dist"]), ("우회전", 250.0, 4200.0))
    self.assertEqual(self.summary({"main_text": "  "}, {"remain_distance_m": 900})["title"], "경로 안내")

  def test_map_off_hides_the_right_side(self):
    import s20.ui.s20uid as u
    navi = {"route": {"title": "우회전"}, "signal": None}
    self.assertNotIn("route", u.navi_out(navi, {"img": "x"}, {"ShowMapboxMap": 0}))
    self.assertNotIn("map", u.navi_out(navi, {"img": "x"}, {"ShowMapboxMap": 0}))
    on = u.navi_out(navi, {"img": "x"}, {"ShowMapboxMap": 1})
    self.assertEqual((on["route"]["title"], on["map"]["img"]), ("우회전", "x"))
