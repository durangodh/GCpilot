package ai.comma.remotehud;

public final class ObdPidCheck {
    private static void check(boolean ok, String what) {
        if (!ok) throw new AssertionError(what);
    }

    private static boolean near(float a, float b) {
        return Math.abs(a - b) < 0.01f;
    }

    public static void main(String[] args) {
        // spaces on and off, echo / SEARCHING lines, two ECUs answering
        check(near(ObdPid.temperature(ObdPid.bytes("41 05 7B \r\r", 0x05, 1)), 83f), "coolant with spaces");
        check(near(ObdPid.temperature(ObdPid.bytes("0105\r41057B\r", 0x05, 1)), 83f), "coolant after echo");
        check(near(ObdPid.temperature(ObdPid.bytes("SEARCHING...\r41 0F 51\r", 0x0F, 1)), 41f), "intake after search");
        check(near(ObdPid.load(ObdPid.bytes("41 04 3C\r41 04 40\r", 0x04, 1)), 23.53f), "load, first ECU");
        check(near(ObdPid.timing(ObdPid.bytes("410E99", 0x0E, 1)), 12.5f), "timing");
        check(ObdPid.bytes("NO DATA\r", 0x05, 1) == null, "no data");
        check(ObdPid.bytes("?\r", 0x05, 1) == null, "unknown command");
        check(ObdPid.bytes("41 05\r", 0x05, 1) == null, "short answer");
        check(ObdPid.bytes(null, 0x05, 1) == null, "no answer");
        // 0100: BE 3F A8 13 -> 01, 03-07, 0B-10, 11, 13, 15, 1C, 1F, 20
        long mask = ObdPid.supportedMask("41 00 BE 3F A8 13\r");
        for (int pid : new int[]{0x01, 0x04, 0x05, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x13, 0x15, 0x1C, 0x1F, 0x20}) {
            check(ObdPid.supports(mask, pid), "supports " + pid);
        }
        for (int pid : new int[]{0x02, 0x08, 0x0A, 0x12, 0x14, 0x21, 0x00}) {
            check(!ObdPid.supports(mask, pid), "not supports " + pid);
        }
        check(ObdPid.supportedMask("UNABLE TO CONNECT\r") == 0L, "car off");
        // engine and transmission both answer 0100: the lists are joined (first line alone was the TCU's)
        long both = ObdPid.supportedMask("41 00 98 18 00 01\r41 00 BE 3F A8 13\r");
        check(ObdPid.supports(both, 0x0F) && ObdPid.supports(both, 0x0E) && ObdPid.supports(both, 0x10)
                && ObdPid.supports(both, 0x0D) && ObdPid.supports(both, 0x04), "joined lists");
        check(!ObdPid.supports(ObdPid.supportedMask("41 00 98 18 00 01\r"), 0x0F), "TCU list alone");
        check(ObdPid.can11bit("A6\r") && ObdPid.can11bit("6") && ObdPid.can11bit("A8"), "CAN 11 bit");
        check(!ObdPid.can11bit("A7") && !ObdPid.can11bit("A3") && !ObdPid.can11bit("?"), "other protocols");
        // MAF 4.00 g/s = 1.31 L/h; at 60 km/h 45.6 km/L, idle shows L/h
        float lph = ObdPid.litersPerHour(ObdPid.bytes("41 10 01 90", 0x10, 2));
        check(near(lph, 1.315f), "maf to L/h " + lph);
        check(near(ObdPid.kmPerLiter(60f, lph), 45.63f), "km/L");
        check(near(ObdPid.kmPerLiter(60f, 0f), 99.9f), "fuel cut capped");
        check(near(ObdPid.kmPerLiter(200f, 0.5f), 99.9f), "capped at 99.9");
        // no MAF: 3.3 L at 650 rpm, 30 kPa, 40 C -> about 5 g/s (1.7 L/h); 2000 rpm 60 kPa 30 C -> about 32 g/s
        check(near(ObdPid.rpm(ObdPid.bytes("41 0C 0A 28", 0x0C, 2)), 650f), "rpm");
        check(near(ObdPid.mapKpa(ObdPid.bytes("41 0B 1E", 0x0B, 1)), 30f), "map");
        float idle = ObdPid.speedDensityMafGs(30f, 650f, 40f);
        check(idle > 4.9f && idle < 5.2f, "idle air " + idle);
        float cruise = ObdPid.speedDensityMafGs(60f, 2000f, 30f);
        check(cruise > 31f && cruise < 33f, "cruise air " + cruise);
        check(near(ObdPid.throttle(ObdPid.bytes("41 11 26", 0x11, 1)), 14.9f), "throttle");
        // trouble codes: CAN single frame, CAN multi frame, none, older protocol lines
        check(ObdPid.dtcs("43 02 01 71 03 00\r", 0x03, true).toString().equals("[P0171, P0300]"), "CAN codes");
        check(ObdPid.dtcs("00A\r0:43040171030044\r1:01200000000000\r", 0x03, true).toString()
                .equals("[P0171, P0300, C0401, P2000]"), "CAN multi frame " + ObdPid.dtcs("00A\r0:43040171030044\r1:01200000000000\r", 0x03, true));
        check(ObdPid.dtcs("4300\r", 0x03, true).isEmpty(), "CAN none");
        check(ObdPid.dtcs("NO DATA\r", 0x07, true).isEmpty(), "no data = none");
        check(ObdPid.dtcs("47 01 D1 13\r", 0x07, true).toString().equals("[U1113]"), "pending U code");
        check(ObdPid.dtcs("43 01 71 03 00 00 00\r43 81 23 00 00 00 00\r", 0x03, false).toString()
                .equals("[P0171, P0300, B0123]"), "older protocol");
        check(ObdPid.dtcs("CAN ERROR\r", 0x03, true) == null, "unreadable");
        check(ObdPid.cleared("44\r") && !ObdPid.cleared("7F 04 22\r") && !ObdPid.cleared("NO DATA"), "clear answer");
        check(ObdPid.can("A6") && ObdPid.can("7") && !ObdPid.can("A3"), "CAN protocols");
        System.out.println("ObdPidCheck: passed (answers, supported PIDs, values, economy)");
    }
}
