#!/usr/bin/env bash
# 젯슨에 Springbok 모델을 넣고, 폰에서 젯슨을 업데이트할 수 있게 설치한다. 빅모델(Jetlink)을 먼저 설치하고, 차를 세운 채로 한 번 실행한다.
#   curl -fsSL https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson/install_parallax.sh | bash
# 지우기: 같은 명령 끝의 "bash" 를 "bash -s -- --remove" 로 바꿔 실행한다. (모델은 Jetlink 에 남는다)
# 그 뒤로는 폰의 설정 > Jetlink > 젯슨 에서 한다 (jetson_updater.py 가 이 파일을 다시 실행한다). Jetlink 는 바꾸지 않는다.
# 파일 이름은 그대로 둔다: 이미 설치된 젯슨이 이 이름으로 찾는다.
set -euo pipefail
FROM=${PARALLAX_FROM:-https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson}
UPDATER=/opt/npilot-update
UPDATER_UNIT=/etc/systemd/system/npilot-update.service
SPRINGBOK=74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9  # 만들 모델 (selfdrive/modeld/remote_model.py)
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

# 전에 넣었던 작은 모델(패럴랙스)과 카메라 신호등은 이제 없다
remove_old() {
  local name
  for name in npilot-parallax npilot-light; do
    if [ -e "/etc/systemd/system/$name.service" ] || [ -d "/opt/$name" ]; then
      sudo systemctl disable --now "$name.service" 2>/dev/null || true
      sudo rm -f "/etc/systemd/system/$name.service"
      sudo rm -rf "/opt/$name" "/opt/$name.old" "/opt/$name.new"
      sudo systemctl daemon-reload
      echo "$name 을 지웠습니다."
    fi
  done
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
    remove_old
    sudo systemctl disable --now npilot-update.service 2>/dev/null || true
    sudo rm -f "$UPDATER_UNIT"
    sudo rm -rf "$UPDATER"
    sudo systemctl daemon-reload
    say "지웠습니다. 빅모델은 그대로입니다."
    return
  fi
  [ "$(uname -m)" = aarch64 ] && [ -f /etc/nv_tegra_release ] || die "젯슨에서 실행하세요."

  say "1/3 내려받기"
  local new file
  new=$(mktemp -d)
  for file in parallax_model.py parallax_model.patch jetson_updater.py jetson_rest.py; do
    curl -fsSL --retry 3 -o "$new/$file" "$FROM/s20/jetson/$file"
  done
  chmod -R a+rX "$new"

  say "2/3 Springbok 모델"
  local jetlink
  jetlink=$(command -v jetlink || echo "$HOME/.local/bin/jetlink")
  # jetlink 은 관리자 권한을 스스로 묻는다. 폰이 시킨 업데이트에서는 물어볼 사람이 없으니 이미 가진 root 로 부른다
  local made="$HOME/parallax_model"
  if "$jetlink" models inventory --json 2>/dev/null | grep "$SPRINGBOK" >/dev/null; then
    echo "이미 있습니다."
    sudo rm -f "$made/springbok.onnx" "$made/springbok_parallax.onnx"  # 만들다 만 것
  else
    as_user mkdir -p "$made"
    python3 "$new/parallax_model.py" "$made" || die "모델을 만들지 못했습니다. 이 화면을 찍어 보내 주세요."
  fi

  say "3/3 켤 때마다 돌게 하기"
  remove_old
  sudo mkdir -p "$UPDATER"
  for file in jetson_rest.py jetson_updater.py; do
    sudo install -m 755 "$new/$file" "$UPDATER/$file.new"
    sudo mv "$UPDATER/$file.new" "$UPDATER/$file"
  done
  rm -rf "$new"
  sudo tee "$UPDATER_UNIT" >/dev/null <<EOF
[Unit]
Description=Updates Jetlink and its helpers when the phone asks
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
  sudo systemctl enable npilot-update.service
  sudo systemctl restart npilot-update.service
  wait_port 5602 20 || die "폰에서 업데이트하는 기능이 켜지지 않았습니다. 빅모델은 됩니다. 이 화면을 찍어 보내 주세요."
  say "다 됐습니다. 폰의 설정 > Jetlink > 빅모델 선택에서 Springbok Parallax 를 고르세요."
}
main "$@"
