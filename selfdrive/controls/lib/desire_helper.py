"""What the driving model is asked for: a lane change or a turn, by the driver's blinker, the remote's lane button and the auto
turn control (gcMan.atcType, s20/navi/atc.py).

The lamp the auto turn control asks for is lit by the ESP32 (s20/glb/modeld_hook.py) once its turn or lane change runs, and comes back
as the driver's blinker. It is told from the driver's (own_lamp): else its last flashes would ask for another turn or lane change.
"""
from cereal import log
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.common.ref_params import RefParams as Params
from openpilot.selfdrive.controls.lib.desire_lib.atc_gap import front_clear
from openpilot.selfdrive.controls.lib.desire_lib.constants import (
  LaneChangeState, LaneChangeDirection, TurnDirection, LANE_CHANGE_SPEED_MIN, LANE_CHANGE_TIME_MAX,
  BLINKER_NONE, BLINKER_LEFT, BLINKER_RIGHT, DESIRES, TURN_DESIRES)
from openpilot.selfdrive.controls.lib.desire_lib.maneuver_classifier import classify_maneuver_type
from openpilot.selfdrive.controls.lib.desire_lib.side_state import SideState
from openpilot.selfdrive.controls.lib.desire_lib.turn_repulse import TurnRepulse

TURN_FIRST_M = 40.  # m to a turn: from there on it waits for the turn and begins no lane change
OWN_LAMP_S = 4.0  # the ESP32 lamp may be on for so long after the turn or lane change; later it is the driver's
OWN_LAMP_LAG_S = 1.0  # and comes on within so long: dark after that, it is over
REMOTE_S = 0.2  # a press of the remote's lane button asks for so long
ATC_TURNS = ("turn left", "turn right")
ATC_LANES = ("fork left", "fork right", "atc left", "atc right")
WAITING = (LaneChangeState.off, LaneChangeState.preLaneChange)
RUNNING = (LaneChangeState.laneChangeStarting, LaneChangeState.laneChangeFinishing)


