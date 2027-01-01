#!/usr/bin/env python3
"""Runs on the Jetson as root (install_parallax.sh sets it up): updates Parallax and Jetlink when the phone asks (Settings > Jetlink >
Jetson update, system/npilot/jetson_update.py).

One line of JSON comes, one goes back: {"do": "status" | "update" | "reboot" | "rest", "minutes": of rest}
(jetson_rest.py). Nothing else of what comes is used: an update takes this project's g_jetson branch and the Jetlink release that its
jetlink_version names, from their own addresses. While phones use the big model only they may ask. Ubuntu and JetPack are
not touched. Needs Python 3 only.

An update is a unit of its own (UNIT), so that it goes on while this service and the others are replaced; its state is in RUN."""
import functools
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
  from jetson_rest import MINUTES, RestGuard  # beside this file on the Jetson
except ImportError:
  from s20.jetson.jetson_rest import MINUTES, RestGuard

PORT = 5602
BRANCH = 'g_jetson'
RAW = 'https://raw.githubusercontent.com/durangodh/GCpilot/'
NEWEST = f'https://api.github.com/repos/durangodh/GCpilot/commits/{BRANCH}'
PARALLAX = Path('/opt/npilot-parallax')
NETWORK = PARALLAX / 'openpilot/selfdrive/modeld/parallax'
LIGHT = Path('/opt/npilot-light')
LIGHT_FILES = ('server.py', 'tracker.py', 'wire.py', 'libsignal_tracker.so')
HERE = Path(__file__).resolve().parent
JETLINK = Path('/usr/local/bin/jetlink')
JETLINK_CONF = Path('/etc/jetlink/install.conf')
JETLINK_PORT = 5599
RUN = Path('/run/npilot-update')
REST = Path('/opt/npilot-update/rest.json')
UNIT = 'npilot-update-run'
RELEASE = re.compile(r'v\d+\.\d+\.\d+')
LINES, LINE_LENGTH = 6, 160  # as the phone has room for
STARTING_S = 15.  # until systemd shows a new unit


def release(text):
  return [int(n) for n in text[1:].split('.')]


def jetlink_version():
  """'' without one"""
  try:
    found = re.search(r'^JETLINK_VERSION=(\S+)', JETLINK_CONF.read_text(), re.M)
  except OSError:
    return ''
  return found.group(1) if found else ''


@functools.lru_cache(64)
def digest(path, changed):
  return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def parallax_files():
  """name -> digest, the phone compares them with its own"""
  files = {str(p.relative_to(NETWORK)): p for p in NETWORK.rglob('*') if p.suffix in ('.py', '.json', '.npz')}
  files['parallax_server.py'] = PARALLAX / 'parallax_server.py'
  files.update({name: HERE / name for name in ('jetson_updater.py', 'jetson_rest.py')})
  files.update({f'light/{name}': LIGHT / name for name in LIGHT_FILES})
  return {name: digest(path, path.stat().st_mtime_ns) for name, path in files.items() if path.is_file()}


def parallax_version():
  try:
    found = re.search(r"^PARALLAX_VERSION = '(.+)'", (NETWORK / '__init__.py').read_text(), re.M)
  except OSError:
    return ''
  return found.group(1) if found else ''


# the update

def note(**changes):
  """the state that the phone sees"""
  state = read_state()
  state.update(changes)
  new = RUN / 'state.new'
  new.write_text(json.dumps(state))
  new.replace(RUN / 'state.json')


def read_state():
  try:
    return json.loads((RUN / 'state.json').read_text())
  except (OSError, ValueError):
    return {}


def fetch(url, **headers):
  with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
    return response.read()


def source():
  """this project's files as of its newest commit; by the branch's name they can be some minutes old"""
  try:
    commit = fetch(NEWEST, Accept='application/vnd.github.sha').decode().strip()
  except OSError:
    commit = ''
  return RAW + (commit if re.fullmatch(r'[0-9a-f]{40}', commit) else BRANCH)


def update_parallax(at):
  script = fetch(f'{at}/s20/jetson/install_parallax.sh')
  subprocess.run(['bash', '-s'], input=script, env={**os.environ, 'PARALLAX_FROM': at}, check=True)


def update_jetlink(at):
  wanted, have = fetch(f'{at}/s20/jetson/jetlink_version').decode().strip(), jetlink_version()
  if not RELEASE.fullmatch(wanted):
    raise ValueError('jetlink_version')
  if RELEASE.fullmatch(have) and release(have) >= release(wanted):
    print(f'Jetlink {have}: 이미 최신입니다.', flush=True)
    return
  subprocess.run([str(JETLINK), 'update', '--ref', wanted], stdin=subprocess.DEVNULL, check=True)


