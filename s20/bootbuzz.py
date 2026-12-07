#!/usr/bin/env python3
"""
Buzz the phone twice once it has booted, so a reboot can be felt without looking at the screen. Runs once per boot
(the kernel's boot_id is remembered), not again when openpilot alone restarts. Log: /dev/shm/gc_bootbuzz.log
Android's vibrator is driven from Android's root shell: `cmd vibrator_manager` (Android 12 and later), else
`cmd vibrator` (Android 11), else the Samsung timed_output sysfs node.
"""
import os
import subprocess
import time

from s20.brightnessd import ROM_MARKER

BOOT_ID = "/proc/sys/kernel/random/boot_id"
DONE_FILE = "/dev/shm/gc_bootbuzz_boot_id"
LOG = "/dev/shm/gc_bootbuzz.log"
TIMED_OUTPUT = "/sys/class/timed_output/vibrator/enable"
BUZZ_MS = 300
GAP_S = 0.35
BOOT_WAIT_S = 180.0


def as_root(argv):
  return argv if os.geteuid() == 0 else ["sudo", "-n"] + argv


def android(*args: str, timeout: float = 5.0) -> tuple[int, str]:
  try:
    r = subprocess.run(as_root(["chroot", "/proc/1/root", *args]), capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()
  except (OSError, subprocess.TimeoutExpired) as e:
    return -1, str(e)


def log(msg: str) -> None:
  try:
    with open(LOG, "a") as f:
      f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
  except OSError:
    pass


def read(path: str) -> str:
  try:
    with open(path) as f:
      return f.read().strip()
  except OSError:
    return ""


def failed(rc: int, out: str) -> bool:
  low = out.lower()
  return rc != 0 or "unknown" in low or "error" in low or "exception" in low or "can't find" in low


# each way to buzz once; the first that works is kept for the second buzz
def buzz_commands(ms: int):
  return [
    ("vibrator_manager", lambda: android("/system/bin/cmd", "vibrator_manager", "synced", "-f", "oneshot", str(ms))),
    ("vibrator", lambda: android("/system/bin/cmd", "vibrator", "vibrate", "-f", str(ms))),
    ("timed_output", lambda: android("/system/bin/sh", "-c", f"echo {ms} > {TIMED_OUTPUT}")),
  ]


def buzz_twice(ms: int = BUZZ_MS, gap_s: float = GAP_S, sleep=time.sleep) -> str | None:
  for name, run in buzz_commands(ms):
    rc, out = run()
    if failed(rc, out):
      log(f"{name}: rc={rc} {out[:200]}")
      continue
    sleep(ms / 1000.0 + gap_s)
    rc, out = run()
    log(f"{name}: ok (second rc={rc} {out[:100]})")
    return name
  return None


def wait_boot_completed(timeout_s: float = BOOT_WAIT_S) -> bool:
  end = time.monotonic() + timeout_s
  while time.monotonic() < end:
    if android("/system/bin/getprop", "sys.boot_completed")[1] == "1":
      return True
    time.sleep(2.0)
  return False


def main() -> None:
  if not os.path.exists(ROM_MARKER):
    return
  boot_id = read(BOOT_ID)
  if boot_id and read(DONE_FILE) == boot_id:
    return  # this boot already buzzed (openpilot alone restarted)
  if not wait_boot_completed():
    log("Android never reported boot completed")
  if buzz_twice() is None:
    log("no way to buzz worked")
  try:
    with open(DONE_FILE, "w") as f:
      f.write(boot_id)
  except OSError:
    pass


if __name__ == "__main__":
  main()
