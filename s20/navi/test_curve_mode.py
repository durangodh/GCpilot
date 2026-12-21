"""s20: the curve slowdown choice moved to CurveSpeedMode (nTune, Curve: 0 off, 1 model, 2 model + map, 3 map)"""
import os
import tempfile

from s20.navi import params_extra as pe


def run_with(**vals):
  d = tempfile.mkdtemp()
  for k, v in vals.items():
    with open(os.path.join(d, k), "w") as f:
      f.write(str(v))
  pe.migrate_curve_mode(d)
  return d


def read(d, key):
  with open(os.path.join(d, key)) as f:
    return int(f.read())


def test_old_choice_kept():
  for old, new in ((0, 1), (1, 3), (2, 2)):
    d = run_with(CurveSpeedSource=old, CurveSpeedMode=1, S20CurveMode1=0)
    assert read(d, "CurveSpeedMode") == new


def test_no_old_choice_is_model():
  d = run_with(S20CurveMode1=0)
  assert read(d, "CurveSpeedMode") == 1


def test_once():
  d = run_with(CurveSpeedSource=1)
  assert read(d, "CurveSpeedMode") == 3
  with open(os.path.join(d, "CurveSpeedMode"), "w") as f:
    f.write("0")  # the driver chooses off afterwards
  pe.migrate_curve_mode(d)
  assert read(d, "CurveSpeedMode") == 0


def test_factor_back_to_120():
  d = run_with(AutoCurveSpeedFactor=155)
  assert read(d, "AutoCurveSpeedFactor") == 120


def test_factor_driver_choice_kept():
  d = run_with(AutoCurveSpeedFactor=140)
  assert read(d, "AutoCurveSpeedFactor") == 140


def test_map_mode_falls_back_to_the_model_without_a_route():
  from openpilot.selfdrive.controls.lib.longitudinal_planner import model_curve_on
  assert not model_curve_on(0, False) and not model_curve_on(0, True)
  assert model_curve_on(1, True) and model_curve_on(2, True) and model_curve_on(2, False)
  assert not model_curve_on(3, True)   # a route: its curves only, as the reference
  assert model_curve_on(3, False)      # no route: the model, as the old "map" choice


def test_curve_factor_to_the_reference_once():
  # 2026-12-19: the earlier default 120 % to the reference's 100 %, a driver's own value kept, once
  d = run_with(AutoCurveSpeedFactor=155)
  pe.migrate_curve_ref(d)
  assert read(d, "AutoCurveSpeedFactor") == 100  # 155 -> 120 (curve mode) -> 100
  d = run_with(AutoCurveSpeedFactor=140)
  pe.migrate_curve_ref(d)
  assert read(d, "AutoCurveSpeedFactor") == 140
  d = run_with(AutoCurveSpeedFactor=120)
  pe.migrate_curve_ref(d)
  with open(os.path.join(d, "AutoCurveSpeedFactor"), "w") as f:
    f.write("120")  # the driver goes back to 120 afterwards
  pe.migrate_curve_ref(d)
  assert read(d, "AutoCurveSpeedFactor") == 120
