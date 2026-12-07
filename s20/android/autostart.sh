#!/system/bin/sh
# openpilot starts by itself when the phone boots, like a comma 3: boot logo -> spinner -> offroad home screen -> driving.
# Run as root on the phone. From the PC:
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh install"   once: autostart, boot logo, home app
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh status"    is it running? last log lines
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh update"    git pull + install + restart
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh restart"   after git pull
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh mode demo" test the screen without a panda
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh mode manager"  normal (default)
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh stop"      stop until the next boot
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh uninstall" back to a normal phone
#   adb shell su -c "sh /data/s20pilot/rootfs/root/openpilot/s20/android/autostart.sh usb_host on"  USB port always host (usbrole.sh)
#
# At boot (Magisk /data/adb/service.d) "start" runs openpilot in the chroot (s20/launch_s20.sh, restarted if it dies),
# the GC pilot app (the home screen) and, like comma devices, the camera bridge and full GPU/CPU speed only while
# driving (powerloop); offroad the camera is off and the phone saves power.
# Logs: /data/s20pilot/share/log/{autostart,s20cam,openpilot}.log

ROOTFS=/data/s20pilot/rootfs
OP=$ROOTFS/root/openpilot
S20=$OP/s20
SELF=$S20/android/autostart.sh
RUN=/data/s20pilot/run
RUN_CMD=/data/s20pilot/share/rootcmd
SHARE=/data/s20pilot/share

