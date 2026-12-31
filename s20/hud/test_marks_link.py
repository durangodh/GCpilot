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


class Exit(Road):
  """a yellow line with hatched ground beyond it to the left from 30 to 60 m, dashes to the right and one more lane there; a green band in our
  lane, and a pink one in the other, that leads away to the right. shade: as dark as beside houses, lit by the blue sky alone"""
  HATCH, LEAN = (30., 60.), -.04
  GREEN, PINK = (100, 128, 112), (118, 123, 144)

  def __init__(self, focal, shade=False):
    super().__init__(focal)
    self.shade = shade

  def picture(self, way):
    x, y = self.x + way, self.y
    color = np.stack([88 + 5 * np.sin(x * 9.1) * np.sin(y * 7.3), np.full(len(x), 128.), np.full(len(x), 128.)], 1)
    color[(np.abs(y) < .27)] = self.GREEN
    color[(np.abs(y + LANE - self.LEAN * (self.x - 17.)) < .27)] = self.PINK
    color[(np.abs(y + LANE / 2) < .075) & (x % 8 < 3) | (np.abs(y + 1.5 * LANE) < .075)] = WHITE, 128, 128
    d = y - LANE / 2
    a, b = self.HATCH
    stripes = (np.abs((x + d) % 2.5 - 1.25) < .2) & (d > .15) & (d < 2.4) & (x > a) & (x < b)
    color[(np.abs(d) < .075) | (np.abs(d - 2.4) < .075) & (x > a) & (x < b) | stripes] = 170, 83, 148
    if self.shade:
      light = color[:, 0] * .55
      color = np.stack([light, *((color[:, n] - 128) * .55 + tint * (light + 7) + 128 for n, tint in ((1, .19), (2, -.19)))], 1)
    full = np.tile(np.array([150., 128., 128.]), (WIDTH * HEIGHT, 1))
    full[self.at] = color
    uv = full[:, 1:].reshape(HEIGHT // 2, 2, WIDTH // 2, 2, 2).mean((1, 3))
    return np.concatenate([full[:, 0], uv.ravel()]).astype(np.uint8).tobytes()


class OneLane(Road):
  """one lane each way: a yellow center line, one or two stripes, and white ones at either side"""
  def __init__(self, focal, two=True, color=(170, 83, 148)):
    super().__init__(focal)
    self.two, self.color = two, color

  def picture(self, way):
    x, y = self.x + way, self.y
    color = np.stack([88 + 5 * np.sin(x * 9.1) * np.sin(y * 7.3), np.full(len(x), 128.), np.full(len(x), 128.)], 1)
    color[(np.abs(y + LANE / 2) < .075) | (np.abs(y - 1.5 * LANE) < .075)] = WHITE, 128, 128
    off = np.abs(y - LANE / 2)
    color[np.abs(off - .15) < .075 if self.two else off < .075] = self.color
    full = np.tile(np.array([150., 128., 128.]), (WIDTH * HEIGHT, 1))
    full[self.at] = color
    uv = full[:, 1:].reshape(HEIGHT // 2, 2, WIDTH // 2, 2, 2).mean((1, 3))
    return np.concatenate([full[:, 0], uv.ravel()]).astype(np.uint8).tobytes()


class Posts(OneLane):
  """orange posts, 75 cm high, every 4 m on the center line from 20 to 60 m"""
  AT = np.arange(20., 61., 4.)

  def __init__(self, focal, color=(110, 105, 178)):
    super().__init__(focal)
    self.post, self.focal = color, focal

  def picture(self, way):
    data = np.frombuffer(super().picture(way), np.uint8).copy()
    y, uv = data[:WIDTH * HEIGHT].reshape(HEIGHT, WIDTH), data[WIDTH * HEIGHT:].reshape(HEIGHT // 2, WIDTH // 2, 2)
    for x in self.AT[::-1] - way:
      if x < 3:
        continue
      foot, top = (self.view @ np.array([x, LANE / 2, z, 1.]) for z in (0., .75))
      u, v0, v1 = (self.focal * a + b for a, b in ((foot[0] / foot[2], WIDTH / 2), (top[1] / top[2], HEIGHT / 2), (foot[1] / foot[2], HEIGHT / 2)))
      half = max(self.focal * .05 / x, 1.)
      a, b, c, d = (int(round(v)) for v in (max(v0, 0), min(v1, HEIGHT), u - half, u + half + 1))
      if a < b and 0 <= c < d <= WIDTH:
        y[a:b, c:d] = self.post[0]
        uv[a // 2:(b + 1) // 2, c // 2:(d + 1) // 2] = self.post[1:]
    return data.tobytes()


class Wide(Road):
  """three lanes our way, we are in the one on the right: dashes between them and a yellow line beyond them"""
  def picture(self, way):
    x, y = self.x + way, self.y
    color = np.stack([88 + 5 * np.sin(x * 9.1) * np.sin(y * 7.3), np.full(len(x), 128.), np.full(len(x), 128.)], 1)
    for line in (LANE / 2, 1.5 * LANE):
      color[(np.abs(y - line) < .075) & (x % 8 < 3)] = WHITE, 128, 128
    color[np.abs(y + LANE / 2) < .075] = WHITE, 128, 128
    color[np.abs(y - 2.5 * LANE) < .075] = 170, 83, 148
    full = np.tile(np.array([150., 128., 128.]), (WIDTH * HEIGHT, 1))
    full[self.at] = color
    uv = full[:, 1:].reshape(HEIGHT // 2, 2, WIDTH // 2, 2, 2).mean((1, 3))
    return np.concatenate([full[:, 0], uv.ravel()]).astype(np.uint8).tobytes()


class Hidden(OneLane):
  """the line to the left of us is white until 45 m, then yellow; and the white car of somebody ahead stands over it from there on"""
  def __init__(self, focal):
    super().__init__(focal, two=False)

  def picture(self, way):
    x, y = self.x + way, self.y
    data = np.frombuffer(super().picture(way), np.uint8).copy()
    luma, uv = data[:WIDTH * HEIGHT], data[WIDTH * HEIGHT:].reshape(HEIGHT // 2, WIDTH // 2, 2)
    first, car = np.zeros((2, WIDTH * HEIGHT), bool)
    first[self.at[(np.abs(y - LANE / 2) < .2) & (x < 45)]] = True
    luma[self.at[(np.abs(y - LANE / 2) < .075) & (x < 45)]] = WHITE
    if way > 41:
      car[self.at[(self.x > 9.) & (np.abs(y - LANE / 2) < 1.)]] = True
      luma[car] = 200
    uv[(first | car).reshape(HEIGHT, WIDTH)[::2, ::2]] = 128
    return data.tobytes()


class Night(OneLane):
  """the yellow line, or a white one, in our headlights. warm: how yellow their light is"""
  def __init__(self, focal, yellow, ground, warm):
    super().__init__(focal, two=False)
    self.yellow, self.ground, self.warm, self.noise = yellow, ground, warm, np.random.default_rng(2)

  def picture(self, way):
    x, y = self.x + way, self.y
    light = self.ground * np.clip(1.25 - self.x / 45, .12, 1.) * np.clip(1.15 - np.abs(y) / 14, .3, 1.) * (1 + .05 * np.sin(x * 9.1) * np.sin(y * 7.3))
    middle = np.abs(y - LANE / 2) < .075
    light[(np.abs(y + LANE / 2) < .075) | (np.abs(y - 1.5 * LANE) < .075) | middle & (not self.yellow)] *= 3.2
    light[middle & self.yellow] *= 2.6
    hue = .6 * (middle & self.yellow)
    color = np.stack([light, 128 - light * (.6 * self.warm + .265 * hue), 128 + light * (.4 * self.warm + .118 * hue)], 1)
    full = np.tile(np.array([6., 128., 128.]), (WIDTH * HEIGHT, 1))
    full[self.at] = color + self.noise.normal(0, 1, color.shape) * (1.5, .8, .8)
    uv = full[:, 1:].reshape(HEIGHT // 2, 2, WIDTH // 2, 2, 2).mean((1, 3))
    return np.concatenate([full[:, 0], uv.ravel()]).clip(0, 255).astype(np.uint8).tobytes()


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


def drive(lib, focal, until=52., speed=SPEED, begin=300000., road=None, answers=False, model=None, roads=None):
  """what is told on the way there: [(where the car was, marks)]"""
  road, link, model, said = road or Road(focal), Link("127.0.0.1", serving(lib)), model or Model(), []
  link.sock.settimeout(20)
  now = [0.]
  sent = marks_link.Road(link, lambda: (begin + now[0], road.picture(speed * now[0])), lambda answer, *_: said.append(answer), clock=lambda: now[0])
  top, bottom = marks_link.rows_of(road.view, focal, HEIGHT)

  def picture_of(seen):
    jpegs = marks_link.road_part(seen[1], WIDTH, HEIGHT, WIDTH, WIDTH * HEIGHT, top, bottom)
    picture_of.size = sum(map(len, jpegs))
    return {"size": [WIDTH, HEIGHT], "top": top, "focal": focal, "view": road.view.tolist(), "full": True}, jpegs

  def told():
    out = {"model": marks_link.lanes(model), "way": [model.position.x, model.position.y]}
    if roads is not None and round(now[0] * 20) % 20 < 4:  # once a second the map; so it is in one of the messages at least
      out["roads"] = {"t": begin + now[0], "at": [[at - speed * now[0], arms, on] for at, arms, on in roads]}
    return out
  import select
  while speed * now[0] < until:
    sent.turn(begin + now[0], speed, 0., told, picture_of)
    if sent.asked is not None:  # as if it took no time
      assert select.select([link.sock], [], [], 20)[0]
      sent.listen()
    now[0] += .05
  link.close()
  assert 15_000 < picture_of.size < 400_000
  return [((one["t"] - begin) * speed, one if answers else one["marks"]) for one in said]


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


@pytest.mark.parametrize("focal, shade", [(S20, False), (S20, True), (FE, False)])
def test_the_bands_and_the_hatched_ground_are_told_where_they_are(lib, focal, shade):
  said = drive(lib, focal, until=48., road=Exit(focal, shade), answers=True)
  late = [one for way, one in said if way > 12]
  bands = {c: [g for one in late for g in one["guides"] if g["c"] == c and g["a"] > .9] for c in "pg"}
  for c, y, lean in (("g", 0., 0.), ("p", -LANE, Exit.LEAN)):
    assert len(bands[c]) > .9 * len(late), c
    assert abs(np.median([g["y"] for g in bands[c]]) - y) < .2 and abs(np.median([g["s"] for g in bands[c]]) - lean) < .021, c
  assert max(len(one["guides"]) for one in late) == 2
  a, b = Exit.HATCH
  seen = np.array([[x + way, y, x] for way, one in said for m in one["marks"] if m["k"] == "h" and m["a"] > .6 for x, y in [middle(m)]])
  assert len(seen) > 100 and {m["c"] for one in late for m in one["marks"] if m["k"] == "h"} == {"w" if shade else "y"}  # the blue sky hides the yellow
  assert ((seen[:, 1] > LANE / 2 - .3) & (seen[:, 1] < LANE / 2 + 3.)).all()
  assert np.percentile(seen[:, 0], 2) > a - 5 and np.percentile(seen[:, 0], 98) < b + 9 and seen[:, 2].max() > 12
  assert max(len(one["marks"]) for one in late) <= marks_server.MOST + marks_server.STRIPES


@pytest.mark.parametrize("two, color, center", [(True, (170, 83, 148), "ss:y"), (False, (170, 83, 148), "s:y"), (False, (WHITE, 128, 128), "s:w")])
def test_the_center_line_is_told_as_it_is_painted(lib, two, color, center):
  model = Model()
  model.laneLineProbs = [.6, .95, .95, .1]
  model.roadEdges = [Line(model.laneLines[0].x, [y] * 33) for y in (-1.5 * LANE - .5, LANE / 2 + .5)]
  said = [one for way, one in drive(lib, S20, until=60., road=OneLane(S20, two, color), answers=True, model=model) if way > 25]
  assert np.mean([one["paint"][1] == center for one in said]) > .95 and np.mean([one["paint"][2] == "s:w" for one in said]) > .95
  if "y" not in center:
    assert not any(one["border"] for one in said)  # who is beyond a white line may go our way
    return
  assert np.mean([one["border"] is not None for one in said]) > .95
  x, y = np.array(next(one["border"] for one in said if one["border"]))
  assert x[-1] > 40 and np.abs(y[x < 40] - LANE / 2).max() < .4
  told = {"t": 10., "paint": said[-1]["paint"]}
  assert marks_link.packet_paint(told, now=10.5)[1] == center and marks_link.packet_paint(told, now=11.5) is None
  assert marks_link.packet_paint({"t": 10., "paint": [None] * 4}, now=10.) is None and marks_link.packet_paint({"t": 10.}, now=10.) is None


@pytest.mark.parametrize("yellow, ground, warm", [(True, 14., .06), (True, 20., .15), (False, 20., .15)])
def test_the_yellow_line_is_told_at_night(lib, yellow, ground, warm):
  model = Model()
  model.laneLineProbs = [.6, .95, .95, .1]
  model.roadEdges = [Line(model.laneLines[0].x, [y] * 33) for y in (-1.5 * LANE - .5, LANE / 2 + .5)]
  said = [one["paint"][1] for way, one in drive(lib, S20, until=50., road=Night(S20, yellow, ground, warm), answers=True, model=model) if way > 25]
  assert np.mean([one == ("s:y" if yellow else "s:w") for one in said]) > .95


def test_the_lines_of_the_lanes_beside_us_are_told(lib):
  """the driving model is not sure of the line beyond the next lane"""
  model = Model()
  model.laneLines = [Line(model.laneLines[0].x, [y] * 33) for y in (-1.5 * LANE, -LANE / 2, LANE / 2, 1.5 * LANE)]
  model.laneLineProbs = [.35, .95, .95, .1]
  model.roadEdges = [Line(model.laneLines[0].x, [y] * 33) for y in (-2.5 * LANE - .5, LANE / 2 + .5)]
  said = [one["paint"] for way, one in drive(lib, S20, until=70., road=Wide(S20), answers=True, model=model) if way > 35]
  assert np.mean([one[:3] == ["d:w", "d:w", "s:w"] for one in said]) > .95


def test_a_yellow_line_stays_one_while_somebody_hides_it(lib):
  """nor is the driving model sure of the line then"""
  model = Model()
  model.laneLineProbs = [.6, .3, .95, .1]
  model.roadEdges = [Line(model.laneLines[0].x, [y] * 33) for y in (-1.5 * LANE - .5, LANE / 2 + .5)]
  said = [one["paint"][1] for way, one in drive(lib, S20, until=75., road=Hidden(S20), answers=True, model=model) if way > 55]
  assert np.mean([one == "s:y" for one in said]) > .95


def test_the_posts_are_told_where_they_stand(lib):
  model = Model()
  model.laneLineProbs = [.6, .95, .95, .1]
  said = drive(lib, S20, until=50., road=Posts(S20), answers=True, model=model)
  seen = np.array([[p["x"] / 100 + way, p["y"] / 100, p["h"] / 100, p["o"], p["x"] / 100] for way, one in said for p in one["posts"] if p["a"] > .9])
  assert len(seen) > 60 and seen[:, 3].mean() > .95 and np.abs(seen[:, 1] - LANE / 2).max() < .5
  assert ((seen[:, 2] > .55) & (seen[:, 2] < 1.01)).all() and seen[:, 4].max() > 14
  off = np.abs(seen[:, :1] - Posts.AT).min(1)
  assert np.median(off) < .5 and np.percentile(off, 90) < 1.
  assert {int(Posts.AT[np.abs(Posts.AT - x).argmin()]) for x in seen[:, 0]} >= set(range(24, 57, 4))


def test_the_packet_moves_the_posts_on():
  told = {"t": 10., "speed": 10., "turn": 0., "posts": [{"i": 7, "x": 2000, "y": 165, "h": 75, "o": 1, "a": 1.}, {"i": 8, "x": -900, "y": 165, "h": 75, "o": 1, "a": 1.}]}
  assert marks_link.packet_posts(told, now=10.5) == [{"i": 7, "x": 1500, "y": 165, "h": 75, "o": 1, "a": 1.}]
  assert marks_link.packet_posts(told, now=11.5) == marks_link.packet_posts({"t": 10.}, now=10.1) == marks_link.packet_posts(None) == []


NOON, DUSK = 1798686000., 1798706280.  # 2026-12-31, 12:00 and 17:38 in Korea


def test_posts_only_while_the_sun_is_up():
  assert 28 < marks_link.sun_height(NOON) < 31 and -6 < marks_link.sun_height(DUSK) < 0
  posts = [[{"i": 1, "x": x, "y": 165, "h": 75, "o": 1, "a": 1.}] for x in (2000, 1800)]
  day, night = marks_link.RealPosts(), marks_link.RealPosts()
  assert [day(p, [], now=n, wall=NOON) for n, p in enumerate(posts)] == [[], posts[1]]
  assert [night(p, [], now=n, wall=DUSK) for n, p in enumerate(posts)] == [[], []]


def test_a_cars_lamps_and_what_does_not_come_nearer_are_no_posts():
  def shown(where, cars, real=None):
    real = real or marks_link.RealPosts()
    return [len(real([{"i": 1, "x": x, "y": y}], cars, now=n * .1, wall=NOON)) for n, (x, y) in enumerate(where)]
  car = [(7., -3.3)]
  assert shown([(1500 - 50 * n, round((1500 - 50 * n) * -.40)) for n in range(12)], car) == [0] * 12  # seems farther off than he is
  assert shown([(1200, 165)] * 9, []) == [0] * 9
  assert shown([(1500 - 50 * n, 165) for n in range(6)], car) == [0, 0, 0, 1, 1, 1]
  real = marks_link.RealPosts()  # and a post that is known stays one when a car comes before it
  assert shown([(2000, 165), (1800, 165)], [], real) == [0, 1] and shown([(1700, 165)], [(8., .8)], real) == [1]


def test_what_is_no_band_is_none(lib):
  assert not any(one["guides"] or one["posts"] or any(m["k"] == "h" for m in one["marks"]) for _, one in drive(lib, S20, answers=True))


def test_the_packet_has_the_bands_while_they_are_new():
  told = {"t": 10., "guides": [{"i": 3, "c": "p", "y": -3.3, "s": .02, "a": 1., "more": 0}]}
  assert marks_link.packet_guides(told, now=10.5) == [{"i": 3, "c": "p", "y": -3.3, "s": .02, "a": 1.}]
  assert marks_link.packet_guides(told, now=11.5) == marks_link.packet_guides(None) == marks_link.packet_guides({"t": 10.}, now=10.1) == []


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


@pytest.mark.parametrize("on, arms", [(0., [[math.pi / 2, 14., 3], [-math.pi / 2, 14., 3]]), (None, [[math.pi / 2, 10., 2], [-math.pi / 2, 10., 2]]),
                                      (0., [[-math.pi / 2, 6.5, 1]])])
def test_a_road_that_goes_off_is_told_where_the_map_has_it(lib, on, arms):
  """the crosswalk before it says better than the map where it begins"""
  far = Road.WALK + 3 + arms[0][1] / 2 + 5
  said = drive(lib, S20, until=60., answers=True, roads=[(far + 4., arms, on)])  # the map is 4 m off
  late = [(way, one["sides"]) for way, one in said if way > 35]
  assert all(told is not None for _, told in late) and all(one["sides"] is None for way, one in said if way < 1)
  for way, told in late:
    assert len(told["s"]) == len(arms) and (told["e"] is not None) == (on is None)
    for one in told["s"]:
      near, beyond = (np.array(one[name], float).reshape(-1, 2) / 100 for name in ("n", "f"))
      assert len(near) == len(beyond) <= 16
      left = near[-1, 1] > near[0, 1]
      assert any((arm[0] > 0) == left for arm in arms) and abs(near[-1, 1] - near[0, 1]) > 20
      assert abs((near[-1, 0] + beyond[-1, 0]) / 2 + way - far) < 6.5
      assert abs(beyond[-1, 0] - near[-1, 0] - arms[0][1]) < 1.5
      if on is not None:
        assert near[0, 0] < near[-1, 0] - 2 and beyond[0, 0] > beyond[-1, 0] + 2  # round corners
  told = {"t": 10., "speed": 10., "turn": 0., "sides": late[-1][1]}
  a, b = told["sides"], marks_link.packet_sides(told, now=10.2)
  assert [round(p - q) for p, q in zip(a["s"][0]["n"][::2], b["s"][0]["n"][::2], strict=True)] == [200] * (len(a["s"][0]["n"]) // 2)
  assert a["s"][0]["n"][1::2] == b["s"][0]["n"][1::2] and marks_link.packet_sides(told, now=11.) is None
  assert marks_link.packet_sides({**told, "sides": None}, now=10.) is None and marks_link.packet_sides({"t": 10.}, now=10.) is None
