package s20cam;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import s20cam.hal.CommaAe;
import s20cam.hal.Metadata;
import s20cam.hal.NightAe;

/**
 * The Java side of tests/test_s20halcam.py: commands on stdin, one a line, answered on stdout with what the Java
 * bridge computes; the native bridge's C++ (s20/android/cam: plan.h, nightae.h, metadata.h, commaae.h) answers the same commands
 * and the test compares the two. Floats and doubles travel as their bits (decimal), blobs as hex.
 *   plan actLeft actTop actW actH fx cx cy outW outH wantFocal fxScale tcx tcy n w1 h1 .. wn hn
 *     -> plan capW capH cropL cropT cropR cropB offX offY cutX cutY cutW cutH focal | plan none
 *   night compMin compMax stepEv n exp1 iso1 .. expn ison   -> night (changed comp nrOff night) per result
 *   meta [b tag v | i tag n v1..vn | l tag v | f tag v]..  -> meta <toBytes> <parse(toBytes).toBytes()>
 *   parse <blob>                                            -> parse <parse(blob).toBytes()>
 *   comma cam isoMin isoMax sensorMinNs step conf [r exp iso | q fn]..  (conf: key=value;.. or -)
 *     -> comma, per r: r pending grey night desiredComp; per q: q shutter shutterNs comp compValue log wasNs
 *   (also s light: one request and its result from a simulated HAL auto exposure for a scene of that light, ISO-100 s
 *    -> s shutter comp exp iso pending grey night desiredComp)
 */
public class NativeCheck {
  static String[] t;
  static int k;

  static long next() { return Long.parseLong(t[k++]); }
  static int nextInt() { return (int) next(); }
  static float nextFloat() { return Float.intBitsToFloat(nextInt()); }

  static String hex(byte[] b) {
    StringBuilder s = new StringBuilder();
    for (byte x : b) s.append(String.format("%02x", x & 0xff));
    return s.toString();
  }

  static byte[] unhex(String s) {
    byte[] b = new byte[s.length() / 2];
    for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(s.substring(2 * i, 2 * i + 2), 16);
    return b;
  }

  static int simFn;

  /** a HAL's auto exposure, roughly: the shutter when one is set (else ISO 400 up to 33 ms), the ISO for the light at
   * this compensation; at the lowest ISO a shorter exposure, at the highest too dark. Plain double arithmetic, the same
   * in the C++ driver. -> {exposure ns, ISO} */
  static double[] simHal(double light, long shutterNs, int comp, int isoMin, int isoMax) {
    double ev = light;  // 0.1 EV a step, multiplied out (the same rounding as C++'s)
    for (int c = comp; c != 0; c += c < 0 ? 1 : -1) ev *= c < 0 ? 0.9330329915368074 : 1.0717734625362931;
    if (ev < 1e-6) ev = 1e-6;
    double expS = shutterNs > 0 ? shutterNs * 1e-9 : Math.min(0.033, Math.max(0.0001, ev * 100.0 / 400.0));
    double iso = ev * 100.0 / expS;
    if (iso < isoMin) { iso = isoMin; expS = Math.max(0.0001, ev * 100.0 / isoMin); }
    if (iso > isoMax) iso = isoMax;
    return new double[] {(double) (long) (expS * 1e9), (double) (int) iso};
  }

