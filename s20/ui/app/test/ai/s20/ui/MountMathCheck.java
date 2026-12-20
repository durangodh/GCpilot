package ai.s20.ui;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Locale;

/**
 * Host check for MountMath (test_mount_math.py): one command per stdin line, one answer line each.
 *   g gx gy gz   ->  pitch roll horizonY(0) horizonY(964) horizonY(1928)   (or "none")
 *   hp pitch     ->  horizonYAtPitch
 *   ay yaw       ->  aheadXAtYaw
 *   const        ->  F CX CY PITCH_UP_MAX PITCH_DOWN_MAX YAW_MAX
 */
public final class MountMathCheck {
  public static void main(String[] a) throws Exception {
    BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
    for (String line; (line = in.readLine()) != null; ) {
      String[] t = line.trim().split("\\s+");
      switch (t[0]) {
        case "g": {
          double[] u = MountMath.upInCamera(Double.parseDouble(t[1]), Double.parseDouble(t[2]), Double.parseDouble(t[3]));
          System.out.println(u == null ? "none" : String.format(Locale.US, "%.9f %.9f %.6f %.6f %.6f", MountMath.pitch(u),
              MountMath.roll(u), MountMath.horizonY(u, 0), MountMath.horizonY(u, 964), MountMath.horizonY(u, 1928)));
          break;
        }
        case "hp": System.out.println(String.format(Locale.US, "%.6f", MountMath.horizonYAtPitch(Double.parseDouble(t[1])))); break;
        case "ay": System.out.println(String.format(Locale.US, "%.6f", MountMath.aheadXAtYaw(Double.parseDouble(t[1])))); break;
        case "const":
          System.out.println(String.format(Locale.US, "%.6f %.6f %.6f %.9f %.9f %.9f", MountMath.F, MountMath.CX, MountMath.CY,
              MountMath.PITCH_UP_MAX, MountMath.PITCH_DOWN_MAX, MountMath.YAW_MAX));
          break;
        default: System.out.println("?");
      }
    }
  }
}
