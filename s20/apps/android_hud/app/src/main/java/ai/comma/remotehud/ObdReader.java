package ai.comma.remotehud;

import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothSocket;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.SystemClock;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * HUD 의 OBD 박스(GPS 표시와 정보 박스 사이)용 ELM327 읽기: 페어링된 블루투스(클래식 SPP) 동글에 표준 mode 01 값을
 * 묻는다. 차에 쓰는 명령은 설정 화면에서 사람이 고른 고장코드 지우기(04) 하나뿐이고, 차가 서 있을 때만 보낸다.
 * HUD 가 그리는 동안만 연결하고, 30 초 안 그리면 끊는다.
 */
final class ObdReader {

    static final int STATE_OFF = 0;
    static final int STATE_NO_PERMISSION = 1;
    static final int STATE_NO_DEVICE = 2;
    static final int STATE_CONNECTING = 3;
    static final int STATE_NO_ECU = 4;
    static final int STATE_CONNECTED = 5;

    /** 그릴 값 한 벌. 값이 없으면 NaN. */
    static final class Snapshot {
        int state = STATE_OFF;
        String device = "";
        float coolantC = Float.NaN;
        float intakeC = Float.NaN;
        float loadPct = Float.NaN;
        float timingDeg = Float.NaN;
        /** 달릴 때 km/L, 5 km/h 밑에서는 L/h (fuelPerHour). */
        float economy = Float.NaN;
        boolean fuelPerHour;
        float throttlePct = Float.NaN;
        float mapKpa = Float.NaN;
        /** 이번 주행(10 분 넘게 끊기면 새로 시작)의 평균 km/L 와 쓴 연료 L. */
        float tripEconomy = Float.NaN;
        float tripFuelL = Float.NaN;
        long updatedElapsed;
        /** 차가 답한 지원 PID 01-20 (설정 화면 표시용). */
        long supported;
    }

    /** 고장코드 읽기·지우기 결과(설정 화면). 목록은 못 읽었으면 null. */
    static final class DtcResult {
        final int seq;
        final String message;
        final List<String> stored;
        final List<String> pending;

        DtcResult(int seq, String message, List<String> stored, List<String> pending) {
            this.seq = seq;
            this.message = message;
            this.stored = stored;
            this.pending = pending;
        }
    }

    private static final UUID SPP = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
    /** 흔한 ELM327 동글 이름. 설정에서 고른 기기가 있으면 그걸 먼저 쓴다. */
    private static final Pattern OBD_NAME = Pattern.compile(
            "(?i).*(obd|elm|v-?link|vgate|icar|konnwei|viecar|veepeak|kiwi|vlinker|carista).*");
    private static final long IDLE_DISCONNECT_MS = 30_000L;
    private static final long SLOW_PERIOD_MS = 2_000L;

    private final Context context;
    private volatile Snapshot snapshot = new Snapshot();
    private volatile long wantedElapsed;
    private volatile boolean shutdown;
    private volatile Thread worker;

    private BluetoothSocket socket;
    private InputStream in;
    private OutputStream out;
    private long supported;
    private float economyEma = Float.NaN;
    private float tripFuelL;
    private boolean canProtocol;
    private int dtcSeq;
    private volatile int dtcRequest;
    private volatile int dtcRequestSeq;
    private volatile DtcResult dtcResult;
    private float tripKm;
    private long tripLastElapsed;
    /** OBD 속도(0D)가 없을 때 쓰는 HUD 의 속도(km/h), 모르면 NaN. */
    private volatile float hudSpeedKmh = Float.NaN;

    ObdReader(Context context) {
        this.context = context.getApplicationContext() != null ? context.getApplicationContext() : context;
    }

    /** 고장코드 읽기(clear false) 또는 지우기 요청. 연결돼 있을 때 다음 읽기 사이에 처리한다. 요청 번호를 준다. */
    synchronized int requestDtc(boolean clear) {
        dtcSeq++;
        dtcRequestSeq = dtcSeq;
        dtcRequest = clear ? 2 : 1;
        return dtcSeq;
    }

    DtcResult dtcResult() {
        return dtcResult;
    }

    void setHudSpeed(float kmh) {
        hudSpeedKmh = kmh;
    }

    Snapshot snapshot() {
        return snapshot;
    }

