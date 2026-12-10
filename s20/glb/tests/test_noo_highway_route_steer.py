# s20: g_blinker selfdrive/controls/lib/tests/test_noo_highway_route_steer.py copied verbatim; only imports, file paths and master enum names (log.LateralPlan.X -> log.X) changed.
"""NOO highway-exit preparation window (NooHighwayPrepare) and the route geometry (NavigationRouteData).

s20: the lateral planner blend half (NooRouteSteer, g_blinker's 0.8 lateral planner, not on master) is left out.
"""
import math

import numpy as np

from s20.glb.navigation_noo import NavigationLaneChangeController
from s20.glb.navigation_route import NavigationRouteData
from s20.glb.tests.test_navigation_noo import confirm_noo, noo_state

LAT0, LON0 = 37.5, 127.0
R = 6371008.8


def lat_lon(x_east, y_north):
  return {"lat": LAT0 + math.degrees(y_north / R),
          "lon": LON0 + math.degrees(x_east / (R * math.cos(math.radians(LAT0))))}


def left_turn_points(corner_m=5.0, radius=10.0):
  """North from 20 m behind the car, then a left arc of `radius` starting `corner_m` ahead."""
  points = [lat_lon(0.0, y) for y in np.arange(-20.0, corner_m, 2.0)]
  for angle in np.linspace(0.0, math.pi / 2, 12)[1:]:
    points.append(lat_lon(-radius + radius * math.cos(angle), corner_m + radius * math.sin(angle)))
  points += [lat_lon(-radius - d, corner_m + radius) for d in (5.0, 10.0, 20.0, 40.0)]
  return points


def straight_points():
  return [lat_lon(0.0, y) for y in np.arange(-40.0, 400.0, 40.0)]


def turn_state(near=None, polyline=None, distance=20.0):
  route = {"polyline": polyline if polyline is not None else straight_points()}
  if near is not None:
    route["polyline_near"] = near
  return {"fresh": True, "route_fresh": True, "kind": "turn", "direction": -1, "turn_type": 12,
          "distance": distance, "route": route, "vehicle": {"lat": LAT0, "lon": LON0}}


# ── highway exit window ─────────────────────────────────────────────────────

def test_highway_prepare_distance():
  f = NavigationLaneChangeController.highway_prepare_distance
  fork = {"kind": "fork", "road_limit_kph": 100.0}
  assert f(fork, 25.0, 3, 1000) == 1000.0          # 3 lanes: 1100 m, capped by the setting
  assert f(fork, 25.0, 2, 1000) == 800.0
  assert f(fork, 25.0, 1, 1000) == 500.0
  assert f(fork, 25.0, 3, 0) == 0.0                # setting 0 = off
  assert f(fork, 25.0, 0, 1000) == 0.0             # nothing to move
  assert f({"kind": "fork", "road_limit_kph": 60.0}, 25.0, 3, 1000) == 0.0   # not a highway
  assert f({"kind": "turn", "road_limit_kph": 100.0}, 25.0, 3, 1000) == 0.0  # only exits
  assert f({"kind": "fork", "road_limit_kph": 0.0}, 25.0, 2, 1000) == 800.0  # 90 km/h, no limit sent
  assert f({"kind": "fork", "road_limit_kph": 0.0}, 15.0, 2, 1000) == 0.0    # 54 km/h, no limit sent


def test_highway_exit_without_lane_guidance_starts_far_ahead():
  ego = {"count": 4, "current": 1, "confidence": 0.9}
  state = noo_state([0, 0, 0, 1], distance=900.0, road_limit=100.0)
  state.update(lane_fresh=False, lane_current=None)
  assert confirm_noo(NavigationLaneChangeController(), state, ego) == 0   # old 350 m window
  controller = NavigationLaneChangeController()
  controller.highway_prepare_m = 1000.0
  assert confirm_noo(controller, state, ego) == 1
  state["distance"] = 1100.0
  controller = NavigationLaneChangeController()
  controller.highway_prepare_m = 1000.0
  assert confirm_noo(controller, state, ego) == 0                          # beyond the setting


