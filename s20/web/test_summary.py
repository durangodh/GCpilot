import base64
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from s20.web import gcweb, summary
from s20.web import test_gcweb as tg

T0 = 1_000_000_000  # ns


def _log(samples, lead=None, extra=()):
  """a log of 10 Hz samples: (v, a, request, long_on, lat_on, enabled, desired_curv, curv, steering_pressed)"""
  from cereal import messaging
  events = []
  for i, (v, a, req, lon, lat, en, dcurv, curv, steer) in enumerate(samples):
    t = T0 + i * 100_000_000
    cs = messaging.new_message("carState")
    cs.logMonoTime = t
    cs.carState.vEgo, cs.carState.aEgo, cs.carState.steeringPressed = v, a, steer
    cs.carState.cruiseState.enabled = True
    cc = messaging.new_message("carControl")
    cc.logMonoTime = t - 1_000_000
    cc.carControl.longActive, cc.carControl.latActive = lon, lat
    cc.carControl.actuators.accel = req
    sd = messaging.new_message("selfdriveState")
    sd.logMonoTime = t - 1_000_000
    sd.selfdriveState.enabled = en
    ctl = messaging.new_message("controlsState")
    ctl.logMonoTime = t - 1_000_000
    ctl.controlsState.desiredCurvature, ctl.controlsState.curvature = dcurv, curv
    events += [cc, sd, ctl]
    if lead is not None:
      rs = messaging.new_message("radarState")
      rs.logMonoTime = t - 1_000_000
      d, vl = lead(i)
      rs.radarState.leadOne.status = d is not None
      if d is not None:
        rs.radarState.leadOne.dRel, rs.radarState.leadOne.vLead = d, vl
      events.append(rs)
    events.append(cs)
  for e in extra:
    events.append(e)
  return b"".join(e.to_bytes() for e in events)


def _segment(data: bytes, t0: float = 0.0) -> dict:
  seg = summary.SegmentReader(t0)
  seg.read(data)
  return seg.result()


class TestSummary(unittest.TestCase):
  def test_stop_behind_lead_start_and_standstill(self):
    # 30 km/h, slowing to a stop 5 m behind a stopped lead, 3 s stopped (asking -3.7 to hold), the lead goes, then ego
    samples = []
    v = 8.3
    for _ in range(40):
      samples.append((v, -1.0, -1.0, True, True, True, 0.0, 0.0, False))
      v = max(0.0, v - 0.21)
    samples += [(0.0, 0.0, -3.7, True, True, True, 0.0, 0.0, False)] * 30
    samples += [(1.0, 1.0, 1.0, True, True, True, 0.0, 0.0, False)] * 10

    def lead(i):
      return (5.0, 0.0) if i < 60 else (6.0, 2.0)
    out = summary.combine([_segment(_log(samples, lead))])
    long = out["long"]
    self.assertEqual(long["stops"], 1)
    self.assertEqual(long["stop_events"][0]["lead_m"], 5.0)
    self.assertEqual(long["starts_behind_lead"], 1)
    self.assertAlmostEqual(long["start_delay_s"]["median"], 1.0, delta=0.15)  # the lead at 6.0 s, ego at 7.0 s
    # the stop hold's -3.7 at a standstill is no accel error
    self.assertGreater(long["accel_by_speed_kph"]["0-20"]["request_min"], -3.7)
    self.assertEqual(out["drive"]["disengagements"], 0)

  def test_hard_brake_across_two_segments_is_one(self):
    s1 = [(15.0, -3.0, -2.8, True, True, True, 0.0, 0.0, False)] * 10
    s2 = [(12.0, -3.4, -3.0, True, True, True, 0.0, 0.0, False)] * 10
    a = _segment(_log([(15.0, 0.0, 0.0, True, True, True, 0.0, 0.0, False)] * 590 + s1), 0.0)
    b = _segment(_log(s2), 60.0)
    out = summary.combine([a, b])
    self.assertEqual(out["long"]["hard_brakes"], 1)
    self.assertEqual(out["long"]["hard_brake_events"][0]["min_accel"], -3.4)
    self.assertNotIn("_seg", out["long"]["hard_brake_events"][0])

  def test_lat_error_sign_and_driver_steering(self):
    # 20 m/s, desired 1.2 m/s^2 left, the car makes 1.0: +0.2 (less to the left); the driver's steering is left out
    dc = 1.2 / 400
    samples = [(20.0, 0.0, 0.0, True, True, True, dc, 1.0 / 400, False)] * 50
    samples += [(20.0, 0.0, 0.0, True, True, True, dc, -1.0 / 400, True)] * 50
    out = summary.combine([_segment(_log(samples))])
    left = out["lat"]["curves"]["left"]
    self.assertAlmostEqual(left["lat_accel_error_mean"], 0.2, places=2)
    self.assertNotIn("right", out["lat"]["curves"])
    self.assertEqual(out["lat"]["steer_overrides"], 1)
    self.assertAlmostEqual(out["lat"]["steer_override_seconds"], 5.0, delta=0.2)

  def test_disengage_with_brake(self):
    samples = [(10.0, 0.0, 0.0, True, True, True, 0.0, 0.0, False)] * 20
    samples += [(10.0, -1.0, 0.0, False, False, False, 0.0, 0.0, False)] * 20
    from cereal import log
    data = _log(samples)
    # the brake pressed at the moment openpilot let go
    events = []
    for ev in log.Event.read_multiple_bytes(data):
      m = ev.as_builder()
      if m.which() == "carState" and m.logMonoTime >= T0 + 20 * 100_000_000:
        m.carState.brakePressed = True
      events.append(m)
    out = summary.combine([_segment(b"".join(e.to_bytes() for e in events))])
    self.assertEqual(out["drive"]["disengagements"], 1)
    self.assertEqual(out["drive"]["disengage_events"][0]["cause"], "brake")
    self.assertEqual(out["drive"]["disengage_events"][0]["t"], 2.0)

  def test_pick_routes_by_day(self):
    day = time.mktime((2026, 12, 18, 9, 0, 0, 0, 0, -1))
    rs = [{"route": "a", "start": int(day)}, {"route": "b", "start": int(day - 86400)}]
    self.assertEqual([r["route"] for r in summary.pick_routes(rs, None, "2026-12-18")], ["a"])
    self.assertEqual([r["route"] for r in summary.pick_routes(rs, "b", None)], ["b"])

  def test_settings_snapshot(self):
    rows = [{"key": "TrafficLightDetectMode", "title": "신호감지", "kind": "choice", "choices": [(0, "끔"), (2, "정지·출발")],
             "value": 2, "default": 2},
            {"key": "AutoLaneChangeSpeed", "title": "차선변경", "kind": "stepper", "min": 10, "max": 100, "unit": " km/h",
             "value": 50, "default": 50}]
    p = tg.FakeParams()
    p.d["TFollowGap2"] = b"120"
    with mock.patch.object(summary, "NTUNE_DIR", "/nonexistent"):
      snap = summary.settings_snapshot(rows, p)
    self.assertEqual(snap["panels"][0]["choices"], {"0": "끔", "2": "정지·출발"})
    self.assertEqual(snap["panels"][1]["max"], 100)
    self.assertEqual(snap["long_params"]["TFollowGap2"], "120")


