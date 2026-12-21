from types import SimpleNamespace as NS

from s20.glb.model_lamp import ModelObservation, allowed


def car(**kw):
  base = dict(canValid=True, gearShifter='drive', trailerConnected=False, steerFaultTemporary=False,
              steerFaultPermanent=False, blinkerLever=0, vEgo=5.0, leftBlinker=False, rightBlinker=False,
              standstill=False)
  base.update(kw)
  return NS(**base)


def meta(direction='right', stamp=10.0, source='model_turn', mask=2):
  return NS(observedIndicator=direction, observedIndicatorMonoTime=int(stamp * 1e9), observedIndicatorSource=source,
            indicatorIsolationMask=mask, laneChangeState='off')


def model(m):
  return NS(meta=m)


CC = NS(latActive=True)


def test_allowed_turn_from_10_kph_without_blinkers():
  m = model(meta())
  assert allowed(car(vEgo=11 / 3.6), CC, m, 'model_turn', 10.0)
  assert not allowed(car(vEgo=9 / 3.6), CC, m, 'model_turn', 10.0)
  assert not allowed(car(rightBlinker=True), CC, m, 'model_turn', 10.0)
  assert not allowed(car(), NS(latActive=False), m, 'model_turn', 10.0)
  assert not allowed(car(gearShifter='reverse'), CC, m, 'model_turn', 10.0)
  # an owned lamp: our own lamp on and a stop keep it
  assert allowed(car(rightBlinker=True, vEgo=0.0, standstill=True), CC, m, 'model_turn', 10.0, holding=True)


def test_one_fresh_isolated_edge_owns_until_the_observation_ends():
  saved = []
  obs = ModelObservation(record=saved.append)
  assert obs.update(9.95, meta(stamp=9.0), allowed=True, busy=False) == (0, '')   # first read: no edge
  assert obs.update(10.05, meta(stamp=10.0), allowed=True, busy=False) == (1, 'model_turn')
  assert saved == [{'time': 10.0, 'direction': 2}]
  assert obs.update(10.5, meta(stamp=10.0), allowed=True, busy=False) == (1, 'model_turn')
  assert obs.update(11.2, meta(stamp=10.0), allowed=True, busy=False) == (1, 'model_turn')
  assert saved[-1]['time'] == 11.2   # the journal kept fresh while it owns the lamp
  assert obs.update(11.3, meta(direction='none', stamp=10.0, mask=2), allowed=True, busy=False) == (0, '')


def test_no_edge_without_isolation_stale_or_busy():
  for kw, busy in ((dict(mask=0), False), (dict(), True)):
    obs = ModelObservation(record=lambda v: None)
    obs.update(9.95, meta(stamp=9.0), allowed=True, busy=False)
    assert obs.update(10.05, meta(stamp=10.0, **kw), allowed=True, busy=busy) == (0, '')
  obs = ModelObservation(record=lambda v: None)
  obs.update(9.95, meta(stamp=9.0), allowed=True, busy=False)
  assert obs.update(10.5, meta(stamp=10.0), allowed=True, busy=False) == (0, '')   # 0.5 s old: not fresh


def test_left_lane_prediction_and_journal_failure():
  obs = ModelObservation(record=lambda v: None)
  obs.update(9.95, meta(stamp=9.0), allowed=True, busy=False)
  assert obs.update(10.05, meta('left', 10.0, 'model_desire', 1), allowed=True, busy=False) == (-1, 'model_desire')

  def fail(v):
    raise OSError
  obs = ModelObservation(record=fail)
  obs.update(9.95, meta(stamp=9.0), allowed=True, busy=False)
  assert obs.update(10.05, meta(stamp=10.0), allowed=True, busy=False) == (0, '')
