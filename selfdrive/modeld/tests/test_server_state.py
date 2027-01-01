"""the model's name and the server's sensors for the driving screen (selfdrive/modeld/remote_model.py STATE_FILE)"""
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

from openpilot.selfdrive.modeld import remote_model
from openpilot.selfdrive.modeld.remote_model import PROVING_FRAMES, STATE_PAUSE, RemoteModel

SPEC = NS(packed_layout={}, output_slices={})


class Client:
  """answers every frame, with its sensors when they are asked for; breaks where it is told"""
  def __init__(self, breaks=lambda client, want_state: False):
    self.last_state, self.last_output, self.asked, self.sent, self.breaks = None, None, 0, 0, breaks

  def drain(self):
    pass

  def infer_begin(self, image, packed, frame_id, reset, want_state, deadline):
    self.sent, self.want = self.sent + 1, want_state
    self.asked += want_state
    if self.breaks(self, want_state):
      raise ConnectionError('closed')
    return self.sent

  def infer_end(self, seq, hold):
    if self.want:
      self.last_state = {'temp_c': 61.0, 'power_w': 12.0, 'gpu_load_pct': 40}
    self.last_output = np.zeros(4, np.float32)
    return self.last_output

  def close(self):
    pass


@pytest.fixture
def remote(monkeypatch, tmp_path):
  now = [1000.]
  monkeypatch.setattr(remote_model, 'time', NS(monotonic=lambda: now[0], perf_counter=lambda: now[0]))
  monkeypatch.setattr(remote_model, 'STATE_FILE', str(tmp_path / 'state.json'))
  monkeypatch.setattr(RemoteModel, 'link_loop', lambda self: None)
  m = RemoteModel('127.0.0.1:1', {}, {})
  m.model_name = 'Springbok Parallax'

  def drive(seconds, client=None):
    """-> what the screen has"""
    if client is not None:
      m.link = (client, SPEC, np.zeros(0, np.float32))
    shown = None
    for _ in range(round(seconds * 20)):
      now[0] += .05
      if m.link is not None:
        m.send(None, {}, now[0])
        m.receive()
      shown = m.show_state(shown)
    file = tmp_path / 'state.json'
    return json.loads(file.read_text()) if file.exists() else {}
  m.drive = drive
  return m


def test_the_name_comes_first_and_the_sensors_with_the_driving(remote):
  client = Client()
  assert remote.drive(PROVING_FRAMES / 40, client) == {'name': 'Springbok Parallax'} and client.asked == 0
  assert remote.drive(2.) == {'name': 'Springbok Parallax', 'temp_c': 61., 'power_w': 12., 'gpu_load_pct': 40.}
  assert remote.active


def test_a_break_before_it_drives_says_nothing_of_the_sensors(remote):
  """the first frame after a long wait failed, and the temperature was gone until the next start of the car"""
  remote.drive(1., Client(lambda client, want_state: client.sent == 1))
  assert remote.link is None
  assert remote.drive(3., Client())['temp_c'] == 61.


def test_a_server_that_cannot_be_asked_drives_on(remote):
  """its connection breaks once, then seldom"""
  cannot = Client(lambda client, want_state: want_state)
  remote.drive(2., cannot)
  assert remote.link is None and cannot.asked == 1
  cannot = Client(lambda client, want_state: want_state)
  assert remote.drive(STATE_PAUSE - 10, cannot) == {'name': 'Springbok Parallax'} and remote.active and cannot.asked == 0
  remote.drive(20.)
  assert remote.link is None and cannot.asked == 1
  cannot = Client(lambda client, want_state: want_state)
  remote.drive(STATE_PAUSE * 3, cannot)
  assert remote.active and cannot.asked == 0


def test_it_is_asked_again_after_a_break(remote):
  broken = Client(lambda client, want_state: want_state)
  remote.drive(2., broken)
  assert remote.drive(STATE_PAUSE + 5, Client())['temp_c'] == 61.
