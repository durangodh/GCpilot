"""s20/jetson/lights.py: which light is ours, what its lamps say, and that nothing is told before pictures agree"""
import os
import sys

import numpy as np
import pytest

from s20.hud import cars_link

JETSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "jetson")
sys.path.insert(0, JETSON)
import lights
import places

FOCAL, W, H = 1905., 1920, 1440
CAMERA = places.Camera(np.array([[0, -1, 0, 0], [0, 0, -1, 1.2], [1, 0, 0, 0]], float), FOCAL, W, H)
R, Y, G, LG, LR = lights.RED, lights.YELLOW, lights.GREEN, lights.LEFT | lights.GREEN, lights.LEFT | lights.RED


def light(far, aside, lamps, sure=.9, up=5.3):
  """as the camera sees one that hangs there; aside: m to the left"""
  return sure, lamps, W / 2 - aside / far * FOCAL, H / 2 - (up - 1.2) / far * FOCAL, lights.WIDTH / far * FOCAL


def tell(looks, every=.2):
  signal, out = lights.Signal(), []
  for i, seen in enumerate(looks):
    told = signal.see(100 + i * every, seen, CAMERA)
    out.append(told["lamps"] if told else 0)
  return out


def test_told_only_when_two_looks_agree():
  assert tell([[light(50, 0, G)]]) == [0]
  assert tell([[light(50, 0, G)]] * 3) == [0, G, G]
  assert tell([[light(50, 0, R)], [light(49, 0, G)], [light(48, 0, R)], [light(47, 0, G)]]) == [0, 0, 0, 0]


def test_one_wrong_look_changes_nothing_and_a_real_change_does():
  red, green = [light(40, 0, R)], [light(40, 0, G)]
  assert tell([red, red, green, red, red]) == [0, R, R, R, R]
  assert tell([red, red, green, green]) == [0, R, R, G]


def test_gone_when_it_is_no_longer_seen():
  out = tell([[light(40, 0, R)]] * 3 + [[]] * 9)
  assert out[2] == R and out[-1] == 0 and out.index(0, 2) <= 10


def test_the_nearer_junction_and_our_own_way():
  assert tell([[light(40, 1, R), light(40, -5, R), light(95, 0, G)]] * 2)[-1] == R
  assert tell([[light(40, 1, G), light(42, 12.5, R, .5)]] * 2)[-1] == G    # a light far to the side counts little
  assert tell([[light(40, 1, G), light(40, -1, R)]] * 4)[-1] == 0          # they contradict each other


def test_what_hangs_nowhere_is_none():
  assert tell([[light(40, 0, R, up=1.0)]] * 3)[-1] == 0    # a rear lamp
  assert tell([[light(40, 0, R, up=14)]] * 3)[-1] == 0     # a sign on a house
  assert tell([[light(40, 20, R)]] * 3)[-1] == 0           # another road's
  assert tell([[(.9, R, W / 2, H / 2 - 300, 4.)]] * 3)[-1] == 0


def test_decode_takes_each_light_once():
  told = np.full((9, 48, 80), -9., np.float32)
  told[5:9] = 0
  for j in (40, 41, 42):
    told[0, 10, j] = 3.
    told[5, 10, j] = (j * 8 + 4 - 332) / 8
    told[7, 10, j], told[8, 10, j] = np.log(40 / 16), np.log(14 / 8)
  one, = lights.decode(told)
  assert abs(one[1] - 332) < .1 and abs(one[2] - 84) < .1 and abs(one[3] - 40) < .1 and abs(one[4] - 14) < .1
  told[7] = np.nan
  assert lights.decode(told) == []


def drawn(lit, width=44, sky=235):
  """a light of four lamps, 48 x 20 as lights.cut gives it"""
  a = np.zeros((384, 640, 3), np.uint8)
  a[:] = sky, 128, 128
  x0, y0, h = 300, 100, round(width / 3.1)
  a[y0:y0 + h, x0:x0 + width] = 35, 128, 128
  color = {0: (110, 95, 215), 1: (185, 50, 165), 2: (150, 125, 60), 3: (165, 135, 45)}
  yy, xx = np.mgrid[0:384, 0:640]
  for i in lit:
    cx, cy, r = x0 + width * (i + .5) / 4, y0 + h / 2, width / 4 * .4
    where = (xx - cx) ** 2 + (yy - cy) ** 2 < r * r
    if i == 2:
      where &= (abs(yy - cy) < r * .35) | (xx < cx)
    a[where] = color[i]
  return lights.cut(a.transpose(2, 0, 1), x0 + width / 2, y0 + h / 2, width, h)


@pytest.mark.parametrize("lit,lamps", [((0,), R), ((1,), Y), ((3,), G), ((2, 3), LG)])
def test_reader_knows_a_drawn_light(lit, lamps):
  part = drawn(lit)
  told = lights.Reader()([part])[0]
  assert lights.lamps_of(part, int(told.argmax())) == lamps, told.round(2)
  assert lights.shines(part, lamps)


def test_a_dark_light_is_neither():
  part = drawn(())
  assert not any(lights.shines(part, lamps) for lamps in (R, Y, G, LG))
  assert not lights.shines(drawn((0,)), G) and not lights.shines(drawn((3,)), R)


def test_packet():
  told = {"t": 10., "cars": [], "light": {"lamps": LG, "x": 40., "y": 1.}}
  assert cars_link.packet_light(told, 10., now=10.5) == {"l": 12, "x": 35}
  assert cars_link.packet_light(told, 10., now=11.5) is None
  assert cars_link.packet_light({"t": 10., "light": None}, 10., now=10.1) is None
  assert cars_link.packet_light(None, 10.) is None
  assert cars_link.packet_light({"t": 10., "light": {"lamps": 3, "x": 4}}, 1., now=10.1) is None
