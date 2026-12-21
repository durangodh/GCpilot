package ai.comma.remotehud;

import android.app.AndroidAppHelper;
import android.app.Application;
import android.content.Context;
import android.location.Location;
import android.location.LocationManager;
import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.SystemClock;
import android.util.Log;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;

import de.robv.android.xposed.IXposedHookLoadPackage;
import de.robv.android.xposed.XC_MethodHook;
import de.robv.android.xposed.XposedHelpers;
import de.robv.android.xposed.callbacks.XC_LoadPackage.LoadPackageParam;

/**
 * LSPosed hook in nMirror (com.legendn.nmirror): the S20's GPS in place of the car's for the navigation app.
 *
 * The nMirrorOS ROM takes the car's GPS through LocationManager.sendExtraCommand("gps",
 * "com.legendn.nmirror.CAR_GPS", bundle) and gives it to every app as a real (not mock) "gps" fix while it keeps the
 * phone's own GPS out. Only nMirror's own UID may call it, so this runs inside nMirror's process:
 *  - the HUD app sends each S20 fix to 127.0.0.1:7217 (S20GpsFix.line);
 *  - while the S20 fix is usable (ok, at most 15 m, at most 2 s old, the link alive) this reports it 5 times a
 *    second, carried forward to now (S20GpsFix.predict), with extras source "s20", and answers nMirror's own car
 *    reports "accepted" without passing them on;
 *  - otherwise nMirror's car fixes go through as before, so the car's GPS is the fallback (tunnels, S20 off).
 * One token for both (the ROM takes one at a time), and every report after the last one (S20GpsFix.Order).
 */
public final class NmirrorGpsHook implements IXposedHookLoadPackage {
    static final String PACKAGE = "com.legendn.nmirror";
    static final String COMMAND = "com.legendn.nmirror.CAR_GPS";
    private static final String TAG = "S20GpsHook";
    private static final long TICK_MS = 200L;
    private static final long ROM_HOLD_MS = 2000L;  // the ROM keeps the vehicle input this long after a report

    private static volatile S20GpsFix fix;
    private static volatile IBinder token;
    private static volatile Thread ticker;
    private static volatile boolean s20Active;
    private static volatile long lastReportMs = -1L;
    private static final S20GpsFix.Order order = new S20GpsFix.Order();
    private static boolean loaded;

    @Override
    public void handleLoadPackage(LoadPackageParam lpparam) {
        if (!PACKAGE.equals(lpparam.packageName) || loaded) return;
        if (lpparam.processName != null && !PACKAGE.equals(lpparam.processName)) return;
        loaded = true;
        XposedHelpers.findAndHookMethod(LocationManager.class, "sendExtraCommand",
                String.class, String.class, Bundle.class, new XC_MethodHook() {
                    @Override
                    protected void beforeHookedMethod(MethodHookParam param) {
                        try {
                            onNmirrorCommand(param);
                        } catch (Throwable t) {
                            Log.w(TAG, "car GPS hook", t);
                        }
                    }
                });
        startReceiver();
        startTicker();
        Log.i(TAG, "loaded in " + lpparam.processName);
    }

    /** nMirror's own car GPS calls (the ticker's go through untouched). */
    private static void onNmirrorCommand(XC_MethodHook.MethodHookParam param) {
        if (!COMMAND.equals(param.args[1]) || !(param.args[2] instanceof Bundle)) return;
        if (Thread.currentThread() == ticker) return;
        Bundle bundle = (Bundle) param.args[2];
        String operation = bundle.getString("operation");
        long now = SystemClock.elapsedRealtime();
        S20GpsFix current = fix;
        // only while the ROM is taking the S20's reports: if it refuses them, the car's still go in
        boolean s20 = s20Active && current != null && current.usable(now);
        if ("report".equals(operation)) {
            if (s20) {  // the S20's fix is going in: the car's is left out
                bundle.putBoolean("accepted", true);
                param.setResult(true);
                return;
            }
            IBinder carToken = bundle.getBinder("token");
            synchronized (NmirrorGpsHook.class) {
                if (token == null) token = carToken;
                bundle.putBinder("token", token);
                if (now - lastReportMs > ROM_HOLD_MS) order.reset();
                lastReportMs = now;
            }
            bundle.putLong("measured_at_ms", order.measured(bundle.getLong("measured_at_ms")));
            Location location = bundle.getParcelable("location");
            if (location != null) {
                Location copy = new Location(location);
                copy.setElapsedRealtimeNanos(order.nanos(location.getElapsedRealtimeNanos()));
                bundle.putParcelable("location", copy);
            }
        } else if ("stop".equals(operation)) {
            if (s20) {
                param.setResult(true);
                return;
            }
            synchronized (NmirrorGpsHook.class) {
                if (token != null) bundle.putBinder("token", token);
            }
        }
    }

