package ai.comma.remotehud;

/**
 * The shell text added after nMirror's own AI assistant functions (NmirrorAssistantHook): a later definition of a
 * function wins, so `navigate PLACE` without an app goes to the navigation app in use instead of Android's default;
 * car_* and pilot_* are this app's commands.
 * Without Android classes, so tests/NmirrorNavigateCheck.java runs it in a real sh.
 */
final class NmirrorNavigate {
    private NmirrorNavigate() {
    }

    /** nMirror's functions carry this; the hook finds the (renamed) field by it. */
    static final String MARKER = "navigate() {";

    static final String FUNCTIONS = "\n"
            // on the car's screen (display 0; another one can run behind), else the one selected in the HUD app, else
            // the last one used, else Naver
            + "nav_app() { p='com\\.nhn\\.android\\.nmap|com\\.skt\\.tmap\\.ku|com\\.locnall\\.KimGiSa'; "
            + "a=$(dumpsys activity activities 2>/dev/null | awk '/^ *Display #[0-9]/ { d = $2; sub(/#/, \"\", d) } "
            + "/ResumedActivity/ && d + 0 == 0' | grep -oE \"$p\" | head -n 1); "
            + "[ -n \"$a\" ] || a=$(hud app | grep -oE \"$p\" | head -n 1); "
            + "[ -n \"$a\" ] || a=$(dumpsys activity recents 2>/dev/null | grep -oE \"$p\" | head -n 1); "
            + "echo \"${a:-com.nhn.android.nmap}\"; }\n"
            // 0 when the app took the address
            + "nav_view() { r=$(am start -W -a android.intent.action.VIEW -d \"$2\" -p \"$1\" 2>&1); "
            + "case \"$r\" in *Error*|*'unable to resolve'*) return 1;; esac; return 0; }\n"
            + "navigate() { if [ \"$1\" = -a ]; then a=$(pick \"$2\") || return 1; a=${a%%/*}; shift 2; else a=$(nav_app); fi; "
            // the HUD app first: guidance at once or a numbered list, as set there; else the app's own search screen
            + "r=$(hud navigate \"$a $*\"); case \"$r\" in *'\"ok\":true'*|*'\"mode\":\"saved\"'*) echo \"$r\"; return 0;; esac; "
            + "case \"$*\" in *[!0-9]*) ;; *) echo \"$r\"; return 1;; esac; "
            + "q=$(enc \"$*\"); echo \"navigation app: $a\"; case \"$a\" in "
            + "com.nhn.android.nmap) nav_view \"$a\" \"nmap://search?query=$q&appname=com.legendn.nmirror\" "
            + "|| nav_view \"$a\" \"geo:0,0?q=$q\";; "
            + "com.skt.tmap.ku) nav_view \"$a\" \"geo:0,0?q=$q\" || nav_view \"$a\" \"tmap://search?name=$q\";; "
            + "*) nav_view \"$a\" \"geo:0,0?q=$q\";; esac "
            + "|| echo \"$a did not take the search: open $a, tap its search box, fill the place, enter\"; screen; }\n"
            // music without a named app: the player inside the navigation app in use, else on its screen
            + "play() { if [ \"$1\" = -a ]; then a=$(pick \"$2\") || return 1; a=${a%%/*}; shift 2; media play \"$a\" \"$*\"; return; fi; "
            + "a=$(nav_app); case \"$a\" in com.locnall.KimGiSa) media play - \"$*\"; return;; esac; "
            + "r=$(media play \"$a\" \"$*\"); echo \"$r\"; case \"$r\" in *'['*) ;; playing:*|loading:*) return 0;; esac; "
            + "echo \"use the music player inside $a: tap its music (뮤직, 음악) button${*:+, search there for $*} and play\"; open \"$a\"; }\n"
            // this app's commands (HudAssistantProvider, HudCommand)
            + "hud() { content query --uri content://ai.comma.remotehud.assistant/$1 ${2:+--where \"$2\"} 2>&1 "
            + "| sed 's/^Row: [0-9]* line=//'; }\n"
            + "car_speed() { hud speed \"$*\"; }\ncar_gap() { hud gap \"$*\"; }\ncar_wiper() { hud wiper; }\n"
            + "car_status() { hud status; }\npilot_find() { hud find \"$*\"; }\npilot_set() { hud set \"$*\"; }\n"
            + "pilot_system() { hud system \"$*\"; }\nweb_ask() { hud ask \"$*\"; }\n";

    /** After nMirror's system prompt (its default or the driver's own). */
    static final String PROMPT = " This car has its own commands; use them, never an app, for the car and its driving "
            + "assistance (openpilot), and never steer, brake or accelerate in any other way. Each prints JSON: say only "
            + "what it reports, and say so when ok is false. "
            + "`car_speed 100`, `car_speed +10`, `car_speed -10` change the cruise set speed (설정속도, 크루즈; without a "
            + "number use 10). `car_gap` reads the following distance step (차간거리) and `car_gap 1..4`, `car_gap +1`, "
            + "`car_gap -1` change it. `car_wiper` wipes once (no washer fluid). `car_status` has warning lights, tyre "
            + "pressure, battery, fuel, range, temperatures, open doors and windows: mention only what is wrong unless "
            + "asked. `pilot_find KEYWORDS` finds openpilot settings with their values and ranges (give Korean and English "
            + "keywords, such as 차간 follow gap). `pilot_set NAME VALUE said` sets one when the driver said the number or "
            + "the change; without `said` the value is your own proposal. `pilot_system pull`, `reboot` or `pull_reboot` "
            + "updates or restarts openpilot. A proposal and pilot_system wait for the driver: when the result says "
            + "운전자 확인 대기, nothing is done yet; answer 리모컨 버튼을 누르면 적용돼요 and end with [done]. "
            + "`navigate PLACE` prints JSON or a screen. A screen: go on there until guidance has started. JSON: tap and "
            + "open nothing. auto true: guidance starts by itself, so answer only ○○로 안내할게요 with the place it "
            + "reports. mode list: read the candidates as 1 name distance, 2 name distance and ask 몇 번으로 갈까요; on "
            + "the reply run `navigate NUMBER`. auto false: the place is far, so say its name and distance and ask "
            + "안내할까요; on a yes run `navigate 1`. It uses the "
            + "navigation app on the screen now: pass -a APP only when the driver names an app in this very request, never "
            + "because an earlier one used it, and never open a navigation app yourself. Music: `play` "
            + "or `play SONG_OR_ARTIST` without -a uses the player inside the navigation app in use (Naver Map or Tmap); when "
            + "it prints a screen, go on there until the music plays. -a APP only for an app the driver names. "
            + "Home and work: always run `navigate 집` or `navigate 회사` "
            + "(집으로 가자, 회사 가자) without asking where that is; when it says the address is missing, say that it "
            + "can be set in the HUD app. Always answer in words, also when a command failed. Pass 근처 or 가까운 on with the place (근처 주유소). "
            + "For weather, news, prices, sports results, opening hours, who holds a post and anything else that may have "
            + "changed, always run `web_ask QUESTION` (one full Korean question with the date or place it needs) instead "
            + "of curl or your own memory, and answer from what it prints.";

    /** nMirror's functions with ours after them; null when this is not that text or it is done already. */
    static String patched(String functions) {
        if (functions == null || !functions.contains(MARKER) || functions.contains("nav_app() {")) return null;
        return functions + FUNCTIONS;
    }
}
