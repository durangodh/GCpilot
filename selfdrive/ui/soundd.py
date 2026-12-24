import math
import numpy as np
import time
import wave


from cereal import car, messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.retry import retry
from openpilot.common.swaglog import cloudlog

from openpilot.system import micd

SAMPLE_RATE = 48000
SAMPLE_BUFFER = 4096 # (approx 100ms)
MAX_VOLUME = 1.0
MIN_VOLUME = 0.1
SELFDRIVE_STATE_TIMEOUT = 5 # 5 seconds
FILTER_DT = 1. / (micd.SAMPLE_RATE / micd.FFT_SAMPLES)

AMBIENT_DB = 30 # DB where MIN_VOLUME is applied
DB_SCALE = 30 # AMBIENT_DB + DB_SCALE is where MAX_VOLUME is applied

AudibleAlert = car.CarControl.HUDControl.AudibleAlert

# GC pilot: SoundEngageOnly (UI panel) mutes every alert sound but these, warnings included (the recording voice stays)
ENGAGE_ONLY_SOUNDS = (AudibleAlert.engage, AudibleAlert.engageExternalModel, AudibleAlert.disengage)
PARAMS_READ_S = 1.0

# GC pilot: voice prompts asked by the UI through VOICE_FILE ("<seq> <name>"), played over any alert sound: the screen
# recording's "녹화를 시작합니다" / "녹화를 종료합니다" (the S20 app's start_record.wav / stop_record.wav, made 48 kHz)
VOICE_FILE = "/dev/shm/s20_voice"
VOICES = ("start_record", "stop_record")


sound_list: dict[int, tuple[str, int | None, float]] = {
  # AudibleAlert, file name, play count (none for infinite)
  AudibleAlert.engage: ("engage.wav", 1, MAX_VOLUME),
  AudibleAlert.engageExternalModel: ("engage_external_model.wav", 1, MAX_VOLUME),
  AudibleAlert.disengage: ("disengage.wav", 1, MAX_VOLUME),
  AudibleAlert.refuse: ("refuse.wav", 1, MAX_VOLUME),

  AudibleAlert.prompt: ("prompt.wav", 1, MAX_VOLUME),
  AudibleAlert.promptRepeat: ("prompt.wav", None, MAX_VOLUME),
  AudibleAlert.promptDistracted: ("prompt_distracted.wav", None, MAX_VOLUME),

  AudibleAlert.warningSoft: ("warning_soft.wav", None, MAX_VOLUME),
  AudibleAlert.warningImmediate: ("warning_immediate.wav", None, MAX_VOLUME),

  AudibleAlert.slowingDownSpeed: ("slowing_down_speed.wav", 1, MAX_VOLUME),
  AudibleAlert.cruiseOn: ("cruise_on.wav", 1, MAX_VOLUME),
  AudibleAlert.cruiseOff: ("cruise_off.wav", 1, MAX_VOLUME),

  # the reference's ATC voice cues (its Korean sounds, made 48 kHz); a 0.2 s event, played through once (update_alert)
  AudibleAlert.laneChange: ("audio_lane_change.wav", None, MAX_VOLUME),
  AudibleAlert.audioTurn: ("audio_turn.wav", None, MAX_VOLUME),
}

def check_selfdrive_timeout_alert(sm):
  ss_missing = time.monotonic() - sm.recv_time['selfdriveState']

  if ss_missing > SELFDRIVE_STATE_TIMEOUT:
    if sm['selfdriveState'].enabled and (ss_missing - SELFDRIVE_STATE_TIMEOUT) < 10:
      return True

  return False


