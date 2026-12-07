# s20pilot — Galaxy S20 FE(스냅드래곤 865) 포팅

콤마 공식 master(c06483b, 2026-12-04 기준; 이전 0a3796c 2026-12-03, ca236a9 2026-12-02, d95aef4 2026-11-29. 처음 af90646 0.11.4 에서 올림; tinygrad 는 S20 GPU 패치가 맞는 ec91b74 유지)를 갤럭시 S20 FE 5G에서 돌리기 위한 브랜치.
구조: LineageOS(r8q) + Magisk 루팅 → 안드로이드 최소화 → 우분투 24.04 arm64 chroot 안에서 openpilot 실행.

## 기기 조건
- **SM-G781N / SM-G781B** (S20 FE 5G, 스냅드래곤 865, Adreno 650)
- SM-G780F(엑시노스)는 불가
- tinygrad QCOM 백엔드는 Adreno 6xx(7.3 미만)만 허용 → 650 통과

## 구조
```
[안드로이드 (LineageOS, root)]
  ├─ 카메라 브리지 앱 (Camera2: 도로 + 광각) ──┐ 공유메모리
  ├─ GPS / 센서 전달                            │
  └─ 화면 표시                                  ▼
[우분투 chroot]  /data/s20pilot/rootfs
  ├─ openpilot (master)
  ├─ modeld → tinygrad QCOM (/dev/kgsl-3d0, Mesa IR3)
  └─ pandad → libusb (/dev/bus/usb, OTG)
```

## 폴더
| 폴더 | 내용 |
|---|---|
| `chroot/` | chroot 설치·진입 스크립트 |
| `tests/` | 단계별 검증 스크립트 |
| `android/` | 카메라 브리지 앱 (Camera2 → VisionIPC) |
| `calib/` | 카메라 화각(intrinsics) 보정값 |

## 단계 (각 단계 통과 못 하면 멈춤)
| 단계 | 내용 | 통과 기준 | 스크립트 |
|---|---|---|---|
| 1 | LineageOS + Magisk | 루트 쉘 | `root/README.md` — **통과 2026-11-28** (23.2-20261114-NIGHTLY-r8q, kgsl-3d0 확인) |
| 2 | 우분투 chroot | chroot 진입, apt 동작 | `chroot/setup_chroot.sh` — **통과 2026-11-28** |
| 3 | **GPU** | **통과 2026-11-28** (gpu_id 6.5.0, IR3, matmul 512² 4.58 ms) — tinygrad `DEV=QCOM:IR3` 연산 성공, gpu_id 6.5.x (QCOMCL 컴파일러는 a630 전용이라 Mesa ir3 사용) | `tests/stage3_gpu.sh` |
| 4 | 판다 | USB 인식, CAN 수신 | `tests/stage4_panda.sh` |
| 5 | 빌드 | `scons` 완료, 모델 컴파일 — `build.sh` **통과 2026-11-28** | `tests/stage5_model.sh` — 2026-11-28 주행 모델 컴파일·실행 통과: FLOAT16+NOLOCALS+JIT, **IMAGE=0 주행 54~56 ms/회, 운전자 모니터링 42~44 ms/회** (IMAGE=1 도 돌지만 커널 다수가 512 B spill + 48 레지스터 → NOOPT, ~100 ms. 기본값 IMAGE=0) |
| 6 | 카메라 브리지 | 도로·광각 20fps | `android/`, `camerad/` — 2026-11-28 도로 카메라 30fps 수신(지연 ~3 ms), 20Hz로 골라 VisionIPC 전송. 광각은 동시 열기 불가 (`s20camlist`: 논리 멀티카메라·동시 조합 없음) → **실험 토글 '광각 카메라로 두 영상'(설정 → S20, 기본 꺼짐)**: 광각(2번) 하나로 광각 영상은 카메라가 바로, 주행 영상은 더 큰 두 번째 출력의 가운데를 잘라 확대 (`android/src/s20cam/Split.java`, `/data/s20pilot/camera.mode` = main/uw). 2026-11-29 데모 측정 (`tests/model_stat.sh`): 도로·광각·모델 모두 20.0 Hz, 모델 실행 37.6 ms 평균 / 48.8 ms 최대, 프레임 손실 0.5 % 최대 → 통과 (일반 카메라만: 34.2 / 39.0 ms, 0 %). 브리지가 20 Hz 프레임만 쓰게 바꾼 뒤 60초: 36.5 ms 평균 / 58.0 ms 최대, 손실 0.5 % 최대 → 통과 (가끔 50 ms 넘는 튐, 실차에서 재확인). 주행 영상 부드러운 확대(쌍선형) 후 60초: 36.5 ms 평균 / 51.4 ms 최대, 손실 0.5 % → 통과. 주행 영상은 카메라가 알려주는 렌즈 왜곡(`LENS_DISTORTION`)도 보정 (가장자리 수~수십 px, 가운데 0; s20cam.log 의 plan 줄에 계수와 최대 이동량, `undistort=0` 으로 끔). 광각 영상은 보정하지 않음 (콤마 3 광각도 왜곡 렌즈이고 모델이 그대로 학습). 이 폰(카메라 2) 계수: k1 -0.0191 k2 0.0221 k3 -0.0218 → 주행 영상 가장자리 최대 2.6 px (모델 기준 1 px 미만), 60초 36.4 ms 평균 / 52.7 ms 최대, 손실 0 %. **2026-11-30 광각 모드의 주행 영상을 GPU로** (`android/src/s20cam/GpuSplit.java`): CPU 처리 때 광각 5분 데모 CPU 81°C / GPU 63°C, 광각 끄면 CPU 63°C → 자르기·확대·왜곡 보정을 셰이더로 옮김 (YUV 그대로 올려 색 변환 없음, NV12 를 링에 바로 읽어 씀, 실패하면 CPU 로 자동 복귀, `gpu=0` 으로 끔). 데스크톱 GL 에서 CPU 표와 비교: 모든 픽셀 1 단계 이내, 치우침 없음 (`android/tests/test_gpu_split.py`). 로그 `s20cam.log` 의 `road frame ... (gpu N ms (upload U, priority P))`. 지연 줄이기: 쓰는 영역만 올림 (실험 카메라 기준 24 %), NV12 한 번에 읽기, GPU 우선순위 높음 요청 (EGL_IMG_context_priority). 폰 측정 (광각, 데모, 팬 없음): 프레임 24~26 ms → 9.6~12.4 ms (올리기 2.0 ms, priority high), 20 fps; 5분 뒤 CPU 60 °C / GPU 60 °C (CPU 처리 때 81 / 63). **2026-11-29 IMAGE=1 모델로 카메라 20.1 Hz → modelV2 20.0 Hz, 모델 실행 34.2 ms 평균 / 39.0 ms 최대, 프레임 손실 0 % — 인게이지 가능 속도 통과** (`tests/stage6_pipeline.sh`) |
| 7 | 화면·GPS·센서 | UI 표시, 위치 수신 | 7a IMU `sensord/` — **통과 2026-11-28** (가속도·자이로 103 Hz, 정지 시 [-0.44, -0.09, -9.88]; 2026-12: 이 값은 기기 좌표였고 콤마 센서 좌표는 [9.8, 0, 0]이라 바로잡음, `sensord/s20sensord.py`) / 7b GPS — **통과 2026-11-30** (`tests/gps_stat.sh`: fix, 위성 17개 사용 / 44개 보임, 최고 신호 33 dB-Hz, 정확도 ~20 m, gpsLocationExternal 1 Hz, 첫 위치까지 158 초) / 화면 남음 |
| 7c | 자동 시작 (c3처럼) | 부팅 로고 → 시작 스피너 → 오프로드 홈 → 주행 화면 — **통과 2026-11-28** (폰에서 확인) | `android/autostart.sh install`, `launch_s20.sh`, `ui/bootanim/` |
| 8 | 주행 | — | — |

## SSH · APM · 와이파이
- **설정 메뉴** (2026-12-07, 블링커 설정 순서): 장치 / 네트워크 (와이파이·SSH·GC 웹 + 소프트웨어·개발자) / UI 설정 (주행 화면) / 조향 (차선 이탈 경고·차로 안 위치·조향 튜닝·차로변경) / 크루즈 / 롱컨 (알파 종방향·주행 성향·가감속) / 네비MAP (내비 앱·카메라 감속·커브 감속·S20 허드·순정 HUD) / NOO (NOO·자동 추월·블루투스 리모컨·ESP32 깜빡이) / S20. GC 웹 설정도 같은 순서. 토글 메뉴는 없음: 'openpilot 사용'·'미터법'은 시작할 때마다 켬 (`launch_s20.sh`, APM 목록에서도 뺌).
- **SSH**: 설정 → 네트워크 → 개발자 → "SSH 사용" 켜면 우분투 안에서 sshd 가 포트 **8022** 로 뜸 (`s20/ssh/`, autostart.sh `sshloop`).
  키로만 접속: 콤마 기본 키(`s20/ssh/comma_setup.pub`, EON·APM 과 같은 키) + 설정의 GitHub 아이디 키. 비밀번호 접속 없음
- **APM (APilotMan)**: EON 과 같은 경로를 만들어 둠 — `/data/openpilot` = 이 저장소, `/data/params` = 오파 설정,
  `/data/openpilot/selfdrive/apilot.json`·`apilot.py` (저장소 루트 `selfdrive/`). APM 에서 S20 IP, 포트 8022 로 접속
  (APM 이 S20 안에 있으면 127.0.0.1). SSH 셸의 `reboot` = 폰 재부팅, `s20restart` = 오파 다시 시작
- **와이파이**: 홈 사이드바에 네트워크 카드, 설정 → 네트워크 에서 켜기/끄기·찾기·연결(비밀번호)·IP·SSH 주소.
  폰 쪽 root 루프가 `cmd wifi …` 로 처리 (autostart.sh `netloop` → `share/net.json`, `cmdloop` wifi_* 명령)
  **빨리 붙기** (`wifi_fast_join`): 안드로이드는 끊겨 있으면 20·40·80·160 초 간격으로만 찾아서, 폰보다 늦게 켜지는 핫스팟
  (시동과 같이 켜지는 허드 폰)에 몇 분 늦게 붙을 수 있음 → 와이파이 켜짐·연결 안 됨·저장된 네트워크 있음이면 처음 3 분은
  5 초마다, 그 뒤엔 30 초마다 찾기 (연결 중엔 안 함, 스캔 제한 끔). 붙으면 `autostart.log` 에 `wifi: connected to ... N s without`
- **GC 웹** (`s20/web`, manager `s20gcweb`, 포트 **7000**): 같은 와이파이·핫스팟의 다른 폰(GC 웹 앱, 아래) 이나 PC 브라우저로
  `http://<S20 IP>:7000`, 아이디 `gc`. 비밀번호는 처음 켜질 때 만들어짐 → 설정 → 네트워크 → "GC 웹" 의 '비밀번호'
  (`share/gcweb_password`; 지우고 오파 다시 시작하면 새로 만듦). 메뉴:
  주행(전방 카메라 미리보기 — 보는 동안만, 상태) · 설정(S20 화면 설정 전부, 같은 이름·설명·범위 — `SettingsView.java` 를 읽어서
  만들고 `settings_bridge` 규칙으로 바꿈, JSON 백업·복원) · 도구(업데이트 적용 = autostart.sh update now, openpilot 다시 시작 ·
  재부팅 · 전체 재빌드 = `share/rootcmd`, 블루투스 리모컨 버튼 배정·학습) · 기록(주행 로그 rlog/qlog 받기·지우기·리플레이 —
  대시캠이 켜져 있었으면 같은 시각 영상과 함께, 대시캠·화면 녹화 재생·저장·지우기, M-CAN 기록) · 터미널(tmux `comma`).
  다시 시작·재부팅·리모컨 변경·업데이트 적용은 인게이지 해제 + 정차(또는 시동 끔)일 때만. 변경 요청은 페이지 자신의
  Origin + `X-GC-Action` 헤더가 있어야 받음 (다른 사이트가 대신 못 보냄). SD 카드의 대시캠 파일은 chroot 에서 안 보여서 목록에 없음
- **GC 웹 앱** (`s20/apps/gc_web`): 다른 폰에 깔아 쓰는 GC 웹 전용 앱 — 같은 와이파이·핫스팟의 S20 을 자동으로 찾고(7705),
  비밀번호를 기억(안드로이드 키스토어 암호화), 로그·영상 저장. GCpilot 릴리스 `gc-web` 의 `GC-Web-latest.apk`

## 차량 (실차 연결 전 메모)
- **제네시스 DH 2016** (현대, 일반 CAN, 레이더 있음). master 의 `HYUNDAI_GENESIS` ("Hyundai Genesis 2015-16", 플래그
  `LEGACY | CHECKSUM_6B`, 안전모드 hyundaiLegacy)
- 개조: **SCC(레이더)를 판다 버스 2 쪽으로 옮김** (g_blinker `SccConnectedBus2`), **판다 버스 1 = M-CAN** (g_blinker `BUS1_IS_MCAN`)
  **스마트 MDPS 장착** (MDPS 저속 제한을 하드웨어로 해제) → master 의 `minSteerSpeed` 60 km/h 만 낮추면 됨
- master 그대로면: SCC 크루즈 상태를 버스 0 에서 찾음(개조로 버스 2) → 인게이지 불가 가능성, 버스 1 을 레이더(0x500~)로 볼 수 있음,
  조향 60 km/h 이상만(`minSteerSpeed`), 오파 가감속 없음(LEGACY 는 알파도 불가)
- 판다 오면 할 일: ① CAN 수집으로 SCC 가 버스 2 에 있는지 확인 (코드는 준비됨: opendbc_s20.patch), 버스 1 레이더 해석 끔
  ② 저속 조향: `minSteerSpeed` 0 으로 바꿈 (opendbc 패치, 실차 확인 필요) ③ g_blinker 의 SCC 생성 방식으로 오파 가감속 이식

