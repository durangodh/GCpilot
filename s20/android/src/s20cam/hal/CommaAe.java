package s20cam.hal;

/**
 * Exposure like a comma camera's, from the camera's own results (exposure time x ISO: the scene's light). The native
 * bridge's cam/commaae.h is the same, step for step (tests/test_s20halcam.py runs both on the same results).
 * <ul>
 * <li>shutter priority: the exposure time a comma 3 (AR0231: 2..2133 lines of 18.75 us, DC gain 2.5x with hysteresis,
 *   its target grey) would take in this scene, set through the Qualcomm HAL's exposure time priority (vendor tags
 *   org.codeaurora.qcamera3.iso_exp_priority); the HAL's auto exposure then picks the ISO. Kept between min and max,
 *   in whole periods of the lights' flicker (mains 60 Hz: 120 Hz) where the scene allows, shortened when the HAL is
 *   at its lowest ISO, lengthened when its ISO runs out; changed only by more than 20 %, at most every 10 requests</li>
 * <li>exposure compensation from the scene: night 0..1 (scene light 0.004 .. 0.5 ISO-100 s, our compensation taken
 *   back out, smoothed), -15 steps at full night (darker frames at night, like a comma camera's); or a fixed value</li>
 * </ul>
 * Pure logic, tested on a PC.
 */
public final class CommaAe {
  public static final int FROM_SCENE = Integer.MIN_VALUE;
  private static final double LN2 = Math.log(2.0);

  /** the comma camera model per S20 camera: road (0) and wide (2); another camera has no shutter priority */
  public static final class Sensor {
    final float k;         // scene light (ISO-100 s) -> comma exposure (lines x gain)
    final float minGrey;   // darkest target grey
    final int isoLimit;    // ISO the HAL's auto exposure stops at (0: 3/4 of the sensor's highest)
    Sensor(float k, float minGrey, int isoLimit) { this.k = k; this.minGrey = minGrey; this.isoLimit = isoLimit; }
  }

  public static Sensor sensorFor(String cam) {
    if (cam.equals("0")) return new Sensor(11337.0f, 0x1.99999ap-4f, 0);
    if (cam.equals("2")) return new Sensor(12268.0f, 0x1.99999ap-4f, 1328);
    return null;
  }

  /** camera.conf: shutter_priority, min_exposure_us, max_exposure_us, flicker_hz, ae_compensation */
  public static final class Config {
    public boolean shutter = true;
    public long minNs = 1_000_000L, maxNs = 40_000_000L, flickerNs = 8_333_333L;
    public int compFixed = FROM_SCENE;

    /** each key as strtol reads it (a leading number; null: none) and checked as the HAL bridge always did */
    public static Config from(java.util.Map<String, String> o) {
      Config c = new Config();
      Long v = leading(o.get("shutter_priority"));
      c.shutter = v != null && Long.compareUnsigned(v, 2) < 0 ? v == 1 : true;
      v = leading(o.get("min_exposure_us"));
      c.minNs = (v != null && Long.compareUnsigned(v, 50001) < 0 ? v : 1000) * 1000L;
      v = leading(o.get("max_exposure_us"));
      c.maxNs = (v != null && Long.compareUnsigned(v, 50001) < 0 ? v : 40000) * 1000L;
      v = leading(o.get("flicker_hz"));
      int hz = v != null && Long.compareUnsigned(v, 1001) < 0 ? (int) (long) v : 120;
      c.flickerNs = hz != 0 ? Integer.toUnsignedLong(Integer.divideUnsigned(1_000_000_000, hz)) : 0;
      v = leading(o.get("ae_compensation"));
      c.compFixed = v != null && v >= -24 && v <= 24 ? (int) (long) v : FROM_SCENE;
      return c;
    }

    /** strtol's number: spaces, a sign, digits; null when there are no digits */
    static Long leading(String s) {
      if (s == null) return null;
      java.util.regex.Matcher m = java.util.regex.Pattern.compile("^\\s*([+-]?\\d+)").matcher(s);
      if (!m.find()) return null;
      try { return Long.parseLong(m.group(1)); } catch (NumberFormatException e) { return null; }  // out of range
    }
  }

