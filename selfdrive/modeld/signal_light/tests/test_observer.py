"""signal_lightd: what it sends to the Jetson, when it looks and when it rests. With a stand-in for the recognition."""
import ctypes
import math
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

import cereal.messaging as messaging
from openpilot.common.params import Params
from openpilot.selfdrive.modeld.signal_light import GREEN, NO_LINK, OFF, RED, RESTING, SHOW, SLOW, UNKNOWN, WATCHING, read_mode
from openpilot.selfdrive.modeld.signal_light import observer as observer_py
from openpilot.selfdrive.modeld.signal_light.cadence import ParkRest, RedWait, next_delay, stopped_in_drive
from openpilot.selfdrive.modeld.signal_light.cut import LIBRARY, Cutter, spans
from openpilot.selfdrive.modeld.signal_light.geometry import Place
from s20.jetson.light import wire

CUT_C = Path(observer_py.__file__).with_name('cut.c')
W, H, STRIDE = 1920, 1440, 2048


@pytest.fixture(scope='module')
def library(tmp_path_factory):
  if LIBRARY.exists():
    return LIBRARY
  compiler = shutil.which('clang') or shutil.which('gcc')
  if compiler is None:
    pytest.skip('not built')
  out = tmp_path_factory.mktemp('cut') / 'libsignal_cut.so'
  subprocess.run([compiler, '-O2', '-shared', '-fPIC', str(CUT_C), '-o', str(out)], check=True)
  return out


