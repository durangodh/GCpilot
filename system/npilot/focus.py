#!/usr/bin/env python3
"""Finds the sharpest fixed focus of the phone's main camera (Settings > Device > Main camera focus), parked and looking far away.

A phone without a battery needs the ignition: with the car on, in park and disengaged, the driving processes are put down meanwhile
(IsTakingSnapshot, as system/camerad/snapshot.py) and start again after.

The ROM's camera bridge turns the autofocus off and sets one distance each time it opens the camera: persist.npilot.camera.focus in
diopters, 0 (far) .. 10, 0.5 without it. Here the camera is opened once for each value and its picture measured. The property holds a
value under test only while the camera opens, so a camera that is opened by anything else finds the driver's own value.

  python3 -m openpilot.system.npilot.focus            finds it: "progress 40" lines, then one line of JSON. Changes nothing
  python3 -m openpilot.system.npilot.focus --hold     the same, and IsTakingSnapshot is left to the caller to take away (the settings screen)
  python3 -m openpilot.system.npilot.focus --get      the value now
  python3 -m openpilot.system.npilot.focus --set 0.25
"""
import json
import mmap
import select
import signal
import subprocess
import sys
import time

import numpy as np

import cereal.messaging as messaging
from cereal import car
from openpilot.common.params import Params
from openpilot.system.npilot import camerad
from openpilot.system.npilot.camera40 import rom_supports_camera40
from s20.util import android_argv

PROPERTY = 'persist.npilot.camera.focus'
DEFAULT = 0.5
VALUES = (0., 0.25, 0.5, 0.75, 1., 1.5, 2., 3., 4., 6.)
SETTLE_FRAMES = 20   # the exposure and the lens
FRAMES = 16
OPEN_S = 15.0
FRAME_S = 5.0
DOWN_S = 20.0        # the driving processes
ROWS, COLUMNS = (0.15, 0.6), (0.15, 0.85)  # of the picture: not the bonnet, not the corners
NO_EFFECT = 1.15     # the sharpest against the dullest: less says nothing
BETTER = 1.05        # than the value now, to be worth a change
STEADY = 0.2         # of the sharpest: how far the value now may come out otherwise at the end


class Stopped(Exception):
  pass


def parked():
  """the car is on: in park, standing and not engaged"""
  sm = messaging.SubMaster(['carState', 'selfdriveState'])
  end = time.monotonic() + 3.
  while time.monotonic() < end and not all(sm.seen.values()):
    sm.update(100)
  cs, state = sm['carState'], sm['selfdriveState']
  return all(sm.seen.values()) and cs.canValid and cs.gearShifter == car.CarState.GearShifter.park and abs(cs.vEgo) < 0.1 and \
    not (state.enabled or state.active)


def take_camera(params):
  """nothing else has the camera after it, until IsTakingSnapshot is taken away"""
  if params.get_bool('IsOnroad') and not parked():
    raise Stopped('not parked')
  params.put_bool('IsTakingSnapshot', True)  # no start from here on
  if params.get_bool('IsOnroad'):
    params.put_bool('OnroadCycleRequested', True)
    end = time.monotonic() + DOWN_S
    while params.get_bool('IsOnroad'):
      if time.monotonic() > end:
        raise ConnectionError('the driving processes do not stop')
      time.sleep(0.2)
    time.sleep(2.)  # the last of them let the camera go


def read_property():
  return subprocess.run(android_argv('/system/bin/getprop', PROPERTY), capture_output=True, text=True, timeout=10, check=True).stdout.strip()


def write_property(value):
  subprocess.run(android_argv('/system/bin/setprop', PROPERTY, value), timeout=10, check=True)


def focus_of(text):
  """as the bridge reads it"""
  try:
    value = float(text)
  except ValueError:
    return DEFAULT
  return value if 0. <= value <= 10. else DEFAULT


def open_camera():
  """-> the bridges to close, the main camera's first"""
  end = time.monotonic() + OPEN_S
  while time.monotonic() < end:
    if rom_supports_camera40():
      from openpilot.system.npilot.camerad40 import connect_dual
      bridges = connect_dual()
    else:
      road = camerad.connect(camerad.SOCKET, wait=False)
      bridges = None if road is None else (road,)
    if bridges is not None:
      return bridges
    time.sleep(0.5)
  raise ConnectionError('the camera does not open')


