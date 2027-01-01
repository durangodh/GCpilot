"""The traffic light that the road camera sees: the start at a red (signal_light.py) and slowing down for one (signal_prepare.py)."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from openpilot.selfdrive.controls.lib.signal_light import Light, Seen, SignalLight, StartGuard
from openpilot.selfdrive.controls.lib.signal_prepare import OFF_ACCEL, TARGET_ACCEL, PrepareAccel, SignalPrepare, lead_near
from openpilot.selfdrive.controls.lib.signal_start import GREEN as START_GREEN, RED as START_RED, SignalStart
from openpilot.selfdrive.modeld.signal_light import GREEN, RED, UNKNOWN
from s20.jetson.light.wire import FOCAL

OWN = (650, 250, 690, 262)
BESIDE = (780, 250, 820, 262)
CROSSING = (900, 380, 916, 388)  # a small one beside the road, much lower
DT = .05


class Stop:
  """a car at a light, 20 pictures a second"""
  def __init__(self):
    self.guard, self.now, self.frame, self.session = StartGuard(), 100., 0, 1

  def go(self, seconds, *lights, v_ego=0., gas=False, active=True, ok=True, seen=True, nav=False, left=False, gone=False):
    """lights: (id, box, colour) -> held in the end"""
    for _ in range(round(seconds / DT)):
      self.now += DT
      if seen:
        self.frame += 1
        self.picture = Seen(self.session, self.frame, self.now - .1, tuple(Light(i, box, raw=c, seen_red=True) for i, box, c in lights))
      self.guard.update(self.now, None if gone else self.picture, active, ok, gas, v_ego)
      self.guard.weaker_green(self.now, nav, left)
    return self.guard.hold

  @property
  def lets_go(self):
    return self.guard.lets_go(self.now)


@pytest.fixture
def stop():
  s = Stop()
  assert s.go(.3, (1, OWN, RED))
  return s


def test_a_red_holds_until_the_same_light_is_green(stop):
  assert stop.go(5., (1, OWN, RED))
  assert stop.go(.6, (1, OWN, GREEN)) and not stop.lets_go
  assert not stop.go(.3, (1, OWN, GREEN)) and stop.lets_go
  assert stop.go(.5, (1, OWN, RED)) and not stop.lets_go


def test_a_green_one_beside_a_red_one_does_not_let_go(stop):
  """the pedestrians' light: it was never red in this place, and the red one is still there"""
  assert stop.go(10., (1, OWN, RED), (2, BESIDE, GREEN))
  assert stop.go(10., (2, BESIDE, GREEN))  # and with the own one out of sight


def test_nothing_seen_is_no_green(stop):
  assert stop.go(20.)
  assert stop.go(20., seen=False)
  assert stop.go(3., (1, OWN, UNKNOWN))


def test_a_flash_of_green_is_none(stop):
  for _ in range(6):
    assert stop.go(.4, (1, OWN, GREEN))
    assert stop.go(.2, (1, OWN, RED))


def test_green_from_the_start_does_not_hold():
  assert not Stop().go(5., (1, OWN, GREEN))


def test_the_recognition_started_over(stop):
  stop.session = 2
  assert stop.go(3., (1, OWN, GREEN))  # a green needs its red first
  assert stop.go(.3, (1, OWN, RED))
  assert not stop.go(1., (1, OWN, GREEN))


def test_the_driver_and_leaving_let_go(stop):
  assert not stop.go(DT, (1, OWN, RED), gas=True)
  assert not stop.go(9., (1, OWN, RED))  # the driver's for a while
  assert stop.go(2., (1, OWN, RED))
  assert not stop.go(DT, (1, OWN, RED), active=False)
  assert stop.go(.3, (1, OWN, RED))
  assert stop.go(.3, (1, OWN, RED), v_ego=1.)  # creeping
  assert not stop.go(DT, (1, OWN, RED), v_ego=1.5)
  assert not stop.go(1., (1, OWN, RED), v_ego=1.)  # moving, a red holds only a car that stands


def test_stale_messages_neither_hold_nor_let_go(stop):
  assert stop.go(3., (1, OWN, GREEN), ok=False)
  assert not Stop().go(3., (1, OWN, RED), ok=False)


def test_the_nav_apps_green_ends_the_hold_with_no_red_in_sight(stop):
  assert stop.go(3., (1, OWN, RED), nav=True)
  assert stop.go(.9, nav=True)
  assert not stop.go(.2, nav=True)
  assert not stop.lets_go


def test_the_jetson_gone_at_a_red(stop):
  assert stop.go(20., gone=True)
  assert not stop.go(1.1, gone=True, nav=True)


def test_a_left_arrow_beside_the_red_lamp(stop):
  """only where the nav app says so for a left turn"""
  assert stop.go(3., (1, OWN, RED), left=True)
  assert stop.go(3., (1, OWN, RED), nav=True)
  assert not stop.go(1.1, (1, OWN, RED), nav=True, left=True)
  assert stop.go(.1, (1, OWN, RED), left=True)


def test_the_plan_goes_on_without_it(monkeypatch):
  light = SignalLight()
  light.guard.hold = light.hold = True
  monkeypatch.setattr(light, 'look', lambda sm, now: 1 / 0)
  for _ in range(3):
    assert light.update({}, None, 2, True, 0., False, False) is False
  assert not light.hold and not light.guard.hold and light.a_max is None and light.action == 0


def test_another_light_here_that_turned_green_ends_the_hold():
  stop = Stop()
  assert stop.go(.5, (1, OWN, RED), (2, BESIDE, RED))
  assert stop.go(3., (1, OWN, RED), (2, BESIDE, GREEN))
  assert stop.go(.6, (1, OWN, UNKNOWN), (2, BESIDE, GREEN))
  assert not stop.go(.3, (1, OWN, UNKNOWN), (2, BESIDE, GREEN)) and not stop.lets_go


