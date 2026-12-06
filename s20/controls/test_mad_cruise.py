"""g_blinker's Cruise panel settings in MadLong (CruiseHelper with non-default settings)"""
import json
import os
import tempfile
import unittest

from opendbc.car.structs import car
from s20.controls.mad import MadLong, read_navi

BT = car.CarState.ButtonEvent.Type


def cs(kph=60., main=True, buttons=(), brake=False, gas=False, angle=0., blinker=False, scc=False, scc_kph=0.):
  c = car.CarState.new_message()
  c.vEgo = kph / 3.6
  c.cruiseState.available = main
  c.cruiseState.enabled = scc
  c.cruiseState.speed = scc_kph / 3.6
  c.buttonEvents = [car.CarState.ButtonEvent(type=t, pressed=p) for t, p in buttons]
  c.brakePressed, c.gasPressed, c.steeringAngleDeg, c.leftBlinker = brake, gas, angle, blinker
  return c


class Base(unittest.TestCase):
  SETTINGS: dict = {}
  BRAKE_RESUME = False

  def setUp(self):
    self.m = MadLong(save=False, gap=4, drive_mode=3, auto=False, settings=self.SETTINGS, brake_resume=self.BRAKE_RESUME)

  def step(self, n=1, **kw):
    lead, extra = kw.pop("lead", None), {k: kw.pop(k) for k in ("traffic_state", "x_stop", "road_limit") if k in kw}
    lat = kw.pop("lat", True)
    for _ in range(n):
      self.m.update(cs(**kw), lat, lead, None, **extra)

  def press(self, b, kph=60., hold=1, **kw):
    self.step(1, kph=kph, buttons=[(b, True)], **kw)
    self.step(hold - 1, kph=kph, **kw)
    self.step(1, kph=kph, buttons=[(b, False)], **kw)

  def engage(self, kph=80.):
    self.press(BT.decelCruise, kph=kph)  # SET at the current speed
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, kph)

  def brake_pause(self, kph=80.):
    self.step(1, kph=kph, brake=True)
    self.assertFalse(self.m.long_engaged)


class TestButtonModes(Base):
  def test_mode0_basic_unit(self):
    self.m.set_settings({"CruiseSpeedUnitBasic": 5})
    self.engage(72)
    self.press(BT.accelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 77)
    self.press(BT.decelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 72)

  def test_mode1_unit_steps(self):
    self.m.set_settings({"CruiseButtonMode": 1, "CruiseSpeedUnit": 10})
    self.engage(72)
    self.press(BT.accelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 80)  # up to the next 10
    self.press(BT.accelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 90)
    self.press(BT.decelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 80)  # -10
    self.press(BT.decelCruise, kph=95)
    self.assertEqual(self.m.v_cruise_kph, 70)  # mode 1: no sync to the current speed

  def test_mode2_set_syncs_to_current(self):
    self.m.set_settings({"CruiseButtonMode": 2})
    self.engage(72)
    self.press(BT.decelCruise, kph=95)
    self.assertEqual(self.m.v_cruise_kph, 95)  # faster than set + 2: the current speed
    self.press(BT.decelCruise, kph=95)
    self.assertEqual(self.m.v_cruise_kph, 85)

  def test_mode3_speed_table(self):
    self.m.set_settings({"CruiseButtonMode": 3})
    self.engage(72)
    self.press(BT.accelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 90)  # 30 50 70 90 110: the next above 72
    self.press(BT.accelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 110)
    self.press(BT.accelCruise, kph=72)
    self.assertEqual(self.m.v_cruise_kph, 120)  # past the table: the next unit step

  def test_mode3_first_entry_road_limit(self):
    self.m.set_settings({"CruiseButtonMode": 3, "CruiseSpeed1": 0, "AutoRoadSpeedLimitOffset": 5})
    self.engage(40)
    self.step(1, kph=40, road_limit=60)
    self.assertEqual(self.m.speed_table(), [50., 65., 70., 90., 110.])
    self.press(BT.accelCruise, kph=40, road_limit=60)
    self.assertEqual(self.m.v_cruise_kph, 50)
    self.press(BT.accelCruise, kph=40, road_limit=60)
    self.assertEqual(self.m.v_cruise_kph, 65)  # the road's limit + 5
    self.m.set_settings({"CruiseButtonMode": 3, "CruiseSpeed1": 0, "AutoRoadSpeedLimitOffset": -1})
    self.assertEqual(self.m.speed_table()[1], 63.)  # negative offset: x AutoNaviSpeedSafetyFactor 105 %

  def test_long_delay(self):
    self.m.set_settings({"CruiseButtonLongDelay": 100})
    self.engage(72)
    self.press(BT.accelCruise, kph=72, hold=60)  # under 1 s: still a short press
    self.assertEqual(self.m.v_cruise_kph, 73)
    self.press(BT.accelCruise, kph=72, hold=105)
    self.assertEqual(self.m.v_cruise_kph, 80)

  def test_speed_min_never_under_30(self):
    self.m.set_settings({"CruiseSpeedMin": 5})  # g_blinker clips it to MIN_SET_SPEED_KPH (30)
    self.press(BT.decelCruise, kph=10)
    self.assertEqual(self.m.v_cruise_kph, 30)


