"""Limits for the driver-selected gap-button cycle."""


def supported_gap_levels(value: int) -> int:
  return value if value in (3, 4) else 3


def cruise_gap_levels(requested: int, vehicle_max: int) -> int:
  maximum = supported_gap_levels(vehicle_max)
  return min(maximum, max(2, requested)) if requested > 0 else maximum


def next_gap_personality(current: int, levels: int) -> int:
  # A reduced cycle takes effect on the next press, without skipping its top gap.
  return current - 1 if 0 < current < levels else levels - 1


# the wheel's distance button sets only the following gap (1..4, the phone ROM's SccGapAdjust: 4 -> 3 -> 2 -> 1 -> 4);
# the driving personality is the screen's button
GAP_PARAM = "SccGapAdjust"
GAP_DEFAULT = 4


def read_gap(params) -> int:
  try:
    gap = int(params.get(GAP_PARAM, return_default=True))
  except (TypeError, ValueError):
    gap = GAP_DEFAULT
  return gap if 1 <= gap <= 4 else GAP_DEFAULT


def next_gap(gap: int) -> int:
  return gap - 1 if 1 < gap <= 4 else 4
