#!/usr/bin/env bash
# 젯슨에 "주변 차·사람 찾기"를 설치한다. 빅모델(Jetlink)을 먼저 설치하고, 차를 세운 채로 한 번 실행한다. 몇 분 걸린다.
#   curl -fsSL https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson/install_cars.sh | bash
# 지우기: 같은 명령 끝의 "bash" 를 "bash -s -- --remove" 로 바꿔 실행한다.
# JetPack 을 업데이트한 뒤에는 다시 실행한다(신경망을 새 TensorRT 에 맞춰 다시 만든다). 빅모델 쪽은 건드리지 않는다.
set -euo pipefail
FROM=${CARS_FROM:-https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson}
TO=/opt/npilot-cars
UNIT=/etc/systemd/system/npilot-cars.service
say() { printf '\n== %s\n' "$*"; }
die() { printf '\n!! %s\n' "$*" >&2; exit 1; }

main() {
  [ "$(id -u)" != 0 ] || die "sudo 없이 실행하세요."
  if [ "${1:-}" = --remove ]; then
    sudo systemctl disable --now npilot-cars.service 2>/dev/null || true
    sudo rm -f "$UNIT"
    sudo rm -rf /opt/npilot-cars
    sudo systemctl daemon-reload
    say "지웠습니다. 빅모델은 그대로입니다."
    return
  fi
  [ "$(uname -m)" = aarch64 ] && [ -f /etc/nv_tegra_release ] || die "젯슨에서 실행하세요."

  say "1/4 필요한 것 확인"
  local need=() major
  major=$(ldconfig -p | sed -n 's/^[[:space:]]*libnvinfer\.so\.\([0-9]*\) .*/\1/p' | sort -n | tail -n 1)
  [ -n "$major" ] || die "TensorRT 가 없습니다. 빅모델(Jetlink)을 먼저 설치하세요."
  python3 -c 'import numpy' 2>/dev/null || need+=(python3-numpy)
  python3 -c 'import PIL' 2>/dev/null || need+=(python3-pil)
  if ! python3 -c 'import tensorrt' 2>/dev/null; then
    # 파이썬용은 깔린 TensorRT 와 버전이 똑같아야 한다. 안 맞춰 깔면 빅모델이 쓰는 것까지 바뀔 수 있다.
    local version
    version=$(dpkg-query -W -f='${Version}' "libnvinfer$major" 2>/dev/null || true)
    [ -n "$version" ] || die "TensorRT $major 의 버전을 알 수 없습니다. 이 화면을 찍어 보내 주세요."
    need+=("python3-libnvinfer=$version")
  fi
  if [ ${#need[@]} -gt 0 ]; then
    echo "설치: ${need[*]}"
    sudo apt-get update -qq
    # --no-upgrade, --no-remove: 이미 있는 것은 바꾸거나 지우지 않는다
    sudo apt-get install -y --no-install-recommends --no-upgrade --no-remove "${need[@]}" ||
      die "설치하지 못했습니다. 빅모델은 그대로입니다. 이 화면을 찍어 보내 주세요."
  fi
  python3 -c 'import tensorrt as t; print("TensorRT", t.__version__)' || die "TensorRT 를 파이썬에서 열 수 없습니다. 이 화면을 찍어 보내 주세요."

  say "2/4 내려받기"
  local new file
  new=$(mktemp -d)
  mkdir "$new/cars"
  for file in cars_server.py places.py LICENSE cars/LICENSE cars/part1.onnx cars/part2.onnx cars/part3.onnx cars/part4.onnx; do
    curl -fsSL --retry 3 -o "$new/$file" "$FROM/$file"
  done
  sudo systemctl stop npilot-cars.service 2>/dev/null || true
  sudo mkdir -p "$TO/cars" "$TO/engines"
  sudo cp -r "$new/." "$TO/"
  rm -rf "$new"
  sudo chmod -R a+rX "$TO"
  sudo chown -R "$USER" "$TO/engines"

  say "3/4 이 젯슨에 맞게 만들기 (몇 분 걸립니다. 전원을 끄지 마세요)"
  python3 "$TO/cars_server.py" --build

  say "4/4 켤 때마다 돌게 하기"
  sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=Cars and people around for the HUD
After=network.target jetlink-server.service
StartLimitIntervalSec=0

[Service]
User=$USER
SupplementaryGroups=video render
ExecStart=/usr/bin/python3 -u $TO/cars_server.py
Restart=always
RestartSec=10
Nice=5
MemoryMax=1500M

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now npilot-cars.service
  sleep 6
  if ss -ltn | grep -q ':5597 '; then
    say "다 됐습니다."
  else
    journalctl -u npilot-cars -n 15 --no-pager || true
    die "아직 켜지지 않았습니다. 이 화면을 찍어 보내 주세요."
  fi
}
main "$@"
