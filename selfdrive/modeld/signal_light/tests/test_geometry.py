"""A traffic light or a car's lamp, by the height."""
import math
from types import SimpleNamespace as NS

import pytest

from openpilot.selfdrive.modeld.signal_light import GREEN, RED
from openpilot.selfdrive.modeld.signal_light.geometry import Place
from s20.jetson.light.wire import FOCAL

H = 1.22


def box(distance, height, side=0., color=RED, diameter=.36, pitch=0.):
  """of a lamp so far ahead, over the road and to the right, as the recognition draws it at night"""
  d = max(3, round(FOCAL * diameter / distance))
  u, v = 672 + FOCAL * side / distance, 380 - FOCAL * math.tan(math.atan((height - H) / distance) + pitch)
  left = .875 if color == GREEN else .125
  return tuple(map(round, (u - 4 * d * left, v - d, u + 4 * d * (1 - left), v + d)))


LEVEL = Place([0., 0., 0.], H)


@pytest.mark.parametrize('color', [RED, GREEN])
@pytest.mark.parametrize('distance', [12., 20., 40., 70., 100.])
def test_a_traffic_light_stays(distance, color):
  for height in (4.7, 5.5):
    for side in (-4., 0., 6.):
      assert not LEVEL.is_car_lamp(box(distance, height, side, color), color)


@pytest.mark.parametrize('distance', [5., 8., 15., 30., 60., 120.])
@pytest.mark.parametrize('height', [.6, .9, 1.3])
def test_a_cars_lamps_go(distance, height):
  for side in (-3.5, 0., 3.5):
    assert LEVEL.is_car_lamp(box(distance, height, side, diameter=.15), RED)


def test_the_high_lamp_of_the_car_ahead():
  place = Place([0., 0., 0.], H, ((6., .2),))
  high = box(6., 1.7, .2, diameter=.06)
  assert place.is_car_lamp(high, RED) and not LEVEL.is_car_lamp(high, RED)
  assert not place.is_car_lamp(box(30., 5., .5), RED)  # the light over it
  assert not place.is_car_lamp(box(6., 1.7, 2.5, diameter=.06), RED)  # beside it


@pytest.mark.parametrize('pitch', [-.05, .03])
def test_by_the_cameras_own_angle(pitch):
  """a camera that looks down has + for its pitch: the horizon is higher in the picture then"""
  place = Place([0., pitch, 0.], H)
  assert not place.is_car_lamp(box(40., 5., pitch=pitch), RED)
  assert place.is_car_lamp(box(40., .8, pitch=pitch, diameter=.15), RED)


def messages(**calib):
  lead = NS(status=True, dRel=4.5, yRel=-.3)
  return {'liveCalibration': NS(**{**dict(calStatus='calibrated', rpyCalib=[0., .01, 0.], height=[1.3]), **calib}),
          'radarState': NS(leadOne=lead, leadTwo=NS(status=False, dRel=0., yRel=0.))}


def test_what_it_goes_by():
  place = Place.read(messages(), lambda sm, service, age: True)
  assert place.rpy == [0., .01, 0.] and place.height == 1.3 and place.leads == ((6.02, .3),)
  assert Place.read(messages(), lambda sm, service, age: service != 'radarState').leads == ()
  for other in (Place.read(messages(calStatus='uncalibrated'), lambda *a: True), Place.read(messages(), lambda *a: False),
                Place.read(messages(rpyCalib=[0., float('nan'), 0.]), lambda *a: True)):
    assert other.rpy is None and not other.is_car_lamp(box(8., .8), RED)
