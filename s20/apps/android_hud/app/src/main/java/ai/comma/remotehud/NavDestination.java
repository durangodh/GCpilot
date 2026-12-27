package ai.comma.remotehud;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

/**
 * Voice destination (2026-12-26 request): a place name from the AI assistant is looked up
 * with the Kakao Local keyword search, and the selected navigation app is started on it with
 * its own URL scheme, so guidance starts in the mirrored navigation screen.
 *
 * Tmap:  tmap://route?goalname=..&goalx=lon&goaly=lat   (Android takes goalx/goaly, not rGoX)
 * Naver: nmap://navigation?dlat=..&dlng=..&dname=..&appname=<applicationId>
 * Kakao Navi has no key-free scheme (it needs the Kakao Navi SDK app key), so it gets the
 * navigation app's own voice search instead.
 */
final class NavDestination {
    private static final String SEARCH_URL = "https://dapi.kakao.com/v2/local/search/keyword.json";
    /** A result farther than this is not started on its own: the driver confirms with the button. */
    static final double AUTO_MAX_M = 80_000d;
    private static final int RESULTS = 5;

    private NavDestination() {
    }

    /** Current position [lat, lon] from the EON packet (wxPos, else the navi scene), or null. */
    static double[] position(JSONObject packet) {
        if (packet == null) return null;
        JSONArray pos = packet.optJSONArray("wxPos");
        if (pos == null || pos.length() < 2) {
            JSONObject navi = packet.optJSONObject("navi");
            JSONObject scene = navi == null ? null : navi.optJSONObject("scene");
            pos = scene == null ? null : scene.optJSONArray("pos");
        }
        if (pos == null || pos.length() < 2) return null;
        double lat = pos.optDouble(0, Double.NaN), lon = pos.optDouble(1, Double.NaN);
        if (Double.isNaN(lat) || Double.isNaN(lon) || (lat == 0d && lon == 0d)) return null;
        if (Math.abs(lat) > 90d || Math.abs(lon) > 180d) return null;
        return new double[] {lat, lon};
    }