  public static void main(String[] a) throws Exception {
    BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
    StringBuilder out = new StringBuilder();
    for (String line; (line = in.readLine()) != null; ) {
      t = line.trim().split("\\s+");
      k = 1;
      switch (t[0]) {
        case "plan": {
          int al = nextInt(), at = nextInt(), aw = nextInt(), ah = nextInt();
          float fx = nextFloat(), cx = nextFloat(), cy = nextFloat();
          int ow = nextInt(), oh = nextInt();
          float want = nextFloat(), scale = nextFloat(), tcx = nextFloat(), tcy = nextFloat();
          int[] sizes = new int[2 * nextInt()];
          for (int i = 0; i < sizes.length; i++) sizes[i] = nextInt();
          int[] p = Plan.solve(al, at, aw, ah, fx, cx, cy, sizes, ow, oh, want, scale, tcx, tcy);
          out.append("plan");
          if (p == null) out.append(" none");
          else for (int x : p) out.append(' ').append(x);
          break;
        }
        case "night": {
          NightAe ae = new NightAe(nextInt(), nextInt(), Double.longBitsToDouble(next()));
          int n = nextInt();
          out.append("night");
          for (int i = 0; i < n; i++) {
            long exp = next();
            int iso = nextInt();
            boolean changed = ae.update(exp, iso);
            out.append(' ').append(changed ? 1 : 0).append(' ').append(ae.compensation()).append(' ')
               .append(ae.noiseReductionOff() ? 1 : 0).append(' ').append(Double.doubleToLongBits(ae.night()));
          }
          break;
        }
        case "meta": {
          Metadata m = new Metadata();
          while (k < t.length) {
            String op = t[k++];
            int tag = nextInt();
            if (op.equals("b")) m.setByte(tag, nextInt());
            else if (op.equals("l")) m.setInt64(tag, next());
            else if (op.equals("f")) m.setFloat(tag, nextFloat());
            else {
              int[] v = new int[nextInt()];
              for (int i = 0; i < v.length; i++) v[i] = nextInt();
              m.setInt32(tag, v);
            }
          }
          byte[] b = m.toBytes();
          out.append("meta ").append(hex(b)).append(' ').append(hex(Metadata.parse(b).toBytes()));
          break;
        }
        case "comma": {
          String cam = t[k++];
          int isoMin = nextInt(), isoMax = nextInt();
          long minNs = next();
          float step = nextFloat();
          java.util.Map<String, String> conf = new java.util.HashMap<>();
          String cs = t[k++];
          if (!cs.equals("-")) for (String kv : cs.split(";")) conf.put(kv.substring(0, kv.indexOf('=')), kv.substring(kv.indexOf('=') + 1));
          simFn = 0;
          CommaAe ae = new CommaAe(CommaAe.sensorFor(cam), CommaAe.Config.from(conf), isoMin, isoMax, minNs, step);
          out.append("comma");
          while (k < t.length) {
            String op = t[k++];
            if (op.equals("s")) {
              double light = Double.parseDouble(t[k++]);
              ae.request(++simFn);
              double[] r = simHal(light, ae.shutterNs(), ae.compensation(), isoMin, isoMax);
              ae.result((long) r[0], (int) r[1]);
              out.append(" s ").append(ae.shutterNs()).append(' ').append(ae.compensation()).append(' ').append((long) r[0]).append(' ')
                 .append((int) r[1]).append(' ').append(ae.pendingNs()).append(' ').append(Float.floatToIntBits(ae.grey())).append(' ')
                 .append(Float.floatToIntBits((float) ae.night())).append(' ').append(ae.desiredCompensation());
            } else if (op.equals("r")) {
              long exp = next();
              ae.result(exp, nextInt());
              out.append(" r ").append(ae.pendingNs()).append(' ').append(Float.floatToIntBits(ae.grey())).append(' ')
                 .append(Float.floatToIntBits((float) ae.night())).append(' ').append(ae.desiredCompensation());
            } else {
              CommaAe.Change c = ae.request(nextInt());
              out.append(" q ").append(c.shutter ? 1 : 0).append(' ').append(c.shutterNs).append(' ').append(c.compensation ? 1 : 0)
                 .append(' ').append(c.compensationValue).append(' ').append(c.log ? 1 : 0).append(' ').append(c.wasNs);
            }
          }
          break;
        }
        case "parse":
          out.append("parse ").append(hex(Metadata.parse(unhex(t[1])).toBytes()));
          break;
        default:
          out.append("? ").append(t[0]);
      }
      out.append('\n');
    }
    System.out.print(out);
  }
}