  private final boolean hasSensor;
  private final Sensor sensor;
  private final Config cfg;
  private int isoMin = 50, isoMax = 3200;
  private long sensorMinNs = 100_000L;
  private float step = 0x1.99999ap-4f;  // 0.1 EV
  private boolean shutterOn;

  private float night = 0f, grey = 0f;
  private boolean dc, longer;
  private int desiredComp, appliedComp;
  private long pending, applied, lastExp;
  private int lastIso;
  private int lastChangeFn, lastLogFn, lastCompFn;

  /** sensor: null for a camera without the model; iso range, shortest exposure (ns) and compensation step (EV) from
   * the camera's characteristics (0: not given, the usual values instead) */
  public CommaAe(Sensor sensor, Config c, int isoMin, int isoMax, long sensorMinNs, float compStep) {
    hasSensor = sensor != null;
    this.sensor = sensor != null ? sensor : new Sensor(0, 0, 0);
    cfg = c;
    if (isoMin > 0 || isoMax > 0) { this.isoMin = isoMin; this.isoMax = isoMax; }
    if (sensorMinNs > 0) this.sensorMinNs = sensorMinNs;
    if (compStep > 0) step = compStep;
    shutterOn = cfg.shutter && cfg.maxNs >= 1 && hasSensor;
  }

  public boolean shutterOn() { return shutterOn; }
  public void noShutter() { shutterOn = false; }  // the HAL has no exposure time priority
  public Config config() { return cfg; }
  public int startCompensation() { return cfg.compFixed == FROM_SCENE ? 0 : cfg.compFixed; }

  private static float log2f(float x) { return (float) (Math.log(x) / LN2); }
  private static float exp2f(float x) { return (float) Math.pow(2.0, x); }
  private static float logf(float x) { return (float) Math.log(x); }
  /** C's round / llround: halves away from zero */
  private static double round(double x) { return x < 0 ? -Math.floor(-x + 0.5) : Math.floor(x + 0.5); }

  /** a result's exposure time (ns) and ISO */
  public void result(long expNs, int iso) {
    if (expNs < 1 || iso < 1) return;
    lastExp = expNs;
    lastIso = iso;
    float scene = (float) expNs * 0x1.12e0bep-30f * (float) iso / 100.0f;  // ISO-100 seconds
    // night from the scene light without our compensation
    float n = (logf(scene * exp2f(step * (float) (-appliedComp))) + 0x1.615f9ep+2f) / 0x1.350318p+2f;
    float n1 = n > 1.0f ? 1.0f : n;
    n = n < 0.0f ? 0.0f : n1;
    night = night < 0.0f ? n : night + (n - night) * 0x1.99999ap-6f;  // 0.025
    desiredComp = cfg.compFixed == FROM_SCENE ? (int) round(night * -15.0f) : cfg.compFixed;
    if (shutterOn) shutterTarget(expNs, iso, scene);
  }

  public static final class Change {
    public boolean shutter, compensation, log;
    public long shutterNs, wasNs;
    public int compensationValue;
  }

  /** before each request (its frame number): what to send with it */
  public Change request(int fn) {
    Change c = new Change();
    if (shutterOn && pending >= 1 && Integer.compareUnsigned(fn - lastChangeFn, longer ? 5 : 10) >= 0) {
      boolean apply = false;
      if (applied < 1) {
        apply = c.log = true;
      } else if ((float) pending * 0x1.333334p+0f < (float) applied || (float) applied * 0x1.333334p+0f < (float) pending) {
        apply = true;  // more than 20 % away
        c.log = Integer.compareUnsigned(fn - lastLogFn, 100) >= 0;
      }
      if (apply) {
        if (c.log) lastLogFn = fn;
        c.wasNs = applied;
        lastChangeFn = fn;
        applied = pending;
        c.shutter = true;
        c.shutterNs = applied;
      }
    }
    c.compensationValue = desiredComp;
    if (desiredComp != appliedComp && (Integer.compareUnsigned(fn - lastCompFn, 10) >= 0 || c.shutter)) {
      appliedComp = desiredComp;
      lastCompFn = fn;
      c.compensation = true;
    }
    c.compensation |= c.shutter;  // sent along with every shutter change
    return c;
  }

