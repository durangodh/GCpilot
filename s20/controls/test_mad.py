import unittest

from opendbc.car.structs import car
from s20.controls.mad import MadLong, V_CRUISE_UNSET, LONG_PRESS

BT = car.CarState.ButtonEvent.Type


def cs(kph=60., main=True, buttons=(), brake=False, gas=False, angle=0., blinker=False):
  c = car.CarState.new_message()
  c.vEgo = kph / 3.6
  c.cruiseState.available = main
  c.buttonEvents = [car.CarState.ButtonEvent(type=t, pressed=p) for t, p in buttons]
  c.brakePressed, c.gasPressed, c.steeringAngleDeg, c.leftBlinker = brake, gas, angle, blinker
  return c


class TestMad(unittest.TestCase):
  def setUp(self):
    self.m = MadLong(save=False)

  def press(self, b, kph=60., lat=True, hold=1):
    self.m.update(cs(kph, buttons=[(b, True)]), lat)
    for _ in range(hold - 1):
      self.m.update(cs(kph), lat)
    self.m.update(cs(kph, buttons=[(b, False)]), lat)

  def test_main_alone_is_steering_only(self):
    self.m.update(cs(), True)
    self.assertFalse(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_out, V_CRUISE_UNSET)

  def test_set_starts_at_current_speed_min_30(self):
    self.press(BT.decelCruise, kph=72.4)
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 72.4)
    m = MadLong(save=False)
    m.update(cs(10, buttons=[(BT.decelCruise, True)]), True)
    m.update(cs(10, buttons=[(BT.decelCruise, False)]), True)
    self.assertEqual(m.v_cruise_kph, 30)

  def test_short_and_long_press_steps(self):
    self.press(BT.decelCruise, kph=72)
    self.press(BT.accelCruise)
    self.assertEqual(self.m.v_cruise_kph, 73)
    self.press(BT.accelCruise, hold=LONG_PRESS + 5)  # one long step, no extra step on release
    self.assertEqual(self.m.v_cruise_kph, 80)
    self.press(BT.accelCruise, hold=2 * LONG_PRESS + 5)
    self.assertEqual(self.m.v_cruise_kph, 100)
    self.press(BT.decelCruise, hold=LONG_PRESS + 1)
    self.assertEqual(self.m.v_cruise_kph, 90)

  def test_cancel_keeps_steering_and_disarms(self):
    self.press(BT.decelCruise, kph=80)
    self.m.update(cs(80, buttons=[(BT.cancel, True)]), True)
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(80, gas=True), True)  # disarmed: gas does not resume
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(80), True)
    self.press(BT.accelCruise, kph=70)  # RES: the speed before the cancel
    self.assertEqual(self.m.v_cruise_kph, 80)

  def test_brake_pauses_gas_resumes(self):
    self.press(BT.decelCruise, kph=90)
    self.m.update(cs(85, brake=True), True)
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(70), True)
    self.m.update(cs(70, gas=True, angle=30), True)  # steering too far: no resume
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(70, gas=True, blinker=True), True)  # blinker: no resume
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(20, gas=True), True)  # too slow
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(70, gas=True), True)
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 70)

  def test_gas_below_30_pauses_and_raises_above_set(self):
    self.press(BT.decelCruise, kph=50)
    for _ in range(100):
      self.m.update(cs(65, gas=True), True)
    self.assertEqual(self.m.v_cruise_kph, 65)  # faster than the set speed: it follows
    self.m.update(cs(65), True)
    self.m.update(cs(25, gas=True), True)
    self.assertFalse(self.m.long_engaged)

  def test_gas_tap_plus_5(self):
    self.press(BT.decelCruise, kph=60)
    for _ in range(20):
      self.m.update(cs(60, gas=True), True)
    self.m.update(cs(61), True)
    self.assertEqual(self.m.v_cruise_kph, 65)

  def test_main_off_resets_everything(self):
    self.press(BT.decelCruise, kph=60)
    self.m.update(cs(60, main=False), True)
    self.assertFalse(self.m.long_engaged)
    self.assertFalse(self.m.armed)

  def test_release_that_engages_steering_starts_long(self):
    self.m.update(cs(60, buttons=[(BT.decelCruise, True)]), False)
    self.m.update(cs(60, buttons=[(BT.decelCruise, False)]), False)
    self.assertFalse(self.m.long_engaged)
    self.m.update(cs(60), False)
    self.m.update(cs(60), True)  # selfdrived engaged on that release a few frames later
    self.assertTrue(self.m.long_engaged)

  def test_steering_off_stops_long(self):
    self.press(BT.decelCruise, kph=60)
    self.m.update(cs(60), False)
    self.assertFalse(self.m.long_engaged)


