package s20cam.hal;

/**
 * Day and night for a road camera, from its own exposure results: how much light the scene gives (exposure time x
 * sensitivity, with our exposure compensation taken back out), smoothed, as night 0 (day) .. 1 (night).
 *
 * At night the S20's auto exposure brightens the road to a daylight level with 33 ms frames and high gain: streaks
 * and noise on the lane lines, and a picture far brighter than a comma 3 gives in the same street (the model learned
 * dark nights). So at night the exposure goes down by NIGHT_EV (shorter frames, less blur), and the ISP noise
 * reduction is turned off (it smears the faint lane lines it should keep; the comma frames are noisy at night too).
 * Pure logic, tested on a PC (test/s20cam/NightAeTest.java).
 */
public final class NightAe {
  // scene light in ISO-100 seconds (exposure s * ISO / 100 at no compensation): full day ~0.0005, dusk 0.02, a lit
  // street at night ~0.3
  static final double DUSK = 0.02, DARK = 0.15;
  static final double NIGHT_EV = -1.0;     // exposure compensation at full night
  static final double SMOOTH = 0.05;       // per result (20 a second: ~1 s)
  static final int MIN_RESULTS = 40;       // results between two compensation changes (~2 s: the AE settles)

  private final int compMin, compMax;
  private final double stepEv;
  private double night = -1;  // -1: no result yet
  private int comp, sinceChange = MIN_RESULTS;
  private boolean nrOff;

  /** compensation range and step (android.control.aeCompensationRange / Step); stepEv 0: no compensation */
  public NightAe(int compMin, int compMax, double stepEv) {
    this.compMin = compMin; this.compMax = compMax; this.stepEv = stepEv;
  }

  /** a result's exposure time (ns) and sensitivity (ISO); true when the settings (compensation or noise reduction)
   * should change */
  public boolean update(long exposureNs, int iso) {
    if (exposureNs <= 0 || iso <= 0) return false;
    double scene = exposureNs / 1e9 * iso / 100.0 * Math.pow(2, -comp * stepEv);
    double n = (Math.log(scene) - Math.log(DUSK)) / (Math.log(DARK) - Math.log(DUSK));
    n = Math.max(0, Math.min(1, n));
    night = night < 0 ? n : night + (n - night) * SMOOTH;
    sinceChange++;
    boolean changed = false;
    if (stepEv > 0 && sinceChange >= MIN_RESULTS) {
      int want = (int) Math.round(NIGHT_EV * night / stepEv);
      want = Math.max(compMin, Math.min(compMax, want));
      if (want != comp) { comp = want; sinceChange = 0; changed = true; }
    }
    boolean off = nrOff ? night > 0.4 : night > 0.6;
    if (off != nrOff) { nrOff = off; changed = true; }
    return changed;
  }

  public double night() { return Math.max(0, night); }
  public int compensation() { return comp; }
  public double compensationEv() { return comp * stepEv; }
  public boolean noiseReductionOff() { return nrOff; }
}