# openpilot's params (openpilot runs as "pc" in the chroot: /root/.comma/params/d). "d" is a symlink whose target is a
# path inside the chroot, so from Android it has to be resolved under $ROOTFS (opening it directly gives Permission denied)
param() {
  d=$(readlink $ROOTFS/root/.comma/params/d 2>/dev/null)
  case "$d" in
    /*) d=$ROOTFS$d ;;
    "") d=$ROOTFS/root/.comma/params/d ;;
    *) d=$ROOTFS/root/.comma/params/$d ;;
  esac
  cat "$d/$1" 2>/dev/null
}

# openpilot is onroad: the manager's IsOffroad is 0 (1 offroad, missing before the manager's first round)
onroad() { [ "$(param IsOffroad)" = 0 ]; }
# the car is on: openpilot onroad, or the panda sees the ignition (the first seconds before onroad, or onroad blocked)
car_on() {
  onroad && return 0
  grep -q '"ignition":true' $SHARE/ui.json 2>/dev/null && [ $(( $(date +%s) - $(stat -c %Y $SHARE/ui.json 2>/dev/null || echo 0) )) -lt 10 ]
}

LOG=/data/s20pilot/share/log
MODE_FILE=/data/s20pilot/autostart.mode
SVC=/data/adb/service.d/s20pilot.sh
PFD=/data/adb/post-fs-data.d/s20pilot.sh  # the early start (as soon as /data is up); SVC stays as the fallback
MOD=/data/adb/modules/s20bootanim
PKG=ai.s20.ui
mkdir -p $RUN $LOG /data/s20pilot/share
chmod 777 /data/s20pilot/share; chmod 755 $LOG

say() { echo "[autostart $(date +%T)] $*"; }
ARGS="$*"  # how this copy of the script was called (stop() records it: who stopped openpilot)

rotate() {  # rotate <file>: keep one old copy above 2 MB
  [ -f "$1" ] && [ "$(stat -c %s "$1" 2>/dev/null || echo 0)" -gt 2000000 ] && mv -f "$1" "$1.1"
}

# a loop is alive when its pid file names a running "autostart.sh <name>" process. Checking the command line matters:
# pid files stay on /data across a reboot and the number may belong to another process by then (that once left the
# app-request loop not started, so every button and APM's reboot waited forever)
alive() {
  _p=$(cat "$RUN/$1.pid" 2>/dev/null)
  [ -n "$_p" ] && kill -0 "$_p" 2>/dev/null && tr '\0' ' ' < /proc/$_p/cmdline 2>/dev/null | grep -q "autostart.sh $1"
}

# first run after a phone boot: every pid file is from the previous boot
BOOT=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
if [ -n "$BOOT" ] && [ "$(cat $RUN/pids.boot 2>/dev/null)" != "$BOOT" ]; then
  rm -f $RUN/*.pid; echo "$BOOT" > $RUN/pids.boot
  rm -f $SHARE/boot_marks
  # the post-fs-data script's mark (written before this first run of the boot)
  [ -f $RUN/early_start ] && cat $RUN/early_start > $SHARE/boot_marks && rm -f $RUN/early_start
fi

mode() { cat $MODE_FILE 2>/dev/null || echo manager; }

# which camera makes the frames (settings -> S20 -> "광각 카메라로 두 영상"): main = the main camera (0) for the road
# frame only (default); uw = the ultra-wide (2) alone for both the wide frame and the road frame (its middle, scaled up)
CAM_FILE=/data/s20pilot/camera.mode
# the cameras: both at once like a comma (main = road frame, ultra-wide = wide frame), always. The old single-camera
# modes stay reachable from SSH for tests (echo main-only|uw-only > /data/s20pilot/camera.mode, autostart.sh
# restart); the old settings switch's "main" / "uw" no longer count
cammode() {
  boot=$(cat /proc/sys/kernel/random/boot_id)
  # both cameras failed this boot (dual_failed holds the boot's id): the ultra-wide alone until the next boot
  [ "$(cat $RUN/dual_failed 2>/dev/null)" = "$boot" ] && { echo uw; return; }
  m=$(cat $CAM_FILE 2>/dev/null)
  case "$m" in uw|uw-only) echo uw; return ;; main|main-only) echo main; return ;; dual) echo dual; return ;; esac
  echo hal  # the default: both cameras straight from the camera HAL
}

# ---- unlock warning skip: always on, set at every boot (only from the all-zero state) ----
# Samsung Snapdragon bootloaders boot in the factory test mode (QMMI) while the misc partition starts with "qmmi", and
# then skip the "bootloader unlocked" warning. Only two states are ever written, each only from the other: the first 32 bytes all zero (off) <-> "qmmi" + zeros (on).
# Android then starts with ro.bootmode=qmmi. Undo without Android: recovery -> adb shell ->
#   dd if=/dev/zero of=/dev/block/by-name/misc bs=8 count=1
MISC=/dev/block/by-name/misc
bootwarn_state() {  # on | off | other (e.g. a recovery command waiting there)
  dd if=/dev/zero bs=32 count=1 2>/dev/null > $RUN/zero32
  { printf qmmi; dd if=/dev/zero bs=28 count=1 2>/dev/null; } > $RUN/qmmi32
  dd if=$MISC bs=32 count=1 2>/dev/null > $RUN/misc32
  if cmp -s $RUN/misc32 $RUN/qmmi32; then echo on; elif cmp -s $RUN/misc32 $RUN/zero32; then echo off; else echo other; fi
}
bootwarn_report() {  # for the app: state, and the mode this boot started in
  { echo "$(bootwarn_state) $(getprop ro.bootmode) $(getprop ro.soc.manufacturer)"
    echo "misc[0:32]: $(od -An -tx1 $RUN/misc32 2>/dev/null | tr -s ' \n' ' ')"; } > $SHARE/bootwarn.tmp
  chmod 644 $SHARE/bootwarn.tmp; mv -f $SHARE/bootwarn.tmp $SHARE/bootwarn.txt
}
bootwarn() {  # bootwarn on|off
  case "$(getprop ro.soc.manufacturer)$(getprop ro.hardware)" in *[Qq][Tt][Ii]*|*[Qq]ualcomm*|*qcom*) ;; *)
    say "bootwarn: not a Snapdragon phone, nothing written"; bootwarn_report; return 1 ;; esac
  [ -e $MISC ] || { say "bootwarn: no misc partition"; return 1; }
  mkdir -p /data/s20pilot/backup && chmod 700 /data/s20pilot/backup
  [ -f /data/s20pilot/backup/misc.orig.img ] || dd if=$MISC of=/data/s20pilot/backup/misc.orig.img bs=4096 count=256 2>/dev/null
  cur=$(bootwarn_state)
  if [ "$1" = on ] && [ "$cur" = off ]; then
    printf qmmi | dd of=$MISC bs=4 count=1 conv=notrunc 2>/dev/null; sync
  elif [ "$1" = off ] && [ "$cur" = on ]; then
    dd if=/dev/zero of=$MISC bs=8 count=1 conv=notrunc 2>/dev/null; sync
  elif [ "$cur" != "$1" ]; then
    say "bootwarn: misc holds something else ($cur), nothing written"; bootwarn_report; return 1
  fi
  say "bootwarn: $1 (misc now $(bootwarn_state), applies from the next boot)"
  bootwarn_report
}

# ---- loops (each runs in its own session, started by "start") ----

# The frame rings stay plain files on /data: the try with links into /dev/s20ring (RAM) made the camera never come up
# on the phone (mode change hung on "camera starting"). Links left by that version are removed here
ringdir() {
  for r in road wide imu; do [ -L $SHARE/$r.ring ] && rm -f $SHARE/$r.ring; done
  rm -rf /dev/s20ring 2>/dev/null
}

# The IMU bridge (accelerometer + gyroscope -> imu.ring at 100 Hz each) for the HAL camera mode, watched. Three ways,
# tried in this order until one gives data: the native program (s20/android/imu/s20imu, Android NDK: no Java runtime
# between the sensor service and the ring, the reading thread at a realtime priority), then the Java bridge (s20cam
# imu) as root, then the Java bridge as the shell uid. Android's sensor service slows or stops sensors for uids it
# counts as idle (seen: accel 5 Hz, gyro 0 Hz, openpilot's 'sensor data error') even after s20cam.sh marked the shell
# uid active; root is not an app uid. The way that worked is kept until the next reboot (/dev/s20imu_user, RAM);
# "java" in share/imu_bridge skips the native program. Every 2 s the ring's record counts are read: the slower of
# accelerometer and gyroscope (each ~200 in 2 s; a ring of an older bridge without them: half the total). Under 75
# twice in a row: the uid is marked active again; still slow at the next check, or the bridge gone: the bridge
# restarts. (The total alone missed the gyro stopping with the accelerometer at full rate.)
imu_count() {
  set -- $(od -A n -t u8 -j 16 -N 24 $SHARE/imu.ring 2>/dev/null)
  case "$1$2$3" in ""|*[!0-9]*) return ;; esac
  if [ "$2" = 0 ] && [ "$3" = 0 ]; then echo $(($1 / 2)); elif [ "$2" -lt "$3" ]; then echo $2; else echo $3; fi
}
IMU_USER_FILE=/dev/s20imu_user
IMU_BIN=$S20/android/imu/s20imu
imu_running() { pgrep -f "s20cam.Main imu" > /dev/null || pgrep -f "android/imu/s20imu" > /dev/null; }
imu_kill() { pkill -f "s20cam.Main imu" 2>/dev/null; pkill -f "android/imu/s20imu" 2>/dev/null; }
# a camera bridge: the Java one (s20cam auto / halauto; not the IMU's) or the native one (android/cam/s20halcam)
cam_bridge_running() { pgrep -f "s20cam.Main [ah]" > /dev/null || pgrep -f "android/cam/s20halcam" > /dev/null; }
cam_bridge_kill() { pkill -f "s20cam.Main halauto" 2>/dev/null; pkill -f "s20cam.Main auto" 2>/dev/null; pkill -f "android/cam/s20halcam" 2>/dev/null; }
imu_next() { if [ "$1" = native ]; then echo root; else echo shell; fi; }
imuloop() {
  trap 'imu_kill; exit 0' TERM
  while true; do
    user=$(cat $IMU_USER_FILE 2>/dev/null)
    case "$user" in native|root|shell) ;; *) user=native ;; esac
    if [ $user = native ] && { [ ! -x $IMU_BIN ] || grep -qx java $SHARE/imu_bridge 2>/dev/null; }; then user=root; fi
    case $user in
      native) $IMU_BIN $SHARE/imu.ring 9615 >> $LOG/s20cam.log 2>&1 & ;;  # 104 Hz, as openpilot and the phone ROM
      root) S20_IMU_ROOT=1 sh $S20/android/s20cam.sh imu >> $LOG/s20cam.log 2>&1 & ;;
      *) sh $S20/android/s20cam.sh imu >> $LOG/s20cam.log 2>&1 & ;;
    esac
    say "imu: bridge started ($user)" >> $LOG/s20cam.log
    sleep 6  # the bridge starts and writes the ring anew
    last=$(imu_count); slow=0; first=1
    while imu_running; do
      sleep 2
      n=$(imu_count)
      case "$n$last" in *[!0-9]*|"") last=$n; continue ;; esac
      if [ $first = 1 ]; then
        first=0
        if [ $user != shell ] && [ $((n - last)) -lt 75 ]; then
          say "imu: $user: only $((n - last)) records in 2 s, $(imu_next $user) from now on (until reboot)" >> $LOG/s20cam.log
          imu_next $user > $IMU_USER_FILE
          imu_kill
          break
        fi
        echo $user > $IMU_USER_FILE
      fi
      if [ $((n - last)) -lt 75 ]; then slow=$((slow + 1)); else slow=0; fi
      if [ $slow = 2 ]; then
        say "imu: slow ($((n - last)) records in 2 s), sensor service: marking the shell uid active again" >> $LOG/s20cam.log
        dumpsys sensorservice 2>/dev/null | grep -i -m 3 "uid.*2000\|idle" >> $LOG/s20cam.log
        cmd sensorservice set-uid-state com.android.shell active 2>/dev/null
      elif [ $slow -ge 3 ]; then
        say "imu: still slow ($((n - last)) records in 2 s), restarting the IMU bridge" >> $LOG/s20cam.log
        imu_kill
        break
      fi
      last=$n
    done
    if [ $first = 1 ] && [ $user != shell ]; then  # ended before its first check (could not start, or refused)
      say "imu: $user ended at once, $(imu_next $user) from now on (until reboot)" >> $LOG/s20cam.log
      imu_next $user > $IMU_USER_FILE
    fi
    say "imu: bridge stopped, starting it again" >> $LOG/s20cam.log
    imu_kill
    sleep 1
  done
}

# the IMU bridge loop (HAL camera mode): one at a time
imu_start() {
  alive imuloop && return
  pkill -f "autostart.sh imuloop" 2>/dev/null; imu_kill  # never two IMU writers
  setsid sh $SELF imuloop > /dev/null 2>&1 & echo $! > $RUN/imuloop.pid
  say "IMU on" >> $LOG/autostart.log
}
imu_stop() {
  alive imuloop || return
  kill -TERM "$(cat $RUN/imuloop.pid)" 2>/dev/null; rm -f $RUN/imuloop.pid
  pkill -f "autostart.sh imuloop" 2>/dev/null; imu_kill
  say "IMU off" >> $LOG/autostart.log
}

camloop() {
  quick=0; nfail=0
  while true; do
    rotate $LOG/s20cam.log
    c=$(cammode); args=""
    [ $c = uw ] && args="road=2 wide=2"
    # both cameras at once (like a comma): the camera service patch (s20/android/campatch.sh, until reboot) lets the
    # main and the ultra-wide stream together; like comma's cameras, one road and one wide frame per 50 ms: the bridge
    # copies the road frames on the 20 Hz grid and the wide frame closest in time to each (PairPicker), s20camerad pairs them
    if [ $c = dual ]; then
      if sh $S20/android/campatch.sh ensure >> $LOG/s20cam.log 2>&1; then
        args="road=0 wide=2 pick=pair"
      else  # patch not possible (another Android build?): both frames from the ultra-wide alone, as before
        say "dual cameras: camera service patch failed, ultra-wide alone instead" >> $LOG/s20cam.log
        c=uw; args="road=2 wide=2"
      fi
    fi
    ringdir
    echo $c > $SHARE/cam_active.txt; chmod 644 $SHARE/cam_active.txt
    say "camera bridge start (camera $c)" >> $LOG/s20cam.log
    t0=$(cut -d. -f1 /proc/uptime)
    if [ $c = hal ]; then
      # both cameras straight from the camera HAL (the default; s20cam halauto, as root: no camera service, frames as
      # dma-bufs to s20camerad); the IMU from its own process (imuloop), which powerloop starts with the ignition and
      # which goes on across camera bridge restarts (each restart was an IMU gap: 'sensor data invalid')
      imu_start
      # the screen app's camera view while openpilot's s20camerad does not run (manager mode preview)
      sh $S20/chroot/enter_chroot.sh "bash /root/openpilot/s20/camerad/halpreview.sh" >> $LOG/s20cam.log 2>&1 &
      # the native bridge (android/cam/s20halcam: halauto in C++, no Java VM: less memory and heat, starts at once);
      # the Java one when share/cam_bridge says java, or for the rest of the boot once the native one could not run
      # (halcam_failed holds the boot's id)
      bridge=native
      [ "$(cat $SHARE/cam_bridge 2>/dev/null)" = java ] && bridge=java
      [ -x $S20/android/cam/s20halcam ] || bridge=java
      [ "$(cat $RUN/halcam_failed 2>/dev/null)" = "$(cat /proc/sys/kernel/random/boot_id)" ] && bridge=java
      say "camera bridge: $bridge" >> $LOG/s20cam.log
      if [ $bridge = native ]; then
        $S20/android/cam/s20halcam >> $LOG/s20cam.log 2>&1
      else
        CLASSPATH=$S20/android/s20cam.jar app_process / s20cam.Main halauto >> $LOG/s20cam.log 2>&1
      fi
      r=$?; pkill -f "halpreview" 2>/dev/null
      say "camera bridge exited ($r), restarting in 3 s" >> $LOG/s20cam.log
      # the native bridge ended within a minute (a call this phone's libraries lack, no frames, a crash) twice in a
      # row: the Java bridge until the next boot
      if [ $bridge = native ] && [ $(( $(cut -d. -f1 /proc/uptime) - t0 )) -lt 60 ]; then nfail=$((nfail + 1)); else nfail=0; fi
      if [ $nfail -ge 2 ]; then
        cat /proc/sys/kernel/random/boot_id > $RUN/halcam_failed
        say "camera bridge: the native one failed twice in a row, the Java one until reboot" >> $LOG/s20cam.log
        nfail=0
      fi
      sleep 3; continue
    fi
    sh $S20/android/s20cam.sh auto ctrl=off $args >> $LOG/s20cam.log 2>&1
    say "camera bridge exited ($?), restarting in 3 s" >> $LOG/s20cam.log
    # both cameras keep failing (a camera evicted within seconds): the ultra-wide alone for the rest of this boot,
    # instead of the preview going dark / bright with every restart
    if [ $c = dual ] && [ $(( $(cut -d. -f1 /proc/uptime) - t0 )) -lt 15 ]; then quick=$((quick + 1)); else quick=0; fi
    if [ $quick -ge 3 ]; then
      cat /proc/sys/kernel/random/boot_id > $RUN/dual_failed
      say "dual cameras: the bridge failed 3 times in a row, ultra-wide alone until reboot" >> $LOG/s20cam.log
      quick=0
    fi
    sleep 3
  done
}

pilotloop() {
  child=""
  # Android puts us in the "foreground" cpuset (cores 0-6): the prime core 7, where comma pins the driving model,
  # is left out and that pinning is refused. The top-app cpuset has all 8; openpilot started from here inherits it
  for f in /dev/cpuset/top-app/cgroup.procs /dev/cpuset/top-app/tasks; do
    [ -f $f ] && echo $$ > $f 2>/dev/null && { say "openpilot in the top-app cpuset (cores $(cat /dev/cpuset/top-app/cpus 2>/dev/null))" >> $LOG/openpilot.log; break; }
  done
  # stop only our own openpilot: the shared pid file may already be the next loop's (stop() waits for us, but the
  # trap runs late, after the current sleep)
  trap '[ -n "$child" ] && { kill -TERM -$child 2>/dev/null; kill -TERM $child 2>/dev/null; }; exit 0' TERM INT
  while true; do
    rotate $LOG/openpilot.log
    m=$(mode)
    say "openpilot start (mode $m)" >> $LOG/openpilot.log
    # own session/process group, so stopping it also stops everything openpilot started in the chroot
    # in the chroot's tmux session "comma" (APM "tmux log"); s20/tmux_launch.sh waits while it runs
    setsid sh $S20/chroot/enter_chroot.sh "bash /root/openpilot/s20/tmux_launch.sh $m" >> $LOG/openpilot.log 2>&1 &
    child=$!
    echo $child > $RUN/openpilot.pid
    while kill -0 $child 2>/dev/null; do sleep 2; done
    # stopped on purpose (mode change, restart, update): no error screen
    if [ -f $RUN/stopping ]; then say "openpilot stopped (on purpose)" >> $LOG/openpilot.log; exit 0; fi
    say "openpilot exited, restarting in 5 s" >> $LOG/openpilot.log
    # for the app's error screen (comma-like): when it stopped and the end of its log
    { date +%s; tail -n 40 $LOG/openpilot.log; } > $SHARE/op_error.tmp 2>/dev/null
    chmod 644 $SHARE/op_error.tmp; mv -f $SHARE/op_error.tmp $SHARE/op_error.txt
    sleep 5
  done
}

# phone actions asked by the screen app (settings -> device / S20): the app cannot get root without a Magisk prompt,
# so it drops a file with one word into $RUN_CMD and this root loop does it. Only these words are accepted.
cmdloop() {
  mkdir -p $RUN_CMD && chmod 777 $RUN_CMD
  bootwarn on >> $LOG/autostart.log 2>&1  # always on (no setting): writes only when misc is all zero, else leaves it
  while true; do
    for f in $RUN_CMD/*.cmd; do
      [ -f "$f" ] || continue
      a=$(head -c 32 "$f" | tr -cd 'a-z_'); rm -f "$f"
      say "app asked: $a" >> $LOG/autostart.log
      case "$a" in
        # Android's own reboot / power off (saves data itself); without the old "sync" first, which could take ~20 s
        reboot) svc power reboot 2>/dev/null || reboot ;;
        landscape) landscape_lock open >> $LOG/autostart.log 2>&1 ;;  # the app opens Android's screens
        poweroff) svc power shutdown 2>/dev/null || reboot -p ;;
        restart) setsid sh $SELF restart >> $LOG/autostart.log 2>&1 & ;;
        mode_manager) setsid sh $SELF mode manager >> $LOG/autostart.log 2>&1 & ;;
        mode_demo) setsid sh $SELF mode demo >> $LOG/autostart.log 2>&1 & ;;
        update) setsid sh $SELF update >> $LOG/autostart.log 2>&1 & ;;
        # apply now, also with the car on (the settings' "업데이트 적용"): an update downloading right now goes on to apply
        update_now) touch $RUN/update_now
          alive update || setsid sh $SELF update now >> $LOG/autostart.log 2>&1 & ;;
        # full rebuild: launch_s20.sh cleans (scons -c) and builds everything again at the next start
        rebuild) rm -f /data/s20pilot/rootfs/root/.s20_built; touch /data/s20pilot/rootfs/root/.s20_clean_build
          setsid sh $SELF restart >> $LOG/autostart.log 2>&1 & ;;
        # camera choice; modeld picks its inputs when it starts, so the camera bridge and openpilot restart
        cam_main|cam_uw|cam_dual|cam_hal)
          echo "${a#cam_}" > $CAM_FILE; chmod 644 $CAM_FILE
          setsid sh $SELF restart >> $LOG/autostart.log 2>&1 & ;;
        # the early boot screen and the auto-boot rule in the Magisk boot image (s20/bootspin/install.sh), for
        # `s20bootspin` in SSH
        bootspin_install|bootspin_remove|bootspin_status|bootspin_autoboot_on|bootspin_autoboot_off|bootspin_autoboot_check)
          sh $S20/bootspin/install.sh "${a#bootspin_}" > $SHARE/bootspin.tmp 2>&1; chmod 644 $SHARE/bootspin.tmp
          mv -f $SHARE/bootspin.tmp $SHARE/bootspin.txt ;;
        campatch_on|campatch_off|campatch_status)  # camera service cost limit 300 (s20/android/campatch.sh), `s20campatch`
          sh $S20/android/campatch.sh "${a#campatch_}" > $SHARE/campatch.tmp 2>&1; chmod 644 $SHARE/campatch.tmp
          mv -f $SHARE/campatch.tmp $SHARE/campatch.txt ;;
        halprobe_main|halprobe_wide)  # direct camera HAL bridge test for `s20halprobe` (25 s, camera must be free)
          c=0; [ "$a" = halprobe_wide ] && c=2
          if cam_bridge_running; then
            echo "camera in use by the camera bridge: switch to manager mode (offroad) first" > $SHARE/halprobe.txt
          else
            ( CLASSPATH=$S20/android/s20cam.jar app_process / s20cam.Main hal cam=$c w=1920 h=1440 rate=20 secs=25 > $SHARE/halprobe.txt 2>&1
              chmod 644 $SHARE/halprobe.txt
              cp -f $SHARE/halcam${c}_nv12.png $SHARE/halcam${c}_nv21.png /sdcard/Download/ 2>/dev/null ) &  # to look at
            sleep 0.3; chmod 644 $SHARE/halprobe.txt 2>/dev/null
          fi ;;
        rec_toggle)  # the driving screen's record button
          if [ -f $REC_FLAG ]; then rec_stop; else rec_start; fi ;;
        buzz_test) buzz 2 ;;  # `s20buzz`: the reboot vibration, to try it
        buzz_probe)  # `s20buzz probe`: every way to vibrate, one by one 4 s apart, to find the one that moves the motor
          ( o=$SHARE/buzzprobe.txt; t=/sys/class/timed_output
            { echo "vibrate_on=$(settings get system vibrate_on) haptic=$(settings get system haptic_feedback_enabled) ringer=$(settings get global mode_ringer)"
              for d in $t/*; do echo "$d: $(for f in enable intensity force_touch_intensity haptic_engine motor_type multi_freq; do [ -r $d/$f ] && printf '%s=%s ' $f "$(cat $d/$f 2>/dev/null | tr '\n' ' ')"; done)"; done
              echo "vibrators: $(cmd vibrator_manager list 2>&1 | tr '\n' ' ')"
            } > $o 2>&1; chmod 644 $o
            n=1
            for d in $t/vibrator $t/vib; do
              [ -w $d/intensity ] && echo 10000 > $d/intensity 2>/dev/null
              echo "$n: $d/enable 1000 ms -> $(echo 1000 > $d/enable 2>&1 && echo ok)" >> $o; sleep 4; n=$((n + 1))
            done
            echo "$n: cmd vibrator_manager oneshot 1000 ms full amplitude -> $(cmd vibrator_manager synced -f -d s20 oneshot -a 1000 255 2>&1 && echo ok)" >> $o; sleep 4; n=$((n + 1))
            echo "$n: cmd vibrator_manager single 1000 ms -> $(cmd vibrator_manager single -f -d s20 oneshot 1000 2>&1 && echo ok)" >> $o; sleep 4
            echo "done" >> $o ) & ;;
        thermal)  # read only, for `s20thermal`
          thermal_report > $SHARE/thermal.tmp 2>&1; chmod 644 $SHARE/thermal.tmp; mv -f $SHARE/thermal.tmp $SHARE/thermal.txt ;;
        camhal)  # read only, for `s20camhal`: which camera HAL / buffer allocator interfaces this phone has (direct HAL bridge)
          { echo "android $(getprop ro.build.version.release) sdk $(getprop ro.build.version.sdk), vendor sdk $(getprop ro.vendor.build.version.sdk), $(getprop ro.lineage.display.version)"
            echo "persist.vendor.camera.fdcontrol=$(getprop persist.vendor.camera.fdcontrol)"
            echo "--- HIDL (lshal)"; lshal -i 2>/dev/null | grep -i -E "camera|allocator|mapper" | head -n 30
            echo "--- AIDL (service list)"; service list 2>/dev/null | grep -i -E "camera|allocator" | head -n 20
            echo "--- processes"; ps -A -o PID,USER,NAME 2>/dev/null | grep -i -E "camera|allocator" | head -n 20
            echo "--- /dev/dma_heap"; ls /dev/dma_heap 2>/dev/null | tr '\n' ' '; echo
            echo "--- vendor camera libs"; ls /vendor/lib64/hw 2>/dev/null | grep -i -E "camera|gralloc|mapper" | head -n 20
            echo "--- camera ids"; dumpsys media.camera 2>/dev/null | grep -E "Camera ID|Facing|Device version|Resource cost|Conflicting" | head -n 40
          } > $SHARE/camhal.tmp 2>&1; chmod 644 $SHARE/camhal.tmp; mv -f $SHARE/camhal.tmp $SHARE/camhal.txt ;;
        camlib)  # the camera service library to the Download folder, for patching its camera cost limit (read only)
          { # where cameraserver really loads it from (Android 16 moved things around): its memory map, then a search
            cs=$(pidof cameraserver | cut -d' ' -f1)
            f=$(grep -o '/[^ ]*libcameraservice[^ ]*\.so' /proc/$cs/maps 2>/dev/null | head -n 1)
            [ -n "$f" ] || f=$(find /system /system_ext /apex /vendor -name 'libcameraservice*.so' 2>/dev/null | head -n 1)
            # Android 16: the camera service is linked into the cameraserver program itself
            [ -n "$f" ] || f=$(readlink /proc/$cs/exe 2>/dev/null)
            echo "cameraserver pid $cs, its camera service library: ${f:-not found}"
            grep -o '/[^ ]*camera[^ ]*\.so' /proc/$cs/maps 2>/dev/null | sort -u | head -n 20 | sed 's/^/  loaded: /'
            if [ -n "$f" ] && cp -f "$f" $SHARE/libcameraservice.so; then
              chmod 644 $SHARE/libcameraservice.so; cp -f "$f" /sdcard/Download/libcameraservice.so 2>/dev/null
              echo "copied $f ($(stat -c %s "$f") bytes, sha256 $(sha256sum "$f" | cut -d' ' -f1))"
            fi
            echo "android $(getprop ro.build.version.release) sdk $(getprop ro.build.version.sdk), $(getprop ro.lineage.display.version)"
            echo "in the phone's Download folder: libcameraservice.so (send it from the Files app)"; } > $SHARE/camlib.tmp 2>&1
          chmod 644 $SHARE/camlib.tmp; mv -f $SHARE/camlib.tmp $SHARE/camlib.txt ;;
        camdiag)  # can two cameras stream at once (s20/android/camdiag.sh) for `s20camdiag` in SSH; restarts openpilot
          sh $S20/android/camdiag.sh > $SHARE/camdiag.tmp 2>&1; chmod 644 $SHARE/camdiag.tmp; mv -f $SHARE/camdiag.tmp $SHARE/camdiag.txt ;;
        camlist)  # the camera list (s20cam.sh list) for `s20camlist` in SSH: read-only, no camera is opened
          sh $S20/android/s20cam.sh list > $SHARE/camlist.tmp 2>&1; chmod 644 $SHARE/camlist.tmp; mv -f $SHARE/camlist.tmp $SHARE/camlist.txt ;;
        bootlogo_list)  # Samsung boot screen pictures (up_param) for `s20bootlogo` in SSH: backup + list, read only
          sh $S20/android/bootlogo.sh list > $SHARE/bootlogo.tmp 2>&1; chmod 644 $SHARE/bootlogo.tmp; mv -f $SHARE/bootlogo.tmp $SHARE/bootlogo.txt ;;
        boottime)  # boot stage times (ro.boottime.*, ns after the kernel started) for `s20boottime` in SSH, read only
          { echo "uptime $(cut -d' ' -f1 /proc/uptime)"; getprop | grep -E "ro\.boottime\.|boot_completed|bootanim|ro\.bootmode"
            echo "---- android boot progress (events log: name, ms after boot)"
            logcat -d -b events 2>/dev/null | grep -E "boot_progress_|sf_stop_bootanim|wm_boot_animation_done" | sed -E 's/.*(boot_progress_[a-z_]+|sf_stop_bootanim|wm_boot_animation_done)[^0-9]*([0-9]+).*/\1 \2/' | head -n 20
            echo "---- s20 marks (name, s after boot)"; cat $SHARE/boot_marks 2>/dev/null
            echo "---- slow init steps and waits (kernel log, times in s)"
            dmesg 2>/dev/null | grep -E "init: .*(took [0-9]{3,}ms|took [0-9]+\.[0-9]+s|[Ww]ait|processing action \((early-fs|fs|post-fs|post-fs-data|zygote-start|late-fs|boot)\))|starting service '(surfaceflinger|bootanim|zygote|vold|apexd)'|[Mm]agisk|s20spin" | head -n 60
            echo "---- filesystems (what mount_all spent its time on)"
            dmesg 2>/dev/null | grep -iE "fs_mgr|fsck|f2fs|e2fsck|EXT4-fs \(|quota|checkpoint|wait_for_file|Waiting for|timed out" | head -n 40
            echo "---- vold / keys / fsck (logcat, seconds after boot)"
            logcat -d -b main,system,crash -v monotonic 2>/dev/null | grep -iE "vold|keymaster|keymint|fsck|fs_mgr|f2fs|MetadataCrypt|KeyStorage|secure_element|qsee|Waiting for|timed out" | awk '$1+0 < 25' | head -n 60
            echo "---- kernel log lines dropped (ratelimit)"; dmesg 2>/dev/null | grep -c "suppressed"
            echo "---- fstab (late)"; grep -vE "^#|^$" /vendor/etc/fstab.qcom 2>/dev/null | grep -iE "latemount|/data|sdcard|wait" | head -n 15
            echo "---- magisk (log)"; grep -iE "post-fs-data|late_start|module|timeout|blocking" /cache/magisk.log 2>/dev/null | head -n 20
            ls /data/adb/modules 2>/dev/null | tr '\n' ' '; echo; ls /data/adb/post-fs-data.d 2>/dev/null | tr '\n' ' '; echo
          } > $SHARE/boottime.tmp 2>&1; chmod 644 $SHARE/boottime.tmp; mv -f $SHARE/boottime.tmp $SHARE/boottime.txt ;;
        gpscheck)  # Android side of the GPS (permission, location on, satellites) for s20/tests/gps_stat.sh, read only
          { echo "location enabled: $(cmd location is-location-enabled 2>&1)"
            echo "app permission: $(dumpsys package $PKG 2>/dev/null | grep -m1 'ACCESS_FINE_LOCATION' | tr -s ' ')"
            echo "app running: $(pidof $PKG >/dev/null && echo yes || echo no)"
            dumpsys location 2>/dev/null | grep -iE "gps provider|last location|ai\.s20|satellite|TTFF|fix" | head -n 15
          } > $SHARE/gpscheck.tmp 2>&1; chmod 644 $SHARE/gpscheck.tmp; mv -f $SHARE/gpscheck.tmp $SHARE/gpscheck.txt ;;
        # Bluetooth remote (s20/glb/bt_remote): Bluetooth on, and Android's Bluetooth settings for pairing
        bt_on) cmd bluetooth_manager enable >/dev/null 2>&1 || svc bluetooth enable 2>/dev/null ;;
        bt_settings) am start -a android.settings.BLUETOOTH_SETTINGS >/dev/null 2>&1 ;;
        wifi_on) cmd wifi set-wifi-enabled enabled ;;
        wifi_off) cmd wifi set-wifi-enabled disabled ;;
        wifi_scan)
          # Wi-Fi on first; scan up to 4 times (a scan can take longer than one wait, or be throttled); nothing found:
          # a "# " line with the likely reason for the screen (Wi-Fi off, location off, the hotspot on)
          cmd wifi status 2>/dev/null | grep -q "Wifi is enabled" || { cmd wifi set-wifi-enabled enabled; sleep 3; }
          n=0
          while [ $n -lt 4 ]; do
            cmd wifi start-scan > /dev/null 2>&1; sleep 3
            cmd wifi list-scan-results > $SHARE/wifi_scan.tmp 2>&1
            grep -qE '([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}' $SHARE/wifi_scan.tmp && break
            n=$((n + 1))
          done
          if ! grep -qE '([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}' $SHARE/wifi_scan.tmp; then
            why="Wi-Fi $(cmd wifi status 2>/dev/null | grep -q 'Wifi is enabled' && echo 켜짐 || echo 꺼짐)"
            why="$why, 위치 $(cmd location is-location-enabled 2>/dev/null | grep -q true && echo 켜짐 || echo 꺼짐)"
            ip -4 -o addr 2>/dev/null | grep -qE ' (swlan0|ap0|wlan1) ' && why="$why, 핫스팟 켜짐 (끄고 다시)"
            echo "# 찾은 와이파이 없음: $why" >> $SHARE/wifi_scan.tmp
            say "wifi scan: nothing found ($why)" >> $LOG/autostart.log
          fi
          chmod 644 $SHARE/wifi_scan.tmp; mv -f $SHARE/wifi_scan.tmp $SHARE/wifi_scan.txt ;;
        wifi_settings) am start -a android.settings.WIFI_SETTINGS >/dev/null 2>&1 ;;
        wifi_connect)
          # 3 lines from the app: SSID, password, security (open/wpa2/wpa3). The password is not logged and the file goes
          f2=$RUN_CMD/wifi_connect.txt
          if [ -f $f2 ]; then
            { read -r ssid; read -r pass; read -r sec; } < $f2; rm -f $f2
            case "$sec" in open|owe|wpa2|wpa3) ;; *) sec=wpa2 ;; esac
            if [ "$sec" = open ]; then r=$(cmd wifi connect-network "$ssid" open 2>&1)
            else r=$(cmd wifi connect-network "$ssid" "$sec" "$pass" 2>&1); fi
            pass=""
            echo "$(date +%T) $ssid: $r" > $SHARE/wifi_result.txt; chmod 644 $SHARE/wifi_result.txt
            say "wifi connect $ssid ($sec): $r" >> $LOG/autostart.log
          fi ;;
        *) say "ignored: $a" >> $LOG/autostart.log ;;
      esac
    done
    sleep 0.3
  done
}

