package ai.s20.ui;

import android.content.Context;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;

/**
 * Gravity from the phone's own sensors for the mount angle screen, only while it is shown (MountMath does the angles).
 * Android's gravity sensor (accelerometer + gyro, already smoothed) when there is one, else the accelerometer smoothed
 * here; works with openpilot stopped.
 */
final class MountAngle implements SensorEventListener {
  private final SensorManager sm;
  private final Sensor sensor;
  private final boolean raw;  // plain accelerometer: smoothed here
  private boolean on;
  private final double[] g = new double[3];
  private volatile double[] up;  // world up in the camera frame (MountMath), null before the first reading
  private boolean have;

  MountAngle(Context c) {
    sm = c.getSystemService(SensorManager.class);
    Sensor s = sm != null ? sm.getDefaultSensor(Sensor.TYPE_GRAVITY) : null;
    raw = s == null;
    sensor = s != null ? s : sm != null ? sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER) : null;
  }

  boolean available() { return sensor != null; }

  /** on while the screen is shown (the UI thread, every frame: only a change does anything) */
  void enable(boolean want) {
    if (want == on || sensor == null) return;
    on = want;
    if (want) { have = false; up = null; sm.registerListener(this, sensor, SensorManager.SENSOR_DELAY_UI); }
    else sm.unregisterListener(this);
  }

  /** world up in the camera frame, or null (no reading yet, or the phone lies flat) */
  double[] up() { return up; }

  @Override public void onSensorChanged(SensorEvent e) {
    float[] v = e.values;
    if (!have || !raw) { g[0] = v[0]; g[1] = v[1]; g[2] = v[2]; have = true; }
    else for (int i = 0; i < 3; i++) g[i] += 0.1 * (v[i] - g[i]);  // ~0.6 s at SENSOR_DELAY_UI (~16 Hz)
    up = MountMath.upInCamera(g[0], g[1], g[2]);
  }

  @Override public void onAccuracyChanged(Sensor s, int accuracy) {}
}