## 원칙
- master 코드 수정은 최소화하고 포팅 코드는 `s20/`에 모은다.
- master 코드를 고친 곳은 아래 목록에 기록한다 (업스트림 갱신 시 충돌 확인용).

### master 수정 목록
- `openpilot/common/hardware/pc/hardware.py`: `S20` 이면 `get_thermal_config` 가 폰 온도 센서(`s20/thermal.py`: cpu*, gpu*, ddr*
  thermal_zone)를 돌려줌. 없으면 오파가 온도를 0 으로 보고 과열 보호가 동작하지 않음
- `openpilot/system/manager/process_config.py`: 환경변수 `S20` 이 있으면 camerad 대신 `s20.camerad.s20camerad`,
  sensord 대신 `s20.sensord.s20sensord`, ui 대신 `s20.ui.s20uid`(안드로이드 앱용 데이터) 실행.
  S20 에서 끄는 것: soundd·micd(소리는 안드로이드), encoderd·stream_encoderd(하드웨어 인코더 없음),
  manage_athenad·uploader(comma connect 등록 안 함), webrtcd
- `openpilot/selfdrive/modeld/SConscript`: `S20` 이면 모델 컴파일 플래그 `DEV=QCOM:IR3 IMAGE=0 FLOAT16=1 NOLOCALS=1 ...`,
  주행 모델은 **IMAGE=1** (콤마 기기와 같은 텍스처 방식, `S20_IMAGE=0` 이면 IMAGE=0): 21.8 ms/회, IMAGE=0 은 56 ms (2026-11-29).
  IMAGE=1 에서 레지스터가 넘치던 커널 5개(행렬×벡터·그룹 합산, 공유메모리 256 B)는 그룹 없이 다시 컴파일 (`S20_NO_GROUP`),
  출력은 IMAGE=0 과 같음 (`tests/stage5_compare.sh`, 평균 차이 0.4~0.7 %, 상관 0.9999)
  주행 모델은 BEAM 으로 튜닝된 커널을 사용(`S20_BEAM`, 0이면 끔). 빌드 때는 탐색 안 함(`S20_BEAM_CACHE_ONLY=1`):
  튜닝된 커널만 BEAM 결과, 나머지는 기본 휴리스틱. 탐색은 `tests/stage5_beam.sh` (멈춰도 이어서 됨)
  - `tinygrad_a650.patch`: `S20_BEAM_CACHE_ONLY=1` 이면 BEAM 캐시에 있는 커널만 BEAM 적용 (`search.py`, `postrange.py`)
  - `realize.py`: a650 에서 GPU 타임스탬프(`CP_ALWAYS_ON_COUNTER`)가 0 으로 읽혀 모든 커널이 0 ms 로 재짐 → BEAM 이 사실상
    무작위로 골라 모델이 9.4 s/회가 됨 (2026-11-29). `S20_CPU_TIMER=1` 이면 제출~완료를 CPU 시계로 잼 (+고정 ~0.1 ms)
  - `search.py`: `S20_BEAM_GUARD` GPU 를 멈추게 한 후보 기록·건너뛰기, `S20_BEAM_VERIFY` 실제 크기로 BEAM vs 기본 비교,
    `S20_BEAM_N` 앞 N 개만 사용 (`tests/stage5_bisect.sh`) / `ops_qcom.py`: `S20_WAIT_MAX_S` GPU 응답 대기 절대 제한
- `openpilot/selfdrive/modeld/models/driving_supercombo.onnx`: 스냅샷(af90646, Cheddar) 이후 나온 콤마 최신 주행 모델
  **Crumbly Cheddar** (commaai/openpilot c162fdc, 2026-11-25)로 교체. 입출력·가중치 모양 동일, 그래프 노드 순서만 조금 다름
- `opendbc_repo` (서브모듈): `patches/opendbc_s20.patch`
  - 제네시스 DH `minSteerSpeed` 60 km/h → 0 (스마트 MDPS 장착)
  - 일반 CAN 현대: SCC12(0x421) 가 버스 2 에만 보이면 `CAMERA_SCC` (SCC 배선 개조) — 크루즈 상태·버튼을 버스 2 로
    - 차종 인식 때는 하네스 릴레이가 열려 버스 0·2 가 한 선이라 레이더가 양쪽에 다 보임 → 이것만으로는 항상 실패 (2026-12-05 실차).
      주행 중(릴레이 닫힘) card 가 SCC12 버스를 학습해 `S20SccBus2` 에 저장 → 다음 차종 인식에서 버스 0 의 레이더 프레임을 빼고 봄
      (`s20/controls/scc_bus.py`). 학습값이 인식 결과와 다르면 인게이지 중이 아닐 때 한 번 다시 시작 (OnroadCycleRequested)
  - 판다 안전코드 `hyundai_legacy_init`: `CAMERA_SCC` 파라미터를 따름 (원래 강제로 끔) → 개조된 구형차도 인게이지 가능.
    테스트 `TestHyundaiLegacySafetyCameraSCC` 추가 (원래 코드는 5 개 실패, 수정 후 통과). 판다 펌웨어는 빌드 후 자동으로 다시 씀
  - `S20_BUS1_MCAN=1` (launch_s20.sh 기본): 버스 1 을 레이더로 해석하지 않음 (M-CAN)
  - **오파 가감속**, 설정 → 롱컨 → "openpilot 종방향 제어 (알파)" 토글 (기본 꺼짐) 로 켬. 구형차 + SCC 개조일 때만:
    오파가 레이더의 SCC11/12/14 를 복사해 가속·모드만 바꿔 버스 0 으로 보냄 (레이더의 AEB·VSM 필드 유지), SCC13·FCA·레이더 옵션은
    레이더 것이 그대로 통과. **레이더가 AEB 를 요청하는 동안은 오파 SCC12 를 안 보내고 판다가 레이더 SCC12 를 통과시킴**
    (마스터 테슬라와 같은 방식: 판다가 버스 2 SCC12 의 AEB 비트를 보고 전달/차단). 판다 안전테스트
    `TestHyundaiLegacyLongitudinalSafetyCameraSCC` (AEB 통과 테스트 포함), 현대 안전테스트 462 개 통과, 컨테이너 모의 실행 확인
    (평소: SCC11/12/14 송신·가속 반영·레이더 필드 유지 / 레이더 AEB: SCC12 송신 안 함, stockAeb 표시). 실차 확인 전
  - **블링커 핸들 버튼 (MAD)**, 항상 켜짐 (설정 없음, g_blinker MadModeEnabled 1), DH + SCC 하네스. 가속 페달로 재개 항상 켜짐, 가속 페달로 해제 항상 꺼짐 (설정 없음):
    크루즈 동작은 g_blinker CruiseHelper 와 같고, 설정은 **설정 → 크루즈** (아래 **크루즈 판넬**, 기본값이면 아래 설명대로).
    크루즈 메인 = 조향만 (끄면 전부 해제, wrongCarMode) / SET·RES = 가감속도 (SET 현재 속도·최소 30, RES 현재·멈추기 전·마지막
    설정속도 중 큰 값, 멈추기 전 속도는 한 번만 씀), 짧게 ±1, 0.4초 누르면 마지막 설정속도에서 10 단위로 (멈춘 상태면 가감속도
    켬, 설정속도가 아직 없으면 현재 속도에서) / 취소 = 가감속만 끔 (자동 재개 해제) / 브레이크 = 가감속만 멈춤 (조향 유지) /
    가속 페달: 30 km/h 이상·핸들 20° 이내·깜빡이 끔·앞차가 max(5 m, 0.8초)보다 멀면 현재 속도로 재개,
    30 미만에서 밟으면 멈춤, 설정속도보다 빠르면 따라 올림, 0.6초 안 짧게 밟으면 설정속도 + 5 / 브레이크 → 가속 페달:
    브레이크 전 가감속 중이었고 15초 안에 페달을 떼면, 레이더 앞차가 max(5 m, 0.8초)~60 m 면 설정속도로 재개 (30 미만도) /
    조향이 꺼져도 자동 재개는 유지 / 갭 짧게 = g_blinker 차간 1→2→3→4→1 (PrevCruiseGap, 기본 4, 차간시간 1.1/1.2/1.4/1.6초,
    40→100 km/h 에서 1.2배까지, 감속 중엔 유지·줄일 땐 초당 0.3초씩, 계기판 막대 1~4, `s20/controls/cruise_gap.py`, card 가 관리해
    s20Mad.cruiseGap 으로 플래너·controlsd·화면에 보냄), 1초 누르면 = 주행 모드 연비→안전→일반→고속 (차간 안 바뀜, 아래
    **주행 모드**). 주행 성향도 갭 따라 바뀜: 1 공격적, 2·3 표준, 4 편안함 — 차간은 갭이 정하고 성향은 가감속 반응(저크)만 /
    후진 뒤 D 5 km/h 이상이면 조향 다시 켬. 인게이지 중 후진: g_blinker 처럼 소리 없이 "기어후진" 만 (master 의 빨간
    "TAKE CONTROL IMMEDIATELY" + 경고음 4초 대신, `events.py` S20_QUIET_REVERSE). 조향 인게이지 조건은 g_blinker 와 같음: 기어 D·안전벨트·문 닫힘·정차 중 브레이크
    해제 필요 없음 (master 의 wrongGear / seatbeltNotLatched / doorOpen / preEnableStandstill / brakeHold 를 MAD 에서 뺌), 후진·
    주차브레이크·ESC 끔·메인 끔·조향 고장은 그대로. 코드: `s20/controls/mad.py` (card 가 가감속 상태·설정속도, `s20Mad` 메시지로
    controlsd 의 longActive 를 막음, selfdrived 가 인게이지 규칙). 판다: `HyundaiSafetyFlags.S20_MAD` (1024) 이면
    controls_allowed = 조향 허용 (레이더 SCC11 MainMode 상승 / 메인 켜진 상태의 SET·RES), 종방향은 `s20_long_allowed` 도 필요
    (SET·RES 로 켜짐·조향 중 누르고 있어도 켜짐, 브레이크·취소로 꺼짐, SET·RES 뒤 취소 전이면 가속 페달로 다시 켜짐 — 페달을
    밟는 동안은 가속 없음), 메인 끄면 둘 다 끔. 안전테스트 `TestHyundaiLegacyMad*` + MISRA 통과.
    판다 펌웨어를 패치로 다시 빌드해 써야 함 (원래 펌웨어면 조향만 켤 때 controlsMismatch 로 바로 해제 = 안전하게 실패).
    g_blinker 와 다른 점: 신호 정지(trafficState)는 selfdrived 의 '신호 정지'·'신호 출발' (S20SignalStopGo, 알파),
    가속 페달 깊이 0.6 으로 재개 없음·짧게 밟기는 깊이와 무관 (master carState 에 페달 값 없음), SCC 원본(알파 꺼짐)에서
    버튼 스팸으로 설정속도 맞추기(SccSmoother)는 GC pilot 방식 (`scc_speed.py`), 조향이 다시 켜질 때 순정 SCC 가 켜져 있어도
    가감속은 저절로 다시 안 켜짐 (SET/RES·가속 페달로)
  - **크루즈 판넬** (설정 → 크루즈, 2026-12-06, g_blinker Cruise 판넬 25개를 이름·기본값·범위·순서 그대로, 바꾸면 1초 안에 반영,
    APM 의 '크루즈' 그룹도 같음): 최저 설정속도 (g_blinker 처럼 실제 최저 30) / 설정속도 출처 SpeedFromPCM (1: 순정 SCC 가
    켜질 때 그 설정속도) / 가속페달 재개 최저·취소 속도 / 가속페달 톡 (+5) / 크루즈 버튼 모드 0 기본 ±1, 1 RES 다음 10 단위·SET −10,
    2 SET 이 현재속도로, 3 RES 가 속도표 30·50·70·90·110 순환 (1단계 0 = 내비 제한속도) / 증감 단위 / 길게누름 0.40초 / 앞차 따라
    자동 증속 (제한속도 %, 앞차 60 m 안이 설정+5 보다 빠르면 초당 5 km/h, SET 누르면 멈춤) / 제한속도 변경 반영 (음수 즉시) /
    제한속도 오프셋 / 카메라 목표 비율 / 가속페달 재개 안전조건 / 가속페달로 설정속도 동기화 (속도+3, 순정 SCC 도) /
    가속페달 자동재개 0·1·2 / 재개 속도 0 현재·1 이전·2 앞차 빠르면 이전·3 직선(정지점 60 m 넘고 1초 넘게 밟으면) 이전 /
    브레이크 해제 자동재개 (기본 끔) + 최저속도 30 + 앞차거리 10 m. 내비 제한속도와 모델 정지점(xStop)은 plannerd 의
    `/dev/shm/s20navi_ctrl.json` 에서 card 가 읽음. **브레이크 해제 재개는 판다도 허용해야 해서** 켠 다음 시동부터: card 가
    시작할 때 `HyundaiSafetyFlags.S20_MAD_BRAKE_RESUME` (8192) 를 판다에 주고, 판다는 그때만 브레이크를 뗄 때 (SET/RES 뒤
    취소 전, 조향 중) 가감속을 다시 허용 (안전테스트 `test_brake_release_allows_longitudinal_only_with_flag`).
    코드 `s20/controls/mad.py`, 테스트 `s20/controls/test_mad_cruise.py`. 예전 `S20GasSetSpeed` 값은
    `SccSmootherSyncGasPressed` 로 한 번 옮김 (`params_extra.migrate`)
