"""The big model on the Jetson (selfdrive/modeld/big_model.py) against the real server (third_party/jetlink) on a local
port, with an engine that answers fixed numbers."""
import json
import socket
import threading
import time

import numpy as np
import pytest

from openpilot.selfdrive.modeld import big_model

big_model.jetlink()
from jetlink.server.backends.base import IO, write_sidecar
from jetlink.server.cache import EngineCache
from jetlink.server.main import _serve
from jetlink.server.session import EngineHost
from jetlink.transport.tcp import TcpTransport

SPEC = big_model.read_spec()
REAL = big_model.BigModel


class FakeEngine:
  def __init__(self):
    # float32 all over: the host casts, as with the real engines
    self.inputs = {n: IO(n, s, np.dtype(np.float32)) for n, s in SPEC.input_shapes.items()}
    self.outputs = {n: IO(n, s, np.dtype(np.float32)) for n, s in SPEC.output_shapes.items()}
    self.host = {n: np.zeros(io.shape, io.dtype) for n, io in self.inputs.items()}
    self.out = {n: np.zeros(io.shape, io.dtype) for n, io in self.outputs.items()}
    self.last_gpu_us = 0
    self.seen = []
    self.delay = 0.
    self.value = 0.5

  def host_input(self, name):
    return self.host[name]

  def run(self):
    self.seen.append({n: self.host[n].copy() for n in ('new_img', 'desire', 'traffic_convention', 'action_t')} |
                     {'state': float(self.host['state_desire_q'].flat[0])})
    time.sleep(self.delay)
    self.out['outputs'][:] = self.value
    self.out['next_state_desire_q'].flat[0] = self.host['state_desire_q'].flat[0] + 1  # counts the frames since a reset
    return self.out

  def warm(self):
    return 'warm'

  def close(self):
    pass


class FakeBackend:
  name, suffix = 'trt', '.plan'

  def __init__(self, engine):
    self.engine = engine

  def tag(self):
    return 'test'

  def describe(self):
    return {'backend': 'trt', 'runtime_version': 'test', 'device': 'test'}

  def load(self, artifact, report=None):
    return self.engine


class Small:
  """the phone's model: only what the big model uses of it"""
  key, transform_rows = 'default', 5
  k_navigation = nav_map = False

  def __init__(self):
    self.resets = 0

  def warp(self, frames, transforms, vision_buffers=False, night=(0., 0.), prepare_only=False):
    class Image:
      def numpy(self):
        return np.full(SPEC.warped_shape, 7, np.uint8)
    return None if prepare_only else Image()

  def reset(self):
    self.resets += 1


class Server:
  def __init__(self, tmp_path, spec=SPEC, built=True):
    self.engine = FakeEngine()
    cache = EngineCache(tmp_path, FakeBackend(self.engine))
    if built:
      entry = cache.entry(SPEC.sha256)
      entry.path.write_bytes(b'plan')
      write_sidecar(entry.path, {'spec': spec.to_dict()})
    self.host = EngineHost(cache)
    self.socket = TcpTransport.listen('127.0.0.1', 0)
    self.port = self.socket.getsockname()[1]
    self.transport = None
    threading.Thread(target=self.serve, args=(cache,), daemon=True).start()

  def serve(self, cache):
    def accept():
      self.transport, _ = TcpTransport.accept(self.socket)
      return self.transport
    try:
      _serve(cache, accept, host=self.host)
    except OSError:
      pass  # the socket was closed

  def close(self):
    try:
      self.socket.shutdown(socket.SHUT_RDWR)  # wakes accept(), which would still take one connection
    except OSError:
      pass
    self.socket.close()
    if self.transport is not None:
      self.transport.close()
    self.host.close()


@pytest.fixture
def server(tmp_path):
  s = Server(tmp_path)
  yield s
  s.close()


def connect(server, small=None, **kwargs):
  return big_model.BigModel(small or Small(), host='127.0.0.1', port=server.port, **({'timeout': 10.} | kwargs))


def run(model, desire=None, **kwargs):
  d = np.zeros(8)
  if desire is not None:
    d[desire] = 1
  return model.run([None, None], None, d, np.array([1., 0.]), np.array([.2, .4]), **kwargs)


def test_pinned_model():
  # comma's big model in openpilot 1.0.1 (Impala), and the warp's image goes in as it is
  assert SPEC.checkpoint.endswith('7b28765f-05db-4829-9f83-ad42645e1906/24576')
  assert SPEC.warped_shape == (2, 6, 128, 256)
  assert list(SPEC.packed_shapes) == ['desire', 'traffic_convention', 'action_t']
  assert SPEC.output_slices['pad'].stop == SPEC.output_nelem


