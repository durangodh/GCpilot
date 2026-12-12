"""GC pilot: the NOO slowdown for forks, tollgates and the destination, its 1000 m reach, the next maneuver's distance
from the vehicle for every app, and the distance carried on by the speed between the app's updates."""
import math

from s20.glb.navigation_route import NavigationRouteData as R, SPEED_LIMIT_MAX_DISTANCE_M
from s20.glb.noo_speed import NooSpeed, DEAD_RECKON_MAX_S


def cap(target_kph, distance, end_time=6.0, decel=0.75):
  t = target_kph / 3.6
  return math.sqrt(t * t + 2 * decel * max(0.0, distance - t * end_time)) * 3.6


def guide(turn_type, distance, **kw):
  return R.guidance_state(dict({"turn_type": turn_type, "distance_m": distance}, **kw), True)


def test_fork_target_from_the_road_limit():
  assert R.fork_target_kph(100) == 80.0
  assert R.fork_target_kph(80) == 64.0
  assert R.fork_target_kph(60) == 60.0
  assert R.fork_target_kph(0) is None
  fork = guide(6, 300.0)
  assert fork["kind"] == "fork"
  assert R.speed_limit_kph(fork, 30.0, 6.0, 0.75) is None  # no road limit
  assert math.isclose(R.speed_limit_kph(fork, 30.0, 6.0, 0.75, 100.0), cap(80.0, 300.0))


def test_tollgate_to_the_road_limit():
  toll = guide(153, 400.0, tollgate=True)
  assert toll["tollgate"] and not toll["fresh"]
  assert R.speed_limit_kph(toll, 30.0, 6.0, 0.75) is None
  assert math.isclose(R.speed_limit_kph(toll, 30.0, 6.0, 0.75, 50.0), cap(50.0, 400.0))
  assert R.speed_limit_kph(guide(153, 400.0), 30.0, 6.0, 0.75, 50.0) is None  # no tollgate flag


def test_destination_to_the_turn_speed():
  for turn_type in (2, 201):  # Naver / Kakao, TMAP
    arrive = guide(turn_type, 150.0)
    assert arrive["arrive"]
    assert math.isclose(R.speed_limit_kph(arrive, 30.0, 6.0, 0.75), cap(30.0, 150.0))
    assert math.isclose(R.speed_limit_kph(dict(arrive, distance=0.0), 30.0, 6.0, 0.75), 30.0)
  assert not guide(11, 150.0)["arrive"]  # straight


def test_reach_1000_m():
  turn = guide(12, 900.0)
  assert math.isclose(R.speed_limit_kph(turn, 30.0, 6.0, 0.75), cap(30.0, 900.0))
  assert R.speed_limit_kph(dict(turn, distance=SPEED_LIMIT_MAX_DISTANCE_M + 1), 30.0, 6.0, 0.75) is None
  # 100 km/h: the cap starts at the speed itself (518 m), not at 82 km/h at 350 m as before
  start = ((100 / 3.6) ** 2 - (30 / 3.6) ** 2) / 1.5 + 30 / 3.6 * 6
  assert 515 < start < 520
  assert math.isclose(R.speed_limit_kph(dict(turn, distance=start), 30.0, 6.0, 0.75), 100.0, abs_tol=0.01)


def test_next_maneuver_from_the_vehicle():
  current = guide(11, 800.0)  # straight 800 m, then a right turn 100 m after it
  # Kakao: the next item's distance_m is the segment from the current maneuver
  current["next"] = guide(13, 100.0)
  assert math.isclose(R.speed_limits_kph(current, 30.0, 6.0, 0.75)[1], cap(30.0, 900.0))  # not 100 m
  current["distance"] = 300.0
  assert math.isclose(R.speed_limits_kph(current, 30.0, 6.0, 0.75)[1], cap(30.0, 400.0))
  # TMAP / Naver: navid adds display_distance_m (the segment), distance_m stays the vehicle distance
  current["next"] = guide(13, 400.0, display_distance_m=100)
  assert math.isclose(R.speed_limits_kph(current, 30.0, 6.0, 0.75)[1], cap(30.0, 400.0))


def test_dead_reckoning_runs_from_a_change():
  n = NooSpeed(route=object(), params=object())
  st = guide(12, 300.0)
  v = 20.0
  assert n.dead_reckon(st, v, 10.0)["distance"] == 300.0
  assert math.isclose(n.dead_reckon(st, v, 10.5)["distance"], 290.0)
  # an unchanged resend (heartbeat) keeps the time running
  assert math.isclose(n.dead_reckon(dict(st), v, 11.0)["distance"], 280.0)
  # at most DEAD_RECKON_MAX_S
  assert math.isclose(n.dead_reckon(st, v, 20.0)["distance"], 300.0 - v * DEAD_RECKON_MAX_S)
  # a new value starts again
  assert n.dead_reckon(dict(st, distance=270.0), v, 20.1)["distance"] == 270.0
  # never below 0, and stopped stays put
  assert n.dead_reckon(dict(st, distance=5.0), v, 30.0)["distance"] == 5.0
  assert n.dead_reckon(dict(st, distance=5.0), v, 31.0)["distance"] == 0.0
  assert n.dead_reckon(dict(st, distance=5.0), 0.0, 32.0)["distance"] == 5.0
