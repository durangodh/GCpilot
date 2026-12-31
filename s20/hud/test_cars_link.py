"""s20/hud/cars_link.py with the Jetson's program (s20/jetson/cars_server.py): the picture, the timing, the packet"""
import io
import json
import os
import socket
import struct
import sys
import threading

import numpy as np
import pytest

from s20.hud import cars_link

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "jetson"))
import cars_server

Image = pytest.importorskip("PIL.Image")


def nv12(width=1920, height=1440, stride=2048):
  """grey with a bright block, U and V told apart; the stride wider than the picture"""
  y = np.full((height, stride), 90, np.uint8)
  y[600:900, 960:1260] = 200
  uv = np.empty((height // 2, stride), np.uint8)
  uv[:, ::2], uv[:, 1::2] = 100, 160
  return np.concatenate([y, uv]).tobytes(), width, height, stride, stride * height


class Network:
  """stands in for the GPU: always the same car, 30 m ahead (2 m are 42 pixels wide there, its foot is at row 218)"""
  def __init__(self, fail=False):
    self.fail, self.part, self.output = fail, 4, None
    self.lights = np.full((1, 9, 48, 80), -9., np.float32)

  def start(self, picture):
    assert picture.shape == (3, 384, 640) and picture.dtype == np.uint8
    self.picture, self.part = picture, 0

  def step(self):
    self.part += 1
    found = np.zeros((1, len(cars_server.CELLS), 11), np.float32)
    i = int(np.flatnonzero((cars_server.CELLS == (20, 12, 16)).all(1))[0])
    found[0, i] = (0, .55, np.log(42 / 16), np.log(34 / 16), .9, 0, 0, .95, 0, 0, 0)
    self.output = found
    return .001


def serving(make):
  port, there = [], threading.Event()

  def ready(p):
    port.append(p)
    there.set()
  threading.Thread(target=cars_server.serve, args=(make, 0, "127.0.0.1", ready), daemon=True).start()
  assert there.wait(5)
  return port[0]


def test_shrink_keeps_brightness_and_colour():
  jpeg, k, above = cars_link.shrink(*nv12())
  assert (k, above) == (3, 48) and len(jpeg) < 60_000
  yuv = cars_server.picture_of(jpeg)
  assert yuv.shape == (3, 384, 640)
  assert abs(int(yuv[0, 10, 10]) - 90) < 3 and abs(int(yuv[0, 202, 370]) - 200) < 3  # row 750 / 3 - 48 = 202
  assert abs(int(yuv[1].mean()) - 100) < 3 and abs(int(yuv[2].mean()) - 160) < 3
  full = cars_server.for_network(yuv, full=True)
  assert abs(int(full[0, 10, 10]) - (90 * 219 / 255 + 16)) < 3


def told(t):
  view = [[0, -1, 0, 0], [0, 0, -1, 1.22], [1, 0, 0, 0]]
  return {"t": t, "speed": 10., "turn": 0., "view": view, "focal": 1900., "size": [1920, 1440], "full": True}


def wait_for(link, seconds=3):
  import time
  end = time.monotonic() + seconds
  while time.monotonic() < end:
    link.listen()
    if link.asked is None:
      return True
    time.sleep(.01)
  return False


def test_a_look_over_the_wire_and_the_driving_model_first():
  link = cars_link.Link("127.0.0.1", serving(Network))
  jpeg, k, above = cars_link.shrink(*nv12())
  written, t = [], [400000.]  # a phone that has been on for days

  def camera():
    t[0] += .2
    return jpeg, k, above, 5., t[0]
  looks = cars_link.Looks(link, camera, written.append)
  looks.turn(.010, told)  # little is left: only the picture goes
  assert looks.left == 4
  looks.turn(.001, told)  # nothing is left: the turn is given up
  assert looks.left == 4 and looks.given_up == 1
  for left in (3, 2, 1, 0):
    looks.turn(.010, told)
    assert looks.left == left
  assert wait_for(looks)
  assert written[0]["t"] == 5. and len(written[0]["ms"]) == 4 and written[0]["cars"] == []  # one look is not enough to tell
  assert len(looks.took) == 4
  looks.last, looks.took = looks.clock(), [.002] * 4
  looks.turn(.030, told)  # the next picture not before its time
  assert looks.asked is None and looks.left == 0
  looks.last -= cars_link.EVERY
  looks.turn(.010, told)
  assert looks.left == 4
  looks.turn(.014, told)  # what they take is known now: all that fit at once
  assert looks.left == 0
  assert wait_for(looks)
  car, = written[1]["cars"]
  assert car["kind"] == "car" and 28 < car["x"] < 32 and abs(car["y"]) < 1
  link.close()


class Wire:
  def __init__(self):
    self.sent, self.heard = [], []

  def send(self, tag, payload=b""):
    self.sent.append(tag)

  def answer(self):
    return self.heard.pop(0) if self.heard else None


def parts_at_once(spare, took, left=4):
  looks = cars_link.Looks(Wire(), None, None, clock=lambda: 9.)
  looks.left, looks.asked, looks.took = left, 8.9, took
  looks.turn(spare, None)
  assert looks.left == left - len(looks.link.sent)
  return len(looks.link.sent)


def test_as_many_parts_as_the_driving_model_leaves_time_for():
  took = [.0027, .0012, .0008, .0009]  # an Orin Nano's
  assert [parts_at_once(spare, took) for spare in (.001, .003, .008, .015)] == [0, 1, 2, 4]
  assert parts_at_once(.015, None) == 1                          # nothing is known of them yet
  assert parts_at_once(.015, [.010, .010, .010, .010]) == 1      # slow ones as before, one at a time
  assert parts_at_once(.015, took, left=2) == 2


def test_a_part_that_was_slow_once_is_not_forgotten_at_once():
  told_ms = []
  looks = cars_link.Looks(Wire(), None, told_ms.append, clock=lambda: 9.)
  for ms in ([3., 1., 1., 1.], [9., 1., 1., 1.], [3., 1., 1., 1.]):
    looks.asked, looks.at = 8.9, 8.8
    looks.link.heard.append((b"CAR1", json.dumps({"cars": [], "ms": ms}).encode()))
    looks.listen()
  assert looks.took == pytest.approx([.0084, .001, .001, .001]) and len(told_ms) == 3


def test_no_network_is_told():
  def broken():
    raise RuntimeError("no engine for TensorRT 11.4.1: run install_cars.sh again")
  looks = cars_link.Looks(cars_link.Link("127.0.0.1", serving(broken)), lambda: None, None)
  with pytest.raises(ConnectionError, match="no engine"):
    wait_for(looks) or looks.listen()
    for _ in range(100):
      looks.listen()
      threading.Event().wait(.02)


def test_server_survives_rubbish():
  port = serving(Network)
  s = socket.create_connection(("127.0.0.1", port), 2)
  text = json.dumps(told(1.)).encode()
  s.sendall(struct.pack(">4sI", b"PIC1", 4 + len(text) + 5) + struct.pack(">I", len(text)) + text + b"nojpg")
  assert s.recv(8)[:4] == b"ERR1"
  s.close()
  s = socket.create_connection(("127.0.0.1", port), 2)
  s.sendall(struct.pack(">4sI", b"PIC1", 1 << 30))
  assert s.recv(1) == b""  # closed
  cars_link.Link("127.0.0.1", port).close()  # and it takes the next one


def faces_of(speed, his, border, y=3.3, far=60.):
  """which way somebody is told to face who comes from far in the lane to our left, look by look"""
  finder, said = cars_server.Finder(None), []
  x = np.linspace(0, 100, 33)
  finder.lamps = lambda found: []
  for n in range(12):
    at = far + (his - speed) * n * .22
    if at < 12:
      break
    k, u, foot = 1900. / 3, 320 - (y / at) * 1900 / 3, 240 - 48 + 1.22 / at * 1900 / 3
    box = [3, .8, u - .95 / at * k, foot - 1.5 / at * k, u + .95 / at * k, foot]
    one = {**told(100. + n * .22), "speed": speed, "k": 3, "above": 48, "way": [x.tolist(), (0 * x).tolist()], "border": border}
    said += [car["faces"] for car in finder.where(one, [box])[0]]
  return said


def test_who_is_beyond_the_yellow_line_comes_toward_us():
  line = [[0., 50., 90.], [1.65, 1.65, 1.65]]
  for speed, his in ((16., -16.), (0., -14.), (0., 0.)):
    said = faces_of(speed, his, line, far=60. if his else 25.)
    assert len(said) > 4 and set(said) == {-1}, (speed, his)
  assert set(faces_of(16., 16., None, y=-3.3, far=25.)) == {1} == set(faces_of(16., 16., line, y=-3.3, far=25.))
  for rubbish in ([[1.], [2.]], [[5., 1.], [1., 1.]], [[0., 1.], [1.]], "x", [[0., float("nan")], [1., 1.]]):
    assert set(faces_of(16., 16., rubbish, y=-3.3, far=25.)) == {1}


def test_nobody_drives_backwards():
  one = {"kind": "car", "speed": -12., "across": 0., "faces": 1}
  assert cars_link.heading(one) == 180 and cars_link.heading({**one, "speed": -3.}) == 0
  assert cars_link.heading({**one, "speed": 12., "faces": -1}) == 0 and cars_link.heading({**one, "speed": 0., "faces": -1}) == 180
  assert cars_link.heading({**one, "faces": 0, "across": 2.}) == 90 and cars_link.heading({**one, "kind": "ped", "faces": 0, "across": -1.}) == -90


def test_the_yellow_line_is_read_while_it_is_new(tmp_path, monkeypatch):
  file = tmp_path / "marks.json"
  monkeypatch.setattr(cars_link, "MARKS_FILE", str(file))
  assert cars_link.center_line() is None
  file.write_text(json.dumps({"t": 50., "border": [[0., 5.], [1.6, 1.7]]}))
  assert cars_link.center_line(50.4) == [[0., 5.], [1.6, 1.7]] and cars_link.center_line(51.5) is None
  for text in ("{", '{"t": 50.0, "border": null}', '{"t": 50.0}'):
    file.write_text(text)
    assert cars_link.center_line(50.1) is None


def test_packet_leaves_the_radars_car_to_the_radar():
  cars = [dict(id=1, kind="truck", x=21.5, y=.2, speed=20., across=0., faces=1), dict(id=2, kind="car", x=30., y=-3.5, speed=-10., across=0., faces=-1),
          dict(id=3, kind="ped", x=12., y=4., speed=0., across=-1.2, faces=0)]
  lead = {"d": 20.0, "y": 0.0}
  out, kinds = cars_link.packet_fields({"t": 10., "cars": cars}, [lead, None], 20., now=10.3)
  assert kinds == ["t", None]
  by = {one["i"]: one for one in out}
  assert set(by) == {2, 3}
  assert by[2]["y"] == 3.5 and by[2]["h"] == 180 and by[2]["x"] == 21.0 and by[2]["v"] == -36  # 30 m/s nearer for .3 s
  assert by[3]["h"] == -90 and by[3]["k"] == "p"
  assert cars_link.packet_fields({"t": 10., "cars": cars}, [lead, None], 20., now=11.5) == ([], [None, None])  # too old
  assert cars_link.packet_fields(None, [lead, None], 20.) == ([], [None, None])
  assert cars_link.packet_fields({"t": 10., "cars": [{"id": 1}]}, [None, None], 20., now=10.1) == ([], [None, None])


def seen(n, kind, x, y=0., speed=20.):
  return dict(id=n, kind=kind, x=x, y=-y, speed=speed, across=0., faces=1)  # y: to the left, as in the packet


def told_apart(cars, *leads, ego=20.):
  out, kinds = cars_link.packet_fields({"t": 10., "cars": cars}, list(leads), ego, now=10.)
  return sorted(one["i"] for one in out), kinds


def test_a_car_whose_distance_is_guessed_badly_is_drawn_once():
  lead = {"d": 48., "y": 0., "v": 0.}
  for x in (38., 45., 62., 69.):
    assert told_apart([seen(1, "car", x)], lead, None) == ([], ["c", None]), x
  assert told_apart([seen(1, "car", 80.)], lead, None) == ([1], [None, None])               # too far off
  assert told_apart([seen(1, "car", 66., y=3.5)], lead, None) == ([1], [None, None])        # in the next lane
  assert told_apart([seen(1, "car", 66., speed=8.)], lead, None) == ([1], [None, None])     # much slower
  assert told_apart([seen(1, "ped", 63.)], lead, None) == ([1], [None, None])
  # the camera knows the radar's car at its place: the other one is another one. And of two it is the likelier one
  assert told_apart([seen(1, "car", 66.), seen(2, "truck", 50.)], lead, None) == ([1], ["t", None])
  assert told_apart([seen(1, "car", 69.), seen(2, "car", 65.)], lead, None) == ([1], ["c", None])
  assert told_apart([seen(1, "car", 63.), seen(2, "car", 95.)], lead, {"d": 66., "y": 0., "v": 0.}) == ([2], [None, "c"])


def test_who_is_half_hidden_stays_on_the_road():
  def edges(right, sure=.7):
    return [{"p": [[0, 2.], [100, 2.]], "c": sure}, {"p": [[0, -right], [100, -right]], "c": sure}]

  def places(cars, *leads, edge):
    out, _kinds = cars_link.packet_fields({"t": 10., "cars": cars}, list(leads), 0., now=10., edges=edge)
    return {one["i"]: (one["x"], one["y"]) for one in out}
  lead = {"d": 4.2, "y": 0., "v": 0.}
  # a wet evening, 2026-12-31: a pickup in the next lane, and between it and our lead a car that stood 20 m ahead and 4 m to the right
  pickup, hidden = seen(2, "car", 7., y=-2.6, speed=0.), seen(3, "car", 32.8, y=-7.04, speed=0.)
  there = places([pickup, hidden], lead, edge=edges(5.4))
  assert there[2] == (7., -2.6) and 18 < there[3][0] < 21 and -4.4 < there[3][1] < -4.
  assert abs(there[3][1] / there[3][0] - 7.04 / -32.8) < .005                                    # the direction is what was seen
  for edge in (None, [], edges(5.4, sure=.1), edges(9.)):                                        # not known, or he is on the road
    assert places([pickup, hidden], lead, edge=edge)[3] == (32.8, -7.04)
  assert places([seen(3, "car", 32.8, y=-7.04, speed=0.)], edge=edges(5.4))[3] == (32.8, -7.04)  # seen as a whole: he is parked there
  assert places([{**hidden, "faces": -1}, pickup], lead, edge=edges(5.4))[3] == (32.8, -7.04)    # who comes toward us is beyond our edge
  # cut off at the side of the picture, and its own cab behind it
  there = places([seen(2, "car", 12.8, y=-5., speed=0.), seen(3, "car", 23.8, y=-7.02, speed=0.)], lead, edge=edges(5.4))
  assert set(there) == {2} and 10 < there[2][0] < 11.5 and -4.4 < there[2][1] < -4.


def test_a_part_of_a_motorcycle_is_no_car():
  bike = seen(1, "moto", 20., y=.8)
  assert told_apart([bike, seen(2, "car", 33., y=1.3)], None, None)[0] == [1]
  assert told_apart([seen(2, "truck", 16., y=.5), bike], None, None)[0] == [1]
  assert told_apart([bike, seen(2, "car", 33., y=-3.2)], None, None)[0] == [1, 2]            # beside it
  assert told_apart([bike, seen(2, "car", 45., y=1.8)], None, None)[0] == [1, 2]            # far ahead of it
  assert told_apart([bike, seen(2, "ped", 21., y=.8)], None, None)[0] == [1, 2]
  # whom the radar measures stays, and a motorcycle that it measures is one
  assert told_apart([bike, seen(2, "car", 33., y=1.3)], {"d": 31.5, "y": 1.3, "v": 0.}, None) == ([1], ["c", None])
  for cars in ([bike, seen(2, "car", 21., y=.8)], [seen(2, "car", 21., y=.8), bike]):
    assert told_apart(cars, {"d": 18.5, "y": .8, "v": 0.}, None) == ([], ["m", None])


def test_jpeg_is_what_the_jetson_opens():
  jpeg, _, _ = cars_link.shrink(*nv12())
  assert Image.open(io.BytesIO(jpeg)).size == (640, 384)


class Kept:
  def __init__(self, told):
    self.told, self.wanted = told, None

  def keep(self, wanted):
    self.wanted = wanted

  def latest(self):
    return self.told


@pytest.mark.parametrize("address,cars_on,marks_on,onroad", [("auto", 1, 0, True), ("auto", 0, 1, True), ("auto", 1, 1, True), ("auto", None, None, True),
                                                             ("", 1, 1, True), ("auto", 1, 1, False)])
@pytest.mark.parametrize("light_on", [None, 1])
def test_each_switch_alone_decides(tmp_path, monkeypatch, address, cars_on, marks_on, onroad, light_on):
  import time

  from s20.hud import remote_hud
  monkeypatch.setattr(remote_hud.params_extra, "params_dir", lambda: str(tmp_path))
  monkeypatch.setattr(remote_hud, "_raw_cache", {})
  for key, value in (("JetlinkAddress", address), ("HudJetsonCars", cars_on), ("HudJetsonMarks", marks_on), ("HudJetsonLights", light_on)):
    if value is not None:
      (tmp_path / key).write_text(str(value))
  now = time.monotonic()
  cars = Kept({"t": now, "cars": [dict(id=2, kind="car", x=30., y=-3.5, speed=10., across=0., faces=1)], "light": {"lamps": 1, "x": 40.}})
  marks = Kept({"t": now, "speed": 0., "turn": 0., "marks": [{"i": 7, "k": "s", "c": "w", "a": 1., "p": [2000, 150, 2000, -150, 2040, -150]}]})
  pkt = {"lead": None, "lead2": None}
  remote_hud.add_cars(pkt, cars, marks, onroad, 10.)
  want_cars, want_marks, want_light = (bool(address) and onroad and bool(on) for on in (cars_on, marks_on, light_on))
  assert (cars.wanted, marks.wanted) == (want_cars or want_light, want_marks)
  assert pkt.get("light") == ({"l": 1, "x": 40} if want_light else None)
  assert (len(pkt.get("cars", [])), len(pkt.get("marks", []))) == (want_cars, want_marks)
  assert want_cars or "cars" not in pkt


@pytest.mark.parametrize("every", [.15, .25, .4, .55])
def test_a_car_is_told_however_seldom_the_jetson_has_time(every):
  view = np.array(told(0)["view"], float)
  import places
  cars, camera, out = places.Cars(), places.Camera(view, 1900., 1920, 1440), []
  for i in range(8):
    x = 40. - 2 * i * every  # it is 2 m/s slower
    wide, foot = 2 * 1900 / x, 720 + 1.22 * 1900 / x
    out.append(cars.see(500 + i * every, [("car", .9, 960 - wide / 2, foot - .8 * wide, 960 + wide / 2, foot)], camera, 15., 0.))
  assert all(len(one) == 1 for one in out[3:]), [len(one) for one in out]
  assert abs(out[-1][0]["x"] - x) < 4 and len({one[0]["id"] for one in out[3:]}) == 1
