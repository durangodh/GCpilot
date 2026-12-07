import base64
import calendar
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import zlib

from s20.navi import params_extra
from s20.web import catalog, gcweb, media

HERE = os.path.dirname(os.path.abspath(__file__))
FORK_WORDS = re.compile(r"g_blinker|블링커|neokii|네오키|nmirror|엔미러|\beon\b|이온", re.I)


class FakeParams:
  def __init__(self):
    self.d = {}

  def get_bool(self, k):
    return bool(self.d.get(k, False))

  def put_bool(self, k, v):
    self.d[k] = bool(v)

  def get(self, k, return_default=False):
    if k in self.d:
      return self.d[k]
    return {"LongitudinalPersonality": 1, "InitialCruiseSpeedKph": 40}.get(k) if return_default else None

  def put(self, k, v):
    self.d[k] = v

  def remove(self, k):
    self.d.pop(k, None)


class TestMedia(unittest.TestCase):
  def test_nv12_gray_and_size(self):
    w, h, stride = 1928, 1208, 2048
    data = bytes([128]) * (stride * h + stride * h // 2)
    rgb = media.nv12_to_rgb(data, w, h, stride, stride * h)
    self.assertEqual(rgb.shape[2], 3)
    self.assertLessEqual(rgb.shape[1], media.PREVIEW_WIDTH)
    self.assertTrue((abs(rgb.astype(int) - 128) <= 1).all())

  def test_nv12_red(self):
    import numpy as np
    w, h = 8, 4
    y = np.full((h, w), 76, np.uint8)
    uv = np.tile(np.array([85, 255], np.uint8), (h // 2, w // 2))
    rgb = media.nv12_to_rgb(y.tobytes() + uv.tobytes(), w, h, w, w * h)
    self.assertGreater(rgb[0, 0, 0], 200)
    self.assertLess(rgb[0, 0, 1], 40)

  def test_png(self):
    import numpy as np
    out = media.png(np.zeros((2, 3, 3), np.uint8))
    self.assertTrue(out.startswith(b"\x89PNG\r\n\x1a\n"))
    idat = out.index(b"IDAT")
    n = int.from_bytes(out[idat - 4:idat], "big")
    self.assertEqual(len(zlib.decompress(out[idat + 4:idat + 4 + n])), 2 * (1 + 3 * 3))

  def test_range(self):
    self.assertEqual(media.media_range(None, 100), (0, 100))
    self.assertEqual(media.media_range("bytes=10-19", 100), (10, 20))
    self.assertEqual(media.media_range("bytes=90-", 100), (90, 100))
    self.assertEqual(media.media_range("bytes=-10", 100), (90, 100))
    self.assertEqual(media.media_range("bytes=95-500", 100), (95, 100))
    for bad in ("bytes=100-", "bytes=5-2", "bytes=-0", "items=0-1", "bytes=0-1,3-4"):
      with self.assertRaises(ValueError):
        media.media_range(bad, 100)

  def test_replay_from_zstd_log(self):
    import io
    import zstandard
    from openpilot.cereal import messaging
    events = []
    m = messaging.new_message("initData")
    m.initData.wallTimeNanos = 1_765_000_000 * 10**9
    m.logMonoTime = 1_000_000_000
    events.append(m)
    for i in range(30):
      cs = messaging.new_message("carState")
      cs.logMonoTime = 1_000_000_000 + i * 50_000_000
      cs.carState.vEgo = 10.0
      cs.carState.aEgo = 0.5
      events.append(cs)
      rs = messaging.new_message("radarState")
      rs.logMonoTime = cs.logMonoTime + 1
      rs.radarState.leadOne.present = True
      rs.radarState.leadOne.dRel = 30.0
      rs.radarState.leadOne.vLead = 9.0
      events.append(rs)
    raw = b"".join(e.to_bytes() for e in events)
    data = media.read_log(io.BytesIO(zstandard.ZstdCompressor().compress(raw)))
    self.assertEqual(data, raw)
    out = media.replay_data(data)
    self.assertEqual(out["wallTime"], 1_765_000_000)
    first = out["points"][0][1]
    self.assertAlmostEqual(first["speed"], 36.0)
    self.assertAlmostEqual(first["distance"], 30.0)
    self.assertAlmostEqual(first["leadSpeed"], 32.4)
    self.assertEqual(len(out["points"]), 15)
    with self.assertRaises(ValueError):
      media.replay_data(messaging.new_message("initData").to_bytes())


class TestState(unittest.TestCase):
  def sm(self, started=True, enabled=False, speed=0.0, alive=True):
    from openpilot.cereal import messaging
    dev = messaging.new_message("deviceState")
    dev.deviceState.started = started
    dev.deviceState.freeSpacePercent = 55.4
    dev.deviceState.memoryUsagePercent = 40
    dev.deviceState.cpuTempC = [50.0, 61.6]
    sd = messaging.new_message("selfdriveState")
    sd.selfdriveState.enabled = enabled
    sd.selfdriveState.alertText1 = "핸들을 잡으세요"
    cs = messaging.new_message("carState")
    cs.carState.vEgo = speed
    ps = messaging.new_message("pandaStates", 1)
    ps.pandaStates[0].ignitionLine = True
    msgs = {"deviceState": dev.deviceState, "selfdriveState": sd.selfdriveState, "carState": cs.carState,
            "pandaStates": ps.pandaStates}

    class SM:
      def __init__(self):
        self.alive = {k: alive or k == "deviceState" for k in msgs}
        self.valid = dict.fromkeys(msgs, True)

      def __getitem__(self, k):
        return msgs[k]
    return SM()

  def test_read(self):
    s = gcweb.State.read(self.sm())
    self.assertEqual((s["started"], s["engaged"], s["moving"], s["ignition"]), (True, False, False, True))
    self.assertEqual((s["freeSpace"], s["memory"], s["cpuTemp"], s["speed"]), (55, 40, 62, 0.0))
    self.assertEqual(s["alert"], "핸들을 잡으세요")
    self.assertTrue(gcweb.State.read(self.sm(enabled=True))["engaged"])
    self.assertTrue(gcweb.State.read(self.sm(speed=5.0))["moving"])
    unseen = gcweb.State.read(self.sm(alive=False))  # onroad, but selfdrive / car state not heard: assume the worst
    self.assertTrue(unseen["engaged"] and unseen["moving"])
    self.assertFalse(gcweb.State.read(self.sm(started=False, alive=False))["engaged"])


class TestFiles(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp()

  def tearDown(self):
    shutil.rmtree(self.tmp)

  def segment(self, name, files=("qlog.zst", "rlog.zst"), lock=False, mtime=None):
    d = os.path.join(self.tmp, name)
    os.makedirs(d)
    for f in files:
      with open(os.path.join(d, f), "wb") as o:
        o.write(b"x" * 10)
    if lock:
      open(os.path.join(d, "rlog.lock"), "w").close()
    if mtime:
      os.utime(d, (mtime, mtime))

  def test_routes_and_locks(self):
    self.segment("0000000a--0123456789--0", mtime=1000)
    self.segment("0000000a--0123456789--1", lock=True, mtime=1060)
    self.segment("0000000b--abcdef0123--0", mtime=2000)
    self.segment("not-a-segment")
    onroad = gcweb.routes(True, self.tmp)
    self.assertEqual([r["route"] for r in onroad], ["0000000b--abcdef0123", "0000000a--0123456789"])
    self.assertEqual([s["n"] for s in onroad[1]["segments"]], [0])
    offroad = gcweb.routes(False, self.tmp)
    self.assertEqual([s["n"] for s in offroad[1]["segments"]], [0, 1])
    self.assertEqual(offroad[1]["start"], 1000 - 60)
    self.assertEqual(gcweb.delete_routes(["0000000a--0123456789"], True, self.tmp)[0], 409)
    self.assertEqual(gcweb.delete_routes(None, True, self.tmp), (200, "주행 1개를 지웠습니다. 기록 중인 주행 1개는 남겼습니다."))
    self.assertEqual(gcweb.delete_routes(["0000000a--0123456789"], False, self.tmp)[0], 200)
    self.assertEqual(sorted(os.listdir(self.tmp)), ["not-a-segment"])

  def test_open_log_refuses_links_and_names(self):
    self.segment("0000000a--0123456789--0")
    with gcweb.open_log("0000000a--0123456789--0", "qlog.zst", self.tmp) as f:
      self.assertEqual(f.read(), b"x" * 10)
    os.symlink("/etc/passwd", os.path.join(self.tmp, "0000000a--0123456789--0", "rlog"))
    for seg, name in (("0000000a--0123456789--0", "rlog"), ("0000000a--0123456789--0", "../x"), ("..", "qlog.zst")):
      with self.assertRaises(OSError):
        gcweb.open_log(seg, name, self.tmp)

  def test_road_video_time_zone_from_file_times(self):
    kst = 9 * 3600
    start = calendar.timegm((2026, 12, 6, 5, 0, 0))  # UTC
    for i in range(3):
      local = time.strftime("%Y%m%d_%H%M%S", time.gmtime(start + i * 60 + kst))
      p = os.path.join(self.tmp, local + ".mp4")
      open(p, "w").close()
      os.utime(p, (start + i * 60 + 61, start + i * 60 + 61))
    now = start + 1000
    self.assertEqual(gcweb.road_video_at(start + 75, self.tmp, now), ("20261206_140100.mp4", start + 60))
    self.assertIsNone(gcweb.road_video_at(start + 500, self.tmp, now))
    self.assertIsNone(gcweb.road_video_at(start + 75, self.tmp, start + 122))  # the newest one is still written

  def test_build_state(self):
    w = lambda n, t: open(os.path.join(self.tmp, n), "w").write(t)  # noqa: E731
    self.assertEqual(gcweb.build_state(self.tmp), "기록 없음")
    w("built.txt", "1765000000 0123456789abcdef")
    self.assertTrue(gcweb.build_state(self.tmp).startswith("0123456 완료"))
    w("op_error.txt", "1765000100\n[build] fedcba9876543210\n")
    self.assertTrue(gcweb.build_state(self.tmp).startswith("실패 (fedcba9)"))
    w("building.txt", "1765000200\n42\n")
    self.assertEqual(gcweb.build_state(self.tmp), "진행 중 42%")

  def test_password_made_once_and_readable(self):
    p = os.path.join(self.tmp, "share", "gcweb_password")
    a = gcweb.password(p)
    self.assertRegex(a, r"^[a-z2-9]{10}$")
    self.assertEqual(gcweb.password(p), a)
    self.assertEqual(os.stat(p).st_mode & 0o777, 0o644)

  def test_root_command(self):
    os.makedirs(os.path.join(self.tmp, "rootcmd"))
    gcweb.root_command("update", self.tmp)
    names = os.listdir(os.path.join(self.tmp, "rootcmd"))
    self.assertEqual(len(names), 1)
    self.assertTrue(names[0].endswith(".cmd"))
    with open(os.path.join(self.tmp, "rootcmd", names[0])) as f:
      self.assertEqual(f.read(), "update")


class FakeState(gcweb.State):
  def __init__(self, **snap):
    super().__init__(start=False)
    self.snap.update(snap)


class TestServer(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.mkdtemp()
    self.params_dir = os.path.join(self.tmp, "params")
    os.makedirs(self.params_dir)
    os.makedirs(os.path.join(self.tmp, "rootcmd"))
    self.old_dir, params_extra._dir = params_extra._dir, self.params_dir
    self.old_share, gcweb.SHARE = gcweb.SHARE, self.tmp
    self.state = FakeState(known=True)
    self.settings = gcweb.Settings(self.state, self.tmp, FakeParams())
    self.srv = gcweb.Server(("127.0.0.1", 0), "secret12", self.state, self.settings)
    threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    self.host = f"127.0.0.1:{self.srv.server_address[1]}"
    self.auth = "Basic " + base64.b64encode(b"gc:secret12").decode()

  def tearDown(self):
    self.srv.shutdown()
    self.srv.server_close()
    params_extra._dir, gcweb.SHARE = self.old_dir, self.old_share
    shutil.rmtree(self.tmp)

  def request(self, method, path, body=None, action=None, auth=True, origin=True):
    c = http.client.HTTPConnection(self.host, timeout=10)
    headers = {}
    if auth:
      headers["Authorization"] = self.auth
    if body is not None:
      body = json.dumps(body).encode()
      headers["Content-Type"] = "application/json"
    if origin:
      headers["Origin"] = "http://" + self.host
    if action:
      headers["X-GC-Action"] = action
    c.request(method, path, body, headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data), r

  def test_auth(self):
    status, _, r = self.request("GET", "/", auth=False)
    self.assertEqual(status, 401)
    self.assertIn('realm="GC Web"', r.getheader("WWW-Authenticate"))
    status, body, r = self.request("GET", "/")
    self.assertEqual(status, 200)
    self.assertIn("<title>GC 웹</title>", body.decode())
    self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
    self.assertEqual(json.loads(self.request("GET", "/manifest.webmanifest", auth=False)[1])["name"], "GC 웹")
    status, body, _ = self.request("GET", "/icon-192.png", auth=False)
    self.assertEqual((status, body[:4]), (200, b"\x89PNG"))

  def test_settings_change_and_reset(self):
    status, data, _ = self.request("GET", "/api/settings.json")
    self.assertEqual(status, 200)
    rows = {r["key"]: r for r in data["rows"]}
    toggle = next(r for r in data["rows"] if r["kind"] == "toggle")
    stepper = next(r for r in data["rows"] if r["kind"] == "stepper")
    new = 1 - toggle["value"]
    self.assertEqual(self.request("POST", "/api/settings", {"key": toggle["key"], "value": new})[0], 403)
    self.assertEqual(self.request("POST", "/api/settings", {"key": toggle["key"], "value": new}, "set-setting", origin=False)[0], 403)
    status, data, _ = self.request("POST", "/api/settings", {"key": toggle["key"], "value": new}, "set-setting")
    self.assertEqual((status, data["row"]["value"]), (200, new))
    self.assertEqual(params_extra.get_int(toggle["key"], self.params_dir), new)
    self.assertEqual(self.request("POST", "/api/settings", {"key": stepper["key"], "value": stepper["max"] + 1}, "set-setting")[0], 409)
    status, data, _ = self.request("POST", "/api/settings/reset", {"key": toggle["key"]}, "reset-setting")
    self.assertEqual((status, data["row"]["value"]), (200, toggle["default"]))
    self.assertEqual(self.request("POST", "/api/settings", {"key": "GithubSshKeys", "value": 1}, "set-setting")[0], 400)
    self.assertIn("LongitudinalPersonality", rows)

  def test_restart_setting_waits_for_disengage(self):
    self.state.snap.update(started=True, engaged=True)
    self.assertEqual(self.request("POST", "/api/settings", {"key": "AlphaLongitudinalEnabled", "value": 1}, "set-setting")[0], 409)
    self.state.snap.update(engaged=False)
    self.assertEqual(self.request("POST", "/api/settings", {"key": "AlphaLongitudinalEnabled", "value": 1}, "set-setting")[0], 200)
    self.assertTrue(self.settings.bridge.params.d["AlphaLongitudinalEnabled"])

  def test_backup_and_restore(self):
    _, data, r = self.request("GET", "/api/settings-backup.json")
    self.assertIn("attachment", r.getheader("Content-Disposition"))
    stepper = next(r for r in self.settings.rows() if r["kind"] == "stepper" and r["max"] > r["value"])
    data["values"][stepper["key"]] = stepper["value"] + stepper["step"]
    data["values"]["NotASetting"] = 3
    status, out, _ = self.request("POST", "/api/settings/restore", data, "restore-settings")
    self.assertEqual((status, out["output"]), (200, "1개 바꿨습니다."))
    self.assertEqual(params_extra.get_int(stepper["key"], self.params_dir), stepper["value"] + stepper["step"])

  def test_system_and_update(self):
    self.state.snap.update(started=True, engaged=True, moving=True)
    self.assertEqual(self.request("POST", "/api/system", {"action": "reboot"}, "system")[0], 409)
    self.assertEqual(self.request("POST", "/api/update", {"now": False}, "update")[0], 200)
    self.assertEqual(self.request("POST", "/api/update", {"now": True}, "update")[0], 409)
    self.state.snap.update(engaged=False, moving=False)
    self.assertEqual(self.request("POST", "/api/system", {"action": "rm -rf"}, "system")[0], 400)
    self.assertEqual(self.request("POST", "/api/system", {"action": "restart"}, "system")[0], 200)
    cmds = sorted(open(os.path.join(self.tmp, "rootcmd", n)).read() for n in os.listdir(os.path.join(self.tmp, "rootcmd")))
    self.assertEqual(cmds, ["restart", "update"])

  def test_remote(self):
    from s20.glb.params import Params as GlbParams
    p = GlbParams(self.params_dir)
    p.put("BtRemoteMapping", json.dumps({"key:115@short": "res"}))
    _, data, _ = self.request("GET", "/api/remote.json")
    self.assertEqual(data["mapping"], {"key:115@short": "res"})
    self.assertIn(["lane_left", "차로 좌"], data["actions"])
    body = {"op": "set", "slot": "key:115@long", "action": "gap", "previous": ""}
    self.assertEqual(self.request("POST", "/api/remote", body, "remote")[0], 200)
    self.assertEqual(json.loads(p.get("BtRemoteMapping")), {"key:115@short": "res", "key:115@long": "gap"})
    self.assertEqual(self.request("POST", "/api/remote", body, "remote")[0], 409)  # stale "previous"
    self.assertEqual(self.request("POST", "/api/remote", {"op": "learn", "action": "set", "gesture": "double"}, "remote")[0], 200)
    self.assertTrue(p.get("BtRemoteLearn").startswith(b"set|double|"))
    self.state.snap.update(started=True, engaged=True)
    self.assertEqual(self.request("POST", "/api/remote", {"op": "clear"}, "remote")[0], 409)

  def test_videos(self):
    road = os.path.join(self.tmp, "road")
    os.makedirs(road)
    with open(os.path.join(road, "20261206_140000.mp4"), "wb") as f:
      f.write(bytes(range(256)) * 4)
    old = gcweb.VIDEO_DIRS["road"]
    gcweb.VIDEO_DIRS["road"] = road
    try:
      old_time = gcweb.wall() - 100
      os.utime(os.path.join(road, "20261206_140000.mp4"), (old_time, old_time))
      _, data, _ = self.request("GET", "/api/files.json")
      self.assertEqual([f["name"] for f in data["road"]], ["20261206_140000.mp4"])
      c = http.client.HTTPConnection(self.host, timeout=10)
      c.request("GET", "/files/road/20261206_140000.mp4", headers={"Authorization": self.auth, "Range": "bytes=256-511"})
      r = c.getresponse()
      self.assertEqual((r.status, r.getheader("Content-Range"), r.read()), (206, "bytes 256-511/1024", bytes(range(256))))
      c.close()
      self.assertEqual(self.request("GET", "/files/road/..%2Fsecret.mp4")[0], 404)
      self.assertEqual(self.request("POST", "/api/files/delete", {"kind": "road", "name": "../x.mp4"}, "delete-file")[0], 400)
      self.assertEqual(self.request("POST", "/api/files/delete", {"kind": "road", "name": "20261206_140000.mp4"}, "delete-file")[0], 200)
      self.assertEqual(os.listdir(road), [])
    finally:
      gcweb.VIDEO_DIRS["road"] = old

  def test_camera_waits(self):
    self.srv.preview._capture = lambda: None
    self.assertEqual(self.request("GET", "/api/road.jpg")[0], 503)


class TestPage(unittest.TestCase):
  def setUp(self):
    with open(os.path.join(HERE, "page.html"), encoding="utf-8") as f:
      self.page = f.read()

  def test_every_element_exists(self):
    ids = set(re.findall(r'id="([\w-]+)"', self.page))
    used = set(re.findall(r"\$\('#([\w-]+)'\)", self.page)) | set(re.findall(r"getElementById\('([\w-]+)'\)", self.page))
    self.assertEqual(used - ids, set())

  def test_actions_match_server(self):
    sent = set(re.findall(r"'(/api/[\w/-]+)', '([\w-]+)'", self.page))
    for path, action in sent:
      self.assertEqual(gcweb.ACTIONS.get(path), action, path)
    self.assertGreaterEqual(len(sent), 6)

  def test_no_fork_names_or_raw_keys(self):
    text = re.sub(r"<script>.*</script>", "", self.page, flags=re.S)
    self.assertIsNone(FORK_WORDS.search(self.page))
    rows = catalog.screen_rows()
    for r in rows:
      self.assertNotIn(r["key"], text)
      self.assertIsNone(FORK_WORDS.search(r["title"] + r["desc"]), r["key"])
    for key, (title, desc, _) in catalog.EXTRA_INFO.items():
      self.assertIsNone(FORK_WORDS.search(title + desc), key)

  @unittest.skipUnless(shutil.which("node"), "node")
  def test_script_parses(self):
    script = re.search(r"<script>(.*)</script>", self.page, re.S).group(1)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
      f.write(script)
    try:
      r = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
      self.assertEqual(r.returncode, 0, r.stderr)
    finally:
      os.remove(f.name)


class TestCatalog(unittest.TestCase):
  def test_remote_actions_are_the_remote_commands(self):
    from s20.glb.hud_remote import ALL_COMMANDS
    self.assertEqual({a for a, _ in catalog.remote_actions()}, set(ALL_COMMANDS))

  def test_panels_follow_the_screen(self):
    with open(catalog.SOURCE, encoding="utf-8") as f:
      src = f.read()
    order = catalog.panel_order(src)
    self.assertEqual(list(order)[:3], ["장치", "네트워크", "UI 설정"])
    methods = set(re.findall(r"private void (\w+)\(\)\s*\{", src))
    for method, panel in catalog.PANELS.items():
      self.assertIn(method, methods)
      self.assertIn(panel, order)
    panels = [r["group"].split(" · ")[0] for r in catalog.screen_rows()]
    self.assertNotIn("기타", panels)  # every row sits in one of the screen's panels
    places = [order[p] for p in panels]
    self.assertEqual(places, sorted(places))  # the web lists the panels in the screen's order
    groups = {r["key"]: r["group"] for r in catalog.screen_rows()}
    self.assertEqual(groups["ShowMapboxMap"], "UI 설정 · 주행 화면")
    self.assertEqual(groups["LongitudinalPersonality"], "롱컨")
    self.assertEqual(groups["IsLdwEnabled"], "조향")
    self.assertNotIn("OpenpilotEnabledToggle", groups)  # always on (launch_s20.sh), not a setting any more
    self.assertNotIn("IsMetric", groups)

  def test_every_row_changeable_with_a_title(self):
    rows = catalog.catalog({})
    self.assertGreater(len(rows), 90)
    for r in rows:
      self.assertTrue(r["title"] and r["title"] != r["key"], r["key"])
      self.assertLessEqual(r["min"], r["max"])


if __name__ == "__main__":
  unittest.main()