class Soundd:
  def __init__(self):
    self.load_sounds()

    self.current_alert = AudibleAlert.none
    self.current_volume = MIN_VOLUME if micd.CABIN_NOISE_VOLUME else MAX_VOLUME
    self.current_sound_frame = 0

    self.selfdrive_timeout_alert = False

    self.params = Params()
    self.engage_only = False
    self.params_read = -PARAMS_READ_S

    self.spl_filter_weighted = FirstOrderFilter(0, 2.5, FILTER_DT, initialized=False)

  def load_sounds(self):
    self.loaded_sounds: dict[int, np.ndarray] = {}

    # Load all sounds
    for sound in sound_list:
      filename, play_count, volume = sound_list[sound]

      with wave.open(BASEDIR + "/selfdrive/assets/sounds/" + filename, 'r') as wavefile:
        assert wavefile.getnchannels() == 1
        assert wavefile.getsampwidth() == 2
        assert wavefile.getframerate() == SAMPLE_RATE

        length = wavefile.getnframes()
        self.loaded_sounds[sound] = np.frombuffer(wavefile.readframes(length), dtype=np.int16).astype(np.float32) / (2**16/2)

    self.voices: dict[str, np.ndarray] = {}
    for name in VOICES:
      with wave.open(BASEDIR + "/selfdrive/assets/sounds/" + name + ".wav", 'r') as wavefile:
        assert wavefile.getnchannels() == 1 and wavefile.getsampwidth() == 2 and wavefile.getframerate() == SAMPLE_RATE
        self.voices[name] = np.frombuffer(wavefile.readframes(wavefile.getnframes()), dtype=np.int16).astype(np.float32) / (2**16/2)
    self.voice: np.ndarray | None = None
    self.voice_frame = 0
    self.voice_seq = self.read_voice_request()[0]  # a request from before this start is not played

  def read_voice_request(self) -> tuple[str, str]:
    try:
      with open(VOICE_FILE) as f:
        seq, _, name = f.read().strip().partition(" ")
      return seq, name
    except OSError:
      return "", ""

  def update_voice(self):
    seq, name = self.read_voice_request()
    if seq and seq != self.voice_seq:
      self.voice_seq = seq
      if name in self.voices:  # also with SoundEngageOnly: the driver asked for it with a tap
        self.voice, self.voice_frame = self.voices[name], 0  # a new prompt replaces one still playing

  def get_sound_data(self, frames): # get "frames" worth of data from the current alert sound, looping when required

    ret = np.zeros(frames, dtype=np.float32)

    if self.current_alert != AudibleAlert.none:
      num_loops = sound_list[self.current_alert][1]
      sound_data = self.loaded_sounds[self.current_alert]
      written_frames = 0

      current_sound_frame = self.current_sound_frame % len(sound_data)
      loops = self.current_sound_frame // len(sound_data)

      while written_frames < frames and (num_loops is None or loops < num_loops):
        available_frames = sound_data.shape[0] - current_sound_frame
        frames_to_write = min(available_frames, frames - written_frames)
        ret[written_frames:written_frames+frames_to_write] = sound_data[current_sound_frame:current_sound_frame+frames_to_write]
        written_frames += frames_to_write
        self.current_sound_frame += frames_to_write

    if self.voice is not None:
      n = min(frames, len(self.voice) - self.voice_frame)
      ret[:n] = np.clip(ret[:n] + self.voice[self.voice_frame:self.voice_frame + n], -1., 1.)
      self.voice_frame += n
      if self.voice_frame >= len(self.voice):
        self.voice = None

    return ret * self.current_volume

  def callback(self, data_out: np.ndarray, frames: int, time, status) -> None:
    if status:
      cloudlog.warning(f"soundd stream over/underflow: {status}")
    data_out[:frames, 0] = self.get_sound_data(frames)

  def update_engage_only(self, now=None):
    now = time.monotonic() if now is None else now
    if now - self.params_read >= PARAMS_READ_S:
      self.params_read = now
      self.engage_only = self.params.get_bool("SoundEngageOnly")

  def update_alert(self, new_alert):
    if self.engage_only:
      if new_alert not in ENGAGE_ONLY_SOUNDS:
        new_alert = AudibleAlert.none
      if self.current_alert not in ENGAGE_ONLY_SOUNDS:
        self.current_alert = AudibleAlert.none  # a muted sound stops at once, also one that was already playing
    current_alert_played_once = self.current_alert == AudibleAlert.none or self.current_sound_frame > len(self.loaded_sounds[self.current_alert])
    if self.current_alert != new_alert and (new_alert != AudibleAlert.none or current_alert_played_once):
      self.current_alert = new_alert
      self.current_sound_frame = 0

  def get_audible_alert(self, sm):
    if sm.updated['selfdriveState']:
      new_alert = sm['selfdriveState'].alertSound.raw
      self.update_alert(new_alert)
    elif check_selfdrive_timeout_alert(sm):
      self.update_alert(AudibleAlert.warningImmediate)
      self.selfdrive_timeout_alert = True
    elif self.selfdrive_timeout_alert:
      self.update_alert(AudibleAlert.none)
      self.selfdrive_timeout_alert = False

  def calculate_volume(self, weighted_db):
    volume = ((weighted_db - AMBIENT_DB) / DB_SCALE) * (MAX_VOLUME - MIN_VOLUME) + MIN_VOLUME
    return math.pow(10, (np.clip(volume, MIN_VOLUME, MAX_VOLUME) - 1))

  @retry(attempts=7, delay=3)
  def get_stream(self, sd):
    # reload sounddevice to reinitialize portaudio
    sd._terminate()
    sd._initialize()
    return sd.OutputStream(channels=1, samplerate=SAMPLE_RATE, callback=self.callback, blocksize=SAMPLE_BUFFER)

  def soundd_thread(self):
    # sounddevice must be imported after forking processes
    import sounddevice as sd

    sm = messaging.SubMaster(['selfdriveState', 'soundPressure'])

    with self.get_stream(sd) as stream:
      rk = Ratekeeper(20)

      cloudlog.info(f"soundd stream started: {stream.samplerate=} {stream.channels=} {stream.dtype=} {stream.device=}, {stream.blocksize=}")
      while True:
        sm.update(0)

        if micd.CABIN_NOISE_VOLUME and sm.updated['soundPressure'] and self.current_alert == AudibleAlert.none: # only update volume filter when not playing alert
          self.spl_filter_weighted.update(sm["soundPressure"].soundPressureWeightedDb)
          self.current_volume = self.calculate_volume(float(self.spl_filter_weighted.x))

        self.update_engage_only()
        self.update_voice()
        self.get_audible_alert(sm)

        rk.keep_time()

        assert stream.active


def main():
  s = Soundd()
  s.soundd_thread()


if __name__ == "__main__":
  main()