if __name__ == "__main__":
  unittest.main()


class TestMadBlinkerCruise(unittest.TestCase):
  """g_blinker CruiseHelper details (default settings)"""
  def setUp(self):
    self.m = MadLong(save=False)

  def up(self, kph, lat=True, lead=None, **kw):
    self.m.update(cs(kph, **kw), lat, lead)

  def press(self, b, kph=60., hold=1):
    self.up(kph, buttons=[(b, True)])
    for _ in range(hold - 1):
      self.up(kph)
    self.up(kph, buttons=[(b, False)])

  def test_gas_tap_adds_to_the_set_speed(self):
    self.press(BT.decelCruise, kph=80)
    for _ in range(20):
      self.up(60, gas=True)  # following slower than the set speed
    self.up(60)
    self.assertEqual(self.m.v_cruise_kph, 85)

  def test_steering_off_keeps_auto_resume_armed(self):
    self.press(BT.decelCruise, kph=80)
    self.up(80, lat=False)
    self.assertFalse(self.m.long_engaged)
    self.assertTrue(self.m.armed)
    self.up(80, gas=True)
    self.assertTrue(self.m.long_engaged)

  def test_gas_resume_guard_close_lead(self):
    self.press(BT.decelCruise, kph=80)
    self.up(70, brake=True)
    self.up(70)
    self.up(70, gas=True, lead=(10., True))  # closer than 0.8 s
    self.assertFalse(self.m.long_engaged)
    self.up(70, gas=True, lead=(30., True))
    self.assertTrue(self.m.long_engaged)

  def test_brake_then_gas_handoff_resumes_with_radar_lead(self):
    self.press(BT.decelCruise, kph=50)
    self.up(20, brake=True)
    self.up(15)
    for _ in range(50):
      self.up(15, gas=True, lead=(20., True))  # below 30: the gas alone does not resume
    self.assertFalse(self.m.long_engaged)
    self.up(15, lead=(20., True))
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 50)  # at the set speed
    # without a radar lead, or too far, or once used: no
    for lead in (None, (20., False), (80., True)):
      self.up(15, brake=True)
      self.up(15)
      self.up(15, gas=True, lead=lead)
      self.up(15, lead=lead)
      self.assertFalse(self.m.long_engaged, lead)
      self.press(BT.accelCruise, kph=15)
    self.m.long_engaged = True
    self.up(15, brake=True)
    for _ in range(1600):  # more than 15 s
      self.up(15)
    self.up(15, gas=True, lead=(20., True))
    self.up(15, lead=(20., True))
    self.assertFalse(self.m.long_engaged)

  def test_long_press_from_last_set_speed_or_current(self):
    self.press(BT.accelCruise, kph=77, hold=LONG_PRESS + 1)  # no set speed yet: from the current speed
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 80)
    self.up(60, brake=True)
    self.up(60)
    self.press(BT.decelCruise, kph=60, hold=LONG_PRESS + 1)  # paused: from the last set speed
    self.assertTrue(self.m.long_engaged)
    self.assertEqual(self.m.v_cruise_kph, 70)

  def test_res_uses_the_saved_speed_once(self):
    self.press(BT.decelCruise, kph=90)
    self.up(90, buttons=[(BT.cancel, True)])
    self.up(50)
    self.press(BT.accelCruise, kph=50)
    self.assertEqual(self.m.v_cruise_kph, 90)
    self.press(BT.decelCruise, kph=50)  # -1
    self.assertEqual(self.m.v_cruise_kph, 89)
    self.assertEqual(self.m.saved_kph, 0.)


