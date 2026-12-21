package ai.comma.remotehud;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** ELM327 mode 01 답 읽기와 값 바꾸기(안드로이드 없이 tests/ObdPidCheck 로 확인). */
final class ObdPid {

    /** 가솔린: 공기 14.7 g 당 연료 1 g, 연료 745 g/L. MAF(g/s) -> L/h. */
    static final float MAF_TO_LPH = 3600f / (14.7f * 745f);
    /** 이보다 느리면 순간 연비 대신 시간당 연료(L/h). */
    static final float ECONOMY_MIN_KMH = 5f;
    static final float ECONOMY_MAX = 99.9f;

    private ObdPid() {
    }

    /** "41 0C 1A F8" / "410C1AF8" 같은 답에서 그 PID 의 자료 n 바이트. 답이 없거나 NO DATA 면 null. */
    static byte[] bytes(String response, int pid, int n) {
        if (response == null) return null;
        String head = String.format(Locale.US, "41%02X", pid);
        for (String line : response.split("[\\r\\n]+")) {
            String hex = line.replaceAll("[^0-9A-Fa-f]", "").toUpperCase(Locale.US);
            int at = hex.indexOf(head);
            if (at < 0 || hex.length() < at + 4 + 2 * n) continue;
            byte[] data = new byte[n];
            for (int i = 0; i < n; i++) {
                data[i] = (byte) Integer.parseInt(hex.substring(at + 4 + 2 * i, at + 6 + 2 * i), 16);
            }
            return data;
        }
        return null;
    }

    /**
     * 0100 답의 4 바이트: PID 01-20 지원 여부. 답이 없으면 0. 엔진·변속기 ECU 가 함께 답하면(줄이 여럿) 합친다:
     * 첫 줄만 보면 변속기 ECU 의 몇 안 되는 목록만 남아 흡기·점화·MAF·속도를 묻지 않았다(2026-12-18 차에서).
     */
    static long supportedMask(String response) {
        if (response == null) return 0L;
        long mask = 0L;
        for (String line : response.split("[\\r\\n]+")) {
            byte[] bits = bytes(line, 0x00, 4);
            if (bits == null) continue;
            long one = 0L;
            for (byte b : bits) one = (one << 8) | (b & 0xFF);
            mask |= one;
        }
        return mask;
    }

    /** ATDPN 답이 ISO 15765-4 CAN(6-9)이면 고장코드 답 앞에 코드 개수가 온다. */
    static boolean can(String response) {
        if (response == null) return false;
        String p = response.replaceAll("[^0-9A-Fa-f]", "").toUpperCase(Locale.US);
        if (p.startsWith("A")) p = p.substring(1);
        return p.equals("6") || p.equals("7") || p.equals("8") || p.equals("9");
    }

    /**
     * 03(저장된) / 07(대기 중) 고장코드 답 -> "P0171" 같은 목록. 코드가 없으면 빈 목록, 답을 못 읽으면 null.
     * CAN: "43 02 01 71 03 00" (개수 + 2 바이트씩, 길면 "0: ..." "1: ..." 여러 프레임).
     * 그 밖: 줄마다 "43" + 2 바이트 x 3 (빈칸은 0000).
     */
    static List<String> dtcs(String response, int mode, boolean can) {
        if (response == null) return null;
        String head = String.format(Locale.US, "%02X", 0x40 + mode);
        String upper = response.toUpperCase(Locale.US);
        if (upper.contains("NO DATA")) return new ArrayList<>();
        List<String> codes = new ArrayList<>();
        StringBuilder joined = new StringBuilder();
        boolean found = false;
        for (String raw : upper.split("[\\r\\n]+")) {
            String line = raw.trim();
            if (line.matches("^[0-9A-F]{3}$")) continue;   // 여러 프레임 답의 길이 줄
            line = line.replaceFirst("^[0-9A-F]:", "");     // 프레임 번호
            String hex = line.replaceAll("[^0-9A-F]", "");
            if (hex.isEmpty()) continue;
            if (can) {
                joined.append(hex);
            } else if (hex.startsWith(head)) {
                found = true;
                for (int i = 2; i + 4 <= hex.length(); i += 4) addDtc(codes, hex.substring(i, i + 4));
            }
        }
        if (!can) return found ? codes : null;
        String hex = joined.toString();
        int at = hex.indexOf(head);
        if (at < 0 || hex.length() < at + 4) return null;
        int count = Integer.parseInt(hex.substring(at + 2, at + 4), 16);
        for (int i = 0; i < count && at + 8 + 4 * i <= hex.length(); i++) {
            addDtc(codes, hex.substring(at + 4 + 4 * i, at + 8 + 4 * i));
        }
        return codes;
    }