# like comma devices: the camera and full GPU/CPU speed only while driving (started), in demo mode or during the app's
# camera preview; offroad the camera is off and the phone saves power. Stays on 30 s after driving stops.
# Qualcomm's thermal-engine stays stopped: on top of the kernel's own thermal limits it lowers GPU
# clock, backlight and charging by itself, without warning. What is left is the kernel's limits (per-chip throttling)
# and openpilot's (hardwared: no engaging from 96 C, disengaged at 107 C). Its init service name differs between
# builds: every running init service with "thermal-engine" in its name; checked every powerloop round.
thermal_engines() { getprop | sed -n 's/^\[init\.svc\.\([^]]*thermal-engine[^]]*\)\]: \[running\].*/\1/p'; }
thermal_apply() {
  for svc in $(thermal_engines); do
    # init's own stop (ctl.stop): a plain "stop" here is this script's stop() (it stopped openpilot every round)
    setprop ctl.stop $svc && say "thermal: stopped $svc" >> $LOG/autostart.log
  done
}

# Screen recorder (the record button on the driving screen): Android's own screenrecord (the
# hardware video encoder) records the display, in 3-minute files (its longest), to YYYYMMDD-HHMMSS.mp4 in the chroot's
# /root/videos (SFTP / SSH, port 8022) until stopped (the button again, or offroad). The oldest recordings go while
# less than 2 GB is free. Not /sdcard (/data/media/0): that folder is file-based encrypted and its key is not in this
# process's keyring (mkdir there failed: "Required key not available"); /data/s20pilot, like the rootfs, is fine.
REC_DIR=$ROOTFS/root/videos
REC_FLAG=$RUN/recording
rec_start() {
  [ -f $REC_FLAG ] && return
  touch $REC_FLAG
  setsid sh $SELF recloop > /dev/null 2>&1 < /dev/null &
}
rec_stop() {
  [ -f $REC_FLAG ] || return
  rm -f $REC_FLAG
  pkill -INT -x screenrecord 2>/dev/null  # SIGINT: screenrecord finishes the file properly
}
recloop() {
  mkdir -p $REC_DIR
  say "screen recording on ($REC_DIR)" >> $LOG/autostart.log
  while [ -f $REC_FLAG ]; do
    while [ "$(df -k /data | awk 'NR==2 {print $4}')" -lt 2097152 ]; do
      o=$(ls -tr $REC_DIR/*.mp4 2>/dev/null | head -n 1); [ -n "$o" ] || break
      rm -f "$o" && say "screen recording: deleted $o (less than 2 GB free)" >> $LOG/autostart.log
    done
    f=$REC_DIR/$(date +%Y%m%d-%H%M%S).mp4
    { date +%s; basename $f; } > $SHARE/rec.txt; chmod 644 $SHARE/rec.txt
    screenrecord --bit-rate 4000000 --time-limit 180 $f >> $LOG/autostart.log 2>&1
    [ -f $f ] || say "screen recording: $f not written (log above)" >> $LOG/autostart.log
    chmod 644 $f 2>/dev/null
  done
  rm -f $SHARE/rec.txt
  say "screen recording off" >> $LOG/autostart.log
}

# battery charged up to 85 % (fixed): in the car the phone is always on power, and kept full and hot the battery wears
# and can swell. The Samsung battery driver's batt_full_capacity (One UI's "protect battery"); written when it differs
# (every powerloop round).
BATT_FULL=/sys/class/power_supply/battery/batt_full_capacity
CHARGE_LIMIT=85
charge_apply() {
  [ -f $BATT_FULL ] || return
  cur=$(cat $BATT_FULL 2>/dev/null)
  case "$cur" in "$CHARGE_LIMIT"|"$CHARGE_LIMIT "*) return ;; esac
  echo $CHARGE_LIMIT > $BATT_FULL 2>/dev/null && say "battery: charge limit $CHARGE_LIMIT % (was $cur)" >> $LOG/autostart.log
}

# ---- USB power from the panda (the phone then sees the red panda as a charger: battery/online 30, TIMEOUT).
# Over USB-C the phone is the USB host and, by USB-C's rules, also turns its own 5 V output (OTG) on for the panda:
# here battery/online reads 21 (OTG), the phone powers the panda from its battery terminals. The panda puts its own
# 5 V on the cable (red panda: usb load switch on, board/boards/red.h; black panda: the s20 firmware turns it on), so
# the phone's output goes off while pandad talks to the panda, and the panda's 5 V then feeds the phone.
#  - switched only offroad or in the 30 s after the panda showed up (ignition on), never in the middle of a drive
#  - while the panda is being flashed (bootstub, the STM32's DFU) the phone's output is on: there the panda's own may not
#  - fail-safe, the output back on and kept on (OTG_FAIL says why; delete it to try again): the panda drops off the bus
#    within 10 s of the output going off, or 3 times in 10 minutes with it off (more than the car being turned off)
#  - the panda gone (car off) with the cable still in: the output back on, the next connection starts as before
OTG=${OTG:-/sys/class/power_supply/otg/online}
PSY=${PSY:-/sys/class/power_supply}
USB_DEV=${USB_DEV:-/sys/bus/usb/devices}
TYPEC=${TYPEC:-/sys/class/typec}
USB_ROLE=${USB_ROLE:-/sys/devices/platform/soc/a600000.ssusb/mode}  # host / peripheral: usbrole.sh (usbloop) sets it
USB_HOST_ONLY=${USB_HOST_ONLY:-/data/s20pilot/usb_host}
OTG_FAIL=${OTG_FAIL:-/data/s20pilot/otg_fail}
OTG_OURS=$RUN/otg_off_at    # when this script turned the output off (gone once it is on again)
OTG_OK=$RUN/otg_ok          # "stays connected" written to the log once per turn off
OTG_DROPS=$RUN/otg_drops    # the last drops of the panda with the output off (times)
PANDA_SEEN=$RUN/panda_seen_at
panda_mode() {  # app | flash | none
  m=none
  for d in $USB_DEV/*; do
    [ -f $d/idVendor ] || continue
    case "$(cat $d/idVendor 2>/dev/null):$(cat $d/idProduct 2>/dev/null)" in
      bbaa:ddcc|3801:ddcc) m=app ;;
      bbaa:ddee|3801:ddee|0483:df11) echo flash; return ;;
    esac
  done
  echo $m
}
# pandad talks to it (after any flashing): the screen data names the panda
panda_up() {
  grep -q '"panda":"[a-zA-Z]' $SHARE/ui.json 2>/dev/null && [ $(( $(date +%s) - $(stat -c %Y $SHARE/ui.json 2>/dev/null || echo 0) )) -lt 10 ]
}
usbc_attached() { [ ! -d $TYPEC ] || ls -d $TYPEC/port*-partner > /dev/null 2>&1; }
usb_power() {
  echo "usb role $(cat $USB_ROLE 2>/dev/null || echo ?)$([ -f $USB_HOST_ONLY ] && echo ' (host always)'), $(PSY=$PSY sh $S20/android/usbrole.sh power)"
}
otg_on() {  # $1: why; only with the cable in (an empty port gets no 5 V)
  [ "$(cat $OTG 2>/dev/null)" = 0 ] && usbc_attached || return 1
  echo 1 > $OTG 2>/dev/null
  say "usb: phone's 5 V output on again ($1)" >> $LOG/autostart.log
}
otg_apply() {
  [ -f $OTG ] || return
  now=$(date +%s)
  case "$(panda_mode)" in
    app)
      [ -f $PANDA_SEEN ] || echo $now > $PANDA_SEEN
      [ -f $OTG_FAIL ] && return
      if [ -f $OTG_OURS ]; then
        [ -f $OTG_OK ] || [ $((now - $(cat $OTG_OURS))) -lt 10 ] && return
        touch $OTG_OK
        if [ "$(cat $OTG 2>/dev/null)" = 0 ]; then
          say "usb: the panda stays connected with the phone's 5 V off: $(usb_power)" >> $LOG/autostart.log
        else  # the phone's USB-C side turned it on again by itself: not fought over
          rm -f $OTG_OURS
          echo "the phone turned its 5 V output on again by itself" > $OTG_FAIL
          say "usb: $(cat $OTG_FAIL), left on ($(usb_power))" >> $LOG/autostart.log
        fi
        return
      fi
      [ "$(cat $OTG 2>/dev/null)" = 1 ] && panda_up || return
      onroad && [ $((now - $(cat $PANDA_SEEN))) -gt 30 ] && return
      echo 0 > $OTG 2>/dev/null
      if [ "$(cat $OTG 2>/dev/null)" = 0 ]; then
        echo $now > $OTG_OURS; rm -f $OTG_OK
        say "usb: phone's 5 V to the panda off, the panda's 5 V powers the phone ($(usb_power))" >> $LOG/autostart.log
      else
        echo "the phone's 5 V output does not turn off on this kernel" > $OTG_FAIL
        say "usb: $(cat $OTG_FAIL), left on" >> $LOG/autostart.log
      fi ;;
    flash)
      [ -f $OTG_OURS ] && { rm -f $OTG_OURS $OTG_OK; otg_on "the panda is being flashed"; } ;;
    none)
      rm -f $PANDA_SEEN
      [ -f $OTG_OURS ] || return
      off_at=$(cat $OTG_OURS); rm -f $OTG_OURS $OTG_OK
      if [ $((now - off_at)) -lt 10 ]; then
        echo "the panda dropped off $((now - off_at)) s after the phone's 5 V went off" > $OTG_FAIL
      else
        { tail -n 2 $OTG_DROPS 2>/dev/null; echo $now; } > $OTG_DROPS.tmp; mv -f $OTG_DROPS.tmp $OTG_DROPS
        first=$(head -n 1 $OTG_DROPS)
        [ $(wc -l < $OTG_DROPS) -ge 3 ] && [ $((now - first)) -lt 600 ] && \
          echo "the panda dropped off 3 times in $((now - first)) s with the phone's 5 V off" > $OTG_FAIL
      fi
      if [ -f $OTG_FAIL ]; then
        say "usb: $(cat $OTG_FAIL): the phone's 5 V on again and kept on (delete $OTG_FAIL to try again)" >> $LOG/autostart.log
        otg_on "fail-safe"
      else
        otg_on "the panda is gone (car off), the next connection as before" || say "usb: the panda is gone (car off)" >> $LOG/autostart.log
      fi ;;
  esac
}

# ---- auto-boot: the auto-boot rule (s20/bootspin/s20autoboot.rc) in the Magisk boot image, put in
# by itself once per boot (offroad) when it is missing or older (a Magisk update writes a new boot image); not when
# turned off (`s20bootspin autoboot_off`), and a failed write is not tried again for the same rule
AB_OFF=${AB_OFF:-/data/s20pilot/autoboot_off}
AB_FAIL=${AB_FAIL:-/data/s20pilot/autoboot_fail}
autoboot_apply() {
  [ -f $AB_OFF ] || [ ! -x ${MB:-/data/adb/magisk/magiskboot} ] || [ ! -f $S20/bootspin/s20autoboot.rc ] && return
  id=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
  [ "$id" = "$(cat $RUN/autoboot_boot 2>/dev/null)" ] && return
  echo "$id" > $RUN/autoboot_boot
  sum=$(md5sum $S20/bootspin/s20autoboot.rc | cut -d' ' -f1)
  [ "$sum" = "$(cat $AB_FAIL 2>/dev/null)" ] && return
  r=$(sh $S20/bootspin/install.sh autoboot_check 2>&1 | tail -n 1)
  case "$r" in
    "autoboot: same") return ;;
    "autoboot: missing"|"autoboot: differs") ;;
    *) say "auto-boot: boot image not checked ($r)"; return ;;
  esac
  out=$(sh $S20/bootspin/install.sh autoboot_install 2>&1)
  if echo "$out" | grep -q '^written'; then
    say "auto-boot: rule ${r#autoboot: } in the boot image, written (from the next boot): $(echo $out | tr '\n' ' ' | tail -c 200)"
  else
    echo "$sum" > $AB_FAIL
    say "auto-boot: writing the boot image failed, not tried again for this rule: $(echo $out | tr '\n' ' ' | tail -c 400)"
  fi
}

# read only, for `s20thermal`: who limits the phone's temperature and at which temperatures
thermal_report() {
  echo "--- thermal services"; getprop | grep -i 'init\.svc\..*therm'
  echo "--- thermal processes"; ps -A -o PID,USER,NAME 2>/dev/null | grep -i therm
  echo "--- zones (type temp policy: trips type@C)"
  for z in /sys/class/thermal/thermal_zone*; do
    t=$(cat $z/type 2>/dev/null)
    case "$t" in *cpu*|*gpu*|*skin*|*batt*|*xo*|*quiet*|*ap*|*soc*) ;; *) continue ;; esac
    trips=""
    for tp in $z/trip_point_*_temp; do
      [ -f $tp ] || continue
      n=${tp%_temp}; trips="$trips $(cat ${n}_type 2>/dev/null)@$(( $(cat $tp) / 1000 ))"
    done
    echo "$t $(( $(cat $z/temp 2>/dev/null) / 1000 ))C $(cat $z/policy 2>/dev/null) $(cat $z/mode 2>/dev/null):$trips"
  done
  echo "--- cooling devices now (cur/max)"
  for c in /sys/class/thermal/cooling_device*; do
    t=$(cat $c/type 2>/dev/null); case "$t" in *cpu*|*gpu*|*backlight*|*batt*|*thermal-cluster*) ;; *) continue ;; esac
    echo "$t $(cat $c/cur_state)/$(cat $c/max_state)"
  done
  B=/sys/class/power_supply/battery
  echo "--- battery: $(cat $B/capacity 2>/dev/null) %, $(cat $B/status 2>/dev/null), $(( $(cat $B/temp 2>/dev/null || echo 0) / 10 )) C, charge limit (batt_full_capacity): $(cat $B/batt_full_capacity 2>/dev/null || echo 'not on this kernel')"
  K=/sys/class/kgsl/kgsl-3d0
  echo "--- GPU: thermal_pwrlevel $(cat $K/thermal_pwrlevel 2>/dev/null), max_gpuclk $(cat $K/max_gpuclk 2>/dev/null), cur $(cat $K/devfreq/cur_freq 2>/dev/null)"
  echo "--- CPU limits (scaling_max / cpuinfo_max, kHz)"
  for p in /sys/devices/system/cpu/cpufreq/policy*; do echo "$(basename $p): $(cat $p/scaling_max_freq) / $(cat $p/cpuinfo_max_freq)"; done
}

powerloop() {
  fast=1; off_since=$(date +%s); last_unboost=""
  while true; do
    now=$(date +%s)
    drive=0
    [ "$(mode)" = demo ] && drive=1
    grep -q '"started":true' $SHARE/ui.json 2>/dev/null && drive=1
    if [ $drive = 1 ]; then off_since=0; elif [ $off_since = 0 ]; then off_since=$now; fi
    on=$drive
    [ $drive = 0 ] && [ $fast = 1 ] && [ $((now - off_since)) -lt 30 ] && on=1
    # the camera starts only for driving (demo, preview); the 30 s after driving only keeps a running camera on
    cam=$drive
    [ $on = 1 ] && alive camloop && cam=1
    [ -f $SHARE/preview ] && [ $((now - $(stat -c %Y $SHARE/preview))) -lt 15 ] && cam=1  # the app touches it while previewing
    if [ $cam = 1 ] && ! alive camloop; then
      setsid sh $SELF camloop > /dev/null 2>&1 & echo $! > $RUN/camloop.pid
      say "camera on" >> $LOG/autostart.log
    elif [ $cam = 0 ] && alive camloop; then
      kill -TERM "$(cat $RUN/camloop.pid)" 2>/dev/null; rm -f $RUN/camloop.pid
      cam_bridge_kill; pkill -f halpreview 2>/dev/null
      say "camera off (offroad)" >> $LOG/autostart.log
    fi
    # the IMU (HAL camera mode) from the ignition on, before openpilot goes onroad and its camera starts (the bridge
    # takes ~6 s, and selfdrived counts the sensors from its start), until the camera is off with the ignition off
    ign=0; grep -q '"ignition":true' $SHARE/ui.json 2>/dev/null && ign=1
    if [ "$(cammode)" = hal ] && { [ $ign = 1 ] || [ $cam = 1 ]; }; then
      imu_start
    elif [ $ign = 0 ] && [ $cam = 0 ]; then
      imu_stop
    fi
    if [ $on = 1 ] && [ $fast = 0 ]; then
      sh $S20/android/perf.sh > /dev/null 2>&1; fast=1; say "GPU/CPU full speed (driving)" >> $LOG/autostart.log
    elif [ $on = 0 ] && [ $fast = 1 ]; then
      sh $S20/android/perf.sh normal > /dev/null 2>&1; fast=0; say "GPU/CPU power saving (offroad)" >> $LOG/autostart.log
    fi
    thermal_apply
    charge_apply
    otg_apply
    [ $drive = 0 ] && rec_stop  # recording ends when openpilot goes offroad
    # the camera HAL's perf locks come back whenever a camera (re)opens: undo them while driving (perf.sh unboost)
    if [ $fast = 1 ]; then
      u=$(sh $S20/android/perf.sh unboost 2>/dev/null)
      [ -n "$u" ] && [ "$u" != "$last_unboost" ] && say "camera boost undone: $(echo $u)" >> $LOG/autostart.log
      last_unboost=$u
    fi
    sleep 2
  done
}

# Wi-Fi state for the screen app (home sidebar, settings -> network), like comma devices show it
# Wi-Fi joins a saved network sooner: while disconnected Android scans only every 20, 40, 80, then 160 s, so a hotspot
# that comes up after the phone (the HUD phone's, started with the car) could take minutes to be joined. While Wi-Fi is
# on, not connected and a network is saved, a scan is asked for every 5 s for the first 3 minutes, then every 30 s;
# Android joins a saved network from any scan's results. No scan while it is already joining one (association, key
# handshake, DHCP: a scan then would only slow it). When it connects: how long it took (autostart.log "wifi:").
wifi_fast_join() {  # $1: connected SSID ("": not connected), $2: Wi-Fi on (true / false), $3: cmd wifi status
  up=$(cut -d. -f1 /proc/uptime)
  if [ -n "$1" ]; then
    [ -n "$down_since" ] && say "wifi: connected to $1 at uptime $up s, $((up - down_since)) s without ($scans scans asked)" >> $LOG/autostart.log
    down_since=""
  elif [ "$2" = true ]; then
    [ -n "$down_since" ] || { down_since=$up; scans=0; last_scan=0; }
    gap=5; [ $((up - down_since)) -gt 180 ] && gap=30
    echo "$3" | grep -qE "Supplicant state: (AUTHENTICATING|ASSOCIATING|ASSOCIATED|FOUR_WAY_HANDSHAKE|GROUP_HANDSHAKE|COMPLETED)" && return
    if [ $((up - last_scan)) -ge $gap ] && cmd wifi list-networks 2>/dev/null | grep -q '^ *[0-9]'; then
      cmd wifi start-scan > /dev/null 2>&1
      last_scan=$up; scans=$((scans + 1))
    fi
  fi
}

netloop() {
  down_since=""; scans=0; last_scan=0
  while true; do
    st=$(cmd wifi status 2>/dev/null)
    en=false; echo "$st" | grep -q "Wifi is enabled" && en=true
    ssid=$(echo "$st" | sed -n 's/.*Wifi is connected to "\(.*\)".*/\1/p' | head -1 | sed 's/[\\"]//g')
    wifi_fast_join "$ssid" $en "$st"
    rssi=$(echo "$st" | grep 'WifiInfo:' | grep -o 'RSSI: -[0-9]*' | head -1 | grep -o -- '-[0-9]*$')
    [ -n "$rssi" ] || rssi=$(dumpsys wifi 2>/dev/null | grep -o 'rssi=-[0-9]*' | head -1 | grep -o -- '-[0-9]*$')
    freq=$(echo "$st" | grep 'WifiInfo:' | grep -o 'Frequency: [0-9]*' | head -1 | grep -o '[0-9]*$')
    ip=$(ip -4 -o addr show wlan0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)
    hs=$(ip -4 -o addr 2>/dev/null | grep -E ' (swlan0|ap0|wlan1) ' | awk '{print $4}' | cut -d/ -f1 | head -1)
    ssh=false; [ "$(param SshEnabled)" = 1 ] && ssh=true
    ssh_up=false; pgrep -f "sshd -D -e -f /root/openpilot/s20/ssh" > /dev/null && ssh_up=true
    printf '{"t":%s,"wifi":%s,"ssid":"%s","rssi":%s,"freq":%s,"ip":"%s","hotspot_ip":"%s","ssh":%s,"ssh_up":%s}\n' \
      "$(date +%s)" "$en" "$ssid" "${rssi:-0}" "${freq:-0}" "$ip" "$hs" "$ssh" "$ssh_up" > $SHARE/net.tmp && chmod 644 $SHARE/net.tmp && mv -f $SHARE/net.tmp $SHARE/net.json
    sleep 5
  done
}

# SSH like an EON (port 8022, keys only): runs in the chroot while openpilot's SshEnabled param is on (settings -> developer)
sshloop() {
  child=""
  while true; do
    want=0; [ "$(param SshEnabled)" = 1 ] && want=1
    if [ $want = 1 ] && ! { [ -n "$child" ] && kill -0 $child 2>/dev/null; }; then
      rotate $LOG/ssh.log
      setsid sh $S20/chroot/enter_chroot.sh "bash /root/openpilot/s20/ssh/setup_ssh.sh && exec /usr/sbin/sshd -D -e -f /root/openpilot/s20/ssh/sshd_config" >> $LOG/ssh.log 2>&1 &
      child=$!; say "ssh on (port 8022)" >> $LOG/autostart.log
    elif [ $want = 0 ] && [ -n "$child" ] && kill -0 $child 2>/dev/null; then
      kill -TERM -$child 2>/dev/null; child=""; say "ssh off" >> $LOG/autostart.log
    fi
    sleep 5
  done
}

# two vibrations the moment the phone starts to reboot or power off (the power menu, APM, the settings button): Android
# sets sys.shutdown.requested first thing (ShutdownThread), seconds before processes are killed; sys.powerctl covers a
# plain "reboot". TERM is ignored so init's shutdown does not cut the buzz short.
byeloop() {
  trap '' TERM
  while true; do
    if [ -n "$(getprop sys.shutdown.requested)$(getprop sys.powerctl)" ]; then
      say "phone shutting down ($(getprop sys.shutdown.requested)$(getprop sys.powerctl))" >> $LOG/autostart.log
      buzz 2; exit 0
    fi
    sleep 0.5
  done
}

# vibrate n times (Android 12+: vibrator_manager; older: vibrator). -f: also in silent / do not disturb mode
buzz() {  # n vibrations; which command worked (or that none did) goes to the log
  i=0; how=""
  while [ $i -lt ${1:-1} ]; do
    # the kernel's vibrator first (the Samsung driver the vibrator HAL uses): Android's "cmd vibrator..." can end
    # without an error yet not vibrate (vibration turned off in the settings, or a usage the settings mute)
    # Samsung's timed_output driver vibrates at its "intensity" (0..10000), which stays 0 until the vibrator HAL sets
    # it: set it to full first, else enable is accepted and nothing moves
    # `s20buzz probe`: timed_output/vibrator at full intensity moves this phone's motor (1 s, felt); "vib" has no
    # enable file and Android's cmd vibrator_manager reports ok without vibrating
    t=/sys/class/timed_output/vibrator
    [ -w $t/intensity ] && echo 10000 > $t/intensity 2>/dev/null
    if [ -w $t/enable ] && echo 700 > $t/enable 2>/dev/null; then
      how="$t (intensity $(cat $t/intensity 2>/dev/null))"
    elif [ -w /sys/class/leds/vibrator/activate ] && echo 400 > /sys/class/leds/vibrator/duration 2>/dev/null \
        && echo 1 > /sys/class/leds/vibrator/activate 2>/dev/null; then
      how="leds/vibrator"
    elif cmd vibrator_manager synced -f -d s20 oneshot 400 > /dev/null 2>&1; then how="vibrator_manager"
    elif cmd vibrator vibrate -f 400 > /dev/null 2>&1; then how="vibrator -f"
    else how="none worked"
    fi
    sleep 1.4; i=$((i + 1))
  done
  say "buzz x${1:-1}: $how (vibrators: $(ls -d /sys/class/timed_output/* /sys/class/leds/*vib* 2>/dev/null | tr '\n' ' ')) (vibrator files: $(ls /sys/class/timed_output/vibrator 2>/dev/null | tr '\n' ' '))" >> $LOG/autostart.log
}

# the USB port's role (host for a panda, device for a PC or a charger): s20/android/usbrole.sh, its own loop so its
# waits (up to 18 s on a new connection) hold nothing else up
usbloop() { sh $S20/android/usbrole.sh loop >> $LOG/autostart.log 2>&1; }

# Wake record: why the screen did or did not come on when the car started. $LOG/wake.log, kept across reboots, never
# past 1 MB (the older part in wake.log.1): every change of the power supplies (ac, usb, wireless, otg in, battery
# status), the car (ignition seen) and openpilot's onroad state, checked every second; from Android's log the screen
# turning on and off and why (PowerManagerService "Waking up" / "Going to sleep", screen_toggled, power_screen_state).
# The camera bridge turns the screen on when openpilot's camera connects ("client connected" in s20cam.log).
WAKE_LOG=$LOG/wake.log
wake_write() {
  [ "$(stat -c %s $WAKE_LOG 2>/dev/null || echo 0)" -ge 1048576 ] && mv -f $WAKE_LOG $WAKE_LOG.1
  echo "$1" >> $WAKE_LOG
}
wake_note() { wake_write "$(date '+%m-%d %H:%M:%S') $*"; }
wakeloop() {
  wake_note "start: boot reason $(getprop ro.boot.bootreason) / $(getprop sys.boot.reason), uptime $(cut -d' ' -f1 /proc/uptime) s"
  # the PMIC's power-on / power-off reasons (usbrole.sh pmic_reasons: KPD the power key, USB_CHG / CBL the USB 5 V)
  pon=$(dmesg 2>/dev/null | grep -ioE "PMIC@SID[0-9]+:? *Power-(on|off) reason: .*" | sed 's/  */ /g' | sort -u | tr '\n' ';' | sed 's/;$//')
  [ -n "$pon" ] && wake_note "$pon"
  # Android's log needs logd (not up yet when this starts right after /data): first run of a boot from the start of
  # its buffer (the screen events since the boot), a restart from now on
  i=0; until logcat -d -t 1 > /dev/null 2>&1 || [ $i -ge 120 ]; do sleep 1; i=$((i + 1)); done
  from=""
  [ "$(cat $RUN/wakelog.boot 2>/dev/null)" = "$BOOT" ] && from="-T $(date '+%m-%d %H:%M:%S.000')"
  echo "$BOOT" > $RUN/wakelog.boot
  # shellcheck disable=SC2086
  logcat -v time $from -b main,system,events -s PowerManagerService:I screen_toggled:I power_screen_state:I 2>/dev/null |
  while IFS= read -r line; do
    case "$line" in
      *PowerManagerService*)
        case "$line" in *"Waking up"*|*"Going to sleep"*|*"Sleeping"*|*"Nap time"*) ;; *) continue ;; esac ;;
      "--------- "*) continue ;;
    esac
    wake_write "$line"
  done &
  last=""
  while true; do
    st=""
    for s in ac usb wireless otg; do st="$st $s=$(cat $PSY/$s/online 2>/dev/null)"; done
    car=0; car_on && car=1
    op=0; onroad && op=1
    st="$st battery=$(cat $PSY/battery/status 2>/dev/null) car=$car onroad=$op"
    [ "$st" != "$last" ] && wake_note "power$st" && last=$st
    sleep 1
  done
}

