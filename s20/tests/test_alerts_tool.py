"""s20/tools/alerts.py: alerts and onroad event changes of a drive log, with gear / speed / steering / MDPS."""
import unittest

from openpilot.cereal import log, messaging

from s20.tools.alerts import scan

E = log.OnroadEvent.EventName


def msg(kind, t, **kw):
  m = messaging.new_message(kind) if kind != "onroadEvents" else messaging.new_message(kind, len(kw.get("names", [])))
  m.logMonoTime = int(t * 1e9)
  if kind == "carState":
    m.carState.gearShifter = kw.get("gear", "drive")
    m.carState.vEgo = kw.get("kph", 0.) / 3.6
    m.carState.s20MdpsNotSteering = kw.get("mdps", False)
  elif kind == "carControl":
    m.carControl.latActive = kw.get("lat", False)
  elif kind == "selfdriveState":
    m.selfdriveState.alertType = kw.get("type", "")
    m.selfdriveState.alertText1 = kw.get("text", "")
    m.selfdriveState.enabled = kw.get("enabled", False)
  else:
    for i, n in enumerate(kw["names"]):
      m.onroadEvents[i].name = n
  return m.as_reader()


class TestAlertsTool(unittest.TestCase):
  def test_reverse_to_drive(self):
    msgs = [
      msg("carState", 0., gear="reverse", kph=3), msg("selfdriveState", 0.),
      msg("onroadEvents", 0.5, names=[E.reverseGear]),
      msg("carState", 5., gear="drive", kph=6, mdps=True), msg("carControl", 5., lat=True),
      msg("onroadEvents", 5., names=[E.steerTempUnavailableSilent]),
      msg("selfdriveState", 5.1, type="steerTempUnavailableSilent/warning", text="Steering Assist Temporarily Unavailable",
          enabled=True),
      msg("selfdriveState", 7., enabled=True),
    ]
    out = []
    scan(msgs, out.append)
    self.assertEqual(len(out), 4, out)
    self.assertIn("events reverseGear", out[0])
    self.assertIn("reverse", out[0])
    self.assertIn("events steerTempUnavailableSilent", out[1])
    self.assertIn('ALERT steerTempUnavailableSilent/warning "Steering Assist Temporarily Unavailable"', out[2])
    self.assertIn("drive", out[2])
    self.assertIn("6.0 km/h, steer on", out[2])
    self.assertIn("MDPS not steering YES", out[2])
    self.assertIn("alert gone", out[3])


if __name__ == "__main__":
  unittest.main()
