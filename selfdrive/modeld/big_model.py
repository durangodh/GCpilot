"""comma's big driving model on a Jetson on the wired LAN. comma loads it before the drive; here the phone's model drives
meanwhile, and the models change only while not engaged (JetsonSwitch):

  - the phone's own model drives from the start; the Jetson is connected in the background
  - once it is ready and openpilot is not engaged, it takes over; engaging waits until its history is filled
  - when it fails, the phone's model drives at once (a soft disable while engaged) and the Jetson is connected again

The phone warps the camera frames, the Jetson (tools/jetson, third_party/jetlink) runs the model and keeps its state.
big_model.json is the model's pinned contract: comma's big model in openpilot 1.0.1 (Impala). tools/jetson/get_model.py makes it.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from openpilot.common.basedir import BASEDIR
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.modeld.parse_model_outputs import Parser

KEY = 'big'
SPEC_FILE = Path(__file__).with_name('big_model.json')
# 198.18.0.0/15 is reserved for device tests: no home Wi-Fi or phone hotspot uses it
PHONE_IP, JETSON_IP, PREFIX = '198.18.77.1', '198.18.77.2', '198.18.77.0/24'
PORT = 5599
LINK_TIMEOUT = 10.   # comma's wait_for_chestnut
LOAD_TIMEOUT = 60.   # comma's BIG_MODEL_TIMEOUT
RETRY_TIME = 5.      # after a failed connection or a failure while driving
PING_TIME = 2.       # a ready Jetson that waits is checked this often
DISENGAGED_TIME = 1. # not engaged for this long before the Jetson takes over
WARM_FRAMES = 60     # no engaging until it ran this many after it took over; its answer depends on the last 36 images
MAX_FAILURES = 3     # while driving; then the phone's model drives until the next start
# modelV2 counts as dead after 0.5 s. (comma waits 3 s for its GPU.) A lost LAN packet is sent again after 0.2 s
FRAME_TIMEOUT = 0.5
NET_DIR = Path('/sys/class/net')


def jetlink():
  path = str(Path(BASEDIR) / 'third_party' / 'jetlink')
  if path not in sys.path:
    sys.path.append(path)
  from jetlink.client import JetlinkClient
  from jetlink.spec import ModelSpec
  return JetlinkClient, ModelSpec


def read_spec():
  return jetlink()[1].from_dict(json.loads(SPEC_FILE.read_text()))


def lan_interface() -> str | None:
  """the wired LAN adapter (the USB hub's), with or without a cable in it"""
  return min((p.name for p in NET_DIR.glob('eth*')), default=None)


def cable_connected(interface: str) -> bool:
  try:
    return (NET_DIR / interface / 'carrier').read_text().strip() == '1'
  except OSError:  # the interface is down
    return False


def android_ip(*args: str) -> str:
  # Android's root, as system/hardware/s20/hardware.py
  out = subprocess.run(['sudo', '-n', 'chroot', '/proc/1/root', '/system/bin/ip', *args], check=False,
                       capture_output=True, text=True, timeout=5)
  if out.returncode and 'File exists' not in out.stderr:
    raise OSError(f"ip {' '.join(args)}: {out.stderr.strip()}")
  return out.stdout


def setup_link(interface: str) -> None:
  """The phone's address on the LAN to the Jetson. Only the Jetson's network goes over it: no default route, so the
  phone's internet stays as it is; Android looks routes up per network, so a rule puts this one first."""
  android_ip('link', 'set', interface, 'up')
  if PHONE_IP not in android_ip('-4', 'addr', 'show', 'dev', interface):
    android_ip('addr', 'add', f'{PHONE_IP}/24', 'dev', interface)
  android_ip('route', 'replace', PREFIX, 'dev', interface, 'src', PHONE_IP, 'table', 'main')
  if PREFIX not in android_ip('rule', 'show'):
    android_ip('rule', 'add', 'to', PREFIX, 'lookup', 'main', 'pref', '5000')


def wait_for_link(timeout: float = LINK_TIMEOUT) -> bool:
  """False: no LAN adapter, or nothing at the other end of the cable"""
  interface = lan_interface()
  if interface is None:
    return False
  try:
    setup_link(interface)
  except (OSError, subprocess.SubprocessError):
    cloudlog.exception("big model: LAN setup failed")
  end = time.monotonic() + timeout
  while not cable_connected(interface):
    if time.monotonic() > end:
      return False
    time.sleep(.1)
  return True


class BigModel:
  """Same calls as DrivingModel. small: the phone's model, whose warp and camera layout are used."""
  k_navigation = False
  nav_map = False

  def __init__(self, small, timeout: float = LOAD_TIMEOUT, host: str = JETSON_IP, port: int = PORT, spec=None,
               frame_timeout: float = FRAME_TIMEOUT):
    self.key = KEY
    self.small = small
    self.transform_rows = small.transform_rows
    self.frame_timeout = frame_timeout
    self.spec = spec or read_spec()
    self.parser = Parser()
    self.prev_desire = np.zeros(ModelConstants.DESIRE_LEN, dtype=np.float32)
    self.packed = np.zeros(self.spec.packed_nelem, dtype=np.float32)
    self.inputs = {}
    offset = 0
    for name, shape in self.spec.packed_shapes.items():
      size = int(np.prod(shape))
      self.inputs[name] = self.packed[offset:offset + size]
      offset += size
    self.frame = 0
    self.fresh = True
    self.client = self.connect(host, port, time.monotonic() + timeout)

  def connect(self, host, port, end):
    client_class, _ = jetlink()
    # the Jetson may still be starting: keep trying until it answers with the pinned model loaded
    problem = None
    while True:
      client = None
      try:
        client = client_class.open_tcp(host, port, name='modeld')
        client.hello()
        loaded = client.ensure_engine(self.spec.sha256, self.spec.nbytes, build_timeout=max(1., end - time.monotonic()))
        if loaded.to_dict() != self.spec.to_dict():
          raise ValueError('the Jetson serves a different model')
        return client
      except Exception as e:
        if client is not None:
          client.close()
        if time.monotonic() > end - 1:
          raise
        if str(e) != problem:
          problem = str(e)
          cloudlog.warning(f"big model: not ready: {e}")
        time.sleep(1)

  def validate_camera(self, client):
    self.small.validate_camera(client)

  def run(self, frames, transforms, desire, traffic_convention, action_t, vision_buffers=False, night=(0.0, 0.0),
          navigation=None, nav_map=None, prepare_only=False):
    new_img = self.small.warp(frames, transforms, vision_buffers, night, prepare_only)
    if prepare_only:
      return None
    # Model decides when action is completed, so desire input is just a pulse triggered on rising edge
    desire = np.asarray(desire, dtype=np.float32).copy()
    desire[0] = 0
    self.inputs['desire'][:] = np.where(desire - self.prev_desire > .99, desire, 0)
    self.prev_desire[:] = desire
    self.inputs['traffic_convention'][:] = traffic_convention
    self.inputs['action_t'][:] = action_t
    return self.infer(new_img.numpy())

  def infer(self, image):
    self.frame = (self.frame + 1) & 0xFFFFFFFF
    raw = self.client.infer(np.ascontiguousarray(image), self.packed, frame_id=self.frame, reset=self.fresh,
                            deadline=self.frame_timeout)
    self.fresh = False
    prediction = raw.copy()
    # The upstream parser mutates probability slices in place.
    parsed = self.parser.parse_outputs({name: raw[np.newaxis, section] for name, section in self.spec.output_slices.items()})
    parsed['raw_pred'] = prediction
    return parsed

  def reset(self):
    self.small.reset()
    self.prev_desire[:] = 0
    self.packed[:] = 0
    self.fresh = True

  def warmup(self):
    for _ in range(3):
      self.infer(np.zeros(self.spec.warped_shape, dtype=np.uint8))
    self.fresh = True

  def ping(self):
    self.client.ping()

  def close(self):
    self.client.close()


class State:
  """BigModelState, read by selfdrived and the settings"""
  CONNECTING = 'connecting'  # the phone's model drives
  READY = 'ready'            # the phone's model drives, the Jetson waits for a disengagement
  SWITCHING = 'switching'    # selfdrived allows no engaging
  DRIVING = 'driving'        # the Jetson drives
  OFF = 'off'                # failed MAX_FAILURES times


def background_priority():
  """modeld's threads start with its realtime priority on its core; only for the calling thread"""
  try:
    os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    os.sched_setaffinity(0, range(os.cpu_count()))
  except OSError:
    cloudlog.exception("big model: background priority")


class JetsonSwitch:
  """update() gives the model to run, once per frame. Only modeld's thread changes the state."""

  def __init__(self, params, small):
    jetlink()  # import and check now, not while driving
    read_spec()
    self.params = params
    self.small = small
    self.current = small   # the one that drives
    self.model = None      # the connected big model, waiting
    self.lock = threading.Lock()  # held while the background thread uses it
    self.driving = False
    self.failures = 0
    self.disengaged_since = None
    self.warm_frame = 0
    self.state = None
    self.set_state(State.CONNECTING)
    self.connect()

  def set_state(self, state):
    if state != self.state:
      self.state = state
      self.params.put_nonblocking("BigModelState", state)
      cloudlog.warning(f"big model: {state}")

  def connect(self, delay=0.):
    self.thread = threading.Thread(target=self.background, args=(delay,), daemon=True)
    self.thread.start()

  def background(self, delay):
    """connects, then keeps the connection checked until the model is taken over"""
    background_priority()
    time.sleep(delay)
    problem = None
    while self.state != State.OFF:
      model = None
      try:
        if not wait_for_link():
          raise ConnectionError('no LAN link to the Jetson')
        model = BigModel(self.small)
        model.warmup()
        with self.lock:
          self.model = model
        problem = None
        while True:
          time.sleep(PING_TIME)
          with self.lock:
            if self.model is not model:
              return  # taken over
            try:
              model.ping()
            except Exception:
              self.model = None
              raise
      except Exception as e:
        if model is not None:
          model.close()
        if str(e) != problem:
          problem = str(e)
          cloudlog.warning(f"big model: not connected: {e}")
        time.sleep(RETRY_TIME)

  def now(self):
    return time.monotonic()

  def update(self, engaged, entry_blocked):
    """engaged: also True while that is not known. entry_blocked: selfdrived confirms that it allows no engaging, and
    was not engaged after that. Returns the model to run."""
    now = self.now()
    if self.driving:
      if self.current.frame >= self.warm_frame:
        self.set_state(State.DRIVING)
      return self.current

    if engaged:
      self.disengaged_since = None
    elif self.disengaged_since is None:
      self.disengaged_since = now

    if self.state == State.OFF:
      return self.small
    if self.model is None:
      self.set_state(State.CONNECTING)
    elif engaged or now - self.disengaged_since < DISENGAGED_TIME:
      self.set_state(State.READY)
    else:
      self.set_state(State.SWITCHING)
      if entry_blocked and self.lock.acquire(blocking=False):
        try:
          model, self.model = self.model, None
        finally:
          self.lock.release()
        if model is not None:
          self.small.reset()  # it stands by with an empty history
          self.current = model
          self.driving = True
          self.warm_frame = model.frame + WARM_FRAMES
          return model
    return self.small

  def failed(self):
    """The Jetson stopped answering. Returns the phone's model."""
    self.current.close()
    self.current = self.small
    self.driving = False
    self.disengaged_since = None
    self.failures += 1
    if self.failures < MAX_FAILURES:
      self.set_state(State.CONNECTING)
      self.connect(RETRY_TIME)
    else:
      self.set_state(State.OFF)
    return self.small
