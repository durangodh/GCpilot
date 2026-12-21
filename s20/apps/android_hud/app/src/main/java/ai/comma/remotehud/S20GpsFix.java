package ai.comma.remotehud;

import java.util.Locale;

/**
 * The S20's own GPS fix (remote_hud.py s20Gps), as the HUD app hands it to the nMirror hook on this phone, and
 * the rules for giving it to the ROM's vehicle GPS input in place of the car's fix. Plain Java (no Android) so
 * NmirrorGpsHook's choices can be checked off the phone (tests/S20GpsFixCheck.java).
 *
 * Times are this phone's SystemClock.elapsedRealtime() in ms: measuredMs = when the S20 measured the fix,
 * receivedMs = when the HUD app got the packet.
 */
final class S20GpsFix {
    static final int PORT = 7217;            // 127.0.0.1: HUD app -> hook in nMirror's process
    static final long MAX_AGE_MS = 2000L;    // older than this: give the car's fix instead
    static final long LINK_TIMEOUT_MS = 1500L;  // no packet from the S20 for this long: link lost
    static final float MAX_ACCURACY_M = 15f;
    static final double M_PER_DEG = 111195.08;  // the ROM's own constant (m per degree of latitude)

    final double lat, lon;
    final float acc, gpsSpeed, bearing, vEgo, yawRate;
    final double alt;
    final boolean ok;
    final long measuredMs, receivedMs;

    S20GpsFix(double lat, double lon, float acc, float gpsSpeed, float bearing, double alt, float vEgo,
              float yawRate, boolean ok, long measuredMs, long receivedMs) {
        this.lat = lat; this.lon = lon; this.acc = acc; this.gpsSpeed = gpsSpeed; this.bearing = bearing;
        this.alt = alt; this.vEgo = vEgo; this.yawRate = yawRate; this.ok = ok;
        this.measuredMs = measuredMs; this.receivedMs = receivedMs;
    }

    /** The line the HUD app sends: ageMs is the fix's age now (the S20's age plus the time since the packet came). */
    static String line(double lat, double lon, double acc, double speed, double bearing, double alt, double vEgo,
                       double yawRate, long ageMs, boolean ok) {
        return String.format(Locale.US, "S20GPS1,%.7f,%.7f,%.1f,%.2f,%.1f,%.1f,%.2f,%.4f,%d,%d",
                lat, lon, acc, speed, bearing, alt, vEgo, yawRate, ageMs, ok ? 1 : 0);
    }

    /** null when the line is not ours or not sane. */
    static S20GpsFix parse(String line, long nowMs) {
        if (line == null) return null;
        String[] p = line.trim().split(",");
        if (p.length != 11 || !"S20GPS1".equals(p[0])) return null;
        try {
            double lat = Double.parseDouble(p[1]), lon = Double.parseDouble(p[2]);
            float acc = Float.parseFloat(p[3]), speed = Float.parseFloat(p[4]), bearing = Float.parseFloat(p[5]);
            double alt = Double.parseDouble(p[6]);
            float vEgo = Float.parseFloat(p[7]), yawRate = Float.parseFloat(p[8]);
            long age = Long.parseLong(p[9]);
            boolean ok = "1".equals(p[10]);
            if (!finite(lat) || !finite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180 || (lat == 0 && lon == 0))
                return null;
            if (!finite(acc) || !finite(speed) || !finite(bearing) || !finite(alt) || !finite(vEgo)
                    || !finite(yawRate) || age < 0 || age > 60000L) return null;
            return new S20GpsFix(lat, lon, acc, speed, bearing, alt, vEgo, yawRate, ok, nowMs - age, nowMs);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    /** Good enough to stand in for the car's fix now. */
    boolean usable(long nowMs) {
        return ok && acc > 0f && acc <= MAX_ACCURACY_M && nowMs >= measuredMs && nowMs - measuredMs <= MAX_AGE_MS
                && nowMs - receivedMs <= LINK_TIMEOUT_MS;
    }

    /**
     * Where the car is now: carried forward from the fix by the car's speed (vEgo, the GPS speed when the car's is
     * 0) along the GPS bearing turned by the yaw rate (left positive). Not moved below 0.5 m/s, or without a bearing
     * (GPS speed under 1 m/s). Returns {lat, lon, bearing deg, speed m/s}.
     */
    double[] predict(long nowMs) {
        double speed = vEgo > 0f ? vEgo : gpsSpeed;
        double dt = Math.max(0.0, Math.min(MAX_AGE_MS, nowMs - measuredMs)) / 1000.0;
        double heading = Math.toRadians(bearing);
        double north = 0.0, east = 0.0;
        if (speed >= 0.5 && gpsSpeed >= 1.0f) {
            double left = dt;
            while (left > 1e-9) {
                double step = Math.min(0.05, left);
                double mid = heading - yawRate * step / 2;  // bearing is clockwise, the yaw rate counter-clockwise
                north += speed * Math.cos(mid) * step;
                east += speed * Math.sin(mid) * step;
                heading -= yawRate * step;
                left -= step;
            }
        }
        double outLat = lat + north / M_PER_DEG;
        double outLon = lon + east / (M_PER_DEG * Math.max(0.01, Math.cos(Math.toRadians(lat))));
        double outBearing = Math.toDegrees(heading) % 360.0;
        if (outBearing < 0) outBearing += 360.0;
        return new double[]{outLat, outLon, outBearing, Math.max(0.0, speed)};
    }

    /**
     * The ROM takes vehicle reports only with measured_at_ms never going back and elapsedRealtimeNanos always
     * going up (LocationProviderManager.reportCarGps); the car's and the S20's reports go through one token, so
     * every report is made to follow the last one.
     */
    static final class Order {
        private long lastMeasuredMs = Long.MIN_VALUE, lastNanos = Long.MIN_VALUE;

        synchronized long measured(long measuredMs) {
            lastMeasuredMs = Math.max(measuredMs, lastMeasuredMs);
            return lastMeasuredMs;
        }

        synchronized long nanos(long nowNanos) {
            lastNanos = nowNanos > lastNanos ? nowNanos : lastNanos + 1;
            return lastNanos;
        }

        /** After the ROM dropped the vehicle input (stop, timeout): the next report starts afresh. */
        synchronized void reset() {
            lastMeasuredMs = lastNanos = Long.MIN_VALUE;
        }
    }

    private static boolean finite(double v) {
        return !Double.isNaN(v) && !Double.isInfinite(v);
    }
}