def test_drives(server):
  model = connect(server)
  model.warmup()
  server.engine.seen.clear()
  out = run(model, desire=3)
  seen = server.engine.seen[-1]
  assert (seen['new_img'] == 7).all()
  assert seen['desire'].tolist() == [0, 0, 0, 1, 0, 0, 0, 0]
  assert seen['traffic_convention'].flatten().tolist() == [1, 0]
  np.testing.assert_allclose(seen['action_t'].flatten(), [.2, .4], rtol=1e-6)
  assert seen['state'] == 0  # the warmup leaves nothing behind
  assert out['plan'].shape == (1, 33, 15) and out['action'].shape == (1, 4)  # the action and its deviation, as the phone's model
  assert out['raw_pred'].shape == (SPEC.output_nelem,) and (out['raw_pred'] == .5).all()
  # the desire is a pulse on its rising edge; the history stays on the Jetson
  run(model, desire=3)
  assert not server.engine.seen[-1]['desire'].any() and server.engine.seen[-1]['state'] == 1
  model.close()


def test_dropped_frame_keeps_the_desire_pulse(server):
  model = connect(server)
  assert run(model, desire=4, prepare_only=True) is None and not server.engine.seen
  run(model, desire=4)
  assert server.engine.seen[-1]['desire'][4] == 1
  model.close()


def test_reset(server):
  small = Small()
  model = connect(server, small)
  run(model, desire=3)
  run(model)
  model.reset()
  run(model, desire=3)
  assert small.resets == 1 and server.engine.seen[-1]['state'] == 0 and server.engine.seen[-1]['desire'][3] == 1
  model.close()


def test_failures_raise(server):
  # late
  model = connect(server, frame_timeout=.1)
  run(model)
  server.engine.delay = .4
  t = time.monotonic()
  with pytest.raises(Exception, match='no answer'):
    run(model)
  assert time.monotonic() - t < .3
  with pytest.raises(Exception, match='previously failed'):
    run(model)
  model.close()
  server.engine.delay = 0.
  # not a number
  model = connect(server)
  server.engine.value = float('nan')
  with pytest.raises(Exception):
    run(model)
  model.close()
  # the cable or the Jetson's power is gone
  server.engine.value = .5
  model = connect(server)
  run(model)
  server.transport.close()
  with pytest.raises(Exception):
    run(model)
  model.close()


def test_waits_for_a_jetson_that_is_still_starting(tmp_path):
  probe = TcpTransport.listen('127.0.0.1', 0)
  port = probe.getsockname()[1]
  probe.close()
  started = []

  def start():
    time.sleep(1.5)
    s = Server(tmp_path)
    s.socket.close()
    s.socket = TcpTransport.listen('127.0.0.1', port)
    threading.Thread(target=s.serve, args=(s.host.cache,), daemon=True).start()
    started.append(s)
  threading.Thread(target=start, daemon=True).start()
  model = big_model.BigModel(Small(), host='127.0.0.1', port=port, timeout=10.)
  assert run(model) is not None
  model.close()
  started[0].close()


@pytest.mark.parametrize('case', ['nobody', 'not built', 'other model'])
def test_no_usable_jetson(tmp_path, case):
  other = json.loads(json.dumps(SPEC.to_dict()))
  other['output_slices']['plan'] = [0, 990]
  s = Server(tmp_path, spec=type(SPEC).from_dict(other) if case == 'other model' else SPEC, built=case != 'not built')
  if case == 'nobody':
    s.close()
  t = time.monotonic()
  with pytest.raises(Exception):
    connect(s, timeout=2.)
  assert time.monotonic() - t < 4
  s.close()


class FakeParams(dict):
  def put_nonblocking(self, key, value):
    self[key] = value


class Switch:
  """JetsonSwitch on a clock of its own; each connected big model is a real one on the test server"""

  def __init__(self, monkeypatch, connect_model):
    self.params = FakeParams()
    self.small = Small()
    self.t = 100.
    monkeypatch.setattr(big_model, 'background_priority', lambda: None)
    monkeypatch.setattr(big_model, 'wait_for_link', lambda: True)
    monkeypatch.setattr(big_model, 'BigModel', connect_model)
    monkeypatch.setattr(big_model, 'PING_TIME', .05)
    monkeypatch.setattr(big_model, 'RETRY_TIME', .05)
    self.sw = big_model.JetsonSwitch(self.params, self.small)
    monkeypatch.setattr(self.sw, 'now', lambda: self.t)

  @property
  def state(self):
    return self.params['BigModelState']

  def step(self, engaged=False, entry_blocked=False, dt=.05):
    self.t += dt
    return self.sw.update(engaged, entry_blocked)

  def wait(self, connected=True):
    end = time.monotonic() + 5
    while (self.sw.model is not None) != connected:
      assert time.monotonic() < end
      time.sleep(.01)

  def close(self):
    # its thread would go on with the next test's server
    self.sw.state = 'off'
    for model in (self.sw.model, self.sw.current):
      if isinstance(model, REAL):
        model.close()
    self.sw.thread.join(10)
    assert not self.sw.thread.is_alive()

  def take_over(self):
    self.wait()
    self.step()
    self.step(dt=big_model.DISENGAGED_TIME)
    for _ in range(100):  # a ping can be under way
      model = self.step(entry_blocked=True, dt=0.)
      if model is not self.small:
        return model
      time.sleep(.01)
    raise AssertionError('did not take over')


