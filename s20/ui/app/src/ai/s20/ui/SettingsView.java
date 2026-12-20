package ai.s20.ui;

import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Settings like the comma 3X (selfdrive/ui/layouts/settings): panels on the left, rows on the right.
 * openpilot params change through s20uid (commands in /data/s20pilot/share/cmd, see s20/ui/settings_bridge.py);
 * phone actions (reboot, openpilot restart, run mode) are done by the root loop of s20/android/autostart.sh.
 */
final class SettingsView extends FrameLayout {
  static final File CMD_DIR = new File("/data/s20pilot/share/cmd");
  static final int GREEN = Color.rgb(51, 171, 76), BTN = Color.rgb(57, 57, 57), LINE = Color.rgb(51, 51, 51),
      GREY = Color.rgb(170, 170, 170), RED = Color.rgb(201, 34, 49), ORANGE = Color.rgb(230, 140, 40);
  private static final String[] PANELS = {"장치", "네트워크", "UI 설정", "조향", "크루즈", "롱컨", "네비MAP", "NOO", "S20"};
  static final File SHARE = new File("/data/s20pilot/share");
  // the numeric settings' defaults (s20uid writes s20/navi/params_extra.py's DEFAULTS here at its start):
  // each stepper shows its default, "변경됨" and a "기본값으로" button when it differs
  static final File META = new File(SHARE, "settings_meta.json");
  private JSONObject defaults = new JSONObject();
  private long metaRead = -1;

  private final Supplier<JSONObject> ui;
  private final Runnable onClose, openMount;
  private final LinearLayout panelList, content;
  private final TextView banner;
  private final List<Runnable> refreshers = new ArrayList<>();
  private final Map<String, Long> pending = new HashMap<>();  // key -> time of our last change (ignore stale values)
  private final Map<String, Object> pendingVal = new HashMap<>();
  private int panel = 0;
  private String lastCmdId = "";
  private JSONObject vals = new JSONObject(), st = new JSONObject();
  private boolean online;

  SettingsView(Context c, Supplier<JSONObject> ui, Runnable onClose, Runnable openMount) {
    super(c);
    this.ui = ui; this.onClose = onClose; this.openMount = openMount;
    setBackgroundColor(Color.BLACK);
    setClickable(true);  // keep touches away from the view below
    LinearLayout row = new LinearLayout(c);
    row.setOrientation(LinearLayout.HORIZONTAL);
    addView(row, new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT));

    panelList = new LinearLayout(c);
    panelList.setOrientation(LinearLayout.VERTICAL);
    panelList.setPadding(dp(20), dp(16), dp(8), dp(16));
    // scrolls: on the phone in landscape (~410 dp high) the close button + 5 panels did not fit and "S20" was cut off
    panelScroll = new ScrollView(c);
    panelScroll.addView(panelList);
    row.addView(panelScroll, new LinearLayout.LayoutParams(dp(200), LayoutParams.MATCH_PARENT));