  public double night() { return night < 0f ? 0.0 : night; }
  public float grey() { return grey; }
  public int compensation() { return appliedComp; }
  public int desiredCompensation() { return desiredComp; }
  public long shutterNs() { return applied; }
  public long pendingNs() { return pending; }
  public long lastExposureNs() { return lastExp; }
  public int lastIso() { return lastIso; }

  /** the shutter time a comma camera would take for this scene -> pending */
  private void shutterTarget(long expNs, int iso, float scene) {
    float g = log2f(scene * sensor.k + 1.0f) * -0x1.333334p-2f / 0x1.919fb8p+3f + 0x1.99999ap-2f;  // target grey
    float g1 = g > 0x1.99999ap-2f ? 0x1.99999ap-2f : g;
    g = g < sensor.minGrey ? sensor.minGrey : g1;
    if (grey > 0.0f) g = grey + (g - grey) * 0x1.460cbcp-8f;  // 1/201
    grey = g;
    double gain;  // the comma camera's gain: DC gain on in the dark, off again above 0.3
    if (dc) {
      if (g > 0x1.333334p-2f) { dc = false; gain = 0x1.99999ap-1; } else gain = 2.0;
    } else {
      if (g < 0x1.99999ap-3f) { dc = true; gain = 2.0; } else gain = 0x1.99999ap-1;
    }
    double lines = (double) (scene * sensor.k) / gain;
    double t = lines < 2.0 ? 0x1.3a9f38bfea2f7p-15 : (lines > 2133.0 ? 2133.0 : lines) * 0x1.3a9f38bfea2f7p-16;  // s
    long prev = applied;
    boolean atMin = false, more = false;
    float isoLo = (float) isoMin;
    if (prev > 0) {
      boolean held = Long.compareUnsigned(Math.abs(expNs - prev), Long.divideUnsigned(prev, 20)) < 0;  // the HAL took our time
      atMin = isoLo * 0x1.0cccccp+0f >= (float) iso && held;
      if (atMin) {
        double d = (double) prev * 1e-9 * 0x1.666666p-1;  // 0.7
        if (d < t) t = d;
      }
      if (atMin || held) {
        double f;
        if (sensor.isoLimit > 0) {
          more = !((float) Integer.toUnsignedLong(sensor.isoLimit) * 0x1.f0a3d8p-1f > (float) iso);  // 0.97
          f = 2.0;
        } else {
          more = !((float) isoMax * 0.75f > (float) iso);
          f = 4.0;
        }
        if (more) {
          double d = (double) prev * 1e-9 * f;
          if (t < d) t = d;
        }
      }
    }
    long loNs = cfg.minNs > sensorMinNs ? cfg.minNs : sensorMinNs;
    double hi = (double) cfg.maxNs * 1e-9, lo = (double) loNs * 1e-9;
    if (hi < lo) lo = hi;
    t = t < lo ? lo : (hi < t ? hi : t);
    if (cfg.flickerNs >= 1) {
      double p = (double) cfg.flickerNs * 1e-9;
      double nPrev = round((double) prev * 1e-9 / p);
      boolean offGrid = true;
      float margin = 1.5f;
      if (nPrev >= 1.0) {
        offGrid = Math.abs((double) prev * 1e-9 - p * nPrev) >= p * 0.02;
        margin = offGrid ? 1.5f : 0x1.19999ap+0f;  // 1.1
      }
      boolean whole = true;  // whole flicker periods
      if (t < p) {
        // shorter than one period: one period only when the HAL can reach it at a low enough ISO
        whole = !(p > hi) && !((double) expNs * (double) iso * 1e-9 / p < (double) (isoLo * margin));
      }
      if (whole) {
        double n = t / p, r = round(n);
        if (!(atMin || offGrid || more) && Math.abs(n - nPrev) < 0.75) r = nPrev;
        double maxN = Math.floor(hi / p);
        double r1 = maxN < r ? maxN : r;
        t = p * (r < 1.0 ? 1.0 : r1);
      }
    }
    pending = (long) round(t * 1e9);
    longer = pending > prev && more;
  }
}
