package ai.comma.remotehud;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.PlaybackState;
import android.os.Bundle;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.List;

/**
 * Music by voice (2026-12-26 request). Playback keys go to the media session of the music
 * app (HudMusicService's active sessions); "play X" uses that app's play-from-search, and
 * when the app has no session yet, its MEDIA_PLAY_FROM_SEARCH activity (root am start,
 * the HUD service is in the background). Sound goes out through Android Auto like any
 * other media, so it plays on the car speakers.
 */
final class MusicControl {
    /** Voice names -> packages, in the order tried when no music app has a session. */
    static final String[][] APPS = {
            {"spotify", "com.spotify.music", "스포티파이"},
            {"youtube_music", "com.google.android.apps.youtube.music", "유튜브 뮤직"},
            {"melon", "com.iloen.melon", "멜론"},
            {"genie", "com.ktmusic.geniemusic", "지니"},
            {"flo", "skplanet.musicmate", "플로"},
            {"bugs", "com.neowiz.android.bugs", "벅스"},
            {"samsung_music", "com.sec.android.app.music", "삼성 뮤직"},
    };
    /** Navigation apps also own media sessions (guidance voice); never control those. */
    private static final String[] NAV_PACKAGES = {
            "com.skt.tmap.ku", "com.nhn.android.nmap", "com.locnall.KimGiSa"};

    private MusicControl() {
    }

    static JSONObject run(Context context, String action, String query, String app) throws JSONException {
        String wanted = packageFor(app);
        MediaController controller = pickController(wanted);
        String pkg = wanted != null ? wanted : controller != null ? controller.getPackageName() : firstInstalled(context);
        if ("search".equals(action)) {
            String q = query == null ? "" : query.trim();
            if (q.isEmpty()) return new JSONObject().put("ok", false).put("error", "검색어 없음");
            if (pkg == null) return new JSONObject().put("ok", false).put("error", "설치된 음악 앱 없음");
            if (controller != null && pkg.equals(controller.getPackageName())
                    && supports(controller, PlaybackState.ACTION_PLAY_FROM_SEARCH)) {
                controller.getTransportControls().playFromSearch(q, new Bundle());
                return new JSONObject().put("ok", true).put("app", label(pkg)).put("query", q);
            }
            String error = startSearchActivity(pkg, q);
            return error == null
                    ? new JSONObject().put("ok", true).put("app", label(pkg)).put("query", q)
                    .put("note", "앱이 검색 재생을 지원하지 않으면 검색 화면만 열릴 수 있음")
                    : new JSONObject().put("ok", false).put("error", error);
        }
        if (controller == null) {
            if ("play".equals(action) && pkg != null) {
                // No session yet: open the app (most apps resume on launch with media play key).
                String error = startApp(context, pkg);
                return error == null
                        ? new JSONObject().put("ok", true).put("app", label(pkg)).put("note", "앱을 열었음. 재생이 안 되면 곡을 말해 달라고 안내")
                        : new JSONObject().put("ok", false).put("error", error);
            }
            return new JSONObject().put("ok", false).put("error", "재생 중인 음악 앱 없음");
        }
        MediaController.TransportControls t = controller.getTransportControls();
        switch (action == null ? "" : action) {
            case "play": t.play(); break;
            case "pause": t.pause(); break;
            case "next": t.skipToNext(); break;
            case "previous": t.skipToPrevious(); break;
            case "now_playing": break;
            default: return new JSONObject().put("ok", false).put("error", "알 수 없는 동작");
        }
        return new JSONObject().put("ok", true).put("app", label(controller.getPackageName()))
                .put("now_playing", title(controller));
    }

    private static boolean isNav(String pkg) {
        for (String n : NAV_PACKAGES) if (n.equals(pkg)) return true;
        return false;
    }

    static String packageFor(String app) {
        if (app == null || app.isEmpty()) return null;
        for (String[] a : APPS) if (a[0].equals(app)) return a[1];
        return null;
    }

    private static String label(String pkg) {
        for (String[] a : APPS) if (a[1].equals(pkg)) return a[2];
        return pkg;
    }

    private static boolean supports(MediaController c, long action) {
        PlaybackState s = c.getPlaybackState();
        return s != null && (s.getActions() & action) != 0;
    }

    /** The wanted app's session, else the playing music session, else the newest music session. */
    private static MediaController pickController(String wanted) {
        List<MediaController> list = HudMusicService.activeControllers;
        MediaController playing = null, any = null;
        for (MediaController c : list) {
            String pkg = c.getPackageName();
            if (isNav(pkg)) continue;
            if (wanted != null) {
                if (wanted.equals(pkg)) return c;
                continue;
            }
            PlaybackState s = c.getPlaybackState();
            if (playing == null && s != null && s.getState() == PlaybackState.STATE_PLAYING) playing = c;
            if (any == null) any = c;   // active sessions come newest first
        }
        return playing != null ? playing : any;
    }

    private static String title(MediaController c) {
        MediaMetadata m = c.getMetadata();
        if (m == null) return "";
        CharSequence t = m.getText(MediaMetadata.METADATA_KEY_TITLE);
        CharSequence a = m.getText(MediaMetadata.METADATA_KEY_ARTIST);
        String out = t == null ? "" : t.toString();
        if (a != null && a.length() > 0) out += " · " + a;
        return out;
    }

    private static String firstInstalled(Context context) {
        PackageManager pm = context.getPackageManager();
        for (String[] a : APPS) {
            if (pm.getLaunchIntentForPackage(a[1]) != null) return a[1];
        }
        return null;
    }

    private static String shellQuote(String s) {
        return "'" + s.replace("'", "'\\''") + "'";
    }

    private static String startSearchActivity(String pkg, String query) {
        return su("am start --display 0 -a android.media.action.MEDIA_PLAY_FROM_SEARCH"
                + " --es android.intent.extra.focus 'vnd.android.cursor.item/*'"
                + " --es query " + shellQuote(query) + " -p " + pkg);
    }

    private static String startApp(Context context, String pkg) {
        Intent launch = context.getPackageManager().getLaunchIntentForPackage(pkg);
        if (launch == null || launch.getComponent() == null) return label(pkg) + " 미설치";
        return su("am start --display 0 -n " + launch.getComponent().flattenToShortString());
    }

    private static String su(String cmd) {
        try {
            Process p = Runtime.getRuntime().exec(new String[] {"su", "-c", cmd});
            String err = new String(readAll(p.getErrorStream()), java.nio.charset.StandardCharsets.UTF_8)
                    + new String(readAll(p.getInputStream()), java.nio.charset.StandardCharsets.UTF_8);
            int code = p.waitFor();
            return code == 0 && !err.contains("Error") ? null : "음악 앱 실행 실패";
        } catch (Exception e) {
            return "음악 앱 실행 실패(루트 권한 확인)";
        }
    }

    private static byte[] readAll(java.io.InputStream in) throws java.io.IOException {
        java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int n;
        while ((n = in.read(chunk)) > 0) b.write(chunk, 0, n);
        in.close();
        return b.toByteArray();
    }
}
