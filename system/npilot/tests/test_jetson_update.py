"""Settings > Jetlink > Jetson: the phone's side (system/npilot/jetson_update.py) with the Jetson's service (s20/jetson/jetson_updater.py)"""
import json
import re
import shutil
import socket
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from openpilot.selfdrive.modeld.remote_model import SPRINGBOK_SHA
from openpilot.system.npilot import jetson_update
from openpilot.system.npilot.jetson_update import JETSON, SERVICES, Watch, ask
from s20.jetson import jetson_updater as jetson


@pytest.fixture
def box(tmp_path, monkeypatch):
  """a Jetson with this phone's services and Jetlink v0.11.2. Commands are kept in ran; update() does what its unit would"""
  here = tmp_path / 'services'
  here.mkdir()
  for name in SERVICES:
    shutil.copy(JETSON / name, here)
  conf = tmp_path / 'install.conf'
  conf.write_text('JETLINK_REF=latest\nJETLINK_VERSION=v0.11.2\n')
  for name, value in {'HERE': here, 'JETLINK_CONF': conf, 'RUN': tmp_path / 'run'}.items():
    monkeypatch.setattr(jetson, name, value)
  box = SimpleNamespace(ran=[], phones='', unit=0, conf=conf, wanted='v0.11.2', fail=None)

  def run(command, **kw):
    box.ran.append([str(c) for c in command])
    if box.fail and box.fail in box.ran[-1]:
      raise subprocess.CalledProcessError(1, command)
    return SimpleNamespace(returncode=box.unit, stdout=box.phones)
  monkeypatch.setattr(jetson.subprocess, 'run', run)

  def fetch(url, **headers):
    return b'a' * 40 if url == jetson.NEWEST else box.wanted.encode() if url.endswith('jetlink_version') else b'script'
  monkeypatch.setattr(jetson, 'fetch', fetch)
  server = socket.create_server(('127.0.0.1', 0))

  def accept():
    while True:
      threading.Thread(target=jetson.serve, args=server.accept(), daemon=True).start()
  threading.Thread(target=accept, daemon=True).start()
  monkeypatch.setattr(jetson_update, 'PORT', server.getsockname()[1])
  monkeypatch.setattr(jetson_update.ask, '__defaults__', (server.getsockname()[1],))
  monkeypatch.setattr(jetson_update, 'wired_route', lambda: None)
  box.phone = Watch({'JetlinkAddress': '127.0.0.1:5612'})
  return box


def test_the_same_or_another_version(box):
  seen = box.phone.look()
  assert seen['link'] == 'ok' and seen['state'] == 'none' and seen['services'] == {'same': True}
  assert seen['jetlink'] == {'version': 'v0.11.2', 'wanted': 'v0.11.2', 'same': True}
  (jetson.HERE / 'jetson_rest.py').write_text('older')
  box.conf.write_text('JETLINK_VERSION=v0.9.10\n')
  seen = box.phone.look()
  assert not seen['services']['same'] and not seen['jetlink']['same']
  (jetson.HERE / 'jetson_rest.py').unlink()
  assert not box.phone.look()['services']['same']


def test_a_jetson_from_before(box, monkeypatch):
  """it still has the small network and tells of its files: the update is offered, and followed while that Jetson's own updater does it"""
  now = jetson.status

  def status():
    told = now()
    return {**told, 'parts': {'parallax': 'running', 'jetlink': 'waiting'},
            'parallax': {'version': 'V4.4.7', 'files': {**told.pop('services')['files'], 'wire.py': '0123456789abcdef'}}}
  monkeypatch.setattr(jetson, 'status', status)
  seen = box.phone.look()
  assert seen['services'] == {'same': False} and 'parallax' not in seen and seen['jetlink']['same']
  assert seen['parts'] == {'services': 'running', 'jetlink': 'waiting'}
  assert box.phone.look('update')['link'] == 'ok' and any(c[0] == 'systemd-run' for c in box.ran)
  monkeypatch.setattr(jetson, 'status', lambda: {**status(), 'state': 'done', 'parts': {'parallax': 'done', 'jetlink': 'done'}})
  seen = box.phone.look()
  assert seen['state'] == 'none' and seen['parts'] == {} and not seen['services']['same']  # done, but by an earlier update


