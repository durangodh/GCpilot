# 젯슨으로 빅모델 돌리기

콤마 openpilot 1.0.1의 빅모델(Impala)을 젯슨에서 돌리고 폰이 랜선으로 받아 씁니다. 모델은 인게이지가 해제된 동안에만 젯슨으로 바뀝니다.

- 시동 직후에는 폰 모델로 바로 인게이지할 수 있습니다. 젯슨은 뒤에서 연결합니다.
- 젯슨이 준비된 뒤 인게이지를 해제하면 1초쯤 뒤에 젯슨으로 바뀝니다. 바뀌는 몇 초 동안은 인게이지가 안 됩니다("젯슨 모델로 전환 중"). 해제하지 않으면 폰 모델로 계속 갑니다.
- 젯슨이 없거나 응답이 없으면 폰 모델로 주행합니다.
- 주행 중 젯슨이 멈추면 경고와 함께 인게이지가 풀리고 폰 모델로 바뀝니다. 바로 다시 인게이지할 수 있습니다. 젯슨은 다시 연결해 두고, 그다음 해제할 때 다시 바뀝니다.
- 한 번 주행하는 동안 세 번 멈추면 다음 시동까지 폰 모델로만 갑니다.

## 준비물

- Jetson Orin Nano Super 8GB, JetPack 6.2 이상, 저장 공간 10GB 이상
- 기가비트 랜 포트가 있는 USB-C 허브, 랜선
- 젯슨 전원은 폰과 따로

## 연결

- 폰 C 포트 → 허브
- 차량 충전기 → 허브의 PD 포트
- 판다 → 허브의 USB 포트(PD 포트 아님), 5V 전원이 없는 USB A-A 케이블
- 젯슨 랜 포트 → 허브 랜 포트

## 젯슨 설치(집에서 한 번)

젯슨을 와이파이로 인터넷에 연결하고 터미널에서 실행합니다.

```
git clone --depth 1 --filter=blob:none --no-checkout -b g_jetson https://github.com/durangodh/GCpilot bigmodel
cd bigmodel
git sparse-checkout set --no-cone /tools/jetson/ /third_party/jetlink/ /selfdrive/modeld/big_model.json
git checkout
sudo bash tools/jetson/install.sh
sudo reboot
```

다시 부팅하면 젯슨의 랜 포트는 폰 전용이 됩니다. 젯슨 인터넷은 와이파이로 씁니다.

## 모델

설치할 때 콤마가 공개한 파일(762 MB)을 받아 젯슨용으로 바꿉니다. 모델 값은 콤마 파일 그대로이고, 결과가 정해진 파일과 1바이트라도 다르면 설치가 멈춥니다.

## 폰 설정

설정 → 소프트웨어 → **빅모델 (젯슨)** 을 켭니다. 다음 시동부터 적용됩니다. 같은 자리에 지금 상태와 연결 그림이 나옵니다. 그림은 허브, 충전기, 판다, 랜 포트를 폰이 알아봤는지 바로 보여줍니다(시동을 안 켜도 됨).

## 확인(젯슨에서)

```
systemctl status bigmodel          # active (running)이면 정상
journalctl -u bigmodel -n 30       # 오류 내용
sudo nvpmodel -q                   # MAXN_SUPER이면 정상
```

## 지우기(젯슨에서)

```
sudo systemctl disable --now bigmodel bigmodel-dhcp bigmodel-power
sudo nmcli connection delete bigmodel-phone
sudo rm -r /opt/bigmodel /etc/systemd/system/bigmodel*.service
```