class TestGas(Base):
  def test_tok_speed(self):
    self.m.set_settings({"AutoGasTokSpeed": 50})
    self.engage(80)
    self.brake_pause(40)
    self.step(1, kph=40)
    self.step(1, kph=40, gas=True)
    self.assertFalse(self.m.long_engaged)  # under 50
    self.step(1, kph=55, gas=True)
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 55)

  def test_cancel_speed(self):
    self.engage(40)
    self.step(1, kph=25, gas=True)
    self.assertFalse(self.m.long_engaged)  # default 30: under it the gas pauses
    self.setUp()
    self.m.set_settings({"AutoGasCancelSpeed": 0})
    self.engage(40)
    self.step(1, kph=25, gas=True)
    self.assertTrue(self.m.long_engaged)  # 0: off

  def test_tap_increment(self):
    for inc, want in ((10, 90), (0, 80)):
      self.setUp()
      self.m.set_settings({"AutoGasTapSpeedIncrement": inc})
      self.engage(80)
      self.step(20, kph=70, gas=True)
      self.step(1, kph=70)
      self.assertEqual(self.m.v_cruise_kph, want)

  def test_resume_from_gas_off(self):
    self.m.set_settings({"AutoResumeFromGas": 0})
    self.engage(80)
    self.brake_pause()
    self.step(1, kph=80)
    self.step(5, kph=80, gas=True)
    self.assertFalse(self.m.long_engaged)

  def test_resume_from_gas_2_tap_at_signal_stop(self):
    for mode, want in ((1, False), (2, True)):
      self.setUp()
      self.m.set_settings({"AutoResumeFromGas": mode})
      self.engage(80)
      self.brake_pause(40)
      self.step(1, kph=40, traffic_state=1)
      self.step(10, kph=40, gas=True, traffic_state=1)  # held: never at a signal stop
      self.assertFalse(self.m.long_engaged)
      self.step(1, kph=40, traffic_state=1)  # a quick tap released
      self.assertEqual(self.m.long_engaged, want)

  def test_resume_guard(self):
    for guard, want in ((1, False), (0, True)):
      self.setUp()
      self.m.set_settings({"AutoGasResumeGuard": guard})
      self.engage(80)
      self.brake_pause()
      self.step(1, kph=80, blinker=True)
      self.step(1, kph=80, gas=True, blinker=True)
      self.assertEqual(self.m.long_engaged, want)
      self.setUp()
      self.m.set_settings({"AutoGasResumeGuard": guard})
      self.engage(80)
      self.brake_pause()
      self.step(1, kph=80)
      self.step(1, kph=80, gas=True, angle=25.)  # the wheel turned: never
      self.assertFalse(self.m.long_engaged)

  def test_resume_speed_modes(self):
    # mode 0 current, 1 the speed before the pause, 2 before the pause with a faster lead, 3 before the pause on a
    # long straight plan after > 1 s of gas
    cases = ((0, {}, 50), (1, {}, 90), (2, {}, 50), (2, {"lead": (40., True, 3.)}, 90),
             (3, {"x_stop": 80.}, 90), (3, {"x_stop": 40.}, 50))
    for mode, kw, want in cases:
      self.setUp()
      self.m.set_settings({"AutoResumeFromGasSpeedMode": mode})
      self.engage(90)
      self.brake_pause(50)
      self.step(1, kph=50, **kw)
      self.m.update(cs(50, gas=True), True, kw.get("lead"), None, x_stop=kw.get("x_stop", 0.))
      self.assertTrue(self.m.long_engaged, (mode, kw))
      if mode == 3 and kw.get("x_stop", 0) > 60:
        self.assertEqual(self.m.v_cruise_kph, 50)  # resumed at once: the gas was not held 1 s yet
        continue
      self.assertEqual(self.m.v_cruise_kph, want, (mode, kw))

  def test_resume_mode3_after_long_gas(self):
    self.m.set_settings({"AutoResumeFromGasSpeedMode": 3, "AutoGasTokSpeed": 60})
    self.engage(90)
    self.brake_pause(50)
    self.step(1, kph=50)
    self.step(120, kph=50, gas=True, x_stop=80.)  # held > 1 s under the tok speed
    self.assertFalse(self.m.long_engaged)
    self.step(1, kph=61, gas=True, x_stop=80.)
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 90)

  def test_sync_gas_pressed(self):
    self.m.set_settings({"SccSmootherSyncGasPressed": 1, "AutoGasTokSpeed": 100})
    self.engage(80)
    self.step(70, kph=90.4, gas=True)
    self.assertEqual(self.m.v_cruise_kph, 93)  # the speed + 3
    self.setUp()
    self.m.set_settings({"AutoGasTokSpeed": 100})  # off: no sync under the tok speed
    self.engage(80)
    self.step(70, kph=90.4, gas=True)
    self.assertEqual(self.m.v_cruise_kph, 80)


