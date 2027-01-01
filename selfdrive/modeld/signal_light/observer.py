#!/usr/bin/env python3
"""signal_lightd: sends the road picture to the Jetson that runs the big model, over the cable only, and publishes the traffic lights that it
found (s20SignalLight). See __init__.py.

One picture at a time, the newest. It runs on the small cores behind everything else, and its pictures go out slower than the cable could take
them, so that the big model's go in between. Without the Jetson nothing is seen; the car drives on by the model and the nav app."""
import os
import socket
import time

import cereal.messaging as messaging
from msgq.visionipc import VisionIpcClient, VisionStreamType
from openpilot.common.params import Params
from openpilot.common.realtime import set_core_affinity
from openpilot.common.swaglog import cloudlog
from openpilot.common.transformations.camera import DEVICE_CAMERAS
from openpilot.selfdrive.modeld.remote_model import AUTO_ADDRESS, parse_address, prefer_wired, wired_route
from openpilot.selfdrive.modeld.signal_light import COLORS, GREEN, NO_LINK, RESTING, WATCHING
from openpilot.selfdrive.modeld.signal_light.cadence import ParkRest, RedWait, fresh, next_delay, stopped_in_drive
from openpilot.selfdrive.modeld.signal_light.cut import Cutter
from openpilot.selfdrive.modeld.signal_light.geometry import Place
from s20.jetson.light.wire import HELLO, NEW, PORT, REQUEST, STOPPED, read, read_answer

INPUT_AGE_S = .15   # an older picture is not worth sending
CUT_S = .1
RETRY_S, RETRY_OLD_S = 5., 60.  # the second one: it has another version
CONNECT_S, ANSWER_S = 2., .5
SO_MAX_PACING_RATE = 47
PACE = 40_000_000   # bytes/s, a third of the cable
TELL_S = .5         # while nothing is seen
TRACKS = 20


def clock_offset():
  """the cameras' clock goes on while the phone sleeps, the messages' does not"""
  return (time.clock_gettime_ns(time.CLOCK_BOOTTIME) - time.clock_gettime_ns(time.CLOCK_MONOTONIC)) / 1e9


class Jetson:
  def __init__(self, params, port=PORT):
    self.params, self.port = params, port
    self.sock = None
    self.retry_at = 0.

  def address(self):
    """the big model's, where the cable goes to it. None: no Jetson is set, or not by cable (Wi-Fi has no room for pictures)"""
    address, wired = parse_address(self.params.get('JetlinkAddress') or ''), wired_route()
    if address is None or wired is None or address[0].lower() not in (AUTO_ADDRESS, wired['gateway']):
      return None
    prefer_wired(wired)
    return wired['gateway']

  def connect(self):
    """-> connected just now"""
    if time.monotonic() < self.retry_at:
      return False
    wait = RETRY_S
    try:
      host = self.address()
      if host is None:
        raise ConnectionError('no Jetson by cable')
      sock = socket.create_connection((host, self.port), CONNECT_S)
      try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, SO_MAX_PACING_RATE, PACE)
        sock.sendall(HELLO)
        if read(sock, len(HELLO)) != HELLO:
          wait = RETRY_OLD_S
          raise ConnectionError('another version there: update the Jetson')
        sock.settimeout(ANSWER_S)
      except BaseException:
        sock.close()
        raise
      self.sock = sock
      cloudlog.event('signalLightOnJetson', host=host)
      return True
    except Exception as e:  # the routes come from a command, too
      cloudlog.warning(f'signal light: {e!r}')
      self.retry_at = time.monotonic() + wait
      return False

  def close(self):
    sock, self.sock = self.sock, None
    if sock is not None:
      sock.close()
    self.retry_at = time.monotonic() + RETRY_S

  def look(self, picture, what, frame_id, seconds):
    """-> CPU seconds there, what was seen"""
    self.sock.sendall(REQUEST.pack(what, frame_id, seconds))
    self.sock.sendall(picture)
    answered, cpu, result = read_answer(self.sock)
    if answered != frame_id:
      raise ConnectionError('an answer to another picture')
    return cpu, result


def fill_light(msg, track, place):
  """state is what may be acted on; shown also has a dim green, which is for the screen only"""
  evidence = track['evidence']
  msg.id = track['id']
  msg.x1, msg.y1, msg.x2, msg.y2 = track['box']
  msg.shown = COLORS.get(track['state'], 0)
  msg.state = COLORS.get(track['base_state'] if 'confirmation' in track else track['state'], 0)
  msg.raw = COLORS.get(evidence['raw'], 0)
  msg.dimGreen = track.get('confirmation') == 'dim_green' and msg.shown == GREEN
  msg.carLamp = place.is_car_lamp(track['box'], msg.raw or msg.shown)
  msg.age = track['age']
  msg.observations = track['observations']
  msg.seenRed = track['seen_red']
  msg.source = evidence['source']
  msg.quality = evidence['quality']
  msg.redScore = evidence.get('red_score', 0.)
  msg.greenScore = evidence.get('green_score', 1.)
  msg.coreDiameter = evidence.get('core_diameter', 0)
  msg.matchScore = evidence.get('match_score', 0.)


