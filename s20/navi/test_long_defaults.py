import os
import tempfile

from s20.navi import params_extra as pe


def run_with(**vals):
  d = tempfile.mkdtemp()
  for k, v in vals.items():
    with open(os.path.join(d, k), "w") as f:
      f.write(str(v))
  pe.migrate_long_defaults(d)
  return d


def read(d, key):
  with open(os.path.join(d, key)) as f:
    return int(f.read())


def test_old_defaults_move():
  d = run_with(CruiseMaxVals3=130, CruiseMaxVals4=110, CruiseMaxVals5=95, CruiseMaxVals6=80, AutoCurveSpeedFactor=120,
               S20LongDefaults1=0)
  assert [read(d, f"CruiseMaxVals{i}") for i in range(3, 7)] == [100, 85, 75, 60]
  assert read(d, "AutoCurveSpeedFactor") == 155


def test_driver_choice_kept():
  d = run_with(CruiseMaxVals3=120, AutoCurveSpeedFactor=140)
  assert read(d, "CruiseMaxVals3") == 120 and read(d, "AutoCurveSpeedFactor") == 140


def test_missing_left_missing():
  d = run_with()
  assert not os.path.exists(os.path.join(d, "AutoCurveSpeedFactor"))


def test_once():
  d = run_with(AutoCurveSpeedFactor=120)
  with open(os.path.join(d, "AutoCurveSpeedFactor"), "w") as f:
    f.write("120")  # the driver goes back to 120 afterwards
  pe.migrate_long_defaults(d)
  assert read(d, "AutoCurveSpeedFactor") == 120
