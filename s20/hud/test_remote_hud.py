"""
End to end with a fake Remote HUD app: it listens on UDP 7210 like the app, answers "HUD1" and connects to the
picture port. The sender runs on real master cereal messages (fake SubMaster) so renamed fields show up here.
"""
import json, os, socket, struct, tempfile, threading, time, unittest

from s20.navi import params_extra
from s20.hud import remote_hud as rh


class SM:
  def __init__(self, services):
    from cereal import log
    from s20.compat import service_name  # the ROM's older names for some services
    self.data = {s: getattr(log.Event.new_message(**{service_name(s): {}}), service_name(s)) for s in services}
    self.seen = {s: True for s in services}; self.alive = dict(self.seen)
    m = self.data["modelV2"]
    xs = [i * 3.0 for i in range(33)]
    m.position.x, m.position.y, m.position.z = xs, [0.5] * 33, [0.0] * 33
    m.laneLineProbs = [0.4, 0.9, 0.9, 0.4]
    for i, l in enumerate(m.init("laneLines", 4)):
      l.x, l.y, l.z = xs, [(-5.4, -1.8, 1.8, 5.4)[i]] * 33, [0.0] * 33
    r = self.data["radarState"]
    r.leadOne.status, r.leadOne.dRel, r.leadOne.radar, r.leadOne.vRel = True, 25.0, True, -2.0
    self.data["carState"].vEgoCluster = 20.0
    self.data["carState"].vCruiseCluster = 90.0
    self.data["selfdriveState"].enabled = True

  def update(self, t=0):
    pass

  def __getitem__(self, k):
    return self.data[k]


SERVICES = ["carState", "carControl", "controlsState", "selfdriveState", "deviceState", "modelV2", "radarState",
            "longitudinalPlan", "extrinsicsCalibration", "lateralTorqueParameters", "vehicleParameters"]


