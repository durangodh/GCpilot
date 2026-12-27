package ai.comma.remotehud;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * One command of nMirror's AI assistant to this app ("speed", "+10"), turned into the assistant tool and its input
 * (VoiceAssistant.runTool). Without Android classes: tests/HudCommandCheck.java.
 */
final class HudCommand {
    final String tool;
    /** Integer, Boolean, String or String[] values. */
    final Map<String, Object> input = new LinkedHashMap<>();
    /** Not null: what is wrong with the command; nothing is run. */
    final String error;

    private HudCommand(String tool, String error) {
        this.tool = tool;
        this.error = error;
    }

    private HudCommand with(String key, Object value) {
        input.put(key, value);
        return this;
    }

    private static HudCommand bad(String usage) {
        return new HudCommand("", "usage: " + usage);
    }

    static HudCommand parse(String name, String arguments) {
        String text = arguments == null ? "" : arguments.trim();
        String[] words = text.isEmpty() ? new String[0] : text.split("\\s+");
        switch (name == null ? "" : name) {
            case "speed": {
                String usage = "car_speed 100 | car_speed +10 | car_speed -10";
                if (words.length != 1 || !words[0].matches("[+-]?\\d{1,3}")) return bad(usage);
                int value = Integer.parseInt(words[0]);
                return new HudCommand("cruise_speed", null)
                        .with(Character.isDigit(words[0].charAt(0)) ? "target" : "delta", value);
            }
            case "gap": {
                if (words.length == 0) return new HudCommand("cruise_gap", null).with("target", 0);
                if (words.length != 1 || !words[0].matches("[1-4]|[+-][1-3]")) {
                    return bad("car_gap | car_gap 1..4 | car_gap +1 | car_gap -1");
                }
                return new HudCommand("cruise_gap", null)
                        .with(Character.isDigit(words[0].charAt(0)) ? "target" : "delta", Integer.parseInt(words[0]));
            }
            case "wiper":
                return new HudCommand("car_wiper", null);
            case "status":
                return new HudCommand("vehicle_status", null);
            case "find":
                if (words.length == 0) return bad("pilot_find KEYWORD...");
                return new HudCommand("search_settings", null).with("keywords", words);
            case "set": {
                boolean said = words.length == 3 && "said".equals(words[2]);
                if ((words.length != 2 && !said) || !words[0].matches("\\w{1,64}")
                        || !words[1].matches("-?\\d{1,7}")) {
                    return bad("pilot_set NAME VALUE [said]");
                }
                return new HudCommand("set_setting", null).with("name", words[0])
                        .with("value", Integer.parseInt(words[1])).with("user_stated_value", said);
            }
            case "system":
                if (words.length != 1 || !words[0].matches("pull|reboot|pull_reboot")) {
                    return bad("pilot_system pull|reboot|pull_reboot");
                }
                return new HudCommand("system_command", null).with("action", words[0]);
            case "navigate": {   // from navigate() in NmirrorNavigate: the app in use, then the place or a list number
                if (words.length < 2 || !words[0].matches("[\\w.]+")) return bad("navigate PLACE | navigate NUMBER");
                String place = text.substring(words[0].length()).trim();
                HudCommand command = new HudCommand("navigate_to", null).with("app", words[0]);
                return place.matches("\\d{1,2}") ? command.with("choice", Integer.parseInt(place))
                        : command.with("place", place);
            }
            case "app":   // the navigation app selected here, for nav_app()
                return new HudCommand("nav_app", null);
            case "ask":
                if (text.isEmpty()) return bad("web_ask QUESTION");
                return new HudCommand("web_ask", null).with("question", text);
            default:
                return new HudCommand("", "unknown command");
        }
    }
}
