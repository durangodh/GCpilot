"""s20/ui/hud_extra.py: selfdriveState timeout alerts, the target steering angle against controlsd's own formula,
battery / traffic light parsing, and the brake light decoding against the car's DBC."""
import json, math, os, tempfile, unittest

from s20.ui import hud_extra as hx


class TestSelfdriveWatch(unittest.TestCase):
  def test_comma_ui_rules(self):
    w = hx.SelfdriveWatch()
    self.assertIsNone(w.alert(False, 100.0, True, 99.9, True))  # offroad: never
    self.assertIsNone(w.alert(True, 100.0, False, 0.0, False))   # just went onroad: 5 s grace
    self.assertIsNone(w.alert(True, 104.9, False, 0.0, False))
    self.assertEqual(w.alert(True, 105.5, False, 0.0, False), hx.WAITING)  # nothing from selfdrived since
    self.assertEqual(w.alert(True, 106.0, True, 90.0, True)[4], "selfdriveWaiting")  # only an old drive's message
    self.assertIsNone(w.alert(True, 107.0, True, 106.9, True))  # selfdrived up
    self.assertIsNone(w.alert(True, 111.9, True, 106.9, True))  # 5.0 s old: still fine
    a = w.alert(True, 112.0, True, 106.9, True)  # > 5 s old while engaged: full-screen red takeover
    self.assertEqual(a, hx.UNRESPONSIVE)
    self.assertEqual((a[0], a[1], a[2], a[3]), ("즉시 운전하세요", "시스템 응답 없음", "critical", "full"))
    self.assertEqual(w.alert(True, 121.8, True, 106.9, True), hx.UNRESPONSIVE)
    self.assertEqual(w.alert(True, 122.0, True, 106.9, True), hx.UNRESPONSIVE_PERMANENT)  # after 10 s of takeover
    self.assertEqual(w.alert(True, 112.0, True, 106.9, False), hx.UNRESPONSIVE_PERMANENT)  # not engaged: no takeover
    self.assertIsNone(w.alert(False, 130.0, True, 106.9, True))  # offroad again resets the start
    self.assertIsNone(w.alert(True, 131.0, True, 106.9, True))


class TestPlanSource(unittest.TestCase):
  def test_labels(self):
    self.assertEqual([hx.plan_label(True, s) for s in ("cruise", "lead0", "lead1", "e2e", "")],
                     ["ACC", "LEAD", "LEAD", "E2E", "ACC"])
    self.assertEqual(hx.plan_label(False, "e2e"), "OFF")  # paused / gas / stock SCC / not engaged

  def test_held_half_a_second(self):
    p = hx.PlanSource()
    self.assertEqual(p.update(True, "cruise", 0.0), "ACC")     # after OFF: at once
    self.assertEqual(p.update(True, "e2e", 0.1), "ACC")        # a flip: held
    self.assertEqual(p.update(True, "cruise", 0.2), "ACC")
    self.assertEqual(p.update(True, "e2e", 0.3), "ACC")        # the hold starts again
    self.assertEqual(p.update(True, "e2e", 0.7), "ACC")
    self.assertEqual(p.update(True, "e2e", 0.8), "E2E")        # 0.5 s of E2E
    self.assertEqual(p.update(True, "lead0", 0.9), "E2E")
    self.assertEqual(p.update(False, "lead0", 1.0), "OFF")     # OFF at once
    self.assertEqual(p.update(True, "lead0", 1.1), "LEAD")


def genesis():
  from opendbc.car.hyundai.interface import CarInterface
  return CarInterface.get_non_essential_params("HYUNDAI_GENESIS")