stop_helpers() {  # the app-request, network, SSH and USB loops (they keep running across "stop"; restart renews them)
  # updloop: the background update check of older versions (gone: updates only when asked), stopped if still running
  for l in cmdloop netloop sshloop byeloop usbloop updloop; do alive $l && kill "$(cat $RUN/$l.pid)" 2>/dev/null; rm -f $RUN/$l.pid; done
  alive wakeloop && kill -TERM -"$(cat $RUN/wakeloop.pid)" 2>/dev/null; rm -f $RUN/wakeloop.pid  # with its logcat
  pkill -f "android/usbrole.sh loop" 2>/dev/null
  pkill -f "sshd -D -e -f /root/openpilot/s20/ssh" 2>/dev/null
}

stop_child() {
  if [ -f $RUN/openpilot.pid ]; then
    p=$(cat $RUN/openpilot.pid)
    kill -TERM -$p 2>/dev/null; kill -TERM $p 2>/dev/null
    for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 $p 2>/dev/null || break; sleep 1; done
    kill -KILL -$p 2>/dev/null
    rm -f $RUN/openpilot.pid
  fi
  # openpilot runs in the chroot's tmux session (its own process group): stop that too
  sh $S20/chroot/enter_chroot.sh "bash /root/openpilot/s20/tmux_launch.sh stop" > /dev/null 2>&1
}

