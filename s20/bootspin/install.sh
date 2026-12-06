#!/system/bin/sh
# The Magisk-patched boot image's overlay.d. Android side, root (autostart.sh cmdloop words bootspin_<mode>,
# `s20bootspin <mode>` from SSH):
# 1. the early boot screen (s20spin: GENESIS logo + spinner from the kernel's first seconds until /data is mounted):
#   sh install.sh install   boot -> backup (first time only) -> magiskboot unpack -> overlay.d/{s20spin.rc,
#                           sbin/s20spin, sbin/s20spin.dat} -> repack -> size check -> write -> read back and compare
#   sh install.sh remove    the same, taking the three files out again (works after a Magisk update too)
#   sh install.sh status    what the boot image has, and what s20spin logged this boot
# 2. auto-boot (overlay.d/s20autoboot.rc only, no program): a power-on by a charger (the car's panda on USB with the
#   phone off) that would start off-mode charging boots into Android instead. autostart.sh puts it in by itself
#   (autoboot_check, then autoboot_install when it is missing or older), unless it was turned off:
#   sh install.sh autoboot_check    "autoboot: same|missing|differs" (the boot image's rule against the repo's)
#   sh install.sh autoboot_install  the rule in (backup and checks as above)
#   sh install.sh autoboot_off      the rule out, and autostart.sh leaves it out (autoboot_on: back in, automatic again)
# Only the ramdisk's overlay.d changes; the kernel, the rest of the ramdisk and every other partition stay as they
# are. If the phone does not come up, Lineage recovery -> adb shell: dd if=<backup> of=/dev/block/by-name/boot
S20=${S20:-/data/s20pilot/rootfs/root/openpilot/s20}
BK=${BK:-/data/s20pilot/backup}
W=${W:-/data/s20pilot/run/bootspin}
MB=${MB:-/data/adb/magisk/magiskboot}
BOOT=${BOOT:-/dev/block/by-name/boot}
F="overlay.d/s20spin.rc overlay.d/sbin/s20spin overlay.d/sbin/s20spin.dat"
AB=overlay.d/s20autoboot.rc
AB_OFF=${AB_OFF:-/data/s20pilot/autoboot_off}  # autoboot_off: autostart.sh does not put the rule back
AB_FAIL=${AB_FAIL:-/data/s20pilot/autoboot_fail}  # autostart.sh's failed try (the rule's md5: not again for it)

fail() { echo "FAIL: $*"; exit 1; }

