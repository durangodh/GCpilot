#!/usr/bin/env bash
# 젯슨이 패럴랙스를 계산하고, 폰에서 업데이트할 수 있게 설치한다. 빅모델(Jetlink)을 먼저 설치하고, 차를 세운 채로 한 번 실행한다.
#   curl -fsSL https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson/install_parallax.sh | bash
# 지우기: 같은 명령 끝의 "bash" 를 "bash -s -- --remove" 로 바꿔 실행한다. (모델은 Jetlink 에 남는다)
# 그 뒤로는 폰의 설정 > Jetlink > 젯슨 업데이트 에서 한다 (jetson_updater.py 가 이 파일을 다시 실행한다). Jetlink 는 바꾸지 않는다.
set -euo pipefail
FROM=${PARALLAX_FROM:-https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson}
TO=/opt/npilot-parallax
UNIT=/etc/systemd/system/npilot-parallax.service
LIGHT=/opt/npilot-light
LIGHT_UNIT=/etc/systemd/system/npilot-light.service
LIGHT_FILES="server.py tracker.py wire.py libsignal_tracker.so"
# OpenCV 4.11.0.86, PyPI 의 것 그대로. 시스템에는 설치하지 않고 이 서비스만 쓴다
CV=https://files.pythonhosted.org/packages/45/be/1438ce43ebe65317344a87e4b150865c5585f4c0db880a34cdae5ac46881/opencv_python_headless-4.11.0.86-cp37-abi3-manylinux_2_17_aarch64.manylinux2014_aarch64.whl
CV_SHA=6efabcaa9df731f29e5ea9051776715b1bdd1845d7c9530065c7951d2a2899eb
BLAS=/etc/alternatives/libblas.so.3-aarch64-linux-gnu
UPDATER=/opt/npilot-update
UPDATER_UNIT=/etc/systemd/system/npilot-update.service
PX=selfdrive/modeld/parallax
FILES="__init__.py audio.py mapinput.py navinput.py network.py wire.py
  context/__init__.py context/bank.py context/indexes.py context/runtime.py context/stats.npz context/v4.py
  heads/__init__.py heads/edge.py heads/geometry.py heads/head.py heads/v4.py heads/parallax_v2.npz heads/parallax_v4.json heads/parallax_v4.npz
  vision/__init__.py vision/side.py vision/cabin.py vision/sidenet.py"
say() { printf '\n== %s\n' "$*"; }
die() { printf '\n!! %s\n' "$*" >&2; exit 1; }
as_user() { "$@"; }
wait_port() {  # $1: 포트, $2: 초
  local i
  for i in $(seq "$2"); do
    if ss -ltn | grep ":$1 " >/dev/null; then return 0; fi  # grep -q 는 일찍 끝나 pipefail 이 실패로 본다
    sleep 1
  done
  return 1
}

# 카메라 신호등 (폰의 설정 > 크루즈 > 카메라 신호등). $1: 내려받은 곳. 안 되어도 나머지는 그대로 둔다
install_light() {
  local new=$1 file
  if [ "$(cat "$LIGHT/cv/sha" 2>/dev/null)" = "$CV_SHA" ]; then
    sudo cp -r "$LIGHT/cv" "$new/cv" || return 1
  else
    curl -fsSL --retry 3 -o "$new/cv.whl" "$CV" || return 1
    echo "$CV_SHA  $new/cv.whl" | sha256sum -c --quiet - || return 1
    python3 -m zipfile -e "$new/cv.whl" "$new/cv" || return 1
    rm -f "$new/cv.whl"
    echo "$CV_SHA" >"$new/cv/sha" || return 1
  fi
  sudo chmod -R a+rX "$new"
  sudo rm -rf "$LIGHT.new" "$LIGHT.old"
  sudo cp -r "$new" "$LIGHT.new" || return 1
  sudo systemctl stop npilot-light.service 2>/dev/null || true
  if [ -d "$LIGHT" ]; then sudo mv "$LIGHT" "$LIGHT.old" || return 1; fi
  sudo mv "$LIGHT.new" "$LIGHT" || return 1
  # 다른 것에 모두 양보한다
  sudo tee "$LIGHT_UNIT" >/dev/null <<EOF || return 1
[Unit]
Description=Traffic lights in the phone's road picture
After=network.target jetlink-server.service
StartLimitIntervalSec=0

[Service]
User=$USER
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/usr/bin/python3 -u $LIGHT/server.py
Restart=always
RestartSec=5
Nice=10
CPUWeight=30
MemoryMax=600M

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now npilot-light.service || true
  if ! wait_port 5603 20; then
    sudo journalctl -u npilot-light -n 15 --no-pager || true
    sudo systemctl stop npilot-light.service || true
    sudo rm -rf "$LIGHT"  # 폰에는 "업데이트 필요" 로 남는다
    if [ -d "$LIGHT.old" ]; then
      sudo mv "$LIGHT.old" "$LIGHT"
      sudo systemctl start npilot-light.service || true
    fi
    return 1
  fi
  sudo rm -rf "$LIGHT.old"
}

