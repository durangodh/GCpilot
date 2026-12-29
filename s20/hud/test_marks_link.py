"""s20/hud/marks_link.py with the Jetson's program (s20/jetson/marks_server.py): a road that is known is drawn as the S20's
camera sees it, and what comes back has to be that road"""
import math
import os
import shutil
import subprocess
import sys
import threading
from collections import namedtuple

import numpy as np
import pytest

pytest.importorskip("PIL.Image")
from openpilot.common.transformations.camera import get_view_frame_from_road_frame
from s20.hud import marks_link
from s20.hud.cars_link import Link

JETSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "jetson")
sys.path.insert(0, JETSON)
import marks_server
from road_marks import marks as road_marks
from road_marks.shapes import SHAPES, inside

WIDTH, HEIGHT = 1920, 1440
ANGLES, HIGH, LANE, SPEED = (0., .0012, -.0103), 1.2, 3.3, 11.
S20, FE = 1905., 1428.
Line = namedtuple("Line", "x y")
WHITE = 215.


@pytest.fixture(scope="session")
def lib(tmp_path_factory):
  compiler = shutil.which("g++") or shutil.which("clang++")
  if compiler is None:
    pytest.skip("no compiler")
  out = tmp_path_factory.mktemp("core") / "core.so"
  subprocess.run([compiler, "-std=c++17", "-O3", "-ffast-math", "-fno-finite-math-only", "-fPIC", "-shared",
                  os.path.join(JETSON, "road_marks", "core.cc"), "-o", str(out)], check=True)
  return road_marks.library(out)


