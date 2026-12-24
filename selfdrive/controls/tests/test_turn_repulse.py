"""The turn desire told to the model again while it waits (turn_repulse.py)"""
import numpy as np
import pytest

from cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.desire_lib.turn_repulse import TURN_REPULSE_TIME, TurnRepulse

NONE, LEFT, RIGHT = log.Desire.none, log.Desire.turnLeft, log.Desire.turnRight
LANE = log.Desire.laneChangeLeft
PERIOD = round(TURN_REPULSE_TIME / DT_MDL)


def pulses(frames):
  """the frames the model takes a pulse in, as driving_model.py: a desire that was not there in the frame before"""
  repulse, last, out = TurnRepulse(), NONE, []
  for i, (desire, prob, angle) in enumerate(frames):
    sent = repulse.update(desire, prob, angle)
    assert sent in (desire, NONE)
    if sent != last and sent != NONE:
      out.append(i)
    last = sent
  return out


@pytest.mark.parametrize("turn", [LEFT, RIGHT])
def test_told_again_every_4_s_while_the_model_does_not_expect_it(turn):
  p = pulses([(turn, 0., 0.)] * (PERIOD * 3 + 10))
  assert len(p) == 4 and p[0] == 0
  assert all(abs(d - PERIOD) <= 2 for d in np.diff(p))


def test_once_while_the_model_expects_the_turn():
  assert pulses([(LEFT, 1., 0.)] * PERIOD * 5) == [0]


def test_again_as_soon_as_it_forgets():
  p = pulses([(LEFT, 1., 0.)] * PERIOD * 2 + [(LEFT, .1, 0.)] * 10)
  assert len(p) == 2 and p[0] == 0 and 0 < p[1] - PERIOD * 2 <= 2


def test_not_after_the_wheel_was_turned():
  # the lamp is still on after the turn: never another one
  assert pulses([(LEFT, 1., 0.)] * 20 + [(LEFT, 1., 120.)] * 40 + [(LEFT, 0., 5.)] * PERIOD * 3) == [0]
  # a new turn signal counts again
  n = PERIOD + 10
  assert len(pulses([(LEFT, 0., 120.)] * n + [(NONE, 0., 0.)] * 5 + [(LEFT, 0., 0.)] * n)) == 3
  assert len(pulses([(LEFT, 0., 120.)] * n + [(RIGHT, 0., 0.)] * n)) == 3


@pytest.mark.parametrize("desire", [NONE, LANE, log.Desire.keepRight])
def test_every_other_desire_as_it_is(desire):
  repulse = TurnRepulse()
  assert all(repulse.update(desire, 0., 0.) == desire for _ in range(PERIOD * 3))
