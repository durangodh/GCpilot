import unittest

from s20 import bootwarn as b


class FakeShell:
  def __init__(self, misc, props="qti\nqcom\n", backup_ok=True):
    self.misc, self.props, self.backup_ok, self.cmds = bytearray(misc), props, backup_ok, []

  def run(self, cmd, timeout=2.0):
    self.cmds.append(cmd)
    if cmd.startswith("getprop ro.soc"):
      return self.props
    if cmd.startswith(f"[ -e {b.MISC} ]"):
      return "yes\n"
    if cmd.startswith(f"[ -s {b.BACKUP} ]"):
      return "yes\n" if self.backup_ok else ""
    if cmd.startswith(f"dd if={b.MISC} bs=32"):
      return " ".join(f"{x:02x}" for x in self.misc[:32]) + "\n"
    if cmd.startswith("printf qmmi"):
      self.misc[:4] = b"qmmi"
    return ""


class TestBootwarn(unittest.TestCase):
  def test_off_turns_on_after_backup(self):
    sh = FakeShell(bytes(64))
    self.assertEqual(b.apply(sh), "turned on, from the next boot")
    self.assertEqual(bytes(sh.misc[:32]), b.ON)
    backup = [i for i, c in enumerate(sh.cmds) if c.startswith("mkdir")][0]
    write = [i for i, c in enumerate(sh.cmds) if c.startswith("printf")][0]
    self.assertLess(backup, write)

  def test_on_stays(self):
    sh = FakeShell(b.ON + bytes(32))
    self.assertEqual(b.apply(sh), "on")
    self.assertFalse(any(c.startswith("printf") for c in sh.cmds))

  def test_other_left_alone(self):
    sh = FakeShell(b"boot-recovery" + bytes(51))
    self.assertIn("something else", b.apply(sh))
    self.assertFalse(any(c.startswith("printf") for c in sh.cmds))

  def test_not_snapdragon_or_no_backup(self):
    self.assertIn("not a Snapdragon", b.apply(FakeShell(bytes(64), props="samsung\nexynos990\n")))
    sh = FakeShell(bytes(64), backup_ok=False)
    self.assertEqual(b.apply(sh), "backup failed, nothing written")
    self.assertFalse(any(c.startswith("printf") for c in sh.cmds))

  def test_parse(self):
    self.assertEqual(b.parse_od(" 71 6d 6d 69\n 00 00\n"), b"qmmi\x00\x00")
    self.assertIsNone(b.parse_od(None))
    self.assertEqual(b.state(None), "unknown")


if __name__ == "__main__":
  unittest.main()