    LinearLayout right = new LinearLayout(c);
    right.setOrientation(LinearLayout.VERTICAL);
    row.addView(right, new LinearLayout.LayoutParams(0, LayoutParams.MATCH_PARENT, 1));
    banner = text(c, "", 15, Color.WHITE, false);
    banner.setPadding(dp(20), dp(10), dp(20), dp(10));
    banner.setBackground(round(Color.rgb(160, 100, 20), 12));
    banner.setVisibility(GONE);
    LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT);
    blp.setMargins(dp(12), dp(16), dp(24), 0);
    right.addView(banner, blp);
    scroll = new ScrollView(c);
    content = new LinearLayout(c);
    content.setOrientation(LinearLayout.VERTICAL);
    content.setPadding(dp(12), dp(8), dp(36), dp(40));
    scroll.addView(content);
    right.addView(scroll, new LinearLayout.LayoutParams(LayoutParams.MATCH_PARENT, 0, 1));
    buildPanels();
    tick();
  }

  // ---------- refresh from ui.json ----------

  private void tick() {
    if (getVisibility() == VISIBLE) refresh();
    postDelayed(this::tick, 500);
  }

  private ScrollView panelScroll, scroll;

  /** always from the first panel (장치) at the top, like the comma 3X, not where it was last closed */
  void open() {
    setVisibility(VISIBLE);
    refresh();
    show(0);
    panelScroll.scrollTo(0, 0);
    scroll.scrollTo(0, 0);
  }

  private void loadMeta() {
    long m = META.lastModified();
    if (m == metaRead) return;
    metaRead = m;
    JSONObject d = readJson(META).optJSONObject("defaults");
    defaults = d != null ? d : new JSONObject();
  }

  private void refresh() {
    loadMeta();
    JSONObject u = ui.get();
    online = u != null && System.currentTimeMillis() / 1000.0 - u.optDouble("t") < 3.0 && u.has("settings");
    st = online ? u.optJSONObject("settings") : new JSONObject();
    if (st == null) st = new JSONObject();
    JSONObject v = st.optJSONObject("values");
    if (v != null) {
      // keep our own change until s20uid reports it (ui.json lags by up to a second)
      for (Map.Entry<String, Object> e : pendingVal.entrySet())
        if (fresh(e.getKey())) try { v.put(e.getKey(), e.getValue()); } catch (Exception ignored) {}
      vals = v;
    }
    banner.setVisibility(online ? GONE : VISIBLE);
    banner.setText("openpilot 연결 대기 중 — 재시작이나 모드 변경 직후면 20~30초 걸립니다 (S20 메뉴는 사용 가능)");
    JSONObject last = st.optJSONObject("last");
    if (last != null && !lastCmdId.isEmpty() && lastCmdId.equals(last.optString("id"))) {
      String msg = last.optString("msg");
      if (!msg.isEmpty() || !last.optBoolean("ok")) toast(msg.isEmpty() ? "실패" : msg);
      if (!last.optBoolean("ok")) pending.clear();
      lastCmdId = "";
    }
    if (last != null && last.optString("id").equals("github_keys") && !last.optString("msg").equals(lastAsyncMsg)) {
      lastAsyncMsg = last.optString("msg");
      if (!lastAsyncMsg.isEmpty() && getVisibility() == VISIBLE) toast(lastAsyncMsg);
    }
    for (Runnable r : refreshers) r.run();
  }

  private String lastAsyncMsg = "";

  private boolean fresh(String key) {  // our own change is newer than the value in ui.json
    Long t = pending.get(key);
    return t != null && System.currentTimeMillis() - t < 2500;
  }

  // ---------- commands to s20uid ----------

  private void send(String op, String key, Object value) {
    try {
      String id = Long.toString(System.nanoTime());
      JSONObject j = new JSONObject().put("id", id).put("op", op);
      if (key != null) { j.put("key", key); pending.put(key, System.currentTimeMillis()); pendingVal.put(key, value); vals.put(key, value); }
      if (value != null) j.put("value", value);
      if (!CMD_DIR.isDirectory()) CMD_DIR.mkdirs();
      File tmp = new File(CMD_DIR, id + ".tmp"), out = new File(CMD_DIR, id + ".json");
      try (FileOutputStream f = new FileOutputStream(tmp)) { f.write(j.toString().getBytes(StandardCharsets.UTF_8)); }
      tmp.setReadable(true, false); tmp.setWritable(true, false);
      if (!tmp.renameTo(out)) throw new Exception("rename failed");
      lastCmdId = id;
      for (Runnable r : refreshers) r.run();
    } catch (Exception e) {
      toast("설정 전달 실패: " + e.getMessage());
    }
  }

  /** phone actions go to the root loop of s20/android/autostart.sh (cmdloop): no Magisk prompt needed */
  private void root(String what, String action) {
    try {
      File dir = new File("/data/s20pilot/share/rootcmd");
      File tmp = new File(dir, System.nanoTime() + ".tmp"), out = new File(dir, tmp.getName().replace(".tmp", ".cmd"));
      try (FileOutputStream f = new FileOutputStream(tmp)) { f.write(action.getBytes(StandardCharsets.UTF_8)); }
      tmp.setReadable(true, false); tmp.setWritable(true, false);
      if (!tmp.renameTo(out)) throw new Exception("rename failed");
      // reboot / power off just happen; mode changes and restarts take a while, so say so
      if (action.equals("update")) toast("업데이트 확인 중...");
      else if (action.equals("update_now")) toast("새 버전 확인 후 바로 적용합니다...");
      else if (action.startsWith("bt_") || action.equals("wifi_settings")) toast(what + " 요청함");
      else if (!action.equals("reboot") && !action.equals("poweroff")) toast(what + " 요청함 — 20~30초 뒤 화면이 바뀝니다");
      // openpilot restarts for a mode change / restart: close the settings so the spinner and then the new screen show
      if (action.startsWith("mode_") || action.startsWith("cam_") || action.equals("restart") || action.equals("rebuild")) { setVisibility(GONE); onClose.run(); }
    } catch (Exception e) {
      toast(what + " 실패: " + e.getMessage() + " (PC 에서 autostart.sh restart 후 다시)");
    }
  }

  private void confirm(String title, String msg, String ok, Runnable action) {
    new AlertDialog.Builder(getContext(), AlertDialog.THEME_DEVICE_DEFAULT_DARK)
        .setTitle(title).setMessage(msg)
        .setPositiveButton(ok, (d, w) -> action.run())
        .setNegativeButton("취소", null).show();
  }

  // ---------- panels ----------

  private void buildPanels() {
    Context c = getContext();
    Button close = new Button(c);
    close.setText("✕");
    close.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
    close.setTextColor(Color.WHITE);
    close.setBackground(round(BTN, 60));
    close.setOnClickListener(v -> { setVisibility(GONE); onClose.run(); });
    LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(dp(60), dp(60));
    clp.bottomMargin = dp(12);
    panelList.addView(close, clp);
    for (int i = 0; i < PANELS.length; i++) {
      final int idx = i;
      // 9 panels: a bit smaller, like g_blinker's sidebar with 10 (it scrolls when they still do not fit)
      TextView t = text(c, PANELS[i], 19, GREY, true);
      t.setPadding(dp(8), dp(8), dp(8), dp(8));
      t.setOnClickListener(v -> show(idx));
      panelList.addView(t);
    }
  }

  private void show(int idx) {
    panel = idx;
    for (int i = 0; i < PANELS.length; i++)
      ((TextView) panelList.getChildAt(i + 1)).setTextColor(i == idx ? Color.WHITE : GREY);
    content.removeAllViews();
    refreshers.clear();
    switch (idx) {
      // g_blinker's settings sidebar order (Device, Network, UI, steering, Cruise, long, navi map, NOO), then the S20
      // panel (Android settings, updates). No Toggles panel: openpilot 사용 and 미터법 are always on (launch_s20.sh),
      // 주행 성향 is in 롱컨, 차선 이탈 경고 in 조향; Software is under Network
      case 0: device(); break;
      case 1: network(); software(); break;  // with the software and developer rows
      case 2: uiSettings(); break;
      case 3: steering(); break;
      case 4: cruise(); break;
      case 5: longitudinal(); break;
      case 6: naviMap(); break;
      case 7: noo(); break;
      default: s20(); break;
    }
    for (Runnable r : refreshers) r.run();
  }

  private void device() {
    textRow("차량", () -> {
      if (!st.optString("car").isEmpty()) return st.optString("car");
      String last = st.optString("car_last");
      return last.isEmpty() ? "인식 안 됨 (판다 연결 + 시동 켜면 인식)" : last + " (마지막 인식, 지금 시동 꺼짐)";
    });
    buttonRow("캘리브레이션 초기화", this::calibDesc, "초기화", true,
        () -> confirm("캘리브레이션 초기화", "캘리브레이션을 초기화할까요?", "초기화", () -> send("reset_calib", null, null)));
    buttonRow("마운트 각도", () -> "새 마운트를 붙일 때: 카메라 화면 위에 폰 센서로 잰 위아래 각도·좌우 기울기와 openpilot 허용 범위를 "
        + "실시간으로 보여 줍니다. 시동 켜고 정차 중에도 되고 (10km/h 넘으면 닫힘), openpilot 이 꺼져 있어도 됩니다.", "열기", false,
        () -> { setVisibility(GONE); onClose.run(); openMount.run(); });
    buttonRow("전체 재빌드", () -> "빌드 결과를 모두 지우고 openpilot 을 처음부터 다시 빌드합니다 (주행 모델 포함, 30~90분). "
        + "업데이트 뒤에도 이상할 때만 쓰세요. 진행: 시작 화면 퍼센트 / APM tmux log.", "재빌드", false,
        () -> confirm("전체 재빌드", "빌드 결과를 모두 지우고 처음부터 다시 빌드할까요? 30~90분 걸리고 그동안 openpilot 을 쓸 수 없습니다.", "재빌드",
            () -> root("전체 재빌드", "rebuild")));
    section("화면 밝기");
    brightness();
    section("녹화");
    extraToggle("S20RoadVideo", "주행 영상 녹화", "주행 중 도로 카메라 영상을 폰 하드웨어 인코더로 1분짜리 mp4 로 녹화합니다 (분당 약 60MB). "
        + "SD 카드가 있으면 SD 카드의 GCpilot 폴더 (꽉 차면 오래된 것부터 지움), 없으면 내부 /root/videos/road (최대 30GB).");
    section("소리");
    extraStepper("S20AlertVolume", "경고음 크기", "openpilot 경고음·효과음 (콤마 소리 그대로). 위급 경고는 4초에 걸쳐 최대로 커집니다.", 10, " %", 20, 100);
    extraToggle("S20AlertWarning", "일반 경고음", "'핸들을 잡아 주세요' 같은 일반 경고 소리. 끄면 화면 경고만 나옵니다. "
        + "인게이지·해제·거부 효과음은 그대로 납니다.");
    extraToggle("S20AlertCritical", "위급 경고음", "'즉시 핸들을 잡으세요' 같은 위급 경고 소리. 끄면 화면 경고만 나옵니다 "
        + "(주행 중 openpilot 이 멈췄을 때 소리도 같이 꺼짐).");
  }

  /** the phone's own screen brightness (Android settings, whole phone): automatic, or manual in 10 % steps */
  private void brightness() {
    android.content.ContentResolver cr = getContext().getContentResolver();
    LinearLayout a = row("자동 밝기", "주변 밝기에 맞춰 화면 밝기를 자동으로 바꿉니다 (안드로이드 자동 밝기, 폰 전체). 끄면 아래 밝기로 고정.");
    Button ab = button("", BTN);
    ab.setMinWidth(dp(120));
    ab.setOnClickListener(v -> {
      if (!canWrite()) return;
      boolean auto = Settings.System.getInt(cr, Settings.System.SCREEN_BRIGHTNESS_MODE, 0) == Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC;
      Settings.System.putInt(cr, Settings.System.SCREEN_BRIGHTNESS_MODE,
          auto ? Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL : Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC);
      for (Runnable r : refreshers) r.run();
    });
    actions(a, ab);
    LinearLayout m = row("밝기", "수동 밝기 (자동 밝기가 꺼져 있을 때). 누르면 자동 밝기는 꺼집니다.");
    TextView mv = text(getContext(), "", 22, Color.WHITE, true);
    mv.setGravity(Gravity.CENTER); mv.setMinWidth(dp(150));
    Button minus = button("–", BTN), plus = button("+", BTN);
    minus.setOnClickListener(v -> setBrightness(-10));
    plus.setOnClickListener(v -> setBrightness(10));
    actions(m, minus, mv, plus);
    refreshers.add(() -> {
      boolean auto = Settings.System.getInt(cr, Settings.System.SCREEN_BRIGHTNESS_MODE, 0) == Settings.System.SCREEN_BRIGHTNESS_MODE_AUTOMATIC;
      ab.setText(auto ? "켜짐" : "꺼짐");
      ab.setBackground(round(auto ? GREEN : Color.rgb(90, 90, 90), 30));
      mv.setText(brightnessPercent() + " %");
      mv.setAlpha(auto ? 0.4f : 1f);
    });
  }

  private int brightnessPercent() {
    int b = Settings.System.getInt(getContext().getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, 128);
    return Math.round(b * 100f / 255f);
  }

  private void setBrightness(int delta) {
    if (!canWrite()) return;
    android.content.ContentResolver cr = getContext().getContentResolver();
    int p = Math.max(10, Math.min(100, Math.round((brightnessPercent() + delta) / 10f) * 10));
    Settings.System.putInt(cr, Settings.System.SCREEN_BRIGHTNESS_MODE, Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL);
    Settings.System.putInt(cr, Settings.System.SCREEN_BRIGHTNESS, Math.round(p * 255f / 100f));
    for (Runnable r : refreshers) r.run();
  }

  private boolean canWrite() {
    if (Settings.System.canWrite(getContext())) return true;
    toast("밝기 권한이 아직 없습니다 (openpilot 다시 시작 또는 재부팅 후 됩니다)");
    return false;
  }

  /** like comma's settings (device.py): mount limits, where the device points now, steering calibration progress */
  private String calibDesc() {
    StringBuilder d = new StringBuilder("openpilot 은 장치가 좌우 4°, 위 5°, 아래 9° 안으로 달려 있어야 합니다.");
    JSONArray rpy = st.optJSONArray("calib_rpy");
    String status = st.optString("calib_status");
    if (rpy != null && rpy.length() == 3 && !status.isEmpty() && !status.equals("none") && !status.equals("uncalibrated")) {
      double pitch = rpy.optDouble(1), yaw = rpy.optDouble(2), roll = rpy.optDouble(0);
      d.append(String.format(Locale.US, " 지금 장치는 %s %.1f°, %s %.1f° 틀어져 있습니다 (기울기 %.1f°).",
          yaw > 0 ? "왼쪽" : "오른쪽", Math.abs(yaw), pitch > 0 ? "아래" : "위", Math.abs(pitch), roll));
      if (Math.abs(yaw) > 4 || pitch < -5 || pitch > 9) d.append(" 범위를 넘었습니다: 거치 각도를 고쳐 주세요.");
    } else {
      int perc = st.optInt("calib_perc");
      d.append(perc > 0 ? " 캘리브레이션 중 " + perc + "% (직선 도로를 몇 분 달리면 끝납니다)." : " 아직 캘리브레이션 전입니다.");
    }
    int lag = st.optInt("lag_perc", -1), tq = st.optInt("torque_perc", -1);
    if (lag >= 0) d.append(lag < 100 ? "\n조향 지연 캘리브레이션 " + lag + "%." : "\n조향 지연 캘리브레이션 완료.");
    if (tq >= 0) d.append(tq < 100 ? " 조향 토크 반응 캘리브레이션 " + tq + "%." : " 조향 토크 반응 캘리브레이션 완료.");
    d.append("\nopenpilot 은 계속 캘리브레이션하므로 초기화는 거의 필요 없습니다. 초기화하면 시동이 켜져 있을 때 openpilot 이 다시 시작됩니다.");
    return d.toString();
  }

  /** g_blinker's UI 설정 panel (UISettingsPanel): what the driving screen shows */
  private void uiSettings() {
    section("주행 화면");
    extraToggle("ShowCarrotHud", "왼쪽 HUD 박스", "켜짐: 주행 화면 왼쪽 아래 정보 박스(속도·크루즈·GAP·기어·주행모드·온도)를 표시합니다. "
        + "꺼짐: 숨김.");
    extraToggle("ShowMapboxMap", "오른쪽 지도 그림", "켜짐: 길안내 중 내비 앱 지도 그림을 오른쪽 아래 안내판 위에 띄웁니다 "
        + "(NOO 가 켜져 있으면 회전·분기 지점 가까이에서). 꺼짐: 지도 그림과 오른쪽 아래 안내판을 바로 숨깁니다. 카메라 감속은 그대로입니다.");
    extraToggle("ShowRouteMapAlways", "경로 지도 항상 표시", "켜짐: 목적지 경로가 있는 동안 회전 지점이 아니어도 지도 그림을 계속 띄웁니다. "
        + "꺼짐: NOO 회전·분기 지점 가까이에서만. '오른쪽 지도 그림'이 켜져 있어야 적용됩니다.");
    extraToggle("ShowGearAnimation", "기어 팝업", "켜짐: 기어가 바뀌면 화면 가운데에 크게 띄웠다가 왼쪽 아래 기어 칸으로 줄어듭니다 "
        + "(허드 폰에는 띄우지 않음).");
  }

  /** g_blinker's Cruise panel (CruiseHelper settings, same names / defaults / ranges / order; s20/controls/mad.py) */
  private void cruise() {
    note("openpilot 종방향 제어(알파)의 핸들 버튼 가감속에서 동작하고, "
        + "순정 SCC 에서는 '가속페달로 설정속도 동기화'만 씁니다. 바꾸면 1초 안에 반영 (브레이크 해제 자동재개만 다음 시동부터).");
    extraStepper("CruiseSpeedMin", "최저 설정속도", "롱컨의 최저 설정속도입니다. 값 증가(+): 처음 설정되는 속도가 높아짐 / "
        + "값 감소(-): 더 낮은 속도로 설정 가능. 실제로는 30 km/h 아래로 내려가지 않습니다.", 1, " km/h", 5, 30);
    extraChoice("SpeedFromPCM", "설정속도 출처", "순정 SCC: 순정 SCC 가 켜질 때 그 설정속도 사용 / "
        + "openpilot: 오픈파일럿 설정속도와 사용자 크루즈 버튼 설정 사용.", new String[]{"순정 SCC", "openpilot"}, new int[]{1, 2});
    extraStepper("AutoGasTokSpeed", "가속페달 재개 최저속도", "가속페달 해제 후 자동재개가 가능한 최저속도입니다. "
        + "값 증가(+): 더 높은 속도에서만 재개 / 값 감소(-): 저속에서도 재개.", 1, " km/h", 5, 60);
    extraStepper("AutoGasCancelSpeed", "가속페달 재개 취소속도", "이 속도 미만에서는 가속페달 해제 자동재개를 취소합니다. "
        + "값 증가(+): 자동재개 조건이 엄격해짐 / 값 감소(-): 저속 재개가 쉬워짐 / 0: 끔.", 1, " km/h", 0, 60);
    extraStepper("AutoGasTapSpeedIncrement", "가속페달 톡", "자동 크루즈 활성 중 가속페달을 0.6초 미만으로 짧게 밟았다 놓을 때 "
        + "설정속도를 올리는 값입니다. 0: 끔 / 5~30: 해당 km/h만큼 증가.", 5, " km/h", 0, 30);
    extraChoice("CruiseButtonMode", "크루즈 버튼 모드", "기본: 기본 증감 / 단위: RES·SET 사용자 단위 / SET 동기: SET으로 현재속도 동기화 / "
        + "속도표: RES로 지정속도표 순환.", new String[]{"기본", "단위", "SET 동기", "속도표"}, new int[]{0, 1, 2, 3});
    extraStepper("CruiseSpeedUnit", "버튼 증감 단위", "버튼 모드 단위·SET 동기·속도표의 속도 증감 단위입니다. "
        + "값 증가(+): 한 번에 속도가 크게 변함 / 값 감소(-): 세밀하게 변함.", 1, " km/h", 1, 20);
    extraStepper("CruiseSpeedUnitBasic", "기본 증감 단위", "버튼 모드 기본에서 짧게 누를 때의 증감 단위입니다. "
        + "값 증가(+): 큰 폭으로 변경 / 값 감소(-): 작은 폭으로 변경.", 1, " km/h", 1, 10);
    extraStepper("CruiseButtonLongDelay", "버튼 길게누름 시간", "RES/SET 길게누름 판정시간입니다. 값 증가(+): 더 오래 눌러야 작동 / "
        + "값 감소(-): 빠르게 길게누름으로 판정. 블루투스 리모컨도 같이 씁니다.",
        5, 30, 150, n -> String.format(Locale.US, "%.2f초", n / 100.0), null);
    extraStepper("CruiseSpeed1", "속도표 1단계", "버튼 모드 속도표의 순환 설정속도입니다. 0: 현재 도로 제한속도 사용 / "
        + "값 증가(+): 해당 단계 속도가 높아짐.", 5, " km/h", 0, 145);
    extraStepper("CruiseSpeed2", "속도표 2단계", "버튼 모드 속도표의 순환 설정속도입니다. 값 증가(+): 해당 단계 속도가 높아짐.", 5, " km/h", 30, 145);
    extraStepper("CruiseSpeed3", "속도표 3단계", "버튼 모드 속도표의 순환 설정속도입니다. 값 증가(+): 해당 단계 속도가 높아짐.", 5, " km/h", 30, 145);
    extraStepper("CruiseSpeed4", "속도표 4단계", "버튼 모드 속도표의 순환 설정속도입니다. 값 증가(+): 해당 단계 속도가 높아짐.", 5, " km/h", 30, 145);
    extraStepper("CruiseSpeed5", "속도표 5단계", "버튼 모드 속도표의 순환 설정속도입니다. 값 증가(+): 해당 단계 속도가 높아짐.", 5, " km/h", 30, 145);
    extraStepper("AutoSpeedUptoRoadSpeedLimit", "앞차 따라 자동 증속", "앞차를 따라 설정속도를 올릴 수 있는 도로 제한속도 비율입니다 "
        + "(내비 제한속도, 앞차 60 m 안, 초당 5 km/h, SET 누르면 멈춤·RES 로 다시). 값 증가(+): 더 높은 속도까지 증속 / "
        + "값 감소(-): 증속 상한이 낮아짐 / 0: 끔.", 5, " %", 0, 120);
    extraStepper("AutoRoadSpeedAdjust", "제한속도 변경 반영", "0: 설정속도 유지 / +값 증가: 제한속도 하락을 더 많이 반영 / "
        + "+값 감소: 천천히 반영 / 음수: 새 제한속도로 즉시 변경.", 10, " %", -100, 100);
    extraStepper("AutoRoadSpeedLimitOffset", "제한속도 오프셋", "도로 제한속도에 더하는 값입니다. 양수(+): 제한속도보다 높게 설정 / "
        + "음수(-): 제한속도보다 낮게 설정 (음수면 아래 목표속도 비율을 곱함).", 1, " km/h", -30, 30);
    extraStepper("AutoNaviSpeedSafetyFactor", "카메라·구간단속 목표속도 비율", "카메라·구간단속 목표속도 비율입니다. "
        + "값 증가(+): 목표속도가 높아져 감속이 줄어듦 / 값 감소(-): 더 낮게 감속 / 100: 원래 속도. 네비MAP 메뉴의 '카메라 목표 속도'와 같은 설정.",
        1, " %", 80, 120);
    extraToggle("AutoGasResumeGuard", "가속페달 재개 안전조건", "켜짐: 가속페달 자동재개 전에 깜빡이와 가까운 앞차(max(5 m, 0.8초))를 "
        + "확인합니다. 꺼도 핸들 20° 이상이면 재개하지 않습니다.");
    extraToggle("SccSmootherSyncGasPressed", "가속페달로 설정속도 동기화", "켜짐: 가속페달로 설정속도보다 빨라지면 "
        + "현재 차량속도 + 3 km/h 로 설정속도를 올립니다 (버튼을 누르는 동안은 안 함). 순정 SCC 는 버튼 신호로 맞춥니다.");
    extraChoice("AutoResumeFromGas", "가속페달 자동재개", "끔 / 조건: 조건 충족 시 재개 / 조건+톡: 조건 충족 또는 0.6초 미만의 짧은 가속 후 "
        + "재개 (신호 정지 중에도). SET/RES 로 한 번 켠 뒤(취소 전)만 동작.", new String[]{"끔", "조건", "조건+톡"}, new int[]{0, 1, 2});
    extraChoice("AutoResumeFromGasSpeedMode", "자동재개 속도", "현재: 현재속도 / 이전: 이전 설정속도 / 앞차: 앞차(60 m 안)가 "
        + "더 빠를 때 이전 설정속도 / 직선: 정지점 60m 초과·가속 1초 초과 시 이전 설정속도로 재개.",
        new String[]{"현재", "이전", "앞차", "직선"}, new int[]{0, 1, 2, 3});
    extraToggle("AutoResumeFromBrakeRelease", "브레이크 해제 자동재개", "켜짐: 브레이크를 놓을 때 조향·신호·앞차 거리 또는 속도 "
        + "안전조건을 만족하면 롱컨을 재개합니다. 판다도 같이 허용해야 해서 다음 시동부터 적용됩니다.");
    extraStepper("AutoResumeFromBrakeCarSpeed", "브레이크 해제 재개 최저속도", "브레이크 해제 재개가 동작하는 최저 속도입니다(앞차 유무와 관계없음). "
        + "이 속도 미만(정지 포함)에서는 브레이크를 놓아도 재개하지 않습니다. 값 증가(+): 더 높은 속도에서만 재개 / "
        + "값 감소(-): 저속에서도 재개.", 1, " km/h", 5, 60);
    extraStepper("AutoResumeFromBrakeReleaseDist", "브레이크 해제 재개 앞차거리", "브레이크 해제 재개에 필요한 앞차 거리입니다. "
        + "값 증가(+): 앞차가 더 멀어야 재개 / 값 감소(-): 가까워도 재개.", 1, " m", 2, 50);
  }

  /** g_blinker's 롱컨 panel: openpilot longitudinal (alpha) on top, then its tuning */
  private void longitudinal() {
    if (vals.optBoolean("IsReleaseBranch")) note("릴리즈 브랜치에서는 openpilot 종방향 제어(알파) 토글이 숨겨집니다.");
    else {
      View alpha = toggleRow("AlphaLongitudinalEnabled", "openpilot 종방향 제어 (알파)",
          "openpilot 이 가감속합니다 (알파). 이 차(SCC 버스 2 개조)는 레이더가 켜진 채라 레이더 AEB 가 유지되고, "
              + "레이더가 AEB 를 거는 동안은 레이더 신호가 그대로 차로 갑니다. 바꾸면 시동이 켜져 있을 때 openpilot 이 다시 시작됩니다.", true);
      refreshers.add(() -> alpha.setVisibility(st.optBoolean("alpha_avail") || vals.optBoolean("AlphaLongitudinalEnabled") ? VISIBLE : GONE));
    }
    choiceRow("LongitudinalPersonality", "주행 성향",
        "표준을 추천합니다. 공격적은 앞차를 더 가깝게 따라가고 가감속이 강합니다. 편안함은 앞차와 더 멀리 떨어집니다. "
            + "핸들의 갭 버튼과 연동 (1단계 공격적, 2·3단계 표준, 4단계 편안함).", new String[]{"공격적", "표준", "편안함"});
    // s20: no 초기 최대 속도 row (MAD sets the speed from SET / RES, g_blinker); speedRow() stays for a revert
    section("가감속");
    note("크루즈 버튼·가속페달·브레이크 재개 설정은 '크루즈' 메뉴에 있습니다.");
    extraStepper("S20StopDistance", "정지 거리", "멈춘 앞차 뒤에 서는 거리 (콤마 기본 6.0 m). openpilot 종방향(알파)에서만.",
        5, 40, 90, n -> String.format(Locale.US, "%.1f m", n / 10.0), null);
    extraStepper("S20ComfortBrake", "감속 세기", "앞차·정지 때 계획하는 편안한 감속 (콤마 기본 2.5 m/s²). 크면 더 늦게·세게, "
            + "작으면 더 일찍·부드럽게 감속합니다. openpilot 종방향(알파)에서만.",
        10, 200, 350, n -> String.format(Locale.US, "%.2f m/s²", n / 100.0), null);
    extraChoice("S20DriveMode", "주행 모드",
        "차간 거리(갭)와 따로 가감속 성격을 정합니다. 핸들 갭 버튼을 1초 누르면 연비 → 안전 → 일반 → 고속 순서로 바뀝니다. "
            + "연비: 가속 0.9배·차간 1.1배. 안전: 가속 0.8배·차간 1.2배·감속 일찍. 일반: 그대로. "
            + "고속: 가속 1.2배 (앞차 계획은 그대로), 신호 정지 끔 (커브 감속은 그대로). openpilot 종방향(알파)에서만.",
        new String[]{"연비", "안전", "일반", "고속"}, new int[]{1, 2, 3, 4});
    extraToggle("S20DriveModeAuto", "주행 모드 자동 전환",
        "앞차가 서거나 정체로 느리게 따라가면 안전 모드로 바꾸고, 앞차가 출발하거나 흐름이 풀리면 고른 모드로 돌아갑니다. "
            + "화면 칩 위에 AUTO 표시. 갭 버튼이나 이 화면으로 모드를 직접 고르면 이번 주행 동안은 자동 전환을 쉽니다 "
            + "(다음 시동 때, 또는 이 설정을 껐다 켜면 다시 자동).");
    extraToggle("S20SignalStopGo", "신호 정지·출발",
        "주행 모델이 빨간불에 서고 초록불에 출발합니다(커브·흐름 감속 포함). 화면에 '신호 정지'·'신호 출발'만 띄우고 소리는 없습니다. "
            + "끄면 (또는 고속 모드에서는) 빨간불 정지만 빼고 커브 감속 등 모델 감속은 그대로 둡니다. openpilot 종방향(알파)에서만.");
    extraToggle("S20LeadSlowdown", "앞차 접근 시 미리 감속",
        "느린 앞차에 빠르게 다가가면 설정속도를 1초에 걸쳐 미리 낮춰 부드럽게 속도를 줄입니다 (화면의 설정속도는 그대로). "
            + "앞차와 속도가 맞으면 원래 설정속도로 돌아갑니다. openpilot 종방향(알파)에서만.");
  }

  /** g_blinker's 네비MAP panel: navigation apps and camera slowdown, curve slowdown, the S20 HUD phone, the stock HUD */
  private void naviMap() {
    navi();
    curve();
    hud();
  }

  /** navigation apps on the main phone (TMAP / NAVER / Kakao LSPosed modules, like g_blinker) -> s20navid -> speed control */
  private void navi() {
    textRow("내비 연결", () -> {
      JSONObject n = latestNavi();
      if (n == null || !n.optBoolean("conn")) return "연결 안 됨 — 메인폰 내비 모듈이 같은 와이파이에서 S20 을 자동으로 찾습니다";
      String src = n.optString("source");
      return "연결됨: " + (src.equals("tmap") ? "티맵" : src.equals("naver") ? "네이버" : src.equals("kakao") ? "카카오내비" : src);
    });
    extraChoice("S20NaviApp", "내비 앱", "받을 내비 앱. 자동은 지금 보내고 있는 앱을 씁니다. "
        + "S20 허드 연동 때는 허드 앱이 이 앱을 띄우므로 '자동' 대신 쓰는 앱을 고르세요.",
        new String[]{"끔", "티맵", "네이버", "카카오", "자동"}, new int[]{0, 1, 2, 3, 4});
    extraToggle("S20NaviSpeedCtrl", "과속카메라·방지턱 감속",
        "내비의 과속카메라, 방지턱, 구간단속에 맞춰 openpilot 이 미리 감속합니다 (openpilot 종방향 제어일 때). "
            + "끄면 표시만 합니다.");
    extraStepper("AutoNaviSpeedBumpSpeed", "방지턱 통과 속도", "방지턱 위를 지나는 속도", 5, " km/h");
    extraStepper("AutoNaviSpeedSafetyFactor", "카메라 목표 속도", "제한속도 대비 % (105 = 제한 60 이면 63 km/h, 계기판 오차 보정)", 1, " %");
    extraStepper("AutoNaviSpeedCtrlEnd", "카메라 도착 여유", "카메라 몇 초 전까지 목표 속도로 줄일지", 1, " 초");
    extraStepper("AutoNaviSpeedDecelRate", "감속 세기", "카메라 앞 감속 (80 = 0.8 m/s²)", 10, "");
    extraStepper("AutoNaviSectionBoost", "구간단속 보상 가속", "구간 평균이 낮을 때 제한보다 더 낼 수 있는 속도 (0 = 끔)", 5, " km/h");
    note("S20 허드 폰에 내비 모듈(티맵/네이버/카카오 LSPosed)이 있어야 합니다. 같은 와이파이(핫스팟)면 따로 설정할 것은 없습니다. "
        + "허드 앱 연동과 화면 설정은 아래 'S20 허드'에 있습니다.");
  }

  // g_blinker Bluetooth remote: functions (hud_remote.ALL_COMMANDS) and their names on the screen
  private static final String[] REMOTE_ACTIONS = {"res", "set", "cancel", "gap", "res_long", "set_long", "lane_left", "lane_right",
      "nav_toggle", "nav_tmap", "nav_naver", "hud_box", "voice", "noo_toggle"};
  private static final String[] REMOTE_NAMES = {"RES (+1)", "SET (-1)", "취소", "갭", "RES 길게 (+10)", "SET 길게 (-10)", "차로 좌",
      "차로 우", "맵 전환", "티맵", "네이버", "정보 박스", "음성", "NOO 켜기/끄기"};
  private static final String[] GESTURES = {"short", "long", "double"};
  private int learnGesture = 0;

  /** curve slowdown (in the 네비MAP panel, as g_blinker) */
  private void curve() {
    section("커브 감속");
    extraToggle("TurnVisionControl", "커브 감속", "카메라(모델)가 보는 앞길의 커브로 미리 감속합니다 (오파 가감속일 때). "
        + "NOO 가 켜져 있으면 내비 경로선의 커브도 씁니다. 콤마 기본 커브 감속은 그대로 있고 더 느린 쪽이 적용됩니다.");
    extraStepper("AutoCurveSpeedFactor", "카메라 커브 민감도", "카메라로 본 커브를 몇 % 로 볼지 (클수록 더 일찍·많이 감속)", 10, " %", 50, 300);
    extraStepper("MapTurnSpeedFactor", "경로 커브 속도 비율", "내비 경로 곡률로 계산한 통과 속도에 곱하는 % (작을수록 더 느리게)", 5, " %", 50, 150);
    extraStepper("AutoCurveSpeedLowerLimit", "커브 최저 속도", "커브 목표 속도가 이 아래로는 안 내려감", 5, " km/h", 5, 80);
    extraStepper("AutoCurveSpeedDecelRate", "커브 감속 세기", "0 = 카메라 감속 세기와 같게 (×0.01 m/s²)", 10, "", 0, 300);
  }

  /** g_blinker's 조향 panel (VIPPanel): where in the lane, the steering tune, lane change assist */
  private void steering() {
    toggleRow("IsLdwEnabled", "차선 이탈 경고", "50 km/h 이상에서 깜빡이 없이 차선을 넘으면 경고합니다.", false);
    section("차로 안 위치");
    extraStepper("LatOffsetCm", "좌우 오프셋", "차로 안에서 달리는 위치 (+ 왼쪽, - 오른쪽, 드래곤파일럿과 같은 방식). 폰이 앞유리 가운데가 "
        + "아니게 달려 차가 한쪽으로 치우치면 그 반대로 맞추세요. ±5 cm 부터 조금씩. 1초 안에 반영.", 1, " cm", -15, 15);
    section("조향 튜닝");
    note("기본은 콤마 자동 학습 그대로입니다 (토크·SR·지연). 아래를 바꾸면 1초 안에 반영되고, 숫자를 기본값으로 돌리면 원래대로입니다.");
    extraToggle("LateralTorqueCustom", "토크 직접 설정", "켜면 학습값(torqued) 대신 아래 토크 값으로 조향합니다. 끄면 다시 학습값을 씁니다. "
        + "DH 기본 튜닝: 토크 계수 2780, 마찰 98.");
    extraStepper("LateralTorqueAccelFactor", "토크 계수 (LatAccelFactor)", "×0.001. 클수록 같은 커브에 토크를 적게 씀 (조향이 약해짐), "
        + "작을수록 강해짐. 토크 직접 설정이 켜져 있을 때만", 20, "", 500, 5000);
    extraStepper("LateralTorqueFriction", "마찰 (Friction)", "×0.001. 작은 조향에서 미는 힘. 크면 직진에서 꿈틀댈 수 있음. "
        + "토크 직접 설정이 켜져 있을 때만", 2, "", 0, 300);
    extraStepper("LateralTorqueKpV", "P 게인 (고속)", "×0.01. 목표와 차이를 바로 고치는 힘 (콤마 기본 80). 크면 빠르지만 출렁일 수 있음. "
        + "토크 직접 설정이 켜져 있을 때만", 5, "", 10, 300);
    extraStepper("LateralTorqueKiV", "I 게인", "×0.01. 남는 차이를 천천히 고치는 힘 (콤마 기본 15). 토크 직접 설정이 켜져 있을 때만", 1, "", 0, 100);
    extraStepper("LateralTorqueKf", "피드포워드 배율", "×0.01. 예측 토크의 세기 (100 = 그대로). 커브가 약하면 올리고 과하면 내림. "
        + "토크 직접 설정이 켜져 있을 때만", 5, " %", 50, 200);
    extraStepper("SteerRatioRate", "SR 배율", "학습된 조향비(SR)에 곱하는 비율 (100 = 학습값 그대로). 커브에서 덜 돌면 낮추고, 더 돌면 높임", 1, " %", 30, 200);
    extraStepper("CustomSR", "SR 고정", "×0.1. 0 = 끔 (학습값 사용). 값을 넣으면 학습값과 배율 대신 이 조향비로 고정", 1, "", 0, 300);
    extraStepper("SteerActuatorDelay", "조향 지연", "×0.01초. 0 = 학습값(lagd) 사용. 값을 넣으면 그 지연으로 고정 (커브 진입이 늦으면 올림)", 1, "", 0, 100);
    extraStepper("S20PathFactor", "커브 곡률 배율", "모델이 원하는 곡률에 곱하는 비율 (100 = 모델 그대로, 기본 96). "
        + "커브 안쪽으로 파고들면 낮추고, 바깥으로 밀리면 올림", 1, " %", 90, 110);
    extraToggle("S20LaneLines", "차선 모드", "켜면 차선이 잘 보일 때 두 차선의 가운데를 따라 조향합니다 (차선 경로 MPC). 차선이 흐리거나 "
        + "하나만 보이면 그만큼 모델 경로를 섞고, 차로변경 중에는 차선을 보지 않습니다. 끄면 모델이 정한 곡률 그대로 (기본). 좌우 오프셋은 "
        + "차선 모드에서도 적용됩니다.");
    extraStepper("S20FrictionThreshold", "마찰 보정 기준", "×0.01 m/s². 조향 오차가 이만큼이면 마찰 보정을 다 씀 (기본 30, 콤마 20). "
        + "크면 작은 오차에 덜 밀어 직진에서 덜 꿈틀대고, 작으면 작은 오차에도 빨리 반응", 1, "", 10, 50);
    extraToggle("NNFF", "NNFF (신경망 피드포워드)", "제네시스 DH 신경망 모델(2023년 다른 DH 차량 데이터)로 조향 토크를 예측합니다. "
        + "핸들을 잡지 않을 때(조향 꺼짐)만 바뀝니다. 순정 토크 한도 기준으로 학습돼서, 토크 409 차량은 반응이 다를 수 있습니다.");

    section("차로변경");
    extraToggle("LaneChangeEnabled", "차로변경 보조", "깜빡이와 핸들 입력으로 차로변경을 돕습니다 (끄면 콤마 기본). "
        + "리모컨·NOO 차로변경도 이 설정이 켜져 있어야 합니다. 주변은 운전자가 확인하세요.");
    extraToggle("AutoLaneChangeEnabled", "자동 차로변경", "깜빡이 뒤 핸들 입력 없이 차로변경을 시작합니다 (시험 기능).");
    extraChoice("AutoLaneChangeTimer", "자동 차로변경 대기", "깜빡이 뒤 기다리는 시간",
        new String[]{"즉시", "0.1초", "0.5초", "1초", "1.5초", "2초"}, new int[]{0, 1, 2, 3, 4, 5});
    extraStepper("AutoLaneChangeSpeed", "차로변경 최저 속도", "깜빡이·자동 차로변경을 허용하는 최저 속도", 5, " km/h", 0, 100);
  }

  /** g_blinker's NOO panel: NOO, auto overtake, the Bluetooth remote and the DH B-CAN ESP32 blinker (s20/glb) */
  private void noo() {
    section("NOO (내비 연동 주행)");
    extraToggle("NavigationOnOpenpilot", "NOO", "내비 경로로 회전조향과 분기·권장차로 차로변경을 합니다. 차로변경은 현재 차로·차로 수·도로경계·BSD 가 "
        + "모두 확실할 때만 합니다. 내비(티맵 권장) 연결 필요.");
    extraChoice("NooMode", "NOO 모드", "회전조향+차로준비+회전감속 / 회전조향+차로준비 / 차로준비만 / 회전감속만",
        new String[]{"전부", "감속 없이", "차로만", "감속만"}, new int[]{0, 1, 2, 3});
    extraStepper("NooLaneChangeSpeed", "NOO 차로준비 최저 속도", "일반 NOO 차로준비 최저 속도", 5, " km/h", 10, 60);
    extraToggle("NooTurnPocket", "회전차로 저속 대기", "좌·우회전 차로 준비를 정차 중에도 유지합니다 (10 km/h 이상, 옆 차로·경계·BSD 확인 후 진입).");
    extraStepper("NooHighwayPrepare", "고속도로 출구 준비 거리", "고속도로 분기에서 차로 준비를 시작하는 최대 거리", 100, " m", 0, 2000);
    extraStepper("NooLaneChangeDelay", "NOO 차로변경 대기", "깜빡이 켜고 기다린 뒤 시작 (10 = 1초)", 1, "", 0, 30);
    extraStepper("NooTurnSpeed", "NOO 회전 속도", "NOO 회전 구간 목표 속도 (모드 '전부'·'감속만', 오파 가감속일 때)", 5, " km/h", 20, 60);
    extraStepper("NooTurnEndTime", "NOO 회전감속 준비", "회전 몇 초 전까지 목표 속도로 줄일지", 1, " 초", 2, 12);
    extraChoice("LaneChangeNeedTorque", "리모컨·NOO 차로변경 시작", "사용 안 함 / 조건이 맞으면 바로 / 핸들을 같은 방향으로 살짝 밀어야 시작",
        new String[]{"안 함", "바로", "핸들 밀기"}, new int[]{-1, 0, 1});
    extraChoice("NooRouteSteer", "경로 모양 조향", "회전 60 m 앞, 50 km/h 이하에서 내비 경로선의 모양을 조향에 섞습니다 (20 km/h 이하 최대 60%). "
        + "핸들을 잡거나 반대로 틀면 바로 꺼짐. 표시만: 섞는 비율만 계산해 보여 줌.",
        new String[]{"끔", "표시만", "조향"}, new int[]{0, 1, 2});
    textRow("경로 조향 비율", () -> {
      JSONObject n = latestNavi();
      JSONObject r = n != null ? n.optJSONObject("route_steer") : null;
      return r == null ? "–" : String.format(java.util.Locale.US, "%d%%%s", Math.round(r.optDouble("blend") * 100), r.optInt("mode") == 1 ? " (표시만)" : "");
    });
    textRow("NOO 상태", () -> {
      JSONObject n = latestNavi();
      return n != null && n.optBoolean("conn") ? "내비 연결됨" : "내비 연결 안 됨 (네비MAP 메뉴 참고)";
    });

    section("자동 추월");
    extraStepper("S20OvertakeSpeed", "자동 추월", "0 = 끔. 고속도로(내비 제한속도 80 km/h 이상)에서 레이더 앞차(20~100 m)가 설정 속도보다 "
        + "이만큼 느린 상태로 1.5초 지나면 왼쪽 차로로 추월합니다. 왼쪽 차로선·도로경계·BSD 가 확인될 때만, 경로의 회전·분기·톨게이트 "
        + "2 km 앞에서는 안 함. 차로변경 보조가 켜져 있어야 하고, ESP32 자동 깜빡이를 권장합니다. 버스전용차로 구간에서는 끄세요. "
        + "주변은 운전자가 확인하세요.", 5, " km/h", 0, 40);
    extraChoice("S20OvertakeStart", "추월 시작", "핸들 밀기: 깜빡이가 켜지면 운전자가 핸들을 그쪽으로 살짝 밀어야 시작 / "
        + "바로: 깜빡이 3초 뒤 스스로 시작 ('리모컨·NOO 차로변경 시작'이 핸들 밀기면 추월도 핸들 밀기)",
        new String[]{"핸들 밀기", "바로"}, new int[]{0, 1});
    extraToggle("S20OvertakeReturn", "추월 후 오른쪽 복귀", "앞차를 충분히 지나고 오른쪽 차로선·도로경계·BSD 가 1초 비면 "
        + "원래 차로로 돌아갑니다 (90초 안에 못 하면 그대로 둠).");
    extraStepper("S20OvertakeMinSpeed", "추월 최저 속도", "이 속도 아래에서는 추월하지 않음", 5, " km/h", 30, 100);

    section("블루투스 리모컨");
    extraToggle("BtRemoteEnabled", "리모컨 사용", "S20(오파)에 직접 페어링한 블루투스 리모컨으로 크루즈 버튼·차로변경·맵 전환 등을 보냅니다. "
        + "오파 가감속을 처음 켜는 건 핸들의 SET/RES 로 하세요 (판다는 차의 실제 버튼만 믿음). 바꾸면 다음 시동부터.");
    textRow("리모컨 연결", () -> {
      JSONObject n = latestNavi();
      JSONObject r = n != null ? n.optJSONObject("remote") : null;
      if (r == null) return vals.optInt("BtRemoteEnabled") == 1 ? "상태 없음 (리모컨 대기)" : "꺼짐";
      int link = r.optInt("link");
      return link == 2 ? "연결됨" : link == 1 ? "절전 · 눌러 깨우기" : link == 3 ? "연결 끊김 (비정상)" : "연결 안 됨";
    });
    buttonRow("리모컨 페어링", () -> "안드로이드 블루투스 설정을 엽니다. 리모컨을 페어링 모드로 두고 목록에서 고르세요.", "열기", false,
        () -> root("블루투스 설정", "bt_settings"));
    LinearLayout gr = row("학습할 누름", "아래 기능의 '학습' 을 누른 뒤 리모컨 버튼을 누르세요 (P단 정차 또는 시동 끈 상태).");
    Button[] gb = new Button[3];
    String[] gl = {"짧게", "길게", "두 번"};
    for (int i = 0; i < 3; i++) {
      final int idx = i;
      gb[i] = button(gl[i], BTN);
      gb[i].setOnClickListener(v -> { learnGesture = idx; paint(gb, idx); });
    }
    actions(gr, gb);
    paint(gb, learnGesture);
    for (int i = 0; i < REMOTE_ACTIONS.length; i++) {
      final String action = REMOTE_ACTIONS[i];
      buttonRow(REMOTE_NAMES[i], () -> learnedFor(action), "학습", true,
          () -> send("remote_learn", null, action + "|" + GESTURES[learnGesture]));
    }
    textRow("학습 상태", () -> {
      if (!vals.optString("BtRemoteLearn").isEmpty()) return "리모컨 버튼을 누르세요...";
      return or(vals.optString("BtRemoteStatus"), "–");
    });
    buttonRow("학습 지우기", () -> "배운 버튼과 리모컨을 모두 지웁니다 (다음에 학습한 리모컨이 새로 정해짐).", "지우기", true,
        () -> confirm("리모컨 학습 지우기", "배운 버튼을 모두 지울까요?", "지우기", () -> send("remote_clear", null, null)));
    extraStepper("RemoteLaneChangeDelay", "리모컨 차로변경 대기", "깜빡이 켜고 기다린 뒤 시작 (10 = 1초)", 1, "", 0, 30);
    extraStepper("CruiseButtonLongDelay", "길게 누름 판정", "RES/SET 길게 누름 판정 시간 (×0.01초)", 5, "", 30, 150);

    section("ESP32 자동 깜빡이 (B-CAN)");
    extraToggle("DhBcanBlinker", "자동 깜빡이", "리모컨·NOO 차로변경 때 B-CAN ESP32(같은 핫스팟)에 원터치 깜빡이를 요청해 외부 램프를 5번 깜빡입니다. "
        + "레버로 시작한 차로변경은 건드리지 않습니다.");
    extraToggle("DhBcanBlinkerCancel", "차로변경 끝나면 끄기", "차선을 넘으면(차선 인식, 없으면 2초 뒤) 남은 원터치 점멸을 끕니다.");
    extraToggle("DhBcanBlinkerHold", "리모컨 깜빡이 유지", "리모컨 좌/우를 누르면 반대쪽을 누를 때까지 계속 깜빡입니다.");
    textRow("ESP32 연결", () -> {
      JSONObject n = latestNavi();
      JSONObject b = n != null ? n.optJSONObject("blinker") : null;
      if (b == null) return vals.optInt("DhBcanBlinker") == 1 ? "상태 없음 (ESP32 가 같은 핫스팟에 있는지 확인)" : "꺼짐";
      String base = b.optInt("link") == 2 ? "연결됨 (신호 " + b.optInt("rssi") + " dBm)" : "연결 안 됨";
      if (b.has("dir")) base += " · 최근 " + b.optString("dir") + (b.optBoolean("ok") ? " 성공" : " 실패 " + b.optString("why"));
      return base;
    });
  }

  private String learnedFor(String action) {
    try {
      JSONObject m = new JSONObject(or(vals.optString("BtRemoteMapping"), "{}"));
      StringBuilder sb = new StringBuilder();
      for (java.util.Iterator<String> it = m.keys(); it.hasNext(); ) {
        String k = it.next();
        if (action.equals(m.optString(k))) {
          String g = k.substring(k.lastIndexOf('@') + 1);
          sb.append(sb.length() > 0 ? ", " : "").append(k.substring(0, k.lastIndexOf('@'))).append(' ')
              .append(g.equals("short") ? "짧게" : g.equals("long") ? "길게" : "두 번");
        }
      }
      return sb.length() > 0 ? "학습됨: " + sb : "학습 안 됨";
    } catch (Exception e) {
      return "학습 안 됨";
    }
  }

  /** the S20 HUD phone's Remote HUD app (s20/hud/remote_hud.py), settings as g_blinker's S20HUD group */
  private void hud() {
    section("S20 허드");
    extraToggle("S20Hud", "S20 허드 연동",
        "S20 허드 폰의 Remote HUD 앱에 속도·설정속도·차선·앞차·카메라 감속·경로 안내·지도를 보냅니다 "
            + "(UDP 7210, 그림 TCP 7211). 허드 앱이 자동으로 찾아 붙습니다.");
    textRow("허드 연결", () -> {
      JSONObject n = latestNavi();
      JSONObject h = n != null ? n.optJSONObject("hud") : null;
      if (vals.optInt("S20Hud") != 1) return "꺼짐";
      if (h == null || !h.optBoolean("connected")) return "허드 앱을 찾는 중 (같은 와이파이·핫스팟인지, 허드 앱이 켜져 있는지 확인)";
      return "연결됨: " + h.optString("ip");
    });

    section("허드 화면 구성");
    extraChoice("EonClusterHudOutputMode", "출력 모드", "주행·지도·시스템 / 실시간 디버그 / S20 리모트(폰 상태 진단)",
        new String[]{"주행", "디버그", "리모트"}, new int[]{1, 2, 3});
    extraChoice("EonClusterHudLayoutMode", "배치", "3분할: 주행 + 지도 + 시스템 정보 / 2분할: 주행 + 지도만 (오른쪽 정보판 숨김, 지도 폭 확장)",
        new String[]{"3분할", "2분할"}, new int[]{1, 2});
    extraChoice("EonClusterHudNaviLayout", "네비모드", "주행모드: 위 배치 그대로 / 네비모드: 지도 8 : 주행 2 / 자동: 길안내 중 네비모드, "
            + "안내가 끝나고 5초 뒤 주행모드. 네비모드에서는 내비 지도도 가로로 넓게 받습니다.",
        new String[]{"주행", "네비", "자동"}, new int[]{0, 1, 2});
    extraStepper("EonClusterHudMapScaleTmap", "네비모드 지도 크기 · 티맵", "내비 앱 원본 지도 = 100. 작을수록 넓게, 최대 200. 기본 70", 5, " %", 30, 200);
    extraStepper("EonClusterHudMapScaleNaver", "네비모드 지도 크기 · 네이버", "내비 앱 원본 지도 = 100. 작을수록 넓게, 최대 200. 기본 70", 5, " %", 30, 200);
    extraStepper("EonClusterHudMapScaleKakao", "네비모드 지도 크기 · 카카오", "내비 앱 원본 지도 = 100. 작을수록 넓게, 최대 200. 기본 70", 5, " %", 30, 200);
    extraChoice("EonClusterHudScreenMode", "화면 모드", "자동(길안내 / 주행리포트) / 실시간 디버그 / 주행리포트 고정",
        new String[]{"자동", "디버그", "리포트"}, new int[]{1, 2, 3});
    extraChoice("EonClusterHudInfoBox", "정보 박스", "주행패널 오른쪽: HUD 정보(온도·CPU·TPMS·LIMIT) / 주행요약(시간·거리·속도·자동주행·급가감속). "
            + "경고 팝업은 어느 쪽이든 그 위에 뜹니다.",
        new String[]{"HUD 정보", "주행요약"}, new int[]{1, 2});
    extraChoice("EonClusterHudRadarInfo", "앞차 정보", "숨김 / 상대속도 / 거리 + 상대속도",
        new String[]{"숨김", "상대속도", "거리+속도"}, new int[]{0, 3, 4});
    extraToggle("EonClusterHudNavRoute", "내비 경로 선", "가까운 거리에서 모델 경로와 맞을 때만 내비 경로를 반투명 선으로 표시합니다.");
    extraChoice("EonClusterHudJunction", "분기 실사", "티맵 분기 실사 이미지와 도착정보 바: 끔 / 실사만 / 실사 + 도착·분·km 바",
        new String[]{"끔", "실사", "실사+바"}, new int[]{0, 1, 2});
    extraToggle("EonClusterHudTmapIcon", "티맵 회전 그림",
        "끔(기본): 앱 내장 화살표. 켬: 티맵 compact 그림(화살표+거리+도로명 배너라 검은 박스나 중복으로 보일 수 있음).");
    extraChoice("EonClusterHudLanguage", "언어", "허드 앱 글자", new String[]{"한국어", "English"}, new int[]{0, 1});

    section("허드 밝기·테마");
    extraStepper("EonClusterHudBrightness", "밝기", "0 = 주야간 자동, 1~100 고정", 5, "", 0, 100);
    extraStepper("EonClusterHudDayBrightness", "주간 밝기", "자동 밝기(0)일 때 오전 7시 ~ 오후 7시", 5, "", 1, 100);
    extraStepper("EonClusterHudNightBrightness", "야간 밝기", "자동 밝기(0)일 때 오후 7시 ~ 다음 날 오전 7시", 5, "", 1, 100);
    extraChoice("EonClusterHudTheme", "테마", "자동: 지도 배경 밝기에 맞춰 전환 (판별 안 되면 시간 기준) / 다크 / 라이트",
        new String[]{"자동", "다크", "라이트"}, new int[]{0, 1, 2});

    section("허드 주행 화면");
    extraToggle("EonClusterHudGuardrail", "가드레일", "모델이 인식한 도로 경계 위에만 세웁니다. 경계가 없으면 안 나옵니다.");
    extraStepper("EonClusterHudHaze", "원경 흐림", "지평선 근처를 배경색으로 흐리는 정도 (0 끔, 기본 55)", 5, " %", 0, 100);
    extraStepper("EonClusterHudRoadZ", "오르막·내리막 강도", "100 = 모델 그대로, 0 = 평지, 음수 = 위아래 반전 (오르막이 꺼져 보이면 -100)", 10, " %", -300, 300);
    extraStepper("EonClusterHudPitchDyn", "차체 기울기 반영", "가감속·요철로 차가 기울 때 수평선이 따라 움직이는 정도 (0 끔, 기본 60)", 10, " %", 0, 200);
    extraStepper("EonClusterHudViewPitch", "수평선 보정", "0.1도 단위. + 면 도로가 아래로, - 면 위로. 정지 상태에서 실제 도로 소실점에 맞추세요.", 1, " ×0.1°", -50, 50);

    section("허드 화면 방향");
    extraChoice("EonClusterHudOrientation", "회전", "허드 폰 거치 방향", new String[]{"기본", "180도"}, new int[]{0, 2});
    extraToggle("EonClusterHudMirror", "좌우 미러", "유리 반사용: 화면 전체를 좌우로 뒤집습니다.");
    extraToggle("EonClusterHudPathFlip", "주행화면 좌우반전", "주행 장면만(경로·차선·차량·배경·가드레일) 뒤집고 글자는 그대로 둡니다.");

    section("허드 성능");
    extraStepper("EonClusterHudFps", "허드 FPS", "주행정보 송신·허드 렌더링 속도. 권장 10, 0 = 화면 정지(연결 유지)", 1, "", 0, 15);
    extraStepper("EonClusterHudMapFps", "지도 FPS", "내비 지도 수신·전송 속도. 권장 3, 부하 최소 2, 움직임 우선 5", 1, "", 2, 5);
    extraStepper("EonClusterHudJpegQuality", "JPEG 품질", "허드 앱이 만드는 화면 품질. 권장 55, 선명도 우선 60", 5, "", 20, 95);
    note("값은 바로 허드 앱에 반영됩니다 (1초 안). APM 의 S20HUD 항목과 같은 설정입니다.");

    section("순정 HUD (M-CAN)");
    extraToggle("McanHudTbt", "순정 HUD 사용 (M-CAN)",
        "M-CAN 켜기/끄기. 내비 회전 안내(화살표·거리·방면)·과속카메라·톨게이트를 차의 순정 HUD 에 M-CAN(판다 버스 1)으로 보냅니다. "
            + "아래 표시 항목(시계·도착 시각 등)은 이게 켜져 있을 때만 동작합니다 (M-CAN 기록은 따로). "
            + "판다와 차 M-CAN 사이에 저속(내결함)↔고속 CAN 변환기가 있어야 합니다. 변환기 없이 켜지 마세요. "
            + "순정 내비는 목적지 없이 두세요. 판다 펌웨어(S20 패치) 필요, 다음 시동부터 적용.");
    extraToggle("McanHudCameraText", "카메라 거리 글자", "카메라350m, 후면단속300m, 구간3.2km 89 처럼 남은 거리(구간은 평균속도). 끄면 후면단속·구간단속 글자만.");
    extraToggle("McanHudClock", "시계", "방향 글자 자리에 시계(오후 3:25): 다음 안내까지 1km 이상 직진과 정차 중에만.");
    extraToggle("McanHudEta", "도착 시각", "1km 이상 직진 구간에서 방향 이름 대신 도착 예정 시각(도착 오후 3:40). 끄면 시계 설정을 따름.");
    extraToggle("McanHudSignalTime", "신호 남은 시간", "정차 중 앞 신호가 빨간불이고 신호 정보(C-ITS)가 있으면 남은 시간(신호 23초).");
    extraToggle("McanHudLeadGo", "앞차 출발", "정차 중 앞차가 출발했는데 내 차가 서 있으면 '앞차 출발' (최대 10초).");
    extraToggle("McanHudSignalStopGo", "신호 정지·출발", "롱컨의 '신호 정지·출발'이 켜져 있을 때 '신호 정지'·'신호 출발'. "
        + "달리는 중에는 직진 안내일 때만(회전 이름 유지), 정차 중에는 신호 남은 시간이 있으면 그쪽을 먼저.");
    extraToggle("S20McanLog", "M-CAN 기록", "주행 중 M-CAN(판다 버스 1) 프레임을 /root/mcan_logs 에 candump 형식으로 저장합니다 "
        + "(순정 HUD·내비 분석용, 우리가 보낸 프레임 포함). 50MB마다 새 파일, 합쳐서 300MB를 넘으면 오래된 것부터 지움. "
        + "SFTP(포트 8022)로 가져갑니다.");
  }

  private JSONObject latestNavi() {
    try { return ui.get().optJSONObject("navi"); } catch (Exception e) { return null; }
  }

  private void extraToggle(String key, String title, String desc) {
    LinearLayout r = row(title, desc);
    Button sw = button("", BTN);
    sw.setMinWidth(dp(120));
    sw.setOnClickListener(v -> send("put_extra", key, vals.optInt(key) == 1 ? 0 : 1));
    actions(r, sw);
    refreshers.add(() -> {
      boolean on = vals.optInt(key) == 1;
      sw.setText(on ? "켜짐" : "꺼짐");
      sw.setBackground(round(on ? GREEN : Color.rgb(90, 90, 90), 30));
      sw.setEnabled(online); sw.setAlpha(online ? 1f : 0.4f);
    });
  }

  private void extraChoice(String key, String title, String desc, String[] labels, int[] values) {
    LinearLayout r = row(title, desc);
    Button[] bs = new Button[labels.length];
    for (int i = 0; i < labels.length; i++) {
      final int idx = i;
      bs[i] = button(labels[i], BTN);
      bs[i].setOnClickListener(v -> { send("put_extra", key, values[idx]); paint(bs, idx); });
    }
    actions(r, bs);
    refreshers.add(() -> {
      for (Button b : bs) { b.setEnabled(online); b.setAlpha(online ? 1f : 0.4f); }
      if (!fresh(key)) for (int i = 0; i < values.length; i++) if (values[i] == vals.optInt(key)) paint(bs, i);
    });
  }

  private void extraStepper(String key, String title, String desc, int step, String unit) {
    extraStepper(key, title, desc, step, unit, Integer.MIN_VALUE, Integer.MAX_VALUE);
  }

  private void extraStepper(String key, String title, String desc, int step, String unit, int lo, int hi) {
    extraStepper(key, title, desc, step, unit, lo, hi, null);
  }

  /** label: what the current value means, shown under the description (null: none) */
  private void extraStepper(String key, String title, String desc, int step, String unit, int lo, int hi,
                            java.util.function.IntFunction<String> label) {
    extraStepper(key, title, desc, step, lo, hi, n -> n + unit, label);
  }

  /** fmt: how a stored value is shown (e.g. 60 -> "6.0 m"). Under the description: the default, "변경됨" when the value
   *  differs and a "기본값으로" button (writes the default back, s20/ui/settings_bridge.py reset_extra) */
  private void extraStepper(String key, String title, String desc, int step, int lo, int hi,
                            java.util.function.IntFunction<String> fmt, java.util.function.IntFunction<String> label) {
    LinearLayout r = row(title, desc);
    TextView v = text(getContext(), "", 22, Color.WHITE, true);
    v.setGravity(Gravity.CENTER); v.setMinWidth(dp(150));
    TextView meaning = null;
    if (label != null) {
      meaning = text(getContext(), "", 17, Color.rgb(120, 200, 255), true);
      meaning.setPadding(0, dp(8), dp(24), 0);
      r.addView(meaning);
    }
    final TextView mv = meaning;
    java.util.function.IntConsumer shown = n -> { v.setText(fmt.apply(n)); if (mv != null) mv.setText(label.apply(n)); };
    Button minus = button("–", BTN), plus = button("+", BTN);
    minus.setOnClickListener(x -> { int n = Math.max(lo, Math.min(hi, vals.optInt(key) - step)); send("put_extra", key, n); shown.accept(n); });
    plus.setOnClickListener(x -> { int n = Math.max(lo, Math.min(hi, vals.optInt(key) + step)); send("put_extra", key, n); shown.accept(n); });
    actions(r, minus, v, plus);
    // default / changed / reset
    LinearLayout foot = new LinearLayout(getContext());
    foot.setOrientation(LinearLayout.HORIZONTAL);
    foot.setGravity(Gravity.CENTER_VERTICAL);
    foot.setPadding(0, dp(6), dp(24), 0);
    TextView def = text(getContext(), "", 15, GREY, false), changed = text(getContext(), "  ·  변경됨", 15, ORANGE, true);
    Button reset = button("기본값으로", BTN);
    reset.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
    reset.setPadding(dp(16), 0, dp(16), 0);
    foot.addView(def);
    foot.addView(changed);
    foot.addView(new View(getContext()), new LinearLayout.LayoutParams(0, 1, 1));
    foot.addView(reset, new LinearLayout.LayoutParams(LayoutParams.WRAP_CONTENT, dp(44)));
    r.addView(foot);
    reset.setOnClickListener(x -> {
      if (!defaults.has(key)) return;
      int d = defaults.optInt(key);
      send("reset_extra", key, d);
      shown.accept(d);
      for (Runnable f : refreshers) f.run();
    });
    refreshers.add(() -> {
      minus.setEnabled(online); plus.setEnabled(online);
      if (!fresh(key)) shown.accept(vals.optInt(key));
      boolean known = defaults.has(key), diff = known && vals.optInt(key) != defaults.optInt(key);
      foot.setVisibility(known ? VISIBLE : GONE);
      def.setText(known ? "기본값 " + fmt.apply(defaults.optInt(key)) : "");
      changed.setVisibility(diff ? VISIBLE : GONE);
      reset.setVisibility(diff ? VISIBLE : INVISIBLE);  // INVISIBLE: the row keeps its height
      reset.setEnabled(online); reset.setAlpha(online ? 1f : 0.4f);
    });
  }

  private void software() {
    section("소프트웨어");
    textRow("버전", () -> or(vals.optString("Version"), "–"));
    textRow("브랜치", () -> or(vals.optString("GitBranch"), "–"));
    textRow("커밋", () -> {
      String cm = vals.optString("GitCommit");
      return cm.isEmpty() ? "–" : cm.substring(0, Math.min(10, cm.length())) + "  " + vals.optString("GitCommitDate");
    });
    note("업데이트: 우분투 창에서 cd /root/openpilot && git pull 후 S20 메뉴의 'openpilot 다시 시작'.");
    section("개발자");
    developer();
  }

  private void developer() {
    toggleRow("SshEnabled", "SSH 사용", "EON 처럼 포트 8022 로 SSH 접속 (키로만, 비밀번호 없음). APM 과 콤마 기본 키로 접속됩니다. "
        + "접속 주소는 위 'SSH 접속'에 나옵니다.", false);
    LinearLayout k = row("SSH 키 (GitHub)", " ");
    TextView kd = (TextView) k.getTag();
    Button kb = button("설정", BTN);
    kb.setOnClickListener(v -> askText("GitHub 아이디", "이 아이디의 공개 SSH 키로도 접속할 수 있게 합니다 (비우면 삭제).",
        vals.optString("GithubUsername"), false, user -> send("github_keys", null, user)));
    actions(k, kb);
    refreshers.add(() -> {
      String u = vals.optString("GithubUsername");
      kd.setText(u.isEmpty() ? "콤마 기본 키(APM)만 접속 가능. GitHub 아이디를 넣으면 그 계정의 키도 허용합니다." : "GitHub " + u + " 의 키 + 콤마 기본 키");
      kb.setEnabled(online); kb.setAlpha(online ? 1f : 0.4f);
    });
  }

  // ---------- network (Wi-Fi, like the comma 3X network panel; done by the root loop of autostart.sh) ----------

  static JSONObject readJson(File f) {
    try { return new JSONObject(new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8)); }
    catch (Exception e) { return new JSONObject(); }
  }

  /** the last build from launch_s20.sh: built.txt "<epoch> <commit>", building.txt "<start>\n<percent>" while scons runs,
   *  op_error.txt "<epoch>\n[build] <commit>..." when it failed */
  static String buildState() {
    String[] b = readText(new File(SHARE, "building.txt")).trim().split("\n");
    if (b.length > 1 && !b[0].isEmpty()) return "진행 중 " + b[1].trim() + "%";
    String[] d = readText(new File(SHARE, "built.txt")).trim().split("\\s+");
    long builtAt = d.length > 1 ? epoch(d[0]) : 0;
    String[] e = readText(new File(SHARE, "op_error.txt")).split("\n");
    if (e.length > 1 && e[1].startsWith("[build]") && epoch(e[0].trim()) > builtAt) {  // a later good build clears it
      String c = e[1].substring(7).trim();
      return "실패" + (c.length() >= 7 ? " (" + c.substring(0, 7) + ")" : "") + " — APM tmux log 에서 확인";
    }
    if (d.length < 2 || d[1].length() < 7) return "기록 없음 (다음 업데이트 때부터 표시)";
    String when = builtAt > 0
        ? " " + new java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.KOREA).format(new java.util.Date(builtAt * 1000)) : "";
    return d[1].substring(0, 7) + " 완료" + when;
  }

  static long epoch(String s) {
    try { return Long.parseLong(s.trim()); } catch (Exception ignored) { return 0; }
  }

  static String readText(File f) {
    try { return new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8); } catch (Exception e) { return ""; }
  }

  private void network() {
    LinearLayout list = new LinearLayout(getContext());
    list.setOrientation(LinearLayout.VERTICAL);
    textRow("와이파이", () -> {
      JSONObject n = readJson(new File(SHARE, "net.json"));
      if (!n.optBoolean("wifi")) return "꺼짐";
      String ssid = n.optString("ssid");
      return ssid.isEmpty() ? "켜짐 (연결 안됨)" : ssid + "   " + n.optInt("rssi") + " dBm";
    });
    textRow("IP 주소", () -> {
      JSONObject n = readJson(new File(SHARE, "net.json"));
      String ip = n.optString("ip"), hs = n.optString("hotspot_ip");
      return (ip.isEmpty() ? "–" : ip) + (hs.isEmpty() ? "" : "   핫스팟 " + hs);
    });
    textRow("SSH 접속", () -> {
      JSONObject n = readJson(new File(SHARE, "net.json"));
      if (!n.has("t") || System.currentTimeMillis() / 1000 - n.optLong("t") > 20)
        return "상태 모름 (폰 쪽 스크립트가 안 돎: PC 에서 autostart.sh restart)";
      if (!n.optBoolean("ssh")) return "꺼짐 (아래 개발자 → SSH 사용)";
      if (!n.optBoolean("ssh_up")) return "켜는 중... (처음엔 설치로 1분, 로그 share/log/ssh.log)";
      String ip = n.optString("ip").isEmpty() ? n.optString("hotspot_ip") : n.optString("ip");
      return "root@" + (ip.isEmpty() ? "127.0.0.1" : ip) + "  포트 8022";
    });
    // s20/web/gcweb.py: settings, drive logs, videos and updates from another phone's GC web app or a PC browser
    buttonRow("GC 웹", () -> {
      JSONObject n = readJson(new File(SHARE, "net.json"));
      String ip = n.optString("ip"), hs = n.optString("hotspot_ip");
      if (readText(new File(SHARE, "gcweb_password")).trim().isEmpty()) return "openpilot 이 시작되면 켜집니다.";
      String at = (ip.isEmpty() ? "" : "http://" + ip + ":7000") + (ip.isEmpty() || hs.isEmpty() ? "" : "   ")
          + (hs.isEmpty() ? "" : "핫스팟 http://" + hs + ":7000");
      return (at.isEmpty() ? "와이파이나 핫스팟을 켜면 주소가 나옵니다." : at)
          + "\n같은 와이파이(핫스팟)의 다른 폰 GC 웹 앱이나 PC 브라우저로 설정·주행 기록·영상·업데이트. 아이디 gc";
    }, "비밀번호", false, () -> {
      String pw = readText(new File(SHARE, "gcweb_password")).trim();
      new AlertDialog.Builder(getContext(), AlertDialog.THEME_DEVICE_DEFAULT_DARK)
          .setTitle("GC 웹").setMessage(pw.isEmpty() ? "openpilot 이 시작되면 만들어집니다." : "아이디  gc\n비밀번호  " + pw)
          .setPositiveButton("확인", null).show();
    });
    LinearLayout w = row("와이파이 켜기 / 끄기", null);
    Button on = button("켜기", BTN), off = button("끄기", BTN);
    on.setOnClickListener(v -> root("와이파이 켜기", "wifi_on"));
    off.setOnClickListener(v -> confirm("와이파이 끄기", "와이파이를 끌까요? 핫스팟과 SSH 접속에 영향이 있을 수 있습니다.", "끄기", () -> root("와이파이 끄기", "wifi_off")));
    actions(w, on, off);

    LinearLayout sc = row("와이파이 목록", "찾기를 누르면 몇 초 뒤(최대 15초) 주변 와이파이가 나옵니다. 연결을 누르고 비밀번호를 넣으세요. "
        + "안 되면 '안드로이드 설정'에서 새 와이파이를 연결하세요 (뒤로 가기로 돌아옴).");
    Button find = button("찾기", BTN), android = button("안드로이드 설정", BTN);
    find.setOnClickListener(v -> {
      list.removeAllViews();
      list.addView(text(getContext(), "  찾는 중...", 15, GREY, false));
      root("와이파이 찾기", "wifi_scan");
    });
    android.setOnClickListener(v -> root("와이파이 설정", "wifi_settings"));
    actions(sc, find, android);
    content.addView(list);
    TextView result = text(getContext(), "", 15, GREY, false);
    content.addView(result);
    final long[] shown = {0};
    refreshers.add(() -> {
      File f = new File(SHARE, "wifi_scan.txt");
      if (f.lastModified() != shown[0]) { shown[0] = f.lastModified(); fillWifiList(list, readText(f)); }
      String r = readText(new File(SHARE, "wifi_result.txt")).trim();
      result.setText(r.isEmpty() ? "" : "마지막 연결 시도: " + r);
    });
  }

  /** `cmd wifi list-scan-results`: BSSID Frequency RSSI Age SSID Flags, one network per line */
  private void fillWifiList(LinearLayout list, String scan) {
    list.removeAllViews();
    Map<String, int[]> best = new java.util.LinkedHashMap<>();
    Map<String, String> secOf = new HashMap<>();
    for (String line : scan.split("\n")) {
      String[] t = line.trim().split("\\s+");
      if (t.length < 5 || !t[0].matches("([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}")) continue;
      int rssi;
      try { rssi = Integer.parseInt(t[2]); } catch (Exception e) { continue; }
      StringBuilder ssid = new StringBuilder();
      StringBuilder flags = new StringBuilder();
      for (int i = 4; i < t.length; i++) {
        if (t[i].startsWith("[")) flags.append(t[i]);
        else if (flags.length() == 0) ssid.append(ssid.length() > 0 ? " " : "").append(t[i]);
      }
      String name = ssid.toString();
      if (name.isEmpty()) continue;  // hidden network
      String fl = flags.toString();
      String sec = fl.contains("SAE") || fl.contains("WPA3") ? "wpa3" : fl.contains("OWE") ? "owe"
          : fl.contains("PSK") || fl.contains("WPA") || fl.contains("RSN") ? "wpa2" : "open";
      int freq = 0;
      try { freq = Integer.parseInt(t[1]); } catch (Exception ignored) {}
      if (!best.containsKey(name) || best.get(name)[0] < rssi) { best.put(name, new int[]{rssi, freq}); secOf.put(name, sec); }
    }
    if (best.isEmpty()) {
      String why = "";
      for (String line : scan.split("\n")) if (line.startsWith("# ")) why = line.substring(2).trim();
      list.addView(text(getContext(), "  (" + (why.isEmpty() ? "찾은 와이파이 없음 — 찾기를 누르세요" : why) + ")", 15, GREY, false));
      return;
    }
    java.util.List<Map.Entry<String, int[]>> nets = new ArrayList<>(best.entrySet());
    nets.sort((a, b) -> b.getValue()[0] - a.getValue()[0]);
    for (Map.Entry<String, int[]> e : nets) {
      String name = e.getKey(), sec = secOf.get(name);
      int rssi = e.getValue()[0];
      LinearLayout r = new LinearLayout(getContext());
      r.setOrientation(LinearLayout.HORIZONTAL);
      r.setGravity(Gravity.CENTER_VERTICAL);
      r.setPadding(dp(16), dp(8), 0, dp(8));
      TextView tv = text(getContext(), name, 18, Color.WHITE, false);
      android.graphics.drawable.Drawable wi = WifiIcon.get(getContext(), WifiIcon.level(rssi), WifiIcon.band(e.getValue()[1]));
      wi.setBounds(0, 0, dp(30), dp(30));
      tv.setCompoundDrawables(wi, null, null, null);  // the phone's Wi-Fi icon before the name
      tv.setCompoundDrawablePadding(dp(12));
      r.addView(tv, new LinearLayout.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1));
      Button c = button("연결", BTN);
      c.setOnClickListener(v -> {
        if (sec.equals("open")) connectWifi(name, "", sec);
        else askText(name + " 비밀번호", "와이파이 비밀번호를 넣으세요.", "", true, pw -> connectWifi(name, pw, sec));
      });
      r.addView(c, new LinearLayout.LayoutParams(LayoutParams.WRAP_CONTENT, dp(56)));
      list.addView(r);
    }
  }

  private void connectWifi(String ssid, String password, String sec) {
    try {
      File dir = new File(SHARE, "rootcmd");
      File f = new File(dir, "wifi_connect.txt");
      try (FileOutputStream o = new FileOutputStream(f)) {
        o.write((ssid + "\n" + password + "\n" + sec + "\n").getBytes(StandardCharsets.UTF_8));
      }
      root(ssid + " 연결", "wifi_connect");
    } catch (Exception e) {
      toast("연결 요청 실패: " + e.getMessage());
    }
  }

  private void askText(String title, String msg, String initial, boolean password, java.util.function.Consumer<String> done) {
    android.widget.EditText in = new android.widget.EditText(getContext());
    in.setSingleLine(true);
    in.setText(initial);
    if (password) in.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
    new AlertDialog.Builder(getContext(), AlertDialog.THEME_DEVICE_DEFAULT_DARK)
        .setTitle(title).setMessage(msg).setView(in)
        .setPositiveButton("확인", (d, w) -> done.accept(in.getText().toString()))
        .setNegativeButton("취소", null).show();
  }

  private void s20() {
    LinearLayout m = row("실행 모드", "manager: 보통 (판다와 차가 있으면 주행). demo: 판다 없이 모델만 돌려 주행 화면 확인 (GPU 사용, 폰이 뜨거워짐).");
    TextView cur = text(getContext(), "", 20, Color.WHITE, true);
    Button bm = button("manager", BTN), bd = button("demo", BTN);
    bm.setOnClickListener(v -> root("manager 모드", "mode_manager"));
    bd.setOnClickListener(v -> confirm("demo 모드", "판다 없이 모델만 돌려 주행 화면을 보여줍니다. GPU 를 계속 써서 폰이 따뜻해집니다.", "demo", () -> root("demo 모드", "mode_demo")));
    actions(m, cur, bm, bd);
    refreshers.add(() -> cur.setText(readMode() + "   "));
    LinearLayout u = row("업데이트", " ");
    TextView ud = (TextView) u.getTag();
    Button ub = button("업데이트 적용", BTN);
    final long[] asked = {0}, shownResult = {0};
    ub.setOnClickListener(v -> confirm("업데이트 적용",
        "새 버전이 있으면 받아서 바로 적용하고 openpilot 을 다시 시작합니다. 시동이 켜져 있으면 차 경고음이 잠깐 날 수 있습니다.",
        "업데이트 적용", () -> { asked[0] = System.currentTimeMillis() / 1000; root("업데이트 적용", "update_now"); }));
    actions(u, ub);
    refreshers.add(() -> {
      // "<epoch> <message>" from autostart.sh update
      String r = readText(new File(SHARE, "update_result.txt")).trim();
      long ts = 0;
      String msg = r;
      int sp = r.indexOf(' ');
      if (sp > 0) { try { ts = Long.parseLong(r.substring(0, sp)); msg = r.substring(sp + 1); } catch (Exception ignored) {} }
      ud.setText("자동 업데이트는 없습니다. '업데이트 적용' 을 누르면 새 버전을 받아 바로 적용하고, "
          + "다시 시작할 때 새 코드를 빌드합니다 (몇 분)."
          + (msg.isEmpty() ? "" : "\n마지막: " + msg) + "\n빌드: " + buildState());
      // "확인 중..." is only the row text; the toast waits for the result
      if (asked[0] > 0 && ts >= asked[0] && ts != shownResult[0] && !msg.endsWith("...")) { shownResult[0] = ts; toast(msg); }
    });
    // right under the update (moved from the 장치 panel)
    LinearLayout pw = row("재부팅 / 전원 끄기", "폰 전체를 다시 켜거나 끕니다.");
    Button rb = button("재부팅", BTN), off = button("전원 끄기", RED);
    rb.setOnClickListener(v -> confirm("재부팅", "폰을 재부팅할까요?", "재부팅", () -> root("재부팅", "reboot")));
    off.setOnClickListener(v -> confirm("전원 끄기", "폰을 끌까요?", "전원 끄기", () -> root("전원 끄기", "poweroff")));
    actions(pw, rb, off);
    LinearLayout r = row("openpilot 다시 시작", "카메라 브리지와 openpilot 을 다시 시작합니다 (git pull 후 등).");
    Button rs = button("다시 시작", BTN);
    rs.setOnClickListener(v -> confirm("openpilot 다시 시작", "다시 시작할까요?", "다시 시작", () -> root("openpilot 다시 시작", "restart")));
    actions(r, rs);
    LinearLayout a = row("안드로이드 화면", "'화면': 폰 원래 런처(앱 목록). 홈 버튼(또는 아래에서 위로 쓸기)으로 돌아옵니다. 시동 꺼진 홈 화면에서 "
        + "오른쪽→왼쪽으로 빠르게 쓸어도 열립니다. '설정': 블루투스, 화면 밝기 등 (와이파이는 네트워크 메뉴). "
        + "'홈 앱': 기본 홈 앱 바꾸기.");
    Button ah = button("화면", BTN), as = button("설정", BTN), home = button("홈 앱", BTN);
    ah.setOnClickListener(v -> MainActivity.openAndroidHome(getContext()));
    as.setOnClickListener(v -> getContext().startActivity(new Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)));
    home.setOnClickListener(v -> getContext().startActivity(new Intent(Settings.ACTION_HOME_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)));
    actions(a, ah, as, home);
    note("로그: /data/s20pilot/share/log  ·  PC 에서 상태: autostart.sh status");
  }

  private static String readCamMode() {
    try { return new String(Files.readAllBytes(new File("/data/s20pilot/camera.mode").toPath()), StandardCharsets.UTF_8).trim(); }
    catch (Exception e) { return "main"; }
  }

  private static String readMode() {
    try { return new String(Files.readAllBytes(new File("/data/s20pilot/autostart.mode").toPath()), StandardCharsets.UTF_8).trim(); }
    catch (Exception e) { return "manager"; }
  }

  // ---------- rows ----------

  private LinearLayout row(String title, String desc) {
    Context c = getContext();
    LinearLayout box = new LinearLayout(c);
    box.setOrientation(LinearLayout.VERTICAL);
    box.setPadding(0, dp(22), 0, dp(22));
    LinearLayout top = new LinearLayout(c);
    top.setOrientation(LinearLayout.HORIZONTAL);
    top.setGravity(Gravity.CENTER_VERTICAL);
    TextView t = text(c, title, 22, Color.WHITE, true);
    top.addView(t, new LinearLayout.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1));
    box.addView(top);
    if (desc != null && !desc.isEmpty()) {
      TextView d = text(c, desc, 15, GREY, false);
      d.setPadding(0, dp(8), dp(24), 0);
      box.addView(d);
      box.setTag(d);
    }
    content.addView(box);
    View line = new View(c);
    line.setBackgroundColor(LINE);
    content.addView(line, new LinearLayout.LayoutParams(LayoutParams.MATCH_PARENT, dp(1)));
    return box;
  }

  private void actions(LinearLayout row, View... vs) {
    LinearLayout top = (LinearLayout) row.getChildAt(0);
    for (View v : vs) {
      LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(LayoutParams.WRAP_CONTENT, dp(64));
      lp.leftMargin = dp(10);
      top.addView(v, lp);
    }
  }

  private void textRow(String title, Supplier<String> value) {
    LinearLayout r = row(title, null);
    TextView v = text(getContext(), "", 20, GREY, false);
    v.setMaxWidth(dp(520)); v.setSingleLine(true); v.setEllipsize(TextUtils.TruncateAt.END);
    ((LinearLayout) r.getChildAt(0)).addView(v);
    refreshers.add(() -> v.setText(value.get()));
  }

  private void buttonRow(String title, Supplier<String> desc, String label, boolean needsOnline, Runnable action) {
    LinearLayout r = row(title, " ");
    Button b = button(label, BTN);
    b.setOnClickListener(v -> action.run());
    actions(r, b);
    TextView d = (TextView) r.getTag();
    refreshers.add(() -> { d.setText(desc.get()); b.setEnabled(!needsOnline || online); b.setAlpha(b.isEnabled() ? 1f : 0.4f); });
  }

  private View toggleRow(String key, String title, String desc, boolean restart) {
    LinearLayout r = row(title, desc);
    // an ON/OFF pill: android.widget.Switch draws nothing with the app's legacy Theme.Black
    Button sw = button("", BTN);
    sw.setMinWidth(dp(120));
    sw.setOnClickListener(v -> send("put_bool", key, !vals.optBoolean(key)));
    actions(r, sw);
    refreshers.add(() -> {
      boolean locked = restart && st.optBoolean("engaged");
      boolean on = vals.optBoolean(key);
      sw.setText(on ? "켜짐" : "꺼짐");
      sw.setBackground(round(on ? GREEN : Color.rgb(90, 90, 90), 30));
      sw.setEnabled(online && !locked); sw.setAlpha(sw.isEnabled() ? 1f : 0.4f);
    });
    return r;
  }

  private void choiceRow(String key, String title, String desc, String[] labels) {
    LinearLayout r = row(title, desc);
    Button[] bs = new Button[labels.length];
    for (int i = 0; i < labels.length; i++) {
      final int idx = i;
      bs[i] = button(labels[i], BTN);
      bs[i].setOnClickListener(v -> { send("put_int", key, idx); paint(bs, idx); });
    }
    actions(r, bs);
    refreshers.add(() -> {
      // like the comma UI: only with openpilot longitudinal control once the car is known
      boolean en = online && (st.optString("car").isEmpty() || st.optBoolean("has_long"));
      for (Button b : bs) { b.setEnabled(en); b.setAlpha(en ? 1f : 0.4f); }
      if (!fresh(key)) paint(bs, vals.optInt(key, 1));
    });
  }

  private void paint(Button[] bs, int sel) {
    for (int i = 0; i < bs.length; i++) bs[i].setBackground(round(i == sel ? GREEN : BTN, 16));
  }

  /** Initial Max Speed: 5 km/h (or mph) steps from 40 to 145 km/h, stored in km/h like the comma UI */
  private void speedRow() {
    LinearLayout r = row("초기 최대 속도", "openpilot 을 켤 때의 최대 속도. 이미 더 빨리 달리고 있으면 현재 속도를 씁니다. "
        + "다음 인게이지부터 적용됩니다 (openpilot 종방향 제어 차량).");
    TextView v = text(getContext(), "", 22, Color.WHITE, true);
    v.setGravity(Gravity.CENTER); v.setMinWidth(dp(150));
    Button minus = button("–", BTN), plus = button("+", BTN);
    minus.setOnClickListener(x -> step(-1, v));
    plus.setOnClickListener(x -> step(1, v));
    actions(r, minus, v, plus);
    refreshers.add(() -> {
      boolean en = online;
      minus.setEnabled(en); plus.setEnabled(en);
      v.setText(speedText(vals.optInt("InitialCruiseSpeedKph", 40)));
    });
  }

  private double conv() { return vals.optBoolean("IsMetric") ? 1.0 : 0.621371; }

  private String speedText(int kph) {
    return Math.round(kph * conv()) + (vals.optBoolean("IsMetric") ? " km/h" : " mph");
  }

  private void step(int dir, TextView v) {
    double cv = conv();
    int lo = (int) Math.round(40 * cv), hi = (int) Math.round(145 * cv);
    int cur = (int) Math.round(vals.optInt("InitialCruiseSpeedKph", 40) * cv);
    int idx = Math.round((cur - lo) / 5f) + dir;
    int shown = Math.max(lo, Math.min(hi, lo + idx * 5));
    int kph = (int) Math.max(40, Math.min(145, Math.round(shown / cv)));
    send("put_int", "InitialCruiseSpeedKph", kph);
    v.setText(speedText(kph));
  }

  private void section(String s) {  // a heading between groups of rows
    TextView t = text(getContext(), s, 19, Color.WHITE, true);
    t.setPadding(0, dp(28), 0, dp(4));
    content.addView(t);
  }

  private void note(String s) {
    TextView t = text(getContext(), s, 15, GREY, false);
    t.setPadding(0, dp(20), 0, 0);
    content.addView(t);
  }

  // ---------- helpers ----------

  private Button button(String label, int color) {
    Button b = new Button(getContext());
    b.setText(label);
    b.setAllCaps(false);
    b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
    b.setTextColor(Color.WHITE);
    b.setPadding(dp(26), 0, dp(26), 0);
    b.setBackground(round(color, 16));
    return b;
  }

  private TextView text(Context c, String s, int sp, int color, boolean bold) {
    TextView t = new TextView(c);
    t.setText(s);
    t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
    t.setTextColor(color);
    if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
    return t;
  }

  private static GradientDrawable round(int color, int radiusDp) {
    GradientDrawable g = new GradientDrawable();
    g.setColor(color);
    g.setCornerRadius(radiusDp * 3f);
    return g;
  }

  private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

  private static String or(String s, String d) { return s == null || s.isEmpty() ? d : s; }

  private void toast(String s) { Toast.makeText(getContext(), s, Toast.LENGTH_SHORT).show(); }
}
