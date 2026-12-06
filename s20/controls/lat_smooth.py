"""Extra steering smoothing at low speed (modeld, s20).

The model's action jitters at 3-20 km/h and the Genesis DH's MDPS steers down to standstill, so below 8 m/s the
curvature is smoothed more (0.16 s at 5 m/s and under). Not while turning (2026-12-05): from 0.006 to 0.015 1/m
(radius about 167 to 67 m) the extra smoothing fades out, so a turn at an intersection is not steered late.
"""
import numpy as np

SPEED_BP = [5., 8.]                 # m/s
EXTRA_TAU = [0.16, 0.]              # s
TURN_CURVATURE_BP = [0.006, 0.015]  # 1/m: full extra smoothing on a straight, none in a turn


def low_speed_tau(v_ego: float, curvature: float, prev_curvature: float) -> float:
  """Extra smoothing time constant (s) added to modeld's lateral smoothing."""
  extra = float(np.interp(v_ego, SPEED_BP, EXTRA_TAU))
  if extra <= 0.:
    return 0.
  turn = max(abs(float(curvature)), abs(float(prev_curvature)))
  return extra * float(np.interp(turn, TURN_CURVATURE_BP, [1., 0.]))
