#!/usr/bin/env python3
"""
Unlock warning skip (always on, no setting), as GC pilot's S20 boot script did it.

Samsung Snapdragon bootloaders boot in the factory test mode (QMMI) while the misc partition starts with "qmmi", and
then skip the "bootloader unlocked" warning; Android starts with ro.bootmode=qmmi. Checked on the S20 FE (SM-G781N)
2026-11-29. Run once when openpilot starts; it applies from the next boot. Only two states are ever written, each only
from the other: the first 32 bytes all zero (off) -> "qmmi" + zeros (on). Anything else there (a recovery command) is
left alone. The first 1 MB of misc is kept in BACKUP before the first write.
Undo without Android: recovery -> adb shell -> dd if=/dev/zero of=/dev/block/by-name/misc bs=8 count=1
"""
import os

from s20.brightnessd import ROM_MARKER, RootShell

MISC = "/dev/block/by-name/misc"
BACKUP_DIR = "/data/gcpilot/backup"
BACKUP = BACKUP_DIR + "/misc.orig.img"
ON = b"qmmi" + bytes(28)
OFF = bytes(32)


def parse_od(out) -> bytes | None:
  """the bytes of `od -An -tx1` output"""
  if out is None:
    return None
  try:
    return bytes(int(x, 16) for x in out.split())
  except ValueError:
    return None


def state(head) -> str:
  """on | off | other (None: unreadable)"""
  if head is None or len(head) < 32:
    return "unknown"
  return "on" if head[:32] == ON else "off" if head[:32] == OFF else "other"


def snapdragon(props: str) -> bool:
  p = props.lower()
  return "qti" in p or "qualcomm" in p or "qcom" in p


def apply(sh) -> str:
  props = sh.run("getprop ro.soc.manufacturer; getprop ro.hardware")
  if props is None:
    return "no root shell"
  if not snapdragon(props):
    return "not a Snapdragon phone, nothing written"
  if (sh.run(f"[ -e {MISC} ] && echo yes") or "").strip() != "yes":
    return "no misc partition"
  cur = state(parse_od(sh.run(f"dd if={MISC} bs=32 count=1 | od -An -tx1")))
  if cur == "on":
    return "on"
  if cur != "off":
    return f"misc holds something else ({cur}), nothing written"
  sh.run(f"mkdir -p {BACKUP_DIR} && chmod 700 {BACKUP_DIR}; [ -f {BACKUP} ] || dd if={MISC} of={BACKUP} bs=4096 count=256")
  if (sh.run(f"[ -s {BACKUP} ] && echo yes") or "").strip() != "yes":
    return "backup failed, nothing written"
  sh.run(f"printf qmmi | dd of={MISC} bs=4 count=1 conv=notrunc; sync", timeout=5.0)
  now = state(parse_od(sh.run(f"dd if={MISC} bs=32 count=1 | od -An -tx1")))
  return "turned on, from the next boot" if now == "on" else f"write failed (misc now {now})"


def main():
  if not os.path.exists(ROM_MARKER):
    return
  sh = RootShell()
  try:
    mode = (sh.run("getprop ro.bootmode") or "").strip()
    print(f"bootwarn: {apply(sh)} (this boot: ro.bootmode={mode or '?'})", flush=True)
  finally:
    sh.close()


if __name__ == "__main__":
  main()
