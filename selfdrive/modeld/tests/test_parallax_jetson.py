"""Parallax worked out by the Jetson's service (s20/jetson/parallax_server.py): the same as on the phone, and never in the way"""
import re
import socket
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from openpilot.selfdrive.modeld.parallax import WIDTH, jetson
from openpilot.selfdrive.modeld.parallax.jetson import LATE, LATE_LIMIT, JetsonParallax
from openpilot.selfdrive.modeld.parallax.network import Forecast, Frame, ParallaxDrive
from openpilot.selfdrive.modeld.parallax.wire import HELLO, pack_answer, read, read_request
from s20.jetson.parallax_server import serve

ROOT = Path(__file__).parents[3]
rng = np.random.default_rng(5)


def frame(frame_id, row=True):
  views = [rng.integers(0, 255, shape, np.uint8) if frame_id % 7 else None for shape in ((2, 80, 80), (80, 304))]
  return Frame(rng.normal(0., .5, WIDTH).astype(np.float32) if row is True else row, frame_id, 10 ** 9 + frame_id * 50_000_000, 10., .001,
               left_blinker=frame_id % 40 < 9, right_blindspot=True, strips=views[0], wide=views[1])


def listen(serve):
  server = socket.create_server(('127.0.0.1', 0))

  def run():
    while True:
      threading.Thread(target=serve, args=server.accept(), daemon=True).start()
  threading.Thread(target=run, daemon=True).start()
  return server.getsockname()[1]


def connected(port):
  px = JetsonParallax(port)
  px.host = '127.0.0.1'
  assert px.ask(frame(0), None) is None  # it does not wait for the connection
  end = time.monotonic() + 5.
  while px.sock is None and time.monotonic() < end:
    time.sleep(.01)
  return px


def answering(answer):
  """a server that answers with answer(frame) seconds later, None: not at all"""
  def run(sock, address):
    read(sock, len(HELLO))
    sock.sendall(HELLO)
    row = None
    try:
      while True:
        f, _ = read_request(sock, row)
        row = f.row
        wait = answer(f)
        if wait is not None:
          time.sleep(wait)
          sock.sendall(pack_answer(f.frame_id, Forecast(-1., .01, False), 0.))
    except OSError:
      pass
  return listen(run)


def test_the_same_as_on_the_phone(monkeypatch):
  monkeypatch.setattr(jetson, 'ANSWER_S', 2.)
  px, own, last = connected(listen(serve)), ParallaxDrive(), None
  own.load()
  sound = rng.normal(-5., 2., (16, 128)).astype(np.float32), rng.random(16) > .2
  there = 0
  for i in range(1, 90):
    f = frame(i, last if i % 20 == 5 else None if i == 50 else True)
    last = f.row
    a, b = px.ask(f, sound if i > 30 else None), own.update(f, sound if i > 30 else None)
    assert a == b
    there += a is not None
  assert there > 20


def test_one_late_answer_is_let_go():
  px = connected(answering(lambda f: .045 if f.frame_id == 5 else 0.))
  answers = []
  for i in range(1, 9):
    answers.append(px.ask(frame(i), None))
    time.sleep(.02)
  assert answers[4] is LATE and answers[:4] + answers[5:] == [Forecast(-1., .01, False)] * 7


def test_a_silent_service_is_left_soon():
  px = connected(answering(lambda f: None if f.frame_id > 3 else 0.))
  started = time.monotonic()
  answers = [px.ask(frame(i), None) for i in range(1, 12)]
  assert answers[3:2 + LATE_LIMIT] == [LATE] * (LATE_LIMIT - 1) and answers[2 + LATE_LIMIT:] == [None] * (9 - LATE_LIMIT)
  assert time.monotonic() - started < .5 and px.sock is None and px.retry_at > time.monotonic()


def test_no_service_or_another_version():
  def other(sock, address):
    read(sock, len(HELLO))
    sock.sendall(HELLO[:4] + b'\xff\0\0\0')
  px = JetsonParallax(listen(other))
  assert px.ask(frame(0), None) is None  # no server known
  px.host = '127.0.0.1'
  px.ask(frame(1), None)
  end = time.monotonic() + 5.
  while not px.retry_at and time.monotonic() < end:
    time.sleep(.01)
  assert px.sock is None and px.retry_at > time.monotonic() + 30.


def test_nothing_is_sent_while_the_phone_drives():
  seen = []
  px = connected(answering(lambda f: seen.append(f.row is None) or 0.))
  for i in range(1, 9):
    px.ask(frame(i, None if i > 4 else True), None)
  assert seen == [False] * 4 + [True]


def test_the_installer_has_every_file():
  text = (ROOT / 's20/jetson/install_parallax.sh').read_text()
  files = re.search(r'^FILES="(.*?)"', text, re.S | re.M).group(1).split()
  folder = ROOT / 'selfdrive/modeld/parallax'
  left_out = {'drive.py', 'jetson.py'}
  assert set(files) == {str(p.relative_to(folder)) for p in folder.rglob('*.*') if p.suffix in ('.py', '.npz', '.json')} - left_out
  light = re.search(r'^LIGHT_FILES="(.*?)"', text, re.M).group(1).split()
  assert set(light) == {p.name for p in (ROOT / 's20/jetson/light').glob('*.*') if p.suffix != '.rs'}


@pytest.mark.parametrize('name', ['network.py', 'wire.py'])
def test_the_jetson_needs_nothing_else(name):
  text = (ROOT / 'selfdrive/modeld/parallax' / name).read_text()
  assert all('modeld.parallax' in line for line in text.splitlines() if re.match(r'\s*(from|import) (openpilot|cereal|opendbc)', line))
