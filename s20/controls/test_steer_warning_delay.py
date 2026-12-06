"""s20: the warning of a temporary steering fault waits until the fault has lasted 0.12 s (selfdrived events.py)."""
import unittest


class TestSteerWarningDelay(unittest.TestCase):
  def setUp(self):
    try:
      from openpilot.selfdrive.selfdrived import events as ev
    except Exception as e:  # noqa: BLE001  (needs the native build)
      raise unittest.SkipTest(f"events not importable: {e}") from None
    self.ev = ev
    self.saved = ev.S20_STEER_WARNING_DELAY
    ev.S20_STEER_WARNING_DELAY = True
    self.events = ev.Events()

  def tearDown(self):
    self.ev.S20_STEER_WARNING_DELAY = self.saved

  def cycle(self, *names, types=None):
    """One selfdrived step: clear, add, create alerts -> alert types"""
    ev = self.ev
    self.events.clear()
    for n in names:
      self.events.add(n)
    from types import SimpleNamespace
    CS = SimpleNamespace(vEgo=10.0, steeringPressed=False)
    alerts = self.events.create_alerts(types or [ev.ET.WARNING, ev.ET.SOFT_DISABLE],
                                       [None, CS, None, True, 300, None])
    return [a.alert_type for a in alerts]

  def test_a_short_fault_shows_no_warning(self):
    E = self.ev.EventName
    for _ in range(self.ev.TEMP_STEER_WARNING_FRAMES):
      self.assertEqual(self.cycle(E.steerTempUnavailableSilent), [])
    self.assertEqual(self.cycle(), [])

  def test_a_lasting_fault_warns_and_both_kinds_count_together(self):
    E = self.ev.EventName
    n = self.ev.TEMP_STEER_WARNING_FRAMES
    for i in range(n):
      self.assertEqual(self.cycle(E.steerTempUnavailableSilent if i % 2 else E.steerTempUnavailable), [])
    self.assertEqual(self.cycle(E.steerTempUnavailableSilent), ["steerTempUnavailableSilent/warning"])
    self.assertEqual(self.cycle(E.steerTempUnavailable), ["steerTempUnavailable/softDisable"])

  def test_repeated_short_faults_add_up_until_a_quiet_second(self):
    E = self.ev.EventName
    n = self.ev.TEMP_STEER_WARNING_FRAMES
    for _ in range(n):
      self.cycle(E.steerTempUnavailableSilent)
      for _ in range(20):  # 0.2 s without a fault
        self.cycle()
    self.assertEqual(self.cycle(E.steerTempUnavailableSilent), ["steerTempUnavailableSilent/warning"])
    for _ in range(self.ev.TEMP_STEER_QUIET_FRAMES):
      self.cycle()
    self.assertEqual(self.cycle(E.steerTempUnavailableSilent), [])

  def test_no_entry_and_other_events_are_not_delayed(self):
    ev, E = self.ev, self.ev.EventName
    self.assertEqual(self.cycle(E.steerTempUnavailable, types=[ev.ET.NO_ENTRY]), ["steerTempUnavailable/noEntry"])
    self.assertIn("steerUnavailable/immediateDisable",
                  self.cycle(E.steerUnavailable, types=[ev.ET.IMMEDIATE_DISABLE]))

  def test_a_critical_soft_disable_end_is_not_delayed(self):
    ev, E = self.ev, self.ev.EventName
    self.events.clear()
    self.events.add(E.steerTempUnavailable)
    alerts = self.events.create_alerts([ev.ET.SOFT_DISABLE], [None, None, None, True, 10, None])  # < 0.5 s left
    self.assertEqual([a.alert_type for a in alerts], ["steerTempUnavailable/softDisable"])

  def test_off_without_s20(self):
    E = self.ev.EventName
    self.ev.S20_STEER_WARNING_DELAY = False
    self.assertEqual(self.cycle(E.steerTempUnavailableSilent), ["steerTempUnavailableSilent/warning"])


if __name__ == "__main__":
  unittest.main()