- `panda` (서브모듈): `patches/panda_s20.patch` — 레드판다 버스 0·1·2 를 g_blinker 처럼: 0 = C-CAN(차), 2 = SCC 개조(레이더),
  **1 = M-CAN 탭: 100 kbps 고정, 항상 듣기만** (ACK·송신·에러 프레임 없음, 안전 모드와 무관, 호스트가 속도를 못 바꿈).
  버스 1 핀은 g_blinker 메인 판다와 같이 **항상 OBD CAN 핀 (하네스 박스 8핀 8/7)** — 케이블 방향과 무관 (`CAN_MODE_OBD_CAN2` 고정, 레드·블랙 둘 다;
  전에는 하네스 26핀 CAN1 8/10 이었음).
  원래 펌웨어는 버스 1 이 500 kbps 이고 인게이지 준비 때 "살아나" 100 kbps M-CAN 에 에러 프레임을 낼 수 있음 → S20 펌웨어가
  올라가기 전에는 버스 1 을 연결하지 말 것. 빌드 확인: `scons board/obj/panda_h7.bin.signed` (opendbc 패치 포함, -Werror 통과).
  **블랙판다 (STM32F4)**: 콤마가 지운 F4 지원(commaai/panda #2227, #2259)을 되살려 지금 판다 코드에 맞춤 — `board/stm32f4/`,
  `boards/black.h`, bxCAN 드라이버 (S20 M-CAN 처리도 같게), 256K RAM 에 맞게 CAN 큐 (RX 896 개는 RAM2, TX 256 개), 스택은 예전 bootstub 이
  보는 0x2001FFFC 아래, H7 전용 자가진단·MPU·stop mode·DTS 는 F4 에선 없음. 파이썬: HW 타입 3 = F4, 예전 bootstub(0xc1 없음)도 블랙으로.
  빌드: `scons board/obj/panda.bin.signed board/obj/bootstub.panda.bin`. 공장 bootstub 은 콤마 서명 펌웨어만 받으므로 pandad 가 플래시 뒤에도
  bootstub 에 머물면 USB 로 DFU 에 넣어 우리 bootstub 부터 씀 (`flash_panda_usb`). 실차·실기 확인 전. `apply_patches.sh` 는 패치가 새로 만드는
  파일(--- /dev/null)을 지운 뒤 적용.
  pandad 가 서명이 다르면 자동으로 다시 씀: S20 에서는 USB 로 (`flash_panda_usb`: 판다 bootstub 으로 재부팅해 앱을 씀, DFU 로만 보이면 bootstub 부터; 콤마 장치의 내장 판다용 GPIO 복구는 외장 판다에 안 통해서 2026-12-05 고침). C++ pandad 도 USB 판다를 씀 (`openpilot/selfdrive/pandad/usb.cc`, libusb: 콤마 최신 코드는 내장 판다용 SPI 만 남겨서 외장 USB 판다를 못 찾았음, 2026-12-05 고침; 판다를 뽑으면 pandad 가 끝나고 pandad.py 가 다시 기다림). 연결될 때마다 판다 상태 한 줄 (`s20/pandad_hook.py`: 시동 선·CAN, 안전 모드,
하트비트 끊김, 리셋 종류, 전압, 가동 시간 → `/s20share/log/panda_connect.log` 최근 300 줄, 하트비트 끊김이면 PandaHeartbeatLost),
pandad 시작 후 첫 연결에서 **시동이 꺼져 있으면** 판다 리셋 (예전 콤마 pandad 처럼 깨끗한 상태로 시작; 시동 켜진 채면 릴레이가 바뀌어
차 경고음이 나서 안 함). `tests/panda_check.sh` 가 버스 1 속도(100)를 확인. M-CAN 은 저속 고장허용 CAN 이라
  g_blinker 처럼 변환기(CANBridge-LS)를 거쳐 연결. 판다 쪽 MISRA 검사는 여기서 못 돌림 (cppcheck 모듈 없음)
- **g_blinker 차로변경 · NOO · 블루투스 리모컨 · ESP32 깜빡이** (`s20/glb`, 설정 → 조향 (차로변경) / 설정 → NOO): g_blinker 의 DesireHelper, NOO
  (NavigationLaneChangeController), NavigationRouteData, lane_count, hud_remote, bt_remote, bcan_blinker 를 그대로 복사
  (import·파일 경로·master 의 enum 이름만 바꿈, `s20/glb/params.py` 가 g_blinker 의 Params 호출을 평문 파일로). g_blinker
  테스트 173 개 그대로 통과 (EON 0.8 의 lane/lateral planner 전용 12 개는 건너뜀).
  연결: modeld 는 차로변경 보조·NOO·리모컨 중 하나라도 켜지면 g_blinker DesireHelper, 아니면 콤마 기본
  (`s20/glb/modeld_hook.py`), NOO 상태는 `s20Noo` 메시지 (g_blinker 가 lateralPlan 에 싣던 값). card 가 리모컨의
  RES/SET/취소/갭을 핸들 버튼처럼 합침 — 단 오파 가감속을 처음 켜는 건 핸들 SET/RES 만 (판다가 차의 실제 버튼만 믿음),
  켜진 뒤 속도 조절·취소·갭은 리모컨도 됨. 프로세스 `s20btremote` (/dev/input 의 리모컨, 블루투스 켜기·페어링 화면은
  autostart.sh 의 `bt_on`/`bt_settings`), `s20bcanblinker` (ESP32: UDP 7290/7291, S20 허드 폰 핫스팟에 같이 연결).
  리모컨 학습: 설정 → NOO → 누름 방식 고르고 기능의 "학습" → 리모컨 버튼 (P단 정차 / 시동 끔). 허드 앱 패킷에
  remote/blinker 상태.
  **NOO 회전감속·경로 커브 감속** (`s20/glb/noo_speed.py`, g_blinker cruise_helper 그대로): NOO + NooMode 0·3, 브레이크 안 밟을 때
  speed_limits_kph(NooTurnSpeed 30, NooTurnEndTime 6 초, 감속 1.2) — 현재·다음 회전 / TurnVisionControl 이면 경로선 곡률
  커브 속도 (MapTurnSpeedFactor 90 %, 최저 30, AutoCurveSpeedDecelRate). 내비 감속 훅(longitudinal planner)에서 오파 가감속일 때만,
  감속 하한 -(감속+0.2). g_blinker 의 카메라 기반 커브 감속(vision)은 아직 없음.
  **경로 모양 조향** (`s20/glb/route_steer.py`, NooRouteSteer 0 끔 / 1 표시만 / 2 조향): master 는 lateral MPC 가 없어 controlsd 에서
  모델 곡률에 경로선 곡률을 섞음 (g_blinker 는 MPC 기준 경로에 섞음). 같은 함수·한계: NOO 회전 3~60 m 앞, 50 km/h 이하,
  20 km/h 이하 최대 60 %, 들어갈 때 0.5 초·나올 때 0.25 초, 곡률 0.06·횡가속 2 m/s² 상한, 핸들 터치·반대 조작·경로 이상이면
  즉시 0. 따라가는 곡률은 v×조향지연 앞 지점 (모델 action 과 같은 방식), controlsd 의 clip_curvature 를 그대로 거침.
  화면: 설정 → NOO → "경로 조향 비율". 테스트 `s20/glb/tests/test_noo_speed_steer.py` (실제 경로선 파일).
  NOO 회전조향은 모델에 turnLeft/turnRight desire 로 들어감 (master 모델의 반응은 실차 확인 필요). 테스트:
  `s20/glb/tests/test_s20_integration.py` (실제 모듈: 리모컨 좌 → 깜빡이 먼저 → 1초 뒤 차로변경, 브레이크 취소, ESP32 쪽 메시지)
  **자동 추월** (`s20/glb/auto_overtake.py`, 설정 → NOO → 자동 추월, 기본 끔, 차로변경 보조 필요): 내비 제한속도 80 km/h 이상
  도로에서 레이더 앞차(20~100 m, 30 km/h 이상)가 설정 속도보다 S20OvertakeSpeed km/h 이상 느린 채 1.5 초 → 왼쪽 차로변경
  요청. NOO 가상 깜빡이로 들어가서 도로경계·BSD·속도 관문과 ESP32 깜빡이를 그대로 탐. 시작: 핸들 밀기(기본) / 바로(깜빡이 3 초 뒤,
  '리모컨·NOO 차로변경 시작'이 핸들 밀기면 추월도 핸들 밀기). 왼쪽: 카메라 바깥 차로선 + 현재 2 차로 이상 + 도로경계 아님 + BSD.
  안 함: 경로의 회전·분기·톨게이트 2 km 앞, NOO·리모컨·운전자 깜빡이 중, 설정 속도·내비·레이더·카메라 중 하나라도 없음.
  취소: 움직이기 전 브레이크, 반대 토크·반대 깜빡이 (30 초 쉼), 앞차가 빨라지거나 1 초 넘게 사라짐, 10 초 안에 시작 못 함 (15 초 쉼).
  복귀(S20OvertakeReturn, 기본 켬): 앞차 대비 번 거리 ≥ 처음 거리 + 20 m + 1 초 주행거리, 오른쪽 차로선·경계·BSD 가 1 초 비면 오른쪽
  한 번 (90 초 안에 못 하면 그대로). modeld 가 radarState 를 받아 넘김, 상태는 `s20Noo.overtakeState/overtakeReason` (rlog).
  테스트 `s20/glb/tests/test_auto_overtake.py`, 통합 `test_s20_integration.py` (실제 설정·내비 파일·radarState)
- **업데이트 (콤마 업데이터 방식, 2026-12-05)**: 새 버전을 실행 중인 것 옆에 미리 다 받아 두고 (`git fetch` + 그 커밋의
  git lfs 파일 + 하위 저장소 커밋: `s20/stage_update.sh`, 실행 중인 파일은 그대로) **업데이트 적용을 눌렀을 때만** 적용 (네트워크 없이
  로컬 fast-forward → 하위 저장소 → 설치 → 재시작·빌드). 시동을 끈 뒤 저절로 적용하던 것은 없앰 (2026-12-06): 폰 전원이 실내등
  회로라 시동을 끄고 조금 뒤 끊겨, 적용·빌드 중에 끊긴 파일이 0 바이트로 깨졌음. 시동 켠 채 적용하면 판다가 안전 모드를 벗어나
  하네스 릴레이가 바뀌고 새 판다 펌웨어도 그때 써서, 차가 잠깐 경고음·계기판 경고를 냄.
  - 자동 확인 없음 (2026-12-06): 버튼을 누를 때만 확인. 예전의 백그라운드 확인(`updloop`)은 다시 시작할 때 멈춤
  - 설정·웹의 **업데이트 적용** 버튼 하나 (확인 창, `autostart.sh update now`): 확인 → 받기 → 바로 적용 ("업데이트 … 받는 중..."
    → "업데이트 … 적용 중" → "적용하고 다시 시작합니다", 새 것이 없으면 "업데이트 없음"). 시동이 켜져 있으면 차 경고음이 잠깐 날 수
    있음. SSH 에서 직접 `git pull` + `s20restart` 도 그대로 바로 적용
- **업데이트 후 빌드 + tmux** (`s20/tmux_launch.sh`, `s20/launch_s20.sh`): 업데이트 버튼은 git pull 만 하므로, launch_s20.sh 가
  커밋이 바뀌었으면 시작 전에 `S20=1 scons -j4` (로그 `/s20share/log/build.log`, 이미 빌드한 커밋은 건너뜀 `/root/.s20_built`).
  빌드 중 화면: "업데이트 적용 중 (빌드 50%)" (scons 의 progress 줄, tmux 에도 "build N%"). 실패하면 멈춰서 화면에 "openpilot 빌드 실패" + 에러 줄 (다음 업데이트/다시 시작까지).
  openpilot 은 chroot 의 tmux 세션 `comma` 에서 돌아서 (EON 처럼) **APM 의 tmux log** = `tmux capture-pane` 에 빌드·실행 출력이
  보임. SSH 로 직접 보기: `tmux a -t comma`. tmux 가 없으면 설치를 시도하고, 안 되면 예전처럼 tmux 없이 실행
  설정 → 장치 → **전체 재빌드**: 다음 시작 때 `scons -c` 후 처음부터 빌드 (`/root/.s20_clean_build`, autostart "rebuild")
  빌드 전 **손상 파일 복구** (`s20/repair_checkout.py`): 배터리 없는 폰이라 업데이트 중 전원이 끊기면 파일이 크기는 그대로
  0 바이트로 채워져 git 도 못 알아챔 (빌드 "source code string cannot contain null bytes", 2026-12-06). 빌드 안 된 커밋이면
  시작 때 본 저장소·하위 저장소의 텍스트 파일을 검사해 git 에서 다시 꺼냄 (바이너리·lfs 는 그대로, 하위 저장소면 S20 패치 다시 적용).
  0 으로 깨진 git 색인 ("index file corrupt", "bad signature 0x00000000") 도 HEAD 에서 다시 만듦
- **좌우 오프셋** (설정 → 조향 → 차로 안 위치, `LatOffsetCm` -15~15 cm, + 왼쪽, 기본 0): 드래곤파일럿 dp_lat_offset_cm 과 같은
  곡률 보정 2×오프셋/900 (30 m 앞에서 그 거리만큼) 을 modeld 의 모델 곡률에 더함 (`s20/controls/lat_offset.py`). 폰이 가운데가
  아니게 달려 차가 치우칠 때. 드래곤파일럿은 평활화·정차 유지 뒤에 더해 정차 중 쌓이는데, 여기선 그 전에 더함.
  2026-12-06 방향 수정: openpilot 곡률은 + 가 오른쪽이라 (controlsd 의 곡률 = -차량 모델 곡률) 전에는 + 가 오른쪽으로 갔음.
  이제 + 왼쪽, 저장돼 있던 값은 한 번 부호를 바꿔 (`params_extra.DEFAULT_CHANGES`) 차 위치는 업데이트 전과 같음
- **카메라 좌우 위치** (`openpilot/selfdrive/modeld/modeld.py` 의 모델 입력 변환): `get_warp_matrix` 대신
  `s20/controls/camera_offset.py warp_matrix` (camera.conf `camera_offset_cm`, 0 이면 콤마와 같음). 바뀌면 다음 프레임부터 반영
- **통합 테스트 (판다·차 없이, 실제 프로세스 코드)**: `s20/tests/test_mad_card.py` (card + DH 인터페이스 + opendbc 패치: 안전 플래그,
  레이더 SCC11 메인, SET/RES/취소, s20Mad, 버스 1 HUD 프레임), `test_mad_selfdrived.py` (selfdrived 인게이지 규칙),
  `test_mad_controlsd.py` (longActive 는 SET/RES 뒤에만). msgq 빌드가 있어야 돌고, 없으면 건너뜀. PC 에서:
  `pip install comma-deps-capnproto comma-deps-acados comma-deps-ffmpeg comma-deps-zstd comma-deps-json11 comma-deps-eigen
  comma-deps-ncurses comma-deps-libusb comma-deps-bootstrap-icons comma-deps-imgui comma-deps-raylib nanobind sympy Cython scons`,
  `git submodule update --init rednose_repo teleoprtc_repo`, `bash s20/apply_patches.sh`,
  `scons -j16 msgq_repo/ openpilot/common/ openpilot/cereal/ openpilot/selfdrive/controls/ openpilot/selfdrive/locationd/ openpilot/selfdrive/pandad/`,
  `PYTHONPATH=.:opendbc_repo:msgq_repo:rednose_repo:tinygrad_repo pytest s20` (144 개 + 콤마 selfdrived/controls 테스트 통과)
- **순정 HUD 회전 안내 (M-CAN)**, 설정 → 네비MAP → 순정 HUD (M-CAN) → "순정 HUD 사용 (M-CAN)" (기본 꺼짐, g_blinker McanHudTbt): `s20/hud/mcan_hud.py` =
  g_blinker mcan_hud.py 그대로 (AVN 로그로 맞춘 0x115 회전·거리·교차로 모양, 0x123 거리 막대, 0x1E5 과속카메라 원, 0x4A9 방면 글자
  ISO-TP, 톨게이트·지하차도·회전교차로·유턴·고속도로 출구·도착, 시계·도착시각·신호시간·앞차출발·카메라 거리 글자). 내비 상태는
  `s20/hud/navi_route.py` (g_blinker NavigationRouteData, s20navid 가이드 파일). card 가 100 Hz 로 버스 1 에 보냄. g_blinker 테스트
  36 개 그대로 통과 + 가이드 파일→프레임 테스트. 판다: `HyundaiSafetyFlags.S20_MCAN_TX` (2048) 이면 버스 1 이 살아나고
  (아니면 듣기만), 안전코드가 버스 1 에 0x115/0x123/0x1E5/0x4A9 만 허용, 펌웨어가 우리 0x115/0x123/0x1E5 를 기억했다가 AVN 의 같은
  ID 프레임 직후마다 다시 보냄 (0.3 초 이내 것만, AVN 깜빡임 방지 — g_blinker 와 같음). 안전테스트 `TestHyundaiLegacyMcanHud`.
  **변환기(CANBridge-LS 등) 없이 켜지 말 것** (저속 내결함 M-CAN 에 고속 신호가 나감)
  게이트웨이(ESP32-C6, `s20/tools/dh_mcan_gateway` 펌웨어·배선·첫 시험 순서) 사용 중: 판다 버스 1 은 EON 메인 판다 버스 1 자리 그대로 = 게이트웨이의
  HUD 쪽. 게이트웨이가 HUD 쪽에서 우리 0x115 를 0.3 초 안에 보면 AVN 의 0x115/0x123/0x1E5/0x4A9 를 막음 (우리는 20 Hz 로 보냄).
  그때는 판다의 다시 보내기(echo)가 할 일이 없고, 스위치를 "차량"(직결)로 돌려도 echo 가 깜빡임을 줄임. 확인: 게이트웨이 상태
  화면의 "나가는 중 (순정 안내 막음)" / "막은 순정 안내" 숫자
  **여분 블랙판다 게이트웨이** (ESP32 대신, 같은 규칙): `panda/board/drivers/s20_mcan_gateway.h` (S20 판다 패치, `MCAN_GATEWAY=1`
  빌드 `board/obj/panda_mcan_gw.bin.signed`). 양쪽 다 그대로 전달하되 차→HUD 는 우리 0x115/0x123/0x1E5 가 HUD 쪽에서 0.3 초 안에
  보이면 AVN 의 같은 ID 를 막음 (0x4A9 글자는 0x115 를 따름), HUD→차 는 우리 안내 프레임을 안 보냄. 호스트 송신 없음(SILENT 고정),
  모든 버스 100 kbps·ACK, 절전 안 함. 배선 (게이트웨이 판다의 하네스 박스 26핀): 차 쪽 4 H / 6 L (CAN0), HUD 쪽 8 H / 10 L
  (또는 18/20, CAN1 — 게이트웨이 빌드는 버스 1 을 케이블 방향과 무관하게 하네스 CAN1 에 둠), 전원 12 번 12 V, 1 번 GND, 각 쪽에
  저속↔고속 변환기. OBD-C 방향에 따라 버스가 바뀌어도 NM 프레임으로 양쪽을 찾음 (차 0x440-0x44F, HUD 0x454; 찾기 전엔 차 0 / HUD 1).
  플래시: 메인 판다를 뽑고 openpilot 을 멈춘 뒤 여분 판다만 꽂고 `bash s20/tools/flash_mcan_gw.sh` (공장 bootstub 이면 DFU 로
  우리 bootstub 부터; `--diag` 는 1초마다 모든 버스에 0x7F0 버스별 수신 수 / 0x7F1 CAN 에러 상태 → M-CAN 기록에 보임).
  게이트웨이 판다를 S20 에 꽂은 채 openpilot 을 켜면 pandad 가 일반 펌웨어로 다시 씀. 규칙 테스트 `s20/tools/test_mcan_gateway.py`.
  실차 확인 전 (g_blinker 에서 쓰던 규칙 그대로).
  M-CAN 에서 아무도 ACK 를 안 해도(스위치가 차량 쪽, 변환기 전원 없음) 버스 1 송신 큐가 차서 호스트 쓰기를 멈추지 않음
  (`can_tx_check_min_slots_free` 에서 버스 1 제외, g_blinker 와 같음) → LKAS11·SCC 는 계속 나가고 버스 1 프레임만 버려짐.
- **M-CAN 기록** (설정 → 네비MAP → 순정 HUD (M-CAN) → "M-CAN 기록" `S20McanLog`, 기본 꺼짐): `s20mcanlog` (`s20/tools/mcan_logger.py`) 가
  주행 중 판다 버스 1 프레임을 `/root/mcan_logs/mcan_YYYYMMDD_HHMMSS.log` 에 candump 형식으로 저장 (우리가 보낸 것 can129,
  안전코드가 막은 것 can193 포함). 50MB 마다 새 파일, 합계 300MB 넘으면 오래된 것부터 지움. SSH 로 직접:
  `python3 -m s20.tools.mcan_logger` (Enter = 표시 남김). 두 설정 비교: `python3 -m s20.tools.mcan_compare record gw` /
  `record stock` / `diff gw stock`. 가져오기는 SFTP(8022) `/root/mcan_logs`.
- `tinygrad_repo` (서브모듈): `patches/tinygrad_a650.patch` — `s20/apply_patches.sh` 로 적용
  - `compiler_mesa.py`: IR3 컴파일러 a630 전용 제한에 a650 추가 (Mesa 장치 정보는 gpu_id 650 으로 조회)
  - `ops_qcom.py`: 개인 메모리(스택) 크기를 SP당 fiber 수(a630 2048, a650 4096)에 맞춤
  - `ops_qcom.py`: MERGEDREGS·PERWAVEMEMLAYOUT·wave 크기(THREAD128)를 컴파일 결과대로, a650 레지스터 64 vec4,
    셰이더 미리 올리기 127 단위, 스택 오프셋 2 KiB 단위 (S20_* 환경변수로 실험 가능)
  - `codegen/__init__.py`, `opt/heuristic.py`: a650 IR3 셰이더가 레지스터를 개인 메모리로 넘치면(spill)
    upcast 한도를 16→8→4→2→1, 마지막엔 NOOPT 로 다시 컴파일. 개인 메모리 쓰는 커널에서 a650 이 멈추기 때문
    (2026-11-28: 주행 모델 16번째 커널 r_16_32_3_3_25_8, pvt 1 KiB 에서 GPU hang, 레지스터 설정 8조합 모두 실패)

## 업스트림 갱신
이 브랜치는 콤마 master 스냅샷(이력 압축) 위에 있다. 갱신할 때:
1. 새 master를 받아 스냅샷 커밋을 새로 만든다.
2. `s20/` 커밋들을 그 위로 옮기고, 위 "master 수정 목록"의 파일만 충돌을 확인한다.

### 화면 밝기 (설정 → 장치 → 화면 밝기)
안드로이드 폰 전체 밝기: 자동 밝기 켜기/끄기, 수동 10~100 % (10 % 단위, 누르면 자동 꺼짐). 권한은 `autostart.sh` 가 `appops set ai.s20.ui WRITE_SETTINGS allow`.

### 안드로이드 화면 가로 고정
화면 앱이 뜬 뒤 `autostart.sh landscape_lock` 이 화면 앱의 가로 방향(없으면 `/data/s20pilot/rotation`, 기본 1 = 폰 위쪽이 왼쪽)으로 회전을 잠그고 `cmd window fixed-to-user-rotation enabled` → 런처·설정 등 안드로이드 화면도 가로. '안드로이드 화면' 열 때도 다시 적용.
런처(LineageOS Launcher3)는 '홈 화면 회전 허용'이 꺼져 있으면 폰의 기본 방향(세로)을 요구해서 (NOSENSOR, 회전 잠금이 적용
안 됨) 혼자 세로로 뜸 → `s20/android/launcher_rotation.sh` 가 부팅 때 (화면 앱 띄우기 전) 그 설정(`pref_allowRotation`,
`/data/user/0/com.android.launcher3/shared_prefs/com.android.launcher3.prefs.xml`)을 한 번 켜고 런처 프로세스를 끝냄 (안드로이드가
다시 띄우면서 읽음). 이미 켜져 있으면 아무것도 안 함. '안드로이드 화면' 열 때 아직 꺼져 있었으면 켜고 런처를 다시 엶. tests
`s20/android/tests/test_launcher_rotation.py`.

### 언락 경고 건너뛰기 (항상 켜짐, 설정 없음)
부팅마다 `autostart.sh` 가 켬 (misc 앞이 전부 0 일 때만 씀, 다른 명령이 있으면 그대로 둠 → 리커버리로 덮여도 다음 부팅에 다시 켜짐).
삼성 스냅드래곤 부트로더는 `misc` 파티션 맨 앞이 `qmmi` 이면 공장 테스트(QMMI) 모드로 부팅하며 잠금 해제 경고를
건너뜀. `autostart.sh` 는 앞 32바이트가 전부 0 ↔ `qmmi`+0 일 때만 바꾸고,
첫 사용 때 `misc` 앞 1 MB 를 `/data/s20pilot/backup/misc.orig.img` 에 보관. 안드로이드는 `ro.bootmode=qmmi` 로 켜짐.
안드로이드가 안 켜지면: 리커버리 → adb shell → `dd if=/dev/zero of=/dev/block/by-name/misc bs=8 count=1`.
2026-11-29 S20 FE (SM-G781N) 확인: 켜고 재부팅 → 잠금 해제 경고 없이 부팅, `ro.bootmode=qmmi`, SSH·홈 화면 정상. 리커버리로 재부팅하면 misc 가 덮여 꺼질 수 있음 (다시 켜면 됨). 경고 화면 대신 잠깐 검은 화면, 로고 화면에 노란 `Set Warranty Bit : Vbmeta/Kernel/Dtbo` (공장 모드 표시, 보증 비트는 잠금 해제 때 이미 설정됨). 홈 화면·충전·데모 모델(OK) 정상.

### 부팅 시간 (`s20boottime`, 2026-11-29)
커널 시작 후: `mount_all --late` 12.3 s (/data fsck 68 ms + mount 40 ms, 나머지는 암호화 키 준비 — 펌웨어 영역),
부팅 애니메이션 19.6 s, 안드로이드 부팅 완료 ~28 s. openpilot 을 안드로이드 부팅 완료 전에 시작하도록 바꾼 뒤
openpilot 준비 36.0 s → **22.8 s**, 화면 앱 33.6 s → 29.3 s. 2026-12-01: openpilot 을 Magisk post-fs-data 단계
(`/data/adb/post-fs-data.d/s20pilot.sh`, /data 가 붙은 직후, 백그라운드)에서 시작 — service.d 는 그대로 두고 이미 돌면 넘어감.
`s20boottime` 의 `early_start` 표시로 확인. 첫 측정: autostart 18.0 s (/data 는 17.2 s 에야 준비: 암호화 키, 펌웨어 영역), openpilot
시작 21.3 s, 준비 24.4 s, 화면 앱 30.0 s. 그 3.2 s 중 submodule·패치 확인(git)은 커밋이 바뀐 뒤에만 하도록 줄임 (`/root/.s20_prepared`).

### 부팅 화면 (GENESIS, g_blinker 부팅 로고)
충전기로 켜면 (2026-11-30 측정) 부트로더의 충전 링 ~27 초 (부트로더 ~7 초 + 커널 뒤에도 남아 있는 링 ~20 초: `/data` 암호화 키 준비 4.9→17.2 초) → 부팅 애니메이션 (19.8 초~) → 시작 화면. `ro.bootmode=qmmi` (안드로이드 충전 모드 아님): 링은 부트로더 그림 (`param` 에 없음, `up_param` 없음 → 못 바꿈).
- **초기 화면 `s20spin`** (`bootspin/`, 충전 링 구간에만): 커널 직후부터 `/data` 가 붙을 때까지 GENESIS 로고 + 도는 스피너 + "openpilot booting" 을 화면에 직접 (DRM dumb buffer) 그림, 가로 거치에 맞게 돌려서. 첫 그림을 올리고 **바로 DRM master 를 놓고** (그 뒤는 버퍼 메모리에만 그림), 백라이트를 켬 (70 %). `/data` (init 의 `/proc/1/mounts`) 또는 post-fs-data 서비스 / 화면 HAL 이 보이면 멈춤, 부팅 애니메이션이 뜨면 종료, 최대 60 초, 충전 모드면 안 함. 로그 `/dev/s20spin.log`. Magisk 부트 이미지 `overlay.d`: SSH `s20bootspin install` (boot 백업 `/data/s20pilot/backup/boot.before_s20spin.img` 처음 한 번, 쓰고 다시 읽어 비교) / `remove` / `status`. 2026-11-30 첫 시도: 링이 검게 바뀌고 그림 안 보임 (백라이트), 화면 HAL (18.99 s) 뒤까지 master 를 쥐어 부팅 뒤에도 검은 화면 → `remove` 로 복구 (mksh 에서 명령 목록 버그 수정 후). 고친 판 미검증.
- **부팅 애니메이션 / 시작 화면 (2026-12-02~)**: GC pilot 로고 (초록 GC + 도로 곡선 + PILOT, 빛이 2초마다 천천히 밝아졌다 어두워짐).
  삼성 로고 뒤 부팅 애니메이션 (`ui/bootanim/gcpilot.svg` → `node ui/bootanim/make_bootanim.js` → `bootanimation.zip`, 가로 거치에
  맞게 프레임을 시계 방향 90° 돌림, Magisk 모듈 `s20bootanim`) → 화면 앱 시작 화면 (`ui/app/logo/gcpilot.png`, "openpilot 시작 중"
  글자 없음, 빌드·문제 안내만). 부팅 애니메이션만 바꾸는 다른 모듈 (`lineage_short_boot`) 은 한 번 끔 (Magisk 앱에서 다시 켤 수 있음),
  다른 일도 하는 모듈은 경고만 (`autostart.log`).

### 두 카메라 동시 (콤마 방식, 기본)
주 카메라(0) = 주행 영상, 초광각(2) = 광각 영상을 **동시에** 씀. 이 폰의 카메라 서비스는 원래 거절함: 카메라마다 비용 100 / 한도
100, 그리고 삼성 HAL 이 0·2 를 "동시 사용 불가" 로 신고 (`s20camdiag` 로그 `rejected (existing client(s) with higher priority)`).
Android 16 은 카메라 서비스가 `/system/bin/cameraserver` 안에 들어 있어서, 그 사본의 4바이트 두 곳을 고쳐 덮어씀
(`android/campatch.sh`, bind mount, 재부팅하면 원래대로 → 카메라 브리지가 시작할 때마다 다시 켬):
`CameraClientManager()` 의 한도 `mov w8,#100` → `#300` (파일 0xc1fac), `ClientDescriptor::isConflicting()` 의 HAL 목록 검사 건너뜀
(0xf8ae8). 이 빌드(LineageOS 23 r8q 20261114, sha256 bd9871b0…) 와 바이트를 먼저 확인하고, 다르면 아무것도 안 바꾸고
**초광각 하나 모드로 자동 전환**. 2026-11-30 확인: 패치 후 0+2 동시 30 fps, 20 fps 고정에서 640×480 / 1920×824 /
4032×3024+4000×3000 모두 둘 다 20.0 fps. 브리지는 두 카메라의 모든 프레임을 쓰고(`pick=0`), `s20camerad` 가 주행 프레임을 20 Hz 로
고르며 각 주행 프레임에 시간이 가장 가까운 광각 프레임을 짝지어 보냄 (30 fps 에서 최대 ~17 ms 차이; 로그에 평균 차이).
2026-11-30 데모 측정 (`tests/model_stat.sh`): 주행·광각 20.0 Hz, 모델 19.9 Hz, 35.4 ms 평균 / 45.2 ms 최대, 프레임 손실 0.5 % 최대 → **통과**; 주행·광각 프레임 평균 3.9 ms 차이, 짝 못 찾은 프레임 0 (`/s20share/s20camerad.txt`).
**2026-12-01 콤마처럼 50 ms 마다 주행 1장 + 광각 1장만 복사** (`pick=pair`): 브리지가 주행 프레임을 20 Hz 격자로 고르고
(`Picker`, 격자 가장자리를 1/4 프레임으로 바꿔 30 fps 에서 판정이 흔들리지 않게), 광각은 고른 주행 프레임에 시간이 가장 가까운 것만
씀 (`PairPicker`; 아직 안 온 주행 프레임은 격자로 예측). PC 시뮬레이션 (`android/test_java.sh`): 어느 시간차·도착 순서에서도 광각
약 20 Hz, 20 ms 안에 짝 없는 주행 프레임 2 % 이하. 프레임 복사는 행 단위 메모리 복사 (`RingWriter.copyFast`; NV21 이면 8바이트씩
V,U 뒤집기, 결과는 예전 픽셀 복사와 바이트까지 같음), `s20camerad` 는 링에서 VisionIPC 로 한 번만 복사 (`Ring.frame`).
주행 중 카메라 HAL 의 성능 고정(sched_boost, 클러스터 최저 클럭)은 2초마다 풂 (`perf.sh unboost`), s20uid 는 화면 데이터를 20 Hz 로만
만듦. 같은 날 앞 단계(주행만 20 Hz + 고정 풀기) 측정: CPU 78 → 72 °C, GPU 72 → 68 °C, 큰 코어 평균 2309 → 1619 MHz,
모델 25.3 ms / 27.9 ms, 손실 0 %. 확인: `tests/cpu_stat.sh` (프로세스별 CPU, 코어별 부하·클럭, 부스트), `tests/model_stat.sh` (온도·클럭 포함),
s20cam.log 의 `copy N ms (nv12|nv21|loop)`.
같은 날 폰: `pick=pair` + 각 카메라 자기 스레드 + 바이트 단위 V,U 뒤집기 → 주행·광각·모델 20.0 Hz, 모델 25.7 / 30.7 ms, 손실 0 %,
CPU 70 °C / GPU 62 °C; 광각 신호를 주행 프레임 시각으로 보냄 (modeld 는 다음 주행 프레임이 마지막 광각보다 25 ms 늦어야 받아서,
광각이 늦게 찍힌 짝에선 모델이 10 Hz 로 떨어졌음). 복사 한 장 12~13 ms 중 Y 6.6 ms. 프레임 링을 RAM (`/dev/s20ring`, 링크) 으로
옮기는 시도는 폰에서 카메라가 안 켜져서 되돌림 (링은 /data 파일 그대로).
화면 앱은 새 카메라 프레임이 올 때만 그림 (20 Hz, 60 Hz 화면 요청; 화면 앱 24 → 21 %, surfaceflinger 14 → 9 %). GPU 를 모델
사이에 쉬게 하는 시도(`S20_GPU_REST=1`)는 GPU 70 °C, 모델 26.8 ms, 손실 1.2 % 라 기본은 예전처럼 항상 켬. 데모 10분 CPU 80 → 74 °C.
삼성 카메라 HAL 의 얼굴 인식(매 프레임, FD 엔진·하드웨어)을 끔: `persist.vendor.camera.fdcontrol=0` (autostart start, HAL 이 시작할 때
읽으므로 처음 한 번은 다음 재부팅부터).
**카메라 드라이버 직접 통신 (기본, `s20cammode hal|dual`)**: 이 리니지 빌드의 카메라 드라이버는 AIDL
(`android.hardware.camera.provider.ICameraProvider/internal/0`). `s20cam halauto` (`android/src/s20cam/HalAuto.java`, `hal/`)
가 카메라 서비스 없이 드라이버에 직접 두 카메라를 열고, 50 ms 마다 두 카메라에 함께 촬영 요청 → 드라이버가 모델이 쓰는
20 Hz 프레임만 만듦. gralloc 버퍼(dma-buf)를 소켓으로 chroot 에 넘기고 s20camerad 가 그대로 열어(복사 없음) 화각 맞춤 자르기
+ NV21→NV12 를 VisionIPC 로 한 번 복사 (AOSP AIDL 정의, camera_metadata 는 AOSP
검증 코드로 확인). 2026-12-01 폰 (데모): 모델 25.1 ms / 손실 0 %, 일반·광각 0.5 ms 차이 (짝 못 찾음 0), 전체 CPU 사용 245 →
176 % (카메라 드라이버 74 → 49 %, 브리지 58 → 4 %, cameraserver 13 → 0 %), CPU 72 °C (충전 중). 시험: `s20halprobe main|wide`.
SSH: `s20campatch on|off|status`, `s20camdiag`. 예전 단일 카메라 모드는 `echo main-only|uw-only > /data/s20pilot/camera.mode`.

**네이티브 카메라 브리지 (2026-12-06, 기본)**: `android/cam/s20halcam` (C++, 안드로이드 NDK) 이 위의 `s20cam halauto` 와 똑같은
일을 Java 런타임 없이 함 (메모리·발열 적음, 바로 시작, GC 멈춤 없음). 드라이버 AIDL 은 Java 와 같은 정의·버전에서 NDK 용으로 생성,
gralloc 버퍼는 AHardwareBuffer, 소켓·프레임 메시지·화각 계산(`plan.h`)·밤 노출(`nightae.h`)·camera_metadata(`metadata.h`)는
Java 와 같은 값 (`tests/test_s20halcam.py` 가 PC 에서 C++ 와 Java 에 같은 입력을 무작위로 넣어 숫자 하나하나 비교). 카메라 값은
드라이버의 정적 메타데이터에서 읽음 (Java 는 카메라 서비스의 CameraCharacteristics): 로그의 `plan camera 0: ...` 줄이 예전 Java
로그와 같아야 함. 1 분 안에 두 번 연달아 끝나면 (이 폰 라이브러리에 없는 호출, 15 초간 프레임 없음, 오류) 그 부팅 동안 Java 로
(`run/halcam_failed`). `share/cam_bridge` 에 `java` 라고 쓰면 처음부터 Java. 로그 `s20cam.log`: `camera bridge: native|java`,
`[s20halcam] ...`. 빌드: `NDK=.../android-ndk-r27c AIDL=.../build-tools/aidl bash s20/android/cam/build.sh`
(테스트가 소스와 바이너리가 맞는지 확인).

**영상을 콤마 3 에 가깝게 (2026-12-05)**: 모델은 콤마 3 의 영상으로 배웠으므로 S20 영상을 그쪽에 맞춤. 설정은 모두
`/s20share/camera.conf` (안드로이드 `/data/s20pilot/share/camera.conf`, `키=값` 한 줄씩, 없으면 기본값; 카메라·openpilot 다시 시작 때 읽음,
`camera_offset_cm` 은 주행 중 2 초마다):
- 샤프닝 끔 (ISP edge mode OFF): 콤마 영상은 샤프닝이 없음, S20 은 차선 가장자리에 테두리가 생김
- 노출: 기본은 아래 **콤마식 노출** (`ae=comma`). `ae=night` 이면 예전 방식 (`hal/NightAe.java`): 노출시간 × ISO 로 밤 정도 0~1
  (노출 보정은 빼고 계산), 밤이면 노출 -1 EV, ISP 노이즈 제거 끔, 2 초에 한 번만 바뀜. 어느 쪽이든 프레임 메시지에 노출·ISO·밤 정도를
  실어 보내고 카메라 상태 메시지의 integLines(노출 us)·gain(ISO/100)·exposureValPercent(밤 0~100) 에 기록. `isp=0` 이면 둘 다 끔.
  샤프닝은 `edge=0..3` (기본 0 끔)
- 밝기·색 (`camerad/s20image.py`): s20camerad 가 어차피 하는 복사 안에서 표 두 개로 — 밝기 곡선 `ygamma_day=1.2` `ygamma_night=1.1`
  (1 보다 크면 중간 밝기를 어둡게, 검정·흰색은 그대로), 색을 회색 쪽으로 `chroma_day=0.8` `chroma_night=0.7` (콤마 영상은 색이 옅음).
  밤 정도로 사이 값. 한 표가 두 바이트씩 처리하고 색 표가 NV21→NV12 도 같이 함 (PC 측정 프레임당 +2 ms). `image=0` 이면 끔
- 광각 (`HalAuto.java`): openpilot 설정의 567 px·가운데가 아니라 **실제 콤마 3 광각처럼** 608 px, 광학 중심 (974, 599) 으로 만듦
  (모델은 콤마 광각 영상을 있는 그대로 배움: 일반 카메라 대비 측정하면 중앙 23° 안에서 608 px, 중심이 +10 / -5 px). `widef`, `widec`
- 일반 카메라 초점거리 보정 `roadfx` (기본 1): 드라이버가 알려주는 렌즈값과 실제 화각이 다를 때. 보정 후 주행해서
  `s20/tests/params_stat.sh` 의 yaw 비가 1.0 에서 8 % 넘게 벗어나면 넣을 값을 알려줌
- 카메라 좌우 위치 `camera_offset_cm` (+ 왼쪽, 기본 0, ±30): 차 가운데 선에서 카메라(폰 카메라 렌즈)까지. modeld 가 모델 입력을
  카메라가 가운데 있는 것처럼 바꿔 그림 (`s20/controls/camera_offset.py`: 노면에 대한 평면 변환, 먼 곳은 그대로, 가까운 노면은 그만큼
  옮김; 일반·광각 둘 다). `LatOffsetCm` (곡률 보정) 과 같은 문제라 둘 중 하나만
- 노출 결과 확인: `/s20share/s20camerad.txt` 의 `road exposure ... ISO ... night ...`, s20cam.log 의 `hal: camera N: shutter
  priority ...` (`ae=night` 이면 `hal: camera N: night ...`), 두 카메라 렌즈 위치(`lens pose`)도 로그에 남김 (두 카메라 각도 차 확인용)

**콤마식 노출 (2026-12-06, 기본 `ae=comma`)**: 드라이버 자동노출에 맡기던 노출시간을 **콤마 3 카메라가 이 장면에서 쓸 노출시간**으로
정해 줌 (`cam/commaae.h` = `hal/CommaAe.java`, 네이티브·Java 브리지 같은 계산, 테스트가 숫자 비교). 카메라 결과의 노출시간 × ISO
(장면 밝기) 로 콤마 3 센서 (AR0231: 18.75 us 줄 2~2133 개, 어두우면 DC 게인 켬, 목표 밝기) 의 노출을 계산해 퀄컴 드라이버의 노출시간
우선 (벤더 태그 `org.codeaurora.qcamera3.iso_exp_priority`) 으로 보내면 드라이버는 ISO 만 고름. 낮엔 짧게 (1 ms, 덜 번짐),
밤엔 길게 (형광등·LED 깜빡임 120 Hz 의 정수배 8.3 ms 단위, 최대 33 ms). 드라이버가 최저 ISO 에 붙으면 줄이고 ISO 가 바닥나면 늘림,
20 % 넘게 달라질 때만, 10 요청(0.5 초)에 한 번만 바꿈. 노출 보정도 장면에서: 밤 정도 0~1 에 따라 최대 -15 단계 (콤마처럼 밤 영상이
어두움). ISP 노이즈 제거 기본 끔. 벤더 태그가 없는 드라이버면 노출시간은 드라이버가 정하고 보정만 함 (로그에 남김).
camera.conf 키: `shutter_priority=0|1` (기본 1), `min_exposure_us` (기본 1000), `max_exposure_us` (기본 40000), `flicker_hz`
(기본 120, 50 Hz 지역은 100, 0 이면 맞추지 않음), `ae_compensation=-24..24` (고정 보정, 없으면 장면에서), `noise_reduction=0..4`
(기본 0 끔), `ae=night` (예전 방식). 로그 `s20cam.log`: `vendor tags, exposure time priority tags ...`, `comma-like exposure:
shutter priority on ...`, `shutter priority N us (was ..., at ... ISO ...)`

### IMU (센서 데이터 오류 대책)
가속도·자이로는 안드로이드 쪽 `s20cam imu` (Java, `Sensors.java`) → `/s20share/imu.ring` → `s20sensord`. 안드로이드 센서 서비스가
앱 uid 를 쉬는 중으로 보면 센서를 늦추거나 멈춤 (본 것: 셸 uid 에서 가속도 5 Hz / 자이로 0 Hz → '센서 데이터 오류').
- 브리지가 다시 시작하면 링을 처음부터 따라감 (`ImuRing.read_new`)
- `autostart.sh imuloop` 감시: 2 초마다 기록 수 확인, 느리면 셸 uid 활성 표시 → 그래도 느리면 재시작
- 2026-12-05: **브리지를 root 로 먼저 실행** (앱 uid 가 아님). root 로 첫 2 초에 데이터가 거의 없으면 그 부팅 동안은 예전처럼
  셸 uid (`/dev/s20imu_user`). 로그 `s20cam.log` 의 `imu: bridge started (native|root|shell)`
- `s20sensord` 는 콤마 sensord 처럼 2번 코어 실시간 우선순위 10 (큰 코어가 바쁠 때 센서 시각이 밀리지 않게)
- 2026-12-06: **네이티브 IMU 프로그램을 먼저** (`android/imu/s20imu.c` → `android/imu/s20imu`, 안드로이드 NDK, root):
  Java 런타임 없이 센서 서비스에서 바로 같은 링에 씀 (GC 멈춤 없음, 읽는 스레드 실시간 우선순위 FIFO 2, 배치 없음).
  안 켜지거나 첫 2 초에 데이터가 거의 없으면 그 부팅 동안 Java(root) → Java(셸) 순서로 넘어감 (`/dev/s20imu_user`).
  `share/imu_bridge` 에 `java` 라고 쓰면 네이티브를 건너뜀. 로그 `s20cam.log`: `[s20imu] imu: accel 100 Hz, gyro 100 Hz,
  oldest reading N ms when it got here, K over 50 ms` (10 초마다, 센서 서비스에서 받을 때 이미 얼마나 늦었는지).
  빌드: `NDK=.../android-ndk-r27c bash s20/android/imu/build.sh` (테스트가 소스와 바이너리가 맞는지 확인)

### 코어 지정 (콤마처럼)
S20 은 openpilot 이 PC 로 보지만 SD865 는 콤마와 같은 배치 (0-3 저전력, 4-6 고성능, 7 최고성능): `S20` 이면 콤마처럼 코어와
실시간 우선순위를 줌 (`common/realtime.py`, pandad, loggerd; 실패해도 멈추지 않고 로그 한 줄). openpilot 은 top-app cpuset
(0-7, autostart.sh pilotloop), 주행 중에는 퀄컴 core_ctl 이 큰 코어를 쉬게 하지 않도록 min_cpus = max (`android/perf.sh`; 오프로드에도 cpu4 묶음 3, cpu7 1 은 유지: 온로드 직후 modeld 가 코어 7 에 붙을 때 거부되지 않게),
커널이 옮기면 5초마다 다시 고정. 2026-12-01 데모 (`tests/core_stat.sh`, `tests/model_stat.sh`): modeld 7번 코어 FIFO 54,
모델 25.4 ms 평균 / 31.4 ms 최대, 프레임 손실 0 % (코어 지정 전 33.6 / 39.6 ms, 그 전 35.4 / 45.2 ms).

### 주행 영상 화각 (콤마와 같게)
주 카메라를 16:9 (1920×1080, 위아래 64줄 검은 띠, 23.0°) 대신 4:3 으로 찍고 가운데를 잘라 넣음 (`Plan`, `RingWriter.cut`).
2026-12-01 폰: `capture 1920x1440 ... (its 1920x1208 at 0,116) -> 1928x1208 frame at (4,0), focal 2648` → 위아래 25.6° (콤마와 같음),
좌우 39.8° (양옆 4픽셀만 검음); 데모 모델 26.0 ms 평균 / 28.5 ms 최대, 손실 0 %.

### 화면 녹화 (주행 화면 오른쪽 녹화 버튼)
누르면 화면 전체를 안드로이드 `screenrecord`(하드웨어 인코더, 4 Mbps)로 녹화, 3분마다 새 파일
`/root/videos/YYYYMMDD-HHMMSS.mp4` (chroot 안, rootfs `/data/s20pilot/rootfs/root/videos`), 다시 누르거나 오프로드가 되면 멈춤.
녹화 중 버튼 안 점이 빨갛게 깜빡임. 여유 공간이 2 GB 아래면 오래된 녹화부터 지움.
보기: GC 웹 → 기록 → 화면 녹화, 또는 SFTP(포트 8022, SSH 키) → `/root/videos`. `/sdcard` 는 파일 단위 암호화 키 문제로 쓰지 않음.
(`autostart.sh` rec_toggle / recloop, `OverlayView.recButton`)

### 재부팅 진동
재부팅 / 전원 끄기를 누르면 꺼지기 직전에 두 번 진동 (`byeloop`가 `sys.shutdown.requested` / `sys.powerctl`를 0.5초마다 확인).
이 폰의 모터는 `/sys/class/timed_output/vibrator` (세기 10000으로 맞춘 뒤 `enable`). 안드로이드 `cmd vibrator_manager`는
ok가 나와도 떨리지 않음. 시험: `s20buzz` (두 번), `s20buzz probe` (방법별로 하나씩).

### 조향 튜닝 (캐럿 방식, `controls/carrot_lat.py`)
다른 포크의 조향 설정을 master 토크 제어기에 옮김. 설정 → 조향 → "조향 튜닝", 1초 안에 반영,
기본은 모두 꺼짐 / 학습값 그대로. `LateralTorqueCustom` (토크 계수·마찰·P/I 게인·피드포워드 배율을 직접; master 의 PID 는
횡가속도 공간이라 P/I 기본은 master 의 0.8 / 0.15, DH 기본 튜닝 2.78 / 0.098), `SteerRatioRate` (학습 SR 배율), `CustomSR` (SR 고정),
`SteerActuatorDelay` (lagd 학습 지연 대신 고정), `NNFF` (Twilsonco 신경망 피드포워드, 캐럿과 같은 토크 공간 PID 1.0 / 0.1,
모델 `controls/nnff_models/HYUNDAI_GENESIS.json` = 캐럿 저장소의 DH 모델, 2023 다른 DH 데이터·순정 토크 한도; 조향이 꺼져 있을 때만
전환). 화면의 LT / SR 표시는 실제로 쓰는 값 (직접 설정·SR 배율 반영). `controls/test_carrot_lat.py`.

같은 화면의 GC pilot 설정 (기본 켜짐): **커브 곡률 배율** `S20PathFactor` (기본 96 %, 90~110) — 조향 중 모델이 원하는 곡률에
곱함 (controlsd, 곡률 제한 전; 조향이 꺼져 있을 때는 핸들 각 그대로). 커브 안쪽으로 파고들면 낮추고 바깥으로 밀리면 올림, 100 = 모델
그대로. **마찰 보정 기준** `S20FrictionThreshold` (기본 30 = 0.3 m/s², 10~50; master 0.2) — 횡가속도 오차가 이만큼일 때 마찰
피드포워드를 다 씀 (master 토크 제어기와 NNFF 둘 다). 크면 작은 오차에 덜 밀어 직진에서 덜 꿈틀댐. tests `test_carrot_lat.py`,
`tests/test_path_factor_controlsd.py`.

**차선 모드** `S20LaneLines` (기본 꺼짐, `controls/lane_planner.py`): 켜면 plannerd 가 openpilot 의 예전 횡방향 MPC
(`openpilot/selfdrive/controls/lib/lateral_mpc_lib`, scons 로 빌드) 를 모델이 본 두 차선의 가운데 경로로 20 Hz 돌리고
(`s20LanePlan`), controlsd 는 모델 곡률 대신 그 계획의 조향 지연 뒤 곡률로 조향 (그 뒤 곡률 배율·NOO 경로 조향·곡률 제한은
그대로). 차선 확률은 선이 흐리면 (std 0.15~0.3 m) 줄이고, 차로가 4~5 m 넘게 넓어지면 (합류·출구) 안 씀, 한쪽 선만 보이면 학습한
차로 폭 (2.5~4 m, 두 선이 확실할 때 30 번 평균) 의 반만큼 떨어져 감. 차선이 확실한 만큼만 차선 가운데, 나머지는 모델 경로. 차로변경
중에는 차선을 빼고 (초당 2 씩, 끝날 때 초당 1 씩 다시), 좌우 오프셋은 경로를 그만큼 옮김 (+ 왼쪽). MPC 가
풀리지 않으면 (NaN·비용 폭주 2 번) 그 계획은 안 쓰고 모델 곡률로. 1 초 안에 반영. tests `controls/test_lane_planner.py`,
`tests/test_path_factor_controlsd.py`.

### GPS (`s20gpsd`)
화면 앱(GpsBridge)이 안드로이드 GNSS 위치를 `/s20share/gps.json` 에 쓰고, `s20gpsd` 가 `gpsLocationExternal`
(출처 android, 2 초 넘은 위치는 hasFix=false) 로 보냄 — 콤마의 ubloxd 역할. 권한·위치 켜기는 autostart.sh.
2026-12-05: `gpsLocation` 으로도 보냄 (u-blox 가 없는 기기에서 openpilot 이 읽는 쪽, `common/gps.py`; 전에는 selfdrived 의
GPS 확인이 GPS 를 못 봐서 1.5 km 마다 noGps 기록). 안드로이드가 높이 정확도를 안 주면 0 대신 500 m (콤마 qcomgpsd 처럼).
확인: `bash /root/openpilot/s20/tests/gps_stat.sh`.

### 판다 USB 전원 · 자동 부팅 (2026-12-06, 실차 확인 전)
- **폰 USB 역할 (블랙판다)** (`android/usbrole.sh`, `autostart.sh` 의 `usbloop`): USB-C 규칙상 전원을 주는 쪽이 호스트.
  블랙판다는 케이블로 폰에 전원을 주므로 폰이 장치(peripheral)가 되고, 판다도 장치라서 버스에 안 보였음. 케이블·전원이
  들어오면 폰 USB 컨트롤러(Qualcomm dwc3 `/sys/devices/platform/soc/a600000.ssusb/mode`)를 직접 바꿈:
  ① 4 초 커널 그대로 (USB 장치가 보이거나 PC 가 폰을 잡으면 유지) ② 아니면 장치로 4 초 PC 기다림 ③ 아니면 호스트로
  10 초 USB 장치(판다) 기다림, 안 오면 다시 장치 (충전기). 연결될 때 한 번만 (주행 중에 다시 안 바꿈).
  항상 호스트: `autostart.sh usb_host on` (끄기 `off`, `/data/s20pilot/usb_host`). 충전 입력 한도도 올림
  (`battery/hv_charger_set`): 판다 전원이 충전기 TIMEOUT(30)으로 보일 때, 또는 NONE(1)인데 판다에서 4.5 V 넘게
  받고 있을 때(4 초) 연결마다 한 번. 확인: `autostart.sh status` 의 `usb role`, 로그 `grep "usb:" /s20share/log/autostart.log`.
- **전원 기록** (`usbrole.sh`): 전원 공급 상태(충전기 종류 이름, ac/usb/무선 입력, 폰 5V 출력, 충전 상태)가 바뀔 때마다,
  시작할 때 부팅 이유와 함께 `usb: power ...` 한 줄. 재부팅해도 남음 → 시동 때 폰이 켜졌는지·안 켜졌는지 확인용.
- **폰 기본값** (`autostart.sh start_screen`, 시작마다): 전원이 있으면 화면 켜둠(ac·usb·무선·독, 15), LineageOS
  "Discover Trust" 알림 안 뜨게, 시스템·벨소리·알림 소리 0 (경고음은 알람 스트림, 내비 음성은 미디어: 그대로),
  전체화면 안내("위에서 아래로 밀어 나가기") 안 뜨게.
- **주행 중 화면 켜기·잠자기 방지** (카메라 브리지, 네이티브·Java 둘 다): openpilot 카메라(s20camerad, 시동 켜고 온로드)가
  연결되면 전원 키처럼 화면을 켜고, 연결돼 있는 동안 커널 wake lock(`s20cam-0`, `s20cam-2`, 30 초짜리를 10 초마다 갱신)으로
  안드로이드가 잠들지 않게 함 (화면을 꺼도 openpilot 이 멈추지 않음). 연결이 끊기면 풀고, 브리지가 죽어도 30 초 뒤 저절로 풀림.
  s20cam.log `client connected (screen on, no suspend while it is)`
- **화면 켜짐 기록** (`autostart.sh wakeloop`): `/s20share/log/wake.log` (1 MB 넘으면 `wake.log.1` 로, 재부팅해도 남음) 에
  전원(ac·usb·무선·otg, 배터리 상태)·시동·온로드가 바뀔 때마다 한 줄, 안드로이드 로그에서 화면 켜짐/꺼짐과 그 이유
  (`Waking up` / `Going to sleep`). 시동 걸었는데 화면이 안 켜졌을 때 어디서 멈췄는지 확인용.
- **판다 5V 로 폰 전원** (`autostart.sh` `otg_apply`): USB-C 로 폰이 호스트가 되면 폰이 판다 쪽으로 5V(OTG)를 내보냄
  (`battery/online` 21). 판다 전원을 받으면 충전기로 보임 (30, TIMEOUT). 판다는 자기 5V 를 케이블에 내보내므로
  (레드판다 `red.h` USB 부하 스위치, 블판은 s20 펌웨어가 켬) pandad 가 판다와 통신하면 폰의 OTG 출력을 끔.
  오프로드이거나 판다가 보인 뒤 30 초 안에만 (주행 중엔 안 바꿈), 플래시(부트스텁·DFU) 중엔 다시 켬.
  안전장치: 끈 뒤 10 초 안에 판다가 끊기거나, 끈 상태로 10 분 안에 3 번 끊기거나, 폰이 스스로 다시 켜면 → 다시 켜고
  유지 (`/data/s20pilot/otg_fail` 에 이유, 지우면 다시 시도). 판다가 사라지면(시동 OFF) 케이블이 꽂혀 있을 때만 다시 켬.
  확인: `autostart.sh status` 의 `usb power` 줄, 로그 `grep "usb:" /s20share/log/autostart.log`.
- **자동 부팅** (`bootspin/s20autoboot.rc`): 꺼진 폰에 USB 전원이 들어와 충전 모드로 켜지면 바로 재부팅해 안드로이드로.
  부팅 화면(`s20spin`)과 따로, 이 rc 하나만 Magisk 부트 이미지 `overlay.d` 에 넣음. `autostart.sh` 가 부팅마다 한 번
  (오프로드에서) 확인해 없거나 예전 것이면 스스로 넣음 (백업 `/data/s20pilot/backup/boot.before_s20spin.img`, 쓰고 다시
  읽어 비교, 실패하면 같은 rc 로는 다시 안 함). SSH `s20bootspin autoboot_check|autoboot_on|autoboot_off`.
  이 폰은 충전기로 켜도 안드로이드로 부팅했음 (위 2026-11-30 측정, `ro.bootmode=qmmi`) → 이 규칙은 충전 모드로 켜질 때만 쓰임.
  꺼진 폰이 시동과 함께 켜지려면 판다 5V 가 꺼진 폰의 USB 단자까지 와야 함 (배터리 단자 상시 전원만으로는 안 켜짐).
- **판다가 5V 다시 넣기** (판다 펌웨어 `board/drivers/s20_phone_kick.h`, 레드·블랙판다, comma bootkick 처럼): 꺼진 폰은
  USB 5V 가 새로 들어오는 순간에만 켜짐. 판다(ACC)가 켜질 때 한 번 들어오는데, 그때 폰이 아직 실내등 전원을 못 받았거나
  시동 크랭킹으로 전원이 흔들렸으면 그대로 꺼져 있음. 그래서 판다가 켜지거나 시동(IGN)이 걸린 뒤 폰이 USB 로 판다를
  잡지 않으면 판다 USB 5V 를 3 초 끊었다 다시 넣음: 30 초, 그 뒤 120 초마다, 10 분까지. 폰이 판다를 잡으면(USB 설정)
  멈춤, openpilot 하트비트가 오는 동안엔 안 함, M-CAN 게이트웨이 빌드는 안 함. 레드판다는 B14(USB_EN, 보드에서 풀업 =
  켜짐)를 오픈드레인 LOW 로 끊고, 끊기 전·끊긴 끝의 5VOUT_S(B1) 전압을 잼. 기록: 판다 연결마다
  `/s20share/log/panda_connect.log` 에 `phone 5V cut Nx (last T s, 5VOUT_S A->B mV), phone USB at S s`
  (B 가 A 보다 확 낮으면 5V 가 실제로 끊긴 것) — 제어 요청 0xc7.
- **켜진·꺼진 이유 기록** (`usbrole.sh` 시작 줄 다음, `wake.log` 시작): PMIC 의 전원 켜짐·꺼짐 이유 (커널 로그
  `PMIC@SID0 Power-on reason`). 켜짐 `KPD` = 전원 버튼, `USB_CHG` / `CBL` = USB 5V 가 들어와 켜짐 (판다 5V 로 자동 부팅됨).
  꺼짐 `UVLO` / `SMPL` = 전원이 끊겨 꺼짐 (실내등 전원 차단), `PS_HOLD` = 안드로이드가 스스로 끔.
  확인: `grep -a "reason" /s20share/log/wake.log | tail`.

### 판다 첫 연결 점검 (`tests/panda_check.sh`, 읽기 전용)
시동 ON + manager 모드에서 `bash /root/openpilot/s20/tests/panda_check.sh` → 판다 상태(하네스 방향·시동·안전 모드·버스별
속도/오류), 버스 0/1/2 의 주소별 Hz (C-CAN/M-CAN DBC 이름), 배선 점검(레이더 SCC 가 버스 2 에만, LKAS11 버스 2,
섀시 메시지 버스 0, M-CAN 버스 1), carParams(차종·플래그·종방향). `/s20share/log/panda_check_*.txt` 와 원본 `can_*.csv` 저장.

### 내비 연동 (티맵 / 네이버 / 카카오, g_blinker 방식)
메인폰의 g_blinker 내비 LSPosed 모듈 → `s20navid` (UDP 7705 로 S20 IP 방송, WebSocket 7714 수신, JSON 만 구독) →
`/dev/shm/s20navi_guide.json` → `s20/navi/speed.py` (과속카메라·방지턱·후면카메라·구간단속 감속, g_blinker 상수 그대로) →
`longitudinal_planner.py` 의 크루즈 속도 상한 + 감속 한도 -(감속+0.2) [-2.5, -1.2] (`s20/navi/planner_hook.py`).
설정 → 네비MAP (또는 APM 의 "내비" 그룹): `S20NaviSpeedCtrl`(기본 켬, 끄면 표시만; 예전 기본 꺼짐이던 폰은 업데이트 후
한 번 켜짐 — `params_extra.DEFAULT_CHANGES`, `S20SettingsVersion`), `S20NaviApp`, `AutoNavi*`.
설정값은 params 폴더의 일반 파일 (`s20/navi/params_extra.py`, params_keys.h 수정 없음). 주행 화면: 제한속도 표지판,
카메라/방지턱/구간 + 거리 (감속 중 주황). tests: `s20/navi/test_*.py`.

### 주행 화면 (g_blinker 이온 화면 배치)
이온 2160x1080 좌표를 화면 높이에 맞춰 늘림 (왼쪽 패널은 왼쪽, 내비 패널은 오른쪽에 붙임). 테두리 색(해제 회색, 인게이지
하늘색, 경고 주황, 위험 빨강) + 사각지대 노란 띠, 상단 그라데이션, 차선(최대 0.7), 도로 가장자리, 가운데가 빈 두 줄 경로
(해제 검정 / 크루즈 초록 / 앞차 노랑 / 가속 주황 / 감속 빨강), 앞차 틀(레이더 주황 / 비전 파랑, 두번째 앞차는 얇은 틀만) + 거리 태그 (블링커처럼 첫 앞차 밑 왼쪽 레이더 거리 주황, 오른쪽 비전 거리 파랑),
왼쪽 아래 HUD 상자 (CPU·GPU 온도·부하, 속도 + speed_bg, 설정속도 초록, 그 오른쪽 위에 감속 속도(황토색)·원인 — 카메라 cam / 방지턱 bump / 구간 section·boost / 커브 vturn / 경로 커브 route / NOO 회전 noo / 앞차 접근 lead, 설정속도보다 낮출 때만 (순정 SCC 는 설정속도가 이미 내려가 있으면 원인만; `planner_hook.py` apply_kph·apply_source), 기어, 갭 막대·주행 모드 ECO/SAFE/NORM/FAST,
속도 기준 OFF/ACC/LEAD/E2E (오파가 실제 가감속할 때만, 0.5초 유지해 깜빡임 없음, `hud_extra.PlanSource`), LIMIT/CAM/구간/BUMP), 왼쪽 위 카메라·구간 표지판 / 방지턱 그림 + 거리 + 구간 평균, 맨 위 한 줄 (블링커처럼 왼쪽 IP·SCC 버스 배지·저장 공간, 오른쪽 끝 `LT(횡가속 계수/마찰)  SR(차량/학습)`),
시계, 오른쪽 아래 내비 패널(안내문, 회전 그림 + 거리, 도착 예정·남은 거리, 도로명 / 안전 안내), 상자 없는 경고 문구.
**설정 → UI 설정 → 주행 화면** (블링커 UI 패널): 왼쪽 HUD 박스 / 오른쪽 지도 그림 (`ShowMapboxMap`, 기본 켬) — 내비 앱이 보내는 지도 그림(허드 폰과 같은 것)을 내비 패널 위에 둥근 판으로, NOO 가 켜져 있으면 회전·분기 지점 160~350 m 앞(도로 제한속도 따라, 유턴 1 km)부터 끝나고 5 초까지 / 경로 지도 항상 표시 (`ShowRouteMapAlways`, 기본 끔) — 경로가 있는 동안 계속 / 기어 팝업 (`ShowGearAnimation`, 기본 켬) — 기어가 바뀌면 가운데에 크게 떴다가 기어 칸으로 줄어듦 (허드 폰에는 안 띄움, `gearAnim` 0). 지도 그림은 s20navid 가 /dev/shm 에 쓰고, 화면 앱은 chroot 의 /dev/shm 을 못 읽어서 보일 때만 s20uid 가 공유 폴더 `navi_map.jpg` 로 초당 3 번까지 복사 (`s20/ui/navi_map.py`). 지도 그림은 허드 연동이나 이 설정(+NOO 또는 항상)일 때만 내비 앱에 요청.
TPMS 는 `s20tpmsd` 가 CAN 의 TPMS11(0x593)에서 읽음 (psi, 31 미만 빨강). 없는 데이터: 지도 그림, NOO, B-CAN 깜빡이, 학습 문구.

**경고 문구는 g_blinker 와 같게** (`s20/ui/glb_alerts.py present()`, `glb_alerts.json` = g_blinker `events.py` 에서
`gen_glb_alerts.py` 로 뽑음, 콜백 포함): 같은 이벤트면 g_blinker 의 문구·색(보통 검정 / 주의 주황 / 위험 빨강)·크기·소리 그대로
(예: MDPS 경고 빨강 "MDPS 고장" 소리 없음, 전방충돌·차선이탈 소리 없음, 조향 한계 표시 없음, 기어후진·차선변경중·후측방감지·
신호 감속정지중·출발합니다). g_blinker 가 안 띄우던 것은 안 띄움 (차선변경 준비 안내, 카메라 프레임 등). 이름이 바뀐 이벤트는
g_blinker 이름으로 (`RENAME`). 진입 거부·해제는 이유가 보이게 g_blinker 형식으로 ("오픈파일럿 사용불가" + 이유 / 해제 화면,
소리 없음). g_blinker 에 없던 경고(마스터 새 것, GC pilot 갭·주행 모드)는 그대로. 영어는 한글로 (`alert_ko.py`).

### 설정 기억 (params_keys.h)
내비·허드 설정(params_extra, EonClusterHud*)은 `openpilot/common/params_keys.h` 에 PERSISTENT 키로 등록돼 있어야 함:
manager 의 clear_all 이 시작·온로드/오프로드 전환마다 키에 없는 파일을 지움(재부팅하면 기본값으로 돌아가던 원인).
새 설정을 넣으면 여기에도 추가. tests: `s20/tests/test_params_keys.py`.

### 허드 앱·내비 모듈 소스 (`s20/apps`)
Remote HUD 앱(HUD 폰)과 티맵·네이버·카카오 LSPosed 모듈 소스, GitHub Actions 빌드(`.github/workflows/build-*-hud*.yml`) →
GCpilot 릴리스 `remote-hud-auto` / `tmap-hud-auto` / `naver-hud-auto` / `kakao-hud-auto`. 앱의 업데이트·모듈 버전 확인도
GCpilot 릴리스를 봄. 서명 키 시크릿 4개와 빌드 번호(+1000)는 `s20/apps/README.md`.

### S20 허드 연동 (g_blinker remote HUD, 설정 → 네비MAP → S20 허드 → "S20 허드 연동", 기본 꺼짐)
`s20/hud/remote_hud.py`: 이온이 S9 에 보내던 것과 같은 텔레메트리 v6 (UDP 7210 JSON 10 Hz, 앱이 "HUD1" 로 답하면 그
주소로 유니캐스트, HUDNAV1 = 허드 앱의 내비 버튼 → S20NaviApp) 와 그림 서버 TCP 7211 (MAP1/TBT1/TBT2/TBT3/XRD1/LANE/SIG1).
계기판 정보는 `s20/hud/cluster_can.py` 가 can 소켓에서 직접 읽음 (g_blinker DH carstate 와 같은 메시지·신호, 버스 0 + 버스 2 SCC12): 문·트렁크·후드(CGW1/2), 창문·안전벨트(CGW4), 전조등·상향등·안개등·와이퍼(CGW1/2, GW_IPM_PE_1), 주차브레이크·브레이크등(TCS13), ABS·에어백·엔진·배터리·유압 경고(TCS15/ACU11/EMS14/EMS19), 연료·주행가능거리·저연료(CLU13), 적산거리(CLU12), 외기온(DATC11), RPM(EMS_366/EMS11), 변속단(LVR11), 오일·냉각수 온도(EMS19/EMS12), 주차센서(PAS11, 1초 유지), BSD 고장(LCA11), AEB 고장(SCC12), 배터리 전압(peripheralState). 안 오는 메시지는 앱의 "모름" 값 그대로. NOO·차로수 등은 "모름". TPMS 는 s20tpmsd, 카메라·구간·방지턱은
내비 감속 로직 값. 지도·회전 그림: 연동이 켜져 있으면 s20navid 가 내비 모듈에 그림 스트림(map_main JPEG 760x720,
EonClusterHudMapFps 기본 3, tbt/교차로/차로/신호 PNG)도 요청해 CNV2 바이너리·base64 를 /dev/shm/carrot_navi_* 로 저장
(같은 그림은 건너뜀, 앱이 지우면 삭제, 내비 앱이 바뀌면 삭제) → remote_hud 가 그대로 전달. 연동이 꺼져 있으면 그림은 요청도
저장도 안 함.
설정 → 네비MAP → S20 허드: g_blinker S20HUD 그룹 설정 전부(출력·배치·네비모드·앱별 지도 크기·화면 모드·정보 박스·앞차 정보·경로 선·
분기 실사·티맵 그림·언어 / 밝기·주야간·테마 / 가드레일·원경 흐림·오르막 강도·기울기 반영·수평선 보정 / 회전·미러·주행화면 반전 /
FPS·지도 FPS·JPEG). 값은 `params_extra.HUD_DEFAULTS` (APM 도 같은 이름, apilot.json S20HUD). 네비모드 자동은 길안내 중
켜지고 끝난 뒤 5초에 꺼짐(NaviLayout → /dev/shm/hud_navi_layout), navid 가 탐색 방송에 hud_wide_map·hud_map_scale_* 를
실어 내비 모듈이 지도를 넓게 캡처. 아직: NOO, 차로 위치. tests: `s20/hud/test_remote_hud.py`, `s20/hud/test_cluster_can.py`, `s20/navi/test_navid.py`.

### 주행·화면 추가 (2026-12-05, 실차·폰 확인 전)
- **레이더 앞차 (SCC11)** (`opendbc` 패치 `hyundai/radar_interface.py`, `radard.py`): 판다 버스 1 이 M-CAN 이라 레이더 점을 못 읽는
  DH (`S20_BUS1_MCAN`) 에서 SCC 레이더가 SCC11 에 보내는 따라가는 차 하나를 레이더 트랙으로 (버스 2, 20 Hz, 5 m 넘게 튀면 새 트랙).
  radard 는 이 트랙을 모델 확률과 상관없이 앞차로 쓰고, 더 가까운 비전 앞차가 있으면 그걸 씀. MAD 의 브레이크 뒤 가속 재개도 이걸로 동작.
  tests `s20/controls/test_scc_target.py`
- **순정 SCC 설정속도 제어** (`s20/controls/scc_speed.py`, 오파 종방향 꺼짐 + MAD): 과속카메라·방지턱·구간·NOO 회전·커브 감속의
  가장 낮은 상한 (`planner_hook` 의 `cap_all_kph`) 으로 RES+/SET- 버튼(CLU11, 버스 2)을 눌러 설정속도를 내렸다가 끝나면 운전자
  속도로 되돌림. 운전자가 직접 누르면 1.5 초 기다렸다 그 값을 운전자 속도로, 상한보다 높게 올리면 그 상한은 끝날 때까지 무시.
  판다는 MAIN·SCC 켜져 있을 때만 SET- 허용 (RES+ 는 SCC 켜져 있을 때만). tests `test_scc_speed.py`, 안전 `test_set_speed_buttons_only_with_scc_on`
- **가속페달 설정속도 따라가기** (설정 → 크루즈 → 가속페달로 설정속도 동기화 `SccSmootherSyncGasPressed`, 기본 꺼짐): 가속페달로
  설정속도보다 빨리 가면 설정속도를 지금 속도 + 3 으로 올림 (g_blinker SccSmoother 와 같게)
- **저속 조향**: 90° 넘어 조향 요청을 한 프레임 끊은 뒤 MDPS 가 다시 안 잡으면 잡을 때까지 (최대 1 초) 0 토크로 요청
  (`carcontroller.py MdpsRearm`, 토크가 몰래 쌓였다 한 번에 들어가지 않게), 조향 지연을 43 km/h(12 m/s) 아래부터 줄여 18 km/h(5 m/s) 이하 0 (`carrot_lat.py`), 모델 곡률 평활화를 5 m/s 이하
  +0.16 s (8 m/s 에서 0, `modeld.py`). tests `test_mdps_rearm.py`
- **부드러운 토크 해제** (`carcontroller.py apply_driver_steer_torque_limits_float`, DH `values.py`): 조향 토크를 소수로 제한하고
  보낼 때만 반올림, DH 는 줄일 때 프레임당 5.5 (보내는 값 5 또는 6, 전에는 7; 늘릴 때 3 그대로). 300 에서 0 까지 0.43 초 → 0.55 초.
  운전자가 핸들을 반대로 돌려 운전자 토크 한도를 넘었을 때는 판다가 프레임당 7 이상 줄이기를 요구해서 그때만 7. 보내는 값은 판다의
  DH 한도 (409, 3 / 7) 안 — 판다 안전 코드로 무작위 2 만 프레임 확인. tests `controls/test_torque_float.py`
- **MDPS 경고 "조향 보조 일시 사용불가"** (`interface.py`, `s20MdpsNotSteering`): 요청을 보내는데 MDPS 가 0.5 초 안 잡으면
  경고만 (해제 안 함, g_blinker 는 경고 자체가 없음). 새로 잡을 때(인게이지, 후진 뒤 D 에서 자동 재인게이지 — 요청이 0.5 초 넘게
  꺼져 있다 다시 켜질 때)는 MDPS 가 처음 잡을 때까지 3 초 기다림 (R→D 때 잠깐 뜨던 경고). tests `test_mdps_fault.py`
- **경고 확인 도구** (`s20/tools/alerts.py [분=30]`, chroot): 최근 주행 로그(rlog/qlog)에서 뜬 경고와 이벤트 변화를 기어·속도·
  조향·핸들각·운전자 토크·MDPS 상태와 함께 출력. "방금 뜬 경고가 뭐였지?" 확인용
- **오파 종방향(알파) 품질** (`s20/controls/long_tune.py`): 계기판 속도 비율 학습 (설정속도 = 계기판 기준), 덜 서는 브레이크 보정
  (최대 0.5 m/s²), 멈춘 앞차 뒤 정지 유지·저속 접근 정지, 출발 보조 (1.0 m/s², 최대 1.5 초). 설정 → 롱컨 → 가감속: **정지 거리**
  (`S20StopDistance` 4.0~9.0 m, 기본 6.0), **감속 세기** (`S20ComfortBrake` 2.0~3.5, 기본 2.5) — MPC 장애물 위치를 옮겨 적용. tests `test_long_tune.py`
- **앞차 접근 시 미리 감속** (`s20/controls/lead_speed.py`, 설정 → 롱컨 `S20LeadSlowdown`, 기본 켬): 앞차가 1 m/s 넘게 가까워지고
  (거리 − 5 m) 가 접근속도 22 초 거리 안이면 크루즈 속도를 현재속도 − 1.2·접근속도²/(거리 − 5 m) (최저 30 km/h) 로 낮춤. 현재속도 +3 km/h
  에서 시작해 1 초 시정수로 따라가고, 크루즈 감속 한도는 그대로 -0.5 m/s² 라 MPC 가 앞차 때문에 세게 밟기 전에 미리 부드럽게 줄임.
  접근이 끝나면 같은 속도로 설정속도까지 돌아감. 화면 설정속도는 그대로, 계기판 속도 기준 (비율 보정 전). 오파 종방향(알파)에서만,
  가속페달·브레이크로 롱이 꺼지면 처음부터. tests `test_lead_speed.py`
- **주행 모드** (`s20/controls/drive_mode.py`, `S20DriveMode` 1 연비 · 2 안전 · 3 일반(기본) · 4 고속): 갭(차간)과 따로 가감속 성격.
  갭 버튼 1초 누르기로 차례로 바뀌고 (card → `s20Mad.driveModeSet`, "주행 모드: 안전" 알림), 설정 → 롱컨 → 주행 모드로도 고름.
  연비: 가속 0.9배·차간시간 1.1배 / 안전: 가속 0.8배·차간시간 1.2배·감속 세기 0.9배(앞차 감속에 일찍·부드럽게) / 일반: 그대로 /
  고속: 설정속도·모델 가속 1.2배 (앞차 MPC 계획은 그대로 한계), 신호 정지 끔 (아래). 양의 가속만 바뀌고 브레이크는 그대로.
  모드가 바뀌면 천천히 넘어감 (가속 배율 0.5초, 차간 늘 때 2초·줄 때 4초, 감속 세기 2초: 자동 전환이 정체에 다가갈 때 일어나도
  원하는 거리·브레이크가 계단처럼 튀지 않게). 화면 왼쪽 아래 칩 (ECO 초록 / SAFE 주황 / NORM 회색 / FAST 빨강), 허드 앱 drivingMode.
  오파 종방향(알파)에서만. 갭 1.5초 누르기 내비 앱 전환은 없앰 (설정 → 네비MAP → 내비 앱, 허드 앱 버튼으로).
  **자동 전환** (`S20DriveModeAuto`, 기본 켬, `AutoSafe`): 40 m 안 앞차가 서 있으면 0.3초, 30 km/h 미만으로 앞차를 8초 따라가면
  안전 모드 → 앞차가 0.5초 넘게 1 m/s² 넘게 가속, 나와 앞차 모두 40 km/h 이상 3초, 또는 앞차 없이 15 km/h 이상 4초면 고른 모드로
  (앞차가 바뀌면 타이머 다시). 자동 전환은 알림 없이 칩만 바뀌고 칩 위에 AUTO. 손으로 모드를 고르면 (갭 1초 / 설정) 이번 주행 동안
  자동 쉼, 다음 시동이나 설정을 껐다 켜면 다시. card 가 `s20Mad.driveMode`(적용 중) · `driveModeAuto` 로 보냄.
  **신호 정지 끔** (고속 모드, 또는 설정 `S20SignalStopGo` 끔): 모델 계획이 앞차 없이 짧게 서는 계획(빨간불, `plan_stops`)인 동안과
  그 뒤 1초만 모델 속도를 빼고 (`SignalSkip`) 설정속도 + 커브 감속(CurveSpeed)으로, 그 밖의 모델 감속(커브·끼어들기)은 그대로.
  정차 중엔 빼지 않음 (앞차가 노란불에 빠져나가도 빨간불로 출발하지 않음, 출발은 모델이 정함). 80 km/h 미만에서 앞차 없이 서는
  모델 계획(정지선·횡단보도 등)도 같이 빠지므로 운전자가 브레이크. 화면 '신호 정지' 표시도 꺼짐. tests `test_drive_mode.py`, `test_mad.py`, `test_signal_stop.py`, `test_planner_mode.py`
- **판다: 오파가 멈추면 순정 메시지 통과** (`hyundai.h`, SCC 하네스 legacy): 우리 LKAS11/LFAHDA 가 0.2 초 (SCC11/12/14 는 0.4 초)
  안 나가면 카메라·레이더 것을 다시 통과 (프로세스가 멈춰도 MDPS·SCC 가 메시지를 계속 받음), 우리 것이 다시 나가면 바로 막음.
  안전테스트 `S20StockFallback`. 판다 펌웨어 다시 쓰기 필요
- **주행 영상 녹화** (설정 → 장치 → 녹화 `S20RoadVideo`, 기본 꺼짐): `s20roadvideo` (`s20/camerad/roadvideo.py`) 가 도로 카메라
  1920x1080 을 공유 메모리로 카메라 브리지에 넘기고 `s20cam.Recorder` 가 폰 하드웨어 인코더(MediaCodec, H.265 아니면 H.264,
  8 Mbps ≈ 분당 60 MB)로 1 분짜리 mp4 저장. **microSD 카드**가 있으면 카드의 `GCpilot` 폴더 (`/mnt/media_rw/<id>`, 암호화 안 됨,
  카드 5 % (최소 1 GB) 남기고 오래된 것부터 지움, 매 파일마다 카드 확인), 없으면 내부 `/root/videos/road` (최대 30 GB, 15 % (8 GB) 남김).
  `/sdcard` 는 화면 녹화와 같은 이유(파일 단위 암호화 키)로 안 씀. 카메라 브리지가 root 인 HAL 모드에서만. 전원이 끊기면 마지막 1 분은 잃음. tests `s20/camerad/test_roadvideo.py`
- **카메라 프레임 복사 줄임** (`msgq_s20.patch`: VisionIpcServer `get_buffer`/`send_buffer`): HAL 모드에서 프레임을 VisionIPC 버퍼에
  바로 잘라 넣고 복사 없이 보냄 (프레임마다 3.5 MB 복사 2 번 줄어듦). msgq 가 예전 빌드면 예전처럼 복사
- **화면** (`s20/ui/hud_extra.py`, `OverlayView`, `SettingsView`): 시스템 응답 없음 경고 (주행 중 selfdriveState 5 초 끊기면 빨간
  전체 화면 → 10 초 뒤 재부팅 안내), 앞차 틀 안은 비움 (가까워져도 빨갛게 채우지 않음), 두 번째 앞차,
  전원 전압·전류 (홈 화면, 배터리리스라 % 대신 전원 모듈 전압과 폰 소모 전류), 신호등 남은 시간 (내비 신호 정보), 숫자 설정에 기본값·변경됨·**기본값으로**
