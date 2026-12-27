package ai.comma.remotehud;

/**
 * The shell text added after nMirror's own AI assistant functions (NmirrorAssistantHook): a later definition of a
 * function wins, so `navigate PLACE` without an app goes to the navigation app in use instead of Android's default.
 * Without Android classes, so tests/NmirrorNavigateCheck.java runs it in a real sh.
 */
final class NmirrorNavigate {
    private NmirrorNavigate() {
    }

    /** nMirror's functions carry this; the hook finds the (renamed) field by it. */
    static final String MARKER = "navigate() {";

    static final String FUNCTIONS = "\n"
            // on the screen, else the last one used, else Naver
            + "nav_app() { p='com\\.nhn\\.android\\.nmap|com\\.skt\\.tmap\\.ku|com\\.locnall\\.KimGiSa'; "
            + "a=$(dumpsys activity activities 2>/dev/null | grep -E 'ResumedActivity' | grep -oE \"$p\" | head -n 1); "
            + "[ -n \"$a\" ] || a=$(dumpsys activity recents 2>/dev/null | grep -oE \"$p\" | head -n 1); "
            + "echo \"${a:-com.nhn.android.nmap}\"; }\n"
            // 0 when the app took the address
            + "nav_view() { r=$(am start -W -a android.intent.action.VIEW -d \"$2\" -p \"$1\" 2>&1); "
            + "case \"$r\" in *Error*|*'unable to resolve'*) return 1;; esac; return 0; }\n"
            + "navigate() { if [ \"$1\" = -a ]; then a=$(pick \"$2\") || return 1; a=${a%%/*}; shift 2; else a=$(nav_app); fi; "
            + "q=$(enc \"$*\"); echo \"navigation app: $a\"; case \"$a\" in "
            + "com.nhn.android.nmap) nav_view \"$a\" \"nmap://search?query=$q&appname=com.legendn.nmirror\" "
            + "|| nav_view \"$a\" \"geo:0,0?q=$q\";; "
            + "com.skt.tmap.ku) nav_view \"$a\" \"geo:0,0?q=$q\" || nav_view \"$a\" \"tmap://search?name=$q\";; "
            + "*) nav_view \"$a\" \"geo:0,0?q=$q\";; esac "
            + "|| echo \"$a did not take the search: open $a, tap its search box, fill the place, enter\"; screen; }\n";

    /** nMirror's functions with ours after them; null when this is not that text or it is done already. */
    static String patched(String functions) {
        if (functions == null || !functions.contains(MARKER) || functions.contains("nav_app() {")) return null;
        return functions + FUNCTIONS;
    }
}
