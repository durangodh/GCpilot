import os
import tempfile

from s20.navi import params_extra as pe
from s20.navi.speed import calculate_navi_speed


def run_with(**vals):
  d = tempfile.mkdtemp()
  for k, v in vals.items():
    with open(os.path.join(d, k), "w") as f:
      f.write(str(v))
  pe.migrate_camera_defaults(d)
  return pe.get_int("AutoNaviSpeedCtrlEnd", d), pe.get_int("AutoNaviSpeedDecelRate", d), d


def test_old_defaults_move():
  assert run_with(AutoNaviSpeedCtrlEnd=7, AutoNaviSpeedDecelRate=80, S20NaviCamDefaults2=0)[:2] == (5, 40)


def test_missing_are_new_defaults():
  assert run_with()[:2] == (5, 40)


def test_driver_choice_kept():
  assert run_with(AutoNaviSpeedCtrlEnd=10, AutoNaviSpeedDecelRate=55)[:2] == (10, 55)


def test_once():
  _, _, d = run_with(AutoNaviSpeedCtrlEnd=7, AutoNaviSpeedDecelRate=80)
  pe.put_int("AutoNaviSpeedDecelRate", 80, d)  # the driver goes back to 0.80 afterwards
  pe.migrate_camera_defaults(d)
  assert pe.get_int("AutoNaviSpeedDecelRate", d) == 80


def start_m(v_kph, limit_kph, end, decel):
  """distance before the camera where the slowdown starts"""
  d = 0.0
  while calculate_navi_speed(d, limit_kph * 1.05, end, decel) < v_kph:
    d += 1.0
  return d


def test_town_camera_slowed_for_earlier():
  # 50 km/h, a 30 km/h camera: from about 189 m (0.40 m/s^2, 5 s) instead of about 134 m (0.80, 7 s)
  assert abs(start_m(50, 30, 7, 0.8) - 134) <= 2
  assert abs(start_m(50, 30, pe.DEFAULTS["AutoNaviSpeedCtrlEnd"], pe.DEFAULTS["AutoNaviSpeedDecelRate"] * 0.01) - 189) <= 2
