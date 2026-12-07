#!/bin/sh
# APM (APilotMan) on the phone ROM, like on an EON; run as root by s20/sshd.py when SSH starts. Safe to run every time.
#   $1 openpilot checkout   $2 the user openpilot runs as   $3 openpilot's params dir (Params: ~/.comma/params)
# - /data/params -> openpilot's params (APM: echo -n <value> > /data/params/d/<name>)
# - "comma" (the name APM logs in with, as on a comma device) = a second name for the openpilot user: git pull and the
#   params APM writes stay that user's files
# - git stays refused to root in the checkout (it belongs to the openpilot user): a root git pull rewrote the GitHub
#   login (~/.git-credentials, credential store) as root's file, and the updater then could not read it. The login is
#   given back to the openpilot user here
# - reboot in the SSH shell reboots the phone (Android), as on an EON; there is no init in the chroot
# - /data/backup_params.json (selfdrive/apilot.py) writable by both
OP=$1; U=$2; PARAMS=$3
[ -d "$OP" ] && [ -n "$U" ] && [ -n "$PARAMS" ] || { echo "apm_setup: usage: apm_setup.sh <openpilot> <user> <params dir>"; exit 1; }

mkdir -p /data
[ -d "$PARAMS/d" ] || runuser -u "$U" -- mkdir -p "$PARAMS/d"  # as openpilot would make it, not root's
if [ ! -e /data/params ]; then
  ln -s "$PARAMS" /data/params
elif [ "$(readlink -f /data/params)" != "$(readlink -f "$PARAMS")" ]; then
  echo "apm_setup: /data/params is not openpilot's params ($PARAMS), APM's changes will not reach openpilot"
fi
[ -e /data/openpilot ] || ln -s "$OP" /data/openpilot

if [ "$U" != root ] && [ "$U" != comma ]; then
  if ! id comma > /dev/null 2>&1; then
    useradd -o -u "$(id -u "$U")" -g "$(id -g "$U")" -M -d "$(getent passwd "$U" | cut -d: -f6)" -s /bin/bash comma \
      && echo "apm_setup: user comma = $U"
  fi
  # sshd (no PAM) refuses an account whose password is locked ("!"); "*" = no password, keys only
  case "$(getent shadow comma | cut -d: -f2)" in '!'*) usermod -p '*' comma ;; esac
fi

for d in "$OP" /data/openpilot; do  # undo an earlier version that let root use the checkout
  git config --system --fixed-value --unset-all safe.directory "$d" 2>/dev/null
done
HOME_U=$(getent passwd "$U" | cut -d: -f6)
if [ -n "$HOME_U" ] && [ -e "$HOME_U/.git-credentials" ] && [ "$(stat -c %u "$HOME_U/.git-credentials")" != "$(id -u "$U")" ]; then
  chown "$(id -u "$U"):$(id -g "$U")" "$HOME_U/.git-credentials" && chmod 600 "$HOME_U/.git-credentials" \
    && echo "apm_setup: GitHub login given back to $U"
fi

cat > /usr/local/bin/reboot.tmp <<'EOS'
#!/bin/sh
# phone ROM: reboot the phone (Android), as reboot does on an EON (s20/ssh/apm_setup.sh)
if [ "$(id -u)" = 0 ]; then exec chroot /proc/1/root /system/bin/reboot "$@"; fi
exec sudo -n chroot /proc/1/root /system/bin/reboot "$@"
EOS
chmod 755 /usr/local/bin/reboot.tmp && mv -f /usr/local/bin/reboot.tmp /usr/local/bin/reboot

command -v python3 > /dev/null || { [ -x "$OP/.venv/bin/python3" ] && ln -sf "$OP/.venv/bin/python3" /usr/local/bin/python3; }
chmod 755 "$OP/selfdrive/apilot.py" 2>/dev/null
[ -e /data/backup_params.json ] || echo "[]" > /data/backup_params.json
chmod 666 /data/backup_params.json
exit 0
