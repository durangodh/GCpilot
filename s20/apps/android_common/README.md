# 공용 소스 (`ai.comma.hudcommon`)

티맵·네이버·카카오 모듈이 같이 빌드하는 소스 (`app/build.gradle` 의 `srcDir("../../android_common/src")`).
여기를 바꾸면 네 워크플로(HUD 앱, 모듈 셋)가 모두 다시 빌드된다.

| 파일 | 하는 일 |
|---|---|
| `MusicSessionState.java` | 앱 안의 음악 정보 (활성으로 알리지 않은 세션 포함, 안내 음성 세션은 음악으로 안 봄) |
| `NaviNotice.java` | HUD 전용 안내(감속에는 안 씀)를 speed JSON 의 `notice` 로 붙임 |
| `NavigationForeground.java` | 내비 앱이 실제로 앞에 있는지 (가상 화면에서 다시 열린 경우 포함) |
| `ObjectDump.java` | 난독화된 내비 객체의 모든 필드를 한 줄로 (로그 분석용) |
| `RearCamera.java` | 후면 단속카메라 표시 찾기 (티맵·카카오) |
| `TollScan.java` | 톨게이트 통행료 필드 찾기 (세 모듈 공통) |
