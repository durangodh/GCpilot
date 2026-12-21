"""The reference's model desire lamp (ModelDesireIndicator) for the ESP32 blinker.

The lane change helper in modeld (the reference's desire_lib/indicator_observer.py ModelIndicator) watches the
model: a turn it already drives ('model_turn', from 10 km/h) or a lane change it predicts toward an admitted
side ('model_desire', from 30 km/h). It publishes the side on modelV2.meta.observedIndicator and keeps that
lamp out of its own blinker reading (indicatorIsolationMask), so our lamp never asks for a lane change.

allowed() and ModelObservation are the reference's tools/jetlink/blink_observation.py allowed() and
ObservationSignals, with its blink_boundary.py BoundaryEvents edge read, for the model sources only; the
ownership journal is the file the helper reads back (RUNTIME/boundary-indicator.json). The lamp itself goes out
through this ROM's ESP32 path (s20/glb/bcan_blinker.py) instead of the reference's Bluetooth device.
"""
import json
import math
import os

from openpilot.selfdrive.carrot.bluetooth.model import RUNTIME
from openpilot.selfdrive.controls.lib.desire_lib.boundary_lane import adjacent_lane

JOURNAL = RUNTIME / 'boundary-indicator.json'
SOURCES = ('model_turn', 'model_desire')
DIRECTION = {'left': 1, 'right': 2}


def allowed(cs, cc, md, source, now, holding=False):
  """the reference's allowed() for the model sources (the lever exception needs its tap echo: the DH reports
  no lever position, so a lever position always refuses here)"""
  try:
    stopped_hold = holding and getattr(cs, 'standstill', False) and abs(cs.vEgo) < .1
    if (not cs.canValid or str(cs.gearShifter) != 'drive' or cs.trailerConnected or
        cs.steerFaultTemporary or cs.steerFaultPermanent or cs.blinkerLever or
        not math.isfinite(cs.vEgo) or cs.vEgo < 0 and not stopped_hold):
      return False
    if not cc.latActive:
      return False
    if holding:
      return True
    direction = DIRECTION.get(str(md.meta.observedIndicator), 0)
    minimum_speed = 10/3.6 if source == 'model_turn' else 30/3.6
    return (direction != 0 and not cs.leftBlinker and not cs.rightBlinker and cs.vEgo >= minimum_speed and
            str(md.meta.laneChangeState) in ('off', 'preLaneChange') and
            (source == 'model_turn' or adjacent_lane(cs, md, direction, now)))
  except (AttributeError, TypeError, ValueError):
    return False


def record_journal(value, path=JOURNAL):
  path.parent.mkdir(parents=True, exist_ok=True)
  temporary = path.with_name(path.name + '.tmp')
  with open(temporary, 'w') as f:
    json.dump(value, f)
  os.replace(temporary, path)


class ModelObservation:
  """update() -> (side, source): side -1 left / 1 right / 0 none while a model observation owns the lamp"""
  def __init__(self, record=record_journal):
    self.record = record
    self.last = None
    self.journal = {}
    self.owned = None
    self.saved_at = 0.
    self.reason = 'idle'

  def _edge(self, now, direction, stamp, allowed):
    """the reference's BoundaryEvents.read: one fresh edge, journalled before any lamp"""
    previous, self.last = self.last, stamp
    if (previous is None or stamp == previous or direction not in (1, 2) or not allowed or
        type(stamp) not in (int, float) or not math.isfinite(stamp) or not 0 <= now - stamp < 0.2):
      return False
    try:
      prior_time = self.journal.get('time')
      prior_mask = self.journal.get('mask', self.journal.get('direction'))
      mask = direction
      if (type(prior_time) in (int, float) and math.isfinite(prior_time) and 0 <= stamp-prior_time < 20 and
          type(prior_mask) is int and prior_mask in (1, 2, 3)):
        mask |= prior_mask
      value = {'time': stamp, 'direction': direction}
      if mask != direction:
        value['mask'] = mask
      self.record(value)
      self.journal = value
    except OSError:
      return False
    return True

  def update(self, now, meta, *, allowed, busy):
    """the reference's ObservationSignals.update; allowed: allowed() with holding = an owned lamp"""
    direction = DIRECTION.get(str(getattr(meta, 'observedIndicator', 'none')), 0)
    stamp = getattr(meta, 'observedIndicatorMonoTime', 0)/1e9
    source = str(getattr(meta, 'observedIndicatorSource', ''))
    isolated = getattr(meta, 'indicatorIsolationMask', 0) & direction
    edge = self._edge(now, direction, stamp, allowed and not busy and bool(isolated) and source in SOURCES)
    if self.owned and (not allowed or busy or not direction or not isolated or
                       (stamp, direction) != self.owned[:2] or not 0 <= now-stamp < 30):
      self.owned = None
    if edge:
      self.owned = (stamp, direction, source)
      self.saved_at = now
    if self.owned and now-self.saved_at >= 1.:
      value = {'time': now, 'direction': direction, 'mask': self.journal.get('mask', direction) | direction}
      try:
        self.record(value)
      except OSError:
        self.owned = None
      else:
        self.journal, self.saved_at = value, now
    self.reason = self.owned[2] if self.owned else 'idle'
    if not self.owned:
      return 0, ''
    return (-1 if self.owned[1] == 1 else 1), self.owned[2]
