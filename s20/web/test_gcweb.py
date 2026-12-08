import base64
import http.client
import io
import json
import os
import re
import tempfile
import threading
import unittest

from s20.web import catalog, gcweb, media

HERE = os.path.dirname(os.path.abspath(__file__))
FORK_WORDS = re.compile(r"g_blinker|블링커|neokii|네오키|\bnpilot|엔파일럿|carrot|캐럿", re.I)


class FakeParams:
  DEFAULTS = {"AutoLaneChangeSpeed": "50", "AutoLaneChangeTimer": "3", "S20Hud": "0", "IsMetric": "1"}
  BOOL_KEYS = {"AutoLaneChangeEnabled", "LaneChangeEnabled", "IsMetric", "OnroadCycleRequested", "DoReboot",
               "UpdateAvailable", "UpdaterFetchAvailable"}

  def __init__(self):
    self.d = {}

  def get_bool(self, k):
    return self.d.get(k) in (True, 1, "1")

  def put_bool(self, k, v):
    self.d[k] = bool(v)

  def get(self, k, return_default=False):
    if k in self.d:
      return self.d[k]
    return self.DEFAULTS.get(k) if return_default else None

  def get_default_value(self, k):
    return self.DEFAULTS.get(k)

  def put(self, k, v):
    if k in self.BOOL_KEYS and type(v) is not bool:
      raise TypeError("bool key")
    self.d[k] = v

  def remove(self, k):
    self.d.pop(k, None)


class FakeState(gcweb.State):
  def __init__(self, **snap):
    super().__init__(start=False)
    self.snap.update(snap)


class TestCatalog(unittest.TestCase):
  def test_screen_rows(self):
    rows = catalog.screen_rows()
    keys = [r["key"] for r in rows]
    panels = list(dict.fromkeys(r["group"].split(" · ")[0] for r in rows))
    self.assertEqual(panels, ["옵션", "UI 설정", "크루즈", "NOO", "허드"])
    self.assertEqual(len(keys), len(set(keys)))
    self.assertNotIn("DriverCameraOnReverse", keys)
    by = {r["key"]: r for r in rows}
    mode = by["AutoLaneChangeEnabled"]
    self.assertEqual((mode["kind"], mode["title"], mode["choices"]), ("choice", "차선변경 방식", [[0, "넛지"], [1, "자동"]]))
    self.assertEqual(mode["group"], "옵션 · 차선변경")
    tap = by["AutoGasTapSpeedIncrement"]
    self.assertEqual((tap["kind"], tap["step"], tap["min"], tap["max"], tap["unit"]), ("stepper", 5, 0, 30, " km/h"))
    self.assertTrue(by["IsMetric"]["restart"])
    self.assertTrue(by["SccOnBus2"]["restart"])
    self.assertFalse(by["LaneChangeEnabled"]["restart"])

  def test_every_key_is_a_param(self):
    with open(os.path.join(catalog.BASE, "common", "params_keys.h")) as f:
      registered = set(re.findall(r'\{"(\w+)", \{', f.read()))
    missing = [r["key"] for r in catalog.screen_rows() if r["key"] not in registered]
    self.assertEqual(missing, [])

  def test_parse_toggles_and_comments(self):
    src = '''
      void SettingsWindow::x() { panels.append({tr("Options"), new CommunityPanel(this)}); }
      CommunityPanel::CommunityPanel(SettingsWindow *parent) : ListWidget(parent) {
        addHeader(tr("Vehicle"));
        add_toggles({
          {"A", tr("Alpha"), tr("desc \\"q\\""), "../icon.png", true},
          /* {"B", tr("Beta"), "", "", false}, */
        });
        // addItem(new ParamControl("C", tr("C"), tr("c"), "", this));
        addItem(new HudChoice("D", tr("Delta"), tr("d"), {tr("Off"), "1s"}, {0, 1}));
      }'''
    ko = {"SettingsWindow": {"Options": "옵션"}, "CommunityPanel": {"Alpha": "알파", "Vehicle": "차량", "Off": "끔"}}
    rows = catalog.parse({"x.cc": src}, ko)
    self.assertEqual([r["key"] for r in rows], ["A", "D"])
    self.assertEqual((rows[0]["title"], rows[0]["desc"], rows[0]["group"], rows[0]["restart"]),
                     ("알파", 'desc "q"', "옵션 · 차량", True))
    self.assertEqual(rows[1]["choices"], [[0, "끔"], [1, "1s"]])

  def test_remote_names(self):
    actions, gestures = catalog.remote_names()
    self.assertEqual([a for a, _ in actions], ["lane_left", "lane_right", "noo_toggle"])
    self.assertEqual([g for g, _ in gestures], ["short", "long", "double"])


