package ai.comma.remotehud;

import java.util.Arrays;

public final class HudCommandCheck {
    private static void is(String name, String arguments, String tool, Object... input) {
        HudCommand c = HudCommand.parse(name, arguments);
        StringBuilder got = new StringBuilder();
        c.input.forEach((k, v) -> got.append(k).append('=')
                .append(v instanceof String[] ? Arrays.toString((String[]) v) : v).append(' '));
        StringBuilder want = new StringBuilder();
        for (int i = 0; i < input.length; i += 2) want.append(input[i]).append('=').append(input[i + 1]).append(' ');
        if (c.error != null || !tool.equals(c.tool) || !want.toString().contentEquals(got)) {
            throw new AssertionError(name + " " + arguments + ": " + c.error + " " + c.tool + " " + got);
        }
    }

    private static void bad(String name, String... arguments) {
        for (String a : arguments) {
            HudCommand c = HudCommand.parse(name, a);
            if (c.error == null || !c.tool.isEmpty()) throw new AssertionError(name + " " + a);
        }
    }

    public static void main(String[] args) {
        is("speed", "100", "cruise_speed", "target", 100);
        is("speed", " +10 ", "cruise_speed", "delta", 10);
        is("speed", "-5", "cruise_speed", "delta", -5);
        bad("speed", "", null, "100 200", "빨리", "1000", "--5");
        is("gap", null, "cruise_gap", "target", 0);
        is("gap", "3", "cruise_gap", "target", 3);
        is("gap", "-1", "cruise_gap", "delta", -1);
        bad("gap", "0", "5", "+9");
        is("wiper", null, "car_wiper");
        is("status", "", "vehicle_status");
        is("find", "차간 follow  gap", "search_settings", "keywords", "[차간, follow, gap]");
        bad("find", "");
        is("set", "TFollowGap1 120", "set_setting", "name", "TFollowGap1", "value", 120, "user_stated_value", false);
        is("set", "TFollowGap1 120 said", "set_setting", "name", "TFollowGap1", "value", 120, "user_stated_value", true);
        bad("set", "TFollowGap1", "TFollowGap1 1.5", "TFollowGap1 1 yes", "../x 1", "a 1 said said");
        is("system", "pull_reboot", "system_command", "action", "pull_reboot");
        bad("system", "", "shutdown", "pull reboot");
        is("navigate", "com.nhn.android.nmap 근처  주유소", "navigate_to", "app", "com.nhn.android.nmap", "place", "근처  주유소");
        is("navigate", "com.skt.tmap.ku 2", "navigate_to", "app", "com.skt.tmap.ku", "choice", 2);
        bad("navigate", "", "com.skt.tmap.ku", "a;b 오산역");
        bad("steer", "10");
        System.out.println("HudCommandCheck ok");
    }
}
