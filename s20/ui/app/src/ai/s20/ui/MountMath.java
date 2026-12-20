package ai.s20.ui;

/**
 * The mount angle screen's numbers (no Android classes, so the host check MountMathCheck can run it): where the phone
 * points from gravity, and openpilot's mount limits drawn on the road frame.
 *
 * The phone is in landscape with the back camera looking forward (-Z of the Android sensor frame); the X or Y axis that
 * carries gravity is the picture's up, as s20sensord decides it. Angles use openpilot's calibration signs
 * (settings/device.py): pitch > 0 = pointed down, yaw > 0 = pointed left; roll > 0 = right side down.
 */
final class MountMath {
  // comma's narrow road camera, the one the bridge makes the road frame look like (s20uid: DEVICE_CAMERAS[("pc", "unknown")].narrow_road)
  static final double F = 2648.0, CX = 1928 / 2.0, CY = 1208 / 2.0;
  // calibrationd's PITCH_LIMITS (not mici) and YAW_LIMITS: outside them openpilot will not calibrate
  static final double PITCH_UP_MAX = Math.toDegrees(0.09074112085129739), PITCH_DOWN_MAX = Math.toDegrees(0.17),
      YAW_MAX = Math.toDegrees(0.06912048084718235);
  // the middle of the pitch range: the most room either way
  static final double PITCH_MID = (PITCH_DOWN_MAX - PITCH_UP_MAX) / 2;

  private MountMath() {}

  /**
   * World up in the camera frame (x right, y down, z forward) as a unit vector, from the Android gravity reading (at rest
   * it points up, like the accelerometer); null when it is no gravity reading.
   */
  static double[] upInCamera(double gx, double gy, double gz) {
    double n = Math.sqrt(gx * gx + gy * gy + gz * gz);
    if (!(n > 4 && n < 16)) return null;
    double[] up = Math.abs(gx) >= Math.abs(gy) ? new double[]{Math.signum(gx), 0, 0} : new double[]{0, Math.signum(gy), 0};
    if (up[0] == 0 && up[1] == 0) return null;  // gravity along Z: the phone lies flat, not mounted
    double[] fwd = {0, 0, -1};
    double[] right = cross(fwd, up);
    double[] g = {gx / n, gy / n, gz / n};
    return new double[]{dot(g, right), -dot(g, up), dot(g, fwd)};
  }

  /** degrees, > 0 = pointed down (as openpilot's calibration) */
  static double pitch(double[] u) { return -Math.toDegrees(Math.asin(Math.max(-1, Math.min(1, u[2])))); }

  /** degrees, > 0 = the right side (seen from the driver's seat) lower */
  static double roll(double[] u) { return Math.toDegrees(Math.atan2(-u[0], -u[1])); }

  static boolean pitchOk(double pitch) { return pitch > -PITCH_UP_MAX && pitch < PITCH_DOWN_MAX; }

  static boolean yawOk(double yaw) { return Math.abs(yaw) < YAW_MAX; }

  /** the horizon's y in the road frame at frame x (the world's level directions seen from this camera) */
  static double horizonY(double[] u, double x) {
    double X = (x - CX) / F;
    return CY - F * (u[2] + u[0] * X) / u[1];
  }

  /** where the horizon is when the phone points this many degrees down (no roll) */
  static double horizonYAtPitch(double pitch) { return CY - F * Math.tan(Math.toRadians(pitch)); }

  /** where the car's straight-ahead direction is when the phone points this many degrees left */
  static double aheadXAtYaw(double yaw) { return CX + F * Math.tan(Math.toRadians(yaw)); }

  private static double[] cross(double[] a, double[] b) {
    return new double[]{a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]};
  }

  private static double dot(double[] a, double[] b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
}