def test_an_update_from_the_phone(box):
  box.conf.write_text('JETLINK_VERSION=v0.9.10\n')
  assert box.phone.look('update')['state'] == 'running'
  unit = box.ran[-1]
  assert unit[0] == 'systemd-run' and '--run' in unit[-3]
  count = len(box.ran)
  assert box.phone.look('update')['state'] == 'running' and not any(c[0] == 'systemd-run' for c in box.ran[count:])  # one at a time
  assert box.phone.look('reboot')['error'] == 'updating'
  (jetson.RUN / 'log').write_text('\x1b[32m== 1/4\x1b[0m\n\n| wait 1s\r/ wait 2s\r\n')
  assert box.phone.look()['lines'] == ['== 1/4', '/ wait 2s']
  assert jetson.run_update() == 0
  assert box.ran[-2:] == [['bash', '-s'], [str(jetson.JETLINK), 'update', '--ref', 'v0.11.2']]
  seen = box.phone.look()
  assert seen['state'] == 'done' and seen['parts'] == {'services': 'done', 'jetlink': 'done'}


def test_a_newer_jetlink_is_left(box):
  box.conf.write_text('JETLINK_VERSION=v0.12.1\n')
  jetson.start_update()
  jetson.run_update()
  assert not any('--ref' in c for c in box.ran)


def test_a_failure_is_shown_and_ends_it(box):
  box.fail = 'bash'
  jetson.start_update()
  assert jetson.run_update() == 1
  seen = box.phone.look()
  assert seen['state'] == 'failed' and seen['parts'] == {'services': 'failed', 'jetlink': 'waiting'}
  box.fail = None
  assert box.phone.look('update')['state'] == 'running'  # again


def test_an_update_that_was_ended_from_outside(box, monkeypatch):
  jetson.start_update()
  now = time.monotonic()
  monkeypatch.setattr(jetson.time, 'monotonic', lambda: now + 60.)
  assert jetson.status()['state'] == 'running'
  box.unit = 3
  assert jetson.status()['state'] == 'failed'


def test_only_the_phone_that_drives_may_ask(box):
  box.phones = '0 0 [::ffff:192.168.60.2]:5599 [::ffff:192.168.60.1]:40000\n'
  for what in ('update', 'reboot'):
    assert box.phone.look(what)['error'] == 'in use'
  assert not any(c[0] in ('systemd-run', 'systemctl') for c in box.ran)
  box.phones += '0 0 127.0.0.1:5599 127.0.0.1:40001\n'
  assert 'error' not in box.phone.look('reboot') and ['systemctl', '--no-block', 'reboot'] in box.ran


def test_what_it_does_when_the_car_is_off(box, tmp_path, monkeypatch):
  assert box.phone.look()['rest'] is None and box.phone.look('rest', minutes=4) == {'link': 'ok', 'error': 'unknown'}
  monkeypatch.setattr(jetson, 'guard', jetson.RestGuard(tmp_path / 'rest.json', lambda: False))
  assert box.phone.look()['rest']['minutes'] == 0
  assert box.phone.look('rest', minutes=4)['rest']['minutes'] == 4
  assert box.phone.look('rest', minutes=5)['error'] == 'unknown' and box.phone.look()['rest']['minutes'] == 4
  assert json.loads((tmp_path / 'rest.json').read_text())['minutes'] == 4


@pytest.mark.parametrize('sent', [b'POST /update HTTP/1.1\r\n\r\n', b'[1]\n', b'x' * 5000, b'\n'])
def test_what_is_not_the_phone(box, sent):
  with socket.create_connection(('127.0.0.1', jetson_update.PORT)) as sock:
    sock.sendall(sent)
    try:
      assert sock.recv(100) == b''
    except ConnectionResetError:
      pass
  assert box.ran == [] and ask('127.0.0.1', 'format') == {'error': 'unknown'}


def test_no_jetson(monkeypatch):
  monkeypatch.setattr(jetson_update, 'wired_route', lambda: None)
  assert Watch({'JetlinkAddress': ''}).look() == {'link': 'none'} and Watch({'JetlinkAddress': 'auto'}).look() == {'link': 'none'}

  def refused(*a):
    raise ConnectionRefusedError
  monkeypatch.setattr(jetson_update, 'ask', refused)
  assert Watch({'JetlinkAddress': '192.168.60.2'}).look() == {'link': 'old'}


def test_the_installer_sets_the_service_up():
  text = (JETSON / 'install_parallax.sh').read_text()
  assert 'jetson_updater.py; do' in text and f'wait_port {jetson.PORT} ' in text and re.search(r'NPILOT_USER=\$USER', text)
  assert json.dumps(jetson.BRANCH).strip('"') in text and f'SPRINGBOK={SPRINGBOK_SHA} ' in text
  assert jetson.RELEASE.fullmatch((JETSON / 'jetlink_version').read_text().strip())
  assert all(name in text.split('for file in ')[1] and name in text.split('for file in ')[2] for name in SERVICES)
