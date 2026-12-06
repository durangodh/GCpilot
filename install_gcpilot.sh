#!/usr/bin/env bash
# GC pilot installer, run on a PC with the phone on USB (adb). Does everything after LineageOS + Magisk:
#   Ubuntu chroot -> GC pilot checkout -> build (30-90 min) -> autostart / screen app / boot logo -> reboot.
#
#   curl -fsSLO https://raw.githubusercontent.com/durangodh/GCpilot/s20_dev/install_gcpilot.sh
#   bash install_gcpilot.sh
#
# Needs: bash, adb (platform-tools), curl, sha256sum or shasum. Windows: Git Bash or WSL.
# Phone: Galaxy S20 FE 5G (SM-G781N / SM-G781B, Snapdragon) on LineageOS (r8q) rooted with Magisk, USB debugging on.
# Safe to run again: every step checks what is already done (a stopped build carries on where it was).
set -euo pipefail

REPO=https://github.com/durangodh/GCpilot
BRANCH=s20_dev
RAW=https://raw.githubusercontent.com/durangodh/GCpilot/$BRANCH
UBUNTU=https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release
DL=${GCPILOT_DL:-./gcpilot_download}
TMP=/data/local/tmp/gcpilot
ROOTFS=/data/s20pilot/rootfs

say()  { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
info() { printf '   %s\n' "$*"; }
die()  { printf '\n\033[1;31m중단: %s\033[0m\n' "$*" >&2; exit 1; }

# a script run as root on the phone (pushed as a file: no nested quoting through adb shell / su)
phone_root() {
  local f; f=$(mktemp)
  printf '%s\n' "$1" > "$f"
  adb push "$f" $TMP/step.sh > /dev/null
  rm -f "$f"
  adb shell "su -c 'sh $TMP/step.sh'"
}
# a bash script run as root inside the Ubuntu chroot
chroot_run() {
  local f; f=$(mktemp)
  printf '%s\n' "$1" > "$f"
  adb push "$f" $TMP/chroot_step.sh > /dev/null
  rm -f "$f"
  phone_root "cp $TMP/chroot_step.sh $ROOTFS/root/gcpilot_step.sh && sh /data/s20pilot/enter_chroot.sh 'bash /root/gcpilot_step.sh'"
}
sha256() { if command -v sha256sum > /dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

# ---------------------------------------------------------------- 1. checks
say "1/6 PC 와 폰 확인"
command -v adb > /dev/null || die "adb 가 없습니다 (Android platform-tools 설치 후 PATH 에 추가)"
command -v curl > /dev/null || die "curl 이 없습니다"
n=$(adb devices | awk 'NR > 1 && $2 == "device"' | wc -l | tr -d ' ')
[ "$n" = 1 ] || die "USB 로 연결된 폰이 $n 대입니다 (한 대만, USB 디버깅 허용 확인: adb devices)"
model=$(adb shell getprop ro.product.model | tr -d '\r')
device=$(adb shell getprop ro.product.device | tr -d '\r')
info "폰: $model ($device)"
case "$model $device" in
  *SM-G781*|*r8q*) ;;
  *SM-G780*) die "엑시노스 S20 FE (SM-G780) 는 GPU 가 달라서 안 됩니다" ;;
  *) die "Galaxy S20 FE 5G (SM-G781N / SM-G781B, LineageOS r8q) 가 아닙니다: $model $device" ;;
esac
adb shell "su -c id" 2>/dev/null | grep -q "uid=0" || die "루트 권한이 없습니다 (Magisk 설치, 폰에 뜨는 루트 허용 창에서 '허용')"
adb shell "su -c 'ls /dev/kgsl-3d0'" > /dev/null 2>&1 || die "/dev/kgsl-3d0 이 없습니다 (GPU 장치, LineageOS r8q 인지 확인)"
adb shell "su -c 'mkdir -p $TMP && chmod 777 $TMP'"
info "확인 완료"

# ---------------------------------------------------------------- 2. Ubuntu chroot
say "2/6 우분투 24.04 (chroot)"
if adb shell "su -c 'test -x $ROOTFS/usr/bin/apt'" 2>/dev/null; then
  info "이미 설치되어 있음, 건너뜀"
else
  mkdir -p "$DL"
  name=$(curl -fsSL "$UBUNTU/" | grep -o 'ubuntu-base-24\.04[.0-9]*-base-arm64\.tar\.gz' | sort -uV | tail -n 1)
  [ -n "$name" ] || die "우분투 base 파일 이름을 못 찾았습니다 ($UBUNTU)"
  if [ ! -f "$DL/$name" ]; then
    info "받는 중: $name"
    curl -fL --progress-bar -o "$DL/$name.part" "$UBUNTU/$name" && mv "$DL/$name.part" "$DL/$name"
  fi
  want=$(curl -fsSL "$UBUNTU/SHA256SUMS" | awk -v n="$name" '{ f = $2; sub(/^\*/, "", f); if (f == n) print $1 }')
  [ -n "$want" ] && [ "$(sha256 "$DL/$name")" = "$want" ] || { rm -f "$DL/$name"; die "$name 체크섬이 맞지 않습니다 (다시 실행하면 새로 받음)"; }
  info "체크섬 확인, 폰으로 보내는 중"
  adb push "$DL/$name" /data/local/tmp/ubuntu-base.tar.gz
  curl -fsSL "$RAW/s20/chroot/setup_chroot.sh" -o "$DL/setup_chroot.sh"
  curl -fsSL "$RAW/s20/chroot/enter_chroot.sh" -o "$DL/enter_chroot.sh"
  adb push "$DL/setup_chroot.sh" "$DL/enter_chroot.sh" $TMP/ > /dev/null
  phone_root "sh $TMP/setup_chroot.sh"
  adb shell "su -c 'rm -f /data/local/tmp/ubuntu-base.tar.gz'"