    /** HUD 가 OBD 박스를 그리는 동안 매 프레임 부른다. 처음 부르면 읽기 스레드를 띄운다. */
    void want() {
        wantedElapsed = SystemClock.elapsedRealtime();
        if (worker == null) startWorker();
    }

    private synchronized void startWorker() {
        if (worker == null && !shutdown) {
            worker = new Thread(this::run, "hud-obd");
            worker.setDaemon(true);
            worker.start();
        }
    }

    synchronized void shutdown() {
        shutdown = true;
        if (worker != null) worker.interrupt();
        closeSocket();
    }

    private boolean wanted() {
        return !shutdown && SystemClock.elapsedRealtime() - wantedElapsed < IDLE_DISCONNECT_MS;
    }

    private void run() {
        while (!shutdown) {
            try {
                if (!wanted()) {
                    closeSocket();
                    publishState(STATE_OFF, "");
                    Thread.sleep(1000L);
                    continue;
                }
                if (socket == null && !connect()) {
                    Thread.sleep(5000L);
                    continue;
                }
                if (!initEcu()) {
                    Thread.sleep(3000L);
                    continue;
                }
                poll();
            } catch (InterruptedException e) {
                break;
            } catch (Exception e) {
                closeSocket();
                publishState(STATE_CONNECTING, snapshot.device);
                try {
                    Thread.sleep(3000L);
                } catch (InterruptedException ie) {
                    break;
                }
            }
        }
        closeSocket();
    }

    private boolean hasPermission() {
        return Build.VERSION.SDK_INT < 31
                || context.checkSelfPermission("android.permission.BLUETOOTH_CONNECT")
                == PackageManager.PERMISSION_GRANTED;
    }

    /** 고른 기기, 없으면 이름이 OBD 동글 같은 페어링 기기. */
    static BluetoothDevice findDevice(Context context) {
        BluetoothManager manager = (BluetoothManager) context.getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = manager != null ? manager.getAdapter() : null;
        if (adapter == null || !adapter.isEnabled()) return null;
        Set<BluetoothDevice> bonded;
        try {
            bonded = adapter.getBondedDevices();
        } catch (SecurityException e) {
            return null;
        }
        if (bonded == null) return null;
        String chosen = AppPrefs.getObdAddress(context);
        for (BluetoothDevice device : bonded) {
            if (!chosen.isEmpty() && chosen.equalsIgnoreCase(device.getAddress())) return device;
        }
        for (BluetoothDevice device : bonded) {
            String name = device.getName();
            if (name != null && OBD_NAME.matcher(name).matches()) return device;
        }
        return null;
    }

    private boolean connect() {
        if (!hasPermission()) {
            publishState(STATE_NO_PERMISSION, "");
            return false;
        }
        BluetoothDevice device = findDevice(context);
        if (device == null) {
            publishState(STATE_NO_DEVICE, "");
            return false;
        }
        String name = device.getName() != null ? device.getName() : device.getAddress();
        publishState(STATE_CONNECTING, name);
        BluetoothManager manager = (BluetoothManager) context.getSystemService(Context.BLUETOOTH_SERVICE);
        try {
            if (manager != null && manager.getAdapter() != null) manager.getAdapter().cancelDiscovery();
        } catch (SecurityException ignored) {
        }
        // 동글마다 받는 방식이 달라 보안 연결 -> 비보안 연결 -> 채널 1 순서로 해 본다.
        for (int attempt = 0; attempt < 3 && wanted(); attempt++) {
            BluetoothSocket s = null;
            try {
                if (attempt == 0) {
                    s = device.createRfcommSocketToServiceRecord(SPP);
                } else if (attempt == 1) {
                    s = device.createInsecureRfcommSocketToServiceRecord(SPP);
                } else {
                    s = (BluetoothSocket) device.getClass().getMethod("createRfcommSocket", int.class)
                            .invoke(device, 1);
                }
                s.connect();
                socket = s;
                in = s.getInputStream();
                out = s.getOutputStream();
                supported = 0L;
                return true;
            } catch (Exception e) {
                if (s != null) {
                    try {
                        s.close();
                    } catch (IOException ignored) {
                    }
                }
            }
        }
        publishState(STATE_CONNECTING, name);
        return false;
    }

