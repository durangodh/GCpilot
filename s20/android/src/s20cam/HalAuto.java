package s20cam;

import android.hardware.camera2.CameraManager;
import android.os.SystemClock;

import java.util.Map;

import s20cam.hal.HalCam;

/**
 * The road and wide cameras straight from the camera HAL (hal/HalCam.java), like comma's: one road and one wide frame
 * every 50 ms, the two requests sent together, so the HAL makes only the frames the model gets and each pair starts
 * within one sensor frame (33 ms) of each other. No camera service, no frame copies on this side: the chroot maps the
 * buffers (s20/camerad/s20camerad.py, hal mode). Placement in the comma-like frame comes from Plan, as for the
 * camera2 bridge.
 *
 *   halauto [road=0] [wide=2] [roadf=2648] [roadfx=1] [widef=608] [widec=974,599] [isp=1] [out=1928x1208]
 *
 * The same keys can be set in /data/s20pilot/share/camera.conf (key=value lines; /s20share/camera.conf in the chroot),
 * read at each start; the command line wins.
 *
 * The wide frame is made like the comma 3 wide camera really is, not like openpilot's config (567 px, centred) says:
 * the model learned the comma wide camera's frames as they come. Measured against its road camera (a pinhole fits
 * within its central 23 deg), the comma 3 wide camera is 608 px with its optical center at (973.6, 598.7) of the
 * 1928x1208 frame, so its picture is ~7 % larger than 567 px and off the middle by +10 / -5 px; widef / widec put the
 * S20 ultra-wide's picture there.
 * roadfx: the main camera's real focal length over its calibration's (1: the calibration is right; set it from
 * s20/tests/params_stat.sh when the camera's speed or yaw ratio stays off 1.0 after a calibration).
 * Exposure (camera.conf): ae=comma (the default) like a comma camera's, hal/CommaAe.java (shutter_priority,
 * min_exposure_us, max_exposure_us, flicker_hz, ae_compensation, noise_reduction); ae=night the earlier day/night
 * compensation, hal/NightAe.java; edge=0..3 (0: edge enhancement off).
 * isp=0: the camera ISP as the HAL sets it (edge enhancement and exposure untouched).
 */
final class HalAuto {
  private HalAuto() {}
  static final String FOCUS_FILE = "/data/s20pilot/share/focus.txt";

  static HalCam.Geometry geometry(Plan p) {
    HalCam.Geometry g = new HalCam.Geometry();
    g.outW = p.outW; g.outH = p.outH;
    g.cutX = p.cutX; g.cutY = p.cutY; g.cutW = p.cutW; g.cutH = p.cutH;
    g.offX = p.offX; g.offY = p.offY;
    g.focal = p.focal;
    g.cropX = p.crop.left; g.cropY = p.crop.top; g.cropW = p.crop.width(); g.cropH = p.crop.height();
    return g;
  }

  private static String readFocus() {
    try { return new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(FOCUS_FILE))).trim(); }
    catch (Exception e) { return ""; }
  }

  static final String CONF_FILE = "/data/s20pilot/share/camera.conf";

  /** camera.conf's key=value lines under the command line's options */
  static Map<String, String> withConf(Map<String, String> o, String path) {
    Map<String, String> m = new java.util.HashMap<>();
    try {
      for (String line : java.nio.file.Files.readAllLines(java.nio.file.Paths.get(path))) {
        line = line.trim();
        int eq = line.indexOf('=');
        if (line.isEmpty() || line.startsWith("#") || eq <= 0) continue;
        m.put(line.substring(0, eq).trim(), line.substring(eq + 1).trim());
      }
      if (!m.isEmpty()) Log.i("camera.conf: " + m);
    } catch (Exception ignored) {}
    m.putAll(o);
    return m;
  }

  private static float[] pair(String s) {
    String[] p = s.split(",");
    return new float[] {Float.parseFloat(p[0].trim()), Float.parseFloat(p[1].trim())};
  }

  /** the lens position the HAL reports (for checking the two cameras' angle to each other; not used yet) */
  private static void logPose(CameraManager cm, String id) {
    try {
      android.hardware.camera2.CameraCharacteristics c = Cam.chars(cm, id);
      float[] q = c.get(android.hardware.camera2.CameraCharacteristics.LENS_POSE_ROTATION);
      float[] t = c.get(android.hardware.camera2.CameraCharacteristics.LENS_POSE_TRANSLATION);
      Log.i("camera " + id + " lens pose: rotation " + java.util.Arrays.toString(q) + ", translation " + java.util.Arrays.toString(t));
    } catch (Exception e) {
      Log.i("camera " + id + " lens pose: " + e);
    }
  }

  static void run(CameraManager cm, Map<String, String> args) throws Exception {
    Map<String, String> o = withConf(args, CONF_FILE);
    String road = o.getOrDefault("road", "0"), wide = o.getOrDefault("wide", "2");
    String[] out = o.getOrDefault("out", "1928x1208").split("x");
    int ow = Integer.parseInt(out[0]), oh = Integer.parseInt(out[1]);
    float[] wc = pair(o.getOrDefault("widec", "974,599"));
    Plan rp = Plan.make(road, Cam.chars(cm, road), ow, oh, Float.parseFloat(o.getOrDefault("roadf", "2648")),
                        Float.parseFloat(o.getOrDefault("roadfx", "1")), ow / 2f, oh / 2f);
    Plan wp = Plan.make(wide, Cam.chars(cm, wide), ow, oh, Float.parseFloat(o.getOrDefault("widef", "608")), 1f, wc[0], wc[1]);
    Log.i("plan " + rp);
    Log.i("plan " + wp);
    logPose(cm, road);
    logPose(cm, wide);
    boolean isp = !o.getOrDefault("isp", "1").equals("0");
    HalCam r = new HalCam(road, rp.capW, rp.capH, geometry(rp), isp, o);
    HalCam w = new HalCam(wide, wp.capW, wp.capH, geometry(wp), isp, o);
    r.open();
    w.open();
    Log.i("streaming cameras " + road + " (road) and " + wide + " (wide) from the HAL, 20 requests a second each");
    long next = SystemClock.uptimeMillis(), tFocus = 0, tLog = SystemClock.uptimeMillis();
    try {
      while (true) {
        r.submitNext();
        w.submitNext();
        long now = SystemClock.uptimeMillis();
        if (now - tFocus > 1000) { r.setFocus(readFocus()); tFocus = now; }
        if (now - tLog > 10_000) { Log.i(r.stats()); Log.i(w.stats()); r.keepAwake(); w.keepAwake(); tLog = now; }
        next += 50;
        if (next < now - 100) next = now;  // fell behind (a slow call): start the grid again
        if (next > now) SystemClock.sleep(next - now);
      }
    } finally {
      r.close();
      w.close();
    }
  }
}
