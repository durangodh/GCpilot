#!/system/bin/sh
# Android's own home screen (Launcher3, LineageOS's launcher) in landscape like the rest of the phone.
#
# Launcher3 asks for the phone's natural side (portrait) while its "allow home screen rotation" setting is off:
# RotationHelper requests SCREEN_ORIENTATION_NOSENSOR, and Android's rotation lock (autostart.sh landscape_lock) does not
# apply to NOSENSOR. This turns the setting on (pref_allowRotation in its shared preferences, the same switch as
# home settings -> "Allow home screen rotation"); the launcher then asks for no side and follows the locked landscape.
# Done once: when the setting is already on nothing happens. The launcher's process is stopped after the change so it
# reads it (it keeps its preferences in memory and would write its old copy back); Android starts it again by itself.
#
# usage: launcher_rotation.sh [open]   open: the launcher was being opened, open it again after the change
# LAUNCHER_DATA (tests): the apps' data folder, /data/user/0
DATA=${LAUNCHER_DATA:-/data/user/0}
KEY=pref_allowRotation
PREFS=com.android.launcher3.prefs.xml  # Launcher3 LauncherFiles.SHARED_PREFERENCES_KEY (backed-up settings)
OWN=ai.s20.ui                          # the GC pilot screen app (the HOME app), not a launcher to change

home_packages() {
  echo com.android.launcher3
  cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null \
    | grep / | cut -d/ -f1
}

changed=""
for pkg in $(home_packages | sort -u); do
  case "$pkg" in "$OWN"|com.android.settings) continue ;; esac
  d=$DATA/$pkg
  f=$d/shared_prefs/$PREFS
  [ -d "$d" ] || continue
  # a Launcher3 (its preferences file), or Launcher3 itself before it ever saved one
  [ -f "$f" ] || [ -f "$f.bak" ] || [ "$pkg" = com.android.launcher3 ] || continue
  [ -f "$f.bak" ] && mv -f "$f.bak" "$f"  # an interrupted save: Android would read the backup
  grep -q "name=\"$KEY\" value=\"true\"" "$f" 2>/dev/null && continue
  mkdir -p "$d/shared_prefs"
  tmp=$f.s20tmp
  if [ -f "$f" ] && grep -q "<map" "$f"; then
    # the old value and the closing tag out, ours and the closing tag in
    grep -v "name=\"$KEY\"" "$f" | sed 's|<map */>|<map>|; s|</map>||' > "$tmp"
  else
    echo "<?xml version='1.0' encoding='utf-8' standalone='yes' ?>" > "$tmp"
    echo "<map>" >> "$tmp"
  fi
  echo "    <boolean name=\"$KEY\" value=\"true\" />" >> "$tmp"
  echo "</map>" >> "$tmp"
  owner=$(stat -c %u:%g "$d" 2>/dev/null)
  [ -n "$owner" ] && chown "$owner" "$tmp" "$d/shared_prefs" 2>/dev/null
  chmod 660 "$tmp"
  mv -f "$tmp" "$f"
  restorecon "$f" "$d/shared_prefs" 2>/dev/null
  for p in $(pidof "$pkg" 2>/dev/null); do kill -9 "$p" 2>/dev/null; done
  echo "launcher rotation: $pkg home screen rotation on"
  changed="$changed $pkg"
done

if [ "$1" = open ] && [ -n "$changed" ]; then
  for pkg in $changed; do
    am start -a android.intent.action.MAIN -c android.intent.category.HOME -p "$pkg" -f 0x10000000 > /dev/null 2>&1 && break
  done
fi
exit 0
