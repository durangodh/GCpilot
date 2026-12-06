# HUD 폰 앱 · 내비 모듈

GC pilot 이 쓰는 안드로이드 앱 소스. 빌드는 GitHub Actions (`.github/workflows/build-*.yml`, `s20_dev` 에 이 폴더가
바뀌어 푸시되면 자동), 결과 APK 는 GCpilot 릴리스에 올라간다.

| 폴더 | 앱 | 릴리스 태그 / 파일 | 워크플로 |
|---|---|---|---|
| `android_hud` | Remote HUD (HUD 폰, `ai.comma.remotehud`). S20 의 `s20/hud/remote_hud.py` 가 보내는 화면 | `remote-hud-auto` / `EON-Remote-HUD-fixed-latest.apk` | `build-remote-hud.yml` |
| `tmap_xposed` | 티맵 LSPosed 모듈 (`ai.comma.tmaphud`) | `tmap-hud-auto` / `TmapHud-latest.apk` | `build-tmap-hud.yml` |
| `naver_xposed` | 네이버지도 6.10.0.16 LSPosed 모듈 (`ai.comma.naverhud`) | `naver-hud-auto` / `NaverHud-6.10.0.16-latest.apk` | `build-naver-hud-module.yml` |
| `kakao_xposed` | 카카오내비 LSPosed 모듈 (`ai.comma.kakaohud`) | `kakao-hud-auto` / `KakaoHud-latest.apk` | `build-kakao-hud.yml` |
| `gc_web` | GC 웹 앱 (다른 폰용, `ai.comma.eonweb` — 예전 이온 웹 앱 위에 설치됨). S20 의 GC 웹(`s20/web`, 포트 7000)을 열고 S20 을 7705 방송으로 자동으로 찾음 | `gc-web` / `GC-Web-latest.apk` | `build-gc-web.yml` |
| `android_common` | 세 모듈과 HUD 앱이 같이 쓰는 소스 (음악 정보, 안내 알림 등) | | |

- 내비 모듈은 S20 의 `s20navid` (7705 찾기 방송, 7714 WebSocket) 로 안내·지도·신호를 보낸다.
- 내비 앱 자체(티맵·네이버·카카오 APK)는 여기에도 릴리스에도 없다. 플레이스토어 원본을 쓴다.
- HUD 앱의 "업데이트" 와 "모듈 버전 확인" 은 GCpilot 릴리스를 본다 (`UpdateManager`, `ModuleVersionChecker`).

## 서명 (처음 한 번)
모든 APK 는 같은 키로 서명해야 설치된 앱 위에 업데이트된다. GCpilot 저장소 → Settings → Secrets and variables →
Actions 에 예전 저장소와 같은 값으로 넣는다:
`REMOTE_HUD_KEYSTORE_BASE64`, `REMOTE_HUD_KEYSTORE_PASSWORD`, `REMOTE_HUD_KEY_ALIAS`, `REMOTE_HUD_KEY_PASSWORD`.
없으면 워크플로가 서명 단계에서 멈춘다 (릴리스는 그대로). HUD 앱 워크플로는 인증서 SHA-256 `8864e2b9…3c06` 인지도 확인한다.

## 빌드 번호
GitHub 의 실행 번호는 저장소마다 1 부터라, 워크플로가 1000 을 더한다 (`BUILD`): 모듈 versionCode `b1001` 부터,
HUD 앱 `101001` (`1.80-r1001`) 부터, GC 웹 앱 `1001` 부터. 예전 저장소 마지막 빌드(티맵 b72, 네이버 b153, 카카오 b118,
HUD r672, 이온 웹 3)보다 크므로 그대로 업데이트된다.

## 옮겨 올 때 (2026-12-06)
`import-old-releases.yml` 이 예전 저장소의 마지막 APK 를 같은 태그로 GCpilot 릴리스에 그대로 올린다 (같은 서명, 이미 있는
태그는 건드리지 않음). 이 APK 들은 아직 예전 저장소를 보고 업데이트를 확인하므로, GCpilot 에서 처음 빌드된 HUD 앱을 한 번 직접 설치하면 그 뒤로는 GCpilot 을 본다.
예전 저장소의 EON 쪽 파이썬 검사(내비 안내 해석 등)는 GC pilot 의 `s20/hud`, `s20/navi` 테스트가 대신한다.
