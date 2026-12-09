from types import SimpleNamespace as NS

import numpy as np

from s20.controls.signal_stop import SignalStop, XState, TrafficState, DT_MDL


def model(stop_at=None, v0=10.0, v_end=None):
  """a plan that stops at stop_at m (red) or keeps going (v_end m/s at the end)"""
  t = np.linspace(0, 10, 33)
  if stop_at is None:
    v_end = v0 if v_end is None else v_end
    v = np.linspace(v0, v_end, 33)
    x = np.cumsum(v) * (10 / 32)
  else:
    x = np.minimum(t * v0, stop_at)
    v = np.where(x < stop_at, v0, 0.0)
  return NS(position=NS(x=list(x), y=[0.0] * 33), velocity=NS(x=list(v)))


def cs(v=10.0, gas=False, left=False, steer=0.0):
  return NS(vEgo=v, aEgo=0.0, gasPressed=gas, leftBlinker=left, steeringAngleDeg=steer)


NO_LEAD = NS(status=False, dRel=0.0)


class Route:
  """navigation_route stand-in: the phase for straight, the left arrow's with left"""
  def __init__(self):
    self.straight, self.left, self.turn_left = None, None, False
    self.cached_root = {}

  @property
  def state(self):
    sig = {"phase": self.straight, "distance": 30.0} if self.straight else None
    if self.turn_left:
      return {"fresh": True, "kind": "turn", "direction": -1, "distance": 30.0, "signal": sig}
    return {"signal": sig}

  def update(self):
    return self.state

  def signal_state(self, raw, fresh, guidance):
    return {"phase": self.left, "distance": 30.0} if self.left else None


def run(s, frames, **kw):
  out = None
  for _ in range(frames):
    out = s.update(kw.get("cs", cs()), kw.get("lead", NO_LEAD), kw.get("model", model()), kw.get("v_cruise", 20.0),
                   2.5, 6.0)
  return out


def stop_at_light(s, route=None):
  """approach a red at 15 m/s, then stand still"""
  run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.e2eStop
  run(s, 20, cs=cs(0.0), model=model(stop_at=5.0, v0=0.0))
  assert s.xState == XState.e2eStopped


def test_red_stops_with_an_obstacle_and_slower_cruise():
  s = SignalStop()
  v_cruise, obstacle = run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.trafficState == TrafficState.red and s.xState == XState.e2eStop and s.signal == 1
  assert obstacle is not None and 0.0 < obstacle < 80.0
  assert v_cruise < 20.0


def test_green_starts_the_stopped_car_and_shows_go():
  s = SignalStop()
  stop_at_light(s)
  v_cruise, _ = run(s, 1, cs=cs(0.0), model=model(stop_at=5.0, v0=0.0))
  assert v_cruise == 0.0
  run(s, 10, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))  # plan speeds up: green after 0.2 s
  assert s.xState == XState.e2eCruise and s.signal == 2
  run(s, int(2.0 / DT_MDL), cs=cs(5.0), model=model(v0=5.0, v_end=10.0))
  assert s.signal == 0


def test_stop_only_mode_and_left_blinker_wait():
  s = SignalStop()
  s.mode = 1
  stop_at_light(s)
  run(s, 30, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))
  assert s.xState == XState.e2eStopped
  s = SignalStop()
  stop_at_light(s)
  run(s, 30, cs=cs(0.0, left=True), model=model(v0=0.0, v_end=8.0))
  assert s.xState == XState.e2eStopped
  run(s, 1, cs=cs(0.0, gas=True), model=model(v0=0.0, v_end=8.0))
  assert s.xState == XState.e2eCruise


def test_gas_while_stopping_ignores_lights_for_10_s():
  s = SignalStop()
  run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  run(s, 1, cs=cs(15.0, gas=True), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.e2eCruise
  _, obstacle = run(s, int(9.0 / DT_MDL), cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.e2eCruise and obstacle is None
  run(s, int(1.5 / DT_MDL), cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.e2eStop


def test_lead_or_fast_or_off_never_stops():
  s = SignalStop()
  _, obstacle = run(s, 20, cs=cs(15.0), lead=NS(status=True, dRel=40.0), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.lead and obstacle is None
  s = SignalStop()
  run(s, 20, cs=cs(25.0), model=model(stop_at=140.0, v0=25.0))  # 90 km/h
  assert s.xState == XState.e2eCruise
  s = SignalStop()
  s.mode = 0
  assert run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0)) == (20.0, None)


def test_lead_at_the_stop_point_is_followed():
  s = SignalStop()
  run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  run(s, 1, cs=cs(15.0), lead=NS(status=True, dRel=40.0), model=model(stop_at=39.0, v0=15.0))
  assert s.xState == XState.lead


def test_nav_red_to_green_starts_and_left_turn_waits_for_the_arrow():
  route = Route()
  s = SignalStop(route)
  route.straight = "red"
  stop_at_light(s)
  route.straight = "green"
  run(s, 1, cs=cs(0.0), model=model(stop_at=5.0, v0=0.0))  # the model still plans a stop
  assert s.xState == XState.e2eCruise and s.signal == 2

  route = Route()
  s = SignalStop(route)
  route.turn_left, route.straight, route.left = True, "red", "red"
  stop_at_light(s)
  route.straight = "green"  # straight goes, the left arrow is still off: the model's green does not start it
  run(s, 30, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))
  assert s.xState == XState.e2eStopped
  route.left = "green"
  run(s, 1, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))
  assert s.xState == XState.e2eCruise