    /**
     * Kakao keyword search. Returns {ok, name, address, lat, lon, distance_m, far, others[]}
     * or {ok:false, error}.
     */
    static JSONObject search(String restKey, String query, double[] here) throws JSONException {
        if (restKey == null || restKey.isEmpty()) {
            return new JSONObject().put("ok", false).put("error", "no_key");
        }
        String q = query == null ? "" : query.trim();
        if (q.isEmpty()) return new JSONObject().put("ok", false).put("error", "장소 이름 없음");
        HttpURLConnection conn = null;
        try {
            StringBuilder url = new StringBuilder(SEARCH_URL)
                    .append("?size=").append(RESULTS)
                    .append("&query=").append(URLEncoder.encode(q, "UTF-8"));
            if (here != null) {
                url.append(String.format(Locale.US, "&y=%.6f&x=%.6f", here[0], here[1]));
            }
            conn = (HttpURLConnection) new URL(url.toString()).openConnection();
            conn.setConnectTimeout(6_000);
            conn.setReadTimeout(8_000);
            conn.setRequestProperty("Authorization", "KakaoAK " + restKey);
            int code = conn.getResponseCode();
            InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String raw = in == null ? "" : readAll(in);
            if (code == 401 || code == 403) {
                return new JSONObject().put("ok", false).put("error", "카카오 키가 올바르지 않음(REST API 키 확인)");
            }
            if (code >= 400) return new JSONObject().put("ok", false).put("error", "장소 검색 오류 " + code);
            JSONArray docs = new JSONObject(raw).optJSONArray("documents");
            if (docs == null || docs.length() == 0) {
                return new JSONObject().put("ok", false).put("error", "'" + q + "' 검색 결과 없음");
            }
            // Kakao ranks by relevance. Keep that order, but when the best match is far away and
            // another match is near, take the near one (same chain or station name elsewhere).
            int pick = 0;
            double pickDist = distance(docs.getJSONObject(0));
            if (here != null && pickDist > AUTO_MAX_M) {
                for (int i = 1; i < docs.length(); i++) {
                    double d = distance(docs.getJSONObject(i));
                    if (d <= AUTO_MAX_M && d < pickDist) {
                        pick = i;
                        pickDist = d;
                    }
                }
            }
            JSONObject best = docs.getJSONObject(pick);
            // Candidates for the spoken list, nearest relevant first is Kakao's own order.
            JSONArray candidates = new JSONArray();
            for (int i = 0; i < docs.length() && candidates.length() < LIST_MAX; i++) {
                JSONObject d = docs.getJSONObject(i);
                double cLat = parse(d.optString("y")), cLon = parse(d.optString("x"));
                if (Double.isNaN(cLat) || Double.isNaN(cLon)) continue;
                String addr = d.optString("road_address_name");
                if (addr.isEmpty()) addr = d.optString("address_name");
                double cd = distance(d);
                candidates.put(new JSONObject().put("name", d.optString("place_name"))
                        .put("address", addr).put("lat", cLat).put("lon", cLon)
                        .put("distance_m", Double.isInfinite(cd) ? JSONObject.NULL : (long) cd));
            }
            JSONArray others = new JSONArray();
            for (int i = 0; i < docs.length() && others.length() < 3; i++) {
                if (i == pick) continue;
                JSONObject d = docs.getJSONObject(i);
                others.put(d.optString("place_name") + " (" + d.optString("address_name") + ")");
            }
            double lat = Double.parseDouble(best.optString("y", "NaN"));
            double lon = Double.parseDouble(best.optString("x", "NaN"));
            if (Double.isNaN(lat) || Double.isNaN(lon)) {
                return new JSONObject().put("ok", false).put("error", "좌표 없음");
            }
            String address = best.optString("road_address_name");
            if (address.isEmpty()) address = best.optString("address_name");
            return new JSONObject().put("ok", true)
                    .put("name", best.optString("place_name", q))
                    .put("address", address)
                    .put("lat", lat).put("lon", lon)
                    .put("distance_m", Double.isInfinite(pickDist) ? JSONObject.NULL : (long) pickDist)
                    .put("far", here == null || pickDist > AUTO_MAX_M)
                    .put("others", others)
                    .put("candidates", candidates);
        } catch (java.io.IOException e) {
            return new JSONObject().put("ok", false).put("error", "장소 검색 연결 실패(LTE 확인)");
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    /** Places read out in the HUD list mode. */
    static final int LIST_MAX = 3;

    private static double parse(String s) {
        try {
            return s == null || s.isEmpty() ? Double.NaN : Double.parseDouble(s);
        } catch (NumberFormatException e) {
            return Double.NaN;
        }
    }

    private static double distance(JSONObject doc) {
        try {
            String d = doc.optString("distance", "");
            return d.isEmpty() ? Double.POSITIVE_INFINITY : Double.parseDouble(d);
        } catch (NumberFormatException e) {
            return Double.POSITIVE_INFINITY;
        }
    }

    /** Navigation URL for the selected app, or null when the app has no destination scheme. */
    static String url(Context context, int navApp, String name, double lat, double lon) {
        try {
            String n = URLEncoder.encode(name == null || name.isEmpty() ? "목적지" : name, "UTF-8")
                    .replace("+", "%20");
            if (navApp == 1) {
                return String.format(Locale.US, "tmap://route?goalname=%s&goalx=%.7f&goaly=%.7f", n, lon, lat);
            }
            if (navApp == 2) {
                return String.format(Locale.US, "nmap://navigation?dlat=%.7f&dlng=%.7f&dname=%s&appname=%s",
                        lat, lon, n, context.getPackageName());
            }
        } catch (java.io.UnsupportedEncodingException ignored) {
        }
        return null;
    }

    /**
     * The navigation app's own search result list for the words (touch mode). Naver's /search is
     * documented; Tmap has no published search scheme, tmap://search?name= is a best guess.
     */
    static String searchUrl(Context context, int navApp, String query) {
        try {
            String q = URLEncoder.encode(query == null ? "" : query.trim(), "UTF-8").replace("+", "%20");
            if (navApp == 1) return "tmap://search?name=" + q;
            if (navApp == 2) return "nmap://search?query=" + q + "&appname=" + context.getPackageName();
        } catch (java.io.UnsupportedEncodingException ignored) {
        }
        return null;
    }

    static String openSearch(Context context, int navApp, String query) {
        String url = searchUrl(context, navApp, query);
        if (url == null) return "이 내비는 검색 목록 열기를 지원하지 않음";
        return start(url, navApp);
    }

    /**
     * Starts guidance in the selected app with root am start (the HUD service is in the
     * background, like HudService.launchNavApp). Returns null on success, else a short reason.
     */
    static String launch(Context context, int navApp, String name, double lat, double lon) {
        String url = url(context, navApp, name, lat, lon);
        if (url == null) return "이 내비는 목적지 바로 안내를 지원하지 않음";
        return start(url, navApp);
    }

    private static String start(String url, int navApp) {
        // URL-encoded: only [A-Za-z0-9%._~:/?&=-] remain, so single quotes are safe for the shell.
        String cmd = "am start --display 0 -a android.intent.action.VIEW -d '" + url + "' -p "
                + VoiceAssistant.navPackage(navApp);
        try {
            Process p = Runtime.getRuntime().exec(new String[] {"su", "-c", cmd});
            String out = readAll(p.getInputStream()) + readAll(p.getErrorStream());
            int code = p.waitFor();
            if (code != 0 || out.contains("Error")) return "내비 실행 실패";
            return null;
        } catch (Exception e) {
            return "내비 실행 실패(루트 권한 확인)";
        }
    }

    private static String readAll(InputStream in) throws java.io.IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int n;
        while ((n = in.read(chunk)) > 0) buffer.write(chunk, 0, n);
        in.close();
        return new String(buffer.toByteArray(), StandardCharsets.UTF_8);
    }
}