class TestRemoteHud(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    params_extra._dir = self.tmp.name
    rh._raw_cache.clear()
    for k in ("GUIDE_FILE", "CTRL_FILE", "TPMS_FILE", "STATUS_FILE", "GPS_REPORT_FILE"):
      setattr(rh, k, os.path.join(self.tmp.name, k.lower()))
    rh.ASSET_DIR = self.tmp.name

  def tearDown(self):
    self.tmp.cleanup()

  def test_packet_has_what_the_app_needs(self):
    pkt = rh.build_packet(SM(SERVICES), None, None, [35, 36, 30, 34], rh.TripReport(), 1)
    self.assertGreaterEqual(len(pkt["path"]), 2)
    self.assertEqual(pkt["path"][0][1], -0.5)  # model y right-positive -> wire left-positive
    self.assertEqual(len(pkt["lanes"]), 4)
    self.assertEqual(pkt["speed"], 72)
    self.assertEqual(pkt["set"], 90)
    self.assertEqual(pkt["lead"]["src"], "R")
    self.assertEqual(pkt["tpms"]["rl"], 30)
    self.assertTrue(pkt["enabled"])
    self.assertEqual(pkt["hudFps"], 10)
    self.assertEqual(pkt["gearAnim"], 0)  # no gear popup on the HUD phone (the driving screen has it)
    self.assertIn(pkt["drivingModeText"], ("", "SPORT", "NORM", "ECO"))  # the driving personality
    if pkt["drivingModeText"]:
      pers = {v: k for k, v in rh.PERSONALITY_NAMES.items()}[pkt["drivingModeText"]]
      self.assertEqual(rh.PERSONALITY_HUD[pers], pkt["drivingMode"])
    json.dumps(pkt)

  def test_slowdown_reason(self):
    ctrl = {"t": time.time(), "apply_kph": 62.4, "apply_source": "cam"}
    pkt = rh.build_packet(SM(SERVICES), None, ctrl, None, rh.TripReport(), 1)
    self.assertEqual((pkt["applySpeed"], pkt["applySource"], pkt["applyCurve"]), (62, "카메라", False))
    for c in (dict(ctrl, apply_kph=90.2), dict(ctrl, apply_source=""), dict(ctrl, t=time.time() - 5)):
      self.assertNotIn("applySpeed", rh.build_packet(SM(SERVICES), None, c, None, rh.TripReport(), 1))
    # NOO turns read "회전"
    pkt = rh.build_packet(SM(SERVICES), None, dict(ctrl, apply_kph=30, apply_source="noo"), None, rh.TripReport(), 1)
    self.assertEqual((pkt["applySpeed"], pkt["applySource"]), (30, "회전"))
    for source, reason in (("bump", "방지턱"), ("section", "구간")):
      pkt = rh.build_packet(SM(SERVICES), None, dict(ctrl, apply_kph=30, apply_source=source), None, rh.TripReport(), 1)
      self.assertEqual((pkt["applySource"], pkt["applyCurve"]), (reason, False))
    # the nav route's curve in the curve's slot
    pkt = rh.build_packet(SM(SERVICES), None, dict(ctrl, apply_kph=45, apply_source="route"), None, rh.TripReport(), 1)
    self.assertEqual((pkt["applySpeed"], pkt["applySource"], pkt["applyCurve"]), (45, "커브", True))

  def test_slowdown_lowest_wins(self):
    # a camera at 80 and the curve at 50: the car follows the curve, so the HUD shows the curve in its slot
    sm = SM(SERVICES)
    sm.data["longitudinalPlan"].curveSpeedKph = 50.0
    ctrl = {"t": time.time(), "apply_kph": 80.0, "apply_source": "cam"}
    pkt = rh.build_packet(sm, None, ctrl, None, rh.TripReport(), 1)
    self.assertEqual((pkt["applySpeed"], pkt["applySource"], pkt["applyCurve"]), (50, "커브", True))
    # the curve alone
    pkt = rh.build_packet(sm, None, None, None, rh.TripReport(), 1)
    self.assertEqual((pkt["applySpeed"], pkt["applySource"]), (50, "커브"))
    # a camera under the curve speed wins
    pkt = rh.build_packet(sm, None, dict(ctrl, apply_kph=40.0), None, rh.TripReport(), 1)
    self.assertEqual((pkt["applySpeed"], pkt["applySource"], pkt["applyCurve"]), (40, "카메라", False))

  def test_slowdown_light_and_lead(self):
    def of(sm, ctrl=None):
      pkt = rh.build_packet(sm, None, ctrl, None, rh.TripReport(), 1)
      return pkt.get("applySpeed"), pkt.get("applySource"), pkt.get("applyCurve")
    sm = SM(SERVICES)
    self.assertEqual(of(sm), (None, None, None))
    cs, lead = sm.data["carState"], sm.data["radarState"].leadOne
    lead.status = True
    self.assertEqual(of(sm), (None, None, None))  # behind a lead, not slowed down
    cs.exState.applyMaxSpeed = 41.0
    self.assertEqual(of(sm), (41, "LEAD", False))
    cs.exState.curveLimited = True
    self.assertEqual(of(sm), (41, "커브", True))
    cs.exState.curveLimited = lead.status = False
    self.assertEqual(of(sm), (41, "apply", False))
    # stopping for a light: 0, before a camera; not at the green start
    sm.data["longitudinalPlan"].signalStopGo = 1
    self.assertEqual(of(sm, {"t": time.time(), "apply_kph": 30.0, "apply_source": "cam"}), (0, "신호", False))
    sm.data["longitudinalPlan"].signalStopGo = 2
    self.assertEqual(of(sm), (41, "apply", False))

  def test_steering_wheel_as_g_blinker(self):
    sm = SM(SERVICES)
    sm.data["carState"].steeringAngleDeg = -12.34
    pkt = rh.build_packet(sm, None, None, None, rh.TripReport(), 1)
    self.assertEqual(pkt["steer"], -12.3)  # the wheel turns with the steering
    self.assertTrue(pkt["enabled"])        # blue while engaged
    self.assertFalse(pkt["steerFaultPermanent"] or pkt["steerFaultTemporary"])
    sm.data["carState"].steerFaultTemporary = True  # MDPS12 ToiUnavail / ToiFlt on master
    pkt = rh.build_packet(sm, None, None, None, rh.TripReport(), 1)
    self.assertTrue(pkt["steerFaultPermanent"])  # red, as g_blinker's MDPS fault
    self.assertFalse(pkt["steerFaultTemporary"])

  def test_hud_settings_in_packet(self):
    for k, v in (("EonClusterHudMirror", "1"), ("EonClusterHudRoadZ", "-100"), ("EonClusterHudViewPitch", "20"),
                 ("EonClusterHudPathFlip", "1"), ("EonClusterHudJpegQuality", "500")):
      open(os.path.join(self.tmp.name, k), "w").write(v)
    pkt = rh.build_packet(SM(SERVICES), None, None, None, rh.TripReport(), 1)
    self.assertEqual((pkt["hudMirror"], pkt["hudRoadZ"], pkt["hudPathFlip"]), (1, -100, 1))
    self.assertEqual(pkt["hudJpegQuality"], 95)  # clamped
    self.assertEqual(pkt["hudNaviLayout"], 1)  # the HUD only has the navi layout
    for gone in ("hudScreenMode", "hudOutputMode", "hudLayoutMode"):
      self.assertNotIn(gone, pkt)

  def test_auto_keeps_the_app_used_last(self):
    nav = rh.NavSelectionSync()
    params_extra.put_int("S20NaviApp", 2)
    self.assertEqual(nav.selected(None), 2)
    params_extra.put_int("S20NaviApp", 4)
    self.assertEqual([nav.selected(None), nav.selected("naver"), nav.selected(None)], [2, 2, 2])
    self.assertEqual(rh.NavSelectionSync().selected(None), 2)  # also after a restart
    self.assertEqual([nav.selected("tmap"), nav.selected(None)], [1, 1])  # another one sends
    params_extra.put_int("S20NaviApp", 0)
    self.assertEqual(nav.selected("naver"), 0)
    params_extra.put_int("S20NaviApp", 4)
    self.assertEqual(nav.selected(None), 1)

  def test_link_with_fake_app(self):
    params_extra.put_int("S20Hud", 1)
    app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    app.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    app.bind(("127.0.0.1", rh.PORT))
    app.settimeout(3)
    got = []

    def app_loop():
      end = time.monotonic() + 4
      while time.monotonic() < end:
        try:
          data, addr = app.recvfrom(65507)
        except socket.timeout:
          return
        got.append(json.loads(data))
        app.sendto(b"HUD1", addr)
        app.sendto(b"GPSLsrc=1 pred=0 acc=3.0 lag_ms=812 med_ms=800 gps_v=16.7", addr)
    t = threading.Thread(target=app_loop, daemon=True); t.start()
    map_port = 17211

    def map_client():
      time.sleep(0.3)
      c = socket.create_connection(("127.0.0.1", map_port), timeout=3)
      hdr = c.recv(8)
      got.append(("tcp", hdr[:4], struct.unpack(">I", hdr[4:8])[0]))
      c.close()
    threading.Thread(target=map_client, daemon=True).start()
    rh.main(target="127.0.0.1", sm=SM(SERVICES), map_port=map_port, max_loops=20)
    t.join(5)
    app.close()
    packets = [g for g in got if isinstance(g, dict)]
    self.assertGreaterEqual(len(packets), 10)
    self.assertTrue(all(p["t"] for p in packets))
    tcp = [g for g in got if isinstance(g, tuple)]
    self.assertTrue(tcp and tcp[0][1] == b"MAP1" and tcp[0][2] == len(rh.MAP_IDLE_JPEG))
    st = json.load(open(rh.STATUS_FILE))
    self.assertTrue(st["connected"])
    self.assertEqual(st["ip"], "127.0.0.1")
    self.assertEqual(json.load(open(rh.GPS_REPORT_FILE)), {"src": 1, "acc": 3.0})  # the vehicle's GPS, for the S20's screen

  def test_gps_report(self):  # GpsSourceMonitor.reportLine
    self.assertEqual(rh.gps_report(b"GPSLsrc=5 pred=1 acc=12.4 lag_ms=-3 med_ms=-1 gps_v=-1.0"), {"src": 5, "acc": 12.4})
    self.assertEqual(rh.gps_report(b"GPSLsrc=-1 pred=0 acc=-1.0 lag_ms=0 med_ms=0 gps_v=0.0"), {"src": -1, "acc": -1.0})
    for bad in (b"GPSL", b"GPSLsrc=1", b"GPSLsrc=1 pred=0 acc=nan ", b"HUD1"):
      self.assertIsNone(rh.gps_report(bad))

  def test_voice_question_from_the_app(self):
    params_extra.put_int("S20Hud", 1)
    app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    app.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    app.bind(("127.0.0.1", rh.PORT))
    app.settimeout(3)
    replies = []

    def app_loop():
      end = time.monotonic() + 4
      while time.monotonic() < end:
        try:
          data, addr = app.recvfrom(65507)
        except socket.timeout:
          return
        if data.startswith(b"HUDPRM1R "):
          replies.append(json.loads(data[9:]))
          continue
        app.sendto(b"HUD1", addr)
        app.sendto(b'HUDPRM1 {"op":"washer","id":"q1"}', addr)  # answered once the S20 knows the app
    t = threading.Thread(target=app_loop, daemon=True); t.start()
    rh.main(target="127.0.0.1", sm=SM(SERVICES), map_port=17213, max_loops=20)
    t.join(5)
    app.close()
    self.assertTrue(replies)
    self.assertEqual((replies[0]["id"], replies[0]["ok"]), ("q1", False))

  def gps_sm(self, unix_ms, acc=4.2, published_ns=None):
    sm = SM(SERVICES + ["gpsLocationExternal"])
    g = sm.data["gpsLocationExternal"]
    g.latitude, g.longitude, g.horizontalAccuracy = 37.1234567, 127.7654321, acc
    g.speed, g.bearingDeg, g.unixTimestampMillis, g.satelliteCount = 20.1, 45.0, unix_ms, 18
    sm.data["carState"].vEgo = 20.0
    sm.data["controlsState"].curvature = 0.01
    if published_ns is not None:
      sm.logMonoTime = {"gpsLocationExternal": published_ns}
    return sm

  def test_noo_fields(self):
    """the HUD app's status line from s20Noo: off (nooMode 0) unless ATC steers and modeld sends the bridge"""
    sm = SM(SERVICES + ["s20Noo"])
    n = sm.data["s20Noo"]
    n.active, n.nooTurnDirection, n.nooLaneChangeDirection = True, -1, 1
    n.nooLaneChangeReason = "atc right"
    out = rh.noo_fields(sm, noo_on=True)
    self.assertEqual((out["nooMode"], out["atcMode"], out["atcDirection"], out["atcBlend"]), (1, 1, -1, 0.0))
    self.assertEqual(out["noo"], {"dir": 1, "cur": 0, "tgt": 0, "cam": 0, "map": 0, "reason": "atc right",
                                  "cancel": False})
    self.assertEqual(rh.noo_fields(sm, noo_on=False)["nooMode"], 0)  # ATC off
    n.active, n.nooDriverCancel, n.nooLaneChangeReason = False, True, "turn left prepare"  # on, not acting now
    out = rh.noo_fields(sm, noo_on=True)
    self.assertEqual((out["nooMode"], out["atcMode"], out["atcDirection"]), (1, 0, 0))
    self.assertEqual((out["noo"]["dir"], out["noo"]["reason"], out["noo"]["cancel"]), (0, "turn left prepare", True))
    n.active = True
    sm.alive["s20Noo"] = False  # modeld not sending
    self.assertEqual(rh.noo_fields(sm, noo_on=True), {"atcMode": 0, "nooMode": 0, "atcBlend": 0.0, "atcDirection": 0,
                                                       "noo": {}})
    self.assertEqual(rh.noo_fields(SM(SERVICES), noo_on=True)["nooMode"], 0)  # no s20Noo at all
    params_extra.put_int("AutoTurnControl", 1)
    sm.alive["s20Noo"] = True
    self.assertEqual(rh.noo_fields(sm)["nooMode"], 1)  # the param itself

  def test_noo_atc_speed(self):
    """the speed ATC slows to for the turn, only while it is under the set speed"""
    sm = SM(SERVICES + ["s20Noo", "gcMan"])
    cm = sm.data["gcMan"]
    cm.desiredSpeed, cm.desiredSource = 25, "atc"
    self.assertEqual(rh.noo_fields(sm, noo_on=True, set_kph=60)["atcSpeed"], 25)
    self.assertNotIn("atcSpeed", rh.noo_fields(sm, noo_on=True, set_kph=25))  # not under the set speed
    self.assertNotIn("atcSpeed", rh.noo_fields(sm, noo_on=False, set_kph=60))  # ATC off
    cm.desiredSpeed, cm.desiredSource = 250, ""
    self.assertNotIn("atcSpeed", rh.noo_fields(sm, noo_on=True, set_kph=60))  # no turn ahead
    cm.desiredSpeed, cm.desiredSource = 25, "atc"
    sm.alive["gcMan"] = False
    self.assertNotIn("atcSpeed", rh.noo_fields(sm, noo_on=True, set_kph=60))  # planner not sending

  def test_s20_gps_fields(self):
    wall, mono = 1_800_000_000_000.0, 50_000_000_000
    # the fix measured 300 ms before now, published 250 ms ago: the fix's own age
    g = rh.gps_fields(self.gps_sm(int(wall) - 300, published_ns=mono - 250_000_000), wall, mono)
    self.assertEqual((g["lat"], g["lon"], g["acc"], g["sats"]), (37.1234567, 127.7654321, 4.2, 18))
    self.assertEqual(g["ageMs"], 300)
    self.assertAlmostEqual(g["yawRate"], -0.2)  # to the right with 0.01 1/m at 20 m/s; the packet is left positive
    self.assertTrue(g["ok"])
    # this phone's clock far off the fix's UTC time: the time since publishing
    g = rh.gps_fields(self.gps_sm(int(wall) + 60_000, published_ns=mono - 250_000_000), wall, mono)
    self.assertEqual(g["ageMs"], 250)
    # not ok: 2.5 s old, or worse than 15 m (tunnel); gone: older than 3 s, no fix, 0/0
    self.assertFalse(rh.gps_fields(self.gps_sm(int(wall) - 2500), wall, mono)["ok"])
    self.assertFalse(rh.gps_fields(self.gps_sm(int(wall) - 300, acc=40.0), wall, mono)["ok"])
    self.assertIsNone(rh.gps_fields(self.gps_sm(int(wall) - 3500), wall, mono))
    self.assertIsNone(rh.gps_fields(SM(SERVICES), wall, mono))
    sm = self.gps_sm(int(wall) - 300)
    sm.data["gpsLocationExternal"].latitude = sm.data["gpsLocationExternal"].longitude = 0.0
    self.assertIsNone(rh.gps_fields(sm, wall, mono))

  def test_s20_gps_never_broadcast(self):
    params_extra.put_int("S20Hud", 1)
    app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    app.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    app.bind(("127.0.0.1", rh.PORT))
    app.settimeout(3)
    got = []

    def app_loop():  # answers only after the 3rd packet: the first ones are the broadcast search
      end = time.monotonic() + 4
      while time.monotonic() < end:
        try:
          data, addr = app.recvfrom(65507)
        except socket.timeout:
          return
        got.append(json.loads(data))
        if len(got) >= 3:
          app.sendto(b"HUD1", addr)
    t = threading.Thread(target=app_loop, daemon=True); t.start()
    rh.main(target="127.0.0.1", sm=self.gps_sm(int(time.time() * 1000) - 200), map_port=17212, max_loops=10)
    t.join(5)
    app.close()
    self.assertGreaterEqual(len(got), 8)
    self.assertTrue(all(p["s20Gps"] is None for p in got[:3]))  # before the app answered
    self.assertTrue(got[-1]["s20Gps"] and got[-1]["s20Gps"]["ok"])

  def test_off_by_default_sends_nothing(self):
    self.assertEqual(params_extra.get_int("S20Hud"), 0)


if __name__ == "__main__":
  unittest.main()


def test_weather_position():
  from s20.hud import remote_hud as r
  r._WX_POS.update(lat=None, lon=None, area="")
  assert r.wx_pos() is None
  r.remember_weather_position({"vehicle": {"lat": 37.15234, "lon": 127.0712, "address": "경기도 오산시 궐동 123-4"}})
  assert r.wx_pos() == [37.15, 127.07] and r._WX_POS["area"] == "궐동"
  r.remember_weather_position({"vehicle": {"lat": 0, "lon": 0}})  # no fix: the last position stays
  r.remember_weather_position({})
  assert r.wx_pos() == [37.15, 127.07]
  assert r.area_name("화성시 동탄1동") == "동탄1동" and r.area_name("서울 123동") == "" and r.area_name(None) == ""