# ---- commands ----

# The Samsung camera HAL runs face detection on every frame (its FD engine and FD hardware) unless told not to;
# openpilot needs no faces. The HAL reads persist.vendor.camera.fdcontrol when it starts (0 = off), so the first time
# this is set it applies from the next reboot.
camhal_tune() {
  [ "$(getprop persist.vendor.camera.fdcontrol)" = 0 ] && return
  if command -v resetprop > /dev/null; then resetprop -p persist.vendor.camera.fdcontrol 0; else setprop persist.vendor.camera.fdcontrol 0; fi
  say "camera HAL face detection off (persist.vendor.camera.fdcontrol=$(getprop persist.vendor.camera.fdcontrol), from the next reboot)" >> $LOG/s20cam.log
}

start() {
  rm -f $RUN/stopping
  camhal_tune
  [ -f $SVC ] && write_svc
  if ! alive cmdloop; then setsid sh $SELF cmdloop > /dev/null 2>&1 & echo $! > $RUN/cmdloop.pid; fi  # app requests
  if ! alive netloop; then setsid sh $SELF netloop > /dev/null 2>&1 & echo $! > $RUN/netloop.pid; fi  # Wi-Fi state
  if ! alive sshloop; then setsid sh $SELF sshloop > /dev/null 2>&1 & echo $! > $RUN/sshloop.pid; fi  # SSH (APM)
  if ! alive byeloop; then setsid sh $SELF byeloop > /dev/null 2>&1 & echo $! > $RUN/byeloop.pid; fi  # buzz on reboot
  if ! alive wakeloop; then setsid sh $SELF wakeloop > /dev/null 2>&1 & echo $! > $RUN/wakeloop.pid; fi  # wake.log
  if ! alive usbloop; then  # USB role: host for the panda (the black panda powers the phone: the phone went device)
    pkill -f "android/usbrole.sh loop" 2>/dev/null
    setsid sh $SELF usbloop > /dev/null 2>&1 & echo $! > $RUN/usbloop.pid
  fi
  if alive pilotloop || pgrep -f "autostart.sh pilotloop" > /dev/null; then say "already running (autostart.sh restart to restart)"; return; fi
  say "start, mode $(mode)"
  echo "autostart_start $(cut -d' ' -f1 /proc/uptime)" >> $SHARE/boot_marks; chmod 666 $SHARE/boot_marks 2>/dev/null
  bootanim_sync
  sh $S20/android/perf.sh > /dev/null 2>&1  # full speed while openpilot starts; powerloop saves power once offroad
  setenforce 0 2>/dev/null
  setsid sh $SELF powerloop > /dev/null 2>&1 &
  echo $! > $RUN/powerloop.pid
  setsid sh $SELF pilotloop > /dev/null 2>&1 &
  echo $! > $RUN/pilotloop.pid
  start_screen
}