class TestSteerTarget(unittest.TestCase):
  def test_inverse_of_controlsd(self):
    from opendbc.car.vehicle_model import VehicleModel
    cp = genesis()
    t = hx.SteerTarget()
    self.assertIsNone(t.angle(0.01, 20.0, 1.0, 15.0, 0.0, 0.0))  # no car yet
    t.set_car(cp)
    vm = VehicleModel(cp)
    for curv, v, x, sr, roll, offset in ((0.0, 20.0, 1.0, 16.5, 0.0, 0.0), (0.01, 15.0, 0.9, 15.2, 0.02, 1.5),
                                         (-0.004, 30.0, 1.1, 17.0, -0.03, -0.8), (0.05, 0.0, 1.0, 16.5, 0.0, 0.3)):
      a = t.angle(curv, v, x, sr, roll, offset)
      # controlsd: curvature = -VM.calc_curvature(radians(steeringAngleDeg - angleOffsetDeg), vEgo, roll)
      vm.update_params(x, sr)
      self.assertAlmostEqual(-vm.calc_curvature(math.radians(a - offset), v, roll), curv, places=6)
      # latcontrol_angle's own target for the same inputs
      self.assertAlmostEqual(a, math.degrees(vm.get_steer_from_curvature(-curv, v, roll)) + offset, places=6)
    self.assertAlmostEqual(t.angle(0.0, 20.0, 1.0, 15.0, 0.0, 2.0), 2.0, places=6)  # straight: just the offset
    self.assertAlmostEqual(t.angle(0.01, 10.0, 1.0, -1.0, 0.0, 0.0), t.angle(0.01, 10.0, 1.0, cp.steerRatio, 0.0, 0.0))

  def test_empty_car_params(self):
    from opendbc.car.structs import car
    t = hx.SteerTarget()
    t.set_car(car.CarParams.new_message())  # wheelbase 0: no model instead of a division by zero
    self.assertIsNone(t.vm)


