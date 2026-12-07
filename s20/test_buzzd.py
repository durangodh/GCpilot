import os
import subprocess

from s20 import buzzd


def test_script_parses():
  assert os.access(buzzd.SCRIPT, os.X_OK)
  assert subprocess.run(["sh", "-n", buzzd.SCRIPT]).returncode == 0


def test_android_argv():
  argv = buzzd.android_argv("/system/bin/sh", "x")
  assert argv[-4:] == ["chroot", "/proc/1/root", "/system/bin/sh", "x"]


def test_watch_waits_for_shutdown_and_buzzes(tmp_path):
  # run the watcher with a fake getprop / sysfs: it must buzz only after shutdown is requested, then exit
  script = open(buzzd.SCRIPT).read()
  script = script.replace("/data/local/tmp", str(tmp_path)).replace("/sys/class", str(tmp_path / "sys"))
  vib = tmp_path / "sys" / "timed_output" / "vibrator"
  vib.mkdir(parents=True)
  (vib / "enable").write_text("")
  (vib / "intensity").write_text("0")
  bin_dir = tmp_path / "bin"
  bin_dir.mkdir()
  flag = tmp_path / "shutdown"
  (bin_dir / "getprop").write_text(f"#!/bin/sh\n[ \"$1\" = sys.powerctl ] && cat {flag} 2>/dev/null\nexit 0\n")
  (bin_dir / "getprop").chmod(0o755)
  path = tmp_path / "gc_buzz.sh"
  path.write_text(script)
  env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")
  p = subprocess.Popen(["sh", str(path), "watch"], env=env)
  try:
    p.wait(1.5)
    raise AssertionError("watcher exited before shutdown")
  except subprocess.TimeoutExpired:
    pass
  assert (vib / "enable").read_text() == ""
  flag.write_text("reboot,")
  assert p.wait(10) == 0
  assert (vib / "enable").read_text().strip() == "700"
  assert (vib / "intensity").read_text().strip() == "10000"
  assert "buzz x2: timed_output" in (tmp_path / "gc_buzz.log").read_text()
