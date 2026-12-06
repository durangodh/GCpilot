import unittest

from opendbc.car.can_definitions import CanData

from s20.controls.scc_bus import SCC12, SccBusLearner, fingerprint_can_recv


def frames(bus_scc, n=1):
  """one can_list packet: SCC12 on the given buses, plus a chassis message on bus 0"""
  return [(0, [(SCC12, b"\0" * 8, b) for b in bus_scc] + [(0x251, b"\0" * 8, 0)])] * n


class TestFingerprintRecv(unittest.TestCase):
  def setUp(self):
    # relay open: every frame on bus 0 and bus 2
    self.pkts = [[CanData(a, b"\0" * 8, s) for a in (0x420, 0x421, 0x251) for s in (0, 2)]]

  def test_unchanged_when_not_learned(self):
    recv = fingerprint_can_recv(lambda wait_for_one=False: self.pkts, False)
    self.assertEqual(recv(), self.pkts)

  def test_radar_only_on_bus2_when_learned(self):
    out = fingerprint_can_recv(lambda wait_for_one=False: self.pkts, True)(wait_for_one=True)[0]
    seen = {(c.address, c.src) for c in out}
    self.assertEqual(seen, {(0x420, 2), (0x421, 2), (0x251, 0), (0x251, 2)})


class TestLearner(unittest.TestCase):
  def run_frames(self, learner, buses, n, relay_closed=True):
    out = None
    for _ in range(n):
      r = learner.update(frames(buses), relay_closed)
      out = r if r is not None else out
    return out

  def test_bus2(self):
    self.assertTrue(self.run_frames(SccBusLearner(), (2,), 300))

  def test_bus0(self):
    self.assertFalse(self.run_frames(SccBusLearner(), (0,), 300))

  def test_relay_open_not_counted(self):
    learner = SccBusLearner()
    self.assertIsNone(self.run_frames(learner, (0, 2), 1000, relay_closed=False))
    self.assertIsNone(learner.decided)

  def test_both_buses_undecided_then_decides(self):
    learner = SccBusLearner()
    self.assertIsNone(self.run_frames(learner, (0, 2), 300))
    self.assertTrue(self.run_frames(learner, (2,), 300))

  def test_decides_once(self):
    learner = SccBusLearner()
    self.assertTrue(self.run_frames(learner, (2,), 300))
    self.assertIsNone(self.run_frames(learner, (0,), 600))

  def test_no_radar(self):
    self.assertIsNone(self.run_frames(SccBusLearner(), (), 900))


class TestCardHook(unittest.TestCase):
  """Car._scc_bus_update: stores the answer, asks for an onroad cycle only when the fingerprint got it wrong"""
  def setUp(self):
    try:
      from openpilot.selfdrive.car.card import Car
    except Exception as e:  # noqa: BLE001  (no native build)
      self.skipTest(f"card not importable: {e}")
    self.update = Car._scc_bus_update

  def make(self, camera_scc, enabled=False, safety="hyundaiLegacy"):
    from types import SimpleNamespace as NS
    stored = {}
    sm = {"pandaStates": [NS(safetyModel=safety)], "carControl": NS(enabled=enabled)}
    car = NS(scc_bus=SccBusLearner(), CP=NS(flags=(2 ** 15) if camera_scc else 0),
             params=NS(put_bool=lambda k, v: stored.__setitem__(k, v)),
             sm=type("SM", (), {"__getitem__": lambda _, k: sm[k], "seen": {"pandaStates": True}})())
    return car, stored

  def run_car(self, car, buses, n=300):
    for _ in range(n):
      self.update(car, frames(buses))

  def test_wrong_fingerprint_cycles(self):
    car, stored = self.make(camera_scc=False)
    self.run_car(car, (2,))
    self.assertEqual(stored, {"S20SccBus2": True, "OnroadCycleRequested": True})

  def test_right_fingerprint_no_cycle(self):
    car, stored = self.make(camera_scc=True)
    self.run_car(car, (2,))
    self.assertEqual(stored, {"S20SccBus2": True})

  def test_engaged_no_cycle(self):
    car, stored = self.make(camera_scc=False, enabled=True)
    self.run_car(car, (2,))
    self.assertEqual(stored, {"S20SccBus2": True})

  def test_relay_open_nothing(self):
    car, stored = self.make(camera_scc=False, safety="noOutput")
    self.run_car(car, (0, 2), 900)
    self.assertEqual(stored, {})


if __name__ == "__main__":
  unittest.main()
