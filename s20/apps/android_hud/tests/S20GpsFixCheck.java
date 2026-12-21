package ai.comma.remotehud;

public final class S20GpsFixCheck {
    private static int checks;

    private static void check(boolean result, String what) {
        checks++;
        if (!result) throw new AssertionError(what);
    }

    private static void near(double value, double expected, double tolerance, String what) {
        check(Math.abs(value - expected) <= tolerance, what + ": " + value + " vs " + expected);
    }

    public static void main(String[] args) {
        final double m = S20GpsFix.M_PER_DEG;
        // the HUD app's line, read back by the hook: age 300 ms -> measured 300 ms before now
        String line = S20GpsFix.line(37.1234567, 127.7654321, 4.2, 20.1, 45.0, 51.0, 20.0, 0.2, 300, true);
        S20GpsFix f = S20GpsFix.parse(line, 10_000L);
        check(f != null, "parse");
        near(f.lat, 37.1234567, 1e-9, "lat");
        near(f.lon, 127.7654321, 1e-9, "lon");
        check(f.measuredMs == 9_700L && f.receivedMs == 10_000L, "times");
        check(f.ok && f.usable(10_000L), "usable");
        // not ours / not sane
        check(S20GpsFix.parse("HUD1", 0) == null, "other line");
        check(S20GpsFix.parse(line.replace("37.1234567", "NaN"), 0) == null, "NaN");
        check(S20GpsFix.parse(S20GpsFix.line(0, 0, 4, 0, 0, 0, 0, 0, 0, true), 0) == null, "0/0");
        check(S20GpsFix.parse(S20GpsFix.line(95, 0, 4, 0, 0, 0, 0, 0, 0, true), 0) == null, "lat range");
        check(S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 0, 0, 0, 0, 0, -5, true), 0) == null, "negative age");
        // usable: ok, 15 m, 2 s since measured, 1.5 s since the link last spoke
        check(!S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 0, 0, 0, 0, 0, 0, false), 0).usable(0), "not ok");
        check(!S20GpsFix.parse(S20GpsFix.line(37, 127, 16, 0, 0, 0, 0, 0, 0, true), 0).usable(0), "16 m");
        check(S20GpsFix.parse(S20GpsFix.line(37, 127, 15, 0, 0, 0, 0, 0, 0, true), 0).usable(0), "15 m");
        S20GpsFix old = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 0, 0, 0, 0, 0, 500, true), 10_000L);
        check(old.usable(11_400L), "1.9 s since measured");
        check(!old.usable(11_600L), "2.1 s since measured");
        S20GpsFix fresh = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 0, 0, 0, 0, 0, 0, true), 10_000L);
        check(fresh.usable(11_500L) && !fresh.usable(11_501L), "link 1.5 s");

        // carried forward: north at 20 m/s for 1 s = 20 m north
        S20GpsFix north = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 20, 0, 0, 20, 0, 1000, true), 5000L);
        double[] p = north.predict(5000L);
        near((p[0] - 37) * m, 20.0, 0.01, "north 20 m");
        near(p[1], 127, 1e-9, "north lon");
        near(p[3], 20.0, 1e-9, "speed");
        // east (bearing 90) at 15 m/s for 0.5 s: 7.5 m east, scaled by cos(lat)
        S20GpsFix east = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 15, 90, 0, 15, 0, 500, true), 5000L);
        p = east.predict(5000L);
        near((p[1] - 127) * m * Math.cos(Math.toRadians(37)), 7.5, 0.01, "east 7.5 m");
        near((p[0] - 37) * m, 0.0, 0.01, "east lat");
        // left turn (yaw +0.2 rad/s) heading north for 1 s: bearing 360 - 11.46 deg, a little to the west
        S20GpsFix left = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 20, 0, 0, 20, 0.2, 1000, true), 5000L);
        p = left.predict(5000L);
        near(p[2], 360 - Math.toDegrees(0.2), 0.01, "turned bearing");
        double r = 20 / 0.2;  // arc of radius 100 m, 0.2 rad: 19.87 m north, 1.99 m west
        near((p[0] - 37) * m, r * Math.sin(0.2), 0.01, "arc north");
        near((p[1] - 127) * m * Math.cos(Math.toRadians(37)), -r * (1 - Math.cos(0.2)), 0.01, "arc west");
        // the car's speed is used (newer than the GPS speed); stopped or no bearing: not moved
        S20GpsFix slower = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 20, 0, 0, 10, 0, 1000, true), 5000L);
        near((slower.predict(5000L)[0] - 37) * m, 10.0, 0.01, "vEgo");
        S20GpsFix stopped = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 0.3, 0, 0, 0.3, 0, 1000, true), 5000L);
        near((stopped.predict(5000L)[0] - 37) * m, 0.0, 1e-9, "stopped");
        S20GpsFix noBearing = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 0.8, 0, 0, 5, 0, 1000, true), 5000L);
        near((noBearing.predict(5000L)[0] - 37) * m, 0.0, 1e-9, "no bearing below 1 m/s");
        // never more than 2 s ahead
        S20GpsFix late = S20GpsFix.parse(S20GpsFix.line(37, 127, 4, 10, 0, 0, 10, 0, 0, true), 0L);
        near((late.predict(5000L)[0] - 37) * m, 20.0, 0.01, "2 s cap");

        // order: measured never back, nanos always up, afresh after a reset
        S20GpsFix.Order order = new S20GpsFix.Order();
        check(order.measured(1000) == 1000 && order.measured(900) == 1000 && order.measured(1200) == 1200, "measured");
        check(order.nanos(5) == 5 && order.nanos(5) == 6 && order.nanos(3) == 7 && order.nanos(100) == 100, "nanos");
        order.reset();
        check(order.measured(10) == 10 && order.nanos(1) == 1, "reset");
        System.out.println("S20 GPS: " + checks + " checks passed");
    }
}
