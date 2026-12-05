package ai.s20.ui;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.graphics.Color;
import android.opengl.GLSurfaceView;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;

/**
 * The phone's home screen, like the comma 3: a spinner while openpilot starts, the offroad home screen, and the camera
 * with the openpilot overlay while driving. Settings button (or long press): settings. Tap on the home screen: camera preview.
 */
public final class MainActivity extends Activity {
  private GLSurfaceView gl;
  private volatile boolean camShown = true;
  private SettingsView settings;
  private OverlayView overlay;
  // offroad screen off (settings -> 장치 -> "주행 안 할 때 화면 끄기", S20ScreenOffMin): after that many minutes without a
  // touch on the home screen, a black view over everything and the window at minimum brightness (AMOLED: pixels off).
  // The first touch only wakes it (the whole touch is swallowed, no button fires). Never while driving.
  private View blackout;
  private boolean screenOff, swallowTouch;
  private long lastTouch = SystemClock.uptimeMillis();
  private final Handler handler = new Handler(Looper.getMainLooper());
  private final Runnable screenCheck = new Runnable() {
    @Override public void run() {
      checkScreenOff();
      handler.postDelayed(this, 1000);
    }
  };

  @Override protected void onCreate(Bundle b) {
    super.onCreate(b);
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON | WindowManager.LayoutParams.FLAG_FULLSCREEN);
    // come up over the lock screen after boot, like a car head unit
    setShowWhenLocked(true);
    setTurnScreenOn(true);
    KeyguardManager km = getSystemService(KeyguardManager.class);
    if (km != null) km.requestDismissKeyguard(this, null);