class TestSettings(unittest.TestCase):
  ROWS = [
    {"key": "LaneChangeEnabled", "title": "보조", "desc": "", "group": "옵션", "kind": "bool", "restart": False},
    {"key": "IsMetric", "title": "미터법", "desc": "", "group": "옵션", "kind": "bool", "restart": True},
    {"key": "AutoLaneChangeEnabled", "title": "방식", "desc": "", "group": "옵션", "kind": "choice",
     "choices": [[0, "넛지"], [1, "자동"]]},
    {"key": "AutoLaneChangeSpeed", "title": "속도", "desc": "", "group": "옵션", "kind": "stepper", "step": 10,
     "unit": " km/h", "min": 0, "max": 100},
  ]

  def make(self, **state):
    p = FakeParams()
    snap = {"engaged": False, "started": False}
    snap.update(state)
    return gcweb.Settings(FakeState(**snap), p, rows_fn=lambda: self.ROWS), p

  def test_values_and_writes(self):
    s, p = self.make()
    rows = {r["key"]: r for r in s.rows()}
    self.assertEqual(rows["AutoLaneChangeSpeed"]["value"], 50)  # the default
    self.assertEqual(rows["AutoLaneChangeSpeed"]["format"]["pattern"], "%d km/h")
    self.assertEqual(rows["LaneChangeEnabled"]["value"], 0)
    self.assertEqual(s.set("AutoLaneChangeSpeed", 70)[0], 200)
    self.assertEqual(p.d["AutoLaneChangeSpeed"], 70)
    self.assertEqual(s.set("AutoLaneChangeEnabled", 1)[0], 200)  # a BOOL key behind a choice
    self.assertIs(p.d["AutoLaneChangeEnabled"], True)
    self.assertEqual(s.set("LaneChangeEnabled", True)[0], 200)
    self.assertIs(p.d["LaneChangeEnabled"], True)
    self.assertEqual(s.set("AutoLaneChangeEnabled", 2)[0], 409)
    self.assertEqual(s.set("AutoLaneChangeSpeed", 110)[0], 409)
    self.assertEqual(s.set("AutoLaneChangeSpeed", "70")[0], 409)
    self.assertEqual(s.set("Nope", 1)[0], 400)

  def test_restart_setting(self):
    s, p = self.make(engaged=True, started=True)
    self.assertEqual(s.set("IsMetric", 0)[0], 409)
    s, p = self.make(engaged=False, started=True)
    self.assertEqual(s.set("IsMetric", 0)[0], 200)
    self.assertIs(p.d["OnroadCycleRequested"], True)

  def test_lock_reset_restore(self):
    s, p = self.make()
    p.d["LaneChangeEnabledLock"] = True
    self.assertEqual(s.set("LaneChangeEnabled", 1)[0], 409)
    s.set("AutoLaneChangeSpeed", 80)
    self.assertEqual(s.reset("AutoLaneChangeSpeed")[0], 200)
    self.assertEqual(p.d["AutoLaneChangeSpeed"], 50)
    backup = s.backup()
    p.d["AutoLaneChangeSpeed"] = 20
    code, out = s.restore(backup)
    self.assertEqual(code, 200)
    self.assertEqual(p.d["AutoLaneChangeSpeed"], 50)


