#!/usr/bin/env python3
"""
The GC pilot boot animation after the Samsung logo (s20/ui/bootanim/bootanimation.zip: the GC pilot logo breathing,
turned 90 degrees for the landscape mount, an uncompressed zip as Android's player wants), on the phone ROM.
Android reads its boot animation only from its read-only partitions (/product/media, /system/media, ...), so it goes in
a Magisk module (/data/adb/modules/s20bootanim) that overlays the same file, shown from the next boot. Once at start:
  - no Magisk (/data/adb/modules missing): nothing changed, only logged
  - the module is made when missing and its zip kept equal to the repo's after an update
  - another module that only swaps the boot animation would hide ours: turned off once (its 'disable' file, as Magisk's
    switch; it can be turned on again there); one that does more is only reported
Removing it: delete /data/adb/modules/s20bootanim (or turn it off in Magisk) and reboot.
Runs only on the phone ROM (/etc/npilot-rootfs-version), as root in Android (/proc/1/root) through the chroot's sudo.
What it found and did: /data/gc_bootlogo.log.
"""
import os, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
ANIM = os.path.join(HERE, "ui", "bootanim", "bootanimation.zip")
ROM_MARKER = "/etc/npilot-rootfs-version"
LOG = "/data/gc_bootlogo.log"
MOD = "/data/adb/modules/s20bootanim"

# Android shell: $1 = the module; the zip comes on stdin
SCRIPT = r'''
MOD=$1; TMP=/data/local/tmp/gc_bootanimation.zip
if [ ! -d /data/adb/modules ]; then echo "no Magisk (/data/adb/modules missing): boot logo not changed"; cat >/dev/null; exit 0; fi
cat > $TMP || { echo "ERROR: copy failed"; exit 1; }
targets=""
for d in /product/media /system/product/media /system_ext/media /system/media /oem/media; do
  [ -f $d/bootanimation.zip ] || continue
  echo "Android boot animation: $d/bootanimation.zip"
  case $d in
    /product/*) t=system/product/media ;;
    /system_ext/*) t=system/system_ext/media ;;
    /system/*) t=${d#/} ;;
    *) echo "WARN: $d cannot be overlaid by a module"; continue ;;
  esac
  case " $targets " in *" $t "*) ;; *) targets="$targets $t" ;; esac
done
[ -n "$targets" ] || { targets=system/product/media; echo "no boot animation found: $targets"; }
mkdir -p $MOD
printf 'id=s20bootanim\nname=GC pilot boot logo\nversion=1\nversionCode=1\nauthor=gc\ndescription=GC pilot boot animation\n' > $MOD/module.prop
rm -f $MOD/disable $MOD/remove
for t in $targets; do
  mkdir -p $MOD/$t
  if cmp -s $TMP $MOD/$t/bootanimation.zip 2>/dev/null; then echo "up to date: $MOD/$t"
  else cp -f $TMP $MOD/$t/bootanimation.zip && chmod 644 $MOD/$t/bootanimation.zip && chmod 755 $MOD/$t && echo "installed: $MOD/$t (from the next boot)"; fi
done
rm -f $TMP
for m in /data/adb/modules/*; do
  [ "$m" = "$MOD" ] && continue
  [ -f $m/disable ] || [ -f $m/remove ] && continue
  find $m/system -name 'bootanimation*.zip' 2>/dev/null | grep -q . || continue
  others=$(find $m -type f ! -name 'bootanimation*.zip' ! -name module.prop ! -name '*.md' ! -name 'update*' 2>/dev/null | grep -v META-INF | head -n 1)
  if [ -z "$others" ]; then touch $m/disable; echo "Magisk module $(basename $m) off: it replaced the boot animation (turn on again in Magisk)"
  else echo "WARN: Magisk module $(basename $m) also replaces the boot animation and does more: turn it off in Magisk to see ours"; fi
done
'''


def android_argv(*args: str) -> list[str]:
  argv = ["chroot", "/proc/1/root", *args]
  return argv if os.geteuid() == 0 else ["sudo", "-n", *argv]


def install() -> str:
  with open(ANIM, "rb") as f:
    data = f.read()
  r = subprocess.run(android_argv("/system/bin/sh", "-c", SCRIPT, "sh", MOD), input=data,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60, check=False)
  return r.stdout.decode(errors="replace").strip() + ("" if r.returncode == 0 else f"\nexit {r.returncode}")


def main() -> None:
  if os.path.exists(ROM_MARKER) and os.path.exists(ANIM):
    try:
      out = install()
    except Exception as e:  # never stop openpilot for the boot logo
      out = f"ERROR: {e}"
    try:
      with open(LOG, "w") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "\n" + out + "\n")
    except OSError:
      pass
  while True:  # done: idle, so the manager does not start it again
    time.sleep(3600)


if __name__ == "__main__":
  main()
