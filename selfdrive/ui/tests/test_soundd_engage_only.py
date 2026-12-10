# GC pilot: SoundEngageOnly keeps only the engage and disengage sounds
from cereal import car
from openpilot.common.params import Params
from openpilot.selfdrive.ui.soundd import Soundd

AudibleAlert = car.CarControl.HUDControl.AudibleAlert


def make(on):
  Params().put_bool("SoundEngageOnly", on)
  s = Soundd()
  s.update_engage_only(now=100.0)
  return s


def test_off_plays_everything():
  s = make(False)
  s.update_alert(AudibleAlert.warningImmediate)
  assert s.current_alert == AudibleAlert.warningImmediate


def test_on_keeps_engage_and_disengage():
  s = make(True)
  for a in (AudibleAlert.engage, AudibleAlert.disengage):
    s.current_alert = AudibleAlert.none
    s.update_alert(a)
    assert s.current_alert == a


def test_on_mutes_the_rest_and_stops_a_playing_one():
  s = make(False)
  s.update_alert(AudibleAlert.promptRepeat)
  assert s.current_alert == AudibleAlert.promptRepeat
  Params().put_bool("SoundEngageOnly", True)
  s.update_engage_only(now=200.0)
  for a in (AudibleAlert.promptRepeat, AudibleAlert.warningSoft, AudibleAlert.warningImmediate, AudibleAlert.refuse,
            AudibleAlert.slowingDownSpeed, AudibleAlert.prompt):
    s.update_alert(a)
    assert s.current_alert == AudibleAlert.none
  Params().put_bool("SoundEngageOnly", False)
