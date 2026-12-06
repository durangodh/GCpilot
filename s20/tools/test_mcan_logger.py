"""M-CAN logger / compare (s20/tools/mcan_logger.py, mcan_compare.py): the line format, which sources are kept,
old files deleted, the setting and the process."""
import os
import tempfile
import unittest

from s20.tools import mcan_compare, mcan_logger


class TestMcanLogger(unittest.TestCase):
  def test_line_is_candump(self):
    self.assertEqual(mcan_logger.frame_line(1700000000.1234567, 1, 0x115, b"\x0d\x00\x0c\x64\x00\x00\x00\x30"),
                     "(1700000000.123457) can1 115#0D000C6400000030\n")
    self.assertEqual(mcan_logger.frame_line(1.0, 129, 0x4A9, b"\xf0"), "(1.000000) can129 4A9#F0\n")

  def test_sources_keep_our_own_frames(self):
    self.assertEqual(mcan_logger.sources((1,)), {1, 129, 193})
    self.assertEqual(mcan_logger.sources((1, 2)), {1, 2, 129, 130, 193, 194})

  def test_prune_deletes_the_oldest_first_but_not_the_open_file(self):
    with tempfile.TemporaryDirectory() as d:
      names = ["mcan_20261201_100000.log", "mcan_20261202_100000.log", "mcan_20261203_100000.log"]
      for n in names:
        with open(os.path.join(d, n), "w") as f:
          f.write("x" * 100)
      with open(os.path.join(d, "compare_gw.json"), "w") as f:
        f.write("y" * 1000)
      self.assertEqual(mcan_logger.prune(d, 250), [names[0]])
      self.assertEqual(mcan_logger.prune(d, 50, keep=os.path.join(d, names[2])), [names[1]])
      self.assertEqual(sorted(os.listdir(d)), ["compare_gw.json", names[2]])
      self.assertEqual(mcan_logger.prune(os.path.join(d, "missing"), 0), [])


class TestMcanCompare(unittest.TestCase):
  def test_summary_and_diff(self):
    a = mcan_compare.summarize([(0x115, b"\x08\x00"), (0x115, b"\x0d\x00"), (0x454, b"\x01")], 2.0)
    b = mcan_compare.summarize([(0x115, b"\x08\x00")], 2.0)
    self.assertEqual(a["115"]["rate"], 1.0)
    self.assertEqual(a["115"]["values"][0], [8, 13])
    lines = mcan_compare.diff(a, b)
    self.assertIn("0x454 only in A (0.5 Hz)  last 01", lines)
    self.assertIn("0x115 rate 1.0 Hz vs 0.5 Hz", lines)
    self.assertIn("0x115 byte 0: A [08 0D]  B [08]", lines)
    self.assertEqual(mcan_compare.diff(b, b), [])


class TestSetting(unittest.TestCase):
  def test_off_by_default_and_runs_onroad_only(self):
    from s20.navi import params_extra
    self.assertEqual(params_extra.DEFAULTS["S20McanLog"], 0)
    self.assertEqual(params_extra.RANGES["S20McanLog"], (0, 1))
    try:
      from openpilot.system.manager import process_config as pc
    except Exception as e:
      raise unittest.SkipTest(f"process_config: {e}") from None

    class P:
      def __init__(self, on):
        self.on = on

      def get_bool(self, key):
        return key == "S20McanLog" and self.on

    self.assertTrue(pc.s20_mcan_log(True, P(True), None))
    self.assertFalse(pc.s20_mcan_log(False, P(True), None))
    self.assertFalse(pc.s20_mcan_log(True, P(False), None))


if __name__ == "__main__":
  unittest.main()
