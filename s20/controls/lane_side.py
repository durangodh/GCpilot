"""
Is there a lane to change into on one side (phone ROM lane change, selfdrive/controls/lib/desire_helper.py).

  room     from the model: at the T_IDXS 1.0 point, the distance from the ego lane line on that side to the outer lane line
           (lane width) and to the road edge. The side has room when the lane width, averaged over 1 s, is over 2.5 m,
           or the road edge is over 2.5 m away (also at the 2.0 point), each held for 0.2 s (ExistCounter).
  BSD      the blind spot warning on that side, held 2 s after it goes off.
  available  room and no BSD.

The lane colour (yellow line) needs the CAN FD camera's lane info, which the DH (CAN) does not have, so it is not used.
"""
from collections import deque

import numpy as np

from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants

MIN_LANE_WIDTH = 2.5   # m
BSD_HOLD_S = 2.0


class ExistCounter:
  """counts up while the flag holds for `sustain_sec`, down while it is off for as long"""
  def __init__(self, sustain_sec: float = 0.2):
    self.counter = 0
    self.true_count = 0
    self.false_count = 0
    self.threshold = int(sustain_sec / DT_MDL)

  def update(self, exist_flag: bool) -> int:
    if exist_flag:
      self.true_count += 1
      self.false_count = 0
      if self.true_count >= self.threshold:
        self.counter = max(self.counter + 1, 1)
    else:
      self.false_count += 1
      self.true_count = 0
      if self.false_count >= self.threshold:
        self.counter = min(self.counter - 1, -1)
    return self.counter


def lane_width(lane, current_lane, road_edge):
  """-> (room: min(lane width, edge distance), edge distance, edge distance at the 2.0 point)"""
  t = 1.0
  current_y = np.interp(t, ModelConstants.T_IDXS, current_lane.y)
  distance_to_lane = abs(current_y - np.interp(t, ModelConstants.T_IDXS, lane.y))
  distance_to_edge = abs(current_y - np.interp(t, ModelConstants.T_IDXS, road_edge.y))
  distance_to_edge_far = abs(current_y - np.interp(2.0, ModelConstants.T_IDXS, road_edge.y))
  return min(distance_to_lane, distance_to_edge), distance_to_edge, distance_to_edge_far


class LaneSide:
  def __init__(self):
    self.width_queue = deque(maxlen=int(1.0 / DT_MDL))
    self.width_sum = 0.0
    self.lane_width = 0.0
    self.dist_to_edge = 0.0
    self.dist_to_edge_far = 0.0
    self.lane_width_count = ExistCounter(0.2)
    self.edge_count = ExistCounter(0.2)
    self.lane_available = False
    self.edge_available = False
    self.bsd_hold_counter = 0
    self.available_geom = False
    self.available = False
    self.available_last = False
    self.released = False   # available again this frame (BSD gone, lane opened)

  def update(self, lane_outer, lane_current, road_edge, blindspot: bool):
    if lane_outer is None:
      w, edge, edge_far = 0.0, 0.0, 0.0
    else:
      w, edge, edge_far = lane_width(lane_outer, lane_current, road_edge)
    if len(self.width_queue) == self.width_queue.maxlen:
      self.width_sum -= self.width_queue.popleft()
    self.width_queue.append(w)
    self.width_sum += w
    self.lane_width = self.width_sum / len(self.width_queue)
    self.dist_to_edge, self.dist_to_edge_far = float(edge), float(edge_far)

    self.lane_width_count.update(self.lane_width > MIN_LANE_WIDTH)
    self.edge_count.update(self.dist_to_edge > MIN_LANE_WIDTH)
    available_count = int(0.2 / DT_MDL)
    self.lane_available = self.lane_width_count.counter > available_count
    self.edge_available = self.edge_count.counter > available_count and self.dist_to_edge_far > MIN_LANE_WIDTH

    if blindspot:
      self.bsd_hold_counter = int(BSD_HOLD_S / DT_MDL)
    else:
      self.bsd_hold_counter = max(0, self.bsd_hold_counter - 1)

    # no model output: the geometry is unknown, it does not block (BSD still does)
    self.available_geom = (self.lane_available or self.edge_available) if lane_outer is not None else True
    self.available = self.available_geom and not self.bsd_active
    self.released = self.available and not self.available_last
    self.available_last = self.available

  @property
  def bsd_active(self) -> bool:
    return self.bsd_hold_counter > 0


class LaneSides:
  """both sides from modelV2 (laneLines 0..3 outer left .. outer right, roadEdges left / right)"""
  def __init__(self):
    self.left, self.right = LaneSide(), LaneSide()

  def update(self, model_data, carstate):
    try:
      lines, edges = model_data.laneLines, model_data.roadEdges
      ok = len(lines) == 4 and len(edges) == 2 and all(len(x.y) == len(ModelConstants.T_IDXS) for x in list(lines) + list(edges))
    except (AttributeError, TypeError):
      ok = False
    if ok:
      self.left.update(lines[0], lines[1], edges[0], carstate.leftBlindspot)
      self.right.update(lines[3], lines[2], edges[1], carstate.rightBlindspot)
    else:
      self.left.update(None, None, None, carstate.leftBlindspot)
      self.right.update(None, None, None, carstate.rightBlindspot)
