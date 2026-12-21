"""s20: following times 1.1 / 1.2 / 1.4 / 1.6 s and the eco cruise as the reference's; the earlier defaults move once"""
import os
import tempfile

from s20.navi import params_extra as pe


def run_with(**vals):
  d = tempfile.mkdtemp()
  for k, v in vals.items():
    with open(os.path.join(d, k), "w") as f:
      f.write(str(v))
  pe.migrate_long_ref_defaults(d)
  return d


def read(d, key):
  with open(os.path.join(d, key)) as f:
    return f.read()


def test_earlier_defaults_move_once():
  d = run_with(TFollowGap1=100, TFollowGap2=120, TFollowGap3=150, TFollowGap4=180, CruiseEcoControl=0,
               S20LongRefDefaults2=0)
  assert [read(d, f"TFollowGap{i}") for i in range(1, 5)] == ["110", "120", "140", "160"]
  assert read(d, "CruiseEcoControl") == "2" and read(d, "S20LongRefDefaults2") == "1"


def test_values_chosen_by_the_driver_stay():
  d = run_with(TFollowGap1=130, TFollowGap3=145, TFollowGap4=200, CruiseEcoControl=5, S20LongRefDefaults2=0)
  assert [read(d, k) for k in ("TFollowGap1", "TFollowGap3", "TFollowGap4", "CruiseEcoControl")] == \
         ["130", "145", "200", "5"]


def test_only_once():
  d = run_with(TFollowGap1=100, S20LongRefDefaults2=1)
  assert read(d, "TFollowGap1") == "100"
  d = run_with(TFollowGap1=100, S20LongRefDefaults2=0)
  with open(os.path.join(d, "TFollowGap1"), "w") as f:
    f.write("100")  # chosen again afterwards
  pe.migrate_long_ref_defaults(d)
  assert read(d, "TFollowGap1") == "100"


def test_cruise_max_set_to_the_reference_once():
  d = tempfile.mkdtemp()
  old = (160, 200, 160, 100, 85, 75, 60)  # an earlier GC pilot's files of these keys
  for i, v in enumerate(old):
    with open(os.path.join(d, f"CruiseMaxVals{i}"), "w") as f:
      f.write(str(v))
  with open(os.path.join(d, "S20CruiseMaxRef1"), "w") as f:
    f.write("0")
  pe.migrate_cruise_max_ref(d)
  assert [read(d, f"CruiseMaxVals{i}") for i in range(7)] == ["160", "200", "160", "130", "110", "95", "80"]
  assert read(d, "S20CruiseMaxRef1") == "1"
  with open(os.path.join(d, "CruiseMaxVals3"), "w") as f:
    f.write("100")  # chosen in nTune afterwards
  pe.migrate_cruise_max_ref(d)
  assert read(d, "CruiseMaxVals3") == "100"


def test_cruise_max_set_to_the_phone_roms_once():
  d = tempfile.mkdtemp()
  for i, v in enumerate((160, 200, 160, 130, 110, 95, 80)):  # the reference's, at its speeds
    with open(os.path.join(d, f"CruiseMaxVals{i}"), "w") as f:
      f.write(str(v))
  pe.migrate_cruise_max_rom(d)
  assert [read(d, f"CruiseMaxVals{i}") for i in range(6)] == ["180", "140", "100", "50", "15", "10"]
  with open(os.path.join(d, "CruiseMaxVals0"), "w") as f:
    f.write("150")  # chosen in nTune afterwards
  pe.migrate_cruise_max_rom(d)
  assert read(d, "CruiseMaxVals0") == "150"


def test_t_follow_to_the_phone_roms_once():
  d = run_with(TFollowGap1=110, TFollowGap2=120, TFollowGap3=140, TFollowGap4=170)
  pe.migrate_t_follow_rom(d)
  # the reference's defaults move; 1.7 s chosen by the driver stays
  assert [read(d, f"TFollowGap{i}") for i in range(1, 5)] == ["100", "120", "150", "170"]
