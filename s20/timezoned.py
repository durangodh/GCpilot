#!/usr/bin/env python3
"""
The time zone on the phone ROM, as g_blinker's timezoned on the EON (Timezone param, Asia/Seoul when unset):
  - Android: persist.sys.timezone (g_blinker's setprop), set again while offroad when it differs from the param
  - openpilot's own processes (the chroot, UTC by default): TZ from the manager (apply_env), so the car's HUD clock,
    logs and the UI show local time
"""
import os, subprocess, time

from openpilot.common.params import Params

DEFAULT = "Asia/Seoul"
ZONEINFO = "/usr/share/zoneinfo"
POSIX = {"Asia/Seoul": "KST-9"}  # when the rootfs has no zoneinfo


def zone(params: Params | None = None) -> str:
  tz = (params or Params()).get("Timezone") or ""
  tz = tz.decode() if isinstance(tz, bytes) else str(tz)
  return tz.strip() or DEFAULT


def tz_env(name: str) -> str:
  return name if os.path.isfile(os.path.join(ZONEINFO, name)) else POSIX.get(name, name)


def apply_env(params: Params | None = None) -> str:
  """the manager's TZ (inherited by every process it starts)"""
  os.environ["TZ"] = tz_env(zone(params))
  time.tzset()
  return os.environ["TZ"]


def android_argv(*args: str) -> list[str]:
  argv = ["chroot", "/proc/1/root", *args]
  return argv if os.geteuid() == 0 else ["sudo", "-n"] + argv


def android_zone() -> str:
  r = subprocess.run(android_argv("/system/bin/getprop", "persist.sys.timezone"), capture_output=True, timeout=10,
                     check=False)
  return r.stdout.decode(errors="replace").strip()


def set_android_zone(name: str) -> bool:
  if android_zone() == name:
    return True
  r = subprocess.run(android_argv("/system/bin/setprop", "persist.sys.timezone", name), timeout=10, check=False)
  return r.returncode == 0 and android_zone() == name


def main() -> None:
  params = Params()
  applied = None
  while True:
    if params.get_bool("IsOffroad"):
      name = zone(params)
      if name != applied:
        try:
          if set_android_zone(name):
            applied = name
        except (OSError, subprocess.SubprocessError):
          pass
    time.sleep(5)


if __name__ == "__main__":
  main()
