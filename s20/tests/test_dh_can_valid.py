"""Genesis DH on the real Hyundai interface fed the DH's own CAN messages: the CAN state must stay valid (no "CAN Error").
The DH radar (SCC harness, bus 2) sends SCC11 / SCC12 but no SCC14 (0x389, in none of the DH fingerprints); with
openpilot longitudinal the carstate reads SCC14 when the radar has one, which must not make it a required message."""
import unittest

from opendbc.can import CANPacker
from opendbc.car.can_definitions import CanData

from s20.tests.test_mad_card import dh_interface

# what the DH sends (from its fingerprints): bus 0 = C-CAN, bus 2 = camera (LKAS11) + radar (SCC harness)
BUS0 = ("TCS11", "MDPS12", "EMS16", "SAS11", "LVR12", "WHL_SPD11", "TCS13", "CLU11", "TCS15", "CLU15", "CGW1", "CGW2")
BUS2 = ("LKAS11", "SCC11", "SCC12")


class TestDhCanValid(unittest.TestCase):
  def run_car(self, bus2, seconds=3.0):
    ci, _ = dh_interface()
    packer = CANPacker("hyundai_can_generated")
    CS = None
    for i in range(int(seconds * 100)):
      frames = [packer.make_can_msg(n, 0, {}) for n in BUS0] + [packer.make_can_msg(n, 2, {}) for n in bus2]
      CS = ci.update([(i * 10_000_000, [CanData(*f) for f in frames])])
    return ci, CS

  def test_dh_messages_without_scc14_are_valid(self):
    ci, CS = self.run_car(BUS2)
    self.assertTrue(ci.CP.openpilotLongitudinalControl)  # the path that reads the radar's SCC messages
    self.assertTrue(CS.canValid, "a DH message set without SCC14 must not be a CAN error")
    self.assertIsNone(ci.CS.scc14)  # never seen

  def test_missing_scc12_is_still_an_error(self):
    _, CS = self.run_car(("LKAS11", "SCC11"))
    self.assertFalse(CS.canValid)  # a radar message that is really required still counts


if __name__ == "__main__":
  unittest.main()