    private static void addDtc(List<String> codes, String four) {
        int b0 = Integer.parseInt(four.substring(0, 2), 16);
        int b1 = Integer.parseInt(four.substring(2, 4), 16);
        if (b0 == 0 && b1 == 0) return;
        String code = String.format(Locale.US, "%c%d%X%02X", "PCBU".charAt((b0 >> 6) & 3), (b0 >> 4) & 3, b0 & 0xF, b1);
        if (!codes.contains(code)) codes.add(code);
    }

    /** 04 (고장코드 지우기)에 차가 "44" 로 답했는지. */
    static boolean cleared(String response) {
        if (response == null) return false;
        for (String line : response.toUpperCase(Locale.US).split("[\\r\\n]+")) {
            if (line.replaceAll("[^0-9A-F]", "").startsWith("44")) return true;
        }
        return false;
    }

    /** ATDPN 답이 ISO 15765-4 CAN 11 bit (6: 500 k, 8: 250 k)이면 엔진 ECU(7E0)에만 물을 수 있다. */
    static boolean can11bit(String response) {
        if (response == null) return false;
        String p = response.replaceAll("[^0-9A-Fa-f]", "").toUpperCase(Locale.US);
        if (p.startsWith("A")) p = p.substring(1);
        return p.equals("6") || p.equals("8");
    }

    static boolean supports(long mask, int pid) {
        return pid >= 1 && pid <= 0x20 && ((mask >> (32 - pid)) & 1L) != 0L;
    }

    /** 05 냉각수 / 0F 흡기: A - 40 (°C). */
    static float temperature(byte[] d) {
        return (d[0] & 0xFF) - 40f;
    }

    /** 04 엔진 부하: A * 100 / 255 (%). */
    static float load(byte[] d) {
        return (d[0] & 0xFF) * 100f / 255f;
    }

    /** 0E 점화 시기: A / 2 - 64 (상사점 전 °). */
    static float timing(byte[] d) {
        return (d[0] & 0xFF) / 2f - 64f;
    }

    /** 10 MAF: (256 A + B) / 100 (g/s) -> 시간당 연료 L/h. */
    static float litersPerHour(byte[] maf) {
        return (((maf[0] & 0xFF) * 256 + (maf[1] & 0xFF)) / 100f) * MAF_TO_LPH;
    }

    /**
     * MAF 가 없는 차: 흡기 압력(0B, kPa) · 회전수(0C) · 흡기 온도로 공기량을 어림한다(speed density).
     * 공기 밀도 P·M/(R·T) x 4 행정 흡입량(배기량 x rpm/120) x 체적 효율. 배기량은 제네시스 DH 3.3 L,
     * 체적 효율은 흔히 쓰는 85 % 로 둔 어림값이라 실제와 10-20 % 다를 수 있다.
     */
    static final float DISPLACEMENT_L = 3.3f;
    static final float VOLUMETRIC_EFFICIENCY = 0.85f;

    static float speedDensityMafGs(float mapKpa, float rpm, float intakeC) {
        float density = mapKpa * 1000f * 28.97f / (8.314f * (intakeC + 273.15f));   // g/m^3
        float volume = DISPLACEMENT_L / 1000f * rpm / 120f * VOLUMETRIC_EFFICIENCY;   // m^3/s
        return density * volume;
    }

    /** 평균 연비는 연료를 이만큼 쓴 뒤부터(처음 몇 초는 너무 튄다). */
    static final float TRIP_MIN_FUEL_L = 0.02f;
    /** 이만큼 못 읽으면 새 주행. */
    static final long TRIP_RESET_MS = 10L * 60_000L;

    /** 11 스로틀: A * 100 / 255 (%). */
    static float throttle(byte[] d) {
        return (d[0] & 0xFF) * 100f / 255f;
    }

    /** 0B 흡기 압력: A (kPa). */
    static float mapKpa(byte[] d) {
        return d[0] & 0xFF;
    }

    /** 0C 회전수: (256 A + B) / 4. */
    static float rpm(byte[] d) {
        return ((d[0] & 0xFF) * 256 + (d[1] & 0xFF)) / 4f;
    }

    /** 순간 연비 km/L (최대 99.9). 느리면 쓰지 않는다(perHour). */
    static float kmPerLiter(float kmh, float lph) {
        return lph > 0.05f ? Math.min(ECONOMY_MAX, kmh / lph) : ECONOMY_MAX;
    }
}