    private static void startReceiver() {
        Thread receiver = new Thread(() -> {
            byte[] buffer = new byte[512];
            while (true) {
                try (DatagramSocket socket = new DatagramSocket(null)) {
                    socket.setReuseAddress(true);
                    socket.bind(new InetSocketAddress(InetAddress.getLoopbackAddress(), S20GpsFix.PORT));
                    while (true) {
                        DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
                        socket.receive(packet);
                        S20GpsFix parsed = S20GpsFix.parse(new String(packet.getData(), packet.getOffset(),
                                packet.getLength(), StandardCharsets.US_ASCII), SystemClock.elapsedRealtime());
                        if (parsed != null) fix = parsed;
                    }
                } catch (Throwable t) {
                    Log.w(TAG, "receiver", t);
                    SystemClock.sleep(2000L);
                }
            }
        }, "S20GpsReceiver");
        receiver.setDaemon(true);
        receiver.start();
    }

    private static void startTicker() {
        Thread thread = new Thread(() -> {
            while (true) {
                SystemClock.sleep(TICK_MS);
                try {
                    tick();
                } catch (Throwable t) {
                    Log.w(TAG, "report", t);
                }
            }
        }, "S20GpsTicker");
        thread.setDaemon(true);
        ticker = thread;
        thread.start();
    }

    private static void tick() {
        Application app = AndroidAppHelper.currentApplication();
        if (app == null) return;
        LocationManager manager = (LocationManager) app.getSystemService(Context.LOCATION_SERVICE);
        if (manager == null) return;
        long now = SystemClock.elapsedRealtime();
        S20GpsFix current = fix;
        if (current == null || !current.usable(now)) {
            if (s20Active) {  // give the car's GPS (or the phone's) back at once
                s20Active = false;
                Bundle stop = new Bundle();
                stop.putString("operation", "stop");
                synchronized (NmirrorGpsHook.class) {
                    if (token != null) stop.putBinder("token", token);
                }
                manager.sendExtraCommand("gps", COMMAND, stop);
                order.reset();
            }
            return;
        }
        double[] p = current.predict(now);
        Location location = new Location(LocationManager.GPS_PROVIDER);
        location.setLatitude(p[0]);
        location.setLongitude(p[1]);
        location.setAccuracy(current.acc);
        location.setSpeed((float) p[3]);
        if (current.gpsSpeed >= 1f) location.setBearing((float) p[2]);
        if (current.alt != 0.0) location.setAltitude(current.alt);
        location.setTime(System.currentTimeMillis());
        Bundle extras = new Bundle();
        extras.putString("source", "s20");
        extras.putBoolean("predicted", now - current.measuredMs > 150L);
        location.setExtras(extras);
        Bundle report = new Bundle();
        synchronized (NmirrorGpsHook.class) {
            if (token == null) token = new Binder();
            report.putBinder("token", token);
            if (now - lastReportMs > ROM_HOLD_MS) order.reset();
            lastReportMs = now;
        }
        location.setElapsedRealtimeNanos(order.nanos(SystemClock.elapsedRealtimeNanos()));
        report.putString("operation", "report");
        report.putParcelable("location", location);
        report.putLong("measured_at_ms", order.measured(current.measuredMs));
        manager.sendExtraCommand("gps", COMMAND, report);
        s20Active = report.getBoolean("accepted", false);
    }
}