    /** ELM327 초기화 후 0100 으로 차(ECU)가 답하는지 본다. 지원 PID(01-20) 를 기억한다. */
    private boolean initEcu() throws IOException, InterruptedException {
        if (supported != 0L) return true;
        command("ATZ", 3000L);
        command("ATE0", 1000L);
        command("ATL0", 1000L);
        command("ATS0", 1000L);
        command("ATH0", 1000L);
        command("ATAT1", 1000L);
        command("ATSP0", 1000L);
        long all = ObdPid.supportedMask(command("0100", 10000L));
        if (all == 0L) {
            publishState(STATE_NO_ECU, snapshot.device);
            return false;
        }
        supported = all;
        // 엔진·변속기 ECU 가 같이 답하면 값이 섞일 수 있어, CAN 11 bit 이면 엔진 ECU(7E0)에만 묻는다.
        String protocol = command("ATDPN", 1000L);
        canProtocol = ObdPid.can(protocol);
        if (ObdPid.can11bit(protocol)) {
            command("ATSH7E0", 1000L);
            long engine = ObdPid.supportedMask(command("0100", 3000L));
            if (engine != 0L) {
                supported = engine;
            } else {
                command("ATSH7DF", 1000L);
            }
        }
        return true;
    }

    private boolean supports(int pid) {
        return ObdPid.supports(supported, pid);
    }

    private void poll() throws IOException, InterruptedException {
        long lastSlow = 0L;
        int misses = 0;
        boolean lastFuelPerHour = false;
        while (wanted()) {
            if (dtcRequest != 0) handleDtc();
            Snapshot prev = snapshot;
            Snapshot next = new Snapshot();
            next.device = prev.device;
            next.supported = supported;
            next.coolantC = prev.coolantC;
            next.intakeC = prev.intakeC;
            boolean any = false;
            long now = SystemClock.elapsedRealtime();
            if (now - lastSlow >= SLOW_PERIOD_MS) {
                // 온도는 천천히 바뀌어서 2 초마다
                lastSlow = now;
                float v = readTemp(0x05);
                if (!Float.isNaN(v)) { next.coolantC = v; any = true; }
                v = readTemp(0x0F);
                if (!Float.isNaN(v)) { next.intakeC = v; any = true; }
            }
            byte[] d = read(0x04, 1);
            if (d != null) { next.loadPct = ObdPid.load(d); any = true; }
            d = read(0x0E, 1);
            if (d != null) { next.timingDeg = ObdPid.timing(d); any = true; }
            // 연료: MAF, 없으면 흡기 압력·회전수·흡기 온도로 어림. 속도: OBD, 없으면 HUD 의 속도.
            float lph = Float.NaN;
            byte[] maf = read(0x10, 2);
            if (maf != null) {
                lph = ObdPid.litersPerHour(maf);
                any = true;
            }
            byte[] map = read(0x0B, 1);
            if (map != null) {
                next.mapKpa = ObdPid.mapKpa(map);
                any = true;
                byte[] rpm = maf == null ? read(0x0C, 2) : null;
                if (rpm != null) {
                    float intake = Float.isNaN(next.intakeC) ? 25f : next.intakeC;
                    lph = ObdPid.speedDensityMafGs(next.mapKpa, ObdPid.rpm(rpm), intake) * ObdPid.MAF_TO_LPH;
                }
            }
            d = read(0x11, 1);
            if (d != null) { next.throttlePct = ObdPid.throttle(d); any = true; }
            byte[] speed = read(0x0D, 1);
            any |= speed != null;
            float kmh = speed != null ? speed[0] & 0xFF : hudSpeedKmh;
            if (!Float.isNaN(lph) && !Float.isNaN(kmh)) {
                next.fuelPerHour = kmh < ObdPid.ECONOMY_MIN_KMH;
                float value = next.fuelPerHour ? lph : ObdPid.kmPerLiter(kmh, lph);
                // 숫자가 너무 튀지 않게 1 초 정도로 부드럽게. 단위가 바뀌면 새로 시작.
                boolean restart = Float.isNaN(economyEma) || next.fuelPerHour != lastFuelPerHour;
                economyEma = restart ? value : economyEma + 0.35f * (value - economyEma);
                lastFuelPerHour = next.fuelPerHour;
                next.economy = economyEma;
                accumulateTrip(lph, kmh);
            } else {
                economyEma = Float.NaN;
            }
            next.tripFuelL = tripFuelL > 0f ? tripFuelL : Float.NaN;
            next.tripEconomy = tripFuelL >= ObdPid.TRIP_MIN_FUEL_L ? tripKm / tripFuelL : Float.NaN;
            if (any) {
                misses = 0;
                next.state = STATE_CONNECTED;
                next.updatedElapsed = SystemClock.elapsedRealtime();
                snapshot = next;
            } else if (++misses >= 3) {
                // 시동을 끄면(또는 차가 답하지 않으면) 다시 0100 부터.
                supported = 0L;
                publishState(STATE_NO_ECU, next.device);
                return;
            }
            Thread.sleep(150L);
        }
    }