class TestSoftwareSystemRemote(unittest.TestCase):
  def test_update_steps(self):
    p = FakeParams()
    self.assertEqual(gcweb.software(p)["step"], "check")
    p.d["UpdaterFetchAvailable"] = True
    self.assertEqual(gcweb.software(p)["step"], "download")
    p.d["UpdateAvailable"] = True
    self.assertEqual(gcweb.software(p)["step"], "install")
    code, _ = gcweb.update(FakeState(engaged=False, moving=True), p)
    self.assertEqual(code, 409)
    code, _ = gcweb.update(FakeState(engaged=False, moving=False), p)
    self.assertEqual(code, 200)
    self.assertIs(p.d["DoReboot"], True)
    p.d["UpdaterState"] = "downloading..."
    self.assertEqual(gcweb.software(p)["step"], "")

  def test_system(self):
    p = FakeParams()
    self.assertEqual(gcweb.system_action("reboot", FakeState(engaged=True), p)[0], 409)
    self.assertEqual(gcweb.system_action("restart", FakeState(started=False), p)[0], 409)
    self.assertEqual(gcweb.system_action("restart", FakeState(started=True), p)[0], 200)
    self.assertIs(p.d["OnroadCycleRequested"], True)
    self.assertEqual(gcweb.system_action("reboot", FakeState(), p)[0], 200)
    self.assertIs(p.d["DoReboot"], True)
    self.assertEqual(gcweb.system_action("shutdown", FakeState(), p)[0], 400)

  def test_remote(self):
    p = FakeParams()
    moving = FakeState(parked=False)
    parked = FakeState(parked=True)
    self.assertEqual(gcweb.remote_change({"op": "learn", "action": "lane_left", "gesture": "short"}, moving, p)[0], 409)
    self.assertEqual(gcweb.remote_change({"op": "learn", "action": "x", "gesture": "short"}, parked, p)[0], 400)
    self.assertEqual(gcweb.remote_change({"op": "learn", "action": "lane_left", "gesture": "long"}, parked, p)[0], 200)
    self.assertRegex(p.d["BtRemoteLearn"], r"^lane_left\|long\|[0-9a-f]{32}$")
    self.assertEqual(gcweb.remote_change({"op": "set", "slot": "key:115@short", "action": "noo_toggle", "previous": ""},
                                         parked, p)[0], 409)  # still learning
    gcweb.remote_change({"op": "learn_cancel"}, moving, p)
    self.assertEqual(gcweb.remote_change({"op": "set", "slot": "key:115@short", "action": "noo_toggle", "previous": ""},
                                         parked, p)[0], 200)
    self.assertEqual(json.loads(p.d["BtRemoteMapping"]), {"key:115@short": "noo_toggle"})
    self.assertEqual(gcweb.remote_snapshot(p)["mapping"], {"key:115@short": "noo_toggle"})
    gcweb.remote_change({"op": "clear"}, parked, p)
    self.assertNotIn("BtRemoteMapping", p.d)


class TestLogsAndFiles(unittest.TestCase):
  def test_routes_delete(self):
    with tempfile.TemporaryDirectory() as root:
      for seg in ("2026-12-08--10-00-00--0", "2026-12-08--10-00-00--1", "2026-12-08--11-00-00--0"):
        os.makedirs(os.path.join(root, seg))
        with open(os.path.join(root, seg, "qlog.zst"), "wb") as f:
          f.write(b"x")
      with open(os.path.join(root, "2026-12-08--11-00-00--0", "qcamera.ts"), "wb") as f:
        f.write(b"xx")
      open(os.path.join(root, "2026-12-08--11-00-00--0", "rlog.lock"), "w").close()
      onroad = gcweb.routes(True, root)
      self.assertEqual([r["route"] for r in onroad], ["2026-12-08--10-00-00"])
      offroad = gcweb.routes(False, root)
      self.assertEqual(len(offroad), 2)
      names = [f["name"] for r in offroad for s in r["segments"] for f in s["files"]]
      self.assertIn("qcamera.ts", names)
      with self.assertRaises(FileNotFoundError):
        gcweb.open_log("2026-12-08--10-00-00--0", "../x", root)
      self.assertEqual(gcweb.delete_routes(["2026-12-08--11-00-00"], True, root)[0], 409)
      self.assertEqual(gcweb.delete_routes(None, False, root)[0], 200)
      self.assertEqual(os.listdir(root), [])

  def test_screen_files(self):
    with tempfile.TemporaryDirectory() as d:
      open(os.path.join(d, "20261208-100000.mp4"), "w").close()
      open(os.path.join(d, "notes.txt"), "w").close()
      self.assertEqual([f["name"] for f in gcweb.list_files(folder=d, now=1e12)], ["20261208-100000.mp4"])
      self.assertIsNone(gcweb.file_path("screen", "../x.mp4", d))
      self.assertIsNone(gcweb.file_path("road", "a.mp4", d))