# ---- landscape everywhere: the phone is mounted sideways, so Android's own screens (launcher, settings, other apps)
# turn with it. The display stays at the screen app's landscape side (sensorLandscape), whatever an app asks for.
ROT_FILE=/data/s20pilot/rotation
display_rotation() {  # 0..3 now, empty if unknown
  dumpsys window displays 2>/dev/null | grep -m1 -oE 'mCurrentRotation=ROTATION_(90|270)|mRotation=[0-3]' \
    | sed 's/.*ROTATION_90/1/; s/.*ROTATION_270/3/; s/.*=//'
}
landscape_lock() {
  r=$(display_rotation)
  case "$r" in 1|3) ;; *) r=$(cat $ROT_FILE 2>/dev/null) ;; esac
  case "$r" in 1|3) ;; *) r=1 ;; esac  # 1: the phone's top to the left (the mount)
  echo $r > $ROT_FILE
  settings put system accelerometer_rotation 0 2>/dev/null
  settings put system user_rotation $r 2>/dev/null
  cmd window user-rotation lock $r 2>/dev/null
  cmd window fixed-to-user-rotation enabled 2>/dev/null  # apps' own orientation requests no longer turn the display
  say "landscape: rotation $r ($(cmd window user-rotation 2>/dev/null | tr '\n' ' '))"
  # Android's home screen asks for portrait (NOSENSOR, which the lock does not cover) until its "allow home screen
  # rotation" is on: turned on once (open: the app is opening it right now, so it is opened again after the change)
  sh $S20/android/launcher_rotation.sh $1
}

