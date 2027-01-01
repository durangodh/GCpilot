#!/usr/bin/env bash
# 젯슨이 패럴랙스를 계산하게 설치한다. 빅모델(Jetlink)을 먼저 설치하고, 차를 세운 채로 한 번 실행한다.
#   curl -fsSL https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson/install_parallax.sh | bash
# 지우기: 같은 명령 끝의 "bash" 를 "bash -s -- --remove" 로 바꿔 실행한다. (모델은 Jetlink 에 남는다)
# Jetlink 는 바꾸지 않는다. S20 을 업데이트한 뒤 화면에 "패럴랙스 · S20" 으로 나오면 다시 실행한다.
set -euo pipefail
FROM=${PARALLAX_FROM:-https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson}
TO=/opt/npilot-parallax
UNIT=/etc/systemd/system/npilot-parallax.service
PX=selfdrive/modeld/parallax
FILES="__init__.py audio.py mapinput.py navinput.py network.py wire.py
  context/__init__.py context/bank.py context/indexes.py context/runtime.py context/stats.npz context/v4.py
  heads/__init__.py heads/edge.py heads/geometry.py heads/head.py heads/v4.py heads/parallax_v2.npz heads/parallax_v4.json heads/parallax_v4.npz
  vision/__init__.py vision/side.py vision/cabin.py vision/sidenet.py"
say() { printf '\n== %s\n' "$*"; }
die() { printf '\n!! %s\n' "$*" >&2; exit 1; }

main() {
  [ "$(id -u)" != 0 ] || die "sudo 없이 실행하세요."
  if [ "${1:-}" = --remove ]; then
    sudo systemctl disable --now npilot-parallax.service 2>/dev/null || true
    sudo rm -f "$UNIT"
    sudo rm -rf "$TO"
    sudo systemctl daemon-reload
    say "지웠습니다. 빅모델은 그대로입니다. 패럴랙스는 S20 이 계산합니다."
    return
  fi
  [ "$(uname -m)" = aarch64 ] && [ -f /etc/nv_tegra_release ] || die "젯슨에서 실행하세요."

  say "1/4 필요한 것 확인"
  if ! python3 -c 'import numpy' 2>/dev/null; then
    sudo apt-get update -qq
    # --no-upgrade, --no-remove: 이미 있는 것은 바꾸거나 지우지 않는다
    sudo apt-get install -y --no-install-recommends --no-upgrade --no-remove python3-numpy libopenblas0-pthread ||
      die "설치하지 못했습니다. 빅모델은 그대로입니다. 이 화면을 찍어 보내 주세요."
  fi

  say "2/4 내려받기"
  local new file
  new=$(mktemp -d)
  mkdir -p "$new/openpilot/$PX/context" "$new/openpilot/$PX/heads" "$new/openpilot/$PX/vision"
  for file in $FILES; do
    curl -fsSL --retry 3 -o "$new/openpilot/$PX/$file" "$FROM/$PX/$file"
  done
  for file in parallax_server.py parallax_model.py parallax_model.patch; do
    curl -fsSL --retry 3 -o "$new/$file" "$FROM/s20/jetson/$file"
  done

  say "3/4 패럴랙스용 모델"
  local jetlink sha
  jetlink=$(command -v jetlink || echo "$HOME/.local/bin/jetlink")
  sha=$(sed -n "s/^PARALLAX_SHA = '\([0-9a-f]*\)'.*/\1/p" "$new/openpilot/$PX/__init__.py")
  if "$jetlink" models inventory --json 2>/dev/null | grep -q "$sha"; then
    echo "이미 있습니다."
  else
    python3 "$new/parallax_model.py" || die "모델을 만들지 못했습니다. 이 화면을 찍어 보내 주세요."
  fi

  say "4/4 켤 때마다 돌게 하기"
  sudo systemctl stop npilot-parallax.service 2>/dev/null || true
  sudo rm -rf "$TO"
  sudo cp -r "$new" "$TO"
  rm -rf "$new"
  sudo chmod -R a+rX "$TO"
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
  sudo systemctl daemon-reload
  sudo systemctl enable --now npilot-parallax.service
  local i
  for i in $(seq 20); do
    if ss -ltn | grep -q ':5601 '; then
      say "다 됐습니다. S20 의 설정 > Jetlink > 빅모델 선택에서 Springbok Parallax 를 고르세요."
      return
    fi
    sleep 1
  done
  journalctl -u npilot-parallax -n 25 --no-pager || true
  die "아직 켜지지 않았습니다. 이 화면을 찍어 보내 주세요."
}
main "$@"
