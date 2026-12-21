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
  # the 2026-12-12 move alone: 7 s / 0.80 to 5 s / 0.40
  assert run_with(AutoNaviSpeedCtrlEnd=7, AutoNaviSpeedDecelRate=80, S20NaviCamDefaults2=0)[:2] == (5, 40)


def run_ref(**vals):
  _, _, d = run_with(**vals)
  pe.migrate_camera_ref(d)
  return pe.get_int("AutoNaviSpeedCtrlEnd", d), pe.get_int("AutoNaviSpeedDecelRate", d), d


def test_reference_defaults_move():
  # then the reference's (2026-12-19): every earlier default to 6 s / 1.20, as manager runs them
  assert run_ref(AutoNaviSpeedCtrlEnd=7, AutoNaviSpeedDecelRate=80)[:2] == (6, 120)
  assert run_ref(AutoNaviSpeedCtrlEnd=5, AutoNaviSpeedDecelRate=40, S20NaviCamDefaults2=1)[:2] == (6, 120)


def test_reference_driver_choice_kept_and_once():
  assert run_ref(AutoNaviSpeedCtrlEnd=10, AutoNaviSpeedDecelRate=55)[:2] == (10, 55)
  _, _, d = run_ref(AutoNaviSpeedCtrlEnd=5, AutoNaviSpeedDecelRate=40)
  pe.put_int("AutoNaviSpeedDecelRate", 40, d)  # the driver goes back to 0.40 afterwards
  pe.migrate_camera_ref(d)
  assert pe.get_int("AutoNaviSpeedDecelRate", d) == 40


def test_missing_are_new_defaults():
  assert run_with()[:2] == (6, 120)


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


def test_camera_as_the_reference():
  # 100 km/h, a 60 km/h camera: from about 300 m (1.20 m/s^2, 6 s, the reference) instead of about 670 m (0.40, 5 s)
  assert abs(start_m(100, 60, 5, 0.4) - 670) <= 2
  assert abs(start_m(100, 60, pe.DEFAULTS["AutoNaviSpeedCtrlEnd"], pe.DEFAULTS["AutoNaviSpeedDecelRate"] * 0.01) - 300) <= 2