class TestBrakeRelease(Base):
  SETTINGS = {"AutoResumeFromBrakeRelease": 1}
  BRAKE_RESUME = True

  def test_needs_the_panda_flag(self):
    self.m.brake_resume = False
    self.engage(80)
    self.brake_pause()
    self.step(1, kph=80)
    self.assertFalse(self.m.long_engaged)

  def test_no_lead_resumes_at_or_over_car_speed(self):
    self.engage(80)
    self.brake_pause(60)
    self.step(1, kph=60)
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 60)  # speed mode 0: the current speed
    self.brake_pause(25)
    self.step(1, kph=25)
    self.assertFalse(self.m.long_engaged)  # under AutoResumeFromBrakeCarSpeed 30

  def test_lead_distance(self):
    self.engage(80)
    self.brake_pause(60)
    self.step(1, kph=60, lead=(8., True))
    self.assertFalse(self.m.long_engaged)  # closer than AutoResumeFromBrakeReleaseDist 10
    self.setUp()
    self.engage(80)
    self.brake_pause(60)
    self.step(1, kph=60, lead=(25., True))
    self.assertTrue(self.m.long_engaged)

  def test_signal_stop_fits(self):
    self.engage(80)
    self.brake_pause(50)
    self.step(1, kph=50, traffic_state=1, x_stop=20.)  # 50 km/h needs ~38.6 m at 2.5 m/s^2
    self.assertFalse(self.m.long_engaged)
    self.brake_pause(50)
    self.step(1, kph=50, traffic_state=1, x_stop=60.)
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 80)  # the set speed stays (the planner stops)

  def test_cancel_disarms(self):
    self.engage(80)
    self.step(1, kph=80, buttons=[(BT.cancel, True)])
    self.step(1, kph=80, brake=True)
    self.step(1, kph=80)
    self.assertFalse(self.m.long_engaged)


