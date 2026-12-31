"""s20/navi/route_check.py: the model's path in an auto turn against the nav app's route line"""
import math
from types import SimpleNamespace

import numpy as np
import pytest

from s20.navi.atc import AutoTurn
from s20.navi.route_check import RouteCheck, corner_profile
from s20.navi.test_atc import FakeParams, FakeRoute

DT, V = 0.05, 5.5


def line(turn_deg, corner=0.0):
  """the app's line along the way north, a corner, then turned by turn_deg (right +)"""
  a = math.radians(turn_deg)
  return ([(0.0, corner + y) for y in range(-168, 0, 14)] + [(0.0, corner)] +
          [(q * math.sin(a), corner + q * math.cos(a)) for q in range(9, 170, 14)])


def window(points, x, y):
  """as NavigationRouteData._route_window: around the vehicle, the nearest segment, the vehicle on it"""
  q = [(a - x, b - y) for a, b in points]
  best = None
  for i in range(len(q) - 1):
    p, w = np.array(q[i]), np.array(q[i + 1]) - np.array(q[i])
    z = p + np.clip(-(p @ w) / (w @ w), 0, 1) * w
    if best is None or z @ z < best[0]:
      best = (z @ z, i, tuple(z))
  return q, best[1], best[2]


def drive(route_deg, road_deg, road_at=0.0, side=None, app_error=(0.0, 0.0), dist_error=0.0, points=None, start=-90.0, end=20.0):
  """a car whose model takes the road at road_at (m from the corner of the route) that turns by road_deg -> what was found, where"""
  check, side = RouteCheck(), side or (1 if route_deg > 0 else -1)
  points = line(route_deg) if points is None else points
  rad = 12.0
  arc = rad * math.radians(abs(road_deg))
  begin = road_at - rad * math.tan(math.radians(min(abs(road_deg), 120)) / 2)

  def heading(s):
    return math.copysign(np.clip((s - begin) / arc, 0, 1) * math.radians(abs(road_deg)), road_deg) if road_deg else 0.0
  x, y, s, found = 0.0, start, start, []
  for i in range(int((end - start) / V / DT)):
    h = heading(s)
    ahead = np.arange(0.0, 45.0, 1.0)
    rel = np.array([heading(s + a) - h for a in ahead])
    path_x, path_y = np.concatenate(([0.0], np.cumsum(np.cos(rel))[:-1])), np.concatenate(([0.0], np.cumsum(np.sin(rel))[:-1]))
    win = window(points, x + app_error[0], y + app_error[1]) if points and i % 20 == 0 else None
    kind = check.update(side, 1, -s + dist_error, win, V, (heading(s + V * DT) - h) / DT, path_x, path_y, DT)
    if kind and (not found or found[-1][0] != kind):
      found.append((kind, round(s)))
    x, y, s = x + V * DT * math.sin(h), y + V * DT * math.cos(h), s + V * DT
  return found


@pytest.mark.parametrize("deg", [90, -90, 60, -60, 120])
@pytest.mark.parametrize("app_error", [(0, 0), (12, -15), (-12, 15)])
@pytest.mark.parametrize("dist_error", [-8, 0, 8])
def test_the_routes_road_is_let_alone(deg, app_error, dist_error):
  assert drive(deg, deg, app_error=app_error, dist_error=dist_error) == []


@pytest.mark.parametrize("deg", [90, -90])
def test_a_road_before_it(deg):
  found = drive(deg, deg, road_at=-60.0, end=-25.0)
  assert found[0][0] == "early" and found[0][1] < -60  # before the car turns into it


@pytest.mark.parametrize("deg", [90, -90])
def test_a_road_after_it_or_no_turn(deg):
  for road in (dict(road_deg=deg, road_at=45.0), dict(road_deg=0)):
    found = drive(deg, **road)
    assert found[0][0] == "missed" and found[0][1] < 15, road


@pytest.mark.parametrize("sign", [1, -1])
def test_another_road_of_the_same_crossing(sign):
  assert drive(sign * 45, sign * 110)[0][0] == "wrong"  # the sharper one
  assert drive(sign * 135, sign * 70)[0][0] == "missed"  # the flatter one
  assert drive(sign * 90, -sign * 90)[0][0] == "wrong"  # the other side


def test_nothing_to_compare():
  assert drive(90, 0, points=[]) == []  # no line
  assert drive(10, 90, side=1) == []  # no corner in it
  assert drive(-90, 90, side=1) == []  # one to the other side only: the line is not of this turn


def test_corner_is_found_with_the_position_off_along_the_road():
  for off in (-25, 0, 25):
    q, i, p = window(line(90), 3.0, -80.0 + off)
    profile, _ = corner_profile(q, p, i, 80.0, 1)
    assert profile[60] == pytest.approx(0, abs=2) and profile[-30] == pytest.approx(90, abs=2)


class LineRoute(FakeRoute):
  def _route_window(self, state):
    return window(line(90), 0.0, -state["distance"])


def model(turn_deg_per_m=0.0):
  h = np.radians(turn_deg_per_m) * np.arange(0.0, 45.0, 1.0)
  return SimpleNamespace(position=SimpleNamespace(x=np.cumsum(np.cos(h)), y=np.cumsum(np.sin(h))), orientationRate=SimpleNamespace(z=[0.0] * 33))


def test_the_auto_turn_control_takes_the_turn_back_and_asks_again():
  route = LineRoute()
  atc = AutoTurn(route, FakeParams())
  car = SimpleNamespace(vEgo=V, steeringPressed=False, steeringTorque=0.0)
  seen, t = [], 0.0
  for i in range(300):
    d = 70.0 - V * t
    if i % 20 == 0:
      route.set(13, max(0, round(d)))
      route.state["route_fresh"] = True
    m = model(4.0) if 52 > d > 44 else model(4.0 if d < 22 else 0.0)  # it looks into a side road for a moment
    atc.update(car, now=t, model=m)
    if not seen or seen[-1] != atc.atcType:
      seen.append(atc.atcType)
    assert atc.atc_desired < 60 or d < 0  # stays slow
    t += DT
  assert seen == ["atc right", "turn right canceled", "turn right"] or seen == ["atc right", "turn right", "turn right canceled", "turn right"], seen


def test_the_drivers_hands_are_not_judged():
  route = LineRoute()
  atc = AutoTurn(route, FakeParams())
  car = SimpleNamespace(vEgo=V, steeringPressed=True, steeringTorque=1.0)
  for i in range(300):
    if i % 20 == 0:
      route.set(13, max(0, round(70 - V * i * DT)))
      route.state["route_fresh"] = True
    atc.update(car, now=i * DT, model=model(0.0))
    assert "canceled" not in atc.atcType