def test_highway_exit_with_lane_guidance_uses_lanes_to_move():
  ego = {"count": 3, "current": 1, "confidence": 0.9}
  state = noo_state([0, 0, 1], distance=750.0, road_limit=100.0)
  assert confirm_noo(NavigationLaneChangeController(), state, ego) == 0   # old: 500 m at 90 km/h
  controller = NavigationLaneChangeController()
  controller.highway_prepare_m = 1000.0
  assert confirm_noo(controller, state, ego) == 1                          # 2 lanes: 800 m


def test_city_fork_keeps_the_normal_window():
  ego = {"count": 3, "current": 1, "confidence": 0.9}
  state = noo_state([0, 0, 1], distance=600.0, road_limit=60.0)
  controller = NavigationLaneChangeController()
  controller.highway_prepare_m = 1000.0
  assert confirm_noo(controller, state, ego) == 0


# ── route geometry ──────────────────────────────────────────────────────────

SAMPLES = [4.0 * 10.0 * (i / 32.0) ** 2 for i in range(17)]  # 4 m/s over the MPC horizon


def test_dense_near_window_is_preferred_over_the_thinned_route():
  # The whole-route polyline here is too coarse to show the corner; the near window has it.
  assert NavigationRouteData.route_curvature_profile(turn_state(), SAMPLES) is None
  profile = NavigationRouteData.route_curvature_profile(turn_state(near=left_turn_points()), SAMPLES)
  assert profile is not None and max(profile) > 0.02 and min(profile) >= 0.0   # left only
  # TMAP (no polyline_near) still uses its polyline.
  assert NavigationRouteData.route_curvature_profile(turn_state(polyline=left_turn_points()), SAMPLES)


def test_route_kink_against_the_instruction_never_steers_that_way():
  state = turn_state(near=left_turn_points())
  state["direction"] = 1                                     # told to turn right, route bends left
  assert NavigationRouteData.route_curvature_profile(state, SAMPLES) is None


def test_naver_route_lane_points_select_the_next_maneuver():
  # Module output: every lane point ahead, distance along the route from the car.
  lane_ahead = [
    {"source": "NAVER_ROUTE", "count": 3, "available": [0, 1, 0], "distance_m": 180.0},   # current junction
    {"source": "NAVER_ROUTE", "count": 3, "available": [1, 0, 0], "distance_m": 420.0},   # next turn (left)
    {"source": "NAVER_ROUTE", "count": 4, "available": [0, 0, 0, 1], "distance_m": 1300.0},
  ]
  following = {"fresh": True, "direction": -1, "turn_type": 12, "segment": 240.0}  # 180 + 240 = 420 m
  chosen = NavigationRouteData.select_lane_ahead(lane_ahead, 180.0, following)
  assert chosen is lane_ahead[1]
  # Nothing near the next maneuver: no lanes are borrowed from another junction.
  far = {"fresh": True, "direction": -1, "turn_type": 12, "segment": 2000.0}
  assert NavigationRouteData.select_lane_ahead(lane_ahead, 180.0, far) is None


def test_naver_next_junction_lanes_prepare_the_next_turn():
  state = noo_state([1, 1, 0], distance=180.0, direction=-1)   # current: lanes 1-2 allowed
  state["kind"] = "turn"
  state["next"] = {"fresh": True, "direction": -1, "turn_type": 12, "segment": 240.0}
  state["lane_ahead_fresh"] = True
  state["lane_ahead"] = {"source": "NAVER_ROUTE", "count": 3, "available": [1, 0, 0], "distance_m": 420.0}
  ego = {"count": 3, "current": 2, "confidence": 0.9}
  plan = NavigationLaneChangeController.lane_plan(state, ego, 15.0)
  assert plan["source"] == "ahead" and plan["target"] == 1 and plan["direction"] == -1
