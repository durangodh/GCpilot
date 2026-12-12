import os
import tempfile

import pytest

from s20.navi import params_extra as pe
from s20.navi.speed import calculate_navi_speed


def run_with(**vals):
  d = tempfile.mkdtemp()
  for k, v in vals.items():
    with open(os.path.join(d, k), "w") as f:
      f.write(str(v))
  pe.migrate_navi_ctrl_end(d)
  return pe.get_int("AutoNaviSpeedCtrlEnd", d), d


def test_old_default_becomes_3():
  assert run_with(AutoNaviSpeedCtrlEnd=7, S20NaviCtrlEnd3=0)[0] == 3


def test_driver_choice_kept():
  assert run_with(AutoNaviSpeedCtrlEnd=10)[0] == 10


def test_missing_is_default_3():
  assert run_with()[0] == 3


def test_once():
  _, d = run_with(AutoNaviSpeedCtrlEnd=7)
  pe.put_int("AutoNaviSpeedCtrlEnd", 7, d)  # the driver sets 7 again afterwards
  pe.migrate_navi_ctrl_end(d)
  assert pe.get_int("AutoNaviSpeedCtrlEnd", d) == 7


@pytest.mark.parametrize("end", [7, 3])
def test_same_decel_ends_closer(end):
  # a 30 km/h camera from 50 km/h at 0.8 m/s^2: at the limit 3 s before (about 28 m), not 7 s (about 64 m)
  target = 30 * 1.05
  at_m = target / 3.6 * end
  assert calculate_navi_speed(at_m, target, end, 0.8) == pytest.approx(target)
  assert calculate_navi_speed(at_m + 20, target, end, 0.8) > target + 1
