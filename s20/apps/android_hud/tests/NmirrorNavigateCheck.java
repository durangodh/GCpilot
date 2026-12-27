package ai.comma.remotehud;

import java.nio.charset.StandardCharsets;

/** Runs the added assistant functions in sh with stand-ins for am, dumpsys and nMirror's own functions. */
public final class NmirrorNavigateCheck {
    private static final String BASE = "screen() { echo SCREEN; }\n"
            + "pick() { case \"$1\" in 티맵) echo com.skt.tmap.ku/.Main;; *) echo none >&2; return 1;; esac; }\n"
            + "enc() { printf %s \"$*\" | od -An -tx1 | tr -d ' \\n' | sed 's/../%&/g'; }\n"
            + "navigate() { echo OLD; }\n";

    private static String run(String resumed, String recents, String refused, String command) throws Exception {
        String stubs = "dumpsys() { case \"$2\" in activities) echo \"" + resumed + "\";; recents) echo \"" + recents
                + "\";; esac; }\nam() { echo \"$*\" >&3; case \"$*\" in *'" + refused
                + "'*) echo 'Error: Activity not started, unable to resolve Intent';; *) echo 'Status: ok';; esac; }\n";
        Process p = new ProcessBuilder("sh", "-c", "exec 3>&1\n" + stubs + NmirrorNavigate.patched(BASE) + command)
                .redirectErrorStream(true).start();
        String out = new String(p.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        p.waitFor();
        return out;
    }

    private static void has(String out, String... parts) {
        for (String part : parts) if (!out.contains(part)) throw new AssertionError(part + " not in:\n" + out);
        if (out.contains("OLD")) throw new AssertionError(out);
    }

    public static void main(String[] args) throws Exception {
        String naver = "topResumedActivity=ActivityRecord{1 u0 com.nhn.android.nmap/.Main t1}";
        String tmap = "topResumedActivity=ActivityRecord{1 u0 com.skt.tmap.ku/.Main t1}";
        String kakao = "ResumedActivity: ActivityRecord{1 u0 com.locnall.KimGiSa/.Main t1}";
        String q = "%ec%98%a4%ec%82%b0%ec%97%ad";
        String place = "navigate 오산역";
        has(run(naver, tmap, "-", place), "nmap://search?query=" + q + "&appname=", "-p com.nhn.android.nmap", "SCREEN");
        has(run(tmap, naver, "-", place), "geo:0,0?q=" + q + " -p com.skt.tmap.ku");
        has(run(kakao, naver, "-", place), "geo:0,0?q=" + q + " -p com.locnall.KimGiSa");
        has(run("topResumedActivity=other/.A", "x com.skt.tmap.ku/.M\ny com.nhn.android.nmap/.M", "-", place),
                "-p com.skt.tmap.ku");                                       // under another app: the last one used
        has(run("Display #7 (activities):\n  " + tmap + "\nDisplay #0 (activities):\n  " + naver + "\nDisplay #9 (x):\n  "
                + tmap, tmap, "-", place), "-p com.nhn.android.nmap");       // Tmap behind on another display
        has(run("", naver, "-", "content() { echo 'Row: 0 line={\"app\":\"com.skt.tmap.ku\"}'; }\n" + place),
                "-p com.skt.tmap.ku");                                       // selected in the HUD app
        has(run("", "", "-", place), "-p com.nhn.android.nmap");             // none: Naver
        has(run(naver, "", "-", "navigate -a 티맵 오산역"), "-p com.skt.tmap.ku"); // the driver's word wins
        has(run(tmap, "", "geo:", place), "tmap://search?name=" + q);
        has(run(naver, "", "nmap:", place), "geo:0,0?q=" + q + " -p com.nhn.android.nmap");
        has(run(kakao, "", "geo:", place), "did not take the search", "SCREEN");
        String direct = "content() { echo 'Row: 0 line={\"ok\":true,\"mode\":\"direct\"}'; }\n";
        String out = run(naver, "", "-", direct + place);
        has(out, "{\"ok\":true,\"mode\":\"direct\"}");
        if (out.contains("SCREEN") || out.contains("nmap://")) throw new AssertionError(out);   // no screens
        String screen = "content() { echo 'Row: 0 line={\"ok\":false,\"mode\":\"screen\"}'; }\n";
        has(run(naver, "", "-", screen + place), "nmap://search?query=" + q, "SCREEN");
        out = run(naver, "", "-", screen + "navigate 2");   // a list number is never searched for
        if (out.contains("nmap://") || !out.contains("\"ok\":false")) throw new AssertionError(out);
        String media = "open() { echo \"OPEN $*\"; }\nmedia() { echo \"MEDIA $*\" >&3; echo '%s'; }\n";
        out = run(naver, "", "-", String.format(media, "playing: 좋은 날 - 아이유 (com.nhn.android.nmap)") + "play 아이유 노래");
        has(out, "MEDIA play com.nhn.android.nmap 아이유 노래", "playing: 좋은 날");
        if (out.contains("OPEN")) throw new AssertionError(out);
        has(run(tmap, "", "-", String.format(media, "[nothing is playing: no app has a media session]") + "play"),
                "MEDIA play com.skt.tmap.ku", "OPEN com.skt.tmap.ku", "music player inside com.skt.tmap.ku: tap");
        has(run(naver, "", "-", String.format(media, "paused: x (y)") + "play 아이유"), "search there for 아이유", "OPEN com.nhn");
        has(run(naver, "", "-", String.format(media, "playing: x (y)") + "play -a 티맵 아이유"), "MEDIA play com.skt.tmap.ku 아이유");
        has(run(kakao, "", "-", String.format(media, "playing: x (y)") + "play"), "MEDIA play - ");
        String saved = "content() { echo 'Row: 0 line={\"ok\":false,\"mode\":\"saved\"}'; }\n";
        out = run(naver, "", "-", saved + "navigate 집");   // no address: told, never searched for
        if (out.contains("nmap://") || !out.contains("saved")) throw new AssertionError(out);
        String content = "content() { echo \"Row: 0 line=[$*]\"; }\n";
        has(run("", "", "-", content + "car_speed +10; pilot_set A 1 said; car_status"),
                "[query --uri content://ai.comma.remotehud.assistant/speed --where +10]",
                "[query --uri content://ai.comma.remotehud.assistant/set --where A 1 said]",
                "[query --uri content://ai.comma.remotehud.assistant/status]");
        if (NmirrorNavigate.patched("ask() { :; }") != null || NmirrorNavigate.patched(null) != null
                || NmirrorNavigate.patched(NmirrorNavigate.patched(BASE)) != null) throw new AssertionError("patched");
        System.out.println("NmirrorNavigateCheck ok");
    }
}
