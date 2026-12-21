"""
modeld side of the reference lane change helper (selfdrive/controls/lib/desire_helper.py) on the phone ROM.

RemoteLaneReader: the HUD / Bluetooth remote's lane press (s20/glb/hud_remote.py LANE_FILE) as the helper's
'laneLeft' / 'laneRight' remote command, in place of the reference's own Bluetooth reader.

fill_blinker_bridge: s20Noo for the ESP32 blinker (s20/glb/bcan_blinker.py), the HUD and the alerts: the lamp the
auto turn control (ATC) asks for while it turns or changes lanes, taken from the helper's own state.
"""
from cereal import log

from s20.glb.hud_remote import RemoteLaneChangeSource

TurnDirection = log.Desire
LaneChangeState = log.LaneChangeState
LaneChangeDirection = log.LaneChangeDirection

ATC_TURN = {"turn left": -1, "turn right": 1}
ATC_LANE = {"fork left": -1, "atc left": -1, "fork right": 1, "atc right": 1}
# the ESP32 lamp for an ATC lane change only once it runs: the car reads the lamp back as the driver's blinker, and
# in preLaneChange that would start the lane change the reference leaves to the driver (left, "atc/fork left")
LANE_RUNNING = (LaneChangeState.laneChangeStarting, LaneChangeState.laneChangeFinishing)


class RemoteLaneReader:
  """read(allowed) -> 'laneLeft' / 'laneRight' once per press, else None (a press while not allowed is dropped)"""
  def __init__(self, source=None):
    self.source = source if source is not None else RemoteLaneChangeSource()
    self.prev = 0
    self.is_repeat = False

  def read(self, allowed=True, now=None):
    raw = self.source.poll()
    rising = raw != 0 and raw != self.prev
    self.prev = raw
    if not rising or not allowed:
      return None
    return 'laneLeft' if raw < 0 else 'laneRight'


def atc_lamp(dh):
  """(turn, lane): -1 left / 1 right / 0 for the ATC turn and the ATC lane change the helper runs now"""
  if dh.atc_active != 1:
    return 0, 0
  turn = ATC_TURN.get(dh.atc_type, 0)
  if turn and dh.desire not in (TurnDirection.turnLeft, TurnDirection.turnRight):
    turn = 0
  lane = ATC_LANE.get(dh.atc_type, 0)
  want = LaneChangeDirection.left if lane < 0 else LaneChangeDirection.right
  if lane and (dh.lane_change_state not in LANE_RUNNING or dh.lane_change_direction != want):
    lane = 0
  return turn, lane


def fill_blinker_bridge(msg, dh):
  """msg: s20Noo builder"""
  turn, lane = atc_lamp(dh)
  msg.active = dh.atc_active == 1
  msg.desire = int(dh.desire)
  msg.nooTurnDirection = turn
  msg.nooLaneChangeDirection = lane
  msg.nooLaneChangeReason = str(dh.atc_type or "")
  msg.nooDriverCancel = dh.atc_active == 2
