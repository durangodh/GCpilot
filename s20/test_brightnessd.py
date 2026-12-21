import os, tempfile, unittest

from s20 import brightnessd as bd


class FakeParams:
  def __init__(self, auto=False, pct="100"):
    self.auto, self.pct = auto, pct

  def get_bool(self, k):
    return self.auto

  def get(self, k):
    return self.pct


class TestBrightness(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    bd.BACKLIGHT = self.tmp.name
    self.write("max_brightness", 486)
    self.write("brightness", 2)  # what the phone showed: Android at max, the panel at 2
    self.sh = bd.RootShell(["/bin/sh"])

  def tearDown(self):
    self.sh.close()
    self.tmp.cleanup()

  def write(self, name, v):
    with open(os.path.join(self.tmp.name, name), "w") as f:
      f.write(f"{v}\n")

  def read(self, name):
    with open(os.path.join(self.tmp.name, name)) as f:
      return int(f.read())

  def test_manual_full(self):
    b = bd.Brightness(self.sh, FakeParams(pct="100"))
    self.assertEqual(b.step(False, None), 486)
    self.assertEqual(self.read("brightness"), 486)
    self.assertIsNone(b.step(False, None))  # already there: no write

  def test_manual_percent_and_range(self):
    self.assertEqual(bd.Brightness(self.sh, FakeParams(pct="50")).step(False, None), 243)
    self.write("brightness", 2)
    self.assertEqual(bd.Brightness(self.sh, FakeParams(pct="3")).step(False, None), 49)  # 10 % at least

  def test_rewritten_after_android(self):
    b = bd.Brightness(self.sh, FakeParams(pct="80"))
    b.step(False, None)
    self.write("brightness", 2)  # the screen came back on, Android wrote its value
    self.assertEqual(b.step(False, None), 389)

  def test_screen_off_left_alone(self):
    self.write("brightness", 0)
    self.assertIsNone(bd.Brightness(self.sh, FakeParams(pct="100")).step(False, None))
    self.assertEqual(self.read("brightness"), 0)

  def test_auto_offroad_and_onroad(self):
    b = bd.Brightness(self.sh, FakeParams(auto=True))
    self.assertEqual(b.step(False, None), bd.target_raw(50, 486))  # offroad 50 %
    for _ in range(200):  # bright daylight: camera exposure low -> sensor 100 -> 100 %
      b.step(True, 100.0)
    self.assertEqual(self.read("brightness"), 486)
    for _ in range(200):  # dark: sensor 0 -> 10 %
      b.step(True, 0.0)
    self.assertEqual(self.read("brightness"), bd.target_raw(10, 486))

  def test_cie_as_ui(self):
    self.assertEqual(bd.cie_percent(0.0), 10.0)
    self.assertEqual(bd.cie_percent(100.0), 100.0)
    self.assertAlmostEqual(bd.cie_percent(50.0), 100 * (66 / 116) ** 3, places=4)

  def test_no_shell(self):
    b = bd.Brightness(bd.RootShell(["/nonexistent"]), FakeParams())
    self.assertIsNone(b.step(False, None))


class FakeShell:
  def __init__(self, timeout="30000"):
    self.timeout, self.cmds = timeout, []

  def run(self, cmd):
    self.cmds.append(cmd)
    if "settings get system screen_off_timeout" in cmd:
      return self.timeout + "\n"
    if "settings put system screen_off_timeout" in cmd:
      self.timeout = cmd.split("screen_off_timeout ")[1].split(";")[0]
    return ""


class TestScreenKeep(unittest.TestCase):
  def test_onroad_keeps_and_offroad_restores(self):
    sh = FakeShell("30000")
    k = bd.ScreenKeep(sh)
    self.assertTrue(k.step(False))
    self.assertEqual(sh.timeout, str(k.DEFAULT_MS))  # first offroad: nothing saved yet
    sh.timeout = "30000"
    self.assertTrue(k.step(True))
    self.assertEqual(sh.timeout, str(k.KEEP))
    self.assertIn("KEYCODE_WAKEUP", sh.cmds[-1])
    self.assertFalse(k.step(True))  # only on changes
    self.assertTrue(k.step(False))
    self.assertEqual(sh.timeout, "30000")

  def test_restart_onroad_does_not_save_keep(self):
    sh = FakeShell(str(bd.ScreenKeep.KEEP))
    k = bd.ScreenKeep(sh)
    k.step(True)
    k.step(False)
    self.assertEqual(sh.timeout, str(k.DEFAULT_MS))


if __name__ == "__main__":
  unittest.main()
