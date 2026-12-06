import unittest

from s20.controls.signal_stop import GO_SHOW_S, OFF_S, SignalSkip, SignalStopGo, plan_goes, plan_stops

DT = 0.01
INF = float("inf")


class TestPlan(unittest.TestCase):
  def test_stop_short_of_no_lead(self):
    self.assertTrue(plan_stops(60., 0.5, 0.3, 12., 12., INF))
    self.assertFalse(plan_stops(160., 0.5, 0.3, 12., 12., INF))     # too far for 43 km/h
    self.assertFalse(plan_stops(60., 0.5, 0.3, 12., 12., 50.))      # stops behind a lead, not at a light
    self.assertFalse(plan_stops(60., 0.5, 8.0, 12., 12., INF))      # a turn
    self.assertFalse(plan_stops(60., 11., 0.3, 12., 12., INF))      # keeps going
    self.assertFalse(plan_stops(60., 0.5, 0.3, 25., 25., INF))      # above 80 km/h
    self.assertTrue(plan_stops(8., 0.0, 0.0, 0.0, 0.0, INF))         # waiting at it
    self.assertFalse(plan_stops(30., 0.0, 0.0, 0.0, 0.0, INF))
    self.assertFalse(plan_stops(float("nan"), 0.0, 0.0, 0.0, 0.0, INF))

  def test_go(self):
    self.assertTrue(plan_goes(6., 0.))
    self.assertTrue(plan_goes(3., 0.5))
    self.assertFalse(plan_goes(1., 0.))


class TestSignalStopGo(unittest.TestCase):
  def run_for(self, s, seconds, **kw):
    a = dict(active=True, e2e_source=True, x_end=60., v_end=0.5, y_end=0., v0=10., v_ego=10., lead_x=INF, gas=False)
    a.update(kw)
    out = []
    for _ in range(round(seconds / DT)):
      out.append(s.update(**a))
    return out

  def test_stop_wait_then_go(self):
    s = SignalStopGo(DT)
    out = self.run_for(s, 0.5)
    self.assertIsNone(out[0])                     # 0.3 s to show
    self.assertEqual(out[-1], "stop")
    self.assertEqual(set(self.run_for(s, 60., x_end=8., v_end=0., v0=0., v_ego=0.)), {"stop"})  # red light
    out = self.run_for(s, 3., x_end=40., v_end=8., v0=0., v_ego=0., e2e_source=False)       # green
    first_go = out.index("go")
    self.assertAlmostEqual(first_go * DT, 0.2, delta=0.02)        # 0.2 s of the model going
    self.assertNotIn("stop", out[first_go:])
    go = [o for o in out if o == "go"]
    self.assertAlmostEqual(len(go) * DT, GO_SHOW_S, delta=0.05)

  def test_not_shown_when_the_model_is_not_what_the_car_follows(self):
    s = SignalStopGo(DT)
    self.assertEqual(set(self.run_for(s, 2., e2e_source=False)), {None})
    self.assertEqual(set(self.run_for(s, 2., lead_x=40.)), {None})

  def test_the_model_changing_its_mind_before_the_stop_clears_without_go(self):
    s = SignalStopGo(DT)
    self.run_for(s, 1.)
    out = self.run_for(s, 2., x_end=150., v_end=12.)
    self.assertEqual(out[-1], None)
    self.assertNotIn("go", out)

  def test_gas_or_off_clears(self):
    s = SignalStopGo(DT)
    self.run_for(s, 1.)
    self.assertEqual(self.run_for(s, 0.1, gas=True)[-1], None)
    self.run_for(s, 1.)
    self.assertEqual(self.run_for(s, 0.1, active=False)[-1], None)
    self.assertFalse(s.stopping)


class TestSignalSkip(unittest.TestCase):
  def test_skips_the_light_stop_only(self):
    s = SignalSkip(DT)
    self.assertFalse(s.update(150., 12., 0.3, 12., 12., INF))         # cruising
    self.assertFalse(s.update(80., 6., 12., 14., 14., INF))           # slowing for a curve: kept
    self.assertFalse(s.update(60., 0.5, 0.3, 12., 12., 50.))          # stopping behind a lead: kept
    self.assertTrue(s.update(60., 0.5, 0.3, 12., 12., INF))           # a red light: left out at once
    held = [s.update(150., 12., 0.3, 12., 12., INF) for _ in range(round(OFF_S / DT) + 5)]
    self.assertTrue(held[0])                                          # still for OFF_S
    self.assertFalse(held[-1])
    s.update(60., 0.5, 0.3, 12., 12., INF)
    s.reset()
    self.assertFalse(s.skip)
    self.assertTrue(s.update(60., 0.5, 0.3, 12., 12., INF))
    self.assertFalse(s.update(8., 0.0, 0.0, 0.0, 0.0, INF))           # standing at it: the model decides (no start)
    self.assertFalse(s.skip)


class TestSelfdrived(unittest.TestCase):
  def test_events_from_the_model_and_plan(self):
    try:
      from types import SimpleNamespace
      from openpilot.cereal import messaging
      from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
      from openpilot.selfdrive.selfdrived.events import EVENTS, ET, EventName
    except Exception as e:  # noqa: BLE001  (needs the native build)
      raise unittest.SkipTest(f"selfdrived not importable: {e}") from None
    md = messaging.new_message("modelV2").modelV2
    md.position.x, md.position.y, md.velocity.x = [0., 30., 60.], [0., 0., 0.2], [10., 4., 0.5]
    lp = messaging.new_message("longitudinalPlan").longitudinalPlan
    lp.longitudinalPlanSource = "e2e"
    rs = messaging.new_message("radarState").radarState
    cc = messaging.new_message("carControl").carControl
    cc.longActive = True
    msgs ={"modelV2": md, "longitudinalPlan": lp, "radarState": rs, "carControl": cc}

    class SM(dict):
      frame = 1
      alive = {"modelV2": True, "longitudinalPlan": True, "s20Mad": False}
    fake = SimpleNamespace(sm=SM(msgs), enabled=True, s20_signal_on=True, s20_signal=SignalStopGo(0.01))
    CS = SimpleNamespace(vEgo=10., gasPressed=False)
    out = [SelfdriveD.s20_signal_update(fake, CS) for _ in range(50)]
    self.assertEqual(out[-1], "stop")
    rs.leadOne.present, rs.leadOne.dRel = True, 40.  # stopping behind a lead: not a signal
    fake.s20_signal.reset()
    self.assertEqual({SelfdriveD.s20_signal_update(fake, CS) for _ in range(50)}, {None})
    rs.leadOne.present = False
    mad = messaging.new_message("s20Mad").s20Mad
    mad.driveMode = 4
    fake.sm["s20Mad"], SM.alive["s20Mad"] = mad, True    # FAST: no signal stop
    fake.s20_signal.reset()
    self.assertEqual({SelfdriveD.s20_signal_update(fake, CS) for _ in range(50)}, {None})
    mad.driveMode = 3
    self.assertEqual(SelfdriveD.s20_signal_update(fake, CS), None)
    self.assertEqual([SelfdriveD.s20_signal_update(fake, CS) for _ in range(50)][-1], "stop")
    cc.longActive = False  # stock SCC / long paused: nothing
    self.assertIsNone(SelfdriveD.s20_signal_update(fake, CS))
    for e in (EventName.s20SignalStop, EventName.s20SignalGo):
      self.assertEqual(EVENTS[e][ET.WARNING].audible_alert, 0)  # no sound


if __name__ == "__main__":
  unittest.main()