class DesireHelper:
  def __init__(self, remote=None):
    self.params = Params()
    self.remote = remote  # .read(allowed) -> "laneLeft" / "laneRight" once per press (modeld_hook.RemoteLaneReader), or None
    self.frame = 0

    self.lane_change_state = LaneChangeState.off
    self.lane_change_direction = LaneChangeDirection.none
    self.lane_change_timer = 0.0
    self.lane_change_ll_prob = 1.0
    self.lane_change_delay = 0.0
    self.maneuver_type = "none"  # "none" / "turn" / "lane_change"
    self.turn_direction = TurnDirection.none
    self.turn_desire_state = False  # the model expects a turn
    self.turn_disable_count = 0
    self.desire = log.Desire.none
    self.model_desire = log.Desire.none  # the desire as the model gets it (turn_repulse.py)
    self.turn_repulse = TurnRepulse()

    self.left = SideState("left")
    self.right = SideState("right")
    self.lane_change_available_left = False
    self.lane_change_available_right = False

    self.driver_blinker_state = BLINKER_NONE
    self.own_lamp_s = {BLINKER_LEFT: 0.0, BLINKER_RIGHT: 0.0}  # how long a lamp still counts as the one that the auto turn control asked for
    self.blinker_ignore = False  # taken back by the driver's steering, until the lamp is dark
    self.remote_blinker_state = BLINKER_NONE
    self.remote_count = 0
    self.atc_type = ""
    self.atc_active = 0  # 0 none, 1 the auto turn control asks, 2 the driver's lamp or steering is against it
    self.atc_from_route = False  # the route asks now, not the remote
    self.atc_lane_change = False  # the lane change that runs is the auto turn control's
    self.driver_waits = False  # the driver asked for the lane change that waits; his lamp may have gone out since
    self.atc_lamp_conflict = BLINKER_NONE
    self.unverified_lamp = BLINKER_NONE  # a lamp against the auto turn control changes lanes only with the driver's steering

    self.auto_lane_change_enable = False  # in the last lane: one that opens beside it starts the change
    self.next_lane_change = False  # the blinker is still on after a change: another one only with the driver's steering
    self.prev_desire_enabled = False
    self.desireLog = ""

    self.laneChangeNeedTorque = 0
    self.laneChangeBsd = 0
    self.laneChangeDelay = 0.0
    # the lowest lane change speed: by the driver (lever, remote) and by the auto turn control (km/h params)
    self.laneChangeSpeedMin = LANE_CHANGE_SPEED_MIN
    self.atcLaneChangeSpeedMin = LANE_CHANGE_SPEED_MIN

  def _read_params(self):
    self.laneChangeNeedTorque = self.params.get_int("LaneChangeNeedTorque")
    self.laneChangeBsd = self.params.get_int("LaneChangeBsd")
    self.laneChangeDelay = self.params.get_float("LaneChangeDelay") * 0.1
    self.laneChangeSpeedMin = self.params.get_int("LaneChangeSpeedMin") * CV.KPH_TO_MS
    self.atcLaneChangeSpeedMin = self.params.get_int("AtcLaneChangeSpeedMin") * CV.KPH_TO_MS

  def _check_model_turn(self, modeldata, carstate):
    desire_state, rate = modeldata.meta.desireState, modeldata.orientationRate.z
    self.turn_desire_state = (desire_state[1] + desire_state[2]) > 0.1
    # the wheel is far round and the path straightens: this turn is done, the lamp may stay on
    if self.maneuver_type == "turn" and abs(carstate.steeringAngleDeg) > 80 and abs(rate[15]) < abs(rate[5]):
      self.turn_disable_count = int(10.0 / DT_MDL)
    else:
      self.turn_disable_count = max(0, self.turn_disable_count - 1)

  def _update_driver_blinker(self, carstate):
    """(lamp, changed, whether it asks for anything)"""
    st = carstate.leftBlinker * BLINKER_LEFT + carstate.rightBlinker * BLINKER_RIGHT
    for lamp, left_s in self.own_lamp_s.items():  # each side its own: the last turn's is still on as the next one begins
      over = st != lamp and left_s < OWN_LAMP_S - OWN_LAMP_LAG_S
      self.own_lamp_s[lamp] = 0.0 if over else max(0.0, left_s - DT_MDL)
    if self.own_lamp_s.get(st, 0.0) > 0.0:
      st = BLINKER_NONE
    changed = st != self.driver_blinker_state
    self.driver_blinker_state = st
    return st, changed, st in (BLINKER_LEFT, BLINKER_RIGHT) and self.laneChangeNeedTorque >= 0

  def _update_atc_blinker(self, atc_type, driver_st, remote):
    """(side, whether it asks) of the remote's button or else the auto turn control"""
    st = BLINKER_NONE
    self.atc_from_route = False
    if self.remote_count > 0:
      st = self.remote_blinker_state
    elif remote in ("laneLeft", "laneRight"):
      self.remote_count = int(REMOTE_S / DT_MDL)
      st = self.remote_blinker_state = BLINKER_LEFT if remote == "laneLeft" else BLINKER_RIGHT
    elif atc_type in ATC_TURNS + ATC_LANES:
      if self.atc_active != 2:
        st = BLINKER_LEFT if atc_type.endswith("left") else BLINKER_RIGHT
        self.atc_from_route = True
        self.atc_active = 1
        if atc_type in ATC_TURNS:
          self.blinker_ignore = False
    elif not (self.atc_active == 2 and atc_type.endswith(" canceled")):  # what the driver took back stays so when it is asked for again
      self.atc_active = 0

    self.atc_lamp_conflict = BLINKER_NONE
    if driver_st != BLINKER_NONE and st != BLINKER_NONE and driver_st != st:
      st = BLINKER_NONE
      self.atc_active = 2
      if self.remote_count == 0:
        self.atc_lamp_conflict = driver_st
    if driver_st == BLINKER_NONE:
      self.blinker_ignore = False
    if self.blinker_ignore:
      st = BLINKER_NONE
    enabled = st != BLINKER_NONE and self.atc_type == atc_type  # not in the frame of a new one
    self.atc_type = atc_type
    return st, enabled

  def _process_sides(self, carstate, modeldata, radarState):
    ignore_bsd = self.laneChangeBsd < 0
    lines, probs, edges = modeldata.laneLines, modeldata.laneLineProbs, modeldata.roadEdges
    self.left.update_lane_geometry(lines[0], probs[0], lines[1], edges[0], cur_prob=probs[1])
    self.right.update_lane_geometry(lines[3], probs[3], lines[2], edges[1], cur_prob=probs[2])
    self.left.update_obstacles(carstate.vEgo, radarState.leadLeft, carstate.leftBlindspot, ignore_bsd,
                               bsd_hold_sec=2.0, radar_objects=radarState.leadsLeft)
    self.right.update_obstacles(carstate.vEgo, radarState.leadRight, carstate.rightBlindspot, ignore_bsd,
                                bsd_hold_sec=2.0, radar_objects=radarState.leadsRight)
    for side in (self.left, self.right):
      side.compute_lane_change_available(ignore_bsd=ignore_bsd)
      side.update_triggers()
    self.lane_change_available_left = self.left.lane_change_available
    self.lane_change_available_right = self.right.lane_change_available

  @staticmethod
  def _is_last_lane(side: SideState) -> bool:
    return side.lane_exist_count.counter <= 0 and not side.lane_change_available_geom

  def update(self, carstate, modeldata, lateral_active, lane_change_prob, gcMan, radarState, atc_valid=True):
    self.frame += 1
    if self.frame % 100 == 0:
      self._read_params()
    self.remote_count = max(0, self.remote_count - 1)
    self.lane_change_delay = max(0.0, self.lane_change_delay - DT_MDL)
    prev_state = self.lane_change_state
    self._process_sides(carstate, modeldata, radarState)
    self._check_model_turn(modeldata, carstate)

    driver_st, driver_changed, driver_enabled = self._update_driver_blinker(carstate)
    below_speed = carstate.vEgo < self.laneChangeSpeedMin
    remote = self.remote.read(allowed=lateral_active and carstate.canValid and not below_speed) if self.remote is not None else None
    atc_st, atc_enabled = self._update_atc_blinker(gcMan.atcType if atc_valid else "none", driver_st, remote)
    if driver_st != self.unverified_lamp:
      self.unverified_lamp = BLINKER_NONE
    if self.atc_lamp_conflict != BLINKER_NONE:
      self.unverified_lamp = self.atc_lamp_conflict

    desire_enabled = driver_enabled or atc_enabled
    blinker_state = driver_st if driver_enabled else atc_st
    if atc_enabled and not driver_enabled and self.atc_from_route:
      below_speed = carstate.vEgo < self.atcLaneChangeSpeedMin
    side = {BLINKER_LEFT: self.left, BLINKER_RIGHT: self.right}.get(blinker_state)
    toward = (carstate.steeringTorque > 0) if blinker_state == BLINKER_LEFT else (carstate.steeringTorque < 0)
    torque_applied = carstate.steeringPressed and toward
    atc_lane = atc_enabled and self.atc_type in ATC_LANES  # with the driver's blinker on the same side too
    atc_lane_only = atc_lane and not driver_enabled
    atc_left_only = atc_lane_only and self.atc_type in ("fork left", "atc left")  # the driver starts these

    self.driver_waits = self.lane_change_state == LaneChangeState.preLaneChange and (self.driver_waits or driver_enabled)
    atc_turn = atc_enabled and self.atc_from_route and self.atc_type in ATC_TURNS and not driver_enabled and not self.driver_waits
    turn_first = atc_turn and 0. <= gcMan.xDistToTurn <= TURN_FIRST_M

    # a lane that opens beside us, or the remote's button
    opened = False
    if desire_enabled and side is not None:
      if self.remote_count > 0:
        opened = side.lane_change_available
      else:
        opened = (self.auto_lane_change_enable and not atc_left_only and side.edge_available and
                  (side.lane_available_trigger or side.lane_appeared) and not side.side_object_detected and side.bsd_hold_counter == 0)
      self.desireLog = f"{side.name}:ALC={self.auto_lane_change_enable}, "
    else:
      self.auto_lane_change_enable = False
      self.next_lane_change = False

    # the driver steers against the auto turn control's lane change (its cue may say "canceled" already, and its side is gone)
    canceled = False
    if self.atc_lane_change and prev_state in RUNNING:
      left, right = (self.lane_change_direction == way for way in (LaneChangeDirection.left, LaneChangeDirection.right))
      canceled = (left and self.atc_type == "fork left canceled" or right and self.atc_type == "fork right canceled" or
                  carstate.steeringPressed and (left and carstate.steeringTorque < 0 or right and carstate.steeringTorque > 0))
    if canceled:
      self.atc_active = 2
      self.blinker_ignore = True
      self.next_lane_change = False
      self.lane_change_ll_prob = 1.0

    if canceled or not lateral_active or self.lane_change_timer > LANE_CHANGE_TIME_MAX:
      self.lane_change_state = LaneChangeState.off
      self.lane_change_direction = LaneChangeDirection.none
      self.turn_direction = TurnDirection.none
      self.maneuver_type = "none"
    else:
      new_type = "none"
      if desire_enabled and side is not None:
        new_type = classify_maneuver_type(blinker_state, carstate, side, self.turn_desire_state, self.atc_type, self.maneuver_type,
                                          atc_dist=float(gcMan.xDistToTurn))
        if atc_turn and new_type == "turn" and self.maneuver_type != "turn" and not self._clear_to_turn(carstate, side, radarState, toward):
          new_type = "lane_change"  # waits for whoever is beside us
      if self.maneuver_type == "lane_change" and new_type == "turn" and self.lane_change_state == LaneChangeState.laneChangeFinishing:
        self.maneuver_type = "turn"
        self.lane_change_state = LaneChangeState.off
      elif self.lane_change_state in WAITING:
        self.maneuver_type = new_type

      if desire_enabled and self.maneuver_type == "turn":
        self.lane_change_state = LaneChangeState.off
        if self.turn_disable_count > 0:
          self.turn_direction = TurnDirection.none
          self.lane_change_direction = LaneChangeDirection.none
        else:
          self.turn_direction = TurnDirection.turnLeft if blinker_state == BLINKER_LEFT else TurnDirection.turnRight
      else:
        self.turn_direction = TurnDirection.none
        self._update_lane_change(carstate, lane_change_prob, side, blinker_state, desire_enabled, below_speed, torque_applied,
                                 driver_enabled, driver_changed, atc_lane, atc_lane_only, atc_left_only, opened, turn_first)

    self.lane_change_timer = 0.0 if self.lane_change_state in WAITING else self.lane_change_timer + DT_MDL
    self.left.commit_last()
    self.right.commit_last()
    self.prev_desire_enabled = desire_enabled

    # steering the other way takes it back
    against = carstate.steeringPressed and (carstate.steeringTorque < 0 and blinker_state == BLINKER_LEFT or
                                            carstate.steeringTorque > 0 and blinker_state == BLINKER_RIGHT)
    if against and self.lane_change_state != LaneChangeState.off:
      self.lane_change_direction = LaneChangeDirection.none
      self.lane_change_state = LaneChangeState.off
      self.blinker_ignore = True
    if against and atc_turn and self.turn_direction != TurnDirection.none:
      self.turn_direction = TurnDirection.none
      self.lane_change_direction = LaneChangeDirection.none
      self.atc_active = 2  # not again for this turn

    if self.turn_direction != TurnDirection.none:
      self.desire = TURN_DESIRES[self.turn_direction]
      self.lane_change_direction = self.turn_direction
    else:
      self.desire = DESIRES[self.lane_change_direction][self.lane_change_state]

    # who began it, once: a route that asks for the same, or a lever let go, does not make it the auto turn control's
    if self.lane_change_state not in RUNNING:
      self.atc_lane_change = False
    elif prev_state not in RUNNING:
      self.atc_lane_change = bool(self.remote_count == 0 and atc_lane_only)

    if self.atc_active == 1 and (self.atc_lane_change or atc_turn and self.turn_direction != TurnDirection.none):
      self.own_lamp_s[BLINKER_LEFT if self.lane_change_direction == LaneChangeDirection.left else BLINKER_RIGHT] = OWN_LAMP_S

    expected = modeldata.meta.desireState
    self.model_desire = self.turn_repulse.update(self.desire, expected[1] + expected[2], carstate.steeringAngleDeg)
    return self.desire

  @staticmethod
  def _clear_to_turn(carstate, side, radarState, toward):
    """nobody beside us or close ahead on that side, and the driver does not steer the other way"""
    return (carstate.canValid and side.bsd_hold_counter == 0 and not side.side_object_detected and
            not (carstate.leftBlindspot if side.name == "left" else carstate.rightBlindspot) and
            not (carstate.steeringPressed and not toward) and front_clear(radarState, left=side.name == "left"))

  def _update_lane_change(self, carstate, lane_change_prob, side, blinker_state, desire_enabled, below_speed, torque_applied,
                          driver_enabled, driver_changed, atc_lane, atc_lane_only, atc_left_only, opened, turn_first):
    if self.lane_change_state == LaneChangeState.off:
      if desire_enabled and (not self.prev_desire_enabled or driver_enabled and driver_changed) and not below_speed and side is not None:
        self.lane_change_state = LaneChangeState.preLaneChange
        self.lane_change_ll_prob = 1.0
        self.lane_change_delay = self.laneChangeDelay
        self.auto_lane_change_enable = self._is_last_lane(side)
        self.next_lane_change = False

    elif self.lane_change_state == LaneChangeState.preLaneChange:
      if atc_lane_only and self._is_last_lane(side):
        self.auto_lane_change_enable = True  # stays: a lane that opens later may start it
      if side is None or not desire_enabled or below_speed:
        self.lane_change_state = LaneChangeState.off
        self.lane_change_direction = LaneChangeDirection.none
        return
      self.lane_change_direction = LaneChangeDirection.left if blinker_state == BLINKER_LEFT else LaneChangeDirection.right
      if not (turn_first and not torque_applied) and self._can_start(side, blinker_state, torque_applied, driver_enabled, atc_lane, atc_lane_only, atc_left_only, opened):
        self.lane_change_state = LaneChangeState.laneChangeStarting

    elif self.lane_change_state == LaneChangeState.laneChangeStarting:
      self.lane_change_ll_prob = max(self.lane_change_ll_prob - 2 * DT_MDL, 0.0)
      if lane_change_prob < 0.02 and self.lane_change_ll_prob < 0.01:
        self.lane_change_state = LaneChangeState.laneChangeFinishing

    elif self.lane_change_state == LaneChangeState.laneChangeFinishing:
      self.lane_change_ll_prob = min(self.lane_change_ll_prob + DT_MDL, 1.0)
      if self.lane_change_ll_prob > 0.99:
        self.lane_change_direction = LaneChangeDirection.none
        self.lane_change_state = LaneChangeState.preLaneChange if desire_enabled else LaneChangeState.off
        if desire_enabled:
          self.next_lane_change = True
          if atc_lane_only and not atc_left_only:
            self.auto_lane_change_enable = False  # the lane that opened may still be seen: only from the new last lane

  def _can_start(self, side, blinker_state, torque_applied, driver_enabled, atc_lane, atc_lane_only, atc_left_only, opened):
    bsd_active = side.bsd_hold_counter > 0 and self.laneChangeBsd >= 0
    clear = (side.lane_available or side.edge_available) and not side.side_object_detected and not bsd_active
    atc_release = (atc_lane and driver_enabled or atc_lane_only and opened and side.lane_change_available_geom) and clear
    # somebody beside us has gone: the driver's blinker, or the auto turn control in the last lane, may go on
    released = side.lane_change_available_released and (driver_enabled or self.auto_lane_change_enable)
    if not (side.lane_change_available_geom and self.lane_change_delay == 0 or released or atc_release):
      return False
    if bsd_active:
      return torque_applied and self.laneChangeBsd != 1
    if self.laneChangeNeedTorque > 0 or self.next_lane_change:
      return torque_applied
    if driver_enabled:
      return (side.lane_change_available or atc_release) and (torque_applied or self.unverified_lamp != blinker_state)
    return (side.lane_change_available or atc_release) and (torque_applied or not atc_left_only and (opened or released))
