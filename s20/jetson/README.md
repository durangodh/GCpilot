# 젯슨: 주변 차·사람 찾기 (HUD 테슬라모드 2단계)

HUD 앱 **테슬라모드**의 3D 도로에 앞차 말고도 옆 차, 마주 오는 차, 트럭, 오토바이, 사람을 그린다. 그리기 전용이고,
주행(조향·가감속)에는 쓰지 않는다.

```
S20  s20/hud/cars_link.py   작은 카메라 그림(640x384)을 1초에 4~5번 젯슨으로 (TCP 5597)
젯슨 cars_server.py         신경망(YOLOX-tiny)으로 찾고 places.py 로 도로 위 자리를 계산
S20  s20/hud/remote_hud.py  "cars" 로 HUD 앱에 보냄. 레이더 앞차와 같은 차는 빼고 그 차의 모양(트럭 등)만 알려 줌
HUD  TeslaWorldGL.java      그림
```

- 젯슨의 GPU 는 빅모델이 먼저다. 신경망을 네 조각으로 나누고, 빅모델이 한 장을 끝낸 직후 남는 시간이 있을 때만 S20 이
  한 조각을 시킨다. 시간이 모자라면 이쪽이 쉰다.
- 빅모델과 다른 프로그램이다. 이것이 죽어도 빅모델과 주행은 그대로다.
- 설정 > Jetlink 에 주소가 있고 HUD 가 켜져 있을 때만 돈다. 젯슨에 설치하지 않았으면 1분에 한 번쯤 물어보기만 한다.

설치와 지우기는 `install_cars.sh` 첫 줄에 있다. 상태: `journalctl -u npilot-cars -n 20`.

`cars/part*.onnx` 는 `make_network.py` 로 만들었다. YOLOX 는 Megvii 의 것(Apache-2.0, `cars/LICENSE`), `places.py` 는
MIT(`LICENSE`).
