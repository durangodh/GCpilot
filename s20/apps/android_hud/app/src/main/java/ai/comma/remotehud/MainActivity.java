package ai.comma.remotehud;

import android.app.Activity;
import android.app.ActivityOptions;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.net.Uri;
import android.view.Display;
import android.view.View;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.io.File;

/**
 * v0.13 변경점
 * 1) USB 연결로 실행된 경우에는 안내 표시 여부·알림 권한과 무관하게
 *    서비스만 시작하고 즉시 finish() 한다. → TMAP 전면 보호가 항상 동작.
 * 2) 서비스 시작을 알림 권한에서 분리한다. 알림 권한은 알림이 보이느냐만
 *    좌우하며, 포그라운드 서비스 자체는 권한 없이도 동작한다.
 */
public final class MainActivity extends Activity {

    private static final int NOTIFICATION_PERMISSION_REQUEST = 72;

    private static final int GREEN = Color.rgb(0, 208, 132);
    private static final int RED = Color.rgb(255, 92, 92);
    private static final int AMBER = Color.rgb(255, 193, 74);
    private static final int NAV_SELECTED = Color.rgb(76, 86, 96);
    private static final int NAV_UNSELECTED = Color.rgb(43, 50, 58);

    private Switch autoSwitch;
    private Switch usbHostRecoverySwitch;
    private Switch s20GpsSwitch;
    private TextView autoValue;
    private TextView eonValue;
    private TextView fpsValue;
    private TextView jpegValue;
    private TextView mapValue;
    private TextView permissionValue;
    private TextView gpsSourceValue;
    private Button rescanUsbButton;
    private TextView serviceValue;
    private Button startButton;
    private Button stopButton;
    private TextView usbValue;
    private Button noneButton, tmapButton, naverButton, kakaoButton;
    private TextView navValue;
    private Button updateButton;
    private Button moduleButton;
    private TextView moduleValue;
    private TextView updateValue;
    private TextView weatherValue;
    private TextView musicValue;
    private HudNaverMusic musicProbe;
    private File pendingUpdateApk;

    private final Handler handler = new Handler(Looper.getMainLooper());

    private final Runnable refreshTask = new Runnable() {
        @Override
        public void run() {
            refreshStatus();
            refreshObdStatus();
            handler.postDelayed(this, 500L);
        }
    };

    @Override
    public void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        AppPrefs.removeLegacyStaticMapSettings(this);

        // nMirrorOS may keep Remote HUD as its boot app after an APK update. Do
        // not leave this settings Activity covering the vehicle display: move
        // the last selected navigation app onto that display and close only
        // this Activity. The settings screen remains available on S9 display 0.
        if (Build.VERSION.SDK_INT >= 26 && getDisplay() != null
                && getDisplay().getDisplayId() != Display.DEFAULT_DISPLAY) {
            // 확실한 값(자기 자신이 그 디스플레이 위에서 실행 중)이므로,
            // 갭버튼처럼 창이 없는 경로가 dumpsys 탐지에 실패할 때 쓸 수 있게
            // 캐시해둔다.
            AppPrefs.setMirrorDisplayId(this, Display.DEFAULT_DISPLAY);
            int selected = AppPrefs.getNavApp(this);
            String packageName = selected == 0 ? null : selected == 2
                    ? "com.nhn.android.nmap" : selected == 3
                    ? "com.locnall.KimGiSa" : "com.skt.tmap.ku";
            Intent launch = packageName == null ? null
                    : getPackageManager().getLaunchIntentForPackage(packageName);
            boolean launchedHere = launch != null && launchNavigationOnCurrentDisplay(launch);
            startHudService(HudService.ACTION_SELECT_NAV, launchedHere);
            finish();
            return;
        }

        boolean fromUsbAttach =
                "android.hardware.usb.action.USB_DEVICE_ATTACHED".equals(getIntent().getAction());

        // --- v0.13: TMAP 전면 보호 -------------------------------------------
        // USB 연결로 깨어난 경우에는 화면을 절대 띄우지 않는다.
        // 조건을 모두 제거해 어떤 상태에서도 전면을 빼앗지 않도록 했다.
        if (fromUsbAttach) {
            AppPrefs.markGuideShown(this);
            // 이미 서비스가 실행 중이어도 새로 열거된 UsbDevice 로 즉시 다시
            // 잡도록 한다. "항상 열기"가 승인돼 있으면 화면을 띄우지 않고
            // 곧바로 권한을 이어받아 전송을 시작한다.
            startHudService(HudService.ACTION_RESCAN_USB);
            finish();
            return;
        }
        // ---------------------------------------------------------------------

        setContentView(buildUi());