def nv12(luma, chroma=128):
  out = np.zeros(STRIDE * H * 3 // 2, np.uint8)
  out[:STRIDE * H].reshape(H, STRIDE)[:, :W] = luma
  out[STRIDE * H:] = chroma
  return out


@pytest.mark.parametrize('focal', [1904.76, 1428.57])
def test_a_thing_is_as_big_and_where_the_other_camera_has_it(library, focal):
  luma = np.full((H, W), 40, np.uint8)
  x, y = .12, -.2  # of the view, right and down
  a, b = np.array([x, y]) * focal + [W / 2, H / 2], np.array([x + .05, y + .02]) * focal + [W / 2, H / 2]
  luma[round(a[1]):round(b[1]), round(a[0]):round(b[0])] = 200
  out = Cutter(W, H, focal, library).cut(nv12(luma), STRIDE, STRIDE * H)[:wire.WIDTH * wire.ROWS].reshape(wire.ROWS, wire.WIDTH)
  rows, columns = np.flatnonzero((out > 120).any(1)), np.flatnonzero((out > 120).any(0))
  for got, want in ((columns[0], x * wire.FOCAL + 672), (columns[-1] + 1, (x + .05) * wire.FOCAL + 672), (rows[0], y * wire.FOCAL + 380),
                    (rows[-1] + 1, (y + .02) * wire.FOCAL + 380)):
    assert abs(got - want) <= 1.01
  assert abs(int(out.max()) - 200) <= 1 and abs(int(out.min()) - 40) <= 1


def test_the_weights():
  for scale in (.95, 1.25, 1.669, 2.):
    index, weight = spans(1344, scale, -150.3, 1920)
    assert (weight.sum(1) == 256).all() and index.min() == 0 and index.max() <= 1919


def test_another_camera_is_refused(library):
  with pytest.raises(ValueError):
    Cutter(1928, 1208, 2648., library)
  with pytest.raises(ValueError):
    Cutter(W, H, 1904.76, library).cut(np.zeros(100, np.uint8), STRIDE, STRIDE * H)


def test_how_often():
  assert next_delay(.02, .005, False) == pytest.approx(.03)  # 20 a second at most
  assert next_delay(.04, .04, False) == pytest.approx(.04)   # half of a core
  assert next_delay(.04, .04, True) == pytest.approx(.04 / .7 - .04)
  assert next_delay(.5, .04, False) == 0.


def track(state='red', age=0., **more):
  return {**dict(id=1, box=[650, 250, 690, 262], state=state, age=age, observations=9, seen_red=True, support_state=state,
                 evidence=dict(raw=state, quality=.8, source='detected', red_score=.8, green_score=0.)), **more}


def test_waiting_at_a_red():
  wait, red = RedWait(), dict(state='red', tracks=[track()])
  nothing = dict(state='unknown', tracks=[])
  assert wait.update(1.0, False, red) is False
  assert wait.update(1.05, True, red)
  assert wait.update(1.25, True, nothing) and wait.update(1.45, True, nothing) and wait.update(1.64, True, nothing)
  assert not wait.update(1.7, True, nothing)
  assert wait.update(1.75, True, red) and not wait.update(1.8, True, dict(state='green', tracks=[track('green')]))
  assert wait.update(1.85, True, red) and not wait.update(2.2, True, nothing)  # a gap


class Messages(dict):
  """a SubMaster's side that is used"""
  def __init__(self, age=0., **car):
    car = {**dict(canValid=True, canTimeout=False, gearShifter='park', standstill=True, vEgo=0., brakePressed=False, gasPressed=False), **car}
    super().__init__(carState=NS(**car), selfdriveState=NS(enabled=car.get('enabled', False), active=False))
    self.seen = self.valid = {'carState': True, 'selfdriveState': True}
    self.logMonoTime = dict.fromkeys(self, (time.monotonic() - age) * 1e9)


def test_rest_in_park(monkeypatch):
  now = [100.]
  monkeypatch.setattr(time, 'monotonic', lambda: now[0])
  rest = ParkRest()
  assert not rest.update(Messages())
  now[0] += 1.
  assert rest.update(Messages())
  for other in (dict(gearShifter='drive'), dict(brakePressed=True), dict(gasPressed=True), dict(enabled=True), dict(age=.5), dict(standstill=False)):
    rest.since = now[0] - 9.
    assert not rest.update(Messages(**other)) and rest.since is None
  assert stopped_in_drive(Messages(gearShifter='drive')) and not stopped_in_drive(Messages())
  assert not stopped_in_drive(Messages(gearShifter='drive', age=.2)) and not stopped_in_drive(Messages(gearShifter='drive', gasPressed=True))


def test_the_setting():
  params = Params()
  params.remove('SignalCamera')
  assert read_mode(params) == OFF
  for value, mode in ((1, SHOW), (3, SLOW), (4, OFF), (-1, OFF)):
    params.put('SignalCamera', value)
    assert read_mode(params) == mode
  params.remove('SignalCamera')


def test_a_dim_green_is_shown_and_not_acted_on():
  msg = messaging.new_message('s20SignalLight').s20SignalLight.init('lights', 1)[0]
  observer_py.fill_light(msg, track('green', confirmation='dim_green', base_state='unknown', evidence=dict(raw='unknown', quality=.1, source='x')), Place())
  assert (msg.state, msg.raw, msg.shown, msg.dimGreen) == (UNKNOWN, UNKNOWN, GREEN, True)
  observer_py.fill_light(msg, track(), Place())
  assert (msg.state, msg.raw, msg.shown, msg.dimGreen, msg.x2, msg.carLamp) == (RED, RED, RED, False, 690, False)
  observer_py.fill_light(msg, track(box=[650, 400, 690, 412]), Place([0., 0., 0.]))
  assert msg.carLamp


class Link:
  """the Jetson's end: answers each picture with one red light"""
  def __init__(self, hello=wire.HELLO, silent=False):
    self.server = socket.create_server(('127.0.0.1', 0))
    self.port, self.asked, self.hello, self.silent = self.server.getsockname()[1], [], hello, silent
    threading.Thread(target=self.run, daemon=True).start()

  def run(self):
    while True:
      try:
        sock, _ = self.server.accept()
      except OSError:
        return
      try:
        wire.read(sock, len(wire.HELLO))
        sock.sendall(self.hello)
        while True:
          self.asked.append(wire.REQUEST.unpack(wire.read(sock, wire.REQUEST.size)))
          self.size = len(wire.read(sock, wire.PICTURE))
          if not self.silent:
            sock.sendall(wire.pack_answer(self.asked[-1][1], .004, dict(state='red', reason='', tracks=[track()])))
      except OSError:
        pass


class Camera:
  def __init__(self):
    self.frame_id, self.age, self.timestamp_eof = 0, .05, 0
    self.buffer = NS(width=W, height=H, stride=STRIDE, uv_offset=STRIDE * H, data=nv12(np.full((H, W), 90, np.uint8)))

  def is_connected(self):
    return True

  def recv(self, timeout_ms):
    self.frame_id += 1
    self.timestamp_eof = int((time.clock_gettime(time.CLOCK_BOOTTIME) - self.age) * 1e9)
    return self.buffer


@pytest.fixture
def start(library, monkeypatch):
  monkeypatch.setattr(observer_py, 'Cutter', lambda *a: Cutter(*a, library))
  monkeypatch.setattr(observer_py, 'RETRY_S', .2)
  monkeypatch.setattr(observer_py.Jetson, 'address', lambda self: '127.0.0.1')
  def make(link):
    params = Params()
    observer = observer_py.Observer(params, observer_py.Jetson(params, link.port), 1904.76)
    observer.client, observer.sent = Camera(), []
    monkeypatch.setattr(observer.pm, 'send', lambda service, msg: observer.sent.append(msg.as_reader().s20SignalLight))
    return observer
  return make


def test_pictures_go_out_and_lights_come_back(start):
  link = Link()
  observer = start(link)
  for _ in range(4):
    observer.step()
  assert [a[0] & wire.NEW for a in link.asked] == [wire.NEW, 0, 0] and link.size == wire.PICTURE
  seen = [s for s in observer.sent if s.state == WATCHING]
  assert len(seen) == 3 and len({s.session for s in seen}) == 1 and seen[0].lights[0].state == RED
  age = time.monotonic() - seen[-1].timestampEof / 1e9
  assert .05 < age < .5 and math.isclose(seen[-1].resultAge, age, abs_tol=.1)


def test_an_old_picture_is_not_sent(start):
  link = Link()
  observer = start(link)
  observer.client.age = .3
  for _ in range(3):
    observer.step()
  assert not link.asked and not any(s.lights for s in observer.sent)
  observer.client.age = .05
  observer.step()
  observer.step()
  session = observer.session
  observer.client.age = .3
  observer.step()
  observer.client.age = .05
  observer.step()  # one late picture is not the end of what was seen
  assert observer.session == session and [a[0] & wire.NEW for a in link.asked] == [wire.NEW, 0, 0]


def test_a_silent_jetson_is_left(start, monkeypatch):
  monkeypatch.setattr(observer_py, 'ANSWER_S', .05)
  observer = start(Link(silent=True))
  observer.step()
  session = observer.session
  observer.step()
  assert observer.jetson.sock is None and observer.session != session
  observer.told_at = 0.
  observer.step()
  assert observer.sent[-1].state == NO_LINK and not observer.sent[-1].lights


def test_another_version_is_asked_seldom(start):
  observer = start(Link(hello=b'NPSL\x63\0\0\0'))
  observer.step()
  assert observer.jetson.sock is None and observer.jetson.retry_at > time.monotonic() + 50


def test_resting_says_so_and_sends_nothing(start, monkeypatch):
  link = Link()
  observer = start(link)
  for _ in range(3):
    observer.step()
  asked, session = len(link.asked), observer.session
  monkeypatch.setattr(observer.rest, 'update', lambda sm: True)
  for _ in range(5):
    observer.step()
  assert len(link.asked) == asked and observer.sent[-1].state == RESTING and observer.session != session
  monkeypatch.setattr(observer.rest, 'update', lambda sm: False)
  observer.step()
  assert link.asked[-1][0] & wire.NEW


def test_wifi_has_no_room(monkeypatch):
  params = Params()
  jetson = observer_py.Jetson(params)
  monkeypatch.setattr(observer_py, 'prefer_wired', lambda route: None)
  for address, route, want in (('auto', {'gateway': '192.168.60.2'}, '192.168.60.2'), ('192.168.60.2', {'gateway': '192.168.60.2'}, '192.168.60.2'),
                               ('192.168.0.7', {'gateway': '192.168.60.2'}, None), ('192.168.0.7', None, None), ('auto', None, None)):
    params.put('JetlinkAddress', address)
    monkeypatch.setattr(observer_py, 'wired_route', lambda route=route: route)
    assert jetson.address() == want
  params.remove('JetlinkAddress')


def test_the_recognition_for_the_jetson_is_there():
  """an aarch64 library with the calls that tracker.py makes"""
  data = (Path(wire.__file__).parent / 'libsignal_tracker.so').read_bytes()
  assert data[:4] == b'\x7fELF' and data[18] == 183 and all(name in data for name in (b'tracker_new', b'tracker_free', b'tracker_process'))
  if os.uname().machine == 'aarch64':
    ctypes.CDLL(str(Path(wire.__file__).parent / 'libsignal_tracker.so'))
