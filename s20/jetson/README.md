# 젯슨: 주변 차·사람, 횡단보도·정지선·화살표 (HUD 테슬라모드 2·3단계)

HUD 앱 **테슬라모드**의 3D 도로에 앞차 말고도 옆 차, 마주 오는 차, 트럭, 오토바이, 사람과 노면의 횡단보도, 정지선,
화살표, 횡단보도 예고 마름모를 그린다. 그리기 전용이고, 주행(조향·가감속)에는 쓰지 않는다.

## 주변 차·사람

```
S20  s20/hud/cars_link.py   작은 카메라 그림(640x384)을 1초에 4~5번 젯슨으로 (TCP 5597)
젯슨 cars_server.py         신경망(YOLOX-tiny)으로 찾고 places.py 로 도로 위 자리를 계산
S20  s20/hud/remote_hud.py  "cars" 로 HUD 앱에 보냄. 레이더 앞차와 같은 차는 빼고 그 차의 모양(트럭 등)만 알려 줌
HUD  TeslaWorldGL.java      그림
```

- 젯슨의 GPU 는 빅모델이 먼저다. 신경망을 네 조각으로 나누고, 빅모델이 한 장을 끝낸 직후 남는 시간이 있을 때만 S20 이
  한 조각을 시킨다. 시간이 모자라면 이쪽이 쉰다.
- 빅모델과 다른 프로그램이다. 이것이 죽어도 빅모델과 주행은 그대로다.
- 설정 > Jetlink 에 주소가 있고 스위치와 HUD 가 켜져 있을 때만 돈다. 젯슨에 설치하지 않았으면 1분에 한 번쯤 물어보기만 한다.

## 횡단보도·정지선·화살표

```
S20  s20/hud/marks_link.py  도로가 있는 부분의 카메라 그림(원래 크기)을 3 m 마다, 많아야 1초에 5번 (TCP 5596)
젯슨 marks_server.py        그림을 바닥에 펴서 지도로 쌓고(road_marks/core.cc) 모양을 읽음. 신경망·GPU 없음, CPU 한 개
S20  s20/hud/remote_hud.py  "marks" 로 HUD 앱에. 그 사이 차가 간 만큼 옮겨 보냄
```

- 시속 86 km 가 넘으면 횡단보도와 정지선, 화살표를 찾지 않는다.
- 유턴 화살표와 글자(어린이보호구역 등)는 모른다.

## 설치

S20 의 설정 > Jetlink 에 기능마다 스위치가 있다(`HudJetsonCars`, `HudJetsonMarks`, 기본 꺼짐). 끄면 몇 초 안에 S20 이
그림을 보내지 않고, 젯슨의 프로그램은 기다리기만 한다.

설치와 지우기는 `install_cars.sh` 첫 줄에 있다. 상태: `journalctl -u npilot-cars -u npilot-marks -n 20`.

`cars/part*.onnx` 는 `make_network.py` 로 만들었다. YOLOX 는 Megvii 의 것(Apache-2.0, `cars/LICENSE`), `places.py` 와
`road_marks/` 는 MIT(`LICENSE`).