class TestSummaryServer(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    seg = os.path.join(self.tmp.name, "0000002a--1234567890--0")
    os.makedirs(seg)
    import zstandard
    raw = _log([(10.0, 0.5, 0.5, True, True, True, 0.0, 0.0, False)] * 50)
    with open(os.path.join(seg, "qlog.zst"), "wb") as f:
      f.write(zstandard.ZstdCompressor().compress(raw))
    self.params = tg.FakeParams()
    state = tg.FakeState(known=True)
    settings = gcweb.Settings(state, self.params, rows_fn=lambda: tg.TestSettings.ROWS)
    self.patch = mock.patch.object(gcweb, "log_root", return_value=self.tmp.name)
    self.patch.start()
    self.srv = gcweb.Server(("127.0.0.1", 0), "pw", state=state, settings=settings, params=self.params)
    threading.Thread(target=self.srv.serve_forever, daemon=True).start()

  def tearDown(self):
    self.srv.shutdown()
    self.srv.server_close()
    self.patch.stop()
    self.tmp.cleanup()

  def get(self, path, auth=True):
    c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
    c.request("GET", path, headers={"Authorization": "Basic " + base64.b64encode(b"gc:pw").decode()} if auth else {})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data

  def test_summary_endpoint(self):
    self.assertEqual(self.get("/api/summary.json", auth=False)[0], 401)
    self.assertEqual(self.get("/api/summary.json?day=bad")[0], 400)
    self.assertEqual(self.get("/api/summary.json?route=../x")[0], 400)
    self.assertEqual(self.get("/api/summary.json?route=nope")[0], 404)
    status, data = self.get("/api/summary.json?route=0000002a--1234567890")
    self.assertEqual(status, 200)
    out = json.loads(data)
    d = out["drives"][0]
    self.assertEqual((d["segments"], d["log"]), (1, ["qlog"]))
    self.assertAlmostEqual(d["drive"]["minutes"], 0.1, places=1)
    self.assertIn("ko", out["about"])
    self.assertEqual(len(out["settings"]["panels"]), len(tg.TestSettings.ROWS))
    # today: the segment's folder was just made
    self.assertEqual(self.get("/api/summary.json")[0], 200)


if __name__ == "__main__":
  unittest.main()
