"""Settings > Jetlink > Jetson update: the phone's side (system/npilot/jetson_update.py) with the Jetson's service (s20/jetson/jetson_updater.py)"""
import json
import re
import shutil
import socket
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from openpilot.selfdrive.modeld.parallax import PARALLAX_VERSION
from openpilot.selfdrive.modeld.parallax.heads.v4 import V4Head
from openpilot.system.npilot import jetson_update
from openpilot.system.npilot.jetson_update import JETSON, NETWORK, Watch, ask
from s20.jetson import jetson_updater as jetson


@pytest.fixture
def box(tmp_path, monkeypatch):
  """a Jetson with this phone's Parallax and Jetlink v0.11.2. Commands are kept in ran; update() does what its unit would"""
  parallax = tmp_path / 'parallax'
  shutil.copytree(NETWORK, parallax / 'openpilot/selfdrive/modeld/parallax', ignore=shutil.ignore_patterns('__pycache__'))
  shutil.copy(JETSON / 'parallax_server.py', parallax)
  shutil.copytree(JETSON / 'light', tmp_path / 'light', ignore=shutil.ignore_patterns('__pycache__', '*.rs'))
  conf = tmp_path / 'install.conf'
  conf.write_text('JETLINK_REF=latest\nJETLINK_VERSION=v0.11.2\n')
  for name, value in {'PARALLAX': parallax, 'NETWORK': parallax / 'openpilot/selfdrive/modeld/parallax', 'JETLINK_CONF': conf,
                      'LIGHT': tmp_path / 'light', 'RUN': tmp_path / 'run'}.items():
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


def test_the_version_that_is_shown():
  assert V4Head().name == PARALLAX_VERSION
  assert jetson.RELEASE.fullmatch((JETSON / 'jetlink_version').read_text().strip())


def test_the_same_or_another_version(box):
  seen = box.phone.look()
  assert seen['link'] == 'ok' and seen['state'] == 'none' and seen['parallax'] == {'version': PARALLAX_VERSION, 'wanted': PARALLAX_VERSION, 'same': True}
  assert seen['jetlink'] == {'version': 'v0.11.2', 'wanted': 'v0.11.2', 'same': True}
  (jetson.NETWORK / 'wire.py').write_text('older')
  box.conf.write_text('JETLINK_VERSION=v0.9.10\n')
  seen = box.phone.look()
  assert not seen['parallax']['same'] and not seen['jetlink']['same']


def test_an_older_service_is_told(box, tmp_path, monkeypatch):
  """the same Parallax, but not what does the rest"""
  for name in ('jetson_updater.py', 'jetson_rest.py'):
    shutil.copy(JETSON / name, tmp_path)
  monkeypatch.setattr(jetson, 'HERE', tmp_path)
  assert box.phone.look()['parallax']['same']
  (tmp_path / 'jetson_rest.py').write_text('older')
  assert not box.phone.look()['parallax']['same']
  (tmp_path / 'jetson_rest.py').unlink()
  assert not box.phone.look()['parallax']['same']


def test_traffic_lights_that_were_not_installed_are_told(box, tmp_path):
  (tmp_path / 'light/libsignal_tracker.so').write_bytes(b'older')
  assert not box.phone.look()['parallax']['same']
  shutil.rmtree(tmp_path / 'light')
  assert not box.phone.look()['parallax']['same']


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
  assert seen['state'] == 'done' and seen['parts'] == {'parallax': 'done', 'jetlink': 'done'}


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
  assert seen['state'] == 'failed' and seen['parts'] == {'parallax': 'failed', 'jetlink': 'waiting'}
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
  assert json.dumps(jetson.BRANCH).strip('"') in text
