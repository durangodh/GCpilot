"""focus.py: the sharpest focus found over a make-believe camera bridge, and the driver's own value left as it was"""
import contextlib
import os
import socket
import threading
import time

import numpy as np
import pytest

from cereal import car, log
from openpilot.system.npilot import camera40, camerad, focus

W, H, STRIDE, BUFFERS = 320, 240, 384, 45
SIZE = STRIDE * H * 3 // 2
rng = np.random.default_rng(0)
SCENE = rng.integers(40, 200, (H, W)).astype(np.float32)


class Phone:
  """its property, and a camera that is the sharper the nearer the focus is to `sharp`"""
  def __init__(self, sharp=0.25, own='', effect=1., moved=False, refuse=0):
    self.sharp, self.property, self.effect, self.moved, self.refuse = sharp, own, effect, moved, refuse
    self.written, self.opened = [], []

  def write(self, value):
    self.property = value
    self.written.append(value)

  def picture(self, value):
    detail = 1. / (1. + 4 * self.effect * (value - self.sharp) ** 2)
    if self.moved:
      detail *= 1. - 0.03 * len(self.opened)
    return np.clip(SCENE.mean() + (SCENE - SCENE.mean()) * detail + rng.normal(0, 12, SCENE.shape), 0, 255).astype(np.uint8)

  def connect(self, path, wait):
    if self.refuse:
      self.refuse -= 1
      return None
    value = focus.focus_of(self.property)
    self.opened.append(value)
    ours, theirs = socket.socketpair()
    fds = [os.memfd_create('b') for _ in range(BUFFERS)]
    for fd in fds:
      os.truncate(fd, SIZE)
    header = camera40.HEADER.pack(camera40.MAGIC, camera40.VERSION, W, H, STRIDE, STRIDE * H, SIZE, BUFFERS, 40, 1428., 20)
    socket.send_fds(theirs, [header], fds)

    def run():
      free = list(range(BUFFERS))
      with contextlib.suppress(OSError):
        for i in range(200):
          buf = free.pop(0)
          image = np.zeros((H, STRIDE), np.uint8)
          image[:, :W] = self.picture(value)
          os.pwrite(fds[buf], image.tobytes(), 0)
          theirs.sendall(camera40.FRAME.pack(buf, i, 0, 0, 0, 0, 0))
          free.append(theirs.recv(1)[0])
      for fd in fds:
        os.close(fd)
      theirs.close()
    threading.Thread(target=run, daemon=True).start()
    return camerad.Bridge(ours)


@pytest.fixture
def find(monkeypatch):
  def f(phone):
    monkeypatch.setattr(focus, 'read_property', lambda: phone.property)
    monkeypatch.setattr(focus, 'write_property', phone.write)
    monkeypatch.setattr(focus, 'rom_supports_camera40', lambda: False)
    monkeypatch.setattr(camerad, 'connect', phone.connect)
    monkeypatch.setattr(camerad, 'dmabuf_read', lambda fd: contextlib.nullcontext())
    monkeypatch.setattr(focus.time, 'sleep', lambda s: None)
    said = []
    return focus.find(said.append), said
  return f


@pytest.mark.parametrize('sharp', [0., 0.3, 1.2, 4.5])
def test_finds_the_sharpest(find, sharp):
  phone = Phone(sharp)
  result, said = find(phone)
  assert result['result'] == 'better' and abs(result['best'] - sharp) <= 0.25 and result['now'] == 0.5 and result['gain'] > 1.05
  assert said == sorted(said) and said[0] == 0 and said[-1] < 100
  assert phone.property == '' and phone.opened[-1] == 0.5  # nothing changed by itself


def test_the_value_now_is_the_best(find):
  assert find(Phone(0.4, own='0.4'))[0]['result'] == 'good'


def test_a_value_without_effect(find):
  assert find(Phone(effect=0.))[0]['result'] == 'same'


def test_the_phone_moved(find):
  assert find(Phone(0.5, moved=True))[0]['result'] == 'unsteady'


def test_the_property_holds_a_test_value_only_while_the_camera_opens(find):
  phone = Phone(own='0.75', refuse=2)
  find(phone)
  assert phone.written[1::2] == ['0.75'] * (len(phone.written) // 2) and phone.property == '0.75'


class Params(dict):
  def get_bool(self, key):
    if key == 'IsOnroad' and self.get('OnroadCycleRequested') and self['IsTakingSnapshot']:
      self['IsOnroad'] = self.stuck
    return self.get(key, False)
  put_bool = dict.__setitem__
  stuck = False


def test_with_the_car_on_the_driving_goes_down_first(monkeypatch):
  monkeypatch.setattr(focus.time, 'sleep', lambda s: None)
  monkeypatch.setattr(focus, 'parked', lambda: True)
  params = Params(IsOnroad=True)
  focus.take_camera(params)
  assert params == {'IsOnroad': False, 'IsTakingSnapshot': True, 'OnroadCycleRequested': True}
  params = Params()
  focus.take_camera(params)  # the car is off
  assert params == {'IsTakingSnapshot': True}


def test_not_while_driving(monkeypatch):
  monkeypatch.setattr(focus, 'parked', lambda: False)
  params = Params(IsOnroad=True)
  with pytest.raises(focus.Stopped):
    focus.take_camera(params)
  assert params == {'IsOnroad': True}


def test_processes_that_do_not_stop(monkeypatch):
  monkeypatch.setattr(focus, 'DOWN_S', 0.1)
  monkeypatch.setattr(focus, 'parked', lambda: True)
  params = Params(IsOnroad=True)
  params.stuck = True
  with pytest.raises(ConnectionError):
    focus.take_camera(params)


@pytest.mark.parametrize('change, ok', [({}, True), ({'gearShifter': 'drive'}, False), ({'vEgo': 1.}, False), ({'enabled': True}, False), (None, False)])
def test_parked(monkeypatch, change, ok):
  cs, state = car.CarState.new_message(canValid=True, gearShifter='park'), log.SelfdriveState.new_message()
  for k, v in (change or {}).items():
    setattr(state if k == 'enabled' else cs, k, v)

  class SM(dict):
    seen = {'carState': change is not None}

    def update(self, timeout):
      time.sleep(.5)
  monkeypatch.setattr(focus.messaging, 'SubMaster', lambda services: SM(carState=cs, selfdriveState=state))
  assert focus.parked() == ok


def test_a_camera_that_does_not_open(find, monkeypatch):
  monkeypatch.setattr(focus, 'OPEN_S', 0.1)
  phone = Phone(own='1', refuse=10 ** 9)
  with pytest.raises(ConnectionError):
    find(phone)
  assert phone.property == '1'


@pytest.mark.parametrize('text, value', [('', 0.5), ('x', 0.5), ('0', 0.), ('11', 0.5), ('-1', 0.5), ('0.25', 0.25)])
def test_read_as_the_bridge_reads_it(text, value):
  assert focus.focus_of(text) == value