class Road:
  """x along it, y to the left of the middle of our lane: a yellow double line to the left, dashes and another lane to the right,
  arrows (left in ours), a diamond, a stop line and a crosswalk"""
  STOP, WALK, ARROW, DIAMOND = 60., 65., 47., 30.

  def __init__(self, focal):
    self.view = get_view_frame_from_road_frame(*ANGLES, HIGH)
    m = np.array([[focal, 0, WIDTH / 2], [0, focal, HEIGHT / 2], [0, 0, 1.]]) @ self.view
    v, u = np.mgrid[0:HEIGHT, 0:WIDTH]
    ground = np.linalg.inv(m[:, [0, 1, 3]]) @ np.stack([u.ravel(), v.ravel(), np.ones(u.size)])
    good = (ground[2] > 0) & (ground[0] > 0) & (ground[0] < 90 * ground[2])
    self.at, self.x, self.y = np.flatnonzero(good), (ground[0, good] / ground[2, good]), (ground[1, good] / ground[2, good])

  def picture(self, way):
    """NV12, all values 0..255"""
    x, y = self.x + way, self.y
    light, hue = 88 + 5 * np.sin(x * 9.1) * np.sin(y * 7.3), np.zeros(len(x))
    white = np.zeros(len(x), bool)
    white |= (np.abs(y + LANE / 2) < .075) & (x % 8 < 3) & (x < 40) | (np.abs(y + LANE / 2) < .075) & (x >= 40) & (x < self.STOP)
    white |= (np.abs(y + 1.5 * LANE) < .075) & (x < self.STOP)
    across = (y < LANE / 2 - .3) & (y > -1.5 * LANE + .2)
    white |= (np.abs(x - self.STOP) < .22) & across
    white |= (np.abs(x - self.WALK) < 2) & ((y + 20) % 1. < .5) & across
    for name, at, lane in (("left", self.ARROW, 0.), ("straight", self.ARROW, -LANE), ("diamond", self.DIAMOND, 0.), ("diamond", self.DIAMOND, -LANE)):
      near = np.flatnonzero((np.abs(x - at) < 3) & (np.abs(y - lane) < 1.2))
      for ring in SHAPES[name]:
        white[near[inside(ring, x[near] - at, y[near] - lane)]] = True
    light[white] = WHITE
    yellow = (np.abs(np.abs(y - LANE / 2) - .15) < .075) & (x < self.STOP)
    light[yellow], hue[yellow] = 170, 1
    full, tint = np.full(WIDTH * HEIGHT, 150.), np.zeros(WIDTH * HEIGHT)
    full[self.at], tint[self.at] = light, hue
    tint = tint.reshape(HEIGHT // 2, 2, WIDTH // 2, 2).mean((1, 3))
    uv = np.stack([128 - 45 * tint, 128 + 20 * tint], -1)
    return np.concatenate([full, uv.ravel()]).astype(np.uint8).tobytes()


class Model:
  def __init__(self):
    x = [192. * (n / 32) ** 2 for n in range(33)]
    self.laneLines = [Line(x, [y] * 33) for y in (-1.5 * LANE, -LANE / 2, LANE / 2, 1.5 * LANE)]
    self.roadEdges = [Line(x, [y] * 33) for y in (-LANE / 2 - 7., 1.5 * LANE + .5)]
    self.laneLineProbs, self.roadEdgeStds = [.3, .95, .95, .9], [.3, .3]
    self.position = Line(x, [0.] * 33)


def serving(lib):
  port, there = [], threading.Event()
  threading.Thread(target=marks_server.serve, args=(lib, 0, "127.0.0.1", lambda p: (port.append(p), there.set())), daemon=True).start()
  assert there.wait(5)
  return port[0]


def drive(lib, focal, until=52., speed=SPEED, begin=300000.):
  """what is told on the way there: [(where the car was, marks)]"""
  road, link, model, said = Road(focal), Link("127.0.0.1", serving(lib)), Model(), []
  link.sock.settimeout(20)
  now = [0.]
  sent = marks_link.Road(link, lambda: (begin + now[0], road.picture(speed * now[0])), lambda answer, *_: said.append(answer), clock=lambda: now[0])
  top, bottom = marks_link.rows_of(road.view, focal, HEIGHT)

  def picture_of(seen):
    jpegs = marks_link.road_part(seen[1], WIDTH, HEIGHT, WIDTH, WIDTH * HEIGHT, top, bottom)
    picture_of.size = sum(map(len, jpegs))
    return {"size": [WIDTH, HEIGHT], "top": top, "focal": focal, "view": road.view.tolist(), "full": True}, jpegs

  def told():
    return {"model": marks_link.lanes(model), "way": [model.position.x, model.position.y]}
  import select
  while speed * now[0] < until:
    sent.turn(begin + now[0], speed, 0., told, picture_of)
    if sent.asked is not None:  # as if it took no time
      assert select.select([link.sock], [], [], 20)[0]
      sent.listen()
    now[0] += .05
  link.close()
  assert 50_000 < picture_of.size < 400_000
  return [((one["t"] - begin) * speed, one["marks"]) for one in said]


def middle(mark):
  p = np.array(mark["p"], float).reshape(-1, 2) / 100
  return (p.min(0) + p.max(0)) / 2


@pytest.mark.parametrize("focal", [S20, FE])
def test_what_is_on_the_road_is_told_where_it_is(lib, focal):
  seen = {}
  for way, marks in drive(lib, focal):
    for one in marks:
      if one["a"] > .6:
        x, y = middle(one)
        seen.setdefault(one["k"], []).append((x + way, y, x))
  assert set(seen) == {"w", "s", "a", "d"}
  for kind, where in (("s", Road.STOP), ("w", Road.WALK), ("a", Road.ARROW), ("d", Road.DIAMOND)):
    off = np.array([x for x, _, _ in seen[kind]]) - where
    if kind == "d":  # drawn in four pieces
      off = off[np.argsort(off)].reshape(4, -1).mean(0) if len(off) % 4 == 0 else np.array([off.mean()])
    assert abs(np.median(off)) < .6, (kind, np.median(off))
    assert np.percentile(np.abs(off), 90) < 1.2, kind
    assert max(ahead for _, _, ahead in seen[kind]) > 14, kind  # and early enough
  sides = {round(y / LANE) for _, y, _ in seen["a"]}
  assert sides == {0, -1}  # one in each lane


def test_the_packet_moves_them_on():
  told = {"t": 10., "speed": 10., "turn": 0., "marks": [{"i": 7, "k": "s", "c": "w", "a": 1., "p": [2000, 150, 2000, -150, 2040, -150, 2040, 150]}]}
  one, = marks_link.packet_marks(told, now=10.5)
  assert one["p"] == [1500, 150, 1500, -150, 1540, -150, 1540, 150] and one["i"] == 7
  told["turn"] = .2  # to the left: what is ahead goes to the right
  one, = marks_link.packet_marks(told, now=10.5)
  assert abs(one["p"][0] - 1500) < 25 and one["p"][1] < 10
  assert abs(math.hypot(one["p"][0] - one["p"][2], one["p"][1] - one["p"][3]) - 300) < 2
  assert marks_link.packet_marks(told, now=11.5) == [] and marks_link.packet_marks(None) == [] and marks_link.packet_marks({"t": 10.}, now=10.1) == []


def test_rubbish_does_not_end_the_server(lib):
  import json
  import struct
  link = Link("127.0.0.1", serving(lib))
  link.sock.settimeout(5)
  for told in (b"{}", b"nothing", json.dumps({"t": 1., "ego": [[1., float("nan"), 0.]]}).encode()):
    link.send(b"MOVE", struct.pack(">I", len(told)) + told)
    assert link.sock.recv(4) == b"ERR1"
    n, = struct.unpack(">I", link.sock.recv(4))
    assert len(link.sock.recv(n)) == n
  link.send(b"MOVE", struct.pack(">I", 21) + b'{"t": 5.0, "ego": []}')
  assert link.sock.recv(4) == b"MARK"
  link.close()