        autoSwitch.setChecked(AppPrefs.isAutoStart(this));
        autoSwitch.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(CompoundButton buttonView, boolean checked) {
                onAutoStartChanged(buttonView, checked);
            }
        });
        startButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                requestSetupPermissionsThenStart();
            }
        });
        stopButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                stopService(new Intent(MainActivity.this, HudService.class));
            }
        });
        rescanUsbButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startHudService(HudService.ACTION_RESCAN_USB);
            }
        });
        usbHostRecoverySwitch.setChecked(AppPrefs.isUsbHostRecoveryEnabled(this));
        usbHostRecoverySwitch.setOnCheckedChangeListener((buttonView, checked) ->
                AppPrefs.setUsbHostRecoveryEnabled(this, checked));
        s20GpsSwitch.setChecked(AppPrefs.isS20GpsEnabled(this));
        s20GpsSwitch.setOnCheckedChangeListener((buttonView, checked) ->
                AppPrefs.setS20GpsEnabled(this, checked));
        if (AppPrefs.isAutoStart(this)) {
            startHudService();
        }
        if (!AppPrefs.wasGuideShown(this)) {
            showFirstRunGuide();
        }
    }

    private Runnable voiceRefresh;

    @Override
    protected void onResume() {
        super.onResume();
        if (voiceRefresh != null) voiceRefresh.run();
        if (moduleInstallerShown) {
            // 모듈 설치 화면에서 돌아왔다: 남은 모듈을 이어서 받는다.
            moduleInstallerShown = false;
            installNextModule();
        }
        if (AppPrefs.isAutoStart(this)) {
            startHudService();
        }
        // Settings can diagnose Naver even with the HUD output service stopped.
        if (musicProbe == null) {
            musicProbe = new HudNaverMusic(this);
            musicProbe.start();
        }
        handler.post(refreshTask);
    }

    @Override
    protected void onPause() {
        handler.removeCallbacks(refreshTask);
        if (musicProbe != null) musicProbe.stop();
        musicProbe = null;
        super.onPause();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == NOTIFICATION_PERMISSION_REQUEST) {
            startHudService();
        }
        if (requestCode == OBD_PERMISSION_REQUEST) {
            refreshObdStatus();
        }
    }

    /** The key typed in: checked, kept only in the app's private preferences. */
    private void saveKmaKey(String raw, String note) {
        String key = raw == null ? "" : raw.replace("\uFEFF", "").trim();
        if (!validKmaKey(key)) {
            throw new IllegalArgumentException("인증키 형식이 아닙니다.");
        }
        AppPrefs.setKmaApiKey(this, key);
        updateWeatherKeyStatus();
        startHudService();
        new AlertDialog.Builder(this)
                .setTitle("기상청 인증키")
                .setMessage("인증키를 폰 내부에 저장했습니다." + (note.isEmpty() ? "" : " " + note))
                .setPositiveButton("확인", null).show();
    }

    private static boolean validKmaKey(String key) {
        return key != null && key.length() >= 20 && key.length() <= 1024
                && key.matches("[A-Za-z0-9%+/_=\\-]+" );
    }

    private View buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.rgb(7, 11, 16));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(22), dp(20), dp(28));
        scroll.addView(root, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT));

        root.addView(text("S20Fe Remote HUD", 27.0f, Color.WHITE, Typeface.BOLD));

        View subtitle = text("v" + appVersionName()
                        + "  ·  외부 HUD / 9.7인치 0092 + 12.3인치 0123",
                14.0f, Color.rgb(145, 158, 171), Typeface.NORMAL);
        LinearLayout.LayoutParams subtitleParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        subtitleParams.setMargins(0, dp(3), 0, dp(18));
        root.addView(subtitle, subtitleParams);

        LinearLayout navCard = card();
        navCard.addView(text("내비게이션 선택", 18.0f, Color.WHITE, Typeface.BOLD));
        LinearLayout navRow = new LinearLayout(this);
        navRow.setOrientation(LinearLayout.HORIZONTAL);
        noneButton = button("선택 안 함", NAV_UNSELECTED);
        tmapButton = button("티맵", NAV_UNSELECTED);
        naverButton = button("네이버", NAV_UNSELECTED);
        kakaoButton = button("카카오", NAV_UNSELECTED);
        LinearLayout.LayoutParams noneParams = new LinearLayout.LayoutParams(0, dp(52), 1.0f);
        noneParams.setMargins(0, dp(10), dp(4), dp(8));
        LinearLayout.LayoutParams tmapParams = new LinearLayout.LayoutParams(0, dp(52), 1.0f);
        tmapParams.setMargins(dp(4), dp(10), dp(4), dp(8));
        LinearLayout.LayoutParams naverParams = new LinearLayout.LayoutParams(0, dp(52), 1.0f);
        naverParams.setMargins(dp(4), dp(10), dp(4), dp(8));
        LinearLayout.LayoutParams kakaoParams = new LinearLayout.LayoutParams(0, dp(52), 1.0f);
        kakaoParams.setMargins(dp(4), dp(10), 0, dp(8));
        navRow.addView(noneButton, noneParams);
        navRow.addView(tmapButton, tmapParams);
        navRow.addView(naverButton, naverParams);
        navRow.addView(kakaoButton, kakaoParams);
        navCard.addView(navRow);
        navValue = text("", 14.0f, Color.LTGRAY, Typeface.NORMAL);
        navCard.addView(navValue);
        noneButton.setOnClickListener(v -> selectNavApp(0));
        tmapButton.setOnClickListener(v -> selectNavApp(1));
        naverButton.setOnClickListener(v -> selectNavApp(2));
        kakaoButton.setOnClickListener(v -> selectNavApp(3));
        root.addView(navCard, cardParams());


        LinearLayout controlCard = card();
        controlCard.addView(text("서비스 제어", 18.0f, Color.WHITE, Typeface.BOLD));

        LinearLayout buttonRow = new LinearLayout(this);
        buttonRow.setOrientation(LinearLayout.HORIZONTAL);
        buttonRow.setPadding(0, dp(12), 0, 0);
        startButton = button("서비스 시작", GREEN);
        stopButton = button("서비스 중지", Color.rgb(168, 54, 64));
        LinearLayout.LayoutParams startParams = new LinearLayout.LayoutParams(0, dp(50), 1.0f);
        startParams.setMargins(0, 0, dp(6), 0);
        buttonRow.addView(startButton, startParams);
        LinearLayout.LayoutParams stopParams = new LinearLayout.LayoutParams(0, dp(50), 1.0f);
        stopParams.setMargins(dp(6), 0, 0, 0);
        buttonRow.addView(stopButton, stopParams);
        controlCard.addView(buttonRow);

        rescanUsbButton = button("외부 HUD USB 다시 검색", Color.rgb(40, 92, 132));
        LinearLayout.LayoutParams rescanParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48));
        rescanParams.setMargins(0, dp(10), 0, 0);
        controlCard.addView(rescanUsbButton, rescanParams);
        root.addView(controlCard, cardParams());

        LinearLayout statusCard = card();
        statusCard.addView(text("실시간 상태", 18.0f, Color.WHITE, Typeface.BOLD));
        serviceValue = addStatusRow(statusCard, "HUD 서비스");
        eonValue = addStatusRow(statusCard, "S20Fe 데이터  UDP 7210");
        mapValue = addStatusRow(statusCard, "지도 영상  TCP 7211");
        usbValue = addStatusRow(statusCard, "외부 HUD USB");
        fpsValue = addStatusRow(statusCard, "전송 FPS");
        jpegValue = addStatusRow(statusCard, "JPEG 전송");
        gpsSourceValue = addStatusRow(statusCard, "실제 GPS 수신 출처");
        Button gpsPermissionButton = button("GPS 출처 표시 권한 설정", Color.rgb(40, 92, 132));
        gpsPermissionButton.setOnClickListener(v -> {
            if (checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.ACCESS_FINE_LOCATION",
                        "android.permission.ACCESS_COARSE_LOCATION"}, 73);
            } else if (!GpsSourceMonitor.hasPermissions(this)) {
                new AlertDialog.Builder(this).setTitle("GPS 출처 표시")
                        .setMessage("내비가 실행 중일 때도 GPS 출처를 확인하려면 앱 권한에서 위치를 '항상 허용'으로 설정해 주세요. 정확한 위치도 켜 주세요. 위치를 저장하거나 전송하지 않습니다.")
                        .setPositiveButton("앱 설정 열기", (dialog, which) -> startActivity(
                                new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                        Uri.parse("package:" + getPackageName()))))
                        .setNegativeButton("취소", null).show();
            }
        });
        statusCard.addView(gpsPermissionButton);
        root.addView(statusCard, cardParams());

        LinearLayout weatherCard = card();
        weatherCard.addView(text("기상청 날씨 · 에어코리아", 18.0f, Color.WHITE, Typeface.BOLD));
        weatherValue = text("", 14.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        LinearLayout.LayoutParams weatherStatusParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        weatherStatusParams.setMargins(0, dp(10), 0, dp(10));
        weatherCard.addView(weatherValue, weatherStatusParams);
        // 직접 입력(2026-12-14 요청): 파일 선택·클립보드 붙여넣기 버튼 대신 입력 칸 + 저장
        EditText weatherKeyInput = new EditText(this);
        weatherKeyInput.setHint("data.go.kr 일반 인증키(Decoding) 입력");
        weatherKeyInput.setSingleLine(true);
        weatherKeyInput.setTextColor(Color.WHITE);
        weatherKeyInput.setHintTextColor(Color.rgb(120, 130, 140));
        // 보이는 글자(오타 확인), 자동완성·학습 없음
        weatherKeyInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD);
        weatherCard.addView(weatherKeyInput, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        LinearLayout weatherButtons = new LinearLayout(this);
        weatherButtons.setOrientation(LinearLayout.HORIZONTAL);
        Button saveWeatherKey = button("키 저장", Color.rgb(40, 92, 132));
        saveWeatherKey.setOnClickListener(v -> {
            try {
                saveKmaKey(weatherKeyInput.getText().toString(), "");
                weatherKeyInput.setText("");
            } catch (Throwable t) {
                new AlertDialog.Builder(this).setTitle("인증키 저장 실패")
                        .setMessage(t.getMessage() == null ? "입력한 키를 확인해 주세요." : t.getMessage())
                        .setPositiveButton("확인", null).show();
            }
        });
        Button clearWeatherKey = button("키 삭제", Color.rgb(168, 54, 64));
        clearWeatherKey.setOnClickListener(v -> new AlertDialog.Builder(this)
                .setTitle("기상청 인증키 삭제")
                .setMessage("저장된 키를 삭제할까요? 삭제하면 날씨 칸은 표시되지 않습니다.")
                .setPositiveButton("삭제", (dialog, which) -> {
                    AppPrefs.setKmaApiKey(this, "");
                    updateWeatherKeyStatus();
                }).setNegativeButton("취소", null).show());
        LinearLayout.LayoutParams saveParams = new LinearLayout.LayoutParams(0, dp(48), 2f);
        saveParams.setMargins(0, dp(8), dp(5), 0);
        weatherButtons.addView(saveWeatherKey, saveParams);
        LinearLayout.LayoutParams clearParams = new LinearLayout.LayoutParams(0, dp(48), 1f);
        clearParams.setMargins(dp(5), dp(8), 0, 0);
        weatherButtons.addView(clearWeatherKey, clearParams);
        weatherCard.addView(weatherButtons);
        root.addView(weatherCard, cardParams());
        updateWeatherKeyStatus();
        root.addView(buildVoiceCard(), cardParams());
        root.addView(buildObdCard(), cardParams());

        LinearLayout autoCard = card();
        autoCard.addView(text("자동실행", 18.0f, Color.WHITE, Typeface.BOLD));
        LinearLayout autoRow = new LinearLayout(this);
        autoRow.setOrientation(LinearLayout.HORIZONTAL);
        autoRow.setGravity(android.view.Gravity.CENTER_VERTICAL);
        autoRow.setPadding(0, dp(10), 0, 0);
        autoValue = text("부팅·USB 연결·앱 실행 시 시작",
                15.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        autoRow.addView(autoValue, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f));
        autoSwitch = new Switch(this);
        autoRow.addView(autoSwitch);
        autoCard.addView(autoRow);

        LinearLayout usbHostRow = new LinearLayout(this);
        usbHostRow.setOrientation(LinearLayout.HORIZONTAL);
        usbHostRow.setGravity(android.view.Gravity.CENTER_VERTICAL);
        usbHostRow.setPadding(0, dp(12), 0, 0);
        usbHostRow.addView(text("전원형 OTG 부팅 시 USB 호스트 자동 복구", 15.0f,
                        Color.rgb(190, 200, 210), Typeface.NORMAL),
                new LinearLayout.LayoutParams(0,
                        LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f));
        usbHostRecoverySwitch = new Switch(this);
        usbHostRow.addView(usbHostRecoverySwitch);
        autoCard.addView(usbHostRow);

        // S20 GPS -> nMirror's vehicle GPS input (NmirrorGpsHook, needs this app on in LSPosed for nMirror)
        LinearLayout s20GpsRow = new LinearLayout(this);
        s20GpsRow.setOrientation(LinearLayout.HORIZONTAL);
        s20GpsRow.setGravity(android.view.Gravity.CENTER_VERTICAL);
        s20GpsRow.setPadding(0, dp(12), 0, 0);
        s20GpsRow.addView(text("S20 GPS 를 내비에 사용 (LSPosed 에서 이 앱을 엔미러에 켜기)", 15.0f,
                        Color.rgb(190, 200, 210), Typeface.NORMAL),
                new LinearLayout.LayoutParams(0,
                        LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f));
        s20GpsSwitch = new Switch(this);
        s20GpsRow.addView(s20GpsSwitch);
        autoCard.addView(s20GpsRow);
        root.addView(autoCard, cardParams());

        LinearLayout permissionCard = card();
        permissionCard.addView(text("알림 권한", 18.0f, Color.WHITE, Typeface.BOLD));
        permissionValue = text(
                "알림을 누르면 이 설정 화면을 다시 열 수 있습니다. 외부 HUD USB 권한은 루트로 자동 설정됩니다.",
                15.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        permissionValue.setLineSpacing(0.0f, 1.18f);
        LinearLayout.LayoutParams permissionParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        permissionParams.setMargins(0, dp(10), 0, dp(10));
        permissionCard.addView(permissionValue, permissionParams);

        Button permissionButton = button("알림 권한 확인", Color.rgb(40, 92, 132));
        permissionButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openNotificationPermission();
            }
        });
        permissionCard.addView(permissionButton, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48)));

        root.addView(permissionCard, cardParams());

        LinearLayout musicCard = card();
        musicCard.addView(text("HUD 음악 정보", 18.0f, Color.WHITE, Typeface.BOLD));
        musicCard.addView(text(
                "벅스·스포티파이 앱은 이 폰의 알림 접근에서 'S20Fe HUD 음악 정보'를 허용하세요. 네이버 내부 벅스는 음악 연동이 추가된 Naver HUD 모듈도 설치하고 네이버지도를 완전히 종료 후 다시 실행해야 합니다.",
                15.0f, Color.rgb(190, 200, 210), Typeface.NORMAL));
        Button musicAccessButton = button("음악 정보 접근 설정", Color.rgb(40, 92, 132));
        musicAccessButton.setOnClickListener(v ->
                startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)));
        musicCard.addView(musicAccessButton);
        musicValue = text(HudNaverMusic.status(), 15.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        musicCard.addView(musicValue);
        root.addView(musicCard, cardParams());

        LinearLayout updateCard = card();
        updateCard.addView(text("앱 업데이트", 18.0f, Color.WHITE, Typeface.BOLD));
        updateValue = text("현재 버전: " + appVersionName(), 14.0f,
                Color.rgb(190, 200, 210), Typeface.NORMAL);
        LinearLayout.LayoutParams updateStatusParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        updateStatusParams.setMargins(0, dp(10), 0, dp(10));
        updateCard.addView(updateValue, updateStatusParams);
        updateButton = button("업데이트 확인", Color.rgb(40, 92, 132));
        updateButton.setOnClickListener(v -> checkForUpdate());
        updateCard.addView(updateButton, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48)));
        // 네비 모듈 APK 는 열면 같은 버전이어도 설치 화면이 "업데이트"를 띄우므로
        // 받기 전에 여기서 최신인지 확인한다.
        moduleValue = text("네비 모듈(티맵·네이버·카카오)이 최신인지 확인합니다.", 14.0f,
                Color.rgb(190, 200, 210), Typeface.NORMAL);
        LinearLayout.LayoutParams moduleStatusParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        moduleStatusParams.setMargins(0, dp(14), 0, dp(10));
        updateCard.addView(moduleValue, moduleStatusParams);
        moduleButton = button("네비 모듈 버전 확인", Color.rgb(40, 92, 132));
        moduleButton.setOnClickListener(v -> checkModules());
        updateCard.addView(moduleButton, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48)));
        root.addView(updateCard, cardParams());

        TextView footer = text(
                "외부 TURZX HUD 전용입니다. 원본 1920×462 UI 를 그대로 패널로 보냅니다.",
                13.0f, Color.rgb(120, 135, 149), Typeface.NORMAL);
        footer.setGravity(android.view.Gravity.CENTER);
        root.addView(footer);

        return scroll;
    }

    private void updateWeatherKeyStatus() {
        if (weatherValue == null) return;
        boolean configured = !AppPrefs.getKmaApiKey(this).isEmpty();
        weatherValue.setText(configured
                ? "인증키 저장됨 · 날씨는 기상청, 미세먼지는 에어코리아에서 조회합니다."
                : "인증키 없음 · data.go.kr 의 일반 인증키(Decoding)를 아래 칸에 입력하고 저장해 주세요.");
        weatherValue.setTextColor(configured ? GREEN : AMBER);
    }

    private void checkForUpdate() {
        updateButton.setEnabled(false);
        pendingUpdateApk = null;
        new UpdateManager(this).check(new UpdateManager.Callback() {
            @Override
            public void onProgress(String message) {
                updateValue.setText(message);
            }

            @Override
            public void onNoUpdate(String message) {
                updateButton.setEnabled(true);
                updateValue.setText(message + "\n현재 버전: " + appVersionName());
            }

            @Override
            public void onUpdateReady(String versionName, File apk) {
                updateButton.setEnabled(true);
                pendingUpdateApk = apk;
                updateValue.setText("새 버전 " + versionName + " 다운로드 및 서명 확인 완료");
                new AlertDialog.Builder(MainActivity.this)
                        .setTitle("HUD 앱 업데이트")
                        .setMessage("새 버전 " + versionName
                                + "의 패키지명과 서명이 확인되었습니다. 업데이트할까요?")
                        .setPositiveButton("업데이트", (dialog, which) -> installPendingUpdate())
                        .setNegativeButton("나중에", null)
                        .show();
            }

            @Override
            public void onError(String message) {
                updateButton.setEnabled(true);
                updateValue.setText(message);
            }
        });
    }

    private void checkModules() {
        moduleButton.setEnabled(false);
        moduleValue.setText("GitHub에서 네비 모듈 최신 버전을 확인하는 중…");
        new ModuleVersionChecker(this).check(results -> {
            moduleButton.setEnabled(true);
            StringBuilder text = new StringBuilder();
            List<ModuleVersionChecker.Result> outdated = new ArrayList<>();
            for (ModuleVersionChecker.Result r : results) {
                if (text.length() > 0) text.append('\n');
                text.append(r.module.label).append(": ").append(r.status);
                if (r.downloadUrl != null) outdated.add(r);
            }
            moduleValue.setText(text);
            if (outdated.isEmpty()) {
                new AlertDialog.Builder(this)
                        .setTitle("네비 모듈")
                        .setMessage("설치된 네비 모듈이 모두 최신 버전입니다.\n다시 받을 필요가 없습니다.")
                        .setPositiveButton("확인", null)
                        .show();
                return;
            }
            String[] items = new String[outdated.size()];
            for (int i = 0; i < items.length; i++) {
                items[i] = outdated.get(i).module.label + " 업데이트 — " + outdated.get(i).status;
            }
            new AlertDialog.Builder(this)
                    .setTitle("새 버전이 있는 네비 모듈")
                    .setItems(items, (dialog, which) -> {
                        moduleQueue.clear();
                        moduleQueue.add(outdated.get(which));
                        installNextModule();
                    })
                    .setPositiveButton("모두 업데이트", (dialog, which) -> {
                        moduleQueue.clear();
                        moduleQueue.addAll(outdated);
                        installNextModule();
                    })
                    .setNegativeButton("닫기", null)
                    .show();
        });
    }

    // 네비 모듈 업데이트: HUD 앱 업데이트처럼 앱 안에서 받아 패키지명·서명을 확인하고 설치 화면을
    // 띄운다(릴리스 페이지에 들어갈 필요 없음). 여러 개면 설치 화면에서 돌아올 때 다음 것을 받는다.
    private final List<ModuleVersionChecker.Result> moduleQueue = new ArrayList<>();
    private boolean moduleInstallerShown;
    private final List<String> updatedModules = new ArrayList<>();

    private void installNextModule() {
        if (moduleQueue.isEmpty()) {
            moduleInstallerShown = false;
            if (!updatedModules.isEmpty()) {
                new AlertDialog.Builder(this)
                        .setTitle("네비 모듈 업데이트")
                        .setMessage(String.join(", ", updatedModules) + " 설치 화면을 띄웠습니다.\n"
                                + "설치했다면 해당 네비 앱을 강제 종료한 뒤 다시 켜야 새 모듈이 적용됩니다.")
                        .setPositiveButton("확인", null)
                        .show();
                updatedModules.clear();
            }
            return;
        }
        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
            moduleQueue.clear();
            new AlertDialog.Builder(this)
                    .setTitle("앱 설치 권한 필요")
                    .setMessage("처음 한 번만 S20Fe Remote HUD의 ‘이 출처 허용’을 켠 뒤 다시 눌러 주세요.")
                    .setPositiveButton("설정 열기", (dialog, which) -> startActivity(
                            new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.parse("package:" + getPackageName()))))
                    .setNegativeButton("취소", null)
                    .show();
            return;
        }
        ModuleVersionChecker.Result next = moduleQueue.remove(0);
        moduleButton.setEnabled(false);
        new UpdateManager(this).downloadModule(next.downloadUrl, next.module.packageName,
                new UpdateManager.ModuleCallback() {
                    @Override
                    public void onProgress(String message) {
                        moduleValue.setText(next.module.label + ": " + message);
                    }

                    @Override
                    public void onReady(File apk) {
                        moduleButton.setEnabled(true);
                        moduleValue.setText(next.module.label + ": 서명 확인 완료, 설치 화면을 엽니다");
                        updatedModules.add(next.module.label);
                        moduleInstallerShown = true;
                        new UpdateManager(MainActivity.this).launchInstaller(apk);
                    }

                    @Override
                    public void onError(String message) {
                        moduleButton.setEnabled(true);
                        moduleValue.setText(next.module.label + ": " + message);
                        installNextModule();
                    }
                });
    }

    private void installPendingUpdate() {
        if (pendingUpdateApk == null || !pendingUpdateApk.isFile()) {
            updateValue.setText("다운로드한 업데이트 파일이 없습니다.");
            return;
        }
        if (Build.VERSION.SDK_INT >= 26
                && !getPackageManager().canRequestPackageInstalls()) {
            updateValue.setText("‘이 출처 허용’을 켠 뒤 업데이트 버튼을 다시 누르세요.");
            new AlertDialog.Builder(this)
                    .setTitle("앱 설치 권한 필요")
                    .setMessage("처음 한 번만 S20Fe Remote HUD의 ‘이 출처 허용’을 켜 주세요.")
                    .setPositiveButton("설정 열기", (dialog, which) -> startActivity(
                            new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.parse("package:" + getPackageName()))))
                    .setNegativeButton("취소", null)
                    .show();
            return;
        }
        new UpdateManager(this).launchInstaller(pendingUpdateApk);
    }

    private void selectNavApp(int app) {
        if (app == 0) {
            AppPrefs.requestNavApp(this, 0);
            startHudService(HudService.ACTION_SELECT_NAV, false);
            refreshStatus();
            return;
        }
        String packageName = app == 2 ? "com.nhn.android.nmap"
                : app == 3 ? "com.locnall.KimGiSa" : "com.skt.tmap.ku";
        Intent launch = getPackageManager().getLaunchIntentForPackage(packageName);
        if (launch == null) {
            String missing = app == 2 ? "네이버지도를" : app == 3 ? "카카오내비를" : "티맵을";
            new AlertDialog.Builder(this).setMessage(missing + " 먼저 설치해 주세요.")
                    .setPositiveButton("확인", null).show();
            return;
        }
        AppPrefs.requestNavApp(this, app);
        // 이 버튼은 설정값만 바꾸는 버튼이 아니다. 현재 MainActivity가 보이는
        // S9/nMirror 디스플레이에 선택한 내비 Activity를 직접 띄운다. 서비스의
        // 백그라운드 `am start`는 기본 디스플레이로 빠질 수 있어 대체할 수 없다.
        boolean launchedHere = launchNavigationOnCurrentDisplay(launch);
        startHudService(HudService.ACTION_SELECT_NAV, launchedHere);
        refreshStatus();
    }

    private boolean launchNavigationOnCurrentDisplay(Intent launch) {
        try {
            launch.addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
            if (Build.VERSION.SDK_INT >= 26 && getDisplay() != null) {
                AppPrefs.setMirrorDisplayId(this, Display.DEFAULT_DISPLAY);
                ActivityOptions options = ActivityOptions.makeBasic();
                options.setLaunchDisplayId(Display.DEFAULT_DISPLAY);
                startActivity(launch, options.toBundle());
            } else {
                startActivity(launch);
            }
            return true;
        } catch (RuntimeException first) {
            try {
                // 일부 ROM이 launchDisplayId를 막으면 일반 Activity 실행으로 복구한다.
                startActivity(launch);
                return true;
            } catch (RuntimeException ignored) {
                return false;
            }
        }
    }

    private void refreshStatus() {
        if (musicValue != null) musicValue.setText(HudNaverMusic.status());
        if (gpsSourceValue != null) gpsSourceValue.setText(HudService.gpsSourceLabel());
        HudService.StatusSnapshot s = HudService.getStatusSnapshot();
        int navApp = AppPrefs.getNavApp(this);
        noneButton.setText(navApp == 0 ? "✓ 선택 안 함" : "선택 안 함");
        tmapButton.setText(navApp == 1 ? "✓ 티맵" : "티맵");
        naverButton.setText(navApp == 2 ? "✓ 네이버" : "네이버");
        kakaoButton.setText(navApp == 3 ? "✓ 카카오" : "카카오");
        noneButton.setBackgroundColor(navApp == 0 ? NAV_SELECTED : NAV_UNSELECTED);
        tmapButton.setBackgroundColor(navApp == 1 ? NAV_SELECTED : NAV_UNSELECTED);
        naverButton.setBackgroundColor(navApp == 2 ? NAV_SELECTED : NAV_UNSELECTED);
        kakaoButton.setBackgroundColor(navApp == 3 ? NAV_SELECTED : NAV_UNSELECTED);
        noneButton.setTextColor(navApp == 0 ? Color.WHITE : Color.LTGRAY);
        tmapButton.setTextColor(navApp == 1 ? Color.WHITE : Color.LTGRAY);
        naverButton.setTextColor(navApp == 2 ? Color.WHITE : Color.LTGRAY);
        kakaoButton.setTextColor(navApp == 3 ? Color.WHITE : Color.LTGRAY);
        boolean pending = !AppPrefs.pendingNavRequest(this).isEmpty();
        navValue.setText(pending ? (s.eonConnected ?
                (HudService.navSelectionSupported ? "S20Fe에 선택 반영 중…" : "S20Fe 코드 업데이트 후 선택이 반영됩니다.") :
                "S20Fe 연결 후 선택이 반영됩니다.") : (navApp == 0
                ? "자동으로 실행할 내비게이션이 없습니다."
                : "S20Fe와 연결되면 선택한 내비를 함께 사용합니다."));

        setStatus(serviceValue, s.running ? "실행 중" : "중지됨", s.running ? GREEN : RED);
        String eonStatus;
        int eonColor;
        if (s.eonConnected) {
            eonStatus = "연결됨 · " + s.eonAddress + " · " + s.udpLastRawBytes + "B";
            eonColor = GREEN;
        } else if (s.udpRawPacketRecent) {
            eonStatus = "원시 패킷 " + s.udpLastRawBytes + "B · "
                    + (s.udpReceiverError.length() == 0 ? "JSON 처리 대기" : s.udpReceiverError);
            eonColor = RED;
        } else if (s.udpReceiverBound) {
            eonStatus = "데이터 대기 · UDP 포트 정상";
            eonColor = AMBER;
        } else {
            eonStatus = "UDP 포트 오류"
                    + (s.udpReceiverError.length() == 0 ? "" : " · " + s.udpReceiverError);
            eonColor = RED;
        }
        setStatus(eonValue, eonStatus, eonColor);
        setStatus(mapValue, s.mapConnected ? "연결됨" : "영상 대기", s.mapConnected ? GREEN : AMBER);
        setStatus(usbValue, s.usbStatus,
                s.usbConnected ? GREEN : (s.usbError ? RED : AMBER));
        setStatus(fpsValue,
                String.format(Locale.US, "%.1f fps", s.fps),
                s.fps > 0.1f ? GREEN : Color.LTGRAY);
        setStatus(jpegValue,
                s.lastJpegBytes > 0
                        ? String.format(Locale.US, "전송 중 · %.1f KB", s.lastJpegBytes / 1024.0f)
                        : "전송 대기",
                s.lastJpegBytes > 0 ? GREEN : AMBER);

        autoValue.setText(AppPrefs.isAutoStart(this)
                ? "부팅·USB 연결·앱 실행 시 시작"
                : "수동 시작만 사용");

        startButton.setEnabled(!s.running);
        stopButton.setEnabled(s.running);
        rescanUsbButton.setEnabled(s.running);

        boolean notifyGranted = Build.VERSION.SDK_INT < 33
                || checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                == PackageManager.PERMISSION_GRANTED;
        String notificationStatus = notifyGranted
                ? "알림 권한: 허용됨"
                : "알림 권한: 미허용 (서비스는 동작하지만 알림이 보이지 않습니다)";
        permissionValue.setText(notificationStatus
                + "\nUSB 권한: 루트 자동 설정 (승인 팝업 없음)");
    }

    private void onAutoStartChanged(CompoundButton buttonView, boolean checked) {
        AppPrefs.setAutoStart(this, checked);
        refreshStatus();
    }

    private void showFirstRunGuide() {
        new AlertDialog.Builder(this)
                .setTitle("최초 실행 안내")
                .setMessage("1. 알림 권한을 허용합니다.\n\n"
                        + "2. 외부 HUD 를 연결합니다. USB 권한은 루트로 자동 설정됩니다.\n\n"
                        + "3. 앱 상단에서 티맵/네이버/카카오를 선택할 수 있습니다. 선택은 S20Fe에도 반영됩니다.\n\n"
                        + "S20Fe와 " + HudService.PHONE_NAME + "은 같은 네트워크에서 UDP 7210 / TCP 7211 통신이 가능해야 합니다.")
                .setPositiveButton("권한 확인", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface dialog, int which) {
                        AppPrefs.markGuideShown(MainActivity.this);
                        requestSetupPermissionsThenStart();
                    }
                })
                .setNegativeButton("나중에", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface dialog, int which) {
                        AppPrefs.markGuideShown(MainActivity.this);
                    }
                })
                .setCancelable(false)
                .show();
    }

    private void startHudService() {
        startHudService(null);
    }

    private void startHudService(String action) {
        startHudService(action, false);
    }

    private void startHudService(String action, boolean navigationLaunchedHere) {
        try {
            Intent service = new Intent(this, HudService.class);
            if (action != null) {
                service.setAction(action);
            }
            if (navigationLaunchedHere) {
                service.putExtra(HudService.EXTRA_NAV_FOREGROUND_LAUNCHED, true);
            }
            startForegroundService(service);
        } catch (Exception ignored) {
        }
    }

    private void openNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(
                    new String[]{"android.permission.POST_NOTIFICATIONS"},
                    NOTIFICATION_PERMISSION_REQUEST);
        } else {
            startActivity(new Intent("android.settings.APP_NOTIFICATION_SETTINGS")
                    .putExtra("android.provider.extra.APP_PACKAGE", getPackageName()));
        }
    }

    private void requestSetupPermissionsThenStart() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(
                    new String[]{"android.permission.POST_NOTIFICATIONS"},
                    NOTIFICATION_PERMISSION_REQUEST);
            startHudService();
        } else {
            startHudService();
        }
    }

    private String appVersionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception ignored) {
            return "?";
        }
    }

    /** 리모컨 음성 비서: Claude API 키, 마이크 권한, 답변 읽기. */
    private static final int OBD_PERMISSION_REQUEST = 74;
    private TextView obdStatus;

    private boolean hasBluetoothPermission() {
        return Build.VERSION.SDK_INT < 31
                || checkSelfPermission("android.permission.BLUETOOTH_CONNECT") == PackageManager.PERMISSION_GRANTED;
    }

    /** OBD 박스: ELM327 블루투스 권한과 동글 고르기. 값은 HUD 의 GPS 표시와 정보 박스 사이에 뜬다. */
    private LinearLayout buildObdCard() {
        LinearLayout obdCard = card();
        obdCard.addView(text("OBD (ELM327 블루투스)", 18.0f, Color.WHITE, Typeface.BOLD));
        obdStatus = text("", 14.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        obdStatus.setLineSpacing(0.0f, 1.18f);
        LinearLayout.LayoutParams statusParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        statusParams.setMargins(0, dp(10), 0, dp(10));
        obdCard.addView(obdStatus, statusParams);
        Button permissionButton = button("블루투스 권한 허용", Color.rgb(40, 92, 132));
        permissionButton.setOnClickListener(v -> {
            if (!hasBluetoothPermission()) {
                requestPermissions(new String[]{"android.permission.BLUETOOTH_CONNECT"}, OBD_PERMISSION_REQUEST);
            } else {
                refreshObdStatus();
            }
        });
        obdCard.addView(permissionButton);
        Button deviceButton = button("OBD 동글 고르기", Color.rgb(40, 92, 132));
        deviceButton.setOnClickListener(v -> chooseObdDevice());
        LinearLayout.LayoutParams deviceParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        deviceParams.setMargins(0, dp(10), 0, 0);
        obdCard.addView(deviceButton, deviceParams);
        // 고장코드: 엔진·배기(표준 OBD) 코드만. 지우기는 차가 서 있을 때만, 한 번 더 확인.
        dtcStatus = text("", 14.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        dtcStatus.setLineSpacing(0.0f, 1.18f);
        LinearLayout.LayoutParams dtcParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        dtcParams.setMargins(0, dp(14), 0, dp(6));
        obdCard.addView(dtcStatus, dtcParams);
        Button readButton = button("고장코드 읽기", Color.rgb(40, 92, 132));
        readButton.setOnClickListener(v -> startDtc(false));
        obdCard.addView(readButton);
        Button clearButton = button("고장코드 지우기", Color.rgb(150, 60, 50));
        clearButton.setOnClickListener(v -> new AlertDialog.Builder(this).setTitle("고장코드 지우기")
                .setMessage("엔진·배기 쪽 고장코드와 엔진 경고등을 지웁니다(에어백·ABS 등은 지우지 못해요)."
                        + "\n\n고장 당시 기록과 배출가스 자기진단 상태도 함께 지워져, 한동안 주행해야 다시 채워집니다."
                        + " 원인이 남아 있으면 코드는 다시 뜹니다. 먼저 '고장코드 읽기'로 코드를 확인하세요."
                        + "\n\n차가 서 있을 때만 보냅니다. 시동을 끄고 키만 켠(ON) 상태가 가장 확실합니다.")
                .setPositiveButton("지우기", (dialog, which) -> startDtc(true))
                .setNegativeButton("취소", null).show());
        LinearLayout.LayoutParams clearParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        clearParams.setMargins(0, dp(10), 0, 0);
        obdCard.addView(clearButton, clearParams);
        refreshObdStatus();
        return obdCard;
    }

    private TextView dtcStatus;
    private int dtcWaitSeq;
    private long dtcWaitUntil;

    private void startDtc(boolean clear) {
        ObdReader reader = HudService.obdReader();
        ObdReader.Snapshot snap = reader != null ? reader.snapshot() : null;
        if (snap == null || snap.state != ObdReader.STATE_CONNECTED) {
            dtcStatus.setText("OBD 가 연결돼 있지 않아요. HUD 가 켜져 있고 박스에 초록 점이 보일 때 다시 눌러 주세요.");
            return;
        }
        dtcWaitSeq = reader.requestDtc(clear);
        dtcWaitUntil = android.os.SystemClock.elapsedRealtime() + 25_000L;
        dtcStatus.setText(clear ? "지우는 중..." : "읽는 중...");
        handler.postDelayed(this::pollDtc, 500L);
    }

    private void pollDtc() {
        ObdReader reader = HudService.obdReader();
        ObdReader.DtcResult result = reader != null ? reader.dtcResult() : null;
        if (result != null && result.seq == dtcWaitSeq) {
            dtcStatus.setText(result.message + "\n저장된 코드: " + dtcText(result.stored)
                    + "\n대기 중인 코드: " + dtcText(result.pending));
            return;
        }
        if (android.os.SystemClock.elapsedRealtime() > dtcWaitUntil) {
            dtcStatus.setText("동글이 답하지 않았어요. 잠시 뒤 다시 눌러 주세요.");
            return;
        }
        handler.postDelayed(this::pollDtc, 500L);
    }

    private static String dtcText(List<String> codes) {
        if (codes == null) return "읽지 못함";
        return codes.isEmpty() ? "없음" : String.join(", ", codes);
    }

    private void refreshObdStatus() {
        if (obdStatus == null) return;
        boolean permission = hasBluetoothPermission();
        String device = "권한을 먼저 허용하세요";
        if (permission) {
            android.bluetooth.BluetoothDevice found = ObdReader.findDevice(this);
            String chosen = AppPrefs.getObdAddress(this);
            if (found != null) {
                String name = found.getName() != null ? found.getName() : found.getAddress();
                device = name + (chosen.isEmpty() ? " (자동)" : " (고름)");
            } else {
                device = "못 찾음 - 동글을 먼저 페어링하세요";
            }
        }
        ObdReader.Snapshot snap = HudService.obdSnapshot();
        String link = "HUD 꺼짐";
        if (snap != null) {
            switch (snap.state) {
                case ObdReader.STATE_CONNECTED: link = "연결됨"; break;
                case ObdReader.STATE_CONNECTING: link = "연결 중"; break;
                case ObdReader.STATE_NO_ECU: link = "동글 연결, 차 응답 없음(시동 확인)"; break;
                case ObdReader.STATE_NO_PERMISSION: link = "권한 필요"; break;
                case ObdReader.STATE_NO_DEVICE: link = "동글 못 찾음"; break;
                default: link = "대기"; break;
            }
        }
        String support = "";
        if (snap != null && snap.supported != 0L) {
            // 차가 지원한다고 답한 항목(없으면 HUD 에 "--")
            int[] pids = {0x05, 0x0F, 0x04, 0x0E, 0x10, 0x0B, 0x0C, 0x0D};
            String[] names = {"냉각수", "흡기", "부하", "점화", "공기량", "흡기압", "회전수", "속도"};
            StringBuilder sb = new StringBuilder("\n차가 지원: ");
            for (int i = 0; i < pids.length; i++) {
                if (i > 0) sb.append(", ");
                sb.append(names[i]).append(ObdPid.supports(snap.supported, pids[i]) ? " O" : " X");
            }
            support = sb.toString();
        }
        obdStatus.setText("블루투스 권한: " + (permission ? "허용" : "미허용") + "\n동글: " + device
                + "\n상태: " + link + support
                + "\n폰 블루투스 설정에서 동글을 먼저 페어링하세요(PIN 1234 또는 0000)."
                + "\n동글은 한 번에 앱 하나만 연결돼요. 다른 OBD 앱은 꺼 두세요."
                + "\n값은 읽기만 하고, 차에 보내는 명령은 아래 '고장코드 지우기' 하나뿐이에요.");
    }

    private void chooseObdDevice() {
        if (!hasBluetoothPermission()) {
            requestPermissions(new String[]{"android.permission.BLUETOOTH_CONNECT"}, OBD_PERMISSION_REQUEST);
            return;
        }
        android.bluetooth.BluetoothManager manager =
                (android.bluetooth.BluetoothManager) getSystemService(BLUETOOTH_SERVICE);
        android.bluetooth.BluetoothAdapter adapter = manager != null ? manager.getAdapter() : null;
        List<String> labels = new ArrayList<>();
        List<String> addresses = new ArrayList<>();
        labels.add("자동 (이름으로 찾기)");
        addresses.add("");
        try {
            if (adapter != null && adapter.getBondedDevices() != null) {
                for (android.bluetooth.BluetoothDevice device : adapter.getBondedDevices()) {
                    String name = device.getName() != null ? device.getName() : "(이름 없음)";
                    labels.add(name + "  " + device.getAddress());
                    addresses.add(device.getAddress());
                }
            }
        } catch (SecurityException ignored) {
        }
        new AlertDialog.Builder(this).setTitle("OBD 동글")
                .setItems(labels.toArray(new String[0]), (dialog, which) -> {
                    AppPrefs.setObdAddress(this, addresses.get(which));
                    refreshObdStatus();
                })
                .setNegativeButton("취소", null).show();
    }

    private LinearLayout buildVoiceCard() {
        LinearLayout voiceCard = card();
        voiceCard.addView(text("음성 비서", 18.0f, Color.WHITE, Typeface.BOLD));
        Button voiceButton = button("음성 명령 / 확인", Color.rgb(40, 92, 132));
        voiceButton.setOnClickListener(v -> {
            if (!HudService.pressVoiceButton()) {
                android.widget.Toast.makeText(this, "먼저 HUD 연결을 시작하세요.", android.widget.Toast.LENGTH_SHORT).show();
            }
        });
        voiceCard.addView(voiceButton);
        TextView voiceStatus = text("", 14.0f, Color.rgb(190, 200, 210), Typeface.NORMAL);
        voiceStatus.setLineSpacing(0.0f, 1.18f);
        LinearLayout.LayoutParams statusParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        statusParams.setMargins(0, dp(10), 0, dp(10));
        voiceCard.addView(voiceStatus, statusParams);
        Runnable refresh = () -> {
            boolean hasKey = !AppPrefs.getClaudeApiKey(this).isEmpty();
            boolean hasKakao = !AppPrefs.getKakaoRestKey(this).isEmpty();
            boolean mic = checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED;
            voiceStatus.setText("Claude API 키(선택): " + (hasKey ? "저장됨" : "없음") + "   마이크: " + (mic ? "허용" : "미허용")
                    + "\n카카오 REST 키(목적지 바로 안내): " + (hasKakao ? "저장됨" : "없음 → 내비 음성창으로 대신")
                    + "\nOpenAI 키(엔미러 AI 음성인식): " + (AppPrefs.getOpenAiKey(this).isEmpty() ? "없음 → 내장 모델로 대신" : "저장됨")
                    + "\n최근 음성인식: " + (CloudSpeech.status.isEmpty() ? "GPT로 온 녹음 없음" : CloudSpeech.status)
                    + "\nS20Fe 리모컨 버튼 설정에서 '음성 비서 (AI)'를 버튼에 배정하세요."
                    + "\n직접 명령 예: 최저 크루즈 속도 얼마야? / 조향비 설정 찾아줘"
                    + "\n설정값 변경은 음성 버튼을 다시 눌러 확인하세요. 주행 중에는 크루즈·종방향 설정만 변경됩니다.");
        };
        voiceRefresh = refresh;
        refresh.run();
        EditText keyInput = new EditText(this);
        keyInput.setHint("sk-ant-... 붙여넣기");
        keyInput.setSingleLine(true);
        keyInput.setTextColor(Color.WHITE);
        keyInput.setHintTextColor(Color.rgb(120, 130, 140));
        keyInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        voiceCard.addView(keyInput, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        EditText workspaceInput = new EditText(this);
        workspaceInput.setHint("워크스페이스 ID wrkspc_... (키를 워크스페이스로 만들었으면 비움)");
        workspaceInput.setSingleLine(true);
        workspaceInput.setTextColor(Color.WHITE);
        workspaceInput.setHintTextColor(Color.rgb(120, 130, 140));
        workspaceInput.setText(AppPrefs.getClaudeWorkspaceId(this));
        voiceCard.addView(workspaceInput, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        EditText kakaoInput = new EditText(this);
        kakaoInput.setHint("카카오 REST API 키 (목적지 바로 안내, 비우면 그대로)");
        kakaoInput.setSingleLine(true);
        kakaoInput.setTextColor(Color.WHITE);
        kakaoInput.setHintTextColor(Color.rgb(120, 130, 140));
        kakaoInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        voiceCard.addView(kakaoInput, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        EditText openAiInput = new EditText(this);
        openAiInput.setHint("OpenAI API 키 sk-... (엔미러 AI 음성인식, 비우면 그대로)");
        openAiInput.setSingleLine(true);
        openAiInput.setTextColor(Color.WHITE);
        openAiInput.setHintTextColor(Color.rgb(120, 130, 140));
        openAiInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        voiceCard.addView(openAiInput, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        EditText[] savedInputs = new EditText[2];
        for (int i = 0; i < 2; i++) {
            EditText input = savedInputs[i] = new EditText(this);
            input.setHint(SavedPlace.label(i + 1) + " 주소 (\"" + SavedPlace.label(i + 1) + " 가자\", 도로명 주소나 아파트 이름)");
            input.setSingleLine(true);
            input.setTextColor(Color.WHITE);
            input.setHintTextColor(Color.rgb(120, 130, 140));
            input.setText(AppPrefs.getSavedPlace(this, i + 1));
            voiceCard.addView(input, new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        }
        voiceCard.addView(text("목적지 안내 방식 (\"○○ 안내해줘\")", 14.0f,
                Color.rgb(148, 162, 175), Typeface.NORMAL), new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        String[] navPickLabels = {
                "바로 안내 (중간 화면 없이 3초 뒤 시작)",
                "목록을 듣고 번호를 말해 선택",
                "내비 검색 화면에서 AI가 선택 (카카오 키 불필요)"};
        android.widget.RadioGroup navPick = new android.widget.RadioGroup(this);
        navPick.setOrientation(LinearLayout.VERTICAL);
        int currentPick = AppPrefs.getNavPickMode(this);
        for (int i = 0; i < navPickLabels.length; i++) {
            android.widget.RadioButton option = new android.widget.RadioButton(this);
            option.setId(2000 + i);
            option.setText(navPickLabels[i]);
            option.setTextColor(Color.WHITE);
            option.setTextSize(15.0f);
            option.setChecked(i == currentPick);
            navPick.addView(option);
        }
        navPick.setOnCheckedChangeListener((group, id) -> AppPrefs.setNavPickMode(this, id - 2000));
        voiceCard.addView(navPick);
        LinearLayout keyButtons = new LinearLayout(this);
        keyButtons.setOrientation(LinearLayout.HORIZONTAL);
        Button saveKey = button("저장", Color.rgb(40, 92, 132));
        saveKey.setOnClickListener(v -> {
            for (int i = 0; i < 2; i++) AppPrefs.setSavedPlace(this, i + 1, savedInputs[i].getText().toString());
            String kakao = kakaoInput.getText().toString().trim();
            if (!kakao.isEmpty()) {
                if (!kakao.matches("[0-9a-fA-F]{32}")) {
                    new AlertDialog.Builder(this).setTitle("카카오 REST API 키")
                            .setMessage("카카오 개발자 > 내 애플리케이션 > 앱 키의 'REST API 키'(32자리)를 넣어 주세요.")
                            .setPositiveButton("확인", null).show();
                    return;
                }
                AppPrefs.setKakaoRestKey(this, kakao);
                kakaoInput.setText("");
            }
            String openAi = openAiInput.getText().toString().trim();
            if (!openAi.isEmpty()) {
                if (!openAi.startsWith("sk-") || openAi.startsWith("sk-ant-")) {
                    new AlertDialog.Builder(this).setTitle("OpenAI API 키")
                            .setMessage("sk- 로 시작하는 OpenAI 키를 넣어 주세요(sk-ant- 는 Claude 키).")
                            .setPositiveButton("확인", null).show();
                    return;
                }
                AppPrefs.setOpenAiKey(this, openAi);
                openAiInput.setText("");
            }
            String key = keyInput.getText().toString().trim();
            String workspace = workspaceInput.getText().toString().trim();
            if (!workspace.isEmpty() && !workspace.startsWith("wrkspc_")) {
                new AlertDialog.Builder(this).setTitle("워크스페이스 ID")
                        .setMessage("wrkspc_ 로 시작하는 ID를 넣거나 비워 두세요.")
                        .setPositiveButton("확인", null).show();
                return;
            }
            AppPrefs.setClaudeWorkspaceId(this, workspace);
            if (key.isEmpty() && (!AppPrefs.getClaudeApiKey(this).isEmpty() || !kakao.isEmpty()
                    || !openAi.isEmpty() || !AppPrefs.getSavedPlace(this, SavedPlace.HOME).isEmpty()
                    || !AppPrefs.getSavedPlace(this, SavedPlace.WORK).isEmpty())) {
                refresh.run();   // 워크스페이스 ID 나 카카오 키만 바꾼 경우
                return;
            }
            if (!key.startsWith("sk-ant-")) {
                new AlertDialog.Builder(this).setTitle("Claude API 키")
                        .setMessage("sk-ant- 로 시작하는 키를 붙여넣어 주세요.")
                        .setPositiveButton("확인", null).show();
                return;
            }
            AppPrefs.setClaudeApiKey(this, key);
            keyInput.setText("");
            refresh.run();
        });
        Button clearKey = button("키 삭제", Color.rgb(168, 54, 64));
        clearKey.setOnClickListener(v -> {
            AppPrefs.setClaudeApiKey(this, "");
            AppPrefs.setKakaoRestKey(this, "");
            AppPrefs.setOpenAiKey(this, "");
            refresh.run();
        });
        Button micButton = button("마이크 허용", Color.rgb(40, 92, 132));
        micButton.setOnClickListener(v -> requestPermissions(
                new String[]{"android.permission.RECORD_AUDIO"}, 74));
        LinearLayout.LayoutParams first = new LinearLayout.LayoutParams(0, dp(48), 1f);
        first.setMargins(0, dp(8), dp(5), 0);
        LinearLayout.LayoutParams middle = new LinearLayout.LayoutParams(0, dp(48), 1f);
        middle.setMargins(dp(5), dp(8), dp(5), 0);
        LinearLayout.LayoutParams last = new LinearLayout.LayoutParams(0, dp(48), 1f);
        last.setMargins(dp(5), dp(8), 0, 0);
        keyButtons.addView(saveKey, first);
        keyButtons.addView(micButton, middle);
        keyButtons.addView(clearKey, last);
        voiceCard.addView(keyButtons);
        voiceCard.addView(text("AI 모델 (빠를수록 저렴, 높을수록 판단이 좋지만 느리고 비쌈)", 14.0f,
                Color.rgb(148, 162, 175), Typeface.NORMAL), new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        android.widget.RadioGroup models = new android.widget.RadioGroup(this);
        models.setOrientation(LinearLayout.VERTICAL);
        String currentModel = AppPrefs.getClaudeModel(this);
        for (int i = 0; i < AppPrefs.CLAUDE_MODELS.length; i++) {
            android.widget.RadioButton option = new android.widget.RadioButton(this);
            option.setId(1000 + i);
            option.setText(AppPrefs.CLAUDE_MODELS[i][1]);
            option.setTextColor(Color.WHITE);
            option.setTextSize(15.0f);
            option.setChecked(AppPrefs.CLAUDE_MODELS[i][0].equals(currentModel));
            models.addView(option);
        }
        models.setOnCheckedChangeListener((group, id) -> {
            int index = id - 1000;
            if (index >= 0 && index < AppPrefs.CLAUDE_MODELS.length) {
                AppPrefs.setClaudeModel(this, AppPrefs.CLAUDE_MODELS[index][0]);
            }
        });
        voiceCard.addView(models);
        LinearLayout ttsRow = new LinearLayout(this);
        ttsRow.setOrientation(LinearLayout.HORIZONTAL);
        ttsRow.setGravity(android.view.Gravity.CENTER_VERTICAL);
        ttsRow.setPadding(0, dp(12), 0, 0);
        ttsRow.addView(text("답변을 소리로 읽기", 15.0f, Color.rgb(190, 200, 210), Typeface.NORMAL),
                new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f));
        Switch ttsSwitch = new Switch(this);
        ttsSwitch.setChecked(AppPrefs.isVoiceTtsEnabled(this));
        ttsSwitch.setOnCheckedChangeListener((b, on) -> AppPrefs.setVoiceTtsEnabled(this, on));
        ttsRow.addView(ttsSwitch);
        voiceCard.addView(ttsRow);
        Button test = button("음성 테스트 (폰에서 바로)", Color.rgb(52, 60, 70));
        test.setOnClickListener(v -> {
            VoiceAssistant assistant = VoiceAssistant.get();
            if (assistant == null) {
                new AlertDialog.Builder(this).setMessage("HUD 서비스를 먼저 시작하세요.")
                        .setPositiveButton("확인", null).show();
            } else {
                assistant.onButton();
            }
        });
        LinearLayout.LayoutParams testParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48));
        testParams.setMargins(0, dp(10), 0, 0);
        voiceCard.addView(test, testParams);
        return voiceCard;
    }

    private LinearLayout card() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(17), dp(16), dp(17), dp(16));
        card.setBackgroundColor(Color.rgb(18, 25, 33));
        return card;
    }

    private LinearLayout.LayoutParams cardParams() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.setMargins(0, 0, 0, dp(12));
        return params;
    }

    private TextView addStatusRow(LinearLayout parent, String label) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(android.view.Gravity.CENTER_VERTICAL);
        row.setPadding(0, dp(13), 0, 0);
        row.addView(text(label, 14.0f, Color.rgb(148, 162, 175), Typeface.NORMAL),
                new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f));
        TextView value = text("대기", 15.0f, Color.LTGRAY, Typeface.BOLD);
        value.setGravity(android.view.Gravity.END);
        row.addView(value,
                new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.0f));
        parent.addView(row);
        return value;
    }

    private TextView text(String content, float size, int color, int style) {
        TextView view = new TextView(this);
        view.setText(content);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans", style));
        return view;
    }

    private Button button(String label, int color) {
        Button view = new Button(this);
        view.setText(label);
        view.setTextColor(Color.WHITE);
        view.setTextSize(15.0f);
        view.setAllCaps(false);
        view.setBackgroundColor(color);
        return view;
    }

    private static void setStatus(TextView view, String value, int color) {
        view.setText(value);
        view.setTextColor(color);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