    Geometry geo = new Geometry();
    CameraRenderer cam = new CameraRenderer(geo);
    gl = new GLSurfaceView(this);
    gl.setEGLContextClientVersion(2);
    gl.setRenderer(cam);
    // drawn when a new camera frame is there (20 Hz), not continuously at the display rate: less GPU / compositor work
    gl.setRenderMode(GLSurfaceView.RENDERMODE_WHEN_DIRTY);
    Thread frames = new Thread(() -> {
      while (true) {
        if (camShown && cam.frameWaiting()) gl.requestRender();
        try { Thread.sleep(5); } catch (InterruptedException e) { return; }
      }
    }, "s20ui-frames");
    frames.setDaemon(true);
    frames.start();
    // nothing on this screen moves faster than 20 Hz: let the panel run at 60 Hz instead of 120
    WindowManager.LayoutParams lp = getWindow().getAttributes();
    lp.preferredRefreshRate = 60f;
    getWindow().setAttributes(lp);
    FrameLayout root = new FrameLayout(this);
    root.addView(gl);
    overlay = new OverlayView(this, geo, cam, this::showCamera, this::openSettings);
    root.addView(overlay);
    settings = new SettingsView(this, overlay::latest, () -> hideBars(getWindow().getDecorView()));
    settings.setVisibility(View.GONE);
    root.addView(settings);
    blackout = new View(this);
    blackout.setBackgroundColor(Color.BLACK);
    blackout.setVisibility(View.GONE);
    root.addView(blackout);
    handler.postDelayed(screenCheck, 1000);
    setContentView(root);
    hideBars(root);
    new GpsBridge(this).start();  // phone GNSS -> gps.json -> s20gpsd -> gpsLocationExternal
  }

  @Override public boolean dispatchTouchEvent(MotionEvent e) {
    lastTouch = SystemClock.uptimeMillis();
    if (e.getActionMasked() == MotionEvent.ACTION_DOWN) {
      swallowTouch = screenOff;
      if (screenOff) wake();
    }
    if (swallowTouch) {  // the waking touch, down to up: it must not press what is under the finger
      int a = e.getActionMasked();
      if (a == MotionEvent.ACTION_UP || a == MotionEvent.ACTION_CANCEL) swallowTouch = false;
      return true;
    }
    return super.dispatchTouchEvent(e);
  }

  /** once a second: offroad (fresh screen data, not driving) and untouched for S20ScreenOffMin minutes -> off;
   *  driving, or no screen data (openpilot restarting: it might be driving) -> on at once */
  private void checkScreenOff() {
    org.json.JSONObject u = overlay.latest();
    boolean fresh = u != null && System.currentTimeMillis() / 1000.0 - u.optDouble("t") < 3.0;
    boolean offroad = fresh && !u.optBoolean("onroad", true);
    if (screenOff && !offroad) { wake(); return; }
    org.json.JSONObject st = fresh ? u.optJSONObject("settings") : null, v = st != null ? st.optJSONObject("values") : null;
    int min = v != null ? v.optInt("S20ScreenOffMin", 3) : 3;
    if (!screenOff && offroad && min > 0 && SystemClock.uptimeMillis() - lastTouch > min * 60_000L) sleepScreen();
  }

  private void sleepScreen() {
    screenOff = true;
    overlay.setScreenOff(true);
    blackout.setVisibility(View.VISIBLE);
    setWindowBrightness(WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_OFF);  // the panel's lowest
  }

  private void wake() {
    screenOff = false;
    lastTouch = SystemClock.uptimeMillis();
    blackout.setVisibility(View.GONE);
    overlay.setScreenOff(false);
    setWindowBrightness(WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE);  // back to the phone's own brightness
  }

  private void setWindowBrightness(float b) {
    WindowManager.LayoutParams lp = getWindow().getAttributes();
    lp.screenBrightness = b;
    getWindow().setAttributes(lp);
  }

  /** Camera only while driving or previewing: offroad the GL view stops so the GPU is free. */
  private void showCamera(boolean show) {
    runOnUiThread(() -> {
      if (show == camShown) return;
      camShown = show;
      if (show) gl.requestRender();
      gl.setVisibility(show ? View.VISIBLE : View.INVISIBLE);
    });
  }

  /** the comma 3X style settings (SettingsView); Android settings are in its S20 panel */
  private void openSettings() {
    runOnUiThread(() -> settings.open());
  }

  @Override protected void onResume() {
    super.onResume();
    hideBars(getWindow().getDecorView());
    gl.onResume();
  }

  @Override protected void onPause() {
    super.onPause();
    gl.onPause();
  }

  @Override public void onBackPressed() {  // home screen: back only closes the settings
    if (settings.getVisibility() == View.VISIBLE) { settings.setVisibility(View.GONE); hideBars(getWindow().getDecorView()); }
  }

  /**
   * The phone's own launcher (app list, Android screens), while this app stays the home app: Android's home button or
   * gesture there comes straight back here. Opened from the offroad home screen (swipe right to left) or settings.
   */
  static void openAndroidHome(android.content.Context c) {
    rootCmd("landscape");  // Android's screens in landscape too (autostart.sh landscape_lock, already set at boot)
    try {
      Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME);
      for (android.content.pm.ResolveInfo ri : c.getPackageManager().queryIntentActivities(home, 0)) {
        String pkg = ri.activityInfo.packageName;
        if (pkg.equals(c.getPackageName()) || pkg.equals("com.android.settings")) continue;  // us, the fallback home
        c.startActivity(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
            .setClassName(pkg, ri.activityInfo.name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        android.widget.Toast.makeText(c, "안드로이드 화면: 홈 버튼(또는 아래에서 위로 쓸기)으로 돌아옵니다", android.widget.Toast.LENGTH_SHORT).show();
        return;
      }
      android.widget.Toast.makeText(c, "안드로이드 런처를 찾지 못했습니다", android.widget.Toast.LENGTH_SHORT).show();
    } catch (Exception e) {
      android.widget.Toast.makeText(c, "안드로이드 화면 열기 실패: " + e.getMessage(), android.widget.Toast.LENGTH_SHORT).show();
    }
  }

  /** one word for the root loop of s20/android/autostart.sh (cmdloop) */
  static void rootCmd(String action) {
    try {
      java.io.File dir = new java.io.File("/data/s20pilot/share/rootcmd");
      java.io.File tmp = new java.io.File(dir, System.nanoTime() + ".tmp"), out = new java.io.File(dir, tmp.getName().replace(".tmp", ".cmd"));
      try (java.io.FileOutputStream f = new java.io.FileOutputStream(tmp)) { f.write(action.getBytes(java.nio.charset.StandardCharsets.UTF_8)); }
      tmp.setReadable(true, false); tmp.setWritable(true, false);
      tmp.renameTo(out);
    } catch (Exception ignored) {
    }
  }

  private static void hideBars(View v) {
    v.setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
  }
}
