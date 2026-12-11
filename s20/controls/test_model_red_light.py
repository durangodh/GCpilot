from types import SimpleNamespace as NS

import numpy as np

from s20.controls.signal_stop import ModelRedLight, DT_MDL


def _model(stop_x=None, speed=15.0):
  t = np.linspace(0, 10, 33)
  if stop_x is None:
    x, v = speed * t, np.full(33, speed)
  else:
    x = np.minimum(speed * t, stop_x)
    v = np.where(speed * t < stop_x, speed * np.maximum(0.0, 1 - t / 6), 0.0)
  return NS(position=NS(x=list(x), y=[0.0] * 33), velocity=NS(x=list(v)))


CS = NS(vEgo=15.0, aEgo=0.0)
NO_LEAD = NS(status=False, dRel=0.0)


def test_red_plan_is_red_and_held():
  r = ModelRedLight()
  assert r.update(CS, NO_LEAD, _model(stop_x=60.0), 20.0)
  # the plan goes on: still held for HOLD_S, then not
  frames = int(round(ModelRedLight.HOLD_S / DT_MDL))
  held = [r.update(CS, NO_LEAD, _model(), 20.0) for _ in range(frames + 15)]
  assert held[0] and not held[-1]


def test_go_plan_is_not_red():
  r = ModelRedLight()
  assert not any(r.update(CS, NO_LEAD, _model(), 20.0) for _ in range(20))


def test_stop_behind_a_lead_is_not_red():
  r = ModelRedLight()
  lead = NS(status=True, dRel=40.0)
  assert not r.update(CS, lead, _model(stop_x=38.0), 20.0)
