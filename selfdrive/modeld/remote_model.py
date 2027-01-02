"""Driving model inference on a jetlink server (a Mac, Jetson or PC) over TCP.

The warp, the image filter, the parser and everything after them stay on the device. The device's own model keeps
running next to the remote one, so its temporal state is always current and it takes over within the frame when an
answer is missing.
"""
import json
import math
import os
import re
import socket
import subprocess
import threading
import time
from collections import deque
from functools import cache
from pathlib import Path

import numpy as np

from jetlink.client import EngineMissing, JetlinkClient
from jetlink.protocol import NotFinite
from jetlink.transport.priority import background_thread
from jetlink.transport.tcp import DEFAULT_PORT, TcpTransport
from openpilot.common.swaglog import cloudlog

FRAME_DEADLINE = 0.046  # from the start of the frame; a later answer is not waited for
SEND_TIMEOUT = 0.02
SETTLING_FRAMES = 3  # the first frames after a history reset are slow on some servers
PROVING_FRAMES = 20  # answered in time in a row, while nothing is in control, before the remote model drives
PROVING_LIMIT = 200
HOLDS_IN_A_ROW = 5
HOLD_WINDOW = 10.0
HOLDS_IN_WINDOW = 20
RETRY_DELAY = 5.0
RETRY_DELAY_MAX = 60.0
FIRST_RETRY_DELAY = 1.0  # until the first connection, for a server that starts with the car, and no longer than this:
FIRST_RETRY_SECONDS = 120.0
STABLE_SECONDS = 60.0
CONNECT_TIMEOUT = 3.0
# loading a model can take minutes without a word from the server, so the kernel tells when it is gone
KEEPALIVE = {socket.TCP_KEEPIDLE: 3, socket.TCP_KEEPINTVL: 1, socket.TCP_KEEPCNT: 4}
STATE_PAUSE = 60.0  # after a connection that broke at the first question for the sensors; four times as long after each more
# the Springbok model that s20/jetson/parallax_model.py makes on the Jetson, its size (without which the server does not make it ready) and
# its name on the screen
SPRINGBOK_SHA, SPRINGBOK_BYTES = '74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9', 766236295
SPRINGBOK_NAME = 'Springbok'
SHA256 = re.compile(r'[0-9a-f]{64}')
LOCAL_ONLY_OUTPUTS = {'hidden_state', 'pad'}
AUTO_ADDRESS = 'auto'
IPHONE_ADDRESS = ('127.0.0.1', 5598)  # system/npilot/iphone_link.cc, while an iPhone is on a USB cable
WIRED_INTERFACE = re.compile(r'(eth|usb)\d+')
WIRED_RULE_PRIORITY = '9000'  # ahead of Android's own rules
STATE_PERIOD = 0.5  # the server's sensors ride on two answers a second; asked less often than once a second it sends none
STATE_FILE = '/dev/shm/jetlink_state.json'  # temp_c, power_w, gpu_load_pct and the model's name for the driving screen (glb_hud.cc); fresh by its time
LOAD_SAMPLES = 10  # the GPU's load is a moment's, in or between two frames of the model: the screen gets the mean of 5 s


class UnsupportedModel(Exception):
  pass


class IphoneTransport(TcpTransport):
  def link_info(self) -> dict:
    return {'kind': 'cable'}


def parse_address(address: str) -> tuple[str, int] | None:
  host, _, port = address.strip().partition(':')
  if not host or (port and not port.isdigit()):
    return None
  return host, int(port) if port else DEFAULT_PORT


def short_name(name) -> str:
  """'Impala Model v1.3 (December 17, 2026)' and '#39613 Impala model' as the screen has room for: 'Impala v1.3', 'Impala'"""
  name = re.sub(r'\(.*?\)|#\d+|\bmodel\b', ' ', name if isinstance(name, str) else '', flags=re.IGNORECASE)
  return ' '.join(name.split())[:24].strip()


@cache
def known_names() -> dict:
  """digest -> name of the models in Jetlink's public index (github.com/zoompilot/jetlink-model-index, 2027-01-01): the server lists
  the ones it has made ready by their digest only"""
  try:
    return json.loads(Path(__file__).with_name('jetlink_names.json').read_text())
  except (OSError, ValueError):
    return {}


def real_name(sha256, name) -> str:
  """'' for one that only says the digest: the server's, or "Model 1c0b59d6" that was chosen in the settings before its name was known"""
  return name if isinstance(name, str) and sha256[:8] not in name else ''


