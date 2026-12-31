"""selfdrived's ATC voice cues (update_atc_events), as the reference's"""
from types import SimpleNamespace

from cereal import log
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD

EventName = log.OnroadEvent.EventName
LCS = log.LaneChangeState


class FakeSM(dict):
  def __init__(self):
    super().__init__()
    self.alive = {'modelV2': True, 'gcMan': True}
    self.valid = {'modelV2': True, 'gcMan': True}
    self.updated = {'modelV2': True}
    self.frame = 0

  def set(self, state=LCS.off, direction=log.LaneChangeDirection.none, atc=False, atc_type=""):
    mv2 = log.Event.new_message().init('modelV2')
    mv2.meta.laneChangeState, mv2.meta.laneChangeDirection, mv2.meta.atcLaneChange = state, direction, atc
    cm = log.Event.new_message().init('gcMan')
    cm.atcType = atc_type
    self['modelV2'], self['gcMan'] = mv2.as_reader(), cm.as_reader()


class FakeEvents:
  def __init__(self):
    self.names = []

  def add(self, name):
    self.names.append(name)


def make():
  sd = SimpleNamespace(sm=FakeSM(), events=FakeEvents(), atc_type_last="", atc_lane_change_state_last=None, off_route_until=0, enabled=True)
  return sd


def step(sd, **kw):
  sd.sm.set(**kw)
  sd.sm.frame += 1
  sd.events.names = []
  SelfdriveD.update_atc_events(sd)
  return sd.events.names


def test_atc_lane_change_start_once():
  sd = make()
  left = log.LaneChangeDirection.left
  assert step(sd, state=LCS.preLaneChange, direction=left, atc=True, atc_type="atc left") == []
  assert step(sd, state=LCS.laneChangeStarting, direction=left, atc=True, atc_type="atc left") == [EventName.audioLaneChange]
  assert step(sd, state=LCS.laneChangeStarting, direction=left, atc=True, atc_type="atc left") == []


def test_driver_lane_change_is_silent():
  sd = make()
  right = log.LaneChangeDirection.right
  step(sd, state=LCS.preLaneChange, direction=right, atc_type="atc right")
  assert step(sd, state=LCS.laneChangeStarting, direction=right, atc=False, atc_type="atc right") == []


def test_turn_start():
  sd = make()
  assert step(sd, atc_type="fork right") == []
  assert step(sd, atc_type="turn right") == [EventName.audioTurn]
  assert step(sd, atc_type="turn right") == []
  assert step(sd, atc_type="none") == []
  assert step(sd, atc_type="turn left prepare") == []


def test_turn_taken_back_off_the_route():
  sd = make()
  step(sd, atc_type="atc right")
  assert step(sd, atc_type="turn right") == [EventName.audioTurn]
  assert step(sd, atc_type="turn right canceled") == [EventName.s20TurnOffRoute]
  shown = [step(sd, atc_type="turn right canceled") for _ in range(500)]
  assert 390 <= sum(EventName.s20TurnOffRoute in names for names in shown) <= 400  # 4 s, once
  assert step(sd, atc_type="turn right") == []  # asked for again without the voice
  sd.enabled = False
  step(sd, atc_type="none")
  assert step(sd, atc_type="turn right canceled") == []


def test_fork_canceled_by_the_driver_has_no_route_alert():
  sd = make()
  step(sd, atc_type="fork right")
  assert step(sd, atc_type="fork right canceled") == []
