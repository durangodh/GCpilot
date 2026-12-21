"""s20: Autospeed (the ExperimentalMode param) on by default; on once where manager had written the earlier "0\""""
import os
import tempfile

from s20.navi import params_extra as pe


def run_with(**vals):
  d = tempfile.mkdtemp()
  for k, v in vals.items():
    with open(os.path.join(d, k), "w") as f:
      f.write(str(v))
  pe.migrate_autospeed_on(d)
  return d


def read(d, key):
  with open(os.path.join(d, key)) as f:
    return f.read()


def test_earlier_default_off_turns_on_once():
  d = run_with(ExperimentalMode=0, S20AutospeedOn1=0)
  assert read(d, "ExperimentalMode") == "1" and read(d, "S20AutospeedOn1") == "1"


def test_turned_off_after_stays_off():
  d = run_with(ExperimentalMode=0, S20AutospeedOn1=1)
  pe.migrate_autospeed_on(d)
  assert read(d, "ExperimentalMode") == "0"


def test_already_on_and_fresh_device():
  assert read(run_with(ExperimentalMode=1, S20AutospeedOn1=0), "ExperimentalMode") == "1"
  assert read(run_with(), "ExperimentalMode") == "1"