class ModelChoice:
  """The model chosen on the phone (JetlinkPick, settings > Jetlink) and the ones the server has (JetlinkModels, for that list).
  The server settles between it and its own page's choice: the later one drives, and one made there since ends the phone's."""
  def __init__(self, params):
    self.params = params

  def read(self, key) -> dict:
    try:
      value = json.loads(self.params.get(key) or '{}')
    except (TypeError, ValueError):
      return {}
    return value if isinstance(value, dict) else {}

  def pick(self) -> dict | None:
    """as the hello carries it"""
    value = self.read('JetlinkPick')
    sha256, at = value.get('sha256'), value.get('at')
    if not (isinstance(sha256, str) and SHA256.fullmatch(sha256) and isinstance(at, (int, float))):
      return None
    made = {'sha256': sha256, 'name': real_name(sha256, value.get('name')) or known_names().get(sha256) or '', 'at': at, 'age_s': max(0.0, time.time() - at)}
    if sha256 == SPRINGBOK_SHA:
      made['nbytes'] = SPRINGBOK_BYTES  # the only one offered here before the server has made it ready
    return made

  def settle(self, hello: dict) -> tuple[str | None, int, str]:
    """the model that is to drive: its sha256, size (0 not known) and name"""
    mine, theirs = self.pick(), hello.get('pick') or {}
    if theirs.get('sha256') and mine is not None and mine['sha256'] != theirs['sha256']:
      self.params.remove('JetlinkPick')
      mine = None
    pick = theirs if theirs.get('sha256') else mine or {}
    sha256 = pick.get('sha256') or hello.get('loaded')
    name = ''
    if sha256 == SPRINGBOK_SHA:
      name = SPRINGBOK_NAME
    elif sha256:
      before = self.read('JetlinkModels').get('names')
      name = real_name(sha256, pick.get('name')) or real_name(sha256, before.get(sha256) if isinstance(before, dict) else '') or \
        known_names().get(sha256) or ''
    self.remember(hello, sha256, name)
    return sha256, pick.get('nbytes') or (SPRINGBOK_BYTES if sha256 == SPRINGBOK_SHA else 0), name

  def remember(self, hello, sha256, name) -> None:
    old = self.read('JetlinkModels')
    names = {k: v for k, v in (old.get('names') or {}).items() if real_name(k, v)} if isinstance(old.get('names'), dict) else {}
    if sha256 and name:
      names[sha256] = name
    ready = [s for s in hello.get('cached_models') or [] if isinstance(s, str) and SHA256.fullmatch(s)]
    names = {**{s: known_names()[s] for s in ready if s in known_names()}, **names}
    new = {'ready': ready, 'names': {k: names[k] for k in names if k in ready or k == sha256}, 'now': sha256}
    if new != old:
      self.params.put('JetlinkModels', json.dumps(new))


def wired_route() -> dict | None:
  # Android keeps each network's default route in a table of its own
  routes = json.loads(subprocess.check_output(['ip', '-4', '-j', 'route', 'show', 'default', 'table', 'all'], timeout=2) or '[]')
  return next((r for r in routes if 'gateway' in r and WIRED_INTERFACE.fullmatch(r.get('dev', ''))), None)


def prefer_wired(route: dict) -> None:
  # Android sends everything through the network with internet access, so the wired peer needs a rule of its own
  if 'table' not in route:
    return
  rule = ['to', route['gateway'], 'lookup', route['table']]
  current = subprocess.check_output(['ip', '-4', 'rule', 'show', 'priority', WIRED_RULE_PRIORITY], text=True, timeout=2).splitlines()
  if len(current) == 1 and current[0].split()[-4:] == rule:
    return
  commands = [['del', 'priority', WIRED_RULE_PRIORITY]] * len(current) + [['add', *rule, 'priority', WIRED_RULE_PRIORITY]]
  for command in commands:
    subprocess.run(['sudo', '-n', 'ip', '-4', 'rule', *command], stdin=subprocess.DEVNULL, capture_output=True, timeout=2)


def check_spec(spec, input_shapes: dict, output_slices: dict) -> None:
  if tuple(spec.warped_shape) != tuple(input_shapes['new_img'][0]):
    raise UnsupportedModel(f'the remote model takes images shaped {spec.warped_shape}')
  if spec.extra_input_names:
    raise UnsupportedModel(f'the remote model takes inputs this device does not have: {spec.extra_input_names}')
  for name, shape in spec.packed_shapes.items():
    if math.prod(shape) != math.prod(input_shapes[name][0]):
      raise UnsupportedModel(f'the remote model takes {name} shaped {shape}')
  for name in output_slices.keys() - LOCAL_ONLY_OUTPUTS:
    if name not in spec.output_slices:
      raise UnsupportedModel(f'the remote model has no {name} output')
    size = len(range(*spec.output_slices[name].indices(spec.output_nelem)))
    if size != output_slices[name].stop - output_slices[name].start:
      raise UnsupportedModel(f'the remote model has {size} {name} outputs')


