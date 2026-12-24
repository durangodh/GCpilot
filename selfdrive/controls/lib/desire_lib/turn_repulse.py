"""The turn desire told to the model again while it waits (upstream K-model branch, 19431d7).

The model takes a desire as a pulse at its start and forgets it in a few seconds: a turn signal put on well before the
light turns green was gone by the time of the turn. While the turn desire lasts and the model does not expect a turn,
it is left out for one frame every TURN_REPULSE_TIME, which makes the next frame a new pulse.
Not once the wheel has been turned for it: the turn desire here lasts until the lamp is off, and a pulse at the end of
the turn would ask for another one.
"""
from cereal import log
from openpilot.common.realtime import DT_MDL

TURN_REPULSE_TIME = 4.0  # s
TURN_PROB_MIN = 0.25     # the model expects a turn
TURNED_ANGLE = 45.0      # deg, the wheel is turned for it


class TurnRepulse:
  def __init__(self, dt=DT_MDL):
    self.dt = dt
    self.turn = log.Desire.none
    self.timer = 0.0
    self.turned = False

  def update(self, desire, turn_prob, steering_angle):
    """the desire for the model"""
    turn = desire if desire in (log.Desire.turnLeft, log.Desire.turnRight) else log.Desire.none
    if turn == log.Desire.none or turn != self.turn:
      self.turn, self.timer, self.turned = turn, 0.0, False
      return desire
    self.turned = self.turned or abs(steering_angle) > TURNED_ANGLE
    self.timer += self.dt
    if self.timer >= TURN_REPULSE_TIME and turn_prob < TURN_PROB_MIN and not self.turned:
      self.timer = 0.0
      return log.Desire.none
    return desire