# one boot image job at a time (autostart.sh's automatic auto-boot check and an SSH command share the work dir)
LOCK=$W.lock
lock() {
  mkdir -p ${W%/*}
  i=0
  until mkdir $LOCK 2>/dev/null; do
    p=$(cat $LOCK/pid 2>/dev/null)
    if [ -n "$p" ] && ! kill -0 $p 2>/dev/null; then rm -rf $LOCK; continue; fi
    i=$((i + 1)); [ $i -ge 180 ] && { echo "FAIL: another boot image job is running"; exit 1; }
    sleep 1
  done
  echo $$ > $LOCK/pid
  trap 'cd /; rm -rf $W $LOCK' EXIT  # the work dir holds two copies of the boot image (~200 MB)
}

backup() {
  if [ ! -f $BK/boot.before_s20spin.img ]; then
    cp boot.img $BK/boot.before_s20spin.img && chmod 600 $BK/boot.before_s20spin.img
    echo "backup: $BK/boot.before_s20spin.img"
  else
    echo "backup kept: $BK/boot.before_s20spin.img"
  fi
}

unpack() {
  [ -x $MB ] || fail "no $MB (Magisk)"
  [ -e $BOOT ] || fail "no $BOOT"
  rm -rf $W && mkdir -p $W $BK && chmod 700 $BK && cd $W || fail "work dir"
  dd if=$BOOT of=boot.img bs=1048576 2>/dev/null || fail "read boot"
  echo "boot: $(readlink -f $BOOT), $(blockdev --getsize64 $BOOT) bytes, md5 $(md5sum < boot.img | cut -d' ' -f1)"
  $MB unpack boot.img > unpack.log 2>&1 || { cat unpack.log; fail "magiskboot unpack"; }
  [ -f ramdisk.cpio ] || fail "boot image has no ramdisk"
}

write_back() {
  $MB repack boot.img new-boot.img > repack.log 2>&1 || { cat repack.log; fail "magiskboot repack"; }
  size=$(stat -c %s new-boot.img); part=$(blockdev --getsize64 $BOOT)
  [ "$size" -le "$part" ] || fail "new image $size bytes > partition $part"
  dd if=new-boot.img of=$BOOT bs=1048576 conv=fsync 2>/dev/null || fail "write boot (restore: dd if=$BK/boot.before_s20spin.img of=$BOOT)"
  sync
  a=$(md5sum < new-boot.img | cut -d' ' -f1)
  b=$(dd if=$BOOT bs=1048576 2>/dev/null | head -c $size | md5sum | cut -d' ' -f1)
  [ "$a" = "$b" ] || fail "read-back differs ($a / $b): restore with dd if=$BK/boot.before_s20spin.img of=$BOOT"
  echo "written ($size bytes, md5 $a); active from the next boot"
}

has() { $MB cpio ramdisk.cpio "exists $1" > /dev/null 2>&1; }

lock
case "$1" in
  install)
    for f in s20spin s20spin.dat s20spin.rc; do [ -f $S20/bootspin/$f ] || fail "missing $S20/bootspin/$f"; done
    unpack
    backup
    # one argument per magiskboot command, built with set -- (no IFS splitting: Android's mksh keeps empty fields)
    set --
    has overlay.d || set -- "$@" "mkdir 750 overlay.d"
    has overlay.d/sbin || set -- "$@" "mkdir 750 overlay.d/sbin"
    set -- "$@" "add 644 overlay.d/s20spin.rc $S20/bootspin/s20spin.rc" \
      "add 755 overlay.d/sbin/s20spin $S20/bootspin/s20spin" "add 644 overlay.d/sbin/s20spin.dat $S20/bootspin/s20spin.dat"
    $MB cpio ramdisk.cpio "$@" || fail "magiskboot cpio"
    for f in $F; do has $f || fail "$f not in the new ramdisk"; done
    write_back ;;
  remove)
    unpack
    set --
    for f in $F; do has $f && set -- "$@" "rm $f"; done
    [ $# -eq 0 ] && { echo "s20spin is not in the boot image"; exit 0; }
    $MB cpio ramdisk.cpio "$@" || fail "magiskboot cpio"
    write_back ;;
  status)
    unpack
    for f in $F; do has $f && echo "in boot: $f" || echo "not in boot: $f"; done
    echo "auto-boot (charger power-on -> reboot into Android): $(has $AB && echo yes || { $MB cpio ramdisk.cpio "extract overlay.d/s20spin.rc s20spin.rc" > /dev/null 2>&1 && grep -q s20charger s20spin.rc && echo "yes (older, in s20spin.rc)" || echo no; })$([ -f $AB_OFF ] && echo ', turned off (s20bootspin autoboot_on)'), this boot's reason: $(getprop sys.boot.reason), ro.bootmode=$(getprop ro.bootmode)"
    echo "---- this boot (s20spin's log, s after the kernel started):"; cat /dev/s20spin.log 2>/dev/null || echo "  (none)"
    dmesg 2>/dev/null | grep "s20spin'" | tail -n 3
    echo "---- Magisk modules with a boot animation (the last step of the boot screens):"
    for m in /data/adb/modules/*; do
      z=$(find $m/system -name 'bootanimation*.zip' 2>/dev/null | head -n 1)
      [ -n "$z" ] && echo "  $(basename $m)$([ -f $m/disable ] && echo ' (off)'): ${z#$m}"
    done ;;
  autoboot_check)
    unpack
    if $MB cpio ramdisk.cpio "extract $AB s20autoboot.rc" > /dev/null 2>&1; then
      cmp -s s20autoboot.rc $S20/bootspin/s20autoboot.rc && r=same || r=differs
    else
      r=missing
    fi
    echo "autoboot: $r" ;;
  autoboot_install|autoboot_on)
    [ -f $S20/bootspin/s20autoboot.rc ] || fail "missing $S20/bootspin/s20autoboot.rc"
    [ "$1" = autoboot_on ] && rm -f $AB_OFF $AB_FAIL
    unpack
    backup
    set --
    has overlay.d || set -- "$@" "mkdir 750 overlay.d"
    set -- "$@" "add 644 $AB $S20/bootspin/s20autoboot.rc"
    $MB cpio ramdisk.cpio "$@" || fail "magiskboot cpio"
    has $AB || fail "$AB not in the new ramdisk"
    write_back ;;
  autoboot_off)
    touch $AB_OFF
    unpack
    has $AB || { echo "auto-boot rule is not in the boot image (autostart.sh leaves it out now)"; exit 0; }
    $MB cpio ramdisk.cpio "rm $AB" || fail "magiskboot cpio"
    write_back ;;
  *) echo "usage: install.sh install|remove|status|autoboot_check|autoboot_install|autoboot_on|autoboot_off"; exit 1 ;;
esac
