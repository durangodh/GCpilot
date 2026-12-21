"""the following time by gap from nTune (TFollowGap1..4), the phone ROM's by default"""
import pytest


class FakeParams:
  def __init__(self, values=None):
    self.values = values or {}

  def get(self, key, return_default=False):
    return self.values.get(key)


@pytest.mark.parametrize("gap, rom", [(1, 1.0), (2, 1.2), (3, 1.5), (4, 1.8)])
def test_t_follow_from_ntune(gap, rom):
  from openpilot.selfdrive.controls.lib.longitudinal_planner_np import read_t_follow
  assert read_t_follow(FakeParams(), gap) == pytest.approx(rom)  # missing: the phone ROM's
  assert read_t_follow(FakeParams({f"TFollowGap{gap}": 135}), gap) == pytest.approx(1.35)
  assert read_t_follow(FakeParams({f"TFollowGap{gap}": 900}), gap) == pytest.approx(rom)  # out of range
