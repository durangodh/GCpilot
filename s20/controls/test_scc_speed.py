"""s20/controls/scc_speed.py: the stock SCC's set speed moved by RES+ / SET- trains"""
import json, os, random, tempfile, time, unittest
from types import SimpleNamespace as NS

from opendbc.can.packer import CANPacker
from opendbc.car import Bus, structs
from opendbc.car.hyundai.values import CAR, DBC, Buttons, HyundaiFlags
from s20.controls.scc_speed import (DRIVER_HOLDOFF_FRAMES, MIN_KPH, SccSpeedButtons, SccSpeedSender, read_cap,
                                    scc_speed_supported)


class FakeScc:
  """the SCC: a press train of RES+ / SET- moves the set speed one step when it ends"""
  def __init__(self, set_kph):
    self.set_kph = set_kph
    self.prev = 0

  def step(self, button):
    if self.prev and not button:
      self.set_kph += 1 if self.prev == Buttons.RES_ACCEL else -1
    self.prev = button


def run(ctrl, scc, frames, cap=None, gas=False, v=0., gas_sync=False, driver=False):
  sent = []
  for _ in range(frames):
    b = ctrl.update(True, scc.set_kph, driver, gas, v, cap, gas_sync)
    scc.step(b)
    sent.append(b)
  return sent


class TestSccSpeedButtons(unittest.TestCase):
  def setUp(self):
    self.ctrl = SccSpeedButtons(random.Random(1))

  def test_no_cap_no_presses(self):
    scc = FakeScc(100)
    self.assertFalse(any(run(self.ctrl, scc, 300)))
    self.assertEqual(scc.set_kph, 100)

  def test_cap_lowers_then_restores_driver_speed(self):
    scc = FakeScc(100)
    run(self.ctrl, scc, 2000, cap=80.4)
    self.assertEqual(scc.set_kph, 80)
    run(self.ctrl, scc, 2000, cap=None)
    self.assertEqual(scc.set_kph, 100)

  def test_cap_floor(self):
    scc = FakeScc(60)
    run(self.ctrl, scc, 2000, cap=10.)
    self.assertEqual(scc.set_kph, MIN_KPH)

  def test_trains_have_gaps(self):
    scc = FakeScc(100)
    sent = run(self.ctrl, scc, 200, cap=90.)
    runs, cur = [], 0
    for b in sent:
      if b:
        cur += 1
      elif cur:
        runs.append(cur)
        cur = 0
    self.assertTrue(runs)
    self.assertTrue(all(2 <= r <= 4 for r in runs), runs)
    self.assertTrue(all(b in (0, Buttons.SET_DECEL) for b in sent))

  def test_driver_press_is_new_set_speed_and_overrides_cap(self):
    scc = FakeScc(100)
    run(self.ctrl, scc, 2000, cap=80.)
    self.assertEqual(scc.set_kph, 80)
    # the driver raises it to 95 with the camera still ahead
    scc.set_kph = 95
    self.assertEqual(run(self.ctrl, scc, 1, cap=80., driver=True), [0])
    sent = run(self.ctrl, scc, DRIVER_HOLDOFF_FRAMES + 500, cap=80.)
    self.assertFalse(any(sent))
    self.assertEqual(scc.set_kph, 95)
    # the cap ends: 95 stays the driver's speed
    run(self.ctrl, scc, 500, cap=None)
    self.assertEqual(scc.set_kph, 95)
    # a new cap applies again
    run(self.ctrl, scc, 2000, cap=70.)
    self.assertEqual(scc.set_kph, 70)

  def test_gas_sync(self):
    scc = FakeScc(80)
    run(self.ctrl, scc, 1000, gas=True, v=92.3, gas_sync=False)
    self.assertEqual(scc.set_kph, 80)
    run(self.ctrl, scc, 2000, gas=True, v=92.3, gas_sync=True)
    self.assertEqual(scc.set_kph, 95)  # g_blinker SccSmootherSyncGasPressed: the speed + 3
    run(self.ctrl, scc, 500, gas=False, v=85., gas_sync=True)
    self.assertEqual(scc.set_kph, 95)  # stays up after the gas
    run(self.ctrl, scc, 500, gas=True, v=91.9, gas_sync=True)
    self.assertEqual(scc.set_kph, 95)  # 91 + 3 is not above the set speed: no change

  def test_inactive_resets(self):
    scc = FakeScc(100)
    run(self.ctrl, scc, 300, cap=80.)
    self.assertEqual(self.ctrl.update(False, 0, False, False, 0., 80., False), 0)
    self.assertIsNone(self.ctrl.user_kph)


class TestSccSpeedSender(unittest.TestCase):
  def cp(self, op_long=False):
    CP = structs.CarParams()
    CP.brand = "hyundai"
    CP.carFingerprint = CAR.HYUNDAI_GENESIS
    CP.flags = int(HyundaiFlags.LEGACY) | int(HyundaiFlags.CAMERA_SCC)
    CP.openpilotLongitudinalControl = op_long
    return CP

  def test_supported(self):
    self.assertTrue(scc_speed_supported(self.cp()))
    self.assertFalse(scc_speed_supported(self.cp(op_long=True)))

  def test_frames_on_bus2_with_next_alive(self):
    CP = self.cp()
    s = SccSpeedSender(CP, CANPacker(DBC[CP.carFingerprint][Bus.pt]), params_get=lambda k: 0)
    s.cap_kph = 80.
    s.frame = 1  # skip the cap file read
    CS = NS(cruiseState=NS(enabled=True, available=True, speed=100 / 3.6), brakePressed=False, gasPressed=False,
            vEgoCluster=27.)
    clu11 = {k: 0 for k in ("CF_Clu_CruiseSwState", "CF_Clu_CruiseSwMain", "CF_Clu_SldMainSW", "CF_Clu_ParityBit1",
                            "CF_Clu_VanzDecimal", "CF_Clu_Vanz", "CF_Clu_SPEED_UNIT", "CF_Clu_DetentOut",
                            "CF_Clu_RheostatLevel", "CF_Clu_CluInfo", "CF_Clu_AmpInfo", "CF_Clu_AliveCnt1")}
    clu11["CF_Clu_AliveCnt1"] = 15
    out = s.update(CS, clu11, False, False)
    self.assertEqual(len(out), 1)
    addr, dat, bus = out[0]
    self.assertEqual((addr, bus), (0x4F1, 2))
    self.assertEqual(dat[0] & 0x7, Buttons.SET_DECEL)
    # busy (openpilot's own cancel / resume) or brake: nothing
    self.assertEqual(s.update(CS, clu11, False, True), [])


class TestReadCap(unittest.TestCase):
  def test_fresh_and_stale(self):
    with tempfile.TemporaryDirectory() as d:
      p = os.path.join(d, "c.json")
      self.assertIsNone(read_cap(p))
      json.dump({"t": time.time(), "cap_all_kph": 61.2}, open(p, "w"))
      self.assertEqual(read_cap(p), 61.2)
      self.assertIsNone(read_cap(p, now=time.time() + 5))
      json.dump({"t": time.time(), "cap_all_kph": None}, open(p, "w"))
      self.assertIsNone(read_cap(p))


if __name__ == "__main__":
  unittest.main()