def pictures(road, *others):
  """the mean of every other picture and of those between, of the part that is measured"""
  rows = slice(*(int(road.height * r) for r in ROWS))
  columns = slice(*(int(road.width * c) for c in COLUMNS))
  road.sock.settimeout(FRAME_S)
  sums = np.zeros((2, rows.stop - rows.start, columns.stop - columns.start), np.float32)
  for i in range(SETTLE_FRAMES + FRAMES):
    buf = road.recv_frame()[0]
    if i >= SETTLE_FRAMES:
      with camerad.dmabuf_read(road.fds[buf]), mmap.mmap(road.fds[buf], road.size, mmap.MAP_SHARED, mmap.PROT_READ) as m:
        luma = np.frombuffer(m, np.uint8, road.stride * road.height).reshape(road.height, road.stride)
        sums[i % 2] += luma[rows, columns]
        del luma
    road.sock.sendall(bytes((buf,)))  # back to the camera at once
    for other in others:
      while select.select([other.sock], [], [], 0)[0]:
        other.sock.sendall(bytes((other.recv_frame()[0],)))
  return sums / (FRAMES / 2)


def sharpness(pair):
  """the fine detail that both means have, over the brightness: the noise is another one in each"""
  detail = [4 * p[1:-1, 1:-1] - p[:-2, 1:-1] - p[2:, 1:-1] - p[1:-1, :-2] - p[1:-1, 2:] for p in pair]
  return float(np.sqrt(max(np.mean(detail[0] * detail[1]), 0.)) / max(np.mean(pair), 1.))


def measure(value, own):
  """own: the property's text, back as soon as the camera is open"""
  write_property(f'{value:g}')
  try:
    bridges = open_camera()
  finally:
    write_property(own)
  try:
    return sharpness(pictures(*bridges))
  finally:
    for bridge in bridges:
      bridge.close()


def between(found):
  """the values half way from the sharpest one to its neighbours"""
  values = sorted(found)
  best = values.index(max(found, key=found.get))
  return [(values[best] + values[i]) / 2 for i in (best - 1, best + 1) if 0 <= i < len(values) and abs(values[best] - values[i]) > 0.1]


def judge(found, now, again):
  """found: value -> sharpness, again: of the value now, measured at the end"""
  best = max(found, key=found.get)
  result = {'now': now, 'best': best, 'gain': min(found[best] / max(found[now], 1e-6), 99.), 'found': {f'{k:g}': round(v, 4) for k, v in sorted(found.items())}}
  if abs(again - found[now]) > STEADY * found[best]:
    result['result'] = 'unsteady'
  elif found[best] < NO_EFFECT * min(found.values()):
    result['result'] = 'same'
  elif result['gain'] < BETTER:
    result['result'] = 'good'
  else:
    result['result'] = 'better'
  return result


def find(progress):
  own = read_property()
  now = focus_of(own)
  values = sorted({*VALUES, now})
  steps, done, found = len(values) + 5, 0, {}

  def step(value):
    nonlocal done
    progress(100 * done // steps)
    done += 1
    return measure(value, own)

  for value in values:
    found[value] = step(value)
  for _ in range(2):
    for value in between(found):
      found[value] = step(value)
  return judge(found, now, step(now))


def main():
  if sys.argv[1:2] == ['--get']:
    print(f'{focus_of(read_property()):g}')
    return
  if sys.argv[1:2] == ['--set']:
    value = float(sys.argv[2])
    assert 0. <= value <= 10.
    write_property(f'{value:g}')
    return

  def stop(*_):
    raise Stopped('stopped')
  signal.signal(signal.SIGTERM, stop)  # so that the property is put back
  params = Params()
  try:
    print('progress 0', flush=True)
    take_camera(params)
    result = find(lambda percent: print('progress', percent, flush=True))
  except Stopped as e:
    result = {'result': str(e)}
  except (OSError, subprocess.SubprocessError) as e:
    result = {'result': 'failed', 'error': str(e)}
  finally:
    if '--hold' not in sys.argv:
      params.put_bool('IsTakingSnapshot', False)
  print(json.dumps(result), flush=True)


if __name__ == '__main__':
  main()
