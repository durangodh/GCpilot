"""s20/navi/atc.py: the reference's auto turn control from the nav app's guide"""
from types import SimpleNamespace

import pytest

from s20.navi.atc import AutoTurn, calculate_current_speed, turn_info


class FakeRoute:
  def __init__(self):
    self.state = {"guidance_fresh": False}

  def set(self, turn_type, distance, road_limit=50, width=0.0, nxt=None, tollgate=False):
    self.state = {"guidance_fresh": True, "turn_type": turn_type, "distance": float(distance), "speed_fresh": True,
                  "road_limit_kph": float(road_limit), "next_road_width": width, "next": nxt, "tollgate": tollgate}

  def update(self):
    return self.state


class FakeParams:
  def __init__(self, **values):
    self.values = {"AutoTurnControl": 1, "AutoTurnControlMode": 2, "AutoTurnControlSpeedTurn": 20, "AutoTurnControlTurnEnd": 6,
                   "AutoNaviSpeedDecelRate": 120}
    self.values.update(values)

  def get_int(self, key):
    return self.values[key]


def car(v_kph=50.0, pressed=False, torque=0.0):
  return SimpleNamespace(vEgo=v_kph / 3.6, steeringPressed=pressed, steeringTorque=torque)


def make(**params):
  route = FakeRoute()
  return AutoTurn(route, FakeParams(**params)), route


def test_turn_info_mapping():
  assert turn_info(12)[2] == 1 and turn_info(13)[2] == 2
  assert turn_info(1000)[2] == 1 and turn_info(1001)[2] == 2   # Naver
  assert turn_info(1002)[2] == 3 and turn_info(1007)[2] == 4
  assert turn_info(101)[2] == 4 and turn_info(7)[2] == 3
  assert turn_info(14)[2] == 7 and turn_info(201)[2] == 8 and turn_info(2)[2] == 8
  assert turn_info(153)[2] == 6 and turn_info(121, tollgate=True)[2] == 6
  assert turn_info(11)[2] == -1


def test_calculate_current_speed_matches_formula():
  assert calculate_current_speed(0, 20, 2.0, 1.2) == 20
  v = calculate_current_speed(200, 20, 2.0, 1.2)
  safe = 20 / 3.6
  assert v == pytest.approx(((safe ** 2 + 2 * 1.2 * (200 - safe * 2)) ** 0.5) * 3.6)


@pytest.mark.parametrize("dist, expected", [(300, "turn left prepare"), (150, "atc left"), (50, "atc left"), (40, "turn left")])
def test_turn_left_phases(dist, expected):
  atc, route = make()
  route.set(12, dist, road_limit=50)
  atc.update(car(), now=0.0)
  assert atc.xTurnInfo == 1
  assert atc.atcType == expected


def test_fork_right_and_cancel_by_opposite_torque():
  atc, route = make()
  route.set(101, 150, road_limit=100)
  atc.update(car(90), now=0.0)
  assert atc.atcType == "fork right"
  route.set(101, 140, road_limit=100)
  atc.update(car(90, pressed=True, torque=1.0), now=0.05)
  assert atc.atcType == "fork right canceled"


def test_modes():
  # ATC on / off with its mode (0 steering, 1 speed, 2 steering and speed); off with any mode does nothing
  for on, mode, steer, speed in ((0, 0, False, False), (0, 1, False, False), (0, 2, False, False),
                                 (1, 0, True, False), (1, 1, False, True), (1, 2, True, True)):
    atc, route = make(AutoTurnControl=on, AutoTurnControlMode=mode)
    route.set(12, 100, road_limit=50)
    desired = atc.update(car(60), now=0.0)
    assert (atc.atcType != "none") == steer, (on, mode)
    assert (desired < 250) == speed, (on, mode)


@pytest.mark.parametrize("turn_type", [101, 153])
def test_unknown_road_limit_slows_down_for_no_fork_or_tollgate(turn_type):
  atc, route = make()
  route.set(turn_type, 100, road_limit=0)
  assert atc.update(car(80), now=0.0) == 250
  route.set(turn_type, 99, road_limit=50)
  assert atc.update(car(80), now=0.05) < 80
  route.set(13, 98, road_limit=0)  # a turn has its own speed
  assert atc.update(car(80), now=0.1) < 80


def test_distance_counts_down_between_app_updates():
  atc, route = make()
  route.set(12, 300)
  atc.update(car(36), now=0.0)
  atc.update(car(36), now=1.0)
  assert atc.xDistToTurn == pytest.approx(290)
  route.set(12, 280)  # a new value from the app
  atc.update(car(36), now=1.05)
  assert atc.xDistToTurn == pytest.approx(280)


def test_stale_guidance_clears():
  atc, route = make()
  route.set(12, 100)
  atc.update(car(), now=0.0)
  route.state = {"guidance_fresh": False}
  atc.update(car(), now=0.05)
  assert atc.xTurnInfo == -1 and atc.atcType == "none"


def test_next_maneuver_speed():
  atc, route = make()
  route.set(51, 100, road_limit=50, nxt={"turn_type": 13, "segment": 50.0})
  desired = atc.update(car(60), now=0.0)
  assert atc.xTurnInfoNext == 2 and atc.xDistToTurnNext == pytest.approx(150)
  assert desired == pytest.approx(calculate_current_speed(150 - 6 * 20 / 3.6, 20, 2.0, 1.2))


def test_turn_decel_is_the_reference_default_not_the_camera_slowdown():
  atc, route = make(AutoNaviSpeedDecelRate=40)  # the camera slowdown, 0.4 m/s^2
  route.set(12, 100, road_limit=50)
  desired = atc.update(car(60), now=0.0)
  assert desired == pytest.approx(calculate_current_speed(100 - 6 * 20 / 3.6, 20, 2.0, 1.2))


def test_fill_route_message():
  from cereal import messaging
  atc, route = make()
  route.set(12, 40)
  atc.update(car(), now=0.0)
  msg = messaging.new_message('gcMan')
  atc.fill(msg.gcMan)
  assert msg.gcMan.atcType == "turn left" and msg.gcMan.xTurnInfo == 1 and msg.gcMan.xDistToTurn == 40
