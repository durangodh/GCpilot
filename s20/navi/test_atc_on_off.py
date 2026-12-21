"""ATC as a switch with its mode (params_extra.migrate_atc_on_off, atc_mode)"""
import os
import tempfile

from s20.navi import params_extra as pe


def migrate(old):
  d = tempfile.mkdtemp()
  if old is not None:
    with open(os.path.join(d, "AutoTurnControl"), "w") as f:
      f.write(str(old))
  pe.migrate_atc_on_off(d)
  read = lambda k: open(os.path.join(d, k)).read().strip()  # noqa: E731
  return (int(read("AutoTurnControl")), int(read("AutoTurnControlMode"))), d


def test_old_choices_keep_their_meaning():
  # off, steering, steering and speed, speed only; no value: off
  assert [migrate(old)[0] for old in (0, 1, 2, 3, None)] == [(0, 2), (1, 0), (1, 2), (1, 1), (0, 2)]


def test_once():
  (on, mode), d = migrate(2)
  with open(os.path.join(d, "AutoTurnControl"), "w") as f:
    f.write("0")  # the driver turns it off afterwards
  pe.migrate_atc_on_off(d)
  assert open(os.path.join(d, "AutoTurnControl")).read().strip() == "0"


def test_reference_mode():
  assert [pe.atc_mode(on, mode) for on, mode in ((0, 2), (1, 0), (1, 1), (1, 2))] == [0, 1, 3, 2]