def test_the_lamps_of_cars_do_not_count(stop):
  """neither hold the car at a green nor start to hold it"""
  def lights(own):
    return tuple(Light(i, box, raw=c, seen_red=True, car_lamp=i > 1) for i, box, c in ((1, OWN, own), (2, (640, 370, 660, 380), RED), (3, BESIDE, RED)))
  for _ in range(18):
    stop.now += DT
    stop.frame += 1
    stop.guard.update(stop.now, Seen(1, stop.frame, stop.now - .1, lights(GREEN)), True, True, False, 0.)
  assert not stop.guard.hold and stop.lets_go
  other = StartGuard()
  for i in range(40):
    assert not other.update(50 + i * DT, Seen(1, i, 50 + i * DT - .1, lights(UNKNOWN)), True, True, False, 0.)


def test_two_greens_and_a_small_red_far_below():
  """the pedestrians' light turns red with the own one green"""
  stop = Stop()
  assert stop.go(.5, (1, OWN, RED), (2, BESIDE, RED))
  assert not stop.go(.9, (1, OWN, GREEN), (2, BESIDE, GREEN), (3, CROSSING, RED))


def cs(**more):
  return NS(**{**dict(gasPressed=False, vEgo=0., standstill=True, rightBlinker=False), **more})


def test_the_start():
  """with the camera's red the model's wish does not count, with its green it does at once"""
  lead, start = NS(status=False, dRel=0.), SignalStart()
  def run(seconds, go, camera=0):
    for _ in range(round(seconds / DT)):
      hold = start.update(0, cs(), True, lead, go, camera=camera)
    return hold
  assert run(1., False, START_RED)
  assert run(10., True, START_RED)
  assert run(1., False, START_GREEN)
  assert not run(DT, True, START_GREEN)


# slowing down

def curve(y):
  x = 192 * (np.arange(33) / 32)**2
  return NS(x=x, y=np.full(33, y), z=np.full(33, 1.22))


ROAD = NS(roadEdges=[curve(-6.), curve(6.)], roadEdgeStds=[.1, .1], laneLines=[curve(y) for y in (-5.2, -1.75, 1.75, 5.2)],
          laneLineProbs=[.95] * 4, laneLineStds=[.1] * 4)


def over_road(ident, distance, y=0., color=RED, night=False, height=4.3):
  u, v = 672 + FOCAL * y / distance, 380 - FOCAL * height / distance
  if night:
    d = max(3, round(FOCAL * .36 / distance))
    box, more = (u - d / 2, v - d, u + 3.5 * d, v + d), dict(source='night_lamp_core', core_diameter=d)
  else:
    w = FOCAL * 1.45 / distance
    box, more = (u - w / 2, v - w / 7.6, u + w / 2, v + w / 7.6), {}
  red = color == RED
  return Light(ident, tuple(map(int, box)), color, color, color, seen_red=True, red_score=.8 if red else 0., green_score=0. if red else .8, **more)


def approach(lights, seconds=1.5, v_ego=14., ok=True, pedal=False, distance=75., prepare=None, age=.1):
  """-> slowing down at each step"""
  prepare, now, out = prepare or SignalPrepare(), 50., []
  for i in range(round(seconds / DT)):
    now += DT
    d = distance - v_ego * DT * i
    out.append(prepare.update(now, Seen(1, i, now - age, tuple(f(d) for f in lights)), ok, v_ego, pedal, [0., 0., 0.], ROAD))
  return out


def test_a_red_over_the_road_slows_down_after_a_while():
  out = approach([lambda d: over_road(1, d)])
  assert not any(out[:12]) and all(out[13:])


@pytest.mark.parametrize('lights, more', [
  ([lambda d: over_road(1, d, color=GREEN)], {}),
  ([lambda d: over_road(1, d, y=12.)], {}),                   # beside the road
  ([lambda d: over_road(1, d, height=.5)], {}),               # a car's lamp
  ([lambda d: over_road(1, d), lambda d: over_road(2, d, y=2.5, color=GREEN)], {}),
  ([lambda d: over_road(1, d, night=True)], {}),              # one lamp alone at night
  ([lambda d: over_road(1, d)], dict(ok=False)),
  ([lambda d: over_road(1, d)], dict(pedal=True)),
  ([lambda d: over_road(1, d)], dict(v_ego=23.)),
  ([lambda d: over_road(1, d)], dict(age=.25)),
  ([], {}),
])
def test_no_slowing_down(lights, more):
  assert not any(approach(lights, **more))


def test_two_reds_at_night():
  assert approach([lambda d: over_road(1, d, night=True), lambda d: over_road(2, d, y=3.3, night=True)])[-1]


def test_gently_and_back():
  accel, a, seen = PrepareAccel(), .4, []
  for _ in range(120):
    a = min(.4, accel.update(True, a, DT))
    seen.append(a)
  assert min(seen) == TARGET_ACCEL and max(np.abs(np.diff(seen))) < .013
  seen = [accel.update(False, a, DT) for _ in range(80)]
  assert seen[-1] is None and max(x for x in seen if x is not None) <= OFF_ACCEL
  assert max(np.diff([x for x in seen if x is not None])) < .026


def test_a_car_close_ahead_is_followed():
  far, near, none = NS(status=True, dRel=80.), NS(status=True, dRel=30.), NS(status=False, dRel=0.)
  assert lead_near(NS(leadOne=far, leadTwo=near)) and lead_near(NS(leadOne=NS(status=True, dRel=float('nan')), leadTwo=none))
  assert not lead_near(NS(leadOne=far, leadTwo=none))
