# GC pilot: SoundEngageOnly keeps only the engage and disengage sounds; the recording voice prompts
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


# GC pilot: the screen recording voice prompts (VOICE_FILE from the UI)
def voice_soundd(tmp_path, monkeypatch, engage_only=False):
  from openpilot.selfdrive.ui import soundd
  monkeypatch.setattr(soundd, "VOICE_FILE", str(tmp_path / "voice"))
  s = make(engage_only)
  return s, soundd


def test_voice_plays_once_per_request(tmp_path, monkeypatch):
  s, soundd = voice_soundd(tmp_path, monkeypatch)
  (tmp_path / "voice").write_text("1 start_record\n")
  s.update_voice()
  assert s.voice is s.voices["start_record"]
  total = 0
  while s.voice is not None:
    out = s.get_sound_data(4096)
    assert abs(out).max() > 0 or total > 0
    total += 4096
  assert total >= len(s.voices["start_record"])
  s.update_voice()  # same request: not again
  assert s.voice is None
  (tmp_path / "voice").write_text("2 stop_record\n")
  s.update_voice()
  assert s.voice is s.voices["stop_record"]


def test_voice_request_from_before_start_is_not_played(tmp_path, monkeypatch):
  from openpilot.selfdrive.ui import soundd
  monkeypatch.setattr(soundd, "VOICE_FILE", str(tmp_path / "voice"))
  (tmp_path / "voice").write_text("7 start_record\n")
  s = make(False)
  s.update_voice()
  assert s.voice is None


def test_voice_plays_with_engage_only(tmp_path, monkeypatch):
  s, _ = voice_soundd(tmp_path, monkeypatch, engage_only=True)
  (tmp_path / "voice").write_text("1 start_record\n")
  s.update_voice()
  assert s.voice is s.voices["start_record"]
  s.update_alert(AudibleAlert.warningImmediate)
  assert s.current_alert == AudibleAlert.none
  assert abs(s.get_sound_data(4096)).max() > 0
  Params().put_bool("SoundEngageOnly", False)
