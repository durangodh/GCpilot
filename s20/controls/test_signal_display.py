from types import SimpleNamespace as NS

import numpy as np

from s20.controls.signal_display import SignalDisplay, TrafficState


def model(stop_at=None, v0=10.0):
  """a plan that stops at stop_at m (red) or keeps going"""
  t = np.linspace(0, 10, 33)
  if stop_at is None:
    v = np.full(33, v0)
    x = np.cumsum(v) * (10 / 32)
  else:
    x = np.minimum(t * v0, stop_at)
    v = np.where(x < stop_at, v0, 0.0)
  return NS(position=NS(x=list(x), y=[0.0] * 33), velocity=NS(x=list(v)))


def cs(v=10.0, left=False):
  return NS(vEgo=v, leftBlinker=left)


NO_LEAD = NS(status=False, dRel=0.0)


class Route:
  def __init__(self, phase=None):
    self.phase = phase
    self.cached_root = {}

  @property
  def state(self):
    return {"signal": {"phase": self.phase, "distance": 30.0} if self.phase else None}

  def update(self):
    return self.state


def run(s, frames, c=None, lead=NO_LEAD, m=None):
  for _ in range(frames):
    s.update(c or cs(), lead, m or model())


def test_red_plan_shows_red():
  s = SignalDisplay()
  run(s, 5, cs(15.0), m=model(stop_at=60.0, v0=15.0))
  assert s.trafficState == TrafficState.red


def test_going_plan_shows_green_then_not_red():
  s = SignalDisplay()
  run(s, 20, cs(10.0), m=model(v0=10.0))
  assert s.trafficState == TrafficState.green


def test_stop_behind_lead_is_not_red():
  s = SignalDisplay()
  run(s, 5, cs(15.0), lead=NS(status=True, dRel=40.0), m=model(stop_at=39.0, v0=15.0))
  assert s.trafficState != TrafficState.red


def test_short_model_is_off():
  s = SignalDisplay()
  run(s, 5, m=NS(position=NS(x=[], y=[]), velocity=NS(x=[])))
  assert s.trafficState == TrafficState.off


def test_nav_signal():
  for phase, want in ((None, 0), ("red", 1), ("yellow", 2), ("green", 3)):
    s = SignalDisplay(Route(phase))
    run(s, 1)
    assert s.nav_signal == want


def stopped_plan():
  """standing: the plan stays within 20 m (a wall, a stop line)"""
  return model(stop_at=5.0, v0=0.5)


def test_standstill_alone_is_not_red():
  # an underground car park: standing in P or D with a wall ahead
  for gear in ("park", "drive"):
    s = SignalDisplay()
    run(s, 20, NS(vEgo=0.0, leftBlinker=False, gearShifter=gear), m=stopped_plan())
    assert s.trafficState != TrafficState.red


def test_car_park_slow_stop_is_not_red():
  s = SignalDisplay()
  run(s, 20, cs(10 / 3.6), m=model(stop_at=15.0, v0=10 / 3.6))   # 10 km/h, the plan stops at a wall
  assert s.trafficState != TrafficState.red
  run(s, 20, cs(0.0), m=stopped_plan())
  assert s.trafficState != TrafficState.red


def test_red_from_speed_kept_through_the_stop():
  s = SignalDisplay()
  run(s, 5, cs(30 / 3.6), m=model(stop_at=60.0, v0=30 / 3.6))    # 30 km/h, the plan stops at the light
  assert s.trafficState == TrafficState.red
  run(s, 5, cs(10 / 3.6), m=model(stop_at=20.0, v0=10 / 3.6))    # slowing down below 15 km/h
  assert s.trafficState == TrafficState.red
  run(s, 40, cs(0.0), m=stopped_plan())                          # standing at the line
  assert s.trafficState == TrafficState.red
  run(s, 20, cs(0.0), m=model(v0=8.0))                           # the plan goes: green, red forgotten
  assert s.trafficState == TrafficState.green
  run(s, 20, cs(0.0), m=stopped_plan())
  assert s.trafficState != TrafficState.red


def test_red_forgotten_after_driving_on():
  s = SignalDisplay()
  run(s, 5, cs(30 / 3.6), m=model(stop_at=60.0, v0=30 / 3.6))
  assert s.red_latched
  run(s, 25, cs(30 / 3.6), m=model(v0=30 / 3.6))                 # 1.25 s on without the stop plan
  assert not s.red_latched


def test_not_in_drive_shows_none():
  s = SignalDisplay()
  run(s, 5, cs(30 / 3.6), m=model(stop_at=60.0, v0=30 / 3.6))
  assert s.trafficState == TrafficState.red
  run(s, 1, NS(vEgo=0.0, leftBlinker=False, gearShifter="park"), m=stopped_plan())
  assert s.trafficState == TrafficState.off and not s.red_latched