class TestBattery(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()

  def tearDown(self):
    self.tmp.cleanup()

  def write(self, files):
    for path, text in files.items():
      p = os.path.join(self.tmp.name, path)
      os.makedirs(os.path.dirname(p), exist_ok=True)
      with open(p, "w") as f:
        f.write(text + "\n")

  def test_samsung_charging(self):  # sec_battery: mA, + charging, battery/online = cable type
    self.write({"battery/capacity": "72", "battery/status": "Charging", "battery/current_now": "1234",
                "battery/batt_full_capacity": "85", "battery/online": "3", "battery/charge_type": "Fast"})
    b = hx.battery(self.tmp.name)
    self.assertEqual(b, {"pct": 72, "state": "charging", "ma": 1234, "mv": None, "plug": "ac", "plugged": True, "fast": True})

  def test_voltage_units(self):  # power_supply ABI uV; mV on some kernels; voltage_avg when voltage_now is missing
    self.write({"battery/capacity": "92", "battery/status": "Discharging", "battery/current_now": "-1145",
                "battery/batt_full_capacity": "85", "battery/voltage_now": "4052000"})
    self.assertEqual(hx.battery(self.tmp.name)["mv"], 4052)
    self.write({"battery/voltage_now": "4052"})
    self.assertEqual(hx.battery(self.tmp.name)["mv"], 4052)
    self.write({"battery/voltage_now": "0", "battery/voltage_avg": "3980000"})
    self.assertEqual(hx.battery(self.tmp.name)["mv"], 3980)
    self.write({"battery/voltage_avg": "garbage"})
    self.assertIsNone(hx.battery(self.tmp.name)["mv"])

  def test_samsung_held_at_charge_limit(self):
    self.write({"battery/capacity": "85", "battery/status": "Not charging", "battery/current_now": "-35",
                "battery/batt_full_capacity": "85", "battery/online": "4"})
    b = hx.battery(self.tmp.name)
    self.assertEqual((b["state"], b["ma"], b["plug"], b["plugged"]), ("not_charging", -35, "usb", True))

  def test_samsung_unplugged(self):
    self.write({"battery/capacity": "60", "battery/status": "Discharging", "battery/current_now": "-450",
                "battery/batt_full_capacity": "85", "battery/online": "1"})
    b = hx.battery(self.tmp.name)
    self.assertEqual((b["state"], b["ma"], b["plug"], b["plugged"]), ("discharging", -450, "", False))

  def test_standard_microamps_and_inverted_sign(self):  # Linux ABI uA; a Qualcomm gauge counting discharge as +
    self.write({"battery/capacity": "50", "battery/status": "Discharging", "battery/current_now": "800000",
                "usb/online": "0"})
    self.assertEqual(hx.battery(self.tmp.name)["ma"], -800)
    self.write({"battery/status": "Charging", "battery/current_now": "-1500000", "usb/online": "1"})
    b = hx.battery(self.tmp.name)
    self.assertEqual((b["ma"], b["plug"], b["plugged"]), (1500, "usb", True))

  def test_no_battery(self):
    self.assertIsNone(hx.battery(self.tmp.name))
    self.write({"battery/capacity": "50", "battery/present": "0"})
    self.assertIsNone(hx.battery(self.tmp.name))
    self.write({"battery/present": "1"})
    self.assertIsNone(hx.battery(self.tmp.name)["ma"])  # no current file: unknown


class TestTrafficLight(unittest.TestCase):
  NOW = 1_700_000_000.0

  def root(self, signal, age=0.5):
    return {"traffic_signal": signal, "stream_updated_at_ms": {"traffic_signal": int((self.NOW - age) * 1000)}}

  def test_red_with_left_arrow(self):
    sig = {"distance_m": 120.4, "signals": [{"guide": "straight", "state": "red", "remaining_sec": 23},
                                            {"guide": "left", "state": "protected-Movement-Allowed", "remaining_sec": 12},
                                            {"guide": "right", "state": "green", "remaining_sec": 40}]}
    self.assertEqual(hx.traffic_light(self.root(sig, age=1.0), self.NOW), {"dist": 120, "lamps": [["red", 22], ["left", 11]]})

  def test_green_left_red_and_unknown_time(self):
    sig = {"distance": 80, "signals": [{"guide": "직진", "state": "녹색"}, {"guide": "좌회전", "state": "적색", "remain_sec": 30}]}
    self.assertEqual(hx.traffic_light(self.root(sig), self.NOW), {"dist": 80, "lamps": [["green", -1]]})
    sig = {"distance_m": 50, "signals": [{"state": "yellow", "remaining_sec": 2}]}  # one unnamed head
    self.assertEqual(hx.traffic_light(self.root(sig), self.NOW)["lamps"], [["yellow", 1]])

  def test_hidden(self):
    sig = {"distance_m": 100, "signals": [{"guide": "straight", "state": "red", "remaining_sec": 10}]}
    self.assertIsNotNone(hx.traffic_light(self.root(sig), self.NOW))
    self.assertIsNone(hx.traffic_light(self.root(sig, age=hx.SIGNAL_STALE_S + 0.5), self.NOW))  # stale
    self.assertIsNone(hx.traffic_light(self.root(dict(sig, blink=True)), self.NOW))  # flashing
    self.assertIsNone(hx.traffic_light(self.root(dict(sig, distance_m=0)), self.NOW))
    self.assertIsNone(hx.traffic_light({"traffic_signal": sig}, self.NOW))  # no receive time
    self.assertIsNone(hx.traffic_light(self.root({"distance_m": 100, "signals": [{"guide": "right", "state": "red"}]}), self.NOW))
    self.assertIsNone(hx.traffic_light(None, self.NOW))

  def test_s20uid_navi_status_carries_it(self):
    try:
      import openpilot.cereal.messaging  # noqa: F401  (s20uid needs msgq built)
    except ImportError:
      raise unittest.SkipTest("needs msgq built") from None
    import time
    import s20.ui.s20uid as u
    with tempfile.TemporaryDirectory() as d:
      now_ms = int(time.time() * 1000)
      root = {"source": "tmap", "traffic_signal": {"distance_m": 60, "signals": [{"guide": "straight", "state": "green", "remaining_sec": 9}]},
              "stream_updated_at_ms": {"traffic_signal": now_ms}}
      with open(os.path.join(d, "s20navi_guide.json"), "w") as f:
        json.dump(root, f)
      with open(os.path.join(d, "s20navi_ctrl.json"), "w") as f:
        json.dump({"t": time.time(), "apply_kph": 55.0, "apply_source": "lead"}, f)
      saved, u.NAVI_DIR = u.NAVI_DIR, d
      try:
        n = u.navi_status()
      finally:
        u.NAVI_DIR = saved
      self.assertEqual(n["signal"]["lamps"][0][0], "green")
      self.assertEqual(n["apply"], {"kph": 55.0, "source": "lead"})  # the slowdown reason next to the set speed


class TestCanChips(unittest.TestCase):
  def test_decoding_matches_the_dbc(self):
    from opendbc.can.packer import CANPacker
    p = CANPacker("hyundai_can_generated")
    c = hx.CanChips()
    self.assertIsNone(c.brake_lights(0.0))  # nothing yet: unknown
    for on in (1, 0):
      addr, dat, bus = p.make_can_msg("TCS13", 0, {"BrakeLight": on, "DCEnable": 1, "aBasis": 1.0})
      c.update([(addr, dat, bus)], 2.0)
      self.assertEqual(c.brake_lights(2.1), bool(on))
    self.assertIsNone(c.brake_lights(2.0 + hx.CAN_HOLD_S + 0.1))  # gone: unknown
    # our own sends (src 128+) and other buses do not count
    addr, dat, _ = p.make_can_msg("TCS13", 0, {"BrakeLight": 1})
    c.update([(addr, dat, 128), (addr, dat, 2)], 3.0)
    self.assertFalse(c.brake_lights(3.0))


if __name__ == "__main__":
  unittest.main()