class TestMadGap(unittest.TestCase):
  """g_blinker GAP: 1 -> 2 -> 3 -> 4 -> 1, held 1 s steps the driving mode instead"""
  def test_cycle_and_hold(self):
    m = MadLong(gap=4, save=False, drive_mode=3)
    def gap_press(hold=1, main=True, lat=True):
      m.update(cs(main=main, buttons=[(BT.gapAdjustCruise, True)]), lat)
      for _ in range(hold - 1):
        m.update(cs(main=main), lat)
      m.update(cs(main=main, buttons=[(BT.gapAdjustCruise, False)]), lat)
    seen = []
    for _ in range(5):
      gap_press()
      seen.append(m.gap)
    self.assertEqual(seen, [1, 2, 3, 4, 1])
    gap_press(hold=90)
    self.assertEqual((m.gap, m.drive_mode), (2, 3))  # under 1 s: still a gap press
    gap_press(hold=160)
    self.assertEqual((m.gap, m.drive_mode), (2, 4))  # long hold: NORM -> FAST once, no gap change
    self.assertTrue(m.gap_frames == 0 and not m.mode_switched)
    modes = []
    for _ in range(4):
      gap_press(hold=100)
      modes.append(m.drive_mode)
    self.assertEqual(modes, [1, 2, 3, 4])            # FAST -> ECO -> SAFE -> NORM -> FAST
    self.assertEqual(m.gap, 2)
    gap_press(main=False, lat=False)      # works with MAIN off / steering off too (g_blinker)
    self.assertEqual(m.gap, 3)

  def test_auto_mode(self):
    m = MadLong(gap=4, save=False, drive_mode=3, auto=True)
    stopped = (8., 0., 0., 1)
    for _ in range(50):
      m.update(cs(kph=10), True, lead_mode=stopped)
    self.assertTrue(m.auto_active)
    self.assertEqual((m.drive_mode_out, m.drive_mode), (2, 3))       # SAFE behind a stopped lead, NORM chosen
    for _ in range(500):
      m.update(cs(kph=20), True)                                      # no lead at 20 km/h for 5 s
    self.assertEqual(m.drive_mode_out, 3)
    for _ in range(50):
      m.update(cs(kph=10), True, lead_mode=stopped)
    self.assertEqual(m.drive_mode_out, 2)
    m.update(cs(buttons=[(BT.gapAdjustCruise, True)]), True, lead_mode=stopped)
    for _ in range(100):
      m.update(cs(), True, lead_mode=stopped)
    m.update(cs(buttons=[(BT.gapAdjustCruise, False)]), True, lead_mode=stopped)
    self.assertEqual((m.drive_mode, m.drive_mode_out, m.auto_active), (3, 3, False))  # from SAFE shown: NORM, by hand
    for _ in range(50):
      m.update(cs(kph=10), True, lead_mode=stopped)
    self.assertEqual(m.drive_mode_out, 3)                             # auto off for this drive
    m.set_auto(False)
    m.set_auto(True)                                                  # the setting off and on: auto again
    for _ in range(50):
      m.update(cs(kph=10), True, lead_mode=stopped)
    self.assertEqual(m.drive_mode_out, 2)
    m.set_auto(False)
    self.assertEqual(m.drive_mode_out, 3)

  def test_t_follow(self):
    from s20.controls.cruise_gap import GapTFollow, gap_target, next_gap, clip_gap
    self.assertEqual([next_gap(g) for g in (1, 2, 3, 4, 0, 9)], [2, 3, 4, 1, 1, 1])
    self.assertEqual(clip_gap("x"), 4)
    from s20.controls.cruise_gap import gap_personality
    self.assertEqual([gap_personality(g) for g in (1, 2, 3, 4)], [0, 1, 1, 2])
    self.assertAlmostEqual(gap_target(1, 30 / 3.6), 1.1)
    self.assertAlmostEqual(gap_target(4, 100 / 3.6), 1.6 * 1.2)
    self.assertAlmostEqual(gap_target(3, 70 / 3.6), 1.4 * 1.1)
    g = GapTFollow()
    self.assertAlmostEqual(g.update(4, 20., 0.05), gap_target(4, 20.))
    held = g.t_follow
    self.assertEqual(g.update(4, 25., 0.05), gap_target(4, 25.))   # faster: follows
    held = g.t_follow
    self.assertEqual(g.update(4, 24., 0.05), held)                  # slowing down: held
    self.assertAlmostEqual(g.update(1, 24., 0.05), held - 0.3 * 0.05)  # gap lowered: eased in
    for _ in range(200):
      g.update(1, 24., 0.05)
    self.assertAlmostEqual(g.t_follow, gap_target(1, 24.))
    self.assertAlmostEqual(g.update(4, 24., 0.05), gap_target(4, 24.))  # raised: at once


