# s20: g_blinker selfdrive/controls/lib/tests/test_lane_count.py copied verbatim; only imports, file paths and master enum names (log.LateralPlan.X -> log.X) changed; the HUD side (scene.py, not used here) is left out.
"""HUD and NOO must read the same lane from the same frame (lane_count.py)."""
from types import SimpleNamespace

from s20.glb import lane_count


def line(xs, ys):
  return SimpleNamespace(x=list(xs), y=list(ys))


def model(left_edge, right_edge, centers=None, edge_std=0.1):
  xs = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
  c = centers or [0.0] * len(xs)
  return SimpleNamespace(
    laneLines=[line(xs, [v + 5.4 for v in c]), line(xs, [v + 1.8 for v in c]),
               line(xs, [v - 1.8 for v in c]), line(xs, [v - 5.4 for v in c])],
    laneLineProbs=[0.8, 0.9, 0.9, 0.8],
    roadEdges=[line(xs, [v + left_edge for v in c]), line(xs, [v + right_edge for v in c])],
    roadEdgeStds=[edge_std, 0.1],
  )


def test_curve_uses_matched_cross_sections():
  # On a curve the old NOO path compared unrelated points per line.
  centers = [0.0, 0.3, 0.8, 1.5, 2.5, 3.8, 5.2]
  position = lane_count.camera_lane_position(model(5.4, -5.4, centers))
  assert (position["count"], position["current"]) == (3, 2)


def test_edge_slightly_inside_lane_is_snapped_but_far_inside_fails():
  snapped = lane_count.camera_lane_position(model(1.5, -5.4))   # 0.3 m inside
  assert (snapped["count"], snapped["current"]) == (2, 1)
  position, reason = lane_count.estimate(model(0.9, -5.4))       # 0.9 m inside
  assert position is None and "edge_inside" in reason


def test_reason_names_the_failing_gate():
  assert lane_count.estimate(None) == (None, "no modelV2")
  position, reason = lane_count.estimate(model(5.4, -5.4, edge_std=1.5))
  assert position is None and reason.startswith("roadEdgeStd")