class TestMedia(unittest.TestCase):
  def test_range(self):
    self.assertEqual(media.media_range("bytes=10-19", 100), (10, 20))
    with self.assertRaises(ValueError):
      media.media_range("bytes=5-2", 100)

  def test_replay_from_zstd_log(self):
    import zstandard
    from cereal import messaging
    events = []
    m = messaging.new_message("initData")
    m.initData.wallTimeNanos = 1_765_000_000 * 10**9
    m.logMonoTime = 1_000_000_000
    events.append(m)
    for i in range(30):
      cs = messaging.new_message("carState")
      cs.logMonoTime = 1_000_000_000 + i * 50_000_000
      cs.carState.vEgo = 10.0
      events.append(cs)
    raw = b"".join(e.to_bytes() for e in events)
    data = media.read_log(io.BytesIO(zstandard.ZstdCompressor().compress(raw)))
    out = media.replay_data(data)
    self.assertAlmostEqual(out["points"][0][1]["speed"], 36.0)


class TestServer(unittest.TestCase):
  def setUp(self):
    self.params = FakeParams()
    state = FakeState(known=True)
    settings = gcweb.Settings(state, self.params, rows_fn=lambda: TestSettings.ROWS)
    self.srv = gcweb.Server(("127.0.0.1", 0), "pw", state=state, settings=settings, params=self.params)
    threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    self.port = self.srv.server_address[1]

  def tearDown(self):
    self.srv.shutdown()
    self.srv.server_close()

  def request(self, method, path, body=None, auth=True, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
    h = dict(headers or {})
    if auth:
      h["Authorization"] = "Basic " + base64.b64encode(b"gc:pw").decode()
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data

  def test_auth_and_origin(self):
    self.assertEqual(self.request("GET", "/api/device.json", auth=False)[0], 401)
    status, data = self.request("GET", "/api/settings.json")
    self.assertEqual(status, 200)
    self.assertEqual(len(json.loads(data)["rows"]), 4)
    origin = f"http://127.0.0.1:{self.port}"
    body = {"key": "AutoLaneChangeSpeed", "value": 60}
    self.assertEqual(self.request("POST", "/api/settings", body, headers={"Origin": "http://evil"})[0], 403)
    self.assertEqual(self.request("POST", "/api/settings", body, headers={"Origin": origin})[0], 403)  # no X-GC-Action
    status, _ = self.request("POST", "/api/settings", body, headers={"Origin": origin, "X-GC-Action": "set-setting",
                                                                     "Content-Type": "application/json"})
    self.assertEqual(status, 200)
    self.assertEqual(self.params.d["AutoLaneChangeSpeed"], 60)

  def test_page_and_public(self):
    status, page = self.request("GET", "/")
    self.assertEqual(status, 200)
    self.assertIn("GC 웹".encode(), page)
    self.assertEqual(self.request("GET", "/logo.png", auth=False)[0], 200)


class TestWords(unittest.TestCase):
  def test_no_fork_names_in_page(self):
    with open(os.path.join(HERE, "page.html"), encoding="utf-8") as f:
      self.assertIsNone(FORK_WORDS.search(f.read()))


if __name__ == "__main__":
  unittest.main()