class TestMadEvents(unittest.TestCase):
  def setUp(self):
    from s20.controls.mad import MadEvents
    from openpilot.cereal import log
    self.E = log.OnroadEvent.EventName
    self.me = MadEvents()

  def ev(self, c, prev, enabled, gap=0, mode=0, auto=False):
    return [self.me.update(c, prev, enabled, gap, mode, auto)]

  def test_main_rising_edge_engages_steering(self):
    self.assertEqual(self.ev(cs(main=True), cs(main=False), False)[0], [self.E.buttonEnable])
    self.assertEqual(self.ev(cs(main=True), cs(main=True), False)[0], [])
    self.assertEqual(self.ev(cs(main=True), cs(main=False), True)[0], [])

  def test_cancel_and_scc_off_do_not_disengage(self):
    from openpilot.cereal import log
    evs = [log.OnroadEvent(name=n) for n in (self.E.buttonCancel, self.E.pcmDisable, self.E.wrongCarMode)]
    self.assertEqual([e.name.raw for e in self.me.filter_car_events(evs)], [self.E.wrongCarMode])  # MAIN off still does

  def test_no_gear_seatbelt_brake_conditions(self):
    from openpilot.cereal import log
    E = self.E
    dropped = (E.doorOpen, E.seatbeltNotLatched, E.wrongGear, E.preEnableStandstill, E.brakeHold)
    kept = (E.reverseGear, E.parkBrake, E.espDisabled, E.wrongCarMode, E.steerUnavailable)
    evs = [log.OnroadEvent(name=n) for n in dropped + kept]
    self.assertEqual([e.name.raw for e in self.me.filter_car_events(evs)], list(kept))

  def test_gap_change_shows_the_gap_alert(self):
    self.assertEqual(self.ev(cs(), cs(), True, gap=4)[0], [])
    self.assertEqual(self.ev(cs(), cs(), True, gap=1)[0], [self.E.personalityChanged])
    self.assertEqual(self.ev(cs(), cs(), True, gap=1)[0], [])
    self.assertEqual(self.ev(cs(), cs(), True, gap=0)[0], [])  # card not heard: nothing

  def test_mode_change_shows_the_mode_alert(self):
    self.assertEqual(self.ev(cs(), cs(), True, gap=4, mode=3, auto=True)[0], [])
    self.assertEqual(self.ev(cs(), cs(), True, gap=4, mode=3, auto=True)[0], [])
    self.assertEqual(self.ev(cs(), cs(), True, gap=4, mode=3)[0], [self.E.s20DriveMode])  # chosen by hand: auto off
    self.assertEqual(self.ev(cs(), cs(), True, gap=4, mode=3)[0], [])
    self.assertEqual(self.ev(cs(), cs(), True, gap=4, mode=4)[0], [self.E.s20DriveMode])
    self.assertEqual(self.ev(cs(), cs(), True, gap=1, mode=4)[0], [self.E.personalityChanged])
    self.assertEqual(self.ev(cs(), cs(), True, gap=1, mode=0)[0], [])  # card not heard: nothing

  def test_reverse_reengage(self):
    G = car.CarState.GearShifter
    def g(gear, kph=0.):
      c = cs(kph)
      c.gearShifter = gear
      return c
    self.ev(g(G.reverse), g(G.drive), True)
    self.assertEqual(self.ev(g(G.drive, 3), g(G.reverse), False)[0], [])  # too slow
    self.assertEqual(self.ev(g(G.drive, 6), g(G.drive), False)[0], [self.E.buttonEnable])
    self.assertEqual(self.ev(g(G.drive, 8), g(G.drive), False)[0], [])  # once
    self.ev(g(G.reverse), g(G.drive), True)
    self.ev(g(G.park), g(G.reverse), False)  # park cancels it
    self.assertEqual(self.ev(g(G.drive, 6), g(G.drive), False)[0], [])
