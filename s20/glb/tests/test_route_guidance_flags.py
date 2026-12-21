"""GC pilot: the route's tollgate / destination flags and the distance carried on by the speed between the app's
updates (the route curve's maneuver distance); the turn slowdown is the auto turn control (s20/navi/test_atc.py)."""
import math

from s20.glb.navigation_route import NavigationRouteData as R
from s20.glb.noo_speed import NooSpeed, DEAD_RECKON_MAX_S


def guide(turn_type, distance, **kw):
  return R.guidance_state(dict({"turn_type": turn_type, "distance_m": distance}, **kw), True)


def test_tollgate_and_destination_flags():
  toll = guide(153, 400.0, tollgate=True)
  assert toll["tollgate"] and not toll["fresh"]
  for turn_type in (2, 201):  # Naver / Kakao, TMAP
    assert guide(turn_type, 150.0)["arrive"]
  assert not guide(11, 150.0)["arrive"]  # straight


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
