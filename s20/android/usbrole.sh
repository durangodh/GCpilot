#!/system/bin/sh
# The phone's USB-C port as host (a panda: a USB device) or device (a PC's adb, a charger), switched here.
# By USB-C's rules the side that gives power takes the host side. A black panda powers the phone over its cable, so the
# phone goes device and the panda (a USB device too) never shows up. When a cable or power comes in, this sets the
# phone's USB controller (Qualcomm dwc3, its "mode" file) itself:
#  1. 4 s as the kernel chose: a USB device showed up (a panda with an OTG cable) or a PC set the phone up (adb): left so
#  2. else device: 4 s for a PC
#  3. else host: 10 s for a USB device (the black panda), back to device when none comes (a charger)
#  - /data/s20pilot/usb_host present: host at every connection, whatever is on the cable (autostart.sh usb_host on|off)
#  - the charger input limit (Samsung battery driver, hv_charger_set) raised: when the panda shows up as a charger of
#    type TIMEOUT (battery/online 30, the red panda), and once a connection when it reads NONE (1) with the phone taking
#    power (typec power_role [sink], more than 4.5 V in) from a panda on the bus for 4 s
#  - every change of the power supplies (charger type, ac / usb / wireless in, the phone's 5 V out, charging) logged,
#    with the boot reason at the start: why the phone did or did not come on with the car, kept across reboots
#   usbrole.sh loop    every second, from autostart.sh (usbloop, started with the other helper loops)
#   usbrole.sh power   the power supplies now, one line (autostart.sh status)
# Log: /data/s20pilot/share/log/autostart.log ("usb:" lines).

USB_ROLE=${USB_ROLE:-/sys/devices/platform/soc/a600000.ssusb/mode}
UDC_STATE=${UDC_STATE:-/sys/class/udc/a600000.dwc3/state}
TYPEC=${TYPEC:-/sys/class/typec}
PSY=${PSY:-/sys/class/power_supply}
USB_DEV=${USB_DEV:-/sys/bus/usb/devices}
USB_HOST_ONLY=${USB_HOST_ONLY:-/data/s20pilot/usb_host}
USB_TICK=${USB_TICK:-0.2}    # s between checks while waiting (the waits below count checks: 5 a second)
USB_LOOP=${USB_LOOP:-1}      # s between rounds
USB_ROUNDS=${USB_ROUNDS:-0}  # rounds before the loop ends (tests); 0: never

say() { echo "[usbrole $(date +%T)] $*"; }
rd() { cat "$1" 2>/dev/null; }
over() {  # <file> <n>: the file holds a whole number above n
  v=$(rd "$1")
  case "$v" in ''|*[!0-9]*) return 1 ;; esac
  [ "$v" -gt "$2" ]
}