@pytest.fixture
def switch(server, monkeypatch):
  s = Switch(monkeypatch, lambda small: REAL(small, host='127.0.0.1', port=server.port, timeout=2.))
  yield s
  s.close()


def test_phone_model_drives_while_engaged(switch):
  assert switch.state == 'connecting' and switch.step(engaged=True) is switch.small
  switch.wait()
  for _ in range(200):  # ready, but never while engaged, whatever selfdrived's events say
    assert switch.step(engaged=True, entry_blocked=True) is switch.small
  assert switch.state == 'ready'


def test_takes_over_once_disengaged(server, switch):
  switch.wait()
  switch.step(engaged=True)
  assert switch.step() is switch.small and switch.state == 'ready'  # a short disengagement does not count
  assert switch.step(engaged=True, dt=.9) is switch.small
  switch.step()
  # it asks for no engaging first, and waits for the answer
  assert switch.step(dt=big_model.DISENGAGED_TIME) is switch.small and switch.state == 'switching'
  assert switch.step() is switch.small
  # engaged in that moment: the phone's model stays
  assert switch.step(engaged=True, entry_blocked=True) is switch.small and switch.state == 'ready'
  model = switch.take_over()
  assert model.key == 'big' and switch.small.resets == 1
  server.engine.seen.clear()
  # no engaging until its history is filled
  for _ in range(big_model.WARM_FRAMES):
    assert switch.step(dt=1.) is model and switch.state == 'switching'
    run(model)
  assert server.engine.seen[0]['state'] == 0 and server.engine.seen[-1]['state'] == big_model.WARM_FRAMES - 1
  assert switch.step() is model and switch.state == 'driving'
  assert switch.step(engaged=True) is model


def test_comes_back_after_a_failure(server, switch):
  model = switch.take_over()
  run(model)
  switch.step(engaged=True)
  server.transport.close()
  with pytest.raises(Exception):
    run(model)
  assert switch.sw.failed() is switch.small and switch.state == 'connecting'
  assert switch.step(engaged=True) is switch.small
  switch.wait()  # connected again
  assert switch.step(engaged=True, dt=10.) is switch.small and switch.state == 'ready'
  again = switch.take_over()
  assert again is not model and run(again) is not None


def test_stays_on_the_phone_after_repeated_failures(switch):
  for i in range(big_model.MAX_FAILURES):
    switch.take_over()
    switch.sw.failed()
    assert switch.state == ('off' if i == big_model.MAX_FAILURES - 1 else 'connecting')
  time.sleep(.3)
  assert switch.sw.model is None and switch.step(dt=10., entry_blocked=True) is switch.small and switch.state == 'off'


def test_lost_while_it_waits(server, switch):
  switch.wait()
  switch.step(engaged=True)
  transport = server.transport
  transport.close()
  end = time.monotonic() + 5
  while server.transport is transport:  # noticed by the ping and connected again; the phone's model never stopped
    assert time.monotonic() < end and switch.step(engaged=True) is switch.small
    time.sleep(.01)
  assert run(switch.take_over()) is not None


@pytest.mark.parametrize('case', ['no cable', 'no Jetson'])
def test_not_there(monkeypatch, case):
  def fail(small):
    raise TimeoutError
  s = Switch(monkeypatch, fail)
  monkeypatch.setattr(big_model, 'wait_for_link', lambda: case != 'no cable')
  for _ in range(20):
    assert s.step(entry_blocked=True, dt=1.) is s.small and s.state == 'connecting'
    time.sleep(.01)
  s.close()


def test_link(tmp_path, monkeypatch):
  monkeypatch.setattr(big_model, 'NET_DIR', tmp_path)
  calls = []

  def ip(*args):
    calls.append(' '.join(args))
    return ''
  monkeypatch.setattr(big_model, 'android_ip', ip)
  (tmp_path / 'wlan0').mkdir()
  assert not big_model.wait_for_link(.2) and not calls  # no adapter
  (tmp_path / 'eth0').mkdir()
  (tmp_path / 'eth0' / 'carrier').write_text('0\n')
  assert not big_model.wait_for_link(.2)  # no cable
  (tmp_path / 'eth0' / 'carrier').write_text('1\n')
  calls.clear()
  assert big_model.wait_for_link(.2)
  assert calls == ['link set eth0 up', '-4 addr show dev eth0', 'addr add 198.18.77.1/24 dev eth0',
                   'route replace 198.18.77.0/24 dev eth0 src 198.18.77.1 table main', 'rule show',
                   'rule add to 198.18.77.0/24 lookup main pref 5000']
  assert not any('default' in c for c in calls)
