#!/usr/bin/env bash
# 젯슨에 "주변 차·사람·신호등 찾기"와 "횡단보도·정지선·화살표 읽기"를 설치한다. 빅모델(Jetlink)을 먼저 설치하고, 차를 세운 채로 한 번 실행한다. 몇 분 걸린다.
#   curl -fsSL https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson/install_cars.sh | bash
# 지우기: 같은 명령 끝의 "bash" 를 "bash -s -- --remove" 로 바꿔 실행한다.
# JetPack 을 업데이트한 뒤에는 다시 실행한다(신경망을 새 TensorRT 에 맞춰 다시 만든다). 빅모델 쪽은 건드리지 않는다.
set -euo pipefail
FROM=${CARS_FROM:-https://raw.githubusercontent.com/durangodh/GCpilot/g_jetson/s20/jetson}
TO=/opt/npilot-cars
UNITS=/etc/systemd/system
say() { printf '\n== %s\n' "$*"; }
die() { printf '\n!! %s\n' "$*" >&2; exit 1; }

unit() {  # 이름, 설명, 프로그램, 양보하는 정도
  sudo tee "$UNITS/$1.service" >/dev/null <<EOF
[Unit]
Description=$2
After=network.target jetlink-server.service
StartLimitIntervalSec=0

[Service]
User=$USER
SupplementaryGroups=video render
Environment=OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
ExecStart=/usr/bin/python3 -u $TO/$3
Restart=always
RestartSec=10
Nice=$4
MemoryMax=1500M

[Install]
WantedBy=multi-user.target
EOF
}

main() {
  [ "$(id -u)" != 0 ] || die "sudo 없이 실행하세요."
  if [ "${1:-}" = --remove ]; then
    sudo systemctl disable --now npilot-cars.service npilot-marks.service 2>/dev/null || true
    sudo rm -f /etc/systemd/system/npilot-cars.service /etc/systemd/system/npilot-marks.service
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
  command -v g++ >/dev/null || need+=(g++)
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
  mkdir "$new/cars" "$new/road_marks"
  for file in cars_server.py places.py lights.py marks_server.py LICENSE cars/LICENSE cars/lamps.npz cars/part{1,2,3,4}.onnx \
      road_marks/{__init__,beside,calm,colors,crossroads,dashes,edges,margins,marks,posts,road,shapes,tidy,ways}.py road_marks/core.cc; do
    curl -fsSL --retry 3 -o "$new/$file" "$FROM/$file"
  done
  g++ -std=c++17 -O3 -ffast-math -fno-finite-math-only -mcpu=native -fPIC -c "$new/road_marks/core.cc" -o "$new/core.o" ||
    die "노면 읽기를 만들지 못했습니다. 이 화면을 찍어 보내 주세요."
  g++ -shared -s "$new/core.o" -o "$new/road_marks/core.so"
  rm "$new/core.o"
  sudo systemctl stop npilot-cars.service npilot-marks.service 2>/dev/null || true
  sudo mkdir -p "$TO/cars" "$TO/engines"
  sudo cp -r "$new/." "$TO/"
  rm -rf "$new"
  sudo chmod -R a+rX "$TO"
  sudo chown -R "$USER" "$TO/engines"

  say "3/4 이 젯슨에 맞게 만들기 (몇 분 걸립니다. 전원을 끄지 마세요)"
  python3 "$TO/cars_server.py" --build

  say "4/4 켤 때마다 돌게 하기"
  unit npilot-cars "Cars and people around for the HUD" cars_server.py 5
  unit npilot-marks "Crosswalks, stop lines and arrows for the HUD" marks_server.py 10
  sudo systemctl daemon-reload
  sudo systemctl enable --now npilot-cars.service npilot-marks.service
  sleep 8
  if ss -ltn | grep -q ':5597 ' && ss -ltn | grep -q ':5596 '; then
    say "다 됐습니다. S20 의 설정 > Jetlink 에서 원하는 표시를 켜세요."
  else
    journalctl -u npilot-cars -u npilot-marks -n 25 --no-pager || true
    die "아직 켜지지 않았습니다. 이 화면을 찍어 보내 주세요."
  fi
}
main "$@"