    /** 고장코드 읽기(03 저장, 07 대기) / 지우기(04). 지우기는 차가 멈춰 있을 때만(OBD 속도, 없으면 HUD 속도). */
    private void handleDtc() throws IOException, InterruptedException {
        int request = dtcRequest;
        int seq = dtcRequestSeq;
        dtcRequest = 0;
        String message;
        if (request == 2) {
            byte[] sp = read(0x0D, 1);
            float kmh = sp != null ? sp[0] & 0xFF : hudSpeedKmh;
            if (Float.isNaN(kmh) || kmh >= 1f) {
                message = Float.isNaN(kmh) ? "속도를 확인할 수 없어 지우지 않았어요." : "차가 움직이고 있어 지우지 않았어요.";
            } else if (ObdPid.cleared(command("04", 5000L))) {
                message = "고장코드를 지웠어요.";
            } else {
                message = "차가 지우기를 받지 않았어요. 시동을 끄고 키만 켠(ON) 상태에서 다시 해 보세요.";
            }
        } else {
            message = "읽었어요.";
        }
        List<String> stored = ObdPid.dtcs(command("03", 5000L), 0x03, canProtocol);
        List<String> pending = ObdPid.dtcs(command("07", 5000L), 0x07, canProtocol);
        if (stored == null && pending == null && request == 1) message = "고장코드를 읽지 못했어요.";
        dtcResult = new DtcResult(seq, message, stored, pending);
    }

    /** 이번 주행에 쓴 연료와 거리. 10 분 넘게 못 읽었으면(시동을 껐다 켬) 새 주행. */
    private void accumulateTrip(float lph, float kmh) {
        long now = SystemClock.elapsedRealtime();
        long gap = now - tripLastElapsed;
        if (tripLastElapsed == 0L || gap > ObdPid.TRIP_RESET_MS) {
            tripFuelL = 0f;
            tripKm = 0f;
        } else {
            float hours = Math.min(gap, 2000L) / 3_600_000f;
            tripFuelL += lph * hours;
            tripKm += kmh * hours;
        }
        tripLastElapsed = now;
    }

    /** 지원하는 PID 만 묻는다. */
    private byte[] read(int pid, int n) throws IOException, InterruptedException {
        if (!supports(pid)) return null;
        return ObdPid.bytes(command(String.format(Locale.US, "01%02X", pid), 1500L), pid, n);
    }

    private float readTemp(int pid) throws IOException, InterruptedException {
        byte[] d = read(pid, 1);
        return d != null ? ObdPid.temperature(d) : Float.NaN;
    }

    /** 명령 한 줄을 보내고 '>' 프롬프트까지 읽는다. */
    private String command(String cmd, long timeoutMs) throws IOException, InterruptedException {
        InputStream input = in;
        OutputStream output = out;
        if (input == null || output == null) throw new IOException("closed");
        while (input.available() > 0) input.read();
        output.write((cmd + "\r").getBytes(StandardCharsets.US_ASCII));
        output.flush();
        StringBuilder sb = new StringBuilder();
        long deadline = SystemClock.elapsedRealtime() + timeoutMs;
        while (SystemClock.elapsedRealtime() < deadline) {
            if (input.available() > 0) {
                int c = input.read();
                if (c < 0) throw new IOException("eof");
                if (c == '>') return sb.toString();
                sb.append((char) c);
            } else {
                Thread.sleep(10L);
            }
        }
        return sb.toString();
    }

    private void publishState(int state, String device) {
        Snapshot s = new Snapshot();
        s.state = state;
        s.device = device == null ? "" : device;
        snapshot = s;
    }

    private synchronized void closeSocket() {
        if (socket != null) {
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
        socket = null;
        in = null;
        out = null;
        supported = 0L;
        economyEma = Float.NaN;
    }
}
