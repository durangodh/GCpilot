package ai.s20.ui;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.text.TextUtils;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.View;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.function.Consumer;

/**
 * Everything drawn over the camera, from /data/s20pilot/share/ui.json (written by s20uid in the chroot):
 *  - starting: the comma spinner while openpilot is not running yet (no fresh ui.json)
 *  - offroad: the home screen like the comma 3 (status cards, offroad alerts, version), camera hidden
 *  - onroad: path, lanes, edges, lead, speeds, alerts, status border over the camera
 */
final class OverlayView extends View {
  static final File UI = new File("/data/s20pilot/share/ui.json"), NET = new File("/data/s20pilot/share/net.json");
  private volatile JSONObject net = new JSONObject();
  static final int BG = Color.rgb(0, 0, 0), PANEL = Color.rgb(41, 41, 41), GOOD = Color.rgb(23, 134, 68),
      WARN = Color.rgb(218, 202, 37), BAD = Color.rgb(201, 34, 49), ORANGE = Color.rgb(218, 111, 37), GREY = Color.rgb(160, 160, 160);
  private final Geometry geo;
  private final CameraRenderer cam;
  private final Consumer<Boolean> showCamera;
  private final Runnable openSettings;
  private AlertSound alerts;
  private final GestureDetector gestures;
  private volatile JSONObject ui;
  private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG), text = new Paint(Paint.ANTI_ALIAS_FLAG),
      box = new Paint(Paint.ANTI_ALIAS_FLAG), bmp = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
  private final Path path = new Path();
  private Bitmap comma, track, gcLogo, gcMark;
  private final long t0 = System.currentTimeMillis();
  private boolean preview, homeShown;
  // while driving, like the comma 3X: a tap shows the sidebar over the left of the driving view, gone again on a tap
  // or after HOME_IDLE_MS without a touch
  private static final long HOME_IDLE_MS = 10000;
  private volatile boolean homeWhileDriving, drivingNow;
  private volatile long lastTouch;
  private final RectF settingsBtn = new RectF();
  // screen recorder: the button on the right of the driving screen; autostart.sh records
  // (screenrecord, 3-minute files in the chroot's /root/videos) while share/rec.txt exists
  private final RectF recBtn = new RectF();
  static final File REC = new File("/data/s20pilot/share/rec.txt");
  private volatile boolean recording;
  private boolean recSeen;
  private long recAsked;
  /** a voice prompt from the app's assets (start_record.wav / stop_record.wav), at the alert volume; a beep if it fails */
  private void sayAsset(String wav) {
    try {
      android.content.res.AssetFileDescriptor fd = getContext().getAssets().openFd(wav);
      android.media.MediaPlayer mp = new android.media.MediaPlayer();
      mp.setAudioAttributes(new android.media.AudioAttributes.Builder().setUsage(android.media.AudioAttributes.USAGE_ALARM)
          .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SPEECH).build());
      mp.setDataSource(fd.getFileDescriptor(), fd.getStartOffset(), fd.getLength());
      fd.close();
      JSONObject u = ui;
      float v = Math.max(0.2f, Math.min(1f, (u != null ? u.optInt("alert_volume", 80) : 80) / 100f));
      mp.setVolume(v, v);
      mp.setOnCompletionListener(MediaPlayerRelease.INSTANCE);
      mp.prepare();
      mp.start();
    } catch (Exception e) {
      try { new android.media.ToneGenerator(android.media.AudioManager.STREAM_MUSIC, 80).startTone(android.media.ToneGenerator.TONE_PROP_BEEP, 200); }
      catch (Exception ignored) {}
    }
  }

  private enum MediaPlayerRelease implements android.media.MediaPlayer.OnCompletionListener {
    INSTANCE;
    @Override public void onCompletion(android.media.MediaPlayer mp) { mp.release(); }
  }

  private void recToggle() {
    if (System.currentTimeMillis() - recAsked < 1500) return;  // one tap, one request
    recAsked = System.currentTimeMillis();
    try {
      File dir = new File("/data/s20pilot/share/rootcmd");
      File tmp = new File(dir, System.nanoTime() + ".tmp"), out = new File(dir, tmp.getName().replace(".tmp", ".cmd"));
      try (java.io.FileOutputStream f = new java.io.FileOutputStream(tmp)) { f.write("rec_toggle".getBytes(StandardCharsets.UTF_8)); }
      tmp.setReadable(true, false); tmp.setWritable(true, false);
      tmp.renameTo(out);  // the voice says when it started / stopped (the state comes back in rec.txt)
    } catch (Exception e) {
      android.widget.Toast.makeText(getContext(), "녹화 요청 실패: " + e.getMessage(), android.widget.Toast.LENGTH_SHORT).show();
    }
  }

  /** the record button: a ring, and inside it a dot that blinks red twice a second while recording */
  private void recButton(Canvas c, int W, int H) {
    // right edge, just above the navi panel (bottom right, from y 747 in EON coordinates); 146 px (EON, was 133: +10 %),
    // right / bottom edge as before, ring and dot scaled with it
    final float k = 1.1f, d = 133 * k;
    recBtn.set(er(2110 - d), ey(727 - d), er(2110), ey(727));
    float s = recBtn.width();
    float cx = recBtn.centerX(), cy = recBtn.centerY(), r = s / 2 - 4 * k * S;
    box.setStyle(Paint.Style.STROKE); box.setStrokeWidth(7 * k * S); box.setColor(Color.argb(102, 255, 255, 255));
    c.drawCircle(cx, cy, r, box);
    box.setStyle(Paint.Style.FILL); box.setStrokeWidth(0);
    boolean on = recording && (System.currentTimeMillis() / 500) % 2 == 0;
    box.setColor(on ? Color.argb(153, 255, 0, 0) : Color.argb(77, 0, 0, 0));
    c.drawCircle(cx, cy, r - 28 * k * S, box);
  }
  private final SimpleDateFormat clock = new SimpleDateFormat("M월 d일 (E)  HH:mm", Locale.KOREAN);

  OverlayView(Context c, Geometry geo, CameraRenderer cam, Consumer<Boolean> showCamera, Runnable openSettings) {
    super(c);
    this.geo = geo; this.cam = cam; this.showCamera = showCamera; this.openSettings = openSettings;
    text.setTypeface(Typeface.DEFAULT_BOLD);
    try {
      comma = BitmapFactory.decodeStream(c.getAssets().open("spinner_comma.png"));
      track = BitmapFactory.decodeStream(c.getAssets().open("spinner_track.png"));
      gcLogo = BitmapFactory.decodeStream(c.getAssets().open("gcpilot.png"));  // start screen, as the boot animation
      gcMark = BitmapFactory.decodeStream(c.getAssets().open("gcmark.png"));   // sidebar, under the settings button (full logo)
    } catch (Exception ignored) {}
    gestures = new GestureDetector(c, new GestureDetector.SimpleOnGestureListener() {
      @Override public boolean onDown(MotionEvent e) { lastTouch = System.currentTimeMillis(); return true; }
      @Override public boolean onSingleTapUp(MotionEvent e) {
        if (homeShown && settingsBtn.contains(e.getX(), e.getY())) openSettings.run();
        else if ((!homeShown || drivingNow) && recBtn.contains(e.getX(), e.getY())) recToggle();
        else if (drivingNow) homeWhileDriving = !homeWhileDriving;  // sidebar on / off over the driving view
        else preview = !preview;  // offroad home: camera preview
        invalidate();
        return true;
      }
      @Override public void onLongPress(MotionEvent e) { openSettings.run(); }
      // offroad home screen only (never while driving): a quick swipe right to left opens the phone's own launcher
      @Override public boolean onFling(MotionEvent a, MotionEvent b, float vx, float vy) {
        if (homeShown && a != null && b != null && vx < -1500 && Math.abs(vx) > 2 * Math.abs(vy) && a.getX() - b.getX() > getWidth() / 4f) {
          MainActivity.openAndroidHome(getContext());
          return true;
        }
        return false;
      }
    });
    alerts = AlertSound.get(c);
    Thread t = new Thread(() -> {
      long lastMod = 0, lastNet = 0, lastErr = 0;
      while (true) {
        if (System.currentTimeMillis() - lastNet > 2000) { lastNet = System.currentTimeMillis(); net = SettingsView.readJson(NET); }
        if (System.currentTimeMillis() - lastErr > 1000) {
          lastErr = System.currentTimeMillis(); readErrors();
          boolean was = recording;
          recording = REC.exists();
          if (was != recording && recSeen) sayAsset(recording ? "start_record.wav" : "stop_record.wav");  // "녹화를 시작합니다" / "종료합니다"
          recSeen = true;  // not at the app's start (a recording already running)
        }
        try {
          long m = UI.lastModified();
          if (m != lastMod) {
            ui = new JSONObject(new String(Files.readAllBytes(UI.toPath()), StandardCharsets.UTF_8));
            lastMod = m;
          }
        } catch (Exception ignored) {}
        // openpilot's alert sounds (soundd is off on the S20), here so they keep going whatever the screen shows
        try {
          JSONObject cur = ui;
          alerts.update(cur, cur != null && System.currentTimeMillis() / 1000.0 - cur.optDouble("t") < 1.0);
        } catch (Exception ignored) {}
        if (!screenOff) postInvalidate();
        try { Thread.sleep(50); } catch (InterruptedException e) { return; }
      }
    }, "s20ui-poll");
    t.setDaemon(true);
    t.start();
  }

  @Override public boolean onTouchEvent(MotionEvent e) { return gestures.onTouchEvent(e); }

  // offroad screen off (MainActivity, S20ScreenOffMin): nothing drawn, camera and preview off
  private volatile boolean screenOff;

  void setScreenOff(boolean off) {
    screenOff = off;
    postInvalidate();
  }

  JSONObject latest() { return ui; }

  private boolean polygon(JSONArray pts) {
    path.reset();
    if (pts == null || pts.length() < 3) return false;
    for (int i = 0; i < pts.length(); i++) {
      JSONArray p = pts.optJSONArray(i);
      float x = geo.x((float) p.optDouble(0)), y = geo.y((float) p.optDouble(1));
      if (i == 0) path.moveTo(x, y); else path.lineTo(x, y);
    }
    path.close();
    return true;
  }

  @Override protected void onDraw(Canvas c) {
    int W = getWidth(), H = getHeight();
    if (screenOff) {
      preview = false;
      showCamera.accept(false);
      c.drawColor(Color.BLACK);
      return;
    }
    JSONObject u = ui;
    boolean fresh = u != null && System.currentTimeMillis() / 1000.0 - u.optDouble("t") < 3.0;
    boolean onroad = fresh && u.optBoolean("onroad", true);
    showCamera.accept(onroad || preview);
    if (preview) keepCameraOn();
    homeShown = false;
    drivingNow = onroad;
    if (!onroad) homeWhileDriving = false;
    else if (homeWhileDriving && System.currentTimeMillis() - lastTouch > HOME_IDLE_MS) homeWhileDriving = false;
    // openpilot alerting (warning / takeover) while really driving: back to the driving view at once
    // (not in demo mode: no car there, its standing alerts would close the home screen right away)
    else if (homeWhileDriving && u != null && !u.optString("mode").equals("demo")
             && (u.optString("alert_status").equals("userPrompt") || u.optString("alert_status").equals("critical"))) homeWhileDriving = false;
    if (!(onroad && homeWhileDriving)) cam.setLeft(0);  // the full-screen camera view everywhere else
    if (!fresh && !preview) {
      // like comma's "openpilot failed to start" window: the crash instead of an endless spinner
      double last = u != null ? u.optDouble("t") : 0;
      String[] err = errorFor(last);
      if (err != null) errorScreen(c, W, H, err[0], err[1]); else spinner(c, W, H);
      return;
    }
    if (!onroad && !preview) { homeShown = true; home(c, W, H, u, false); return; }
    if (cam.fps < 1) centered(c, "카메라 켜는 중...", W / 2f, H / 2f, 48, Color.WHITE);
    if (!fresh) { centered(c, "카메라 미리보기 (openpilot 꺼짐)", W / 2f, 80, 40, Color.WHITE); fps(c, W); return; }
    // the comma 3X sidebar while driving: the driving view shrinks to the right of it (camera and everything drawn)
    int left = onroad && homeWhileDriving ? (int) sidebarW(W) : 0;
    cam.setLeft(left);
    if (left == 0) { onroad(c, W, H, u, onroad); return; }
    c.save();
    c.translate(left, 0);
    c.clipRect(0, 0, W - left, H);
    onroad(c, W - left, H, u, onroad);
    c.restore();
    recBtn.offset(left, 0);  // drawn shifted: the tap test is in screen coordinates
    homeShown = true;
    home(c, W, H, u, true);
  }

  private static float sidebarW(int W) { return Math.max(300, W * 0.16f); }

  // ---- errors (s20uid crash: share/ui_error.json; openpilot stopped: share/op_error.txt from autostart.sh pilotloop) ----
  static final File UI_ERR = new File("/data/s20pilot/share/ui_error.json"), OP_ERR = new File("/data/s20pilot/share/op_error.txt");
  static final File BUILDING = new File("/data/s20pilot/share/building.txt");  // launch_s20.sh while scons runs
  private volatile JSONObject uiErr;
  private volatile String opErr = "";
  private volatile double opErrT;

  private void readErrors() {
    uiErr = SettingsView.readJson(UI_ERR);
    try {
      String t = new String(Files.readAllBytes(OP_ERR.toPath()), StandardCharsets.UTF_8);
      int nl = t.indexOf('\n');
      opErrT = Double.parseDouble(t.substring(0, nl).trim());
      opErr = t.substring(nl + 1);
    } catch (Exception e) { opErrT = 0; opErr = ""; }
  }

  /** {title, text} of an error newer than the last screen data (and recent), or null */
  private String[] errorFor(double lastUi) {
    double now = System.currentTimeMillis() / 1000.0;
    JSONObject e = uiErr;
    if (e != null && e.optDouble("t") > lastUi && now - e.optDouble("t") < 60)
      return new String[]{"openpilot 화면 데이터 오류 (" + e.optString("where") + ")", e.optString("text")};
    if (opErrT > lastUi && now - opErrT < 60 && opErr.startsWith("[build]"))  // launch_s20.sh: scons failed
      return new String[]{"openpilot 빌드 실패 — APM 의 tmux log 또는 log/build.log", opErr};
    if (opErrT > lastUi && now - opErrT < 60 && (System.currentTimeMillis() - t0) > 20000)
      return new String[]{"openpilot 이 멈췄습니다 (다시 시작하는 중)", opErr};
    return null;
  }

  private void errorScreen(Canvas c, int W, int H, String title, String body) {
    c.drawColor(BG);
    text.setTypeface(Typeface.DEFAULT_BOLD); text.setTextAlign(Paint.Align.LEFT);
    text.setTextSize(48); text.setColor(Color.rgb(255, 90, 90));
    c.drawText(title, 60, 90, text);
    text.setTypeface(Typeface.MONOSPACE); text.setTextSize(24); text.setColor(Color.rgb(230, 230, 230));
    String[] lines = body.split("\n");
    int maxLines = (int) ((H - 220) / 30f), from = Math.max(0, lines.length - maxLines);
    float y = 150;
    for (int i = from; i < lines.length; i++) {
      String l = lines[i];
      int n = text.breakText(l, true, W - 120, null);
      c.drawText(n < l.length() ? l.substring(0, Math.max(0, n - 1)) + "…" : l, 60, y, text);
      y += 30;
    }
    text.setTypeface(Typeface.DEFAULT_BOLD); text.setTextSize(30); text.setColor(GREY);
    c.drawText("길게 누르기: 설정 → S20 → 업데이트 / openpilot 다시 시작  ·  로그 /data/s20pilot/share/log", 60, H - 40, text);
  }

  /** build percent from launch_s20.sh (building.txt: start time, percent), "" when unknown */
  private static String buildPercent() {
    try {
      String[] l = new String(Files.readAllBytes(BUILDING.toPath()), StandardCharsets.UTF_8).split("\n");
      return l.length > 1 && l[1].trim().matches("\\d{1,3}") ? l[1].trim() : "";
    } catch (Exception e) {
      return "";
    }
  }

  private long spinnerSince, spinnerDrawn;

  /** comma 3 style spinner: the comma with a turning ring, shown until openpilot (s20uid) is up */
  private void spinner(Canvas c, int W, int H) {
    c.drawColor(BG);
    float s = Math.min(W, H) * 0.42f, cx = W / 2f, cy = H / 2f - H * 0.05f;
    RectF r = new RectF(cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2);
    if (gcLogo != null) {
      // the GC pilot logo of the boot animation, its glow pulsing like there (2 s); no status text while it just starts
      double ph = ((System.currentTimeMillis() - t0) % 2000) / 2000.0;
      int a = (int) (255 * (0.75 + 0.25 * (0.5 - 0.5 * Math.cos(2 * Math.PI * ph))));
      int keep = bmp.getAlpha();
      bmp.setAlpha(a);
      c.drawBitmap(gcLogo, null, r, bmp);
      bmp.setAlpha(keep);
    } else {
      if (comma != null) c.drawBitmap(comma, null, r, bmp);
      if (track != null) {
        c.save();
        c.rotate((System.currentTimeMillis() - t0) * 0.36f, cx, cy);  // one turn per second
        c.drawBitmap(track, null, r, bmp);
        c.restore();
      }
    }
    // how long the spinner has been up this time (not since the app started: a mode change shows it again for ~20 s,
    // and the "not starting" diagnosis below should not appear in that normal wait)
    long now = System.currentTimeMillis();
    if (now - spinnerDrawn > 2000) spinnerSince = now;
    spinnerDrawn = now;
    long sec = (now - spinnerSince) / 1000;
    boolean building = BUILDING.exists() && System.currentTimeMillis() - BUILDING.lastModified() < 3 * 3600 * 1000L;
    String pct = building ? buildPercent() : "";
    if (building) centered(c, "업데이트 적용 중 (빌드" + (pct.isEmpty() ? "" : " " + pct + "%") + ")", cx, r.bottom + 90, 46, Color.WHITE);
    if (building) {
      long idle = (System.currentTimeMillis() - BUILD_LOG.lastModified()) / 1000;
      if (BUILD_LOG.exists() && idle > 180) {  // nothing written for 3 min: say so, with what the build printed last
        centered(c, "빌드가 " + idle / 60 + "분째 진행되지 않습니다", cx, r.bottom + 150, 32, WARN);
        tailLines(c, W, H, r.bottom + 190, BUILD_LOG, 5, null);
      } else {
        centered(c, "몇 분 걸릴 수 있습니다 · 진행: APM tmux log", cx, r.bottom + 150, 30, GREY);
      }
    } else if (sec > 60) {
      // openpilot not up after 60 s of spinner: why (who stopped it, if someone did) and what its log says last
      centered(c, "openpilot 이 시작되지 않고 있습니다 — 최근 기록:", cx, r.bottom + 150, 30, WARN);
      tailLines(c, W, H, r.bottom + 190, OP_LOG, 6, stopReason());
    }
  }

  static final File OP_LOG = new File("/data/s20pilot/share/log/openpilot.log"), BUILD_LOG = new File("/data/s20pilot/share/log/build.log");
  static final File STOP_REASON = new File("/data/s20pilot/share/stop_reason.txt");  // autostart.sh stop(): when, who
  private final java.util.Map<File, String[]> tails = new java.util.HashMap<>();
  private final java.util.Map<File, Long> tailAt = new java.util.HashMap<>();

  /** the last n lines of a log (read at most once a second) */
  private String[] tail(File f, int n) {
    long now = System.currentTimeMillis();
    Long at = tailAt.get(f);
    if (at == null || now - at > 1000) {
      tailAt.put(f, now);
      try {
        java.util.List<String> all = Files.readAllLines(f.toPath(), StandardCharsets.UTF_8);
        tails.put(f, all.subList(Math.max(0, all.size() - n), all.size()).toArray(new String[0]));
      } catch (Exception e) {
        tails.put(f, new String[0]);
      }
    }
    return tails.get(f);
  }

  /** "멈춘 곳: autostart.sh powerloop -> stop (20:11:41)" when openpilot was stopped in the last 10 minutes, else null */
  private String stopReason() {
    String[] l = tail(STOP_REASON, 2);
    try {
      if (l.length == 2 && System.currentTimeMillis() / 1000.0 - Double.parseDouble(l[0].trim()) < 600) return "멈춘 곳: " + l[1];
    } catch (Exception ignored) {}
    return null;
  }

  private void tailLines(Canvas c, int W, int H, float y, File f, int n, String first) {
    text.setTypeface(Typeface.MONOSPACE); text.setTextAlign(Paint.Align.LEFT); text.setTextSize(22);
    java.util.List<String> lines = new java.util.ArrayList<>();
    if (first != null) lines.add(first);
    java.util.Collections.addAll(lines, tail(f, n));
    for (String l : lines) {
      if (y > H - 20) break;
      text.setColor(l == first ? WARN : GREY);
      int k = text.breakText(l, true, W - 120, null);
      c.drawText(k < l.length() ? l.substring(0, Math.max(0, k - 1)) + "…" : l, 60, y, text);
      y += 28;
    }
    text.setTypeface(Typeface.DEFAULT_BOLD);
  }

  /** offroad home screen like the comma 3: sidebar with status cards, the main panel with alerts and the device info */
  /** sidebarOnly: just the sidebar, drawn over the driving view (a tap while driving) */
  private void home(Canvas c, int W, int H, JSONObject u, boolean sidebarOnly) {
    if (!sidebarOnly) c.drawColor(BG);
    float sw = sidebarW(W), pad = 30;
    // sidebar
    box.setStyle(Paint.Style.FILL); box.setColor(Color.rgb(57, 57, 57));
    c.drawRect(0, 0, sw, H, box);
    // settings button at the top of the sidebar like the comma 3X
    settingsBtn.set(pad, 36, sw - pad, 156);
    box.setColor(Color.rgb(80, 80, 80));
    c.drawRoundRect(settingsBtn, 60, 60, box);
    centered(c, "⚙  설정", sw / 2f, 112, 40, Color.WHITE);
    // the GC pilot logo (as at boot: GC, road line, PILOT) where comma's logo was; the cards start under it
    if (gcMark != null) c.drawBitmap(gcMark, null, new RectF(sw / 2 - 64, 164, sw / 2 + 64, 292), bmp);
    else if (comma != null) c.drawBitmap(comma, null, new RectF(sw / 2 - 30, 170, sw / 2 + 30, 230), bmp);
    // openpilot's thermal status (ok / overheated / critical, from hardwared) and the hottest sensor
    String thermal = u.optString("thermal");
    double temp = u.optDouble("max_temp", u.optDouble("cpu_temp"));
    if (thermal.isEmpty() && temp > 0) thermal = temp < 80 ? "ok" : temp < 90 ? "overheated" : "critical";  // demo mode
    int tc = thermal.equals("ok") ? GOOD : thermal.equals("overheated") ? WARN : thermal.isEmpty() ? GREY : BAD;
    String tv = thermal.equals("ok") ? "좋음" : thermal.equals("overheated") ? "높음" : thermal.isEmpty() ? "–" : "과열";
    if (temp > 0) tv += String.format(Locale.US, "  %.0f°C", temp);
    String panda = u.optString("panda");
    boolean ign = u.optBoolean("ignition");
    boolean demo = u.optString("mode").equals("demo");
    float y = gcMark != null ? 304 : 240, ch = (H - y - 40) / 5f - 20;
    // network like the comma 3X sidebar: Wi-Fi name and signal (s20/android/autostart.sh netloop -> net.json)
    JSONObject nj = net;
    String ssid = nj.optString("ssid");
    int rssi = nj.optInt("rssi");
    // the address to reach the phone (APM / SSH), not the Wi-Fi name: Wi-Fi IP, else the hotspot's
    String ipAddr = nj.optString("ip").isEmpty() ? nj.optString("hotspot_ip") : nj.optString("ip");
    String nv = !nj.optBoolean("wifi") && ipAddr.isEmpty() ? "꺼짐" : ipAddr.isEmpty() ? "연결 안됨" : ipAddr;
    int nc = !nj.optBoolean("wifi") ? GREY : ssid.isEmpty() ? ORANGE : rssi > -75 ? GOOD : WARN;
    card(c, pad, y, sw - pad, y + ch, "네트워크", nv, nc);
    if (nj.optBoolean("wifi") && !ssid.isEmpty()) {  // the Wi-Fi icon right after the "네트워크" title
      text.setTextSize(30);
      float is = 40, ix = pad + 40 + text.measureText("네트워크") + 12, iy = y + ch * 0.42f - is * 0.82f;
      Drawable wi = WifiIcon.get(getContext(), WifiIcon.level(rssi), WifiIcon.band(nj.optInt("freq")));
      wi.setBounds((int) ix, (int) iy, (int) (ix + is), (int) (iy + is));
      wi.draw(c);
    }
    y += ch + 20;
    card(c, pad, y, sw - pad, y + ch, "온도", tv, tc); y += ch + 20;
    card(c, pad, y, sw - pad, y + ch, "판다", panda.isEmpty() ? (demo ? "데모 모드" : "연결 안됨") : (ign ? "시동 ON" : "연결됨"),
        panda.isEmpty() ? (demo ? WARN : BAD) : GOOD); y += ch + 20;
    boolean camOk = camRingFresh();
    // like comma devices the camera runs only while driving: off is normal here
    card(c, pad, y, sw - pad, y + ch, "카메라", (camOk ? "켜짐" : "주행 시 켜짐") + camLabel(), camOk ? GOOD : GREY);
    y += ch + 20;
    // the phone battery (s20uid reads sysfs): %, arrow (↑ charging, ↓ draining, = plugged and held at the charge limit), mA
    JSONObject bj = u.optJSONObject("battery");
    Object[] bp = batteryParts(bj);
    if (bp == null) card(c, pad, y, sw - pad, y + ch, "배터리", "–", GREY);
    else {
      String st = bj.optString("state");
      int pct = bj.optInt("pct");
      int bc = st.equals("discharging") ? (pct < 20 ? BAD : WARN) : GOOD;
      card(c, pad, y, sw - pad, y + ch, "배터리", bp[0] + " " + bp[1] + bp[2], bc);
    }
    if (sidebarOnly) return;

    // main panel
    float x0 = sw + 50, x1 = W - 50;
    text.setTextAlign(Paint.Align.LEFT); text.setTextSize(64); text.setColor(Color.WHITE);
    c.drawText("openpilot", x0, 110, text);
    text.setTextAlign(Paint.Align.RIGHT); text.setTextSize(40); text.setColor(GREY);
    c.drawText(clock.format(new Date()), x1, 100, text);

    // status line under the header
    String status = demo ? "데모 모드 — 판다 없이 모델만 실행 중" : panda.isEmpty() ? "판다를 연결하세요 (OTG)"
        : ign ? "주행 준비 중..." : "준비 완료 — 차량 시동을 켜면 시작합니다";
    int sc = demo || panda.isEmpty() ? ORANGE : GOOD;
    box.setColor(PANEL); RectF sr = new RectF(x0, 150, x1, 260);
    c.drawRoundRect(sr, 24, 24, box);
    box.setColor(sc); c.drawRoundRect(new RectF(x0, 150, x0 + 16, 260), 8, 8, box);
    text.setTextAlign(Paint.Align.LEFT); text.setTextSize(46); text.setColor(Color.WHITE);
    c.drawText(status, x0 + 50, 222, text);

    // offroad alerts (Offroad_* params)
    JSONArray al = u.optJSONArray("alerts");
    float ay = 290;
    int n = al == null ? 0 : al.length();
    for (int i = 0; i < n && ay < H - 220; i++) {
      JSONObject a = al.optJSONObject(i);
      int col = a.optInt("severity") > 0 ? BAD : Color.rgb(70, 70, 70);
      float bh = textBlock(null, a.optString("text"), x0 + 40, ay + 60, x1 - x0 - 80, 36) + 50;
      box.setColor(col); c.drawRoundRect(new RectF(x0, ay, x1, ay + bh), 20, 20, box);
      textBlock(c, a.optString("text"), x0 + 40, ay + 60, x1 - x0 - 80, 36);
      ay += bh + 20;
    }
    if (n == 0) {
      text.setTextAlign(Paint.Align.LEFT); text.setTextSize(36); text.setColor(GREY);
      c.drawText("알림 없음", x0 + 10, ay + 60, text);
    }

    // device info at the bottom
    String ver = u.optString("version"), br = u.optString("branch"), cm = u.optString("commit");
    // -1 (or missing): openpilot's deviceState not seen yet (still starting)
    int fs = u.optInt("free_space", -1), mem = u.optInt("mem", -1);
    // the installed branch first (GC pilot's), comma's openpilot version after it in brackets
    String info = String.format(Locale.US, "%s %s (openpilot %s)   ·   저장공간 %s 남음   ·   메모리 %s 사용",
        br.isEmpty() ? "-" : br, cm, ver.isEmpty() ? "-" : ver, fs < 0 ? "-" : fs + "%", mem < 0 ? "-" : mem + "%");
    text.setTextAlign(Paint.Align.LEFT); text.setTextSize(30); text.setColor(GREY);
    c.drawText(info, x0, H - 90, text);
    c.drawText("탭: 카메라 미리보기   ·   ⚙ 설정 (안드로이드 설정은 설정 → S20)", x0, H - 40, text);
  }

  private long previewTouched;

  /** offroad the camera is off like on comma devices; autostart.sh keeps it on while this file is fresh */
  private void keepCameraOn() {
    long now = System.currentTimeMillis();
    if (now - previewTouched < 5000) return;
    previewTouched = now;
    try {
      File f = new File("/data/s20pilot/share/preview");
      if (!f.exists()) new java.io.FileOutputStream(f).close();
      f.setLastModified(now);
    } catch (Exception ignored) {}
  }

  private java.nio.MappedByteBuffer ringHdr;

  /** the camera bridge (s20cam) wrote a frame in the last 2 s: read from the ring header, works with the GL view off */
  private boolean camRingFresh() {
    // only the ring header: the renderer's fps keeps its last value while the camera view is hidden
    try {
      if (ringHdr == null) {
        try (java.io.RandomAccessFile f = new java.io.RandomAccessFile(CameraRenderer.RING, "r")) {
          ringHdr = f.getChannel().map(java.nio.channels.FileChannel.MapMode.READ_ONLY, 0, 4096);
          ringHdr.order(java.nio.ByteOrder.LITTLE_ENDIAN);
        }
      }
      long id = ringHdr.getLong(24) - 1;
      if (id < 0) return false;
      int slots = Math.max(1, ringHdr.getInt(20));
      long written = ringHdr.getLong(64 + 32 * (int) (id % slots) + 24);
      return android.os.SystemClock.elapsedRealtimeNanos() - written < 2_000_000_000L;
    } catch (Exception e) {
      ringHdr = null;  // not there yet, or recreated by a new s20cam: map again next time
      return false;
    }
  }

  private void card(Canvas c, float l, float t, float r, float b, String title, String value, int color) {
    card(c, l, t, r, b, title, value, color, 0);
  }

  /** reserve: room kept free at the right of the value (e.g. for an icon); the value text shrinks to fit */
  private void card(Canvas c, float l, float t, float r, float b, String title, String value, int color, float reserve) {
    box.setStyle(Paint.Style.FILL); box.setColor(PANEL);
    c.drawRoundRect(new RectF(l, t, r, b), 20, 20, box);
    box.setColor(color); c.drawRoundRect(new RectF(l, t, l + 14, b), 7, 7, box);
    text.setTextAlign(Paint.Align.LEFT);
    text.setTextSize(30); text.setColor(GREY); c.drawText(title, l + 40, t + (b - t) * 0.42f, text);
    text.setTextSize(38); text.setColor(Color.WHITE);
    float room = r - l - 60 - reserve, w = text.measureText(value);
    if (w > room && room > 0) text.setTextSize(Math.max(22, 38 * room / w));
    c.drawText(value, l + 40, t + (b - t) * 0.78f, text);
  }

  /** draws word-wrapped text (c == null: only measures); returns the height used */
  private float textBlock(Canvas c, String s, float x, float y, float maxW, float size) {
    text.setTextAlign(Paint.Align.LEFT); text.setTextSize(size); text.setColor(Color.WHITE);
    float lh = size * 1.3f, used = 0;
    int start = 0;
    while (start < s.length()) {
      int cnt = text.breakText(s, start, s.length(), true, maxW, null);
      if (cnt <= 0) break;
      int end = start + cnt;
      if (end < s.length()) { int sp = s.lastIndexOf(' ', end); if (sp > start) end = sp + 1; }
      if (c != null) c.drawText(s.substring(start, end).trim(), x, y + used, text);
      used += lh; start = end;
    }
    return used;
  }

  // ======== driving screen: the g_blinker EON layout (selfdrive/ui/qt/onroad.cc), EON pixels scaled to this screen ========
  // EON coordinates (2160x1080 screen incl. the 20 px border) -> here: left panels keep their distance from the left
  // edge, the navi panel from the right edge, everything scaled by H/1080.
  private float S = 1f;
  private int SW, SH;
  private float ex(float x) { return x * S; }                 // left-anchored EON x
  private float er(float x) { return SW - (2160 - x) * S; }   // right-anchored EON x
  private float ey(float y) { return y * S; }
  private float l1cx = -1, l1ly, l1w;                         // lead frame EMA (g_blinker alpha 0.85)
  private final Map<String, Bitmap> hudBmp = new HashMap<>();
  private static final int B_DIS = Color.rgb(128, 128, 128), B_ENG = Color.rgb(135, 206, 235), B_WARN = Color.rgb(218, 111, 37),
      B_ALERT = Color.rgb(201, 34, 49), OCHRE = Color.rgb(218, 111, 37);

  private Bitmap hud(String name) {
    if (!hudBmp.containsKey(name)) {
      Bitmap b = null;
      try { b = BitmapFactory.decodeStream(getContext().getAssets().open(name)); } catch (Exception ignored) {}
      hudBmp.put(name, b);
    }
    return hudBmp.get(name);
  }

  private boolean blinkOn() { return (System.currentTimeMillis() / 100) % 16 <= 8; }

  /** g_blinker ctText: centred at x, text box bottom at y (box height 1.55 x size); EON units */
  private void ct(Canvas c, String s, float x, float y, float size, int color, boolean shadow) {
    text.setTextSize(size * S); text.setTextAlign(Paint.Align.CENTER);
    float base = ey(y) - size * S * 0.33f;
    if (shadow) { text.setColor(Color.argb(200, 0, 0, 0)); c.drawText(s, x + 3 * S, base + 4 * S, text); }
    text.setColor(color);
    c.drawText(s, x, base, text);
  }

  private void rrect(Canvas c, float x, float y, float w, float h, float r, int fillColor, int strokeColor, float stroke) {
    RectF rf = new RectF(x, y, x + w, y + h);
    box.setStyle(Paint.Style.FILL); box.setColor(fillColor); c.drawRoundRect(rf, r, r, box);
    if (stroke > 0) { box.setStyle(Paint.Style.STROKE); box.setStrokeWidth(stroke); box.setColor(strokeColor); c.drawRoundRect(rf, r, r, box); }
    box.setStyle(Paint.Style.FILL);
  }

  /** text centred in a box (g_blinker ctTextIn) */
  private void inBox(Canvas c, String s, float x, float y, float w, float h, float size, int color) {
    text.setTextSize(size * S); text.setTextAlign(Paint.Align.CENTER); text.setColor(color);
    Paint.FontMetrics fm = text.getFontMetrics();
    c.drawText(s, x + w / 2, y + h / 2 - (fm.ascent + fm.descent) / 2, text);
  }

  private void onroad(Canvas c, int W, int H, JSONObject u, boolean onroad) {
    SW = W; SH = H; S = H / 1080f;
    JSONObject hud = u.optJSONObject("hud") != null ? u.optJSONObject("hud") : new JSONObject();
    JSONObject sv = u.optJSONObject("settings") != null ? u.optJSONObject("settings").optJSONObject("values") : null;
    boolean metric = sv == null || sv.optBoolean("IsMetric", true), debug = sv != null && sv.optBoolean("ShowDebugInfo");
    boolean enabled = u.optBoolean("enabled");
    String alertStatus = u.optString("alert_status"), state = u.optString("state");
    double kph = metric ? 3.6 : 2.23694;

    // 0. border (g_blinker bg_colors): disengaged grey, engaged / override sky blue, warning orange, alert red
    int border = alertStatus.equals("critical") ? B_ALERT : alertStatus.equals("userPrompt") ? B_WARN : enabled ? B_ENG : B_DIS;
    box.setStyle(Paint.Style.STROKE); box.setStrokeWidth(40 * S); box.setColor(border);
    c.drawRect(0, 0, W, H, box);
    JSONArray bsm = hud.optJSONArray("bsm");
    box.setStrokeWidth(0); box.setStyle(Paint.Style.FILL); box.setColor(Color.rgb(255, 215, 0));
    if (bsm != null && bsm.optBoolean(0)) c.drawRect(0, 0, ey(20), H, box);
    if (bsm != null && bsm.optBoolean(1)) c.drawRect(W - ey(20), 0, W, H, box);
    if (!onroad) centered(c, "카메라 미리보기 (탭: 돌아가기)", W / 2f, H - 120, 40, Color.WHITE);

    // 2. header gradient like comma's current UI (hud_renderer.py): black alpha 114 at the top of the view, fading
    // linearly to nothing over 300 px (the old g_blinker one held full dark down to 272 px)
    fill.setShader(new LinearGradient(0, ey(20), 0, ey(320), Color.argb(114, 0, 0, 0), Color.argb(0, 0, 0, 0), Shader.TileMode.CLAMP));
    fill.setStyle(Paint.Style.FILL);
    c.drawRect(ey(20), ey(20), W - ey(20), ey(320), fill);
    fill.setShader(null);

    // 3-4. lane lines (alpha prob, max 0.7) and road edges (alpha 1 - std)
    JSONArray lanes = u.optJSONArray("lanes");
    for (int i = 0; lanes != null && i < lanes.length(); i++) {
      JSONObject l = lanes.optJSONObject(i);
      fill.setColor(Color.argb((int) (255 * Math.max(0, Math.min(0.7, l.optDouble("p")))), 255, 255, 255));
      if (polygon(l.optJSONArray("poly"))) c.drawPath(path, fill);
    }
    JSONArray edges = u.optJSONArray("edges");
    for (int i = 0; edges != null && i < edges.length(); i++) {
      JSONObject e = edges.optJSONObject(i);
      fill.setColor(Color.argb((int) (255 * Math.max(0, Math.min(1, 1.0 - e.optDouble("std")))), 255, 0, 0));
      if (polygon(e.optJSONArray("poly"))) c.drawPath(path, fill);
    }
    // 5. path: two bands with a centre gap, coloured by state (ShowPathStatusColor): not engaged black, cruising green,
    //    lead + steady yellow, accelerating orange, braking red
    JSONObject lead1 = hud.optJSONObject("lead1");
    double acc = hud.optDouble("accel", 0);
    int pc = !enabled ? Color.argb(120, 0, 0, 0) : lead1 == null ? Color.argb(120, 0, 153, 0)
        : Math.abs(acc) < 0.5 ? Color.argb(120, 255, 255, 0) : acc >= 0.5 ? Color.argb(120, 255, 153, 0) : Color.argb(120, 255, 0, 0);
    fill.setColor(pc);
    boolean bands = false;
    for (String k : new String[]{"path_l", "path_r"}) if (polygon(hud.optJSONArray(k))) { c.drawPath(path, fill); bands = true; }
    if (!bands && polygon(u.optJSONArray("path"))) c.drawPath(path, fill);

    // 6-7. lead frames and distance tags (radar orange, vision blue); the frame fills red as the lead gets close
    //     (under 40 m) and faster the quicker we close in (comma's lead indicator rule)
    JSONObject lead2 = hud.optJSONObject("lead2");
    double conv = metric ? 1.0 : 3.28084;
    // the second lead only when it is not the first one again (comma: more than 2 m apart)
    if (lead2 != null && (lead1 == null || Math.abs(lead2.optDouble("d") - lead1.optDouble("d")) > 2.0)) {
      float xl = geo.x(lead2.optInt("xl")), xr = geo.x(lead2.optInt("xr")), ly = geo.y(lead2.optInt("y"));
      float w = Math.max(ey(80), Math.min(ey(256), xr - xl));
      rrect(c, xl - ey(10), ly - 0.8f * w, w + ey(20), 0.8f * w, ey(15), leadFill(lead2), Color.rgb(218, 111, 37), ey(2));
      // its own distance tag under the frame
      float tw = ex(96), tx = xl + w / 2 - tw / 2;
      rrect(c, tx, ly + ey(8), tw, ey(36), ey(12), lead2.optBoolean("radar") ? Color.argb(200, 218, 111, 37) : Color.argb(200, 0, 0, 255), 0, 0);
      inBox(c, String.format(Locale.US, "%.1f", lead2.optDouble("d") * conv), tx, ly + ey(8), tw, ey(36), 30, Color.WHITE);
    }
    if (lead1 != null) {
      float xl = geo.x(lead1.optInt("xl")), xr = geo.x(lead1.optInt("xr"));
      float w = Math.max(ey(180), Math.min(ey(320), xr - xl));
      float cx = Math.max(ey(200), Math.min(W - ey(200), (xl + xr) / 2)), ly = Math.max(ey(150), Math.min(H - ey(120), geo.y(lead1.optInt("y"))));
      if (l1cx < 0) { l1cx = cx; l1ly = ly; l1w = w; }
      l1cx = 0.85f * l1cx + 0.15f * cx; l1ly = 0.85f * l1ly + 0.15f * ly; l1w = 0.85f * l1w + 0.15f * w;
      boolean radar = lead1.optBoolean("radar");
      rrect(c, l1cx - l1w / 2 - ey(10), l1ly - 0.8f * l1w, l1w + ey(20), 0.8f * l1w, ey(15), leadFill(lead1),
          radar ? Color.rgb(255, 175, 3) : Color.rgb(0, 0, 255), ey(3));
      if (radar) {
        rrect(c, l1cx - ey(125), l1ly + ey(25), ey(90), ey(42), ey(15), Color.rgb(255, 175, 3), 0, 0);
        inBox(c, String.format(Locale.US, "%.1f", lead1.optDouble("d") * conv), l1cx - ey(125), l1ly + ey(25), ey(90), ey(42), 40, Color.WHITE);
      }
      double vd = hud.optDouble("vision_d", 0);
      if (vd > 0) {
        rrect(c, l1cx + ey(35), l1ly + ey(25), ey(90), ey(42), ey(15), Color.rgb(0, 0, 255), 0, 0);
        inBox(c, String.format(Locale.US, "%.1f", vd * conv), l1cx + ey(35), l1ly + ey(25), ey(90), ey(42), 40, Color.WHITE);
      }
    } else l1cx = -1;

    JSONObject navi = u.optJSONObject("navi");
    // 8. navi panel (bottom right)
    naviPanel(c, navi != null ? navi.optJSONObject("route") : null);
    // 9. carrot HUD panel (bottom left)
    if (sv == null || sv.optInt("ShowCarrotHud", 1) != 0) carrotHud(c, u, hud, navi, metric, kph, enabled);  // g_blinker ShowCarrotHud
    // 10. camera / section limit sign or bump icon (top left)
    limitSign(c, navi, metric);
    // 11. top info line: IP, SCC bus, storage, (13.) the debug line in UI debug mode, phone battery
    String st = debug ? String.format(Locale.US, "%s  calib:%s  model:%s  cam %.0f fps  plan:%s  a %.2f", state,
        u.optString("calib"), u.optBoolean("model_ok") ? "ok" : "–", cam.fps, hud.optString("plan_src"), acc) : null;
    topLine(c, hud, st, u.optInt("free_space", -1), u.optJSONObject("battery"));
    // 12. bottom line: the steering tune controlsd uses (LT / TP / SR / AO / SAD / LAD)
    tuneLine(c, hud);
    if (onroad) recButton(c, W, H); else recBtn.setEmpty();
    // 14. top right: steering wheel (actual / target angle), brake and Auto Hold chips; top centre: traffic light
    if (onroad) {
      steerWidget(c, u, hud);
      chips(c, hud);
    }
    trafficLight(c, navi != null ? navi.optJSONObject("signal") : null);
    // 15. clock and date
    ct(c, new SimpleDateFormat("HH:mm", Locale.KOREAN).format(new java.util.Date()), ex(190), 205, 100, Color.WHITE, true);
    ct(c, new SimpleDateFormat("MM-dd(E)", Locale.KOREAN).format(new java.util.Date()), ex(190), 275, 60, Color.WHITE, true);
    // 18. alerts last, over everything: rounded boxes coloured by status, full-size ones fill the view
    alerts(c, u, hud.optString("alert_size"));
  }

  /** lead frame fill: transparent far away, red closer than 40 m and while closing in (comma's lead indicator) */
  private static int leadFill(JSONObject lead) {
    double d = lead.optDouble("d", 100), v = lead.optDouble("v", 0);
    if (!(d < 40)) return Color.argb(10, 0, 0, 0);
    double a = 255 * (1.0 - d / 40.0) + (v < 0 ? 255 * (-v / 10.0) : 0);
    int alpha = (int) (Math.max(0, Math.min(255, a)) * 0.7);  // the car stays visible through it
    return alpha < 10 ? Color.argb(10, 0, 0, 0) : Color.argb(alpha, 201, 34, 49);
  }

  /** the steering wheel box (top right): a wheel turned by the actual angle with its degrees, the target in green */
  private void steerWidget(Canvas c, JSONObject u, JSONObject hud) {
    float x = er(1820), y = ey(100), w = ex(290), h = ey(150);
    rrect(c, x, y, w, h, ey(30), Color.argb(90, 0, 0, 0), Color.argb(120, 255, 255, 255), ey(2));
    double a = u.optDouble("steer", 0);
    if (Double.isNaN(a)) a = 0;
    float r = ey(50), cx = x + ey(22) + r, cy = y + h / 2;
    c.save();
    c.rotate((float) -a, cx, cy);  // + = left (counter-clockwise), as the car's wheel
    box.setStyle(Paint.Style.STROKE); box.setStrokeCap(Paint.Cap.ROUND); box.setColor(Color.WHITE);
    box.setStrokeWidth(ey(9));
    c.drawCircle(cx, cy, r - ey(5), box);
    box.setStrokeWidth(ey(8));
    c.drawLine(cx - r + ey(8), cy + ey(4), cx - ey(12), cy + ey(4), box);  // spokes: left, right, bottom
    c.drawLine(cx + ey(12), cy + ey(4), cx + r - ey(8), cy + ey(4), box);
    c.drawLine(cx, cy + ey(14), cx, cy + r - ey(8), box);
    box.setStrokeCap(Paint.Cap.BUTT); box.setStyle(Paint.Style.FILL);
    c.drawCircle(cx, cy + ey(4), ey(14), box);
    box.setColor(Color.rgb(255, 175, 3));  // the top mark shows how far it is turned
    c.drawRoundRect(new RectF(cx - ey(5), cy - r - ey(1), cx + ey(5), cy - r + ey(16)), ey(3), ey(3), box);
    c.restore();
    float tx = cx + r + ey(20);
    text.setTextAlign(Paint.Align.LEFT); text.setTextSize(50 * S); text.setColor(Color.WHITE);
    c.drawText(deg(a), tx, y + ey(68), text);
    if (!hud.isNull("steer_target") && hud.has("steer_target")) {
      String tg = deg(hud.optDouble("steer_target"));
      float k = 1f, room = x + w - ey(12) - tx;  // shrink both parts when "목표 -123°" would run past the box
      text.setTextSize(30 * S);
      float need = text.measureText("목표 ");
      text.setTextSize(40 * S);
      need += text.measureText(tg);
      if (need > room && room > 0) k = room / need;
      text.setTextSize(30 * S * k); text.setColor(GREY);
      c.drawText("목표", tx, y + ey(122), text);
      float lw = text.measureText("목표 ");
      text.setTextSize(40 * S * k); text.setColor(Color.rgb(0, 203, 0));
      c.drawText(tg, tx + lw, y + ey(122), text);
    }
  }

  private static String deg(double a) {
    return String.format(Locale.US, Math.abs(a) < 9.95 ? "%.1f°" : "%.0f°", a);
  }

  /** brake (pedal or brake lights) and Auto Hold chips under the steering wheel box */
  private void chips(Canvas c, JSONObject hud) {
    float y = ey(262), h = ey(96), w = ex(140);
    boolean brake = hud.optBoolean("brake") || (!hud.isNull("brake_lights") && hud.optBoolean("brake_lights"));
    chip(c, er(1820), y, w, h, "브레이크", brake ? Color.argb(210, 201, 34, 49) : 0, false);
    int ah = hud.optInt("autohold", -1);  // -1 unknown (no Auto Hold frames: hidden), 0 off, 1 holding, 2+ warning
    if (ah >= 0) chip(c, er(1970), y, w, h, "오토홀드", ah == 1 ? Color.argb(210, 0, 153, 0) : ah > 1 ? Color.argb(220, 218, 111, 37) : 0, true);
  }

  /** a chip: symbol on top, label under it; on = filled with its colour, off (0) = dim grey */
  private void chip(Canvas c, float x, float y, float w, float h, String label, int on, boolean autoHold) {
    boolean lit = on != 0;
    rrect(c, x, y, w, h, ey(22), lit ? on : Color.argb(90, 0, 0, 0), lit ? Color.WHITE : Color.argb(90, 255, 255, 255), ey(2));
    int fg = lit ? Color.WHITE : Color.argb(110, 255, 255, 255);
    float cx = x + w / 2, cy = y + ey(34), r = ey(17);
    box.setStyle(Paint.Style.STROKE); box.setStrokeWidth(ey(4)); box.setColor(fg);
    c.drawCircle(cx, cy, r, box);
    if (autoHold) {
      inBox(c, "A", cx - r, cy - r, 2 * r, 2 * r, 26, fg);
    } else {  // the brake lamp: (!) -> a circle between two arcs
      RectF o = new RectF(cx - r - ey(9), cy - r - ey(5), cx + r + ey(9), cy + r + ey(5));
      c.drawArc(o, 130, 100, false, box);
      c.drawArc(o, -50, 100, false, box);
      inBox(c, "!", cx - r, cy - r, 2 * r, 2 * r, 26, fg);
    }
    box.setStyle(Paint.Style.FILL);
    inBox(c, label, x, y + ey(56), w, ey(36), 26, fg);
  }

  /** the nav app's traffic light (top centre): red (or yellow), left arrow, green, seconds left under the lit ones */
  private void trafficLight(Canvas c, JSONObject sig) {
    JSONArray lamps = sig != null ? sig.optJSONArray("lamps") : null;
    if (lamps == null || lamps.length() == 0) return;
    String[] on = new String[3];
    int[] left = {-1, -1, -1};
    for (int i = 0; i < lamps.length(); i++) {
      JSONArray l = lamps.optJSONArray(i);
      if (l == null) continue;
      String k = l.optString(0);
      int slot = k.equals("red") || k.equals("yellow") ? 0 : k.equals("left") ? 1 : k.equals("green") ? 2 : -1;
      if (slot < 0 || (slot == 0 && on[0] != null && on[0].equals("red"))) continue;
      on[slot] = k; left[slot] = l.optInt(1, -1);
    }
    float d = ey(64), gap = ey(14), pad = ey(14), w = 3 * d + 2 * gap + 2 * pad, h = d + 2 * pad;
    float x = SW / 2f - w / 2, y = ey(92);
    rrect(c, x, y, w, h, h / 2, Color.argb(170, 0, 0, 0), Color.argb(120, 255, 255, 255), ey(2));
    int red = Color.rgb(229, 55, 47), yellow = Color.rgb(245, 190, 30), green = Color.rgb(34, 179, 74), off = Color.rgb(42, 47, 53);
    for (int i = 0; i < 3; i++) {
      float cx = x + pad + d / 2 + i * (d + gap), cy = y + h / 2;
      int col = on[i] == null ? off : i == 0 ? (on[0].equals("yellow") ? yellow : red) : green;
      if (on[i] != null) { fill.setColor((col & 0x00ffffff) | 0x50000000); c.drawCircle(cx, cy, d / 2 + ey(7), fill); }
      fill.setColor(col); c.drawCircle(cx, cy, d / 2, fill);
      if (i == 1) {  // the left arrow
        box.setStyle(Paint.Style.STROKE); box.setStrokeWidth(ey(6)); box.setStrokeCap(Paint.Cap.ROUND);
        box.setColor(on[1] != null ? Color.WHITE : Color.argb(70, 255, 255, 255));
        c.drawLine(cx + ey(17), cy, cx - ey(17), cy, box);
        c.drawLine(cx - ey(17), cy, cx - ey(4), cy - ey(13), box);
        c.drawLine(cx - ey(17), cy, cx - ey(4), cy + ey(13), box);
        box.setStrokeCap(Paint.Cap.BUTT); box.setStyle(Paint.Style.FILL);
      }
      if (on[i] != null && left[i] >= 0) {
        float pw = ey(70);
        rrect(c, cx - pw / 2, y + h + ey(8), pw, ey(44), ey(22), Color.argb(170, 0, 0, 0), 0, 0);
        inBox(c, Integer.toString(left[i]), cx - pw / 2, y + h + ey(8), pw, ey(44), 34, i == 0 && on[0].equals("red")
            ? Color.rgb(255, 120, 110) : i == 0 ? yellow : Color.rgb(127, 227, 154));
      }
    }
    int dist = sig.optInt("dist", -1);
    if (dist > 0) {
      text.setTextAlign(Paint.Align.LEFT); text.setTextSize(30 * S); text.setColor(Color.WHITE);
      text.setShadowLayer(6, 0, 0, Color.BLACK);
      c.drawText(dist + "m", x + w + ey(14), y + h / 2 + ey(11), text);
      text.clearShadowLayer();
    }
  }

  private void carrotHud(Canvas c, JSONObject u, JSONObject hud, JSONObject navi, boolean metric, double kph, boolean enabled) {
    rrect(c, ex(40), ey(560), ex(475), ey(495), ey(30), Color.argb(90, 0, 0, 0), Color.WHITE, ey(2));
    // device row like g_blinker: CPU temp, TPMS (2x2, psi, red below 31, "--" when unknown), GPU temp (s20: instead of
    // CPU load; the GPU runs the driving model)
    boolean blink = blinkOn();
    double ct = u.optDouble("cpu_temp"), gt = u.optDouble("gpu_temp");
    // CPU = the cores' average (nPilot); red blinking from 85 °C, orange from 70 °C (nPilot's colors)
    rrect(c, ex(60), ey(592), ex(130), ey(90), ey(15), ct >= 85 && blink ? Color.argb(190, 201, 34, 49)
        : ct >= 70 ? Color.argb(190, 230, 140, 0) : Color.argb(190, 0, 153, 0), 0, 0);
    inBox(c, "CPU", ex(60), ey(596), ex(130), ey(34), 25, Color.WHITE);
    inBox(c, String.format(Locale.US, "%.0f°C", ct), ex(60), ey(630), ex(130), ey(48), 40, Color.WHITE);
    rrect(c, ex(210), ey(592), ex(130), ey(90), ey(15), Color.argb(220, 0, 0, 0), 0, 0);
    JSONArray tp = hud.optJSONArray("tpms");
    for (int i = 0; i < 4; i++) {
      double p = tp != null ? tp.optDouble(i, -1) : -1;
      boolean ok = p >= 5 && p <= 60;
      float x = ex(210 + 65 * (i % 2)), y = ey(592 + 45 * (i / 2));
      inBox(c, ok ? String.format(Locale.US, "%.0f", p) : "--", x, y, ex(65), ey(45), 40,
          ok && p < 31 ? Color.rgb(255, 90, 90) : Color.WHITE);
    }
    rrect(c, ex(360), ey(592), ex(130), ey(90), ey(15), gt >= 85 && blink ? Color.argb(190, 201, 34, 49)
        : gt >= 70 ? Color.argb(190, 230, 140, 0) : Color.argb(190, 0, 153, 0), 0, 0);  // same colors as the CPU
    inBox(c, "GPU", ex(360), ey(596), ex(130), ey(34), 25, Color.WHITE);
    inBox(c, Double.isNaN(gt) || gt <= 0 ? "--" : String.format(Locale.US, "%.0f°C", gt), ex(360), ey(630), ex(130), ey(48), 40, Color.WHITE);
    // current speed with speed_bg over it, set speed (green), applied speed + source (navi limiter)
    ct(c, String.format(Locale.US, "%.0f", u.optDouble("v_ego") * kph), ex(160), 880, 120, Color.WHITE, true);
    Bitmap bg = hud("speed_bg.png");
    if (bg != null) c.drawBitmap(bg, null, new RectF(ex(60), ey(770), ex(410), ey(920)), bmp);
    double vc = u.optDouble("v_cruise");
    boolean setValid = enabled && vc >= 10 && vc < 255;
    ct(c, setValid ? String.format(Locale.US, "%.0f", metric ? vc : vc * 0.621371) : "--", ex(330), 850, 60, Color.rgb(0, 203, 0), true);
    JSONObject cam = navi != null ? navi.optJSONObject("cam") : null;
    if (cam != null && cam.optBoolean("active") && setValid && Math.abs(cam.optDouble("cap_kph") - vc) > 0.5) {
      ct(c, String.format(Locale.US, "%.0f", metric ? cam.optDouble("cap_kph") : cam.optDouble("cap_kph") * 0.621371), ex(410), 780, 50, OCHRE, true);
      ct(c, cam.optString("source"), ex(410), 730, 30, OCHRE, true);
    }
    // gear
    String g = hud.optString("gear");
    String gl = g.equals("park") ? "P" : g.equals("reverse") ? "R" : g.equals("neutral") ? "N" : g.equals("drive") ? "D"
        : g.equals("sport") ? "S" : g.equals("low") ? "L" : g.equals("manumatic") ? "M" : "";
    if (!gl.isEmpty()) {
      rrect(c, ex(430), ey(820), ex(70), ey(80), ey(10), Color.argb(210, 0, 153, 0), Color.WHITE, ey(3));
      inBox(c, gl, ex(430), ey(820), ex(70), ey(80), 70, Color.WHITE);
    }
    // gap bars (g_blinker cruise gap 1..4 with MAD, else personality: aggressive 1, standard 2, relaxed 3) and drive mode box
    int pers = hud.optInt("personality", 1);
    int bars = hud.optInt("gap", 0) > 0 ? Math.min(4, hud.optInt("gap", 0)) : pers + 1;
    for (int i = 0; i < bars; i++)
      rrect(c, ex(430), ey(997 - 20 * i), ex(70), ey(18), ey(4), Color.argb(210, 0, 153, 0), Color.WHITE, ey(3));
    String[] modes = {"FAST", "NORM", "SAFE"};
    int[] modeCol = {Color.argb(210, 201, 34, 49), Color.argb(210, 191, 191, 191), Color.argb(210, 255, 175, 3)};
    int pi = Math.max(0, Math.min(2, pers));
    rrect(c, ex(55), ey(967), ex(110), ey(48), ey(15), modeCol[pi], Color.WHITE, ey(2));
    inBox(c, modes[pi], ex(55), ey(967), ex(110), ey(48), 32, Color.WHITE);
    // longitudinal source (g_blinker e2eReason): OFF / ACC / VIS (lead) / E2E
    String src = hud.optString("plan_src");
    String rs = !enabled || !hud.optBoolean("long") ? "OFF" : src.startsWith("lead") ? "VIS" : src.equals("e2e") ? "E2E" : "ACC";
    int rc = rs.equals("VIS") ? Color.rgb(0, 0, 255) : rs.equals("E2E") ? Color.rgb(255, 165, 0)
        : rs.equals("OFF") ? Color.argb(150, 128, 128, 128) : Color.rgb(128, 128, 128);
    rrect(c, ex(305), ey(967), ex(110), ey(48), ey(15), rc, Color.WHITE, ey(2));
    inBox(c, rs, ex(305), ey(967), ex(110), ey(48), 40, Color.WHITE);
    // LIMIT / CAM / BUMP box with its label
    String label = "LIMIT"; int boxCol = Color.argb(210, 255, 255, 255), txtCol = Color.BLACK; String val = "";
    int road = navi != null ? navi.optInt("road_limit") : 0;
    if (cam != null && cam.optString("source").equals("bump")) {
      label = "BUMP"; boxCol = Color.rgb(218, 202, 37); val = Integer.toString((int) Math.round(cam.optDouble("limit")));
    } else if (cam != null && !cam.optString("source").isEmpty()) {
      String s = cam.optString("source");
      label = s.equals("section") || s.equals("boost") ? "구간" : "CAM";
      boxCol = blinkOn() ? Color.rgb(201, 34, 49) : Color.rgb(218, 202, 37); txtCol = Color.WHITE;
      val = Integer.toString((int) Math.round(cam.optDouble("limit")));
    } else if (road > 0) {
      val = Integer.toString(road);
      if (u.optDouble("v_ego") * 3.6 > road + 2) { boxCol = Color.rgb(201, 34, 49); txtCol = Color.WHITE; }
    }
    if (!val.isEmpty()) {
      ct(c, label, ex(235), 960, 30, Color.WHITE, true);
      rrect(c, ex(180), ey(967), ex(110), ey(48), ey(15), boxCol, Color.WHITE, ey(2));
      inBox(c, val, ex(180), ey(967), ex(110), ey(48), 40, txtCol);
    }
  }

  private void limitSign(Canvas c, JSONObject navi, boolean metric) {
    JSONObject cam = navi != null ? navi.optJSONObject("cam") : null;
    if (cam == null || cam.optString("source").isEmpty()) return;
    String src = cam.optString("source");
    int dist = cam.optInt("dist"), lim = (int) Math.round(cam.optDouble("limit"));
    String d = dist >= 1000 ? String.format(Locale.US, "%.1fkm", dist / 1000.0) : dist + "m";
    if (src.equals("bump")) {
      Bitmap b = hud("speed_bump.png");
      if (b != null) c.drawBitmap(b, null, new RectF(ex(65), ey(290), ex(188), ey(444)), bmp);
      inBox(c, d, ex(26), ey(446), ex(202), ey(60), 48, Color.WHITE);
      return;
    }
    if (lim < 10 || lim > 130) return;
    float cx = ex(127), cy = ey(367), r = ey(77);
    fill.setColor(Color.rgb(201, 34, 49)); c.drawCircle(cx, cy, r, fill);
    fill.setColor(Color.WHITE); c.drawCircle(cx, cy, r - ey(11), fill);
    inBox(c, Integer.toString(lim), cx - r, cy - r, 2 * r, 2 * r, 64, Color.argb(230, 0, 0, 0));
    boolean section = src.equals("section") || src.equals("boost");
    String dl = section ? "구간 " + d : d;
    ct(c, dl, cx, 495, section ? 34 : 48, Color.WHITE, true);
    double avg = cam.optDouble("section_avg", 0);
    if (section && avg > 0) ct(c, String.format(Locale.US, "평균 %.0f", avg), cx, 540, 34, avg > lim ? Color.rgb(255, 60, 60) : Color.WHITE, true);
  }

  /** phone battery: {"85%", arrow, " +1234mA", arrow colour}, null when unknown */
  static Object[] batteryParts(JSONObject b) {
    if (b == null || !b.has("pct")) return null;
    String state = b.optString("state");
    boolean charging = state.equals("charging"), draining = state.equals("discharging");
    String arrow = charging ? "↑" : draining ? "↓" : b.optBoolean("plugged") ? "=" : "";
    int col = charging ? Color.rgb(80, 220, 100) : draining ? Color.rgb(255, 175, 3) : Color.argb(200, 255, 255, 255);
    String ma = b.isNull("ma") || !b.has("ma") ? "" : String.format(Locale.US, " %+dmA", b.optInt("ma"));
    return new Object[]{b.optInt("pct") + "%", arrow, ma + (b.optBoolean("fast") && charging ? " 고속" : ""), col};
  }

  /** bottom line between the HUD box and the navi panel: the steering tune controlsd uses now.
   *  LT applied torque tune, TP torqued's filtered (green: valid and used), SR car / live, AO angle offset fast / average,
   *  SAD steering delay (orange: the SteerActuatorDelay setting), LAD the car's longitudinal actuator delay */
  private void tuneLine(Canvas c, JSONObject hud) {
    java.util.List<String> keys = new java.util.ArrayList<>(), values = new java.util.ArrayList<>();
    java.util.List<Integer> colors = new java.util.ArrayList<>();
    int dim = Color.argb(170, 255, 255, 255);
    JSONArray lt = hud.optJSONArray("lt"), tp = hud.optJSONArray("tp"), sr = hud.optJSONArray("sr"), ao = hud.optJSONArray("ao");
    if (lt != null) { keys.add("LT"); values.add(String.format(Locale.US, "%.2f/%.3f", lt.optDouble(0), lt.optDouble(1))); colors.add(dim); }
    if (tp != null) {
      keys.add("TP"); values.add(String.format(Locale.US, "%.2f/%.3f", tp.optDouble(0), tp.optDouble(1)));
      colors.add(tp.optBoolean(2) && tp.optBoolean(3) ? Color.rgb(120, 220, 120) : Color.argb(120, 255, 255, 255));
    }
    if (sr != null) { keys.add("SR"); values.add(String.format(Locale.US, "%.2f/%.2f", sr.optDouble(0), sr.optDouble(1))); colors.add(dim); }
    if (ao != null) { keys.add("AO"); values.add(String.format(Locale.US, "%.2f/%.2f", ao.optDouble(0), ao.optDouble(1))); colors.add(dim); }
    if (hud.has("sad") && !hud.isNull("sad")) {
      keys.add("SAD"); values.add(String.format(Locale.US, "%.2f", hud.optDouble("sad")));
      colors.add(hud.optBoolean("sad_custom") ? Color.rgb(255, 175, 3) : dim);
    }
    if (hud.has("lad") && !hud.isNull("lad")) { keys.add("LAD"); values.add(String.format(Locale.US, "%.2f", hud.optDouble("lad"))); colors.add(dim); }
    if (keys.isEmpty()) return;
    float left = ex(530), right = er(1630), size = 27 * S;
    text.setTextAlign(Paint.Align.LEFT); text.setTextSize(size);
    float total = 0;
    for (int i = 0; i < keys.size(); i++) total += text.measureText(keys.get(i) + " " + values.get(i) + "   ");
    if (total > right - left && right > left) { size *= (right - left) / total; total = right - left; text.setTextSize(size); }
    float x = Math.max(left, (left + right) / 2 - total / 2), base = SH - ey(26);
    text.setShadowLayer(5, 0, 0, Color.BLACK);
    for (int i = 0; i < keys.size(); i++) {
      text.setColor(Color.argb(230, 255, 255, 255)); c.drawText(keys.get(i) + " ", x, base, text); x += text.measureText(keys.get(i) + " ");
      text.setColor(colors.get(i)); c.drawText(values.get(i) + "   ", x, base, text); x += text.measureText(values.get(i) + "   ");
    }
    text.clearShadowLayer();
  }

  private void topLine(Canvas c, JSONObject hud, String debugLine, int freeSpace, JSONObject battery) {
    text.setTextSize(34 * S); text.setTextAlign(Paint.Align.LEFT); text.setColor(Color.argb(200, 255, 255, 255));
    float x = ex(55), base = ey(70);
    String ip = net.optString("ip");
    if (!ip.isEmpty()) { c.drawText(ip + "  ", x, base, text); x += text.measureText(ip + "  "); }
    int bus = hud.optInt("scc_bus", -1);
    if (bus >= 0) {
      text.setColor(Color.WHITE); c.drawText("SCC ", x, base, text); x += text.measureText("SCC ");
      rrect(c, x, ey(36), ey(36), ey(42), ey(8), Color.rgb(190, 0, 0), 0, 0);
      inBox(c, Integer.toString(bus), x, ey(36), ey(36), ey(42), 34, Color.WHITE);
      x += ey(36) + ex(20);
    }
    if (freeSpace >= 0) {  // storage left like nPilot's onroad box: orange under 20 %, red under 10 %
      String fs = "저장 " + freeSpace + "%  ";
      text.setColor(freeSpace < 10 ? Color.rgb(255, 90, 90) : freeSpace < 20 ? Color.rgb(255, 175, 3) : Color.argb(200, 255, 255, 255));
      c.drawText(fs, x, base, text); x += text.measureText(fs);
      text.setColor(Color.argb(200, 255, 255, 255));
    }
    // right: the phone battery, "배터리 85% ↑ +1234mA" (arrow green charging, orange draining, = plugged and held)
    // (the LT / SR that were here are in the bottom tuning line now)
    Object[] bp = batteryParts(battery);
    float bw = 0;
    if (bp != null) {
      String t0 = "배터리 " + bp[0] + " ", t1 = (String) bp[1], t2 = (String) bp[2];
      bw = text.measureText(t0) + text.measureText(t1) + text.measureText(t2);
      float bx = SW - ex(40) - bw;
      text.setTextAlign(Paint.Align.LEFT);
      int pct = battery.optInt("pct");
      text.setColor(pct < 15 ? Color.rgb(255, 90, 90) : Color.argb(200, 255, 255, 255)); c.drawText(t0, bx, base, text); bx += text.measureText(t0);
      text.setColor((Integer) bp[3]); c.drawText(t1, bx, base, text); bx += text.measureText(t1);
      text.setColor(Color.argb(200, 255, 255, 255)); c.drawText(t2, bx, base, text);
    }
    if (debugLine != null) {  // next to the IP / SCC, cut before the battery (it was at the bottom, over the HUD panel)
      float right = SW - ex(40) - bw - ex(30);
      fill.setColor(Color.rgb(43, 140, 245)); c.drawCircle(x + ey(9), base - ey(11), ey(9), fill);
      x += ey(30);
      text.setTextSize(30 * S); text.setTextAlign(Paint.Align.LEFT);
      if (right > x) c.drawText(TextUtils.ellipsize(debugLine, new android.text.TextPaint(text), right - x,
          TextUtils.TruncateAt.END).toString(), x, base, text);
    }
  }

  /** g_blinker bottom-right navi panel: instruction, turn card (icon + distance), ETA / remaining, road or safety text */
  private void naviPanel(Canvas c, JSONObject r) {
    if (r == null) return;
    float x0 = er(1649), y0 = ey(747), w = ex(481), h = ey(308);
    rrect(c, x0, y0, w, h, ey(29), Color.argb(150, 0, 0, 0), Color.argb(220, 255, 255, 255), ey(2));
    text.setTextSize(29 * S); text.setColor(Color.WHITE); text.setTextAlign(Paint.Align.LEFT);
    String title = r.optString("title");
    c.drawText(TextUtils.ellipsize(title, new android.text.TextPaint(text), ex(454), TextUtils.TruncateAt.END).toString(), er(1662), ey(790), text);
    // turn card
    float cx0 = er(1662), cy0 = ey(809);
    rrect(c, cx0, cy0, ex(108), ey(236), ey(12), Color.argb(170, 55, 55, 55), Color.argb(230, 255, 255, 255), ey(2));
    int t = r.optInt("turn_type", -1);
    String tt = r.optString("turn_text");
    String icon = (t == 12 || t == 16 || t == 1000) ? "turn_l.png" : (t == 13 || t == 19 || t == 1001) ? "turn_r.png" : t == 14 || tt.contains("유턴") ? "turn_u.png"
        : (t == 7 || t == 17 || t == 44 || t == 75 || t == 76 || t == 102 || t == 105 || t == 112 || t == 115 || t == 118) ? "lane_change_l.png"
        : (t == 6 || t == 18 || t == 43 || t == 73 || t == 74 || t == 101 || t == 104 || t == 111 || t == 114 || t == 117 || t == 123 || t == 124) ? "lane_change_r.png" : null;
    Bitmap b = icon != null ? hud(icon) : null;
    if (b != null) c.drawBitmap(b, new Rect(48, 48, 208, 208), new RectF(er(1665), ey(826), er(1665) + ex(102), ey(826) + ey(152)), bmp);
    else { text.setTextAlign(Paint.Align.CENTER); text.setTextSize(60 * S); c.drawText("↑", cx0 + ex(54), ey(920), text); }
    double dist = r.optDouble("dist", -1);
    if (dist >= 0) {
      String ds = dist < 1000 ? String.format(Locale.US, "%.0f m", dist) : String.format(Locale.US, "%.1f km", dist / 1000);
      inBox(c, ds, cx0, ey(985), ex(108), ey(50), 29, Color.WHITE);
    }
    // ETA and remaining distance
    double rt = r.optDouble("remain_time", -1), rd = r.optDouble("remain_dist", -1);
    float x = er(1780), base = ey(868);
    text.setTextAlign(Paint.Align.LEFT); text.setColor(Color.WHITE);
    if (rt > 0) {
      java.util.Calendar cal = java.util.Calendar.getInstance(); cal.add(java.util.Calendar.SECOND, (int) rt);
      int hh = cal.get(java.util.Calendar.HOUR_OF_DAY), mm = cal.get(java.util.Calendar.MINUTE);
      String[] parts = {hh < 12 ? "오전 " : "오후 ", String.format(Locale.US, "%d:%02d", hh % 12 == 0 ? 12 : hh % 12, mm), " 예정  "};
      float[] sz = {24, 40, 18};
      for (int i = 0; i < 3; i++) { text.setTextSize(sz[i] * S); c.drawText(parts[i], x, base, text); x += text.measureText(parts[i]); }
    }
    if (rd > 0) {
      String v = rd < 1000 ? String.format(Locale.US, "%.0f", rd) : String.format(Locale.US, "%.1f", rd / 1000), un = rd < 1000 ? "m" : "km";
      text.setTextSize(40 * S); c.drawText(v, x, base, text); x += text.measureText(v);
      text.setTextSize(24 * S); c.drawText(un, x, base, text);
    }
    // road name, or the safety notice in a green pill
    String road = r.optString("road");
    if (!road.isEmpty()) {
      text.setTextSize(37 * S);
      String s = TextUtils.ellipsize(road, new android.text.TextPaint(text), ex(330), TextUtils.TruncateAt.END).toString();
      float tw = text.measureText(s) + ex(24);
      if (r.optBoolean("sdi")) rrect(c, er(1780), ey(968), tw, ey(53), ey(12), Color.argb(230, 0, 120, 55), 0, 0);
      text.setColor(Color.WHITE); c.drawText(s, er(1780) + ex(12), ey(1007), text);
    }
  }

  /** alerts in rounded boxes coloured by status like comma's (normal dark, userPrompt orange, critical red): small /
   *  mid at the bottom between the HUD box and the navi panel, text wrapped; full ones fill the whole view, over
   *  everything else (e.g. s20uid's "즉시 운전하세요 / 시스템 응답 없음" when selfdrived stops answering) */
  private void alerts(Canvas c, JSONObject u, String size) {
    JSONArray al = u.optJSONArray("alert");
    String a1 = al != null ? al.optString(0).trim() : "", a2 = al != null ? al.optString(1).trim() : "";
    if (a1.isEmpty() && a2.isEmpty()) return;
    if (a1.isEmpty()) { a1 = a2; a2 = ""; }
    String status = u.optString("alert_status");
    int bg = status.equals("critical") ? Color.argb(241, 201, 34, 49) : status.equals("userPrompt") ? Color.argb(241, 218, 111, 37)
        : Color.argb(235, 21, 21, 21);
    boolean full = size.equals("full"), mid = size.equals("mid");
    float maxW = full ? SW * 0.9f : Math.max(Math.min(SW - ex(80), ex(800)), SW - 2 * ex(540)) - 2 * ey(28);
    // text sizes (shrunk until it wraps into the allowed lines), lines, line heights
    float s1 = lineSize(a1, maxW, full ? (a1.length() > 15 ? 110 : 150) * S : (mid ? 66 : 56) * S, full ? 3 : 2);
    float s2 = a2.isEmpty() || !(full || mid) ? 0 : lineSize(a2, maxW, (full ? 74 : 46) * S, full ? 3 : 2);
    java.util.List<String> l1 = lines(a1, s1, maxW, full ? 3 : 2), l2 = s2 > 0 ? lines(a2, s2, maxW, full ? 3 : 2) : new java.util.ArrayList<>();
    float lh1 = s1 * 1.25f, lh2 = s2 * 1.3f, gap = l2.isEmpty() ? 0 : ey(full ? 50 : 6);
    float block = l1.size() * lh1 + gap + l2.size() * lh2, top;
    if (full) {
      c.drawColor(bg);
      top = SH / 2f - block / 2;
    } else {
      float pad = ey(28), bw = maxW + 2 * pad, bh = block + 2 * pad, bx = SW / 2f - bw / 2, by = SH - ey(62) - bh;
      RectF r = new RectF(bx, by, bx + bw, by + bh);
      box.setStyle(Paint.Style.FILL); box.setColor(bg);
      c.drawRoundRect(r, ey(30), ey(30), box);
      // comma's gradient: a little darker towards the bottom
      fill.setShader(new LinearGradient(0, by, 0, by + bh, Color.argb(13, 0, 0, 0), Color.argb(90, 0, 0, 0), Shader.TileMode.CLAMP));
      c.drawRoundRect(r, ey(30), ey(30), fill);
      fill.setShader(null);
      top = by + pad;
    }
    text.setTextAlign(Paint.Align.CENTER);
    float y = top;
    text.setTextSize(s1); text.setColor(Color.WHITE);
    for (String l : l1) { c.drawText(l, SW / 2f, y + lh1 * 0.8f, text); y += lh1; }
    y += gap;
    text.setTextSize(s2); text.setColor(Color.argb(235, 255, 255, 255));
    for (String l : l2) { c.drawText(l, SW / 2f, y + lh2 * 0.78f, text); y += lh2; }
  }

  /** the text size (from `size` down) at which s wraps into at most maxLines lines of maxW */
  private float lineSize(String s, float maxW, float size, int maxLines) {
    for (int i = 0; i < 6 && wrap(s, size, maxW).size() > maxLines; i++) size *= 0.85f;
    return size;
  }

  private java.util.List<String> lines(String s, float size, float maxW, int maxLines) {
    java.util.List<String> l = wrap(s, size, maxW);
    return l.size() > maxLines ? l.subList(0, maxLines) : l;
  }

  /** word wrap at `size` (at spaces when it can, else anywhere: Korean alerts may have none); '\n' starts a new line */
  private java.util.List<String> wrap(String s, float size, float maxW) {
    java.util.List<String> out = new java.util.ArrayList<>();
    text.setTextSize(size);
    for (String para : s.split("\n")) {
      para = para.trim();
      int start = 0;
      while (start < para.length()) {
        int n = text.breakText(para, start, para.length(), true, maxW, null);
        if (n <= 0) break;
        int end = start + n;
        if (end < para.length()) { int sp = para.lastIndexOf(' ', end); if (sp > start) end = sp + 1; }
        out.add(para.substring(start, end).trim());
        start = end;
      }
    }
    return out;
  }

  private void fps(Canvas c, int W) {
    text.setTextSize(28); text.setColor(Color.GRAY); text.setTextAlign(Paint.Align.RIGHT);
    c.drawText(String.format("cam %.0f fps", cam.fps), W - 40, 60, text);
  }

  private void centered(Canvas c, String s, float x, float y, float size, int color) {
    text.setTextSize(size); text.setColor(color); text.setTextAlign(Paint.Align.CENTER);
    text.setShadowLayer(6, 0, 0, Color.BLACK);
    c.drawText(s, x, y, text);
    text.clearShadowLayer();
  }

  // settings -> S20 -> "광각 카메라로 두 영상": both frames from the ultra-wide (checked every 2 s)
  private boolean wideOn;
  private long wideChecked;

  private String camModeLabel = "";

  /** what the camera bridge runs (cam_active.txt): " · 듀얼" (both cameras, from the HAL or through the camera service), " · 광각" (ultra-wide alone) or "" */
  private String camLabel() {
    long now = android.os.SystemClock.elapsedRealtime();
    if (now - wideChecked > 2000) {
      wideChecked = now;
      String m;
      try { m = new String(java.nio.file.Files.readAllBytes(new java.io.File("/data/s20pilot/share/cam_active.txt").toPath())).trim(); }
      catch (Exception e) { m = ""; }
      camModeLabel = m.equals("uw") ? " · 광각" : (m.equals("dual") || m.equals("hal")) ? " · 듀얼" : "";
      wideOn = !camModeLabel.isEmpty();
    }
    return camModeLabel;
  }
}