class TestRoadSpeed(Base):
  def test_adjust_negative_follows_the_limit(self):
    self.m.set_settings({"AutoRoadSpeedAdjust": -100, "AutoRoadSpeedLimitOffset": 5})
    self.engage(80)
    self.step(1, kph=80, road_limit=60)
    self.assertEqual(self.m.v_cruise_kph, 80)  # the first limit only gets known
    self.step(1, kph=80, road_limit=50)
    self.assertEqual(self.m.v_cruise_kph, 55)
    self.step(1, kph=80, road_limit=100)
    self.assertEqual(self.m.v_cruise_kph, 105)  # up again too

  def test_adjust_positive_on_a_lower_limit(self):
    self.m.set_settings({"AutoRoadSpeedAdjust": 50})
    self.engage(90)
    self.step(1, kph=90, road_limit=80)
    self.step(1, kph=90, road_limit=60)
    self.assertEqual(self.m.v_cruise_kph, 75)  # min(90, 60 * 0.5 + 90 * 0.5)
    self.step(1, kph=90, road_limit=80)
    self.assertEqual(self.m.v_cruise_kph, 75)  # a higher limit: kept

  def test_adjust_zero_keeps(self):
    self.engage(90)
    self.step(1, kph=90, road_limit=80)
    self.step(1, kph=90, road_limit=50)
    self.assertEqual(self.m.v_cruise_kph, 90)

  def test_speed_up_behind_a_faster_lead(self):
    self.m.set_settings({"AutoSpeedUptoRoadSpeedLimit": 100})
    self.engage(80)
    lead = (40., True, 2., 25.)  # 90 km/h
    self.step(100, kph=80, road_limit=100, lead=lead)
    self.assertAlmostEqual(self.m.v_cruise_kph, 85, delta=0.1)  # 5 km/h a second
    self.step(1000, kph=80, road_limit=100, lead=lead)
    self.assertAlmostEqual(self.m.v_cruise_kph, 95, delta=0.1)  # up to lead + 5 only
    self.step(100, kph=80, road_limit=100, lead=(80., True, 2., 40.))
    v = self.m.v_cruise_kph
    self.assertAlmostEqual(v, 95, delta=0.1)  # a lead beyond 60 m: no
    self.step(1, kph=80, road_limit=100, lead=lead, buttons=[(BT.decelCruise, True)])  # SET held pauses
    self.step(1, kph=80, road_limit=100, lead=lead, buttons=[(BT.decelCruise, False)])
    v = self.m.v_cruise_kph
    self.step(100, kph=80, road_limit=100, lead=(40., True, 2., 40.))
    self.assertEqual(self.m.v_cruise_kph, v)

  def test_speed_up_off(self):
    self.engage(80)
    self.step(100, kph=80, road_limit=100, lead=(40., True, 2., 25.))
    self.assertEqual(self.m.v_cruise_kph, 80)


class TestSpeedFromPcm(Base):
  def test_pcm_1_takes_the_scc_speed(self):
    self.m.set_settings({"SpeedFromPCM": 1})
    self.engage(80)
    self.step(1, kph=80, scc=True, scc_kph=100)  # the SCC comes on: its speed
    self.assertEqual(self.m.v_cruise_kph, 100)
    self.press(BT.accelCruise, kph=80, scc=True, scc_kph=101)
    self.assertEqual(self.m.v_cruise_kph, 101)  # while it stays on: openpilot's buttons

  def test_pcm_2_only_when_unset(self):
    self.engage(80)
    self.step(1, kph=80, scc=True, scc_kph=100)
    self.assertEqual(self.m.v_cruise_kph, 80)
    self.setUp()
    self.step(1, kph=80, scc=True, scc_kph=100)  # no set speed yet
    self.assertEqual(self.m.v_cruise_kph, 100)
    self.assertFalse(self.m.long_engaged)


class TestNaviFile(unittest.TestCase):
  def test_read_navi(self):
    with tempfile.TemporaryDirectory() as d:
      p = os.path.join(d, "n.json")
      self.assertEqual(read_navi(p), (0., 0.))
      with open(p, "w") as f:
        json.dump({"t": 1000., "road_limit_kph": 60, "x_stop": 85.5}, f)
      self.assertEqual(read_navi(p, now=1001.), (60., 85.5))
      self.assertEqual(read_navi(p, now=1003.), (0., 0.))  # old


class TestSettingsFiles(unittest.TestCase):
  def test_cruise_values_and_migrate(self):
    from s20.navi import params_extra
    with tempfile.TemporaryDirectory() as d:
      v = params_extra.cruise_values(d)
      self.assertEqual(v["CruiseButtonLongDelay"], 40)
      self.assertEqual(v["AutoResumeFromGas"], 1)
      self.assertEqual(set(v), set(params_extra.CRUISE_KEYS))
      with open(os.path.join(d, "AutoRoadSpeedAdjust"), "w") as f:
        f.write("-300")
      self.assertEqual(params_extra.cruise_values(d)["AutoRoadSpeedAdjust"], -100)  # clamped
      with open(os.path.join(d, "S20GasSetSpeed"), "w") as f:
        f.write("1")
      params_extra.migrate(d)
      self.assertEqual(params_extra.get_int("SccSmootherSyncGasPressed", d), 1)
      self.assertFalse(os.path.exists(os.path.join(d, "S20GasSetSpeed")))
      params_extra.put_int("SccSmootherSyncGasPressed", 0, d)
      with open(os.path.join(d, "S20GasSetSpeed"), "w") as f:
        f.write("1")
      params_extra.migrate(d)  # the new one is already there: it wins
      self.assertEqual(params_extra.get_int("SccSmootherSyncGasPressed", d), 0)


if __name__ == "__main__":
  unittest.main()
