"""comma's alerts for the big model (selfdrive/modeld/big_model.py), with the real selfdrived, params and messages"""
import time

import cereal.messaging as messaging
import pytest
from cereal import car, log
from opendbc.car.car_helpers import get_demo_car_params

from openpilot.common.params import Params
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD

EventName = log.OnroadEvent.EventName


class Drive:
  def __init__(self):
    self.params = Params()
    for key in ("BigModelLoading", "BigModelActive"):
      self.params.remove(key)
    self.sd = SelfdriveD(get_demo_car_params())
    self.sd.initialized = True
    self.pm = messaging.PubMaster(['modelV2'])
    for _ in range(50):  # until the messages arrive
      self.step()
      if self.sd.sm.seen['modelV2']:
        break

  def step(self, loading=None, active=None, model=True, enabled=False):
    # what params_thread reads
    for key, value in (("BigModelLoading", loading), ("BigModelActive", active)):
      if value is None:
        self.params.remove(key)
      else:
        self.params.put_bool(key, value)
    self.sd.big_model_loading = self.params.get_bool("BigModelLoading")
    self.sd.big_model_active = self.params.get("BigModelActive")
    self.sd.enabled = enabled
    if model:
      self.pm.send('modelV2', messaging.new_message('modelV2', valid=True))
      time.sleep(.02)
    sm = self.sd.sm
    sm.update(0)
    for s in ['pandaStates', *self.sd.camera_packets]:  # so that only the messages still missing are the problem
      sm.alive[s] = sm.valid[s] = sm.freq_ok[s] = True
    self.sd.update_events(car.CarState.new_message(canValid=True))
    return self.sd.events


@pytest.fixture
def drive():
  d = Drive()
  yield d
  for key in ("BigModelLoading", "BigModelActive"):
    d.params.remove(key)


def big(events):
  return [e for e in events.names if e in (EventName.bigModelLoading, EventName.bigModelFailed)]


def test_not_used(drive):
  # nothing changes: missing messages are a communication issue at once
  events = drive.step()
  assert not big(events)
  assert EventName.commIssue in events.names


def test_loading_blocks_engaging_only(drive):
  events = drive.step(loading=True, model=False)
  assert big(events) == [EventName.bigModelLoading] and events.contains(ET.NO_ENTRY)
  assert EventName.commIssue not in events.names and EventName.posenetInvalid not in events.names
  # loaded: 5 s for what follows modelV2 to catch up
  events = drive.step(loading=False, active=True)
  assert not big(events) and EventName.commIssue not in events.names
  drive.sd.big_model_ready_t -= 5
  assert EventName.commIssue in drive.step(loading=False, active=True).names


def test_failure_while_engaged_soft_disables(drive):
  drive.step(active=True, enabled=True)
  for _ in range(3):  # until it is disengaged
    events = drive.step(active=False, enabled=True)
    assert EventName.bigModelFailed in events.names and events.contains(ET.SOFT_DISABLE)
  # then the small model can be engaged
  assert not big(drive.step(active=False))
  assert not big(drive.step(active=False, enabled=True))


def test_failure_while_not_engaged_shows_once(drive):
  drive.step(active=True)
  events = drive.step(active=False)
  assert big(events) == [EventName.bigModelFailed] and events.contains(ET.PERMANENT)
  assert not big(drive.step(active=False))


def test_model_silent_while_engaged(drive):
  drive.step(active=True, enabled=True)
  time.sleep(.6)
  events = drive.step(active=True, model=False, enabled=True)
  assert EventName.bigModelFailed in events.names