# the screen app needs Android up (package manager, activity manager); openpilot is already starting meanwhile
start_screen() {
  i=0; until [ "$(getprop sys.boot_completed)" = "1" ] || [ $i -ge 240 ]; do sleep 0.5; i=$((i + 1)); done
  settings put global stay_on_while_plugged_in 15 2>/dev/null  # screen on while on any power (ac, usb, wireless, dock)
  # LineageOS's "Discover Trust" notification: never shown (settings made before its default was set never had it)
  content insert --uri content://lineagesettings/system --bind name:s:trust_interface_hinted --bind value:s:1 > /dev/null 2>&1
  # no "swipe down from the top to exit full screen" hint over the driving screen (shown once per app otherwise)
  settings put global wifi_scan_throttle_enabled 0 2>/dev/null  # netloop's scans while Wi-Fi is not connected (wifi_fast_join)
  settings put secure immersive_mode_confirmations confirmed 2>/dev/null
  # system, ring and notification sounds off at every start: openpilot's alerts play on the alarm stream (AlertSound,
  # its volume set by the app) and navigation voices on media, both left as set
  for stream in 1 2 5; do cmd media_session volume --stream $stream --set 0 > /dev/null 2>&1; done
  # an updated screen app (after a git pull, e.g. APM's "git pull" + reboot) is installed here, not only by "install"
  sum=$(md5sum $S20/ui/app/s20ui.apk 2>/dev/null | cut -d' ' -f1)
  # also when the app is gone from the phone (2026-12-06: missing while apk.md5 still matched, so it was never put
  # back and every boot ended on Android's launcher): installed again, and the home screen again
  if [ -n "$sum" ] && { [ "$sum" != "$(cat $RUN/apk.md5 2>/dev/null)" ] || [ -z "$(pm path $PKG 2>/dev/null)" ]; }; then
    [ -z "$(pm path $PKG 2>/dev/null)" ] && say "screen app not installed, installing it"
    cp -f $S20/ui/app/s20ui.apk /data/local/tmp/s20ui.apk && chmod 644 /data/local/tmp/s20ui.apk
    out=$(pm install -r /data/local/tmp/s20ui.apk 2>&1)
    if echo "$out" | grep -q Success; then
      echo "$sum" > $RUN/apk.md5 && say "screen app updated"
      cmd role add-role-holder --user 0 android.app.role.HOME $PKG 0 2>/dev/null \
        || cmd package set-home-activity --user 0 $PKG/.MainActivity 2>/dev/null
    else
      rm -f $RUN/apk.md5  # tried again at the next start
      say "screen app install failed: $(echo $out | tail -c 300)"
    fi
  fi
  pm enable $PKG > /dev/null 2>&1  # a disabled app does not show either
  sh $S20/android/launcher_rotation.sh >> $LOG/autostart.log 2>&1  # Android's home screen in landscape too (before it is shown)
  # GNSS for openpilot (the app's GpsBridge -> gps.json -> s20gpsd): location on, permission for the app
  cmd location set-location-enabled true 2>/dev/null
  pm grant $PKG android.permission.ACCESS_FINE_LOCATION 2>/dev/null; pm grant $PKG android.permission.ACCESS_COARSE_LOCATION 2>/dev/null
  appops set $PKG WRITE_SETTINGS allow 2>/dev/null  # screen brightness from the app's settings (화면 밝기)
  input keyevent KEYCODE_WAKEUP 2>/dev/null
  am start -n $PKG/.MainActivity > /dev/null 2>&1
  say "started: openpilot, screen app (camera and full speed while driving)"
  { sleep 3; landscape_lock >> $LOG/autostart.log 2>&1; } &  # after the app has turned the display to its side
  bootwarn_report 2>/dev/null
  echo "screen_app $(cut -d' ' -f1 /proc/uptime)" >> $SHARE/boot_marks
  { sleep 60; while car_on; do sleep 60; done; autoboot_apply; } >> $LOG/autostart.log 2>&1 < /dev/null &  # offroad
}

stop() {
  touch $RUN/stopping  # pilotloop: the openpilot exit that follows is not an error
  # for the screen app (shown when openpilot stays down): when and from where it was stopped
  { date +%s; echo "autostart.sh $ARGS -> stop ($(date +%T))"; } > $SHARE/stop_reason.txt 2>/dev/null
  chmod 644 $SHARE/stop_reason.txt 2>/dev/null
  say "stop asked by: autostart.sh $ARGS" >> $LOG/openpilot.log
  for l in pilotloop powerloop camloop; do
    if alive $l; then
      _lp=$(cat $RUN/$l.pid); kill -TERM "$_lp" 2>/dev/null
      # wait until it is really gone (a shell runs its trap only after its current sleep): a loop still alive when
      # the next start() runs would stop the new openpilot
      for _ in 1 2 3 4 5 6; do kill -0 "$_lp" 2>/dev/null || break; sleep 1; done
      kill -KILL "$_lp" 2>/dev/null
    fi
    rm -f $RUN/$l.pid
  done
  # any copy the pid files do not know about (two pilotloops took turns stopping each other's openpilot every 7 s:
  # each new tmux session stops the other one)
  for l in pilotloop powerloop camloop; do pkill -TERM -f "autostart.sh $l" 2>/dev/null; done
  sleep 1
  for l in pilotloop powerloop camloop; do pkill -KILL -f "autostart.sh $l" 2>/dev/null; done
  stop_child
  pkill -f "autostart.sh imuloop" 2>/dev/null; pkill -f s20cam.Main 2>/dev/null; cam_bridge_kill; imu_kill; pkill -f halpreview 2>/dev/null
  for c in 0 1 2 3; do echo s20cam-$c > /sys/power/wake_unlock 2>/dev/null; done  # the camera bridge's (gone in 30 s anyway)
  say "stopped"
}

status() {
  for l in powerloop camloop pilotloop cmdloop netloop sshloop byeloop usbloop wakeloop; do alive $l && say "$l running" || say "$l NOT running"; done
  if pgrep -f "android/cam/s20halcam" > /dev/null; then say "camera bridge (native) running"
  elif pgrep -f "s20cam.Main [ah]" > /dev/null; then say "camera bridge (Java) running"
  else say "camera bridge NOT running"; fi
  imu_running && say "IMU bridge running ($(cat $IMU_USER_FILE 2>/dev/null))" || say "IMU bridge NOT running"
  say "mode: $(mode), camera: $(cammode)"
  say "unlock warning skip: $(bootwarn_state), this boot: ro.bootmode=$(getprop ro.bootmode), reason $(getprop sys.boot.reason)"
  say "usb power: $(usb_power), panda $(panda_mode)$([ -f $OTG_FAIL ] && echo ", phone's 5 V kept on: $(cat $OTG_FAIL)")"
  say "auto-boot: $([ -f $AB_OFF ] && echo 'turned off' || { [ -f $AB_FAIL ] && echo 'boot image write failed (s20bootspin autoboot_on)' || echo 'automatic'; })"
  if [ -f /data/s20pilot/share/ui.json ]; then
    age=$(( $(date +%s) - $(stat -c %Y /data/s20pilot/share/ui.json) ))
    say "screen data (ui.json) written ${age}s ago"
  fi
  echo "---- openpilot.log"; tail -n 15 $LOG/openpilot.log 2>/dev/null
  echo "---- s20cam.log"; tail -n 5 $LOG/s20cam.log 2>/dev/null
}

# the boot script Magisk runs: openpilot starts as soon as /data is there (it does not need Android's boot to finish,
# that was ~15 s of waiting); start() then waits for Android only for the screen app. Rewritten by start() so a
# phone set up with the older script gets this one from its next boot.
write_svc() {
  mkdir -p /data/adb/service.d
  cat > $SVC.tmp <<EOF
#!/system/bin/sh
# s20pilot: openpilot at boot (installed by s20/android/autostart.sh install; remove with autostart.sh uninstall)
until [ -f $SELF ]; do sleep 0.5; done
mkdir -p $LOG
sh $SELF start >> $LOG/autostart.log 2>&1
EOF
  if cmp -s $SVC.tmp $SVC; then rm -f $SVC.tmp; else mv -f $SVC.tmp $SVC; chmod 755 $SVC; fi
  # openpilot from post-fs-data (Magisk, right after /data is mounted, ~12 s after the kernel) instead of late_start
  # (service.d, after the boot animation): started in the background, Magisk's post-fs-data stage must not wait for
  # it. start() waits for Android itself only for the screen app; service.d's start then finds it running.
  mkdir -p /data/adb/post-fs-data.d
  cat > $PFD.tmp <<EOF
#!/system/bin/sh
# s20pilot: openpilot as early as /data is up (installed by s20/android/autostart.sh; remove with autostart.sh uninstall)
[ -f $SELF ] || exit 0
mkdir -p $LOG $SHARE $RUN
echo "early_start \$(cut -d' ' -f1 /proc/uptime)" > $RUN/early_start
setsid sh $SELF start >> $LOG/autostart.log 2>&1 < /dev/null &
EOF
  if cmp -s $PFD.tmp $PFD; then rm -f $PFD.tmp; else mv -f $PFD.tmp $PFD; chmod 755 $PFD; fi
}

