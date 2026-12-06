package s20cam;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import s20cam.hal.Metadata;
import s20cam.hal.NightAe;

/**
 * The Java side of tests/test_s20halcam.py: commands on stdin, one a line, answered on stdout with what the Java
 * bridge computes; the native bridge's C++ (s20/android/cam: plan.h, nightae.h, metadata.h) answers the same commands
 * and the test compares the two. Floats and doubles travel as their bits (decimal), blobs as hex.
 *   plan actLeft actTop actW actH fx cx cy outW outH wantFocal fxScale tcx tcy n w1 h1 .. wn hn
 *     -> plan capW capH cropL cropT cropR cropB offX offY cutX cutY cutW cutH focal | plan none
 *   night compMin compMax stepEv n exp1 iso1 .. expn ison   -> night (changed comp nrOff night) per result
 *   meta [b tag v | i tag n v1..vn | l tag v | f tag v]..  -> meta <toBytes> <parse(toBytes).toBytes()>
 *   parse <blob>                                            -> parse <parse(blob).toBytes()>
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
