"""the big model chosen on the phone (selfdrive/modeld/remote_model.py ModelChoice), against a server over a real socket"""
import json
import zlib
import socket
import threading
import time
from pathlib import Path

import pytest

from jetlink import protocol as P
from jetlink.transport.tcp import TcpTransport
from openpilot.selfdrive.modeld import remote_model
from openpilot.selfdrive.modeld.remote_model import SPRINGBOK_BYTES, SPRINGBOK_SHA

IMPALA, OTHER = 'a' * 64, 'b' * 64
SHAPES = {'new_img': ((2, 6, 128, 256), 'uint8'), 'desire': ((8,), 'float'), 'traffic_convention': ((1, 2), 'float'), 'action_t': ((1, 2), 'float')}


class FakeParams(dict):
  put = dict.__setitem__

  def remove(self, key):
    self.pop(key, None)


class Server:
  """its choice as Jetlink's PickStore for one phone: the later of the two"""
  def __init__(self, ready=(IMPALA, OTHER), files=(), pick=IMPALA, pick_at=1000.0):
    self.ready, self.files, self.pick, self.pick_at = list(ready), dict(files), pick, pick_at
    self.names = {IMPALA: 'Impala Model v1.3 (December 17, 2026)', SPRINGBOK_SHA: 'Springbok'}
    self.asked = []
    self.nbytes = None
    self.sock = TcpTransport.listen('127.0.0.1', 0)
    self.port = self.sock.getsockname()[1]
    threading.Thread(target=self.run, daemon=True).start()

  def spec(self, sha256):
    return {'sha256': sha256, 'nbytes': 1, 'frame_skip': 4, 'checkpoint': None, 'input_shapes': {k: list(v[0]) for k, v in SHAPES.items()},
            'output_shapes': {'outputs': [1, 10]}, 'output_slices': {'plan': [0, 10]}, 'extra_inputs': []}

  def run(self):
    while True:
      t = TcpTransport.accept(self.sock)[0] if hasattr(TcpTransport, 'accept') else TcpTransport(self.sock.accept()[0])
      try:
        while True:
          message = t.recv()
          body = json.loads(bytes(message.payload)) if message.msg_type in (P.Msg.HELLO_REQ, P.Msg.ENGINE_REQ) else {}
          if message.msg_type == P.Msg.HELLO_REQ:
            theirs = body['client'].get('pick')
            if theirs and theirs['at'] > self.pick_at:
              self.pick, self.pick_at, self.nbytes = theirs['sha256'], theirs['at'], theirs.get('nbytes')
            t.send_json(P.Msg.HELLO_RESP, message.seq, {
              'device': 'test', 'loaded': IMPALA, 'cached_models': self.ready,
              'pick': {'sha256': self.pick, 'nbytes': self.nbytes, 'name': self.names.get(self.pick)} if self.pick else None})
          elif message.msg_type == P.Msg.ENGINE_REQ:
            sha256 = body['sha256']
            self.asked.append(sha256)
            # as Jetlink: a file counts only with its size
            if sha256 not in self.ready and self.files.get(sha256) == body['nbytes']:
              t.send_json(P.Msg.ENGINE_RESP, message.seq, {'state': 'building', 'sha256': sha256})
              t.send_json(P.Msg.ENGINE_STATE if hasattr(P.Msg, 'ENGINE_STATE') else P.Msg.PROGRESS, 0,
                          {'state': 'building', 'sha256': sha256, 'stage': 'build', 'frac': .5, 'msg': ''})
              time.sleep(.3)
              self.ready.append(sha256)
            there = sha256 in self.ready
            t.send_json(P.Msg.ENGINE_RESP, message.seq, {'state': 'ready', 'sha256': sha256, 'spec': self.spec(sha256)} if there else
                        {'state': 'need_upload', 'sha256': sha256})
      except Exception:
        pass


@pytest.fixture
def connect(monkeypatch):
  monkeypatch.setattr(remote_model, 'check_spec', lambda *a: None)
  monkeypatch.setattr(remote_model, 'wired_route', lambda: None)

  def f(server, params, wait=lambda link, said: link.link is not None):
    said = []
    link = remote_model.RemoteModel(f'127.0.0.1:{server.port}', {}, {}, said.append, params)
    end = time.monotonic() + 4
    while not wait(link, said) and time.monotonic() < end:
      time.sleep(.01)
    assert wait(link, said), said
    time.sleep(.1)
    link.retry_at = 1e12
    return link, said
  return f


def pick(sha256, at=2000.0):
  return json.dumps({'sha256': sha256, 'name': 'x', 'at': at})


def test_without_a_choice_the_servers_model(connect):
  params, server = FakeParams(), Server()
  link, _ = connect(server, params)
  assert server.asked == [IMPALA] and link.model_name == 'Impala v1.3'
  known = json.loads(params['JetlinkModels'])
  assert known == {'ready': [IMPALA, OTHER], 'names': {IMPALA: server.names[IMPALA]}, 'now': IMPALA}