fi
# the chroot entry script (setup_chroot.sh puts it there; again in case an older setup did not)
mkdir -p "$DL"
curl -fsSL "$RAW/s20/chroot/enter_chroot.sh" -o "$DL/enter_chroot.sh"
adb push "$DL/enter_chroot.sh" $TMP/ > /dev/null
phone_root "mkdir -p /data/s20pilot && cp $TMP/enter_chroot.sh /data/s20pilot/enter_chroot.sh && chmod 755 /data/s20pilot/enter_chroot.sh"

# ---------------------------------------------------------------- 3. packages
say "3/6 우분투 기본 프로그램 (git, python, clang, tmux, GPU 컴파일러)"
chroot_run '
set -e
export DEBIAN_FRONTEND=noninteractive
if ! command -v git > /dev/null || ! command -v clang > /dev/null || ! command -v tmux > /dev/null || ! command -v git-lfs > /dev/null; then
  apt-get update -q
  apt-get install -y -q git git-lfs python3 python3-pip sudo usbutils clang tmux curl ca-certificates
fi
python3 -c "import tinymesa" 2>/dev/null || pip3 install -q --break-system-packages tinymesa==25.2.7.2
echo "   packages ok"
'

# ---------------------------------------------------------------- 4. checkout
say "4/6 GC pilot 받기 ($BRANCH)"
chroot_run "
set -e
if [ -d /root/openpilot/.git ]; then
  cd /root/openpilot
  git config remote.origin.url $REPO
  git config remote.origin.fetch '+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH'
  git fetch -q origin
  git checkout -q -B $BRANCH origin/$BRANCH
  echo '   이미 있음: 최신으로 맞춤'
else
  cd /root && GIT_LFS_SKIP_SMUDGE=1 git clone -q -b $BRANCH --single-branch $REPO openpilot
  echo '   받음'
fi
cd /root/openpilot && echo \"   버전: \$(git rev-parse --short HEAD)\"
"

# ---------------------------------------------------------------- 5. build
say "5/6 빌드 (30~90분, 폰 화면이 꺼져도 계속됨. 이 창은 닫지 마세요)"
LOGP=$ROOTFS/root/s20logs/build.log
OUT=$ROOTFS/root/s20logs/install_build.out
built=$(adb shell "su -c 'grep -c \"PASS: openpilot built\" $OUT 2>/dev/null'" | tr -d '\r' || true)
running=$(adb shell "su -c 'pgrep -f \"[b]ash s20/build.sh\" > /dev/null && echo yes'" | tr -d '\r' || true)
if [ "${built:-0}" -ge 1 ] 2>/dev/null && [ "$running" != yes ]; then
  info "이미 빌드됨, 건너뜀 (다시 빌드: 폰에서 설정 → 장치 → 전체 재빌드)"
else
  if [ "$running" != yes ]; then
    # in the background on the phone (setsid): a USB hiccup or a closed adb does not stop it
    chroot_run "mkdir -p /root/s20logs && cd /root/openpilot && setsid nohup bash s20/build.sh > /root/s20logs/install_build.out 2>&1 < /dev/null & echo '   빌드 시작'"
  else
    info "빌드가 이미 돌고 있음: 이어서 지켜봄"
  fi
  last=""; t0=$(date +%s)
  while true; do
    sleep 20
    st=$(adb shell "su -c 'grep \"^== \" $LOGP 2>/dev/null | tail -n 1'" 2>/dev/null | tr -d '\r' || true)
    res=$(adb shell "su -c 'grep -E \"PASS: openpilot built|FAIL\" $OUT 2>/dev/null | tail -n 1'" 2>/dev/null | tr -d '\r' || true)
    [ -n "$st" ] && [ "$st" != "$last" ] && { info "$(( ($(date +%s) - t0) / 60 ))분: $st"; last=$st; }
    case "$res" in
      *PASS*) info "빌드 성공"; break ;;
      *FAIL*) adb shell "su -c 'tail -n 30 $OUT'" || true
              die "빌드 실패: $res (기록: 폰 $LOGP). 고친 뒤 이 스크립트를 다시 실행하면 이어서 합니다" ;;
    esac
    if [ -z "$(adb devices | awk 'NR > 1 && $2 == "device"')" ]; then
      info "폰 연결이 끊겼습니다: 빌드는 폰에서 계속됩니다. 다시 연결하면 이어서 지켜봄"; continue
    fi
    # stopped without a result (killed, phone rebooted): say so instead of waiting for ever
    if [ -z "$res" ] && [ -z "$(adb shell "su -c 'pgrep -f \"[b]ash s20/build.sh\" > /dev/null && echo yes'" 2>/dev/null | tr -d '\r')" ]; then
      die "빌드가 결과 없이 멈췄습니다 (기록: 폰 $LOGP). 이 스크립트를 다시 실행하면 다시 빌드합니다"
    fi
  done
fi

# ---------------------------------------------------------------- 6. autostart
say "6/6 자동 실행 · 화면 앱 · 부팅 로고 설치"
phone_root "sh $ROOTFS/root/openpilot/s20/android/autostart.sh install"
adb shell "su -c 'rm -rf $TMP'" || true
say "설치 끝! 폰을 재부팅합니다"
info "부팅 로고(GC pilot)는 두 번째 부팅부터 보입니다."
info "판다 없이 화면 시험: 설정 → S20 → 실행 모드 demo / 실차: manager"
info "업데이트: 설정 → S20 → 업데이트"
adb reboot
