#!/usr/bin/env python3
"""The phone's side of Settings > Jetlink > Jetson: asks the service on the Jetson (s20/jetson/jetson_updater.py).

It runs while that screen is open: one line of JSON a second to the screen; "update", "reboot" and "rest 4" (jetson_rest.py) come
from it. The update itself runs on the Jetson and goes on without it."""
import hashlib
import json
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.selfdrive.modeld.remote_model import AUTO_ADDRESS, parse_address, prefer_wired, wired_route

PORT = 5602
JETSON = Path(BASEDIR) / 's20/jetson'
SERVICES = ('jetson_updater.py', 'jetson_rest.py')  # of JETSON, what the Jetson is to have
OLD_NAME = 'parallax'  # what a Jetson that is not updated yet calls its services: another network's files are among them
EVERY_S = 1.0
CONNECT_S, ANSWER_S = 2.0, 8.0


def jetson_address(params):
  """as the big model finds it (RemoteModel.connect). None: no Jetson is set, or no cable"""
  address = parse_address(params.get('JetlinkAddress') or '')
  wired = wired_route()
  if address is None:
    return None
  host = address[0]
  if host.lower() == AUTO_ADDRESS:
    if wired is None:
      return None
    host = wired['gateway']
  if wired is not None and host == wired['gateway']:
    prefer_wired(wired)
  return host


def ask(host, what, port=PORT, **more):
  with socket.create_connection((host, port), CONNECT_S) as sock:
    sock.settimeout(ANSWER_S)
    sock.sendall(json.dumps({'do': what, **more}).encode() + b'\n')
    with sock.makefile('rb') as f:
      return json.loads(f.readline())


def same_files(theirs):
  """the Jetson's services are the phone's, and nothing else is there"""
  return theirs == {name: hashlib.sha256((JETSON / name).read_bytes()).hexdigest()[:16] for name in SERVICES}


def release(text):
  try:
    return [int(n) for n in text.strip().removeprefix('v').split('.')]
  except ValueError:
    return []


class Watch:
  def __init__(self, params=None):
    self.params = params or Params()
    self.wanted = (JETSON / 'jetlink_version').read_text().strip()
    self.same = {}  # the last answer's files, and what came of it

  def look(self, what='status', **more):
    """-> what the screen shows. link: "ok", "off" (no Jetson there), "old" (one without the service), "none" (not set)"""
    try:
      host = jetson_address(self.params)
      if host is None:
        return {'link': 'none'}
      told = ask(host, what, **more)
    except ConnectionRefusedError:
      return {'link': 'old'}
    except (OSError, ValueError, subprocess.SubprocessError):
      return {'link': 'off'}
    if OLD_NAME in told and told['state'] == 'done':
      told.update(state='none', parts={})  # an update from before this one: it is not newer than the phone
    for names in (told, told.get('parts', {})):
      if OLD_NAME in names:
        names['services'] = names.pop(OLD_NAME)
    if 'services' not in told:
      return {'link': 'ok', 'error': told.get('error', 'failed')}
    files = told['services']['files']
    if files != self.same.get('files'):
      self.same = {'files': files, 'same': same_files(files)}
    told['services'] = {'same': self.same['same']}
    have = told['jetlink']['version']
    told['jetlink'].update(wanted=self.wanted, same=bool(release(have)) and release(have) >= release(self.wanted))
    return {'link': 'ok', **told}


def main():
  watch, what, more = Watch(), 'status', {}
  while True:
    started = time.monotonic()
    print(json.dumps({**watch.look(what, **more), 'asked': what}, ensure_ascii=False), flush=True)
    what, more = 'status', {}
    if select.select([sys.stdin], [], [], max(0., EVERY_S - (time.monotonic() - started)))[0]:
      line = sys.stdin.readline()
      if not line:
        return  # the screen is closed
      word, _, number = line.strip().partition(' ')
      if word in ('update', 'reboot'):
        what = word
      elif word == 'rest' and number.isdigit():
        what, more = word, {'minutes': int(number)}


if __name__ == '__main__':
  main()