cable_in() { [ -e "$TYPEC/port0-partner" ] || [ "$(rd $PSY/ac/online)" = 1 ]; }
usb_device() {  # any USB device on the bus (not the controller's own root hubs)
  for d in "$USB_DEV"/*-*; do [ -e "$d/idVendor" ] && return 0; done
  return 1
}
pc() { [ "$(rd $UDC_STATE)" = configured ]; }
power_in() { [ "$(rd $PSY/battery/online)" = 30 ]; }  # charger type TIMEOUT: the red panda's 5 V
anything() { usb_device || pc || power_in; }

charger_type() {  # battery/online: the Samsung battery driver's charger type (sec_charging_common.h)
  case "$1" in
    1) echo NONE ;; 3) echo TA ;; 4) echo USB ;; 5) echo USB_CDP ;; 6) echo 9V_TA ;; 9) echo 12V_TA ;;
    10) echo WIRELESS ;; 11) echo HV_WIRELESS ;; 17) echo QC20 ;; 18) echo QC30 ;; 19) echo PDIC ;;
    21) echo "OTG: the phone powers the cable" ;; 30) echo "TIMEOUT: a panda's 5 V" ;; 38) echo PDIC_APDO ;; *) echo "?" ;;
  esac
}
power_now() {  # what changes are logged on (not the battery level)
  t=$(rd $PSY/battery/online)
  echo "charger type $t ($(charger_type $t)), in: ac $(rd $PSY/ac/online) usb $(rd $PSY/usb/online) wireless $(rd $PSY/wireless/online), phone's 5 V out (otg) $(rd $PSY/otg/online), battery $(rd $PSY/battery/status)"
}
power() { echo "$(power_now) $(rd $PSY/battery/capacity) %"; }

role() {  # <host|peripheral> <why>
  [ -e "$USB_ROLE" ] || return
  [ "$(rd $USB_ROLE)" = "$1" ] && return
  if echo "$1" > "$USB_ROLE" 2>/dev/null; then say "usb: $1 ($2)"; else say "usb: $1 refused by the kernel ($2)"; fi
}

wait_for() {  # <checks> <test...>: true once the test is, false when the time is up or the cable is out
  n=$1; shift
  while [ "$n" -gt 0 ] && cable_in; do
    "$@" && return 0
    sleep $USB_TICK; n=$((n - 1))
  done
  return 1
}

try_host() {
  role host "looking for a panda"
  wait_for 50 usb_device && return
  cable_in && role peripheral "no USB device in 10 s: a charger"
}

attach() {  # a cable or power just came in
  if [ -f "$USB_HOST_ONLY" ]; then role host "host always ($USB_HOST_ONLY)"; return; fi
  if wait_for 20 anything; then
    usb_device || pc || try_host
    return
  fi
  cable_in || return
  role peripheral "nothing in 4 s: a PC?"
  wait_for 20 pc && return
  cable_in && try_host
}

# every round: $1 1 with the cable in
HV=$PSY/battery/hv_charger_set
charger() {
  b=$(rd $PSY/battery/online)
  if [ "$b" = 30 ] && [ "$b_prev" != 30 ]; then
    echo 1 > $HV 2>/dev/null && say "usb: charger type TIMEOUT (the panda's 5 V): input limit raised"
  fi
  b_prev=$b
  if [ $raised = 1 ] && [ "$1" = 1 ]; then n_in=0; return; fi
  if [ "$b" = 1 ] && usb_device && grep -q '\[sink\]' "$TYPEC/port0/power_role" 2>/dev/null && over $PSY/battery/vbyp_voltage 4499; then
    if [ "$1" = 1 ]; then n_in=$((n_in + 1)); else n_in=1; fi
    if [ $n_in -lt 4 ]; then raised=0; return; fi
    echo 1 > $HV 2>/dev/null && say "usb: charger type NONE with $(rd $PSY/battery/vbyp_voltage) mV in from the panda: input limit raised"
    raised=1
    return
  fi
  n_in=0; raised=0
}

# what turned the phone on, and what turned it off the time before: the PMIC's reasons in the kernel log (KPD: the
# power key; USB_CHG / CBL: power came in on the USB port; PS_HOLD: Android shut down itself; UVLO / SMPL: the supply
# dropped). With the car: "on" from USB_CHG / CBL means the panda's 5 V started the phone, KPD that it took the key
pmic_reasons() {
  dmesg 2>/dev/null | grep -ioE "PMIC@SID[0-9]+:? *Power-(on|off) reason: .*" | sed 's/  */ /g' | sort -u | tr '\n' ';' | sed 's/;$//'
}

loop() {
  was=0; b_prev=""; raised=0; n_in=0; host_only=""; i=0; p_prev=""
  say "usb: role watch started ($USB_ROLE $([ -e "$USB_ROLE" ] && echo "now $(rd $USB_ROLE)" || echo "missing: role not switched on this kernel")), boot reason $(getprop sys.boot.reason 2>/dev/null) / $(getprop ro.boot.bootreason 2>/dev/null), up $(cut -d' ' -f1 /proc/uptime) s"
  pon=$(pmic_reasons)
  [ -n "$pon" ] && say "usb: $pon"
  while true; do
    p=$(power_now)
    if [ "$p" != "$p_prev" ]; then say "usb: power $p $(rd $PSY/battery/capacity) %"; p_prev=$p; fi
    now=0; cable_in && now=1
    h=0; [ -f "$USB_HOST_ONLY" ] && h=1
    if [ "$h" != "$host_only" ]; then host_only=$h; was=0; fi  # the setting changed: as a new connection
    if [ $was = 0 ] && [ $now = 1 ]; then attach; fi
    charger $now
    was=$now
    i=$((i + 1)); [ "$USB_ROUNDS" -gt 0 ] && [ $i -ge "$USB_ROUNDS" ] && return
    sleep $USB_LOOP
  done
}

case "$1" in
  loop) loop ;;
  power) power ;;
esac
