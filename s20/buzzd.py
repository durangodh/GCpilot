#!/usr/bin/env python3
"""
Two vibrations the moment the phone starts to reboot or power off, as the S20 setup did (s20/android/gc_buzz.sh).
The watcher runs on the Android side, on its own: openpilot's processes are stopped before a reboot from the settings,
so it cannot be one of them. This starts it and checks on it once a minute (the script keeps one copy); it stays
running itself, as openpilot shows "Process Not Running" (and will not engage) for a managed process that exited.
  python3 -m s20.buzzd test   the two vibrations now; prints the Android side's log (which way vibrated)
"""
import os
import subprocess
import sys
import time

from s20.brightnessd import ROM_MARKER

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "android", "gc_buzz.sh")
ANDROID_SCRIPT = "/data/local/tmp/gc_buzz.sh"
ANDROID_LOG = "/data/local/tmp/gc_buzz.log"
CHECK_S = 60.0


def android_argv(*args: str) -> list[str]:
  argv = ["chroot", "/proc/1/root", *args]
  return argv if os.geteuid() == 0 else ["sudo", "-n"] + argv


def install() -> bool:
  with open(SCRIPT, "rb") as f:
    text = f.read()
  r = subprocess.run(android_argv("/system/bin/sh", "-c", f"cat > {ANDROID_SCRIPT} && chmod 755 {ANDROID_SCRIPT}"),
                     input=text, capture_output=True, timeout=10)
  return r.returncode == 0


def start_watch() -> bool:
  cmd = f"setsid /system/bin/sh {ANDROID_SCRIPT} watch < /dev/null > /dev/null 2>&1 &"
  return subprocess.run(android_argv("/system/bin/sh", "-c", cmd), capture_output=True, timeout=10).returncode == 0


def test() -> None:
  install()
  subprocess.run(android_argv("/system/bin/sh", ANDROID_SCRIPT, "test"), timeout=15)
  subprocess.run(android_argv("/system/bin/tail", "-n", "3", ANDROID_LOG), timeout=5)


def main() -> None:
  if not os.path.exists(ROM_MARKER):
    return
  if len(sys.argv) > 1 and sys.argv[1] == "test":
    test()
    return
  installed = False
  while True:
    try:
      if not installed:
        installed = install()
      if installed:
        start_watch()
    except (OSError, subprocess.SubprocessError):
      pass
    time.sleep(CHECK_S)


if __name__ == "__main__":
  main()