def test_motorway_turns_lights_off_and_ends_a_stop():
  import time
  route = Route()
  s = SignalStop(route)
  run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.e2eStop
  now = int(time.time() * 1000)
  route.cached_root = {"lane_current": {"count": 3, "road_category": 0}, "stream_updated_at_ms": {"lane_current": now}}
  _, obstacle = run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.suspended and s.xState == XState.e2eCruise and obstacle is None and s.signal == 0
  # a general road (category 2+), a stale or missing category, off route: lights again
  for root in ({"lane_current": {"road_category": 2}, "stream_updated_at_ms": {"lane_current": now}},
               {"lane_current": {"road_category": 0}, "stream_updated_at_ms": {"lane_current": now - 11000}},
               {"lane_current": {"count": 3}, "stream_updated_at_ms": {"lane_current": now}},
               {"lane_current": {"road_category": 1}, "stream_updated_at_ms": {"lane_current": now},
                "navigation_status": {"off_route": True}}):
    route.cached_root = root
    s = SignalStop(route)
    run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
    assert not s.suspended and s.xState == XState.e2eStop


def test_motorway_from_the_guide_file(tmp_path):
  import json, time
  from s20.controls.signal_stop import on_motorway
  from s20.glb.navigation_route import NavigationRouteData
  path = tmp_path / "s20navi_route.json"
  now = int(time.time() * 1000)
  path.write_text(json.dumps({"updated_at_ms": now, "stream_updated_at_ms": {"lane_current": now},
                              "lane_current": {"count": 4, "road_category": 1}}))
  assert on_motorway(NavigationRouteData(str(path)))
  path.write_text(json.dumps({"updated_at_ms": now, "stream_updated_at_ms": {"lane_current": now},
                              "lane_current": {"count": 2, "road_category": 4}}))
  assert not on_motorway(NavigationRouteData(str(path)))


def test_green_start_from_standstill_is_left_to_the_mpc():
  s = SignalStop()
  stop_at_light(s)
  assert not s.starting
  run(s, 10, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))  # green
  assert s.xState == XState.e2eCruise and s.starting
  run(s, 10, cs=cs(1.5), model=model(v0=1.5, v_end=10.0))
  assert s.starting
  run(s, 1, cs=cs(3.5), model=model(v0=3.5, v_end=10.0))  # handover speed
  assert not s.starting


def test_green_start_ends_with_the_brake_or_after_5_s():
  s = SignalStop()
  stop_at_light(s)
  run(s, 10, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))
  assert s.starting
  braking = cs(0.5)
  braking.brakePressed = True
  run(s, 1, cs=braking, model=model(v0=0.5, v_end=8.0))
  assert not s.starting

  s = SignalStop()
  stop_at_light(s)
  run(s, 10, cs=cs(0.0), model=model(v0=0.0, v_end=8.0))
  run(s, int(5.0 / DT_MDL), cs=cs(0.5), model=model(v0=0.5, v_end=8.0))
  assert not s.starting


def test_a_moving_green_is_no_start():
  s = SignalStop()
  run(s, 20, cs=cs(15.0), model=model(stop_at=60.0, v0=15.0))
  assert s.xState == XState.e2eStop
  run(s, 10, cs=cs(12.0), model=model(v0=12.0, v_end=15.0))  # green while still rolling at speed
  assert s.xState == XState.e2eCruise and not s.starting


def test_a_plan_without_lateral_or_speed_points_is_skipped():
  s = SignalStop()
  m = model(stop_at=60.0, v0=15.0)
  m.position.y = []  # e.g. the longitudinal maneuver plant's modelV2
  assert run(s, 5, cs=cs(15.0), model=m) == (20.0, None)
  m = model(stop_at=60.0, v0=15.0)
  m.velocity.x = []
  assert run(s, 5, cs=cs(15.0), model=m) == (20.0, None)
  assert s.xState == XState.cruise


def test_selfdrived_shows_the_signal_events_only_with_the_cruise_on():
  """steering alone (cruise off): no signal stop / go text or sound"""
  import os
  src = open(os.path.join(os.path.dirname(__file__), "../../selfdrive/selfdrived/selfdrived.py")).read()
  i = src.index("signal = self.sm['longitudinalPlan'].signalStopGo")
  assert "and CS.cruiseState.enabled:" in src[i - 200:i]