def run_update():
  parts = {'parallax': update_parallax, 'jetlink': update_jetlink}
  done = dict.fromkeys(parts, 'waiting')
  note(parts=done)
  part = next(iter(parts))
  try:
    at = source()
    for part in parts:
      done[part] = 'running'
      note(parts=done)
      parts[part](at)
      done[part] = 'done'
    note(parts=done, state='done', seconds=time.monotonic() - read_state()['started'])
  except Exception as e:
    if not isinstance(e, subprocess.CalledProcessError):  # that one has said it itself
      print('!!', '인터넷에 연결되지 않았습니다.' if isinstance(e, urllib.error.URLError) else repr(e), flush=True)
    done[part] = 'failed'
    note(parts=done, state='failed', seconds=time.monotonic() - read_state()['started'])
    return 1
  return 0


# the service

guard = None  # RestGuard

def running():
  """the update's unit is there"""
  return subprocess.run(['systemctl', 'is-active', '--quiet', UNIT]).returncode == 0


def last_lines():
  try:
    with open(RUN / 'log', 'rb') as f:
      f.seek(max(0, os.fstat(f.fileno()).st_size - 16384))
      text = f.read().decode(errors='replace')
  except OSError:
    return []
  text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', text)
  lines = [line.rstrip('\r').rsplit('\r', 1)[-1].rstrip()[:LINE_LENGTH] for line in text.split('\n')]  # a line drawn again and again
  return [line for line in lines if line.strip()][-LINES:]


def status():
  state = read_state()
  now = state.get('state', 'none')
  seconds = state.get('seconds', time.monotonic() - state['started'] if state else 0.)
  if now == 'running' and seconds > STARTING_S and not running():
    now = 'failed'  # it was ended from outside
  return {'state': now, 'seconds': int(seconds), 'parts': state.get('parts', {}), 'lines': last_lines(),
          'rest': guard.status() if guard else None,
          'parallax': {'version': parallax_version(), 'files': parallax_files()}, 'jetlink': {'version': jetlink_version()}}


def start_update():
  if status()['state'] == 'running':
    return
  RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
  for name in ('state.json', 'log'):
    (RUN / name).unlink(missing_ok=True)
  note(state='running', started=time.monotonic())
  subprocess.run(['systemd-run', f'--unit={UNIT}', '--collect', '--quiet', '--property=Nice=10', '--setenv=HOME=/root',
                  f"--setenv=NPILOT_USER={os.environ.get('NPILOT_USER', '')}", '--', '/bin/sh', '-c',
                  'exec /usr/bin/python3 -u "$0" --run >"$1" 2>&1', str(Path(__file__).resolve()), str(RUN / 'log')], check=True, timeout=20)


def driving_phones():
  """the addresses that are connected to the big model"""
  out = subprocess.run(['ss', '-Htn', 'state', 'established', f'( sport = :{JETLINK_PORT} )'], capture_output=True, text=True, timeout=5).stdout
  return {line.split()[-1].rsplit(':', 1)[0].strip('[]').removeprefix('::ffff:') for line in out.splitlines() if line.strip()}


def answer(request, peer):
  do = request.get('do')
  if do not in ('status', 'update', 'reboot', 'rest') or (do == 'rest' and (guard is None or request.get('minutes') not in MINUTES)):
    return {'error': 'unknown'}
  if do != 'status':
    phones = driving_phones()
    if phones and peer not in phones:
      return {**status(), 'error': 'in use'}
    if guard and guard.rest.rested_at is not None and do != 'reboot':
      return {**status(), 'error': 'failed'}  # nothing can be written until it restarts
    if do == 'rest':
      guard.set(request['minutes'])
    elif do == 'update':
      start_update()
    elif status()['state'] == 'running':
      return {**status(), 'error': 'updating'}
    else:
      subprocess.run(['systemctl', '--no-block', 'reboot'], check=True, timeout=10)
  return status()


def serve(sock, address):
  try:
    sock.settimeout(5.)
    data = b''
    while b'\n' not in data and len(data) < 1024:
      part = sock.recv(1024)
      if not part:
        return
      data += part
    request = json.loads(data.split(b'\n', 1)[0])
    if isinstance(request, dict):
      sock.sendall(json.dumps(answer(request, address[0]), ensure_ascii=False).encode() + b'\n')
  except (OSError, ValueError):
    pass  # it went away, or it is not the phone
  except Exception as e:
    print('failed:', repr(e), flush=True)
    sock.sendall(json.dumps({'error': 'failed'}).encode() + b'\n')
  finally:
    sock.close()


def main():
  if '--run' in sys.argv:
    sys.exit(run_update())
  global guard
  guard = RestGuard(REST, running)
  signal.signal(signal.SIGTERM, lambda *_: (guard.close(), os._exit(0)))
  threading.Thread(target=guard.run, daemon=True).start()
  server = socket.create_server(('', PORT))
  print('ready on port', PORT, flush=True)
  while True:
    threading.Thread(target=serve, args=server.accept(), daemon=True).start()


if __name__ == '__main__':
  main()
