"""launcher_rotation.sh: Android's home screen (Launcher3) gets its "allow home screen rotation" on, so it follows the
locked landscape instead of asking for portrait. Run against a temporary data folder with stand-ins for Android's
cmd / am / pidof / restorecon."""
import os
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "launcher_rotation.sh")
L3 = "com.android.launcher3"
PREFS = "com.android.launcher3.prefs.xml"
KEY = "pref_allowRotation"


class TestLauncherRotation(unittest.TestCase):
  SH = "sh"

  def setUp(self):
    self.tmp = tempfile.mkdtemp()
    self.data = os.path.join(self.tmp, "data")
    self.bin = os.path.join(self.tmp, "bin")
    self.log = os.path.join(self.tmp, "calls")
    os.makedirs(self.bin)
    self.home = [f"{L3}/com.android.launcher3.uioverrides.QuickstepLauncher", "ai.s20.ui/ai.s20.ui.MainActivity",
                 "com.android.settings/.FallbackHome"]
    self.procs = []
    self.stub("am", 'echo "am $*" >> ' + self.log)
    self.stub("restorecon", "exit 0")

  def tearDown(self):
    for p in self.procs:
      p.kill()
      p.wait()
    shutil.rmtree(self.tmp)

  def stub(self, name, body):
    path = os.path.join(self.bin, name)
    with open(path, "w") as f:
      f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, 0o755)

  def launcher(self, pkg=L3, prefs=None, bak=None):
    d = os.path.join(self.data, pkg, "shared_prefs")
    os.makedirs(d, exist_ok=True)
    if prefs is not None:
      with open(os.path.join(d, PREFS), "w") as f:
        f.write(prefs)
    if bak is not None:
      with open(os.path.join(d, PREFS + ".bak"), "w") as f:
        f.write(bak)
    return os.path.join(d, PREFS)

  def run_script(self, *args, pid=None):
    self.stub("cmd", "printf '%s\\n' " + " ".join(f"'{h}'" for h in self.home))
    self.stub("pidof", f'[ "$1" = "{L3}" ] && echo {pid}' if pid else "exit 1")
    env = dict(os.environ, LAUNCHER_DATA=self.data, PATH=self.bin + ":" + os.environ["PATH"])
    r = subprocess.run([self.SH, SCRIPT, *args], env=env, capture_output=True, text=True, timeout=20)
    self.assertEqual(r.returncode, 0, r.stderr)
    return r.stdout

  def calls(self):
    try:
      with open(self.log) as f:
        return f.read()
    except OSError:
      return ""

  def values(self, path):
    root = ET.parse(path).getroot()  # still valid XML
    self.assertEqual(root.tag, "map")
    return {e.get("name"): e.get("value", e.text) for e in root}

  def sleeper(self):
    p = subprocess.Popen(["sleep", "30"])
    self.procs.append(p)
    return p

  def test_adds_the_setting_keeps_the_rest_and_restarts_the_launcher(self):
    f = self.launcher(prefs="<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n<map>\n"
                            '    <string name="idp_grid_name">5_by_5</string>\n'
                            '    <boolean name="pref_add_icon_to_home" value="true" />\n</map>\n')
    p = self.sleeper()
    out = self.run_script(pid=p.pid)
    v = self.values(f)
    self.assertEqual(v[KEY], "true")
    self.assertEqual(v["idp_grid_name"], "5_by_5")
    self.assertEqual(v["pref_add_icon_to_home"], "true")
    self.assertIn("home screen rotation on", out)
    self.assertIsNotNone(p.wait(timeout=5))  # stopped, Android starts it again with the new setting
    self.assertEqual(self.calls(), "")       # not opened (boot)

  def test_turns_off_value_on(self):
    f = self.launcher(prefs=f'<?xml version="1.0"?>\n<map>\n    <boolean name="{KEY}" value="false" />\n</map>\n')
    self.run_script()
    with open(f) as fh:
      self.assertEqual(fh.read().count(KEY), 1)
    self.assertEqual(self.values(f)[KEY], "true")

  def test_already_on_nothing_happens(self):
    text = f"<?xml version='1.0'?>\n<map>\n    <boolean name=\"{KEY}\" value=\"true\" />\n</map>\n"
    f = self.launcher(prefs=text)
    p = self.sleeper()
    self.assertEqual(self.run_script("open", pid=p.pid), "")
    with open(f) as fh:
      self.assertEqual(fh.read(), text)
    self.assertIsNone(p.poll())  # left running
    self.assertEqual(self.calls(), "")

  def test_no_file_yet_and_empty_map(self):
    f = self.launcher()
    self.run_script()
    self.assertEqual(self.values(f), {KEY: "true"})
    self.launcher(prefs="<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n<map />\n")  # an empty one
    self.run_script()
    self.assertEqual(self.values(f), {KEY: "true"})

  def test_backup_is_what_counts(self):
    f = self.launcher(prefs="<map>\n    <string name=\"broken\">x", bak='<map>\n    <int name="kept" value="3" />\n</map>\n')
    self.run_script()
    self.assertFalse(os.path.exists(f + ".bak"))
    self.assertEqual(self.values(f), {"kept": "3", KEY: "true"})

  def test_open_opens_it_again_after_a_change(self):
    self.launcher(prefs="<map>\n</map>\n")
    self.run_script("open")
    self.assertIn(f"am start -a android.intent.action.MAIN -c android.intent.category.HOME -p {L3}", self.calls())

  def test_other_home_apps_left_alone(self):
    self.home.append("org.example.launcher/.Home")
    other = os.path.join(self.data, "org.example.launcher", "shared_prefs")
    os.makedirs(other)
    own = os.path.join(self.data, "ai.s20.ui", "shared_prefs")
    os.makedirs(own)
    with open(os.path.join(own, PREFS), "w") as fh:
      fh.write("<map>\n</map>\n")
    self.launcher(prefs="<map>\n</map>\n")
    self.run_script()
    self.assertEqual(os.listdir(other), [])  # not a Launcher3: nothing written
    with open(os.path.join(own, PREFS)) as fh:
      self.assertNotIn(KEY, fh.read())  # the GC pilot app itself

  def test_no_launcher_installed(self):
    self.assertEqual(self.run_script("open"), "")
    self.assertEqual(self.calls(), "")


@unittest.skipUnless(shutil.which("mksh"), "no mksh")
class TestLauncherRotationMksh(TestLauncherRotation):
  SH = "mksh"  # Android's shell


if __name__ == "__main__":
  unittest.main()
