#!/system/bin/sh
# Android side (root, Android's sh), copied to /data/local/tmp by s20/buzzd.py; log /data/local/tmp/gc_buzz.log
#   gc_buzz.sh watch   two vibrations the moment the phone starts to reboot or power off (the power menu, the settings
#                      button, reboot over SSH or APM): Android sets sys.shutdown.requested first thing (ShutdownThread),
#                      seconds before processes are killed; sys.powerctl covers a plain "reboot". TERM is ignored so
#                      init's shutdown does not cut the buzz short. One watcher at a time (pid file)
#   gc_buzz.sh test    the two vibrations now
#   gc_buzz.sh 3       three vibrations now
# How (as the S20 setup found on this phone with every way tried one by one): Samsung's timed_output vibrator at full
# intensity moves the motor; its intensity stays 0 until the vibrator HAL sets it, so it is set first. Android's
# "cmd vibrator_manager" reports ok without vibrating here, it is only the last fallback
L=/data/local/tmp/gc_buzz.log
P=/data/local/tmp/gc_buzz.pid
say() { echo "$(date +%m-%d\ %T) $*" >> $L; }

buzz() {
  i=0; how=""
  while [ $i -lt ${1:-2} ]; do
    t=/sys/class/timed_output/vibrator
    [ -w $t/intensity ] && echo 10000 > $t/intensity 2>/dev/null
    if [ -w $t/enable ] && echo 700 > $t/enable 2>/dev/null; then
      how="timed_output (intensity $(cat $t/intensity 2>/dev/null))"
    elif [ -w /sys/class/leds/vibrator/activate ] && echo 400 > /sys/class/leds/vibrator/duration 2>/dev/null \
        && echo 1 > /sys/class/leds/vibrator/activate 2>/dev/null; then
      how="leds/vibrator"
    elif cmd vibrator_manager synced -f -d gc oneshot 400 > /dev/null 2>&1; then how="vibrator_manager"
    elif cmd vibrator vibrate -f 400 > /dev/null 2>&1; then how="vibrator -f"
    else how="none worked"
    fi
    sleep 1.4; i=$((i + 1))
  done
  say "buzz x${1:-2}: $how (vibrators: $(ls -d /sys/class/timed_output/* /sys/class/leds/*vib* 2>/dev/null | tr '\n' ' '))"
}

case "$1" in
  watch)
    old=$(cat $P 2>/dev/null)
    if [ -n "$old" ] && grep -q gc_buzz /proc/$old/cmdline 2>/dev/null; then exit 0; fi
    echo $$ > $P
    trap '' TERM
    say "watching for reboot / power off"
    while true; do
      if [ -n "$(getprop sys.shutdown.requested)$(getprop sys.powerctl)" ]; then
        say "phone shutting down ($(getprop sys.shutdown.requested)$(getprop sys.powerctl))"
        buzz 2; exit 0
      fi
      sleep 0.5
    done ;;
  test) buzz 2 ;;
  *) buzz "${1:-2}" ;;
esac
