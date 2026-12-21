#!/usr/bin/env python3
"""
The phone's screen brightness on the phone ROM (S20 FE). Android sets its brightness to the maximum (1.0), but what
reaches the panel is 2 of 486 (/sys/class/backlight/panel0-backlight, read with adb root on the car's phone,
2026-12-07): the ROM's display stack does not fit this panel, so the screen stays dim at any Android setting. Writing
the backlight directly lights it (checked on the phone), so this does that:
  - manual (S20BrightnessAuto 0): S20Brightness % of max_brightness
  - auto: as the ROM's UI computes it (selfdrive/ui/ui.cc): onroad from the wide camera's exposure (CIE lightness,
    10-100 %), offroad BACKLIGHT_OFFROAD 50 %, smoothed
A backlight at 0 is a screen Android turned off: left alone. Android writes its own value back when the screen comes
on, so the target is checked twice a second and written again when it differs.
Runs only on the phone ROM (/etc/npilot-rootfs-version, as the UI checks), as root in Android (/proc/1/root) through
the chroot's passwordless sudo, like the ROM's Wi-Fi status.
"""
import os, select, subprocess, time

BACKLIGHT = "/sys/class/backlight/panel0-backlight"
ROM_MARKER = "/etc/npilot-rootfs-version"
BACKLIGHT_OFFROAD = 50
MIN_PCT, MAX_PCT = 10, 100
DT, RC = 0.5, 5.0
END = "__s20_end__"


def cie_percent(light_sensor: float) -> float:
  """selfdrive/ui/ui.cc Device::updateBrightness: light sensor 0..100 -> brightness % (10..100)"""
  if light_sensor <= 8:
    b = light_sensor / 903.3
  else:
    b = ((light_sensor + 16.0) / 116.0) ** 3.0
  return min(max(100.0 * b, 10.0), 100.0)


def light_sensor(cam_state) -> float:
  """selfdrive/ui/ui.cc: 100 - scale * exposureValPercent, scale 6 for the AR0231 sensor"""
  scale = 6.0 if str(cam_state.sensor) == "ar0231" else 1.0
  return max(100.0 - scale * float(cam_state.exposureValPercent), 0.0)


def target_raw(pct: float, max_raw: int) -> int:
  return max(1, min(max_raw, int(round(pct * max_raw / 100.0))))


class RootShell:
  """one Android root shell kept open (a sudo per write would be heavy at 2 Hz)"""
  def __init__(self, argv=None):
    self.argv = argv or ["sudo", "-n", "chroot", "/proc/1/root", "/system/bin/sh"]
    self.p = None

  def run(self, cmd: str, timeout: float = 2.0) -> str | None:
    try:
      if self.p is None or self.p.poll() is not None:
        self.p = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
      self.p.stdin.write(f"{cmd} 2>/dev/null; echo {END}\n".encode())
      self.p.stdin.flush()
      # the pipe's own fd, read by hand: a buffered readline() can take the end marker into its buffer with the
      # value, and select() then waits on an empty pipe until the timeout (a 2 s stall and a new shell)
      fd, buf, deadline = self.p.stdout.fileno(), b"", time.monotonic() + timeout
      marker = f"{END}\n".encode()
      while marker not in buf:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
          raise TimeoutError
        chunk = os.read(fd, 4096)
        if not chunk:
          raise EOFError
        buf += chunk
      return buf[:buf.index(marker)].decode(errors="replace")
    except (OSError, ValueError, TimeoutError, EOFError):
      self.close()
      return None

  def close(self):
    if self.p is not None:
      try:
        self.p.kill()
      except OSError:
        pass
    self.p = None


def read_int(sh: RootShell, path: str) -> int | None:
  out = sh.run(f"cat {path}")
  try:
    return int(out.strip()) if out is not None else None
  except ValueError:
    return None


class ScreenKeep:
  """stay_on_while_plugged_in keeps the screen on only while the phone has power: on a red panda the phone gets none
  over USB (it timed out to the lock screen there, while it stayed on with the black panda). So while onroad Android's
  screen timeout is made the longest and the screen is woken; offroad the timeout it had is put back."""
  KEEP = 2147483647
  DEFAULT_MS = 60000

  def __init__(self, sh):
    self.sh = sh
    self.started = None
    self.saved = None

  def step(self, started: bool) -> bool:
    if started == self.started:
      return False
    self.started = started
    get = "/system/bin/cmd settings get system screen_off_timeout"
    put = "/system/bin/cmd settings put system screen_off_timeout"
    if started:
      out = (self.sh.run(get) or "").strip()
      if out.isdigit() and int(out) != self.KEEP:
        self.saved = int(out)
      self.sh.run(f"{put} {self.KEEP}; /system/bin/input keyevent KEYCODE_WAKEUP")
    else:
      self.sh.run(f"{put} {self.saved or self.DEFAULT_MS}")
    return True


class Brightness:
  def __init__(self, sh: RootShell, params):
    self.sh, self.params = sh, params
    self.filter = BACKLIGHT_OFFROAD
    self.max_raw = None

  def target_pct(self, started: bool, sensor: float | None) -> float:
    if not self.params.get_bool("S20BrightnessAuto"):
      try:
        pct = int(self.params.get("S20Brightness") or 100)
      except (TypeError, ValueError):
        pct = 100
      return float(min(max(pct, MIN_PCT), MAX_PCT))
    want = cie_percent(sensor) if started and sensor is not None else BACKLIGHT_OFFROAD
    self.filter += (want - self.filter) * DT / (RC + DT)
    return self.filter

  def step(self, started: bool, sensor: float | None) -> int | None:
    """the value written, None when nothing was"""
    if self.max_raw is None:
      self.max_raw = read_int(self.sh, f"{BACKLIGHT}/max_brightness")
      if not self.max_raw:
        self.max_raw = None
        return None
    pct = self.target_pct(started, sensor)
    cur = read_int(self.sh, f"{BACKLIGHT}/brightness")
    if cur is None or cur == 0:  # unknown, or the screen is off
      return None
    want = target_raw(pct, self.max_raw)
    if cur == want:
      return None
    self.sh.run(f"echo {want} > {BACKLIGHT}/brightness")
    return want


def main():
  if not os.path.exists(ROM_MARKER):
    return
  from cereal import messaging
  from openpilot.common.params import Params
  sm = messaging.SubMaster(["deviceState", "wideRoadCameraState"])
  sh = RootShell()
  # Android's own auto brightness would keep writing its (wrong) value: manual, at its top
  sh.run("/system/bin/cmd settings put system screen_brightness_mode 0; /system/bin/cmd settings put system screen_brightness 255")
  # the screen stays on while the phone has any power (ac, usb, wireless, dock), as the S20 setup did; without it the
  # screen timed out to Android's lock screen / charging clock (screensaver) over the driving screen
  sh.run("/system/bin/cmd settings put global stay_on_while_plugged_in 15; /system/bin/cmd settings put secure screensaver_enabled 0")
  b = Brightness(sh, Params())
  keep = ScreenKeep(sh)
  while True:
    sm.update(0)
    started = bool(sm.alive["deviceState"] and sm["deviceState"].started)
    sensor = light_sensor(sm["wideRoadCameraState"]) if sm.alive["wideRoadCameraState"] else None
    b.step(started, sensor)
    keep.step(started)
    time.sleep(DT)


if __name__ == "__main__":
  main()