main() {
  if [ "$(id -u)" = 0 ]; then
    # 폰이 시킨 업데이트: root 로 돈다. 모델 일은 처음 설치한 사용자로 한다
    [ -n "${NPILOT_USER:-}" ] || die "sudo 없이 실행하세요."
    USER=$NPILOT_USER
    HOME=$(getent passwd "$USER" | cut -d: -f6)
    export HOME
    sudo() { "$@"; }
    as_user() { runuser -u "$USER" -- "$@"; }
  fi
  if [ "${1:-}" = --remove ]; then
    sudo systemctl disable --now npilot-parallax.service npilot-light.service npilot-update.service 2>/dev/null || true
    sudo rm -f "$UNIT" "$LIGHT_UNIT" "$UPDATER_UNIT"
    sudo rm -rf "$TO" "$LIGHT" "$UPDATER"
    sudo systemctl daemon-reload
    say "지웠습니다. 빅모델은 그대로입니다. 패럴랙스는 S20 이 계산합니다."
    return
  fi
  [ "$(uname -m)" = aarch64 ] && [ -f /etc/nv_tegra_release ] || die "젯슨에서 실행하세요."

  say "1/5 필요한 것 확인"
  # numpy 만 있고 OpenBLAS 가 없으면 계산이 몇 배 느려 폰을 기다리게 한다
  if ! python3 -c 'import numpy' 2>/dev/null || ! readlink -f "$BLAS" | grep openblas >/dev/null; then
    sudo apt-get update -qq || true
    # --no-upgrade, --no-remove: 이미 있는 것은 바꾸거나 지우지 않는다
    sudo apt-get install -y --no-install-recommends --no-upgrade --no-remove python3-numpy libopenblas0-pthread || {
      python3 -c 'import numpy' 2>/dev/null || die "설치하지 못했습니다. 빅모델은 그대로입니다. 이 화면을 찍어 보내 주세요."
      say "빠른 계산(OpenBLAS)을 설치하지 못했습니다. 패럴랙스는 폰이 계산할 수 있습니다. 인터넷을 확인하고 다시 해 주세요."
    }
  fi

  say "2/5 내려받기"
  local new light file
  new=$(mktemp -d)
  light=$(mktemp -d)
  mkdir -p "$new/openpilot/$PX/context" "$new/openpilot/$PX/heads" "$new/openpilot/$PX/vision"
  for file in $FILES; do
    curl -fsSL --retry 3 -o "$new/openpilot/$PX/$file" "$FROM/$PX/$file"
  done
  for file in parallax_server.py parallax_model.py parallax_model.patch jetson_updater.py jetson_rest.py; do
    curl -fsSL --retry 3 -o "$new/$file" "$FROM/s20/jetson/$file"
  done
  for file in $LIGHT_FILES; do
    curl -fsSL --retry 3 -o "$light/$file" "$FROM/s20/jetson/light/$file"
  done

  chmod -R a+rX "$new"
  say "3/5 패럴랙스용 모델"
  local jetlink sha
  jetlink=$(command -v jetlink || echo "$HOME/.local/bin/jetlink")
  sha=$(sed -n "s/^PARALLAX_SHA = '\([0-9a-f]*\)'.*/\1/p" "$new/openpilot/$PX/__init__.py")
  # jetlink 은 관리자 권한을 스스로 묻는다. 폰이 시킨 업데이트에서는 물어볼 사람이 없으니 이미 가진 root 로 부른다
  local made="$HOME/parallax_model"
  if "$jetlink" models inventory --json 2>/dev/null | grep "$sha" >/dev/null; then
    echo "이미 있습니다."
    sudo rm -f "$made/springbok.onnx" "$made/springbok_parallax.onnx"  # 만들다 만 것
  else
    as_user mkdir -p "$made"
    python3 "$new/parallax_model.py" "$made" || die "모델을 만들지 못했습니다. 이 화면을 찍어 보내 주세요."
  fi

  say "4/5 켤 때마다 돌게 하기"
  sudo rm -rf "$TO.new" "$TO.old"
  sudo cp -r "$new" "$TO.new"
  sudo systemctl stop npilot-parallax.service 2>/dev/null || true
  if [ -d "$TO" ]; then sudo mv "$TO" "$TO.old"; fi
  sudo mv "$TO.new" "$TO"
  sudo mkdir -p "$UPDATER"
  for file in jetson_rest.py jetson_updater.py; do
    sudo install -m 755 "$new/$file" "$UPDATER/$file.new"
    sudo mv "$UPDATER/$file.new" "$UPDATER/$file"
  done
  rm -rf "$new"
  # Nice: 빅모델에 먼저 양보한다
  sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=Parallax for the phone, beside Jetlink
After=network.target jetlink-server.service
StartLimitIntervalSec=0

[Service]
User=$USER
Environment=OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
ExecStart=/usr/bin/python3 -u $TO/parallax_server.py
Restart=always
RestartSec=5
Nice=5
MemoryMax=1000M

[Install]
WantedBy=multi-user.target
EOF
  sudo tee "$UPDATER_UNIT" >/dev/null <<EOF
[Unit]
Description=Updates Parallax and Jetlink when the phone asks
After=network.target
StartLimitIntervalSec=0

[Service]
Environment=NPILOT_USER=$USER PYTHONDONTWRITEBYTECODE=1
ExecStart=/usr/bin/python3 -u $UPDATER/jetson_updater.py
Restart=always
RestartSec=5
Nice=5
MemoryMax=300M

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now npilot-parallax.service
  if ! wait_port 5601 20; then
    sudo journalctl -u npilot-parallax -n 25 --no-pager || true
    if [ -d "$TO.old" ]; then
      sudo systemctl stop npilot-parallax.service || true
      sudo rm -rf "$TO"
      sudo mv "$TO.old" "$TO"
      sudo systemctl start npilot-parallax.service || true
      die "새 것이 켜지지 않아 쓰던 것으로 되돌렸습니다. 이 화면을 찍어 보내 주세요."
    fi
    die "아직 켜지지 않았습니다. 이 화면을 찍어 보내 주세요."
  fi
  sudo rm -rf "$TO.old"
  sudo systemctl enable npilot-update.service
  sudo systemctl restart npilot-update.service
  wait_port 5602 20 || die "폰에서 업데이트하는 기능이 켜지지 않았습니다. 패럴랙스는 됩니다. 이 화면을 찍어 보내 주세요."

  say "5/5 카메라 신호등"
  install_light "$light" || say "카메라 신호등은 설치하지 못했습니다. 패럴랙스와 빅모델은 됩니다. 이 화면을 찍어 보내 주세요."
  sudo rm -rf "$light"
  say "다 됐습니다. S20 의 설정 > Jetlink > 빅모델 선택에서 Springbok Parallax 를 고르세요."
}
main "$@"