def test_the_phones_choice_drives_and_stays(connect):
  params, server = FakeParams(JetlinkPick=pick(OTHER)), Server()
  for _ in range(2):
    link, _ = connect(server, params)
    assert link.link[1].sha256 == OTHER
    link.link[0].close()
  assert 'JetlinkPick' in params


def test_a_later_choice_on_the_server_ends_the_phones(connect):
  params, server = FakeParams(JetlinkPick=pick(OTHER)), Server(pick_at=3000.0)
  assert connect(server, params)[0].link[1].sha256 == IMPALA
  assert 'JetlinkPick' not in params


def test_a_server_that_knows_no_choices(connect):
  params, server = FakeParams(JetlinkPick=pick(OTHER)), Server(pick=None)
  server.pick_at = 1e18
  assert connect(server, params)[0].link[1].sha256 == OTHER


def test_one_not_ready_is_prepared_first(connect):
  params, server = FakeParams(JetlinkPick=pick(SPRINGBOK_SHA)), Server(files={SPRINGBOK_SHA: SPRINGBOK_BYTES})
  link, said = connect(server, params)
  assert said[-1] == 'ready' and 'preparing' in said and link.model_name == 'Springbok'
  assert not link.link[0].want_hidden  # its camera features stay there


def test_its_size_is_sent_whoever_chose_it(connect):
  server = Server(files={SPRINGBOK_SHA: SPRINGBOK_BYTES}, pick=SPRINGBOK_SHA, pick_at=3000.0)  # kept by the server without its size
  assert connect(server, FakeParams(JetlinkPick=pick(SPRINGBOK_SHA)))[0].link[1].sha256 == SPRINGBOK_SHA


def test_a_name_and_not_a_digest(connect):
  server = Server(ready=[SPRINGBOK_SHA, IMPALA], pick=SPRINGBOK_SHA)
  server.names = {SPRINGBOK_SHA: SPRINGBOK_SHA[:16], IMPALA: IMPALA[:16]}  # made ready there by hand
  params = FakeParams(JetlinkModels=json.dumps({'names': {IMPALA: 'Impala Model v1.3'}}))
  link, _ = connect(server, params)
  assert link.model_name == 'Springbok'
  link.link[0].close()
  server.pick = IMPALA
  assert connect(server, params)[0].model_name == 'Impala v1.3'


def test_names_on_a_phone_that_never_had_them(connect):
  impala = '1c0b59d6b9e5a499cf491bdd7020303f30bd2b022a5fba68ca57d42f4cb2627d'
  params, server = FakeParams(), Server(ready=[impala, SPRINGBOK_SHA, OTHER], pick=SPRINGBOK_SHA)
  connect(server, params)
  assert json.loads(params['JetlinkModels'])['names'] == {impala: 'Impala Model v1.3 (December 17, 2026)', SPRINGBOK_SHA: 'Springbok'}


def test_a_digest_that_was_kept_as_the_name(connect):
  """chosen in the settings while its name was not known: the phone's choice, its list and the server all have "Model 1c0b59d6\""""
  impala, shown = '1c0b59d6b9e5a499cf491bdd7020303f30bd2b022a5fba68ca57d42f4cb2627d', '모델 1c0b59d6'
  params = FakeParams(JetlinkPick=json.dumps({'sha256': impala, 'name': shown, 'at': 2000.0}), JetlinkModels=json.dumps({'names': {impala: shown}}))
  server = Server(ready=[impala], pick=impala)
  server.names = {impala: shown}
  link, _ = connect(server, params)
  assert link.model_name == 'Impala v1.3'
  assert json.loads(params['JetlinkModels'])['names'] == {impala: 'Impala Model v1.3 (December 17, 2026)'}


def test_the_size_is_that_of_the_file():
  data = (Path(__file__).parents[3] / 's20/jetson/parallax_model.patch').read_bytes()
  assert json.loads(zlib.decompress(data).split(b'\n', 1)[0])['result_size'] == SPRINGBOK_BYTES


def test_one_the_server_has_not(connect):
  params, server = FakeParams(JetlinkPick=pick(SPRINGBOK_SHA)), Server()
  link, said = connect(server, params, lambda link, said: 'no model on the server' in said)
  assert link.link is None


@pytest.mark.parametrize('bad', ['', 'x', '[]', '{"sha256": 5, "at": 1}', '{"sha256": "abc", "at": 1}', json.dumps({'sha256': OTHER})])
def test_a_broken_choice_is_none(connect, bad):
  params, server = FakeParams(JetlinkPick=bad, JetlinkModels='{"names": 3}'), Server()
  assert connect(server, params)[0].link[1].sha256 == IMPALA


def test_a_server_that_is_gone_while_it_loads_is_noticed(connect):
  """its power cut: no word comes, and a model may take minutes to load"""
  link, _ = connect(Server(), FakeParams())
  sock = link.link[0].t.sock
  idle, every, count = (sock.getsockopt(socket.IPPROTO_TCP, o) for o in (socket.TCP_KEEPIDLE, socket.TCP_KEEPINTVL, socket.TCP_KEEPCNT))
  assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) and idle + every * count <= 8