# after an update: the boot animation in the Magisk module follows the repo's (from the next boot); another module
# replacing the boot animation too would hide ours
bootanim_sync() {
  # the GC pilot boot animation (s20/ui/bootanim, after the Samsung logo until the screen app) in our Magisk module,
  # from the next boot: the module is made when missing and kept equal to the repo's after an update
  ANIM=$S20/ui/bootanim/bootanimation.zip
  [ -f $ANIM ] || return 0
  if [ ! -f $MOD/module.prop ]; then
    rm -rf $MOD; mkdir -p $MOD/system/product/media
    cp -f $ANIM $MOD/system/product/media/bootanimation.zip && chmod 644 $MOD/system/product/media/bootanimation.zip
  fi
  printf 'id=s20bootanim\nname=GC pilot boot logo\nversion=2\nversionCode=2\nauthor=s20pilot\ndescription=GC pilot boot animation for openpilot on the S20 FE\n' > $MOD/module.prop
  rm -f $MOD/disable
  for t in $(find $MOD/system -name bootanimation.zip 2>/dev/null); do
    cmp -s $ANIM $t || { cp -f $ANIM $t && chmod 644 $t && say "boot logo updated: $t (from the next boot)"; }
  done
  # another module that only swaps the boot animation (lineage_short_boot: the Lineage screen at the end of the boot)
  # would hide ours: turned off once (its 'disable' file, as Magisk's switch; it can be turned on again there);
  # one that does more is only reported
  for m in /data/adb/modules/*; do
    [ "$m" = "$MOD" ] || [ -f $m/disable ] || [ -f $m/remove ] && continue
    find $m/system -name 'bootanimation*.zip' 2>/dev/null | grep -q . || continue
    others=$(find $m -type f ! -name 'bootanimation*.zip' ! -name module.prop ! -name '*.md' ! -name 'update*' 2>/dev/null | grep -v META-INF | head -n 1)
    if [ -z "$others" ] && [ ! -f /data/s20pilot/.gc_bootanim_$(basename $m) ]; then
      touch $m/disable /data/s20pilot/.gc_bootanim_$(basename $m)
      say "Magisk module $(basename $m) off (it replaced the boot animation; ours from the next boot)"
    else
      say "WARN: Magisk module $(basename $m) also replaces the boot animation: turn it off in Magisk to see ours"
    fi
  done
  return 0
}

install() {
  # 1. start at boot (Magisk runs /data/adb/service.d/*.sh as root once /data is up)
  write_svc
  say "autostart at boot: $SVC"

  # 2. boot logo: a Magisk module replaces the boot animation (from the next boot)
  ANIM=$S20/ui/bootanim/bootanimation.zip
  if [ -f $ANIM ]; then
    rm -rf $MOD; mkdir -p $MOD
    printf 'id=s20bootanim\nname=GC pilot boot logo\nversion=1\nversionCode=1\nauthor=s20pilot\ndescription=GC pilot boot animation for openpilot on the S20 FE\n' > $MOD/module.prop
    n=0
    for d in /product/media /system/product/media /system/media; do
      if [ -f $d/bootanimation.zip ]; then
        case $d in /product/*) t=$MOD/system/product/media ;; *) t=$MOD$d ;; esac
        mkdir -p $t && cp -f $ANIM $t/bootanimation.zip && chmod 644 $t/bootanimation.zip && n=$((n+1))
      fi
    done
    [ $n = 0 ] && { mkdir -p $MOD/system/product/media; cp -f $ANIM $MOD/system/product/media/; chmod 644 $MOD/system/product/media/bootanimation.zip; }
    say "boot logo: Magisk module $MOD (from the next boot)"
  else
    say "WARN: $ANIM missing, boot logo not changed"
  fi

  # 3. the screen app, as the home screen
  cp -f $S20/ui/app/s20ui.apk /data/local/tmp/s20ui.apk && chmod 644 /data/local/tmp/s20ui.apk
  pm install -r /data/local/tmp/s20ui.apk > /dev/null && say "app installed" && md5sum $S20/ui/app/s20ui.apk | cut -d' ' -f1 > $RUN/apk.md5
  cmd role add-role-holder --user 0 android.app.role.HOME $PKG 0 2>/dev/null \
    || cmd package set-home-activity --user 0 $PKG/.MainActivity 2>/dev/null
  say "home screen: $(cmd role get-role-holders --user 0 android.app.role.HOME 2>/dev/null)"
  # no swipe lock screen (only works without a PIN/pattern): straight to the home screen like a comma 3
  locksettings set-disabled true > /dev/null 2>&1 && say "swipe lock screen off"

  [ -f $MODE_FILE ] || echo manager > $MODE_FILE
  say "installed. Reboot the phone to see it: adb reboot"
}

# update: check for new commits first; if there are none, say so and change nothing. Otherwise download them, and with
# "now" git pull, install (app, boot logo, autostart) and restart. The result goes to share/update_result.txt for the app.
update_result() {
  echo "$(date +%s) $*" > $SHARE/update_result.tmp && chmod 644 $SHARE/update_result.tmp && mv -f $SHARE/update_result.tmp $SHARE/update_result.txt
  say "update: $*"
}

# Like comma's updater: the new version is downloaded beside the running one (git fetch, its lfs files
# and submodule commits: s20/stage_update.sh; the checkout openpilot runs from is not touched). "update now" (the
# settings' and the web page's 업데이트 적용) then applies it (pull, submodules, install, restart); "update" alone (an
# older screen app's 업데이트) only downloads it. With the car on, stopping openpilot lets the panda drop
# out of its safety mode and switch the harness relay, and a new panda firmware is flashed at the start: the car's own
# warning (chime, dash message) for a moment.
update() {
  update_run "$@"; r=$?
  [ $r = 2 ] || rm -f $RUN/update_now  # "apply now" holds only for this update
  return $r
}

update_run() {
  [ "$1" = now ] && touch $RUN/update_now
  # one at a time (a second press while one runs is ignored); a stuck network gets 90 s, then the result says so
  if alive update; then say "update: already running"; return 2; fi
  echo $$ > $RUN/update.pid
  say "update: checking"
  update_result "확인 중..."
  # the phone runs without a battery: power lost while git was writing leaves "index file corrupt", and then every
  # git command fails. The index is only git's cache of the checkout: rebuilt from HEAD (the files stay as they are)
  if sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && git status --porcelain > /dev/null" 2>&1 | grep -q "index file"; then
    say "update: git index corrupt (power lost while writing?), rebuilding it from HEAD" >> $LOG/autostart.log
    sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && rm -f .git/index .git/index.lock && git reset -q" >> $LOG/autostart.log 2>&1
    sync
  fi
  out=$(sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && timeout 90 git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 fetch -q origin && echo CUR \$(git rev-parse --short HEAD) && echo NEW \$(git rev-parse --short @{u})" 2>&1)
  cur=$(echo "$out" | sed -n 's/^CUR //p'); new=$(echo "$out" | sed -n 's/^NEW //p')
  if [ -z "$cur" ] || [ -z "$new" ]; then
    update_result "확인 실패 (인터넷 연결 확인): $(echo "$out" | grep -v WARN | tail -1)"; return 1
  fi
  if [ "$cur" = "$new" ]; then
    update_result "업데이트 없음 — 최신 버전입니다 ($cur)"; return 0
  fi
  update_result "업데이트 $cur → $new 받는 중..."
  if ! sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && bash s20/stage_update.sh \$(git rev-parse @{u})" >> $LOG/autostart.log 2>&1; then
    update_result "업데이트 $cur → $new 받기 실패 (인터넷 확인 후 다시) — 기록: log/autostart.log"; return 1
  fi
  sync  # the downloaded commits on the flash (no battery: power lost while they were only in memory broke them)
  # applied only when asked ("업데이트 적용"), never by itself once the car is off: the phone runs on the interior light's
  # circuit, which the car cuts a while after it is off, and an update applied then (git writing, the build) was cut
  # half way and left broken files (2026-12-06)
  if [ ! -f $RUN/update_now ]; then
    update_result "업데이트 $cur → $new 받음 — 적용하려면 '업데이트 적용'"
    say "update: $new downloaded, applied with 업데이트 적용" >> $LOG/autostart.log
    return 0
  fi
  update_result "업데이트 $cur → $new 적용 중"
  # comma's big-GPU models (big_*_tinygrad.pkl, hundreds of MB in git lfs) are not used here: never downloaded (they
  # made the pull run past its time limit and stop half way, 2026-11-30)
  # the branch's history written anew upstream (e.g. squashed): no fast-forward from here, and nothing on the phone
  # commits to this checkout, so it moves to the new commit itself (no network: staged above)
  if ! sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && git merge-base --is-ancestor HEAD @{u}" > /dev/null 2>&1; then
    say "update: the branch's history was written anew upstream, checkout moved from $cur to $new" >> $LOG/autostart.log
    if ! sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && git config lfs.fetchexclude 'openpilot/selfdrive/modeld/models/big_*' && timeout 600 git reset -q --hard @{u}" >> $LOG/autostart.log 2>&1; then
      update_result "업데이트 실패 (git reset): 기록: log/autostart.log"; return 1
    fi
  # the staged commit: a local fast-forward, no network (its lfs files and submodule commits are already here)
  elif ! sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && git config lfs.fetchexclude 'openpilot/selfdrive/modeld/models/big_*' && timeout 600 git merge -q --ff-only @{u}" >> $LOG/autostart.log 2>&1; then
    # an earlier pull that stopped half way (e.g. a file it could not fetch) leaves some files changed, and every later
    # pull then refuses ("local changes would be overwritten"). Nothing on the phone edits this checkout (the S20
    # patches live in the submodules, untouched by this): put the files back as they were committed and try once more
    # the checkout back to $cur, and files the new commits add that a half-done pull left untracked (they block the
    # next pull: "untracked working tree files would be overwritten by merge") removed
    say "update: pull failed, putting the checkout back to $cur and trying again" >> $LOG/autostart.log
    if ! sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && git reset -q --hard HEAD && git diff --name-only --diff-filter=A HEAD @{u} | while read f; do [ -e \"\$f\" ] && ! git ls-files --error-unmatch \"\$f\" > /dev/null 2>&1 && rm -f \"\$f\"; done; timeout 600 git pull -q --ff-only" >> $LOG/autostart.log 2>&1; then
      update_result "업데이트 실패 (git pull): $cur 그대로 — 기록: log/autostart.log"; return 1
    fi
  fi
  # submodules (opendbc, panda, ...) follow the pulled commit; the S20 patches are put back by launch_s20.sh
  if ! sh $S20/chroot/enter_chroot.sh "cd /root/openpilot && bash s20/submodules.sh" >> $LOG/autostart.log 2>&1; then
    sync
    update_result "업데이트 $cur → $new, 하위 저장소 받기 실패 (인터넷 확인 후 다시 업데이트)"; return 1
  fi
  # the phone has no battery: what git just wrote stays in memory for a while, and power lost before it reached the
  # flash left files full of 0 bytes (sources, git's indexes: the build failed, 2026-12-06). Written out now
  sync
  update_result "업데이트 $cur → $new, 적용하고 다시 시작합니다"
  install
  stop; stop_helpers; sleep 2; start
  say "update: done"
}

# no background update check: new versions only when asked (업데이트 적용, or git pull over SSH). A fetch
# writes git's files too, and the phone has no battery (2026-12-06)

uninstall() {
  stop
  stop_helpers
  rm -f $SVC $PFD
  [ -d $MOD ] && touch $MOD/remove  # Magisk removes the module at the next boot
  cmd role remove-role-holder --user 0 android.app.role.HOME $PKG 0 2>/dev/null
  locksettings set-disabled false > /dev/null 2>&1
  say "uninstalled (the app stays; the boot logo is restored at the next boot; pick the home app when asked)"
}

case "$1" in
  install) install ;;
  uninstall) uninstall ;;
  start) start ;;
  stop) stop ;;
  restart) stop; stop_helpers; sleep 2; start ;;
  update) update $2 ;;
  status) status ;;
  mode)
    case "$2" in manager|demo) echo $2 > $MODE_FILE; say "mode $2"; stop; sleep 2; start ;;
      *) echo "mode manager|demo (now: $(mode))" ;; esac ;;
  camloop) camloop ;;
  imuloop) imuloop ;;
  powerloop) powerloop ;;
  recloop) recloop ;;
  cmdloop) cmdloop ;;
  netloop) netloop ;;
  buzz) buzz ${2:-1} ;;
  sshloop) sshloop ;;
  byeloop) byeloop ;;
  usbloop) usbloop ;;
  wakeloop) wakeloop ;;
  usb_host)
    case "$2" in
      on) touch $USB_HOST_ONLY; say "USB port: host always (usb_host off: automatic again)" ;;
      off) rm -f $USB_HOST_ONLY; say "USB port: automatic (host for a panda, device for a PC or a charger)" ;;
      *) echo "usb_host on|off (now: $([ -f $USB_HOST_ONLY ] && echo on || echo off), role $(cat $USB_ROLE 2>/dev/null))" ;;
    esac ;;
  pilotloop) pilotloop ;;
  *) sed -n '2,14p' $0 ;;
esac