class Observer:
  def __init__(self, params, jetson=None, focal=None):
    self.params = params
    self.jetson = jetson or Jetson(params)
    self.focal = focal
    self.sm = messaging.SubMaster(['carState', 'selfdriveState', 'liveCalibration', 'radarState'])
    self.pm = messaging.PubMaster(['s20SignalLight'])
    self.client = VisionIpcClient('camerad', VisionStreamType.VISION_STREAM_ROAD, True)
    self.cutter = None
    self.rest = ParkRest()
    self.told_at = 0.
    self.start_over()

  def start_over(self):
    """nothing seen before counts any more"""
    self.session = time.monotonic_ns()
    self.new = True
    self.wait = RedWait()
    self.last_id = None

  def tell(self, state, frame_id=0, seconds=0., result=None, **more):
    if result is None and time.monotonic() - self.told_at < TELL_S:
      return
    msg = messaging.new_message('s20SignalLight', valid=result is not None)
    light = msg.s20SignalLight
    light.state, light.session, light.frameId, light.timestampEof = state, self.session, frame_id, int(seconds * 1e9)
    if result is not None:
      tracks, place = result['tracks'][:TRACKS], Place.read(self.sm, fresh)
      for out, track in zip(light.init('lights', len(tracks)), tracks, strict=True):
        fill_light(out, track, place)
    for name, value in more.items():
      setattr(light, name, value)
    self.pm.send('s20SignalLight', msg)
    self.told_at = time.monotonic()

  def lost(self, why):
    cloudlog.warning(f'signal light: {why!r}')
    self.jetson.close()
    self.start_over()

  def step(self):
    """one picture, or a wait for one"""
    if not self.client.is_connected() and not self.client.connect(False):
      self.start_over()
      self.tell(NO_LINK)
      time.sleep(.2)
      return
    frame = self.client.recv(timeout_ms=100)
    started = time.monotonic()
    self.sm.update(0)
    if frame is None:
      self.start_over()
      return
    if self.rest.update(self.sm):
      if self.last_id is not None:
        self.start_over()  # out of P nothing from before it is known
        self.told_at = 0.
      self.tell(RESTING)
      return
    if self.jetson.sock is None:
      if not self.jetson.connect():
        self.tell(NO_LINK)
      self.start_over()
      return

    frame_id, seconds = int(self.client.frame_id), self.client.timestamp_eof / 1e9 - clock_offset()
    if frame_id == self.last_id:
      return
    if self.last_id is not None and frame_id < self.last_id:
      self.start_over()
    input_age = started - seconds
    if not 0. <= input_age <= INPUT_AGE_S:
      self.tell(WATCHING)  # only when it goes on; the recognition itself forgets what it has not seen for a while
      return
    size = (frame.width, frame.height)
    if self.cutter is None or self.cutter.size != size:
      self.cutter = Cutter(*size, self.focal or DEVICE_CAMERAS[('pc', 'unknown')].fcam.focal_length)
    picture = self.cutter.cut(frame.data, frame.stride, frame.uv_offset)
    if time.monotonic() - started > CUT_S:  # held up: the camera may have written over it meanwhile
      self.start_over()
      return

    stopped = stopped_in_drive(self.sm)
    try:
      cpu, result = self.jetson.look(picture, NEW * self.new | STOPPED * stopped, frame_id, seconds)
    except (OSError, ValueError) as e:
      self.lost(e)
      return
    self.new, self.last_id = False, frame_id
    now = time.monotonic()
    waiting = self.wait.update(seconds, stopped and now - seconds <= .2, result)
    self.tell(WATCHING, frame_id, seconds, result, inputAge=input_age, resultAge=now - seconds, cpuTime=cpu, stopped=stopped, waiting=waiting)
    time.sleep(next_delay(time.monotonic() - started, cpu, waiting))


def main():
  """as long as the manager wants it (SignalCamera). It does not end by itself: a process that is gone would keep the car from engaging"""
  set_core_affinity([0, 1, 2])  # not the one of pandad
  os.nice(19)
  params, observer = Params(), None
  while True:
    try:
      observer = observer or Observer(params)
      observer.step()
    except Exception:
      cloudlog.exception('signal light')
      if observer is not None:
        observer.jetson.close()
        observer.start_over()
      time.sleep(RETRY_S)


if __name__ == '__main__':
  main()
