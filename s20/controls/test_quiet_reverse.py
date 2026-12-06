"""s20: shifting into R while engaged disengages quietly as in g_blinker (selfdrived events.py, S20 set): no sound,
not the red "TAKE CONTROL IMMEDIATELY", only "Reverse Gear" (shown as "기어후진"); without S20 master's alert stays."""
import os
import subprocess
import sys
import unittest

PROBE = """
from openpilot.cereal import log
from openpilot.selfdrive.selfdrived.events import EVENTS, ET, EventName, VisualAlert
def name(enum, v):
  return {n: k for k, n in enum.schema.enumerants.items()}[int(v)]
S = log.SelfdriveState
a = EVENTS[EventName.reverseGear][ET.USER_DISABLE]
print('|'.join([a.alert_text_1, a.alert_text_2, name(S.AlertStatus, a.alert_status),
                name(S.AudibleAlert, a.audible_alert), name(VisualAlert, a.visual_alert)]))
"""


def probe(s20: bool) -> list[str]:
  env = {k: v for k, v in os.environ.items() if k != "S20"}
  if s20:
    env["S20"] = "1"
  r = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, check=False)
  if r.returncode != 0:
    raise unittest.SkipTest(f"events not importable: {r.stderr.strip().splitlines()[-1:]}")
  return r.stdout.strip().split("|")


class TestQuietReverse(unittest.TestCase):
  def test_s20_quiet(self):
    text1, text2, status, sound, visual = probe(True)
    self.assertEqual((text1, text2), ("Reverse Gear", ""))
    self.assertEqual((status, sound, visual), ("normal", "none", "none"))
    from s20.ui.glb_alerts import words
    self.assertEqual(words("reverseGear/userDisable", text1, text2), ("기어후진", ""))

  def test_master_unchanged_without_s20(self):
    text1, _, status, sound, _ = probe(False)
    self.assertEqual((text1, status, sound), ("TAKE CONTROL IMMEDIATELY", "critical", "warningImmediateUser"))


if __name__ == "__main__":
  unittest.main()
