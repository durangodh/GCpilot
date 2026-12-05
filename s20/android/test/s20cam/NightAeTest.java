package s20cam;

import s20cam.hal.NightAe;

/** Host test (s20/android/test_java.sh): day stays day, night lowers the exposure step by step and turns the noise
 * reduction off, the auto exposure following the compensation does not swing it back, and dawn undoes it. */
public class NightAeTest {
  static int fails = 0;
  static void check(boolean ok, String what) { if (!ok) { System.out.println("FAIL " + what); fails++; } }

  /** a camera whose auto exposure brings the scene (ISO-100 s) to its target, minus the compensation */
  static void run(NightAe ae, double scene, int results) {
    for (int i = 0; i < results; i++) {
      double light = scene * Math.pow(2, ae.compensationEv());  // what the AE lets in at this compensation
      long exp = Math.min(33_000_000L, (long) (light * 1e9));     // up to a 33 ms frame, the rest is gain
      int iso = (int) Math.round(light * 100 / (exp / 1e9));
      ae.update(exp, Math.max(iso, 50));
    }
  }

  public static void main(String[] a) {
    NightAe day = new NightAe(-12, 12, 1.0 / 6);
    run(day, 0.0005, 400);
    check(day.compensation() == 0 && !day.noiseReductionOff() && day.night() < 0.01, "day: no compensation, noise reduction on");

    NightAe ae = new NightAe(-12, 12, 1.0 / 6);
    check(!ae.update(0, 100), "a result without exposure changes nothing");
    run(ae, 0.4, 600);
    check(ae.night() > 0.99, "night: night " + ae.night());
    check(Math.abs(ae.compensationEv() + 1.0) < 1e-9, "night: -1 EV, got " + ae.compensationEv());
    check(ae.noiseReductionOff(), "night: noise reduction off");

    run(ae, 0.0005, 600);
    check(ae.compensation() == 0 && !ae.noiseReductionOff(), "morning: back to day (" + ae.compensation() + ")");

    // changes at most every MIN_RESULTS results (the AE settling in between)
    NightAe slow = new NightAe(-12, 12, 1.0 / 6);
    int changes = 0;
    for (int i = 0; i < 100; i++) {
      double light = 0.4 * Math.pow(2, slow.compensationEv());
      int before = slow.compensation();
      slow.update(33_000_000L, (int) (light * 100 / 0.033));
      if (slow.compensation() != before) changes++;
    }
    check(changes <= 3, "compensation changed " + changes + " times in 100 results");

    NightAe none = new NightAe(0, 0, 0);
    run(none, 0.4, 600);
    check(none.compensation() == 0 && none.noiseReductionOff(), "no compensation range: noise reduction only");

    System.out.println(fails == 0 ? "OK night exposure" : fails + " FAILED");
    if (fails > 0) System.exit(1);
  }
}