class RemoteModel:
  def __init__(self, address: str, input_shapes: dict, output_slices: dict, report=None, params=None):
    self.host, self.port = parse_address(address) or (None, None)
    self.input_shapes, self.output_slices = input_shapes, output_slices
    self.report = report or (lambda status: None)
    self.choice = ModelChoice(params) if params is not None else None
    self.active = False
    self.model_name = ''
    self.server: str | None = None  # the connected server's address
    self.history_valid = False
    # set by the link thread while it is None, taken away by the frame thread only
    self.link: tuple | None = None
    self.retry_at = 0.0
    self.connect_soon_until = time.monotonic() + FIRST_RETRY_SECONDS
    self.failures = 0
    self.active_since = 0.0
    self.status = ''
    self.reported = None
    self.sent: tuple | None = None
    self.frame_id = 0
    self.state_asked_at = 0.0
    self.state_breaks = 0  # connections that broke at the first question for the sensors: a server could be unable to take it
    self.state_from = 0.0  # not asked before
    self.asked = False
    self.loads: deque[float] = deque(maxlen=LOAD_SAMPLES)
    self.reset_counters()
    self.wake = threading.Event()
    if self.host is None:
      cloudlog.error(f"remote model: invalid address {address!r}")
      self.report('invalid address')
      return
    threading.Thread(target=self.link_loop, daemon=True).start()

  def reset_counters(self) -> None:
    self.frames = self.in_time = self.holds_in_a_row = 0
    self.holds: deque[float] = deque()

  # link thread

  def link_loop(self) -> None:
    background_thread()
    shown = None
    while True:
      if self.link is None and time.monotonic() >= self.retry_at:
        try:
          self.link = self.connect()
          self.connect_soon_until = 0.0
        except Exception as e:
          self.status = 'no model on the server' if isinstance(e, EngineMissing) else \
                        'unsupported model' if isinstance(e, UnsupportedModel) else 'not connected'
          now = time.monotonic()
          self.retry_at = now + (FIRST_RETRY_DELAY if now < self.connect_soon_until else RETRY_DELAY)
          cloudlog.warning(f"remote model: {self.host}:{self.port}: {e}")
      status = ('running' if self.active else 'ready') if self.link is not None else self.status
      self.tell(status)
      shown = self.show_state(shown)
      self.wake.wait(STATE_PERIOD)
      self.wake.clear()

  def show_state(self, shown: dict | None) -> dict | None:
    """The model's name and the server's newest sensor values to the screen's file, written by this thread, never by the frame's."""
    link = self.link
    state = link[0].last_state if link is not None else None
    if link is None:
      self.loads.clear()
    if link is not None and (state is None or state is not shown):
      values = {k: state[k] for k in ('temp_c', 'power_w', 'gpu_load_pct') if isinstance(state.get(k), (int, float))} if state is not None else {}
      if 'gpu_load_pct' in values:
        self.loads.append(values['gpu_load_pct'])
        values['gpu_load_pct'] = sum(self.loads) / len(self.loads)
      values['name'] = self.model_name
      try:
        with open(STATE_FILE + '.tmp', 'w') as f:
          json.dump(values, f)
        os.replace(STATE_FILE + '.tmp', STATE_FILE)
      except OSError:
        pass
    return state

  def connect(self) -> tuple:
    if self.host.lower() == AUTO_ADDRESS:
      try:
        return self.open(*IPHONE_ADDRESS, transport=IphoneTransport)
      except EngineMissing:
        raise
      except OSError:
        pass
    host, wired = self.host, wired_route()
    if host.lower() == AUTO_ADDRESS:
      if wired is None:
        raise ConnectionError('no wired network with a gateway')
      host = wired['gateway']
    if wired is not None and host == wired['gateway']:
      prefer_wired(wired)
    return self.open(host, self.port)

  def open(self, host: str, port: int, transport=TcpTransport) -> tuple:
    client = JetlinkClient(transport.connect(host, port, timeout=CONNECT_TIMEOUT), name='modeld')
    try:
      for option, value in KEEPALIVE.items():
        client.t.sock.setsockopt(socket.IPPROTO_TCP, option, value)
      hello = client.hello(pick=self.choice.pick() if self.choice is not None else None)
      # the model chosen last, on the server or here, or without a choice the one it has loaded
      pick = hello.get('pick') or {}
      sha256, nbytes, name = (pick['sha256'], pick.get('nbytes') or 0, pick.get('name')) if pick.get('sha256') else (hello.get('loaded'), 0, '')
      if self.choice is not None:
        sha256, nbytes, name = self.choice.settle(hello)
      if not sha256:
        raise EngineMissing('no model is selected or loaded on the server')
      # one the server has not made ready yet takes it some minutes; the phone's own model drives
      spec = client.ensure_engine(sha256, nbytes, progress=lambda stage, *_: self.preparing(stage))
      check_spec(spec, self.input_shapes, self.output_slices)
      self.model_name = short_name(name)
      self.server = host if transport is TcpTransport else None
    except BaseException:
      client.close()
      raise
    cloudlog.event("remoteModelConnected", host=host, device=hello.get('device'), sha256=sha256, checkpoint=spec.checkpoint)
    return client, spec, np.zeros(spec.packed_nelem, dtype=np.float32)

  def preparing(self, stage: str) -> None:
    if stage in ('patch', 'parse', 'build'):
      self.tell('preparing')

  def tell(self, status: str) -> None:
    if status != self.reported:
      self.report(status)
      self.reported = status

  # frame thread

  def reset(self) -> None:
    """Start the history over; the remote model proves itself again before it drives."""
    if self.active:
      cloudlog.event("remoteModelReset", frame_id=self.frame_id)
      self.active = False
      self.wake.set()
    self.history_valid = False
    self.reset_counters()

  def wants_frame(self, in_control: bool) -> bool:
    if self.link is None:
      return False
    if self.active or not in_control:
      return True
    # connected but not proven when control started: idle until it ends
    self.reset()
    return False

  def send(self, image: np.ndarray, inputs: dict, started: float) -> None:
    client, spec, packed = self.link
    for name, (section, _) in spec.packed_layout.items():
      packed[section] = inputs[name].reshape(-1)
    self.frame_id += 1
    self.sent = None
    now = time.monotonic()
    # not while it proves itself: what breaks then is not the question's doing
    self.asked = self.active and now >= self.state_from and now - self.state_asked_at >= STATE_PERIOD
    if self.asked:
      self.state_asked_at = now
    try:
      client.drain()
      seq = client.infer_begin(image, packed, self.frame_id, reset=not self.history_valid, want_state=self.asked,
                               deadline=SEND_TIMEOUT)
    except Exception as e:
      self.drop(f'send failed: {e!r}')
      return
    self.history_valid = True
    self.sent = (seq, started)

  def receive(self) -> tuple[np.ndarray, dict] | None:
    """The output to drive on and its slices, or None when the device's own output is to be used."""
    if self.sent is None:
      return None
    seq, started = self.sent
    self.sent = None
    client, spec, _ = self.link
    try:
      output = client.infer_end(seq, hold=max(0.0, FRAME_DEADLINE - (time.perf_counter() - started)))
      # a late answer read since then is not checked yet either
      newest = client.last_output if output is None else output
      if newest is not None and not np.isfinite(newest).all():
        raise NotFinite('non-finite output')
    except Exception as e:
      self.drop(repr(e))
      return None

    self.frames += 1
    if output is None:
      if not self.note_hold():
        return None
      output = client.last_output
    else:
      self.in_time += 1
      self.holds_in_a_row = 0
    if self.active:
      return output, spec.output_slices
    if self.in_time >= PROVING_FRAMES:
      self.active = True
      self.active_since = time.monotonic()
      self.wake.set()
      cloudlog.event("remoteModelActive", frame_id=self.frame_id)
    elif self.frames >= PROVING_LIMIT:
      self.drop(f'not {PROVING_FRAMES} answers in time in a row within {PROVING_LIMIT} frames')
    return None

  def note_hold(self) -> bool:
    """Count a late answer; whether the previous output may stand in for it."""
    if not self.active:
      if self.frames > SETTLING_FRAMES:
        self.in_time = 0
      return False
    now = time.monotonic()
    self.holds_in_a_row += 1
    self.holds.append(now)
    while now - self.holds[0] > HOLD_WINDOW:
      self.holds.popleft()
    if self.holds_in_a_row >= HOLDS_IN_A_ROW or len(self.holds) > HOLDS_IN_WINDOW:
      self.drop(f'{self.holds_in_a_row} late answers in a row, {len(self.holds)} in {HOLD_WINDOW:.0f} s')
      return False
    return True

  def drop(self, reason: str) -> None:
    client = self.link[0]
    was_active, now = self.active, time.monotonic()
    if self.asked and client.last_state is None:
      self.state_breaks += 1
      self.state_from = now + STATE_PAUSE * 4 ** (self.state_breaks - 1)
    stable = was_active and now - self.active_since > STABLE_SECONDS
    self.failures = 1 if stable else self.failures + 1
    self.retry_at = now + min(RETRY_DELAY * 2 ** (self.failures - 1), RETRY_DELAY_MAX)
    self.active = self.history_valid = False
    self.sent = None
    self.reset_counters()
    self.status = 'reconnecting'
    client.close()
    self.link = None
    self.wake.set()
    cloudlog.event("remoteModelDropped", error=was_active, reason=reason, frame_id=self.frame_id)
