"""comma's alerts for the big model (selfdrive/modeld/big_model.py), with the real selfdrived, params and messages"""
import time

import cereal.messaging as messaging
import pytest
from cereal import car, log
from opendbc.car.car_helpers import get_demo_car_params

from openpilot.common.params import Params
from openpilot.selfdrive.selfdrived.events import ET, EVENTS
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD

EventName = log.OnroadEvent.EventName


class Drive:
  def __init__(self):
    self.params = Params()
    self.params.remove("BigModelState")
    self.sd = SelfdriveD(get_demo_car_params())
    self.sd.initialized = True
    self.pm = messaging.PubMaster(['modelV2'])
    for _ in range(50):  # until the messages arrive
      self.step()
      if self.sd.sm.seen['modelV2']:
        break

  def step(self, state=None, model=True, enabled=False):
    self.sd.big_model_state = state  # what params_thread reads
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
  return Drive()


def big(events):
  return [e for e in events.names if e in (EventName.bigModelLoading, EventName.bigModelFailed)]


@pytest.mark.parametrize('state', [None, 'connecting', 'ready', 'off'])
def test_phone_model_drives(drive, state):
  # nothing changes with the Jetson away, connected or given up: missing messages are a communication issue at once
  for enabled in (False, True):
    events = drive.step(state, enabled=enabled)
    assert not big(events)
    assert EventName.commIssue in events.names


def test_switching_blocks_engaging_only(drive):
  drive.step('ready')
  events = drive.step('switching', model=False)
  assert big(events) == [EventName.bigModelLoading]
  assert list(EVENTS[EventName.bigModelLoading]) == [ET.NO_ENTRY]
  assert EventName.commIssue not in events.names and EventName.posenetInvalid not in events.names
  events = drive.step('driving')
  assert not big(events) and EventName.commIssue in events.names


def test_failure_while_switching(drive):
  drive.step('switching')
  events = drive.step('connecting')
  assert not big(events) and EventName.commIssue not in events.names
  drive.sd.big_model_change_t -= 5
  assert EventName.commIssue in drive.step('connecting').names


def test_failure_while_engaged_soft_disables(drive):
  drive.step('driving', enabled=True)
  for state in ('connecting', 'connecting', 'ready'):  # until it is disengaged
    events = drive.step(state, enabled=True)
    assert EventName.bigModelFailed in events.names and events.contains(ET.SOFT_DISABLE)
  # then the phone's model can be engaged
  assert not big(drive.step('ready'))
  assert not big(drive.step('ready', enabled=True))
  # and the Jetson comes back, with the same protection
  drive.step('switching')
  assert not big(drive.step('driving')) and not big(drive.step('driving', enabled=True))
  assert EventName.bigModelFailed in drive.step('off', enabled=True).names


def test_failure_while_not_engaged_shows_once(drive):
  drive.step('driving')
  events = drive.step('connecting')
  assert big(events) == [EventName.bigModelFailed] and events.contains(ET.PERMANENT)
  assert not big(drive.step('connecting'))


def test_modeld_restarts_while_engaged(drive):
  drive.step('driving', enabled=True)
  assert EventName.bigModelFailed in drive.step(None, enabled=True).names


def test_model_silent_while_engaged(drive):
  drive.step('driving', enabled=True)
  time.sleep(.6)
  events = drive.step('driving', model=False, enabled=True)
  assert EventName.bigModelFailed in events.names
