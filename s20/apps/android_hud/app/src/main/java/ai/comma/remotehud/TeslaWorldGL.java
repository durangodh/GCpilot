package ai.comma.remotehud;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.RectF;
import android.opengl.EGL14;
import android.opengl.EGLConfig;
import android.opengl.EGLContext;
import android.opengl.EGLDisplay;
import android.opengl.EGLSurface;
import android.opengl.GLES20;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.util.ArrayList;

/**
 * 테슬라모드의 3D 도로 화면: 내 차 뒤 위에서 보는 카메라, 모델의 차선·도로 끝·주행 경로, 앞차.
 *
 * 젯슨이 있으면 카메라로 찾은 주변 차·트럭·오토바이·사람도 그린다(s20/hud/cars_link.py 의 "cars").
 * 횡단보도·정지선·화살표와 횡단보도 예고 마름모, 빗금 친 안전지대는 젯슨이 노면에서 읽은 것이고(s20/hud/marks_link.py 의
 * "marks"), 분홍·초록 유도선도 그렇다("guides"). 차선이 노란색인지, 두 줄인지도 젯슨이 알려 준다("paint").
 * 선 위에 선 차단봉도 그린다("posts"). 옆으로 갈라지는 길도 젯슨이 알려 준다("sides").
 * 차 모양(assets/tesla_car.bin, tesla_clay.bin)과 빛 반사(assets/tesla_env.bin)는 미리 구워 둔 것이고, 도로는 매
 * 프레임 S20 이 보낸 모델 값으로 만든다. 좌표는 오른쪽 +x, 위 +y, 앞 -z (m), 원점은 S20 카메라 아래 바닥.
 * 렌더 스레드에서만 쓴다. 실패하면 draw 가 false 를 돌려주고, 부르는 쪽이 G80모드로 그린다.
 */
final class TeslaWorldGL {
    private static final String TAG = "TeslaWorldGL";
    /** 화면(1920x720)에서 3D 가 차지하는 칸. 양옆은 TeslaView 가 바탕색으로 흐린다. */
    static final int LEFT = 500, WIDTH = 900, HEIGHT = 720;
    private static final int SCREEN_W = 1920;
    static final int BACKGROUND = 0xFF04060A, DAY_BACKGROUND = 0xFFDEE3E7;   // 낮 바탕은 RGB565 에 그대로 있는 색: 3D 칸과 이어진 데가 안 보이게

    private static final float CAR_LENGTH = 4.99f;
    private static final float FRONT_X = 1.6f;            // 카메라에서 앞범퍼까지
    private static final double TAN_HALF_FOV = Math.tan(Math.toRadians(19d));
    private static final float SCREEN_DY = 54f;           // 그림 전체를 아래로
    private static final float NEAR = 4f, FAR = 300f;
    private static final int GL_MAX_FAILURES = 5;
    private static final long GL_RETRY_MS = 2000L;
    private static final long LEAD_HOLD_MS = 800L;
    /** 3D 를 잠깐 못 그려도 이만큼은 마지막 그림을 둔다(빈 화면으로 깜박이지 않게). */
    private static final long FRAME_HOLD_MS = 3000L;
    private static final long LANE_CHANGE_HOLD_MS = 1200L;

    private final Context context;
    private EGLDisplay display = EGL14.EGL_NO_DISPLAY;
    private EGLContext gl = EGL14.EGL_NO_CONTEXT;
    private EGLSurface surface = EGL14.EGL_NO_SURFACE;
    private int flatProgram, carProgram, clayProgram, shadowProgram, glowProgram, markProgram;
    private final int[] envTextures = new int[3];
    private final float[] envRange = new float[3];
    private final Shape[] shapes = new Shape[4];
    private Shape own;
    private int failures;
    private long retryAt;

    private final ByteBuffer pixels = ByteBuffer.allocateDirect(WIDTH * HEIGHT * 4).order(ByteOrder.nativeOrder());
    private final Bitmap frame = Bitmap.createBitmap(WIDTH, HEIGHT, Bitmap.Config.ARGB_8888);
    private boolean frameReady;
    private long lastT = Long.MIN_VALUE;
    private int lastKey;

    // ── 매 프레임 이어지는 값 ─────────────────────────────────────────────
    private final Curve[] lanes = {new Curve(), new Curve(), new Curve(), new Curve()};
    private final Curve[] edges = {new Curve(), new Curve()};
    private final Curve path = new Curve();
    // 모델은 흐린 선과 도로 끝을 1분에 수십 번 봤다 놓쳤다 한다. 그대로 켜고 끄면 화면이 깜박이므로
    // 보이는 정도(0~1)와 점선 여부를 시간에 걸쳐 바꾼다.
    private final float[] laneSeen = new float[4], laneDash = new float[4];
    private final boolean[] dashed = new boolean[4];
    private final float[] edgeSeen = new float[2], edgeSure = new float[2];
    private float pathEnd;
    private long drawnAt;
    private final Lead[] leads = {new Lead(), new Lead()};
    private final ArrayList<Other> others = new ArrayList<>();
    private float azimuth, elevation = 13f, distance = 20.5f, bend, far = 120f;
    private double travelled;
    private int laneChange;
    private long laneChangeAt;
    private final float[] viewProjection = new float[16];
    private final float[] eye = new float[3];

    /** 모양 번호. tesla_clay.bin 의 순서. */
    private static final int CAR = 0, TRUCK = 1, MOTORCYCLE = 2, PERSON = 3;
    /** 모양마다 길이, 지붕 높이, 그림자의 반너비와 반길이 (m) */
    private static final float[][] SHAPE_SIZE = {{4.1f, 1.45f, 1.5f, 2.75f}, {5f, 2.8f, 1.9f, 3.4f},
            {1.97f, 1.7f, 0.75f, 1.6f}, {0.26f, 1.74f, 0.55f, 0.55f}};

    private static final class Shape {
        int vertices, indices, count;
        float unit;
        int[] ranges;
    }

    /** 카메라가 찾은 주변 차나 사람 하나. x 는 카메라에서 가까운 쪽 끝까지, y 는 오른쪽 +. */
    private static final class Other {
        int id, kind;
        float x, y, heading, speed, strength;   // strength: 0 안 보임 ~ 1 다 보임
        long born, seen;
        boolean told;                           // 이번 묶음에 들어 있었나
        // 내 차가 서 있을 때: 서 있는 차는 그 자리에 세워 둔다. meanX, meanY 는 들은 자리의 짧은 평균, wasX, wasY 는 그것의 조금 전 값.
        boolean still;
        float toldX, toldY, meanX, meanY, wasX, wasY, drives, apart;
        // 어느 쪽을 보나(Facing): 길에서 본 옆 자리와 옆으로 가는 빠르기 m/s, 길을 가로지르나와 마주 오나, 그렇게 들은 시간(초)
        float off = Float.NaN, offFor, looksAt, aside, sideFor, parkedFor, alongFor, backFor;
        boolean across, back, faced, odd;
        int side = 1;
        long checked;
        int nextKind;
        long kindSince;
    }

    /** 노면의 분홍·초록 유도선 하나. y 는 내 차로 가운데에서 왼쪽 +, 17 m 앞에서. lean 은 1 m 앞으로 갈 때 더 왼쪽으로 가는 만큼. */
    private static final class Guide {
        boolean pink, told;
        float y, lean, from, strength;          // from: 차에서 얼마 앞부터 있나. 지나온 만큼 뒤로 늘어난다
        long born, seen;
    }

    /** 선마다 젯슨이 본 칠. 빈 글자는 모름. yellow, two: 0~1 로 서서히 바뀐다. */
    private final String[] stripes = {"", "", "", ""};
    private final boolean[] paintYellow = new boolean[4];
    private final float[] yellow = new float[4], two = new float[4], mixed = new float[3];
    private final long[] paintSeen = new long[4];
    private long lanesMovedAt = -PAINT_LATE_MS;
    private static final long PAINT_HOLD_MS = 2500L, PAINT_LATE_MS = 1200L;

    private static final int GUIDES_MAX = 3;
    private static final long GUIDE_WAIT_MS = 300L, GUIDE_HOLD_MS = 900L;
    private static final float GUIDE_AT = 17f, GUIDE_FROM = 6f, GUIDE_FAR = 50f, GUIDE_HALF = 0.26f;
    private final ArrayList<Guide> guides = new ArrayList<>();
    /** 차로 번호가 밀린 뒤 이만큼은 젯슨의 답이 아직 옛 차로 기준일 수 있다. */
    private static final long GUIDE_LATE_MS = 2500L;
    private long guidesMovedAt = -GUIDE_LATE_MS;
    private float guidesMoved;

    private static final int OTHERS_MAX = 16;
    /** 잠깐 잘못 본 것은 그리지 않는다. */
    private static final long OTHER_WAIT_MS = 300L;
    private static final long OTHER_HOLD_MS = 450L;
    private static final float OTHER_FAR = 95f;

    private static final class Lead {
        boolean shown;
        int kind = CAR, nextKind = CAR;
        long kindSince;
        float d, y, accel;
        int speed;
        long seen;
    }

    TeslaWorldGL(Context context) {
        this.context = context;
    }

    /** 영구 실패: 부르는 쪽은 계속 G80모드로 그린다. */
    boolean failed() {
        return failures >= GL_MAX_FAILURES;
    }

    /** 장면을 frame() 에 그린다. false: 이번에는 그릴 수 없다. */
    boolean draw(JSONObject s, boolean enabled) {
        if (failed()) return false;
        if (SystemClock.elapsedRealtime() < retryAt) return held();
        try {
            long t = s.optLong("t", 0L);
            int key = (enabled ? 1 : 0) | (s.optBoolean("leftBlinker") ? 2 : 0) | (s.optBoolean("rightBlinker") ? 4 : 0);
            if (frameReady && t == lastT && key == lastKey) return true;
            if (!update(s, t, enabled)) return held();
            ensureGl();
            render(s, enabled);
            lastT = t;
            lastKey = key;
            frameReady = true;
            failures = 0;
            drawnAt = SystemClock.elapsedRealtime();
            return true;
        } catch (Throwable error) {
            Log.e(TAG, "render", error);
            HudDiagnostics.log("tesla-gl " + error);
            failures++;
            retryAt = SystemClock.elapsedRealtime() + GL_RETRY_MS;
            release();
            return held();
        }
    }

    private boolean held() {
        return drawnAt != 0L && SystemClock.elapsedRealtime() - drawnAt < FRAME_HOLD_MS;
    }

    Bitmap frame() {
        return frame;
    }

    /** x m 앞 신호등이 걸린 자리(우리 길 가운데 위). 화면에 없으면 false */
    boolean overRoad(float x, float height, float[] out) {
        float middle = laneMiddle(x);
        return project(Float.isNaN(middle) ? path.at(x) : middle, height, -x, out);
    }

    /** 앞차 거리 자리: 차 지붕 바로 위 가운데(화면 좌표). 안 보이면 false. */
    boolean leadLabel(int i, float[] out) {
        Lead lead = leads[i];
        if (!lead.shown || lead.d >= 110f) return false;
        return project(lead.y, SHAPE_SIZE[lead.kind][1] + 0.3f, leadZ(i), out);
    }

    float leadDistance(int i) {
        return leads[i].d;
    }

    int leadSpeed(int i) {
        return leads[i].speed;
    }

    /** 내 차를 3D 로 그리지 않는다: 부르는 쪽이 egoRear 자리에 G80모드의 차 그림을 얹는다. 그림자와 바닥의 빛은 남는다. */
    boolean egoPicture;
    private static final float PICTURE_TURN = 0.4f;

    /** 내 차 뒷바퀴가 바닥에 닿는 줄: {가운데 x, y, 폭}. 화면 좌표. */
    boolean egoRear(float[] out) {
        float[] left = new float[2], right = new float[2], front = new float[2];
        float z = CAR_LENGTH - FRONT_X - 0.35f;
        if (!project(-0.93f, 0f, z, left) || !project(0.93f, 0f, z, right) || !project(0f, 0f, -FRONT_X, front)) return false;
        // 카메라가 옆으로 돌면 차의 앞뒤가 옆으로 벌어진다: 그 가운데에 세운다
        out[0] = (left[0] + right[0]) / 4f + front[0] / 2f;
        out[1] = (left[1] + right[1]) / 2f;
        out[2] = Math.abs(right[0] - left[0]);
        return true;
    }

    /** 내 차가 화면에서 차지하는 네모(사각지대 표시용). */
    void egoBounds(RectF out) {
        float[] p = new float[2];
        out.set(1e6f, 1e6f, -1e6f, -1e6f);
        for (int i = 0; i < 8; i++) {
            if (project((i & 1) == 0 ? -0.95f : 0.95f, (i & 2) == 0 ? 0f : 1.45f,
                    (i & 4) == 0 ? -FRONT_X : CAR_LENGTH - FRONT_X, p)) {
                out.set(Math.min(out.left, p[0]), Math.min(out.top, p[1]), Math.max(out.right, p[0]), Math.max(out.bottom, p[1]));
            }
        }
    }

    // ── 장면 계산 ────────────────────────────────────────────────────────

    private boolean update(JSONObject s, long t, boolean enabled) {
        float dt = lastT == Long.MIN_VALUE || t < lastT || t - lastT > 1000L ? 0f : (t - lastT) / 1000f;
        boolean fresh = lastT == Long.MIN_VALUE || t < lastT || t - lastT > 1000L;
        JSONArray rawPath = s.optJSONArray("path");
        if (rawPath == null || rawPath.length() < 6) return false;
        float k = fresh ? 1f : dt / (0.25f + dt);

        // 차로를 바꾸는 순간에는 모델의 차선 번호가 한 칸 밀린다: 그때는 섞지 않고 바로 옮긴다.
        JSONArray rawLanes = s.optJSONArray("lanes");
        Curve next = new Curve();
        boolean jump = fresh;
        if (rawLanes != null && rawLanes.length() > 1 && next.read(line(rawLanes, 1)) && lanes[1].n > 0) {
            float moved = next.y[0] - lanes[1].y[0];
            if (!fresh && Math.abs(moved) > 1.4f) {
                jump = true;
                shiftLanes(moved < 0f ? 1 : -1);
                for (Guide one : guides) one.y += moved;   // 유도선은 도로에 그대로 있다
                guidesMoved = moved;
                guidesMovedAt = SystemClock.elapsedRealtime();
            }
        }
        for (int i = 0; i < 4; i++) {
            JSONObject lane = rawLanes == null ? null : rawLanes.optJSONObject(i);
            boolean ok = lane != null && next.read(lane.optJSONArray("p"));
            if (ok) lanes[i].blend(next, jump ? 1f : k);
            float p = ok ? (float) lane.optDouble("c", 0d) : 0f;
            if (laneChange != 0 && ok && Math.abs(next.y[0]) < 5.5f) p = Math.max(p, 0.15f);   // 넘는 동안 모델이 선을 놓친다
            laneSeen[i] = toward(laneSeen[i], p, fresh ? 0f : p > laneSeen[i] ? 0.4f : 0.9f, dt);
        }
        // 보내는 쪽은 자신도 1 - std 를 준다. 못 쓰는 줄은 빠지므로 왼쪽·오른쪽은 위치로 가른다.
        float[] sure = new float[2];
        JSONArray rawEdges = s.optJSONArray("edges");
        for (int i = 0; rawEdges != null && i < rawEdges.length() && i < 2; i++) {
            JSONObject edge = rawEdges.optJSONObject(i);
            if (edge == null || !next.read(edge.optJSONArray("p"))) continue;
            int side = next.y[0] < 0f ? 0 : 1;
            float c = (float) edge.optDouble("c", 0d);
            if (c <= 0.02f) continue;
            edges[side].blend(next, edgeSeen[side] > 0.05f ? k : 1f);
            sure[side] = c;
        }
        for (int i = 0; i < 2; i++) {
            edgeSeen[i] = toward(edgeSeen[i], sure[i] > 0f ? 1f : 0f, fresh ? 0f : 0.8f, dt);
            if (sure[i] > 0f) edgeSure[i] = toward(edgeSure[i], sure[i], fresh ? 0f : 0.8f, dt);
        }
        for (int i = 0; i < 4; i++) {
            if (lanes[i].n == 0) continue;
            laneDash[i] = toward(laneDash[i], laneBeyond(i) ? 1f : 0f, fresh ? 0f : 1.2f, dt);
            dashed[i] = laneDash[i] > (dashed[i] ? 0.2f : 0.8f);
        }
        if (!next.read(rawPath)) return false;
        path.blend(next, k);

        // 차 뒤쪽 선도 커브를 따라 굽게 한다.
        path.back = 0f;
        float back = clamp((path.at(22f) - path.at(0f)) / 484f, -0.012f, 0.012f);
        path.back = back;
        for (Curve c : lanes) c.back = back;
        for (Curve c : edges) c.back = back;

        int speed = s.optInt("speed", 0);
        // 점선 한 주기는 12.5 m: 한 장에 많이 건너뛰면 흐르지 않고 깜박여 보인다. 그래서 한 장에 1.5 m 까지만.
        travelled += Math.min(1.5f, speed / 3.6f * dt);
        readLead(leads[0], s.optJSONObject("lead"), speed, dt, fresh);
        readLead(leads[1], s.optJSONObject("lead2"), speed, dt, fresh);
        if (leads[1].shown && leads[0].shown && Math.abs(leads[1].d - leads[0].d) < 4f) leads[1].shown = false;
        readOthers(s.optJSONArray("cars"), speed, dt, fresh);
        readGuides(s.optJSONArray("guides"), speed, dt, fresh);
        readPaint(s.optJSONArray("paint"), dt, fresh);
        readPosts(s.optJSONArray("posts"), speed, dt, fresh);
        for (int i = 0; i < 2; i++) {
            blindSpot[i] = toward(blindSpot[i], s.optBoolean(i == 0 ? "leftBsd" : "rightBsd") ? 1f : 0f, fresh ? 0f : 0.12f, dt);
            blindUrgent[i] = toward(blindUrgent[i], s.optBoolean(i == 0 ? "leftBlinker" : "rightBlinker") ? 1f : 0f, fresh ? 0f : 0.12f, dt);
        }

        // 카메라: 차선변경은 옆으로 돌아 보고, 커브는 안쪽을 본다.
        long now = SystemClock.elapsedRealtime();
        boolean left = s.optBoolean("leftBlinker"), right = s.optBoolean("rightBlinker");
        if (enabled && speed >= 30 && left != right) {
            laneChange = left ? -1 : 1;
            laneChangeAt = now;
        } else if (now - laneChangeAt > LANE_CHANGE_HOLD_MS || !enabled) {
            laneChange = 0;
        }
        float ahead = path.at(45f);
        float wantAz = laneChange != 0 ? -laneChange * 17f : speed < 4 ? 0f : clamp(-ahead * 1.4f, -13f, 13f);
        if (egoPicture) wantAz *= PICTURE_TURN;   // 뒤에서 본 그림은 옆에서 본 모습이 없다
        float ck = fresh ? 1f : dt / (0.9f + dt);
        azimuth += (wantAz - azimuth) * ck;
        elevation += ((laneChange != 0 ? 14.5f : 13f) - elevation) * ck;
        distance += ((laneChange != 0 ? 19f : 20.5f) - distance) * ck;
        bend += (ahead - bend) * ck;

        // 먼 곳에서 경로와 도로가 서로 안 맞기 시작하면 거기까지만 그린다.
        float reach = 120f;
        for (float x = 20f; x < 120f; x += 2f) {
            float y = path.at(x);
            if (y < edgeAt(0, x) + 0.6f || y > edgeAt(1, x) - 0.6f) {
                reach = Math.max(42f, x * 1.25f);
                break;
            }
        }
        far += (reach - far) * (fresh ? 1f : dt / (1.5f + dt));
        float gap = leads[0].shown ? leads[0].d + 1.2f - 1.5f : 200f;
        float end = Math.min(gap, speed < 2 ? 12f : Math.min(far * 0.7f, Math.max(18f, speed)));
        // 앞차에 다가갈 때는 바로 줄이고, 늘어날 때는 서서히.
        pathEnd = end < pathEnd ? end : toward(pathEnd, end, fresh ? 0f : 0.5f, dt);
        return true;
    }

    private static float toward(float now, float to, float seconds, float dt) {
        return now + (to - now) * (seconds <= 0f ? 1f : dt / (seconds + dt));
    }

    /** 차로를 옮겨 번호가 밀리면(1: 오른쪽으로 한 칸) 선마다 쌓아 둔 상태도 같이 옮긴다. */
    private void shiftLanes(int by) {
        lanesMovedAt = SystemClock.elapsedRealtime();
        for (int n = 0; n < 3; n++) {
            int to = by > 0 ? 3 - n : n, from = to - by;
            laneSeen[to] = laneSeen[from];
            laneDash[to] = laneDash[from];
            dashed[to] = dashed[from];
            stripes[to] = stripes[from];
            yellow[to] = yellow[from];
            two[to] = two[from];
            paintSeen[to] = paintSeen[from];
            paintYellow[to] = paintYellow[from];
        }
        PostRow last = postRows[by > 0 ? 3 : 0];
        for (int n = 0; n < 3; n++) {
            int to = by > 0 ? 3 - n : n;
            postRows[to] = postRows[to - by];
        }
        last.clear();
        postRows[by > 0 ? 0 : 3] = last;
        postRows[4].clear();
        postRows[5].clear();
        int empty = by > 0 ? 0 : 3;
        laneSeen[empty] = 0f;
        laneDash[empty] = 0f;
        dashed[empty] = false;
        stripes[empty] = "";
        yellow[empty] = two[empty] = 0f;
        paintSeen[empty] = 0L;
    }

    /** 젯슨이 본 차선의 칠: "ss:y" 는 노란 두 줄 실선, "d:w" 는 흰 점선. 못 본 선은 잠시 전 것을 쓰다가 어림으로 돌아간다. */
    private void readPaint(JSONArray list, float dt, boolean fresh) {
        long now = SystemClock.elapsedRealtime();
        for (int i = 0; i < 4; i++) {
            String told = list == null || list.isNull(i) || now - lanesMovedAt < PAINT_LATE_MS ? "" : list.optString(i);
            int cut = told.indexOf(':');
            if (cut == 1 || cut == 2) {
                stripes[i] = told.substring(0, cut);
                paintYellow[i] = told.endsWith(":y");
                paintSeen[i] = now;
            } else if (fresh || now - paintSeen[i] > PAINT_HOLD_MS) {
                stripes[i] = "";
            }
            boolean known = !stripes[i].isEmpty();
            yellow[i] = toward(yellow[i], known && paintYellow[i] ? 1f : 0f, fresh ? 0f : 0.3f, dt);
            two[i] = toward(two[i], stripes[i].length() == 2 ? 1f : 0f, fresh ? 0f : 0.3f, dt);
        }
    }

    /** 차선 하나. 두 줄이면 나란히 둘로 그린다. */
    private void laneLine(int i, float strength) {
        float[] color = LANE;
        if (yellow[i] > 0.01f) {
            color = mixed;
            for (int k = 0; k < 3; k++) mixed[k] = LANE[k] + (MARK_YELLOW[k] - LANE[k]) * yellow[i];
        }
        String s = stripes[i];
        boolean left = s.isEmpty() ? dashed[i] : s.charAt(0) == 'd', right = s.length() == 2 ? s.charAt(1) == 'd' : left;
        if (two[i] < 0.02f) {
            ribbon(lanes[i], 0f, -13f, 115f, 0.085f, color, strength, far * 0.97f, left, laneGaps[i]);
            return;
        }
        float apart = 0.16f * two[i], half = 0.085f - 0.015f * two[i];
        ribbon(lanes[i], -apart, -13f, 115f, half, color, strength, far * 0.97f, left, laneGaps[i]);
        ribbon(lanes[i], apart, -13f, 115f, half, color, strength, far * 0.97f, right, laneGaps[i]);
    }

    private static JSONArray line(JSONArray lines, int i) {
        JSONObject o = lines.optJSONObject(i);
        return o == null ? null : o.optJSONArray("p");
    }

    private static void readLead(Lead lead, JSONObject o, int speed, float dt, boolean fresh) {
        long now = SystemClock.elapsedRealtime();
        if (o == null) {
            if (now - lead.seen > LEAD_HOLD_MS) lead.shown = false;
            return;
        }
        float d = (float) o.optDouble("d", 0d), y = -(float) o.optDouble("y", 0d);
        float k = fresh || !lead.shown || Math.abs(d - lead.d) > 4f ? 1f : dt / (0.15f + dt);
        lead.d += (d - lead.d) * k;
        lead.y += (y - lead.y) * k;
        lead.speed = Math.max(0, Math.round(speed + (float) o.optDouble("v", 0d)));
        lead.accel = (float) o.optDouble("a", 0d);
        // 카메라가 알려준 모양. 한 번 잘못 본 것으로 바뀌지 않게 0.6초 이어질 때만 바꾼다.
        if (!lead.shown) lead.kind = lead.nextKind = CAR;
        if (o.has("k")) {
            int kind = kindOf(o.optString("k"));
            if (kind != lead.nextKind) {
                lead.nextKind = kind;
                lead.kindSince = now;
            } else if (now - lead.kindSince > 600L) {
                lead.kind = kind;
            }
        }
        lead.shown = true;
        lead.seen = now;
    }

    private static int kindOf(String k) {
        return "t".equals(k) ? TRUCK : "m".equals(k) ? MOTORCYCLE : "p".equals(k) ? PERSON : CAR;
    }

    private static final long STILL_CHECK_MS = 500L, STILL_HOLD_MS = 2500L;
    private static final float STILL_SPEED = 6f;   // km/h

    /** 카메라로 잰 자리가 이만큼 달라져도 움직인 것으로 보지 않는다: 멀고 가까움은 크게, 보는 방향의 옆으로는 조금만 흔들린다. 1 이면 딱 그만큼. */
    private static float moved(float fromX, float fromY, float x, float y) {
        float deep = Math.abs(x - fromX) / (1.2f + 0.09f * Math.max(0f, fromX));
        float aside = Math.abs(y - fromY * Math.max(x, 1f) / Math.max(fromX, 1f)) / (0.4f + 0.02f * Math.abs(fromX) + 0.03f * Math.abs(fromY));
        return Math.max(deep, aside);
    }

    /** 내 차가 서 있을 때 그 차도 서 있나. 정말 움직였을 때만 풀리고, 멈추면 다시 선다. */
    private static void settle(Other one, float dt, long now) {
        float k = dt / (0.35f + dt);
        one.meanX += (one.toldX - one.meanX) * k;
        one.meanY += (one.toldY - one.meanY) * k;
        one.drives = Math.abs(one.speed) > STILL_SPEED ? one.drives + dt : 0f;
        if (one.still) {
            float far = moved(one.wasX, one.wasY, one.meanX, one.meanY);
            one.apart = far > 0.6f ? one.apart + dt : 0f;
            if (far > 1f || far > 0.4f && one.drives > 0.3f || one.apart > 1.5f) {
                one.apart = 0f;
                one.still = false;
                one.checked = now;
                one.wasX = one.meanX;
                one.wasY = one.meanY;
            }
        } else if (now - one.checked >= STILL_CHECK_MS) {
            one.still = moved(one.wasX, one.wasY, one.meanX, one.meanY) < 0.5f && one.drives == 0f;
            one.checked = now;
            one.wasX = one.meanX;
            one.wasY = one.meanY;
        }
    }

    private void readOthers(JSONArray cars, int speed, float dt, boolean fresh) {
        long now = SystemClock.elapsedRealtime();
        if (fresh) others.clear();
        for (Other one : others) {
            one.told = false;
            if (speed != 0) one.still = false;
        }
        for (int i = 0; cars != null && i < cars.length() && i < OTHERS_MAX; i++) {
            JSONObject o = cars.optJSONObject(i);
            if (o == null) continue;
            float x = (float) o.optDouble("x", Double.NaN), y = -(float) o.optDouble("y", Double.NaN);
            if (Float.isNaN(x) || Float.isNaN(y) || x > OTHER_FAR || Math.abs(y) > 30f) continue;
            int id = o.optInt("i"), kind = kindOf(o.optString("k"));
            float heading = (float) o.optDouble("h", 0d);
            Other one = null;
            for (Other known : others) if (known.id == id) one = known;
            if (one == null) one = again(cars, x, y);
            if (one == null) {
                one = new Other();
                one.born = one.checked = now;
                one.x = one.meanX = one.wasX = x;
                one.y = one.meanY = one.wasY = y;
                one.heading = kind == PERSON ? heading : 0f;
                one.kind = one.nextKind = kind;
                others.add(one);
            }
            one.id = id;
            one.speed = (float) o.optDouble("v", 0d);
            // 한 번 잘못 본 모양으로 바뀌지 않게 이어질 때만 바꾼다
            if (kind != one.nextKind) {
                one.nextKind = kind;
                one.kindSince = now;
            } else if (now - one.kindSince > 600L) {
                one.kind = kind;
            }
            one.toldX = x;
            one.toldY = y;
            if (speed == 0) {
                settle(one, dt, now);
            } else {
                one.meanX = one.wasX = x;
                one.meanY = one.wasY = y;
                one.checked = now;
                one.drives = 0f;
            }
            float want = facing(one, heading, x, y, dt);
            if (one.still) {
                one.x = toward(one.x, one.wasX, 0.4f, dt);
                one.y = toward(one.y, one.wasY, 0.4f, dt);
                if (one.kind != PERSON) turnTo(one, want, dt);   // 서 있는 사람은 돌지 않는다
            } else {
                // 보내는 쪽이 지금 자리로 옮겨 보낸다. 카메라로 잰 거리는 조금씩 흔들리므로 멀수록 천천히 따라간다.
                one.x += drift(one, speed) * dt;
                float k = dt / (0.18f + 0.006f * Math.max(0f, one.x) + dt);
                if (speed == 0 && one.drives == 0f) k = dt / (0.8f + dt);   // 서 있는지 아직 모르는 동안
                if (Math.abs(x - one.x) > 8f + 0.25f * Math.abs(one.x)) k = 1f;
                one.x += (x - one.x) * k;
                one.y += (y - one.y) * k;
                turnTo(one, want, dt);
            }
            one.told = true;
            one.seen = now;
        }
        for (int i = others.size() - 1; i >= 0; i--) {
            Other one = others.get(i);
            if (!one.told && !one.still) one.x += drift(one, speed) * dt;
            long hold = one.still ? STILL_HOLD_MS : OTHER_HOLD_MS;
            boolean shows = now - one.born >= OTHER_WAIT_MS && now - one.seen < hold && !underLead(one) && !ghostAcross(one) && !(one.x < 4.5f && Math.abs(one.y) < 1.2f);
            one.strength = clamp(one.strength + (shows ? dt / 0.3f : -dt / 0.35f), 0f, 1f);
            if (!shows && one.strength <= 0f && now - one.seen >= hold) others.remove(i);
        }
    }

    private static final float FACE_ACROSS_S = 0.6f, FACE_PARKED_S = 2f, FACE_ALONG_S = 1f, FACE_BACK_S = 0.5f, FACE_LOOKS_S = 2f;
    private static final float FACE_ACROSS = 1.5f, FACE_DRIVES = 12f;   // m/s, km/h

    /** 내 차로 가운데의 옆 자리. 선이 안 보이면 NaN */
    private float laneMiddle(float x) {
        boolean left = laneSeen[1] > 0.2f && lanes[1].n > 0, right = laneSeen[2] > 0.2f && lanes[2].n > 0;
        if (left && right) return (lanes[1].at(x) + lanes[2].at(x)) / 2f;
        return left ? lanes[1].at(x) + 1.7f : right ? lanes[2].at(x) - 1.7f : Float.NaN;
    }

    /** 그 자리가 누구 쪽 길인가. 1 우리 쪽, -1 마주 오는 쪽, 0 모름 */
    private int roadSide(float x, float y, float middle) {
        float room = 0.6f + 0.02f * Math.max(0f, x);
        for (int i = 1; i >= 0; i--) {
            if (yellow[i] < 0.5f || laneSeen[i] < 0.1f || lanes[i].n == 0) continue;
            float off = y - lanes[i].at(x);
            return off < -room ? -1 : off > room ? 1 : 0;
        }
        return Float.isNaN(middle) ? 0 : y - middle < -8f ? -1 : y - middle > -1.5f ? 1 : 0;
    }

    /**
     * 차가 어느 쪽을 보게 그릴지. 카메라 한 장으로는 자주 헷갈리므로 들은 대로 바로 돌리지 않는다:
     * 정말 옆으로 가는 것이 이어질 때만 가로로, 마주 달리는 것이 이어질 때만 뒤집는다. told: 0 우리 방향, 180 반대, 90과 -90 가로.
     */
    private float facing(Other one, float told, float x, float y, float dt) {
        if (one.kind == PERSON) {                   // 사람도 좌우가 바뀐 것이 이어질 때만 돌아선다
            if (!one.faced || Math.abs(((told - one.looksAt) % 360f + 540f) % 360f - 180f) < 1f) {
                if (!one.faced) one.looksAt = told;
                one.faced = true;
                one.backFor = 0f;
            } else if ((one.backFor += dt) > FACE_ALONG_S) {
                one.looksAt = told;
                one.backFor = 0f;
            }
            return one.looksAt;
        }
        float middle = laneMiddle(x), off = Float.isNaN(middle) ? y : y - middle;
        // 젯슨은 1초에 네댓 번만 본다: 자리가 바뀔 때마다 그동안 걸린 시간으로 잰다
        float step = off - one.off;
        one.offFor += dt;
        if (!(Math.abs(step) < 2.2f)) {                   // 이렇게 뛰면 선의 번호가 바뀐 것이다
            one.off = off;
            one.offFor = 0f;
        } else if (Math.abs(step) > 0.02f && one.offFor > 0f || one.offFor > 0.6f) {
            one.aside += (step / one.offFor - one.aside) * one.offFor / (0.5f + one.offFor);
            one.off = off;
            one.offFor = 0f;
        }
        boolean looks = Math.abs(Math.abs(told) - 90f) < 1f;
        boolean goes = Math.abs(one.aside) > FACE_ACROSS + 0.02f * Math.max(0f, x) && Math.abs(one.aside) > 0.7f * Math.abs(one.speed) / 3.6f;
        boolean outside = edgeSeen[0] > 0.5f && y < edgeAt(0, x) - 0.5f || edgeSeen[1] > 0.5f && y > edgeAt(1, x) + 0.5f;
        one.odd = looks && !goes;
        if (!one.across) {
            one.sideFor = looks && goes ? one.sideFor + dt : 0f;
            one.parkedFor = looks && outside ? one.parkedFor + dt : 0f;
            one.alongFor = 0f;
            if (one.sideFor > FACE_ACROSS_S || one.parkedFor > FACE_PARKED_S) {
                one.across = true;
                one.side = one.sideFor > FACE_ACROSS_S ? (one.aside > 0f ? 1 : -1) : told > 0f ? 1 : -1;
            }
        } else {
            one.alongFor = looks && (goes || outside || one.still) ? 0f : one.alongFor + dt;
            if (one.alongFor > FACE_ALONG_S) {
                one.across = false;
                one.sideFor = one.parkedFor = 0f;
            }
        }
        int road = roadSide(x, y, middle);
        boolean drives = Math.abs(one.speed) > FACE_DRIVES;
        boolean back = drives ? one.speed < 0f : looks ? one.back : Math.abs(told) > 90f;
        if (!one.faced) {
            one.back = drives ? back : road == 0 ? back : road < 0;
            one.faced = true;
        } else if (back == one.back) {
            one.backFor = 0f;
        } else {
            one.backFor += dt;
            if (one.backFor > (drives && road != (back ? 1 : -1) ? FACE_BACK_S : FACE_LOOKS_S)) {
                one.back = back;
                one.backFor = 0f;
            }
        }
        return one.across ? 90f * one.side : one.back ? 180f : 0f;
    }

    /** 차는 제자리에서 돌지 못한다. 앞뒤가 바뀐 것은 도는 것이 아니라 잘못 알았던 것이라 바로 고친다. */
    private static void turnTo(Other one, float want, float dt) {
        float turn = ((want - one.heading) % 360f + 540f) % 360f - 180f;
        if (one.kind == PERSON) {
            one.heading += turn * dt / (0.35f + dt);
        } else if (one.strength <= 0f || Math.abs(turn) > 130f) {
            one.heading = want;
        } else {
            float most = Math.min(60f, 4f + (float) Math.toDegrees(Math.max(Math.abs(one.speed) / 3.6f, Math.abs(one.aside)) / 5.5f));
            if (!one.across) most = Math.max(most, 30f);   // 가로로 잘못 본 것은 오래 비스듬히 두지 않는다
            one.heading += clamp(turn * dt / (0.35f + dt), -most * dt, most * dt);
        }
    }

    /** 레이더가 잡은 앞차와 나 사이, 내 차로를 가로막고 선 것처럼 보이는 차: 그랬으면 레이더가 그 차를 잡았다. */
    private boolean ghostAcross(Other one) {
        if (one.kind == PERSON || !one.odd || !leads[0].shown || one.x > leads[0].d + FRONT_X - 2f || one.x < 0f) return false;
        float middle = laneMiddle(one.x);
        return Math.abs(one.y - (Float.isNaN(middle) ? 0f : middle)) < 3.2f;
    }

    /** m/s. 내 차가 서 있을 때 아주 느린 것은 잰 값이 흔들린 것이다. */
    private static float drift(Other one, int speed) {
        return speed == 0 && Math.abs(one.speed) < STILL_SPEED ? 0f : (one.speed - speed) / 3.6f;
    }

    /** 서 있던 차를 놓쳤다가 새 번호로 다시 찾은 것이면 그 차. */
    private Other again(JSONArray cars, float x, float y) {
        Other best = null;
        float least = 1f;
        for (Other one : others) {
            float far = moved(one.x, one.y, x, y);
            if (!one.still || one.told || far >= least) continue;
            boolean there = false;
            for (int i = 0; i < cars.length() && !there; i++) {
                JSONObject o = cars.optJSONObject(i);
                there = o != null && o.optInt("i") == one.id;
            }
            if (there) continue;
            least = far;
            best = one;
        }
        return best;
    }

    private void readGuides(JSONArray list, int speed, float dt, boolean fresh) {
        long now = SystemClock.elapsedRealtime();
        if (fresh) guides.clear();
        boolean late = now - guidesMovedAt < GUIDE_LATE_MS;
        for (Guide one : guides) one.told = false;
        for (int i = 0; list != null && i < list.length() && i < 8; i++) {
            JSONObject o = list.optJSONObject(i);
            if (o == null) continue;
            float y = (float) o.optDouble("y", Double.NaN), lean = (float) o.optDouble("s", Double.NaN);
            if (Float.isNaN(y) || Float.isNaN(lean) || Math.abs(y) > 8f || Math.abs(lean) > 0.3f || o.optDouble("a", 0d) < 0.3d) continue;
            boolean pink = "p".equals(o.optString("c"));
            Guide best = null;
            for (Guide one : guides) {
                if (!one.told && one.pink == pink && Math.abs(one.y - y) < (best == null ? 1.2f : Math.abs(best.y - y))) best = one;
            }
            if (best == null) {
                boolean old = false;                // 옮기기 전 자리로 온 것
                for (Guide one : guides) old |= late && one.pink == pink && Math.abs(one.y - y - guidesMoved) < 1.2f;
                if (old || guides.size() >= 2 * GUIDES_MAX) continue;
                best = new Guide();
                best.pink = pink;
                best.y = y;
                best.lean = lean;
                best.from = GUIDE_FROM;
                best.born = now;
                guides.add(best);
            }
            best.y = toward(best.y, y, 0.4f, dt);
            best.lean = toward(best.lean, lean, 0.6f, dt);
            best.told = true;
            best.seen = now;
        }
        for (int i = guides.size() - 1; i >= 0; i--) {
            Guide one = guides.get(i);
            one.from = Math.max(-13f, one.from - speed / 3.6f * dt);
            boolean shows = now - one.born >= GUIDE_WAIT_MS && now - one.seen < (late ? GUIDE_LATE_MS : GUIDE_HOLD_MS);
            one.strength = clamp(one.strength + (shows ? dt / 0.4f : -dt / 0.4f), 0f, 1f);
            // 나타나기도 전에 안 보이게 된 것은 바로 잊는다.
            if (one.strength <= 0f && now - one.seen >= (now - one.born < GUIDE_WAIT_MS ? 200L : late ? GUIDE_LATE_MS : GUIDE_HOLD_MS)) guides.remove(i);
        }
    }

    /** 레이더가 이미 앞차로 그리고 있는 차 */
    private boolean underLead(Other one) {
        for (int i = 0; i < 2; i++) {
            if (carShown(i) && one.kind != PERSON && Math.abs(one.x - leads[i].d - FRONT_X) < 3.5f + 0.12f * leads[i].d
                    && Math.abs(one.y - leads[i].y) < 1.5f) return true;
        }
        return false;
    }

    private float edgeAt(int side, float x) {
        Curve lane = lanes[side == 0 ? 0 : 3];
        float other = lane.n > 0 ? lane.at(x) + (side == 0 ? -0.6f : 0.6f) : path.at(x) + (side == 0 ? -5f : 5f);
        if (edges[side].n == 0) return other;
        return other + (edges[side].at(x) - other) * smooth(0.15f, 0.75f, edgeSeen[side]);
    }

    /** 모델의 선 하나: 앞으로 x 에서 옆으로 y(오른쪽 +). 점 사이는 부드러운 곡선으로 잇는다. */
    static final class Curve {
        final float[] x = new float[40], y = new float[40];
        int n;
        float back;   // 차 뒤쪽 굽음

        boolean read(JSONArray p) {
            n = 0;
            if (p == null || p.length() < 6) return false;
            for (int i = 0; i < p.length() && n < x.length; i++) {
                JSONArray q = p.optJSONArray(i);
                if (q == null) continue;
                float px = (float) q.optDouble(0, Double.NaN), py = -(float) q.optDouble(1, Double.NaN);
                if (Float.isNaN(px) || Float.isNaN(py) || n > 0 && px <= x[n - 1]) continue;
                x[n] = px;
                y[n++] = py;
            }
            return n >= 6;
        }

        void blend(Curve to, float k) {
            if (n != to.n) k = 1f;
            for (int i = 0; i < to.n; i++) {
                x[i] = k >= 1f ? to.x[i] : x[i] + (to.x[i] - x[i]) * k;
                y[i] = k >= 1f ? to.y[i] : y[i] + (to.y[i] - y[i]) * k;
            }
            n = to.n;
        }

        float at(float q) {
            if (q <= x[0]) {
                float slope = (y[4] - y[0]) / (x[4] - x[0] + 1e-6f), d = q - x[0];
                return y[0] + slope * d + back * d * d;
            }
            for (int i = 1; i < n; i++) {
                if (q > x[i]) continue;
                int a = Math.max(0, i - 2), b = Math.min(n - 1, i + 1);
                float d = x[i] - x[i - 1], u = (q - x[i - 1]) / d, u2 = u * u, u3 = u2 * u;
                float m1 = (y[i] - y[a]) / (x[i] - x[a]) * d, m2 = (y[b] - y[i - 1]) / (x[b] - x[i - 1]) * d;
                return (2 * u3 - 3 * u2 + 1) * y[i - 1] + (u3 - 2 * u2 + u) * m1 + (-2 * u3 + 3 * u2) * y[i] + (u3 - u2) * m2;
            }
            return y[n - 1];
        }
    }

    // ── 그리기 ───────────────────────────────────────────────────────────

    private final float[] flat = new float[6 * 6 * 300];
    private int flatCount;
    private final FloatBuffer flatBuffer = ByteBuffer.allocateDirect(flat.length * 4)
            .order(ByteOrder.nativeOrder()).asFloatBuffer();

    /** 차례: 바탕, 도로, 땅, 도로 끝, 차선, 경로, 노란 칠, 파란 칠 */
    private static final float[][] NIGHT = {linear(BACKGROUND), linear(0x0B0E14), linear(0x2C313A), linear(0x8E8A84), linear(0xF4F0E8),
            linear(0x1F7DFF), linear(0xF2C14E), linear(0x6FA8FF)};
    private static final float[][] DAY = {linear(DAY_BACKGROUND), linear(0x9BA2AB), linear(0xD0D5DA), linear(0xB7BDC5), linear(0xFFFFFF),
            linear(0x1C74F2), linear(0xFFC634), linear(0x2F6FE0)};
    private boolean day;
    private float[] BG, ROAD, GROUND, EDGE, LANE, PATH, MARK_YELLOW, MARK_BLUE;

    {
        colors(NIGHT);
    }

    private void colors(float[][] set) {
        BG = set[0];
        ROAD = set[1];
        GROUND = set[2];
        EDGE = set[3];
        LANE = set[4];
        PATH = set[5];
        MARK_YELLOW = set[6];
        MARK_BLUE = set[7];
    }

    /** 낮에는 밝은 화면. 바뀌면 다음 draw 에서 새로 그린다. */
    void setDay(boolean on) {
        if (on == day) return;
        day = on;
        colors(on ? DAY : NIGHT);
        lastKey = -1;
    }
    private static final float[] PAINT_EGO = linear(0xE6E9EE), TAIL = linear(0x8C0F12), TAIL_BRAKE = linear(0xFF2A22);
    // tesla_car.bin 의 순서: dark, tire, rim, paint, plate, head, tail, glass
    private static final int HEAD_PART = 5, TAIL_PART = 6;
    private static final float[][] PART_COLOR = {linear(0x0B0C0F), linear(0x111216), linear(0x9AA2AD), PAINT_EGO,
            linear(0xC9CED6), linear(0xDFEAFF), TAIL, linear(0x07090D)};
    /** 금속성, 거칠기, 투명 코팅, 반사 그림(0 선명, 1 흐림, 2 아주 흐림), 코팅 거칠기 */
    private static final float[][] PART_LOOK = {{0f, 0.8f, 0f, 2f, 0f}, {0f, 0.9f, 0f, 2f, 0f}, {0.9f, 0.3f, 0f, 1f, 0f},
            {0.55f, 0.34f, 1f, 1f, 0.12f}, {0f, 0.6f, 0f, 1f, 0f}, {0f, 1f, 0f, 2f, 0f}, {0f, 1f, 0f, 2f, 0f},
            {0.2f, 0.08f, 1f, 0f, 0.045f}};
    /** 내 차가 아닌 것은 모두 매끈한 무광 크림색 모형이다. 밝고 어두움은 모형의 꼭짓점마다 구워져 있다. */
    private static final float[] CLAY = {0xE8 / 255f, 0xDA / 255f, 0xC8 / 255f}, CLAY_DAY = {1.32f, 1.3f, 1.27f};

    private void render(JSONObject s, boolean enabled) {
        if (!EGL14.eglMakeCurrent(display, surface, surface, gl)) throw new IllegalStateException("eglMakeCurrent");
        camera();
        GLES20.glViewport(-LEFT, 0, SCREEN_W, HEIGHT);
        int clear = day ? DAY_BACKGROUND : BACKGROUND;
        GLES20.glClearColor((clear >> 16 & 255) / 255f, (clear >> 8 & 255) / 255f, (clear & 255) / 255f, 1f);
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT | GLES20.GL_DEPTH_BUFFER_BIT);
        GLES20.glDisable(GLES20.GL_DEPTH_TEST);
        GLES20.glDisable(GLES20.GL_BLEND);
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
        GLES20.glUseProgram(flatProgram);
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(flatProgram, "uVp"), 1, false, viewProjection, 0);

        readSides(s.optJSONObject("sides"));
        ground(0);
        ground(1);
        road();
        for (int i = 0; i < 2; i++) {
            if (edgeSeen[i] > 0.02f && edges[i].n > 0) {
                shoulder(i);
                ribbon(edges[i], 0f, -13f, 120f, 0.07f, EDGE,
                        edgeSeen[i] * 0.75f * Math.max(0.35f, 0.4f + edgeSure[i] * 0.6f), far * 0.95f, false, gaps[i]);
            }
        }
        sideRoads();
        for (int i = 0; i < 4; i++) {
            if (lanes[i].n == 0) continue;
            float strength = laneStrength(i);
            if (strength < 0.02f) continue;
            laneLine(i, strength);
        }
        if (enabled) {
drivingPath();
        }
        paintedRoad(s.optJSONArray("marks"));
        blindSpots();
        int speed = s.optInt("speed", 0);

        // 그림자, 그다음 차(먼 차부터가 아니라 깊이로 가린다)
        GLES20.glEnable(GLES20.GL_BLEND);
        GLES20.glBlendFunc(GLES20.GL_SRC_ALPHA, GLES20.GL_ONE_MINUS_SRC_ALPHA);
        float egoZ = CAR_LENGTH / 2f - FRONT_X;
        for (Other one : others) {
            float[] size = SHAPE_SIZE[one.kind];
            double h = Math.toRadians(one.heading);
            float c = (float) Math.abs(Math.cos(h)), n = (float) Math.abs(Math.sin(h));
            shadow(one.y, otherZ(one), size[2] * c + size[3] * n, size[3] * c + size[2] * n, otherStrength(one));
        }
        for (int i = 1; i >= 0; i--) {
            if (carShown(i)) shadow(leads[i].y, leadZ(i), SHAPE_SIZE[leads[i].kind][2], SHAPE_SIZE[leads[i].kind][3], 1f);
        }
        shadow(0f, egoZ, 1.5f, 3.2f, 1f);
        GLES20.glDisable(GLES20.GL_BLEND);
        GLES20.glEnable(GLES20.GL_DEPTH_TEST);
        posts();
        beginClay();
        for (int i = 1; i >= 0; i--) {
            if (!carShown(i)) continue;
            float x = leads[i].d + FRONT_X;
            float turn = (float) -Math.atan((path.at(x + 3f) - path.at(x + 1f)) / 2f);
            clay(leads[i].kind, leads[i].y, leadZ(i), turn, 1f);
        }
        double accel = s.optDouble("accel", 0d);
        boolean braking = s.optBoolean("brakeLights") || speed == 0 || accel < -0.6d;
        others();
        if (!egoPicture) {
            beginCars();
            car(0f, egoZ, 0f, braking);
        }

        // 켜진 브레이크등은 빛이 번진다. 앞차의 빛은 내 차에 가리고(깊이), 서로 더해진다.
        GLES20.glEnable(GLES20.GL_BLEND);
        GLES20.glBlendFunc(GLES20.GL_SRC_ALPHA, GLES20.GL_ONE);
        GLES20.glDepthMask(false);
        for (int i = 1; i >= 0; i--) {
            if (carShown(i) && leads[i].kind == CAR && leadBrakes(i)) brakeGlow(leads[i].y, leadZ(i), SHAPE_SIZE[CAR][0]);
        }
        if (braking && egoPicture) brakeFloor(0f, egoZ, CAR_LENGTH);
        else if (braking) brakeGlow(0f, egoZ, CAR_LENGTH);
        GLES20.glDepthMask(true);
        GLES20.glDisable(GLES20.GL_BLEND);

        pixels.rewind();
        GLES20.glReadPixels(0, 0, WIDTH, HEIGHT, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, pixels);
        int error = GLES20.glGetError();
        if (error != GLES20.GL_NO_ERROR) throw new IllegalStateException("GL error 0x" + Integer.toHexString(error));
        pixels.rewind();
        frame.copyPixelsFromBuffer(pixels);
    }

    /** 선의 밝기: 확률을 따라 이어져 바뀌고, 거의 안 보이는 선은 서서히 사라진다. */
    private float laneStrength(int i) {
        return Math.min(1f, 0.22f + laneSeen[i] * 0.85f) * smooth(0.05f, 0.18f, laneSeen[i]);
    }

    private boolean carShown(int i) {
        return leads[i].shown && leads[i].d < 110f;
    }

    /** 달리다가 줄이는 동안만. 서 있는 차는 모형 그대로 둔다. */
    private boolean leadBrakes(int i) {
        return leads[i].accel < -0.6f && leads[i].speed > 0;
    }

    private float leadZ(int i) {
        return -(leads[i].d + FRONT_X + SHAPE_SIZE[leads[i].kind][0] / 2f);
    }

    /** 가까운 쪽 끝이 x 에 오는 가운데 자리 */
    private static float otherZ(Other one) {
        float[] size = SHAPE_SIZE[one.kind];
        float along = (float) Math.abs(Math.cos(Math.toRadians(one.heading)));
        return -(one.x + (size[0] * along + Math.min(size[0], 2f) * (1f - along)) / 2f);
    }

    /** 새로 나타나고 사라질 때와 아주 멀 때 흐리게. */
    private static float otherStrength(Other one) {
        return one.strength * (1f - 0.8f * smooth(55f, OTHER_FAR, one.x));
    }

    private void others() {
        if (others.isEmpty()) return;
        GLES20.glEnable(GLES20.GL_BLEND);
        GLES20.glBlendFuncSeparate(GLES20.GL_SRC_ALPHA, GLES20.GL_ONE_MINUS_SRC_ALPHA, GLES20.GL_ONE, GLES20.GL_ONE_MINUS_SRC_ALPHA);
        others.sort((a, b) -> Float.compare(b.x, a.x));   // 먼 것부터: 흐린 것 뒤로도 비쳐 보이게
        for (Other one : others) {
            float strength = otherStrength(one);
            if (strength < 0.02f) continue;
            float turn = (float) Math.toRadians(-one.heading);
            if (one.kind != PERSON && Math.abs(one.heading) % 180f < 1f && one.x > 0f) {
                turn -= (float) Math.atan((path.at(one.x + 3f) - path.at(one.x + 1f)) / 2f);   // 도로가 굽은 만큼
            }
            clay(one.kind, one.y, otherZ(one), turn, strength);
        }
        GLES20.glDisable(GLES20.GL_BLEND);
    }

    /**
     * 이 선 바깥에 차로가 또 있는가: 있으면 점선으로 그린다. 모델은 점선·실선을 알려주지 않으므로 어림이다.
     */
    private boolean laneBeyond(int i) {
        float at = lanes[i].at(8f);
        int side = i < 2 ? 0 : 1, outer = i < 2 ? 0 : 3;
        boolean edge = edgeSeen[side] > 0.5f && edges[side].n > 0 && Math.abs(edges[side].at(8f) - at) > 2.6f;
        boolean lane = i != outer && laneSeen[outer] > 0.25f && lanes[outer].n > 0 && Math.abs(lanes[outer].at(8f) - at) > 2.4f;
        return edge || lane;
    }

    private void road() {
        flatCount = 0;
        for (float x = -13f; x <= 130f; x += 1f) {
            float k = (1f - smooth(far * 0.2f, far, x)) * smooth(-13f, -5f, x);
            vertex(edgeAt(0, x), -x, ROAD, k);
            vertex(edgeAt(1, x), -x, ROAD, k);
        }
        flush(GLES20.GL_TRIANGLE_STRIP);
    }

    private static final float[] GROUND_OUT = {0f, 2f, 5f, 9f, 14f, 21f, 30f}, GROUND_LIGHT = {1f, 0.88f, 0.66f, 0.42f, 0.22f, 0.08f, 0f};

    /** 도로 바깥의 땅. 도로 끝에서 가장 밝고 멀어질수록 어두워진다. 앞으로는 도로보다 먼저 사라진다. */
    private void ground(int side) {
        float way = side == 0 ? -1f : 1f;
        for (int i = 1; i < GROUND_OUT.length; i++) {
            flatCount = 0;
            for (float x = -13f; x <= 130f; x += 1f) {
                float y = edgeAt(side, x), k = groundLight(x);
                vertex(y + way * GROUND_OUT[i - 1], -x, GROUND, k * GROUND_LIGHT[i - 1]);
                vertex(y + way * GROUND_OUT[i], -x, GROUND, k * GROUND_LIGHT[i]);
            }
            flush(GLES20.GL_TRIANGLE_STRIP);
        }
    }

    private float groundLight(float x) {
        return (1f - smooth(8f, Math.min(70f, far), x)) * smooth(-13f, -5f, x);
    }

    /** 도로 끝에서 바깥으로 번지며 땅으로 사라지는 은은한 빛 */
    private void shoulder(int side) {
        flatCount = 0;
        float out = side == 0 ? -GROUND_OUT[1] : GROUND_OUT[1];
        for (float x = -13f; x <= 120f; x += 1f) {
            float y = edges[side].at(x), k = (1f - smooth(far * 0.25f, far * 0.95f, x)) * smooth(-13f, -5f, x) * (1f - gaps[side].at(x)), under = groundLight(x);
            vertexOver(y, -x, under, 0.13f * edgeSeen[side] * k);
            vertexOver(y + out, -x, under * GROUND_LIGHT[1], 0f);
        }
        flush(GLES20.GL_TRIANGLE_STRIP);
    }

    /** under 만큼 밝은 땅 위에 EDGE 를 k 만큼 */
    private void vertexOver(float x, float z, float under, float k) {
        flat[flatCount++] = x;
        flat[flatCount++] = 0f;
        flat[flatCount++] = z;
        for (int i = 0; i < 3; i++) {
            float base = BG[i] + (GROUND[i] - BG[i]) * under;
            flat[flatCount++] = base + (EDGE[i] - base) * k;
        }
    }

    /** shift: 선에서 오른쪽으로 옮겨 그리는 만큼 (m). gap: 교차로라 선이 없는 구간, 없으면 null */
    private void ribbon(Curve c, float shift, float from, float to, float half, float[] color, float strength, float fade, boolean dashed, Gap gap) {
        flatCount = 0;
        float px0 = 0f, pz0 = 0f, px1 = 0f, pz1 = 0f, pk = 0f, pr = 0f;
        // 점선 끝이 늘 표본 위에 오게 시작점을 맞춘다. 안 그러면 끝이 0.5 m 씩 떨린다.
        if (dashed) from -= (float) (((from + travelled) % 0.5d + 0.5d) % 0.5d);
        for (float x = from; x <= to; x += 0.5f) {
            float y = c.at(x) + shift, slope = c.at(x + 0.5f) - c.at(x - 0.5f), n = (float) (1d / Math.hypot(1d, slope));
            float k = strength * (1f - smooth(fade * 0.35f, fade, x)) * smooth(-13f, -7f, x);
            float road = (1f - smooth(far * 0.2f, far, x)) * smooth(-13f, -5f, x);
            float x0 = y - half * n, z0 = -x - half * slope * n, x1 = y + half * n, z1 = -x + half * slope * n;
            if (x > from && flatCount + 36 <= flat.length) {
                float ink = 1f;
                if (dashed) {
                    double phase = ((x - 0.25d + travelled) % 12.5d + 12.5d) % 12.5d;
                    // 먼 점선은 화면에서 너무 잘아 반짝인다: 멀수록 고른 옅은 선으로 바꾼다.
                    float even = smooth(28f, 62f, x);
                    ink = phase < 5d ? 1f - 0.6f * even : 0.4f * even;
                }
                if (gap != null) ink *= 1f - gap.at(x - 0.25f);
                if (ink > 0.01f) {
                    vertexOn(px0, pz0, color, pk, pr, ink);
                    vertexOn(px1, pz1, color, pk, pr, ink);
                    vertexOn(x0, z0, color, k, road, ink);
                    vertexOn(px1, pz1, color, pk, pr, ink);
                    vertexOn(x1, z1, color, k, road, ink);
                    vertexOn(x0, z0, color, k, road, ink);
                }
            }
            px0 = x0;
            pz0 = z0;
            px1 = x1;
            pz1 = z1;
            pk = k;
            pr = road;
        }
        flush(GLES20.GL_TRIANGLES);
    }

    private static final float PATH_HALF = 0.92f;

    /** 주행 경로: 차 앞에서 가장 진하고, 끝으로 갈수록 연해져 도로로 사라진다. */
    private void drivingPath() {
        float from = FRONT_X + 0.3f, step = Math.max(0.5f, (pathEnd - from) / 60f);
        if (path.n == 0 || pathEnd - from < 1f) return;
        beginMarks();
        float px0 = 0f, pz0 = 0f, px1 = 0f, pz1 = 0f, pk = 0f, end = 1f / (pathEnd + distance);   // 화면에서 고르게 연해지게 거리의 역수로
        for (float x = from; flatCount + 36 <= flat.length; x += step) {
            x = Math.min(x, pathEnd);
            float y = path.at(x), slope = path.at(x + 0.5f) - path.at(x - 0.5f), n = (float) (1d / Math.hypot(1d, slope));
            float left = (1f / (x + distance) - end) / (1f / (from + distance) - end), k = 0.95f * left * (1.2f - 0.2f * left);
            float x0 = y - PATH_HALF * n, z0 = -x - PATH_HALF * slope * n, x1 = y + PATH_HALF * n, z1 = -x + PATH_HALF * slope * n;
            if (x > from) {
                bandVertex(px0, pz0, PATH, pk);
                bandVertex(px1, pz1, PATH, pk);
                bandVertex(x0, z0, PATH, k);
                bandVertex(px1, pz1, PATH, pk);
                bandVertex(x1, z1, PATH, k);
                bandVertex(x0, z0, PATH, k);
            }
            if (x >= pathEnd) break;
            px0 = x0;
            pz0 = z0;
            px1 = x1;
            pz1 = z1;
            pk = k;
        }
        endMarks();
        GLES20.glUseProgram(flatProgram);
    }

    /** 도로 위에 ink(0~1) 만큼 덮인 선 색. 도로도 멀수록 바탕색으로 사라진다. */
    private void vertexOn(float x, float z, float[] color, float k, float road, float ink) {
        k = Math.max(0f, k);
        flat[flatCount++] = x;
        flat[flatCount++] = 0f;
        flat[flatCount++] = z;
        for (int i = 0; i < 3; i++) {
            float under = BG[i] + (ROAD[i] - BG[i]) * road;
            flat[flatCount++] = under + (BG[i] + (color[i] - BG[i]) * k - under) * ink;
        }
    }

    private void vertex(float x, float z, float[] color, float k) {
        vertexAt(x, z, color, k);
    }

    private void vertexAt(float x, float z, float[] color, float k) {
        k = Math.max(0f, k);
        flat[flatCount++] = x;
        flat[flatCount++] = 0f;
        flat[flatCount++] = z;
        for (int i = 0; i < 3; i++) flat[flatCount++] = BG[i] + (color[i] - BG[i]) * k;
    }

    private void flush(int mode) {
        if (flatCount == 0) return;
        flatBuffer.clear();
        flatBuffer.put(flat, 0, flatCount);
        int p = GLES20.glGetAttribLocation(flatProgram, "aP"), c = GLES20.glGetAttribLocation(flatProgram, "aC");
        flatBuffer.position(0);
        GLES20.glVertexAttribPointer(p, 3, GLES20.GL_FLOAT, false, 24, flatBuffer);
        GLES20.glEnableVertexAttribArray(p);
        flatBuffer.position(3);
        GLES20.glVertexAttribPointer(c, 3, GLES20.GL_FLOAT, false, 24, flatBuffer);
        GLES20.glEnableVertexAttribArray(c);
        GLES20.glDrawArrays(mode, 0, flatCount / 6);
        GLES20.glDisableVertexAttribArray(p);
        GLES20.glDisableVertexAttribArray(c);
    }

    // ── 노면 표시 ────────────────────────────────────────────────────────

    private static final float[] MARK_WHITE = linear(0xEDEFF2),
            GUIDE_PINK = linear(0xF07FA8), GUIDE_GREEN = linear(0x3FBF77);
    private static final int MARKS_MAX = 110, MARK_POINTS = 24;
    private static final float MARK_FAR = 60f;
    private final float[] markX = new float[MARK_POINTS], markZ = new float[MARK_POINTS];
    private final int[] markLeft = new int[MARK_POINTS];

    /** 보내는 쪽이 지금 자리로 옮기고 나타남과 사라짐도 정해 보낸다. 여기서는 그대로 칠한다. */
    private void paintedRoad(JSONArray list) {
        if ((list == null || list.length() == 0) && guides.isEmpty()) return;
        beginMarks();
        for (int i = 0; i < guides.size() && i < GUIDES_MAX; i++) band(guides.get(i));
        for (int i = 0; list != null && i < list.length() && i < MARKS_MAX; i++) {
            JSONObject mark = list.optJSONObject(i);
            JSONArray p = mark == null ? null : mark.optJSONArray("p");
            if (p == null || p.length() < 6 || p.length() > MARK_POINTS * 2 || p.length() % 2 != 0) continue;
            int n = p.length() / 2;
            boolean good = true;
            for (int k = 0; k < n; k++) {
                markX[k] = -(float) p.optDouble(k * 2 + 1, Double.NaN) / 100f;
                markZ[k] = -(float) p.optDouble(k * 2, Double.NaN) / 100f;
                good &= Math.abs(markX[k]) < 40f && Math.abs(markZ[k]) < 100f;   // NaN 도 여기서 걸린다
            }
            if (!good) continue;
            String color = mark.optString("c");
            polygon(n, "y".equals(color) ? MARK_YELLOW : "b".equals(color) ? MARK_BLUE : MARK_WHITE,
                    clamp((float) mark.optDouble("a", 0d), 0f, 1f) * 0.9f);
        }
        endMarks();
    }

    /** 노면에 겹쳐 칠하기(x, z, 색, 진하기). flat 을 채우고 endMarks 로 그린다. */
    private void beginMarks() {
        GLES20.glUseProgram(markProgram);
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(markProgram, "uVp"), 1, false, viewProjection, 0);
        GLES20.glEnable(GLES20.GL_BLEND);
        GLES20.glBlendFuncSeparate(GLES20.GL_SRC_ALPHA, GLES20.GL_ONE_MINUS_SRC_ALPHA, GLES20.GL_ONE, GLES20.GL_ONE_MINUS_SRC_ALPHA);
        flatCount = 0;
    }

    private void endMarks() {
        if (flatCount > 0) {
            flatBuffer.clear();
            flatBuffer.put(flat, 0, flatCount);
            int p = GLES20.glGetAttribLocation(markProgram, "aP"), c = GLES20.glGetAttribLocation(markProgram, "aC");
            flatBuffer.position(0);
            GLES20.glVertexAttribPointer(p, 2, GLES20.GL_FLOAT, false, 24, flatBuffer);
            GLES20.glEnableVertexAttribArray(p);
            flatBuffer.position(2);
            GLES20.glVertexAttribPointer(c, 4, GLES20.GL_FLOAT, false, 24, flatBuffer);
            GLES20.glEnableVertexAttribArray(c);
            GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, flatCount / 6);
            GLES20.glDisableVertexAttribArray(p);
            GLES20.glDisableVertexAttribArray(c);
        }
        GLES20.glDisable(GLES20.GL_BLEND);
    }

    // ── 교차로 ───────────────────────────────────────────────────────────

    /** 앞으로 from~to m 사이는 비운다. 끝은 1 m 에 걸쳐 흐려진다. */
    private static final class Gap {
        static final int MOST = 16;
        final float[] from = new float[MOST], to = new float[MOST], strength = new float[MOST];
        int n;

        void add(float a, float b, float k) {
            if (n >= MOST || !(b > a)) return;
            from[n] = a;
            to[n] = b;
            strength[n++] = k;
        }

        float at(float x) {
            float most = 0f;
            for (int i = 0; i < n; i++) most = Math.max(most, strength[i] * smooth(from[i] - 0.5f, from[i] + 0.5f, x) * (1f - smooth(to[i] - 0.5f, to[i] + 0.5f, x)));
            return most;
        }
    }

    /** 옆으로 갈라지는 길 하나의 두 가장자리. 우리 도로 끝에서 시작해 모퉁이를 돌아 바깥으로 간다. x 는 오른쪽 +, z 는 앞이 -. */
    private static final class SideRoad {
        final float[][] x = new float[2][SIDE_SMOOTH], z = new float[2][SIDE_SMOOTH];   // 가까운 쪽, 먼 쪽
        final float[] fade = new float[SIDE_SMOOTH];
        int n, side;
        float strength;
    }

    private static final int SIDES_MAX = 6, SIDE_POINTS = 16, SIDE_CORNER = 7, SIDE_PARTS = 4, SIDE_SMOOTH = SIDE_POINTS * SIDE_PARTS;
    private final SideRoad[] sideRoads = new SideRoad[SIDES_MAX];
    private int sideCount;
    /** 비는 구간: 왼쪽 도로 끝과 오른쪽 도로 끝, 그리고 차선마다 */
    private final Gap[] gaps = {new Gap(), new Gap()}, laneGaps = {new Gap(), new Gap(), new Gap(), new Gap()};
    private float roadEnd, roadEnds;                 // 우리 도로가 끝나는 곳까지 m 와 그 진하기
    private final float[] lineX = new float[SIDE_SMOOTH], lineZ = new float[SIDE_SMOOTH], lineK = new float[SIDE_SMOOTH];

    /** 보내는 쪽이 지금 자리로 옮기고 나타남과 사라짐도 정해 보낸다. 시작점만 여기서 그리는 도로 끝에 맞춘다. */
    private void readSides(JSONObject told) {
        sideCount = 0;
        roadEnds = 0f;
        for (Gap gap : gaps) gap.n = 0;
        for (Gap gap : laneGaps) gap.n = 0;
        JSONArray list = told == null ? null : told.optJSONArray("s");
        if (list == null) return;
        float most = 0f;
        for (int i = 0; i < list.length() && sideCount < SIDES_MAX; i++) {
            JSONObject one = list.optJSONObject(i);
            if (one == null) continue;
            if (sideRoads[sideCount] == null) sideRoads[sideCount] = new SideRoad();
            SideRoad road = sideRoads[sideCount];
            road.strength = clamp((float) one.optDouble("a", 0d), 0f, 1f);
            road.n = sideLine(one.optJSONArray("n"), road.x[0], road.z[0]);
            if (road.n < SIDE_CORNER || sideLine(one.optJSONArray("f"), road.x[1], road.z[1]) != road.n) continue;
            road.side = road.x[0][road.n - 1] < road.x[0][0] ? 0 : 1;
            float near = edgeAt(road.side, -road.z[0][0]) - road.x[0][0], beyond = edgeAt(road.side, -road.z[1][0]) - road.x[1][0];
            float all = (near + beyond) / 2f;
            if (Math.abs(all) > 12f) continue;      // 서로 다른 도로를 보고 있다
            for (int k = 0; k < road.n; k++) {
                float first = Math.max(0f, 1f - k / (SIDE_CORNER - 1f));
                road.x[0][k] += all + (near - all) * first;
                road.x[1][k] += all + (beyond - all) * first;
            }
            rounded(road);
            gaps[road.side].add(-road.z[0][0], -road.z[1][0], road.strength);
            for (int k = 0; k < 4; k++) {           // 도로 끝을 따라 그은 선도 옆길 앞에서는 끊긴다
                float at = -road.z[0][0];
                if (lanes[k].n > 0 && Math.abs(lanes[k].at(at) - edgeAt(road.side, at)) < 1.6f) laneGaps[k].add(at, -road.z[1][0], road.strength);
            }
            most = Math.max(most, road.strength);
            sideCount++;
        }
        if (sideCount == 0) return;
        JSONArray open = told.optJSONArray("o");
        for (int i = 0; open != null && i + 1 < open.length(); i += 2) {
            for (Gap gap : laneGaps) gap.add((float) open.optDouble(i, 0d) / 100f, (float) open.optDouble(i + 1, 0d) / 100f, most);
        }
        if (!told.isNull("e")) {
            roadEnd = (float) told.optDouble("e", 0d) / 100f;
            roadEnds = most;
            for (Gap gap : gaps) gap.add(roadEnd, 1000f, most);
        }
    }

    /** 모퉁이는 점 일곱 개로 온다. 가까이서 각져 보이지 않게 사이를 부드러운 곡선으로 채운다. */
    private void rounded(SideRoad r) {
        int n = r.n, out = 0;
        for (int line = 0; line < 2; line++) {
            float[] x = r.x[line], z = r.z[line];
            System.arraycopy(x, 0, lineX, 0, n);
            System.arraycopy(z, 0, lineZ, 0, n);
            out = 0;
            for (int k = 0; k < n; k++) {
                int parts = k < SIDE_CORNER - 1 && k < n - 1 ? SIDE_PARTS : 1, a = Math.max(0, k - 1), b = Math.min(n - 1, k + 1), c = Math.min(n - 1, k + 2);
                for (int i = 0; i < parts; i++) {
                    float u = i / (float) parts;
                    x[out] = between(lineX[a], lineX[k], lineX[b], lineX[c], u);
                    z[out] = between(lineZ[a], lineZ[k], lineZ[b], lineZ[c], u);
                    r.fade[out++] = 1f - smooth(SIDE_CORNER - 1f, n - 1f, k + u);
                }
            }
        }
        r.n = out;
    }

    private static final float[] BLIND = linear(0xFFB41E), BLIND_TURNING = linear(0xFF3B30);
    private static final int BLIND_WAVES = 5, BLIND_STEPS = 19;
    /** 왼쪽, 오른쪽: 사각지대에 차가 있는 정도와, 그쪽 깜빡이까지 켠 정도 */
    private final float[] blindSpot = new float[2], blindUrgent = new float[2], blindColor = new float[3];

    /** 사각지대 경고: 내 차 뒤쪽 모서리에서 옆 뒤로 부채꼴 물결이 퍼진다. 그쪽 깜빡이를 켜면 빨간색이 된다. */
    private void blindSpots() {
        for (int side = 0; side < 2; side++) {
            float on = blindSpot[side];
            if (on < 0.02f) continue;
            for (int i = 0; i < 3; i++) blindColor[i] = BLIND[i] + (BLIND_TURNING[i] - BLIND[i]) * blindUrgent[side];
            float dim = 0.52f + 0.22f * blindUrgent[side], way = side == 0 ? -1f : 1f, x = way * 0.8f, z = 1.7f, beat = SystemClock.elapsedRealtime() % 1000L / 1000f;
            beginMarks();
            for (int k = 0; k < BLIND_WAVES; k++) {
                float lit = clamp(1f - Math.abs(beat * (BLIND_WAVES + 1f) - 0.5f - k) / 1.4f, 0f, 1f);   // 밝은 물결이 바깥으로 간다
                wave(x, z, way, 1.3f + k * 0.74f, 0.078f + 0.015f * k, on * (1f - 0.12f * k) * (dim + (1f - dim) * lit * lit * (3f - 2f * lit)));
            }
            endMarks();
        }
        GLES20.glUseProgram(flatProgram);
    }

    private static final float[] WAVE_ACROSS = {-1.7f, -0.75f, 0.75f, 1.7f}, WAVE_LIGHT = {0f, 1f, 1f, 0f};

    /** 물결 하나. 굵기가 고르고 양 끝만 가늘어지며, 둘레는 부드럽게 번진다. half: 가운데 굵기의 반 (m) */
    private void wave(float x, float z, float way, float radius, float half, float strength) {
        float px = 0f, pz = 0f, pw = 0f, pk = 0f;
        for (int i = 0; i <= BLIND_STEPS; i++) {
            float u = i / (float) BLIND_STEPS, off = 2f * u - 1f, wide = half * (float) Math.sqrt(Math.max(0f, 1f - off * off * off * off)) + 0.004f;
            double a = Math.toRadians(24d + 52d * off);         // 0 옆, 90 바로 뒤
            float dx = way * (float) Math.cos(a), dz = (float) Math.sin(a), k = strength * smooth(1f, 0.45f, Math.abs(off));
            for (int s = 1; i > 0 && s < WAVE_ACROSS.length && flatCount + 36 <= flat.length; s++) {
                float p0 = radius + WAVE_ACROSS[s - 1] * pw, p1 = radius + WAVE_ACROSS[s] * pw, q0 = radius + WAVE_ACROSS[s - 1] * wide,
                        q1 = radius + WAVE_ACROSS[s] * wide;
                bandVertex(x + px * p0, z + pz * p0, blindColor, pk * WAVE_LIGHT[s - 1]);
                bandVertex(x + px * p1, z + pz * p1, blindColor, pk * WAVE_LIGHT[s]);
                bandVertex(x + dx * q0, z + dz * q0, blindColor, k * WAVE_LIGHT[s - 1]);
                bandVertex(x + px * p1, z + pz * p1, blindColor, pk * WAVE_LIGHT[s]);
                bandVertex(x + dx * q1, z + dz * q1, blindColor, k * WAVE_LIGHT[s]);
                bandVertex(x + dx * q0, z + dz * q0, blindColor, k * WAVE_LIGHT[s - 1]);
            }
            px = dx;
            pz = dz;
            pw = wide;
            pk = k;
        }
    }

    private static float between(float a, float b, float c, float d, float u) {
        return b + 0.5f * u * (c - a + u * (2f * a - 5f * b + 4f * c - d + u * (3f * (b - c) + d - a)));
    }

    private static int sideLine(JSONArray p, float[] x, float[] z) {
        if (p == null || p.length() % 2 != 0 || p.length() > SIDE_POINTS * 2) return 0;
        for (int k = 0; k < p.length() / 2; k++) {
            x[k] = -(float) p.optDouble(k * 2 + 1, Double.NaN) / 100f;
            z[k] = -(float) p.optDouble(k * 2, Double.NaN) / 100f;
            if (!(Math.abs(x[k]) < 90f && Math.abs(z[k]) < 200f)) return 0;
        }
        return p.length() / 2;
    }

    /** 옆길의 바닥과 둥근 모퉁이. 우리 도로가 거기서 끝나면 그 너머는 땅이다. */
    private void sideRoads() {
        if (sideCount == 0) return;
        beginMarks();
        if (roadEnds > 0f) {
            for (float x = Math.max(-13f, roadEnd); x < 100f && flatCount < flat.length / 3; x += 2f) {
                quad(edgeAt(0, x), -x, edgeAt(1, x), -x, edgeAt(0, x + 2f), -x - 2f, edgeAt(1, x + 2f), -x - 2f, groundLight(x), groundLight(x + 2f), roadEnds);
            }
        }
        for (int i = 0; i < sideCount; i++) {
            SideRoad r = sideRoads[i];
            float in = r.side == 0 ? 1f : -1f;
            quad(r.x[0][0] + in, r.z[0][0], r.x[1][0] + in, r.z[1][0], r.x[0][0], r.z[0][0], r.x[1][0], r.z[1][0], -1f, -1f, r.strength);
            for (int k = 1; k < r.n; k++) {
                float a = r.strength * r.fade[k - 1], b = r.strength * r.fade[k];
                roadVertex(r.x[0][k - 1], r.z[0][k - 1], a);
                roadVertex(r.x[1][k - 1], r.z[1][k - 1], a);
                roadVertex(r.x[0][k], r.z[0][k], b);
                roadVertex(r.x[1][k - 1], r.z[1][k - 1], a);
                roadVertex(r.x[1][k], r.z[1][k], b);
                roadVertex(r.x[0][k], r.z[0][k], b);
            }
            endMarks();
            beginMarks();
        }
        for (int i = 0; i < sideCount; i++) {
            SideRoad r = sideRoads[i];
            for (int line = 0; line < 2; line++) {
                for (int k = 0; k < r.n; k++) {
                    lineX[k] = r.x[line][k];
                    lineZ[k] = r.z[line][k];
                    lineK[k] = r.strength * r.fade[k];
                }
                kerb(r.n);
            }
            endMarks();
            beginMarks();
        }
        if (roadEnds > 0f) {                          // 맞은편 모퉁이에서 모퉁이까지
            float[] at = {edgeAt(0, roadEnd), -roadEnd, edgeAt(1, roadEnd), -roadEnd};
            for (int i = 0; i < sideCount; i++) {
                SideRoad r = sideRoads[i];
                if (Math.abs(-r.z[1][0] - roadEnd) > 6f) continue;
                at[r.side * 2] = r.x[1][0];
                at[r.side * 2 + 1] = r.z[1][0];
            }
            lineX[0] = at[0];
            lineZ[0] = at[1];
            lineX[1] = at[2];
            lineZ[1] = at[3];
            lineK[0] = lineK[1] = roadEnds;
            kerb(2);
        }
        endMarks();
        GLES20.glUseProgram(flatProgram);
    }

    /** 도로 끝 선. 굵기와 색은 우리 도로의 것과 같다. */
    private void kerb(int n) {
        float px0 = 0f, pz0 = 0f, px1 = 0f, pz1 = 0f, pk = 0f;
        for (int k = 0; k < n; k++) {
            int a = Math.max(0, k - 1), b = Math.min(n - 1, k + 1);
            float dx = lineX[b] - lineX[a], dz = lineZ[b] - lineZ[a], d = (float) Math.hypot(dx, dz) + 1e-6f, half = 0.07f;
            float x0 = lineX[k] - half * dz / d, z0 = lineZ[k] + half * dx / d, x1 = lineX[k] + half * dz / d, z1 = lineZ[k] - half * dx / d;
            float at = -lineZ[k], s = 0.8f * lineK[k] * (1f - smooth(far * 0.33f, far * 0.95f, at)) * smooth(-13f, -7f, at);
            if (k > 0 && flatCount + 36 <= flat.length) {
                bandVertex(px0, pz0, EDGE, pk);
                bandVertex(px1, pz1, EDGE, pk);
                bandVertex(x0, z0, EDGE, s);
                bandVertex(px1, pz1, EDGE, pk);
                bandVertex(x1, z1, EDGE, s);
                bandVertex(x0, z0, EDGE, s);
            }
            px0 = x0;
            pz0 = z0;
            px1 = x1;
            pz1 = z1;
            pk = s;
        }
    }

    private void roadVertex(float x, float z, float strength) {
        if (flatCount + 6 <= flat.length) bandVertex(x, z, ROAD, strength);
    }

    /** 네 점(앞 두 점, 뒤 두 점). ground0, ground1: 앞과 뒤의 땅 밝기, 음수면 도로 */
    private void quad(float ax, float az, float bx, float bz, float cx, float cz, float dx, float dz, float ground0, float ground1, float strength) {
        if (flatCount + 36 > flat.length) return;
        for (int i = 0; i < 3; i++) {
            quad0[i] = ground0 < 0f ? ROAD[i] : BG[i] + (GROUND[i] - BG[i]) * ground0;
            quad1[i] = ground1 < 0f ? ROAD[i] : BG[i] + (GROUND[i] - BG[i]) * ground1;
        }
        bandVertex(ax, az, quad0, strength);
        bandVertex(bx, bz, quad0, strength);
        bandVertex(cx, cz, quad1, strength);
        bandVertex(bx, bz, quad0, strength);
        bandVertex(dx, dz, quad1, strength);
        bandVertex(cx, cz, quad1, strength);
    }

    private final float[] quad0 = new float[3], quad1 = new float[3];

    /** 유도선 하나를 내 차로의 선을 따라 칠한다. 주행 경로보다 위에 있어야 내 차로의 것도 보인다. */
    private void band(Guide g) {
        if (g.strength <= 0.01f || lanes[1].n == 0 || lanes[2].n == 0) return;
        float px0 = 0f, px1 = 0f, pz = 0f, pk = 0f;
        for (float x = g.from; x <= GUIDE_FAR; x += 2f) {
            float left = lanes[1].at(x), right = lanes[2].at(x);
            float middle = laneSeen[1] > 0.4f == laneSeen[2] > 0.4f ? (left + right) / 2f : laneSeen[1] > laneSeen[2] ? left + 1.7f : right - 1.7f;
            // 본 데(26 m)보다 멀리는 차로를 따라 간다.
            float y = middle - g.y - g.lean * clamp(x - GUIDE_AT, -GUIDE_AT, 18f);
            float k = 0.92f * g.strength * (1f - smooth(GUIDE_FAR * 0.4f, GUIDE_FAR, x)) * smooth(-13f, -7f, x)
                    * (g.from > -13f ? smooth(g.from - 0.1f, g.from + 4f, x) : 1f);
            if (x > g.from && flatCount + 36 <= flat.length) {
                float[] c = g.pink ? GUIDE_PINK : GUIDE_GREEN;
                bandVertex(px0, pz, c, pk);
                bandVertex(px1, pz, c, pk);
                bandVertex(y - GUIDE_HALF, -x, c, k);
                bandVertex(px1, pz, c, pk);
                bandVertex(y + GUIDE_HALF, -x, c, k);
                bandVertex(y - GUIDE_HALF, -x, c, k);
            }
            px0 = y - GUIDE_HALF;
            px1 = y + GUIDE_HALF;
            pz = -x;
            pk = k;
        }
    }

    private void bandVertex(float x, float z, float[] color, float strength) {
        flat[flatCount++] = x;
        flat[flatCount++] = z;
        flat[flatCount++] = color[0];
        flat[flatCount++] = color[1];
        flat[flatCount++] = color[2];
        flat[flatCount++] = strength;
    }

    private static final int POSTS_MAX = 40;
    private static final float POST_HALF = 0.075f, POST_FAR = 55f;
    private static final float[] POST_ORANGE = linear(0xFF6A1E), POST_WHITE = linear(0xF2F4F6);
    /** 둥글게 보이게 세로로 나눈 띠의 밝기 */
    private static final float[] POST_SHADE = {0.45f, 0.8f, 1f, 0.8f, 0.45f};

    /**
     * 차단봉 한 줄. 찾은 자리는 하나하나 옆으로도 앞뒤로도 흔들리므로 그대로 세우지 않고,
     * 줄마다 옆 자리 하나와 간격 하나로 고르게 세운다. 있다고 본 구간 밖에는 세우지 않는다.
     */
    private static final class PostRow {
        static final int KEPT = 64;
        final float[] strength = new float[KEPT];   // 봉마다. 차례 번호를 KEPT 로 나눈 나머지에 둔다
        boolean known, orange;
        float side, gap, at, high, odd;             // at: base 번째 봉까지의 거리. odd: 간격이 크게 다르게 보인 시간
        int base;

        void clear() {
            known = false;
            java.util.Arrays.fill(strength, 0f);
        }

        int slot(int n) {
            return Math.floorMod(base + n, KEPT);
        }
    }

    private static final float POST_ON_LINE = 1.3f, POST_GAP = 5f, POST_BEHIND = -13f;
    /** 앞의 넷은 차선마다, 뒤의 둘은 어느 선에서도 먼 왼쪽 줄과 오른쪽 줄 */
    private final PostRow[] postRows = {new PostRow(), new PostRow(), new PostRow(), new PostRow(), new PostRow(), new PostRow()};
    private final float[][] postFound = new float[6][POSTS_MAX], postSide = new float[6][POSTS_MAX];
    private final float[] postSorted = new float[POSTS_MAX];
    private final int[] postCount = new int[6], postOrange = new int[6];
    private final float[] postHigh = new float[6];

    private void readPosts(JSONArray list, int speed, float dt, boolean fresh) {
        java.util.Arrays.fill(postCount, 0);
        java.util.Arrays.fill(postOrange, 0);
        java.util.Arrays.fill(postHigh, 0f);
        for (int i = 0; list != null && i < list.length() && i < POSTS_MAX; i++) {
            JSONObject o = list.optJSONObject(i);
            if (o == null || o.optDouble("a", 0d) < 0.1d) continue;
            float x = (float) o.optDouble("x", Double.NaN) / 100f, y = -(float) o.optDouble("y", Double.NaN) / 100f;
            if (!(Math.abs(y) < 20f && x > POST_BEHIND && x < POST_FAR + 5f)) continue;
            int row = -1;
            float off = POST_ON_LINE;
            for (int n = 0; n < 4; n++) {
                if (lanes[n].n == 0 || laneSeen[n] < 0.05f) continue;
                float d = y - lanes[n].at(x);
                if (Math.abs(d) >= Math.abs(off)) continue;
                off = d;
                row = n;
            }
            if (row < 0) {
                row = y < path.at(x) ? 4 : 5;
                off = y - path.at(x);
            }
            int n = postCount[row]++;
            postFound[row][n] = x;
            postSide[row][n] = off;
            postHigh[row] += clamp((float) o.optDouble("h", 75d) / 100f, 0.4f, 1.2f);
            if (o.optInt("o") == 1) postOrange[row]++;
        }
        for (int i = 0; i < postRows.length; i++) alignRow(postRows[i], i, speed / 3.6f * dt, dt, fresh);
    }

    private void alignRow(PostRow row, int i, float moved, float dt, boolean fresh) {
        if (fresh) row.clear();
        float[] x = postFound[i];
        int told = postCount[i], n = told;
        float side = 0f;
        if (i >= 4 && n > 0) {
            // 선에서 멀리 떨어진 것은 셋 넘게 나란할 때만 줄로 본다
            System.arraycopy(postSide[i], 0, postSorted, 0, n);
            java.util.Arrays.sort(postSorted, 0, n);
            side = postSorted[n / 2];
            int kept = 0;
            for (int q = 0; q < n; q++) if (Math.abs(postSide[i][q] - side) < 1f) x[kept++] = x[q];
            n = kept < 3 ? 0 : kept;
        }
        java.util.Arrays.sort(x, 0, n);
        int apart = 0;
        for (int q = 0; q < n; q++) if (apart == 0 || x[q] - x[apart - 1] > 1.2f) x[apart++] = x[q];
        n = apart;
        row.at -= moved;
        if (n > 0) {
            float gap = postGap(x, n, row.known ? row.gap : POST_GAP);
            boolean begin = !row.known;
            if (!begin) {
                row.odd = Math.abs(gap - row.gap) > row.gap * 0.3f ? row.odd + dt : 0f;
                if (row.odd > 0.5f) begin = true;   // 빠진 봉이 채워져 간격이 달라졌다
            }
            if (begin) {
                row.clear();
                row.known = true;
                row.side = side;
                row.gap = gap;
                row.at = x[0];
                row.base = 0;
                row.odd = 0f;
                row.high = postHigh[i] / told;
                row.orange = postOrange[i] * 2 >= told;
            } else {
                row.side = toward(row.side, side, 0.8f, dt);
                if (row.odd == 0f) row.gap = toward(row.gap, gap, 1f, dt);
                row.high = toward(row.high, postHigh[i] / told, 0.8f, dt);
                if (postOrange[i] * 4 > told * 3) row.orange = true;
                else if (postOrange[i] * 4 < told) row.orange = false;
            }
            float c = 0f, s = 0f;
            for (int q = 0; q < n; q++) {
                double turn = 2d * Math.PI * (x[q] - row.at) / row.gap;
                c += (float) Math.cos(turn);
                s += (float) Math.sin(turn);
            }
            float late = (float) (Math.atan2(s, c) / (2d * Math.PI)) * row.gap;
            row.at += begin ? late : clamp(late * dt / (0.4f + dt), -1.5f * dt, 1.5f * dt);
        }
        if (!row.known) return;
        // 간격이 바뀔 때 가까운 봉이 밀리지 않게 세는 자리를 차 바로 앞에 둔다
        while (row.at < 6f) {
            row.at += row.gap;
            row.base++;
        }
        while (row.at >= 6f + row.gap) {
            row.at -= row.gap;
            row.base--;
        }
        int first = (int) Math.ceil((POST_BEHIND - row.at) / row.gap), last = first + PostRow.KEPT - 1;
        boolean any = false;
        for (int q = first; q <= last; q++) {
            int slot = row.slot(q);
            float to = row.at + q * row.gap < POST_FAR && postThere(x, n, row.at + q * row.gap, row.gap) ? 1f : 0f;
            row.strength[slot] = toward(row.strength[slot], to, fresh ? 0f : to > 0f ? 0.2f : 0.35f, dt);
            any |= row.strength[slot] > 0.02f;
        }
        if (!any && n == 0) row.clear();
    }

    /** 이 자리에 봉이 있다고 볼 수 있나: 찾은 봉이 바로 곁에 있거나, 앞뒤로 찾은 봉 사이의 두세 칸 빈 곳. */
    private static boolean postThere(float[] x, int n, float at, float gap) {
        for (int q = 0; q < n; q++) {
            if (Math.abs(x[q] - at) <= gap * 0.5f) return true;
            if (q > 0 && x[q - 1] < at && at < x[q] && x[q] - x[q - 1] < gap * 3.5f) return true;
        }
        return false;
    }

    /** 줄의 간격: 이웃한 거리의 가운데 값으로 빠진 칸을 세고, 줄 전체 길이를 칸 수로 나눈다. */
    private float postGap(float[] x, int n, float before) {
        if (n < 2) return before;
        for (int q = 1; q < n; q++) postSorted[q - 1] = x[q] - x[q - 1];
        java.util.Arrays.sort(postSorted, 0, n - 1);
        float usual = clamp(postSorted[(n - 2) / 2], 2f, 12f), length = 0f;
        int steps = 0;
        for (int q = 1; q < n; q++) {
            float d = x[q] - x[q - 1];
            int holes = Math.max(1, Math.round(d / usual));
            if (holes > 3) continue;
            length += d;
            steps += holes;
        }
        return steps == 0 ? before : clamp(length / steps, 2f, 12f);
    }

    /** 차단봉. 카메라를 보는 얇은 판을 둥근 봉처럼 칠해 세운다. 차에 가려지게 깊이를 켠 채로 부른다. */
    private void posts() {
        GLES20.glUseProgram(flatProgram);
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(flatProgram, "uVp"), 1, false, viewProjection, 0);
        flatCount = 0;
        for (int i = 0; i < postRows.length; i++) {
            if (postRows[i].known) postRow(postRows[i], i < 4 ? lanes[i] : path);
        }
        flush(GLES20.GL_TRIANGLES);
    }

    private void postRow(PostRow row, Curve line) {
        if (line.n == 0) return;
        boolean orange = row.orange;
        int first = (int) Math.ceil((POST_BEHIND - row.at) / row.gap);
        for (int i = first; i < first + PostRow.KEPT; i++) {
            float ahead = row.at + i * row.gap;
            if (ahead > POST_FAR) break;
            float x = line.at(ahead) + row.side, z = -ahead, high = row.high;
            float k = row.strength[row.slot(i)] * (1f - smooth(POST_FAR * 0.45f, POST_FAR, ahead)) * smooth(-12f, -7f, ahead);
            if (k < 0.02f) continue;
            // 나타나고 사라질 때는 길어지고 짧아진다: 뒤가 비치지 않으므로 색을 흐리게 할 수 없다
            high *= Math.min(1f, 0.25f + k);
            float dx = eye[2] - z, dz = x - eye[0], n = (float) Math.hypot(dx, dz) + 1e-6f;   // 카메라에서 본 옆 방향
            dx *= POST_HALF / n;
            dz *= POST_HALF / n;
            int bands = orange ? 5 : 1;
            for (int b = 0; b < bands; b++) {
                if (flatCount + POST_SHADE.length * 36 > flat.length) {
                    flush(GLES20.GL_TRIANGLES);
                    flatCount = 0;
                }
                float[] color = orange && b % 2 == 0 ? POST_ORANGE : POST_WHITE;
                float y0 = high * b / bands, y1 = high * (b + 1) / bands;
                for (int q = 0; q < POST_SHADE.length; q++) {
                    float a = 2f * q / POST_SHADE.length - 1f, c = 2f * (q + 1) / POST_SHADE.length - 1f, light = POST_SHADE[q] * k;
                    postVertex(x + a * dx, y0, z + a * dz, color, light);
                    postVertex(x + c * dx, y0, z + c * dz, color, light);
                    postVertex(x + a * dx, y1, z + a * dz, color, light);
                    postVertex(x + c * dx, y0, z + c * dz, color, light);
                    postVertex(x + c * dx, y1, z + c * dz, color, light);
                    postVertex(x + a * dx, y1, z + a * dz, color, light);
                }
            }
        }
    }

    private void postVertex(float x, float y, float z, float[] color, float light) {
        flat[flatCount++] = x;
        flat[flatCount++] = y;
        flat[flatCount++] = z;
        for (int i = 0; i < 3; i++) flat[flatCount++] = ROAD[i] + (color[i] - ROAD[i]) * light;
    }

    /** 오목할 수 있는 다각형(화살표)을 귀 자르기로 세모로 나눈다. */
    private void polygon(int n, float[] color, float strength) {
        double area = 0d;
        for (int i = 0; i < n; i++) {
            int j = (i + 1) % n;
            area += markX[i] * markZ[j] - markX[j] * markZ[i];
            markLeft[i] = i;
        }
        float way = area < 0d ? -1f : 1f;
        for (int left = n, tries = 0, i = 0; left > 2 && tries <= left; ) {
            int a = markLeft[i % left], b = markLeft[(i + 1) % left], c = markLeft[(i + 2) % left];
            boolean ear = way * cross(a, b, c) > 0f;
            for (int k = 0; ear && k < left; k++) {
                int q = markLeft[k];
                if (q != a && q != b && q != c && way * cross(a, b, q) >= 0f && way * cross(b, c, q) >= 0f && way * cross(c, a, q) >= 0f) ear = false;
            }
            if (!ear) {
                i++;
                tries++;
                continue;
            }
            if (flatCount + 18 > flat.length) return;
            markVertex(a, color, strength);
            markVertex(b, color, strength);
            markVertex(c, color, strength);
            int cut = (i + 1) % left;
            System.arraycopy(markLeft, cut + 1, markLeft, cut, left - cut - 1);
            left--;
            tries = 0;
        }
    }

    private float cross(int a, int b, int c) {
        return (markX[b] - markX[a]) * (markZ[c] - markZ[a]) - (markZ[b] - markZ[a]) * (markX[c] - markX[a]);
    }

    private void markVertex(int i, float[] color, float strength) {
        flat[flatCount++] = markX[i];
        flat[flatCount++] = markZ[i];
        flat[flatCount++] = color[0];
        flat[flatCount++] = color[1];
        flat[flatCount++] = color[2];
        flat[flatCount++] = strength * (1f - smooth(MARK_FAR * 0.45f, MARK_FAR, -markZ[i])) * smooth(-13f, -7f, -markZ[i]);
    }

    private void shadow(float x, float z, float halfW, float halfL, float strength) {
        GLES20.glUseProgram(shadowProgram);
        GLES20.glUniform1f(GLES20.glGetUniformLocation(shadowProgram, "uDark"), day ? strength * 0.75f : strength);
        GLES20.glUniform1f(GLES20.glGetUniformLocation(shadowProgram, "uSoft"), day ? 1f : 0f);   // 밝은 도로에서는 테두리가 원으로 보이지 않게
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(shadowProgram, "uVp"), 1, false, viewProjection, 0);
        float[] v = {x - halfW, z - halfL, -1f, -1f, x + halfW, z - halfL, 1f, -1f, x - halfW, z + halfL, -1f, 1f, x + halfW, z + halfL, 1f, 1f};
        flatBuffer.clear();
        flatBuffer.put(v);
        flatBuffer.position(0);
        int p = GLES20.glGetAttribLocation(shadowProgram, "aP");
        GLES20.glVertexAttribPointer(p, 4, GLES20.GL_FLOAT, false, 16, flatBuffer);
        GLES20.glEnableVertexAttribArray(p);
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4);
        GLES20.glDisableVertexAttribArray(p);
    }

    private void brakeGlow(float x, float z, float length) {
        float rear = z + length / 2f + 0.06f;
        glow(x - 0.72f, 0.87f, rear, 0.62f, 0.34f, false, 0.85f);
        glow(x + 0.72f, 0.87f, rear, 0.62f, 0.34f, false, 0.85f);
        brakeFloor(x, z, length);
    }

    /** 바닥에 비친 브레이크등 빛 */
    private void brakeFloor(float x, float z, float length) {
        glow(x, 0.02f, z + length / 2f + 0.06f + 0.9f, 1.5f, 1.3f, true, 0.30f);
    }

    /** 가운데가 밝고 가장자리로 사라지는 빛 한 장: 차 뒷면에 세우거나(false) 바닥에 눕힌다(true). */
    private void glow(float x, float y, float z, float halfW, float halfH, boolean flatOnRoad, float strength) {
        GLES20.glUseProgram(glowProgram);
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(glowProgram, "uVp"), 1, false, viewProjection, 0);
        GLES20.glUniform4f(GLES20.glGetUniformLocation(glowProgram, "uTint"), 1f, 0.16f, 0.10f, strength);
        flatBuffer.clear();
        for (int i = 0; i < 4; i++) {
            float a = (i & 1) == 0 ? -1f : 1f, b = i < 2 ? -1f : 1f;
            flatBuffer.put(x + a * halfW).put(flatOnRoad ? y : y + b * halfH).put(flatOnRoad ? z + b * halfH : z).put(a).put(b);
        }
        int p = GLES20.glGetAttribLocation(glowProgram, "aP"), q = GLES20.glGetAttribLocation(glowProgram, "aQ");
        flatBuffer.position(0);
        GLES20.glVertexAttribPointer(p, 3, GLES20.GL_FLOAT, false, 20, flatBuffer);
        GLES20.glEnableVertexAttribArray(p);
        flatBuffer.position(3);
        GLES20.glVertexAttribPointer(q, 2, GLES20.GL_FLOAT, false, 20, flatBuffer);
        GLES20.glEnableVertexAttribArray(q);
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4);
        GLES20.glDisableVertexAttribArray(p);
        GLES20.glDisableVertexAttribArray(q);
    }

    private void beginCars() {
        GLES20.glUseProgram(carProgram);
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(carProgram, "uVp"), 1, false, viewProjection, 0);
        GLES20.glUniform3f(GLES20.glGetUniformLocation(carProgram, "uEye"), eye[0], eye[1], eye[2]);
        for (int i = 0; i < 3; i++) {
            GLES20.glActiveTexture(GLES20.GL_TEXTURE0 + i);
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, envTextures[i]);
            GLES20.glUniform1i(GLES20.glGetUniformLocation(carProgram, "uEnv" + i), i);
        }
        GLES20.glUniform3f(GLES20.glGetUniformLocation(carProgram, "uRange"), envRange[0], envRange[1], envRange[2]);
    }

    private void beginClay() {
        GLES20.glUseProgram(clayProgram);
        GLES20.glUniformMatrix4fv(GLES20.glGetUniformLocation(clayProgram, "uVp"), 1, false, viewProjection, 0);
        GLES20.glUniform3f(GLES20.glGetUniformLocation(clayProgram, "uColor"), (day ? CLAY_DAY : CLAY)[0], (day ? CLAY_DAY : CLAY)[1], (day ? CLAY_DAY : CLAY)[2]);
    }

    private void clay(int kind, float x, float z, float turn, float strength) {
        Shape shape = shapes[kind];
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, shape.vertices);
        GLES20.glBindBuffer(GLES20.GL_ELEMENT_ARRAY_BUFFER, shape.indices);
        GLES20.glUniform1f(GLES20.glGetUniformLocation(clayProgram, "uUnit"), shape.unit);
        GLES20.glUniform1f(GLES20.glGetUniformLocation(clayProgram, "uAlpha"), strength);
        GLES20.glUniform4f(GLES20.glGetUniformLocation(clayProgram, "uPlace"), x, z, (float) Math.cos(turn), (float) Math.sin(turn));
        int p = GLES20.glGetAttribLocation(clayProgram, "aP"), l = GLES20.glGetAttribLocation(clayProgram, "aL");
        GLES20.glVertexAttribPointer(p, 3, GLES20.GL_SHORT, false, 8, 0);
        GLES20.glVertexAttribPointer(l, 1, GLES20.GL_UNSIGNED_BYTE, true, 8, 6);
        GLES20.glEnableVertexAttribArray(p);
        GLES20.glEnableVertexAttribArray(l);
        GLES20.glDrawElements(GLES20.GL_TRIANGLES, shape.count, GLES20.GL_UNSIGNED_SHORT, 0);
        GLES20.glDisableVertexAttribArray(p);
        GLES20.glDisableVertexAttribArray(l);
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
        GLES20.glBindBuffer(GLES20.GL_ELEMENT_ARRAY_BUFFER, 0);
    }

    private void car(float x, float z, float turn, boolean brake) {
        Shape shape = own;
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, shape.vertices);
        GLES20.glBindBuffer(GLES20.GL_ELEMENT_ARRAY_BUFFER, shape.indices);
        GLES20.glUniform1f(GLES20.glGetUniformLocation(carProgram, "uUnit"), shape.unit);
        GLES20.glUniform1f(GLES20.glGetUniformLocation(carProgram, "uAlpha"), 1f);
        int p = GLES20.glGetAttribLocation(carProgram, "aP"), n = GLES20.glGetAttribLocation(carProgram, "aN");
        GLES20.glVertexAttribPointer(p, 3, GLES20.GL_SHORT, false, 12, 0);
        GLES20.glVertexAttribPointer(n, 3, GLES20.GL_BYTE, true, 12, 6);
        GLES20.glEnableVertexAttribArray(p);
        GLES20.glEnableVertexAttribArray(n);
        GLES20.glUniform4f(GLES20.glGetUniformLocation(carProgram, "uPlace"), x, z,
                (float) Math.cos(turn), (float) Math.sin(turn));
        int color = GLES20.glGetUniformLocation(carProgram, "uColor"), look = GLES20.glGetUniformLocation(carProgram, "uLook"),
                coat = GLES20.glGetUniformLocation(carProgram, "uCoat"), plain = GLES20.glGetUniformLocation(carProgram, "uPlain");
        for (int i = 0; i < PART_COLOR.length; i++) {
            if (shape.ranges[i * 2 + 1] == 0) continue;
            float[] c = i == TAIL_PART && brake ? TAIL_BRAKE : PART_COLOR[i], l = PART_LOOK[i];
            GLES20.glUniform3f(color, c[0], c[1], c[2]);
            GLES20.glUniform4f(look, l[0], l[1], l[2], l[3]);
            GLES20.glUniform1f(coat, l[4]);
            GLES20.glUniform1f(plain, i == HEAD_PART || i == TAIL_PART ? 1f : 0f);
            GLES20.glDrawElements(GLES20.GL_TRIANGLES, shape.ranges[i * 2 + 1], GLES20.GL_UNSIGNED_SHORT, shape.ranges[i * 2] * 2);
        }
        GLES20.glDisableVertexAttribArray(p);
        GLES20.glDisableVertexAttribArray(n);
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
        GLES20.glBindBuffer(GLES20.GL_ELEMENT_ARRAY_BUFFER, 0);
    }

    private void camera() {
        double a = Math.toRadians(azimuth), e = Math.toRadians(elevation), d = distance + 4d;
        float tx = clamp(bend * 0.12f, -3f, 3f), ty = 0.2f, tz = -7f + Math.abs(azimuth) * 0.05f;
        eye[0] = (float) (tx + Math.sin(a) * Math.cos(e) * d);
        eye[1] = (float) (ty + Math.sin(e) * d);
        eye[2] = (float) (tz + Math.cos(a) * Math.cos(e) * d);
        // 카메라 축: 뒤(b), 오른쪽(r), 위(u)
        float bx = (float) (Math.sin(a) * Math.cos(e)), by = (float) Math.sin(e), bz = (float) (Math.cos(a) * Math.cos(e));
        float rl = (float) Math.hypot(bz, bx), rx = bz / rl, rz = -bx / rl;
        float ux = by * rz, uy = bz * rx - bx * rz, uz = -by * rx;
        float fy = (float) (1d / TAN_HALF_FOV), fx = fy * HEIGHT / SCREEN_W, sy = 2f * SCREEN_DY / HEIGHT;
        float m22 = (FAR + NEAR) / (NEAR - FAR), m23 = 2f * FAR * NEAR / (NEAR - FAR);
        float[] r = {rx, 0f, rz, -(rx * eye[0] + rz * eye[2])};
        float[] u = {ux, uy, uz, -(ux * eye[0] + uy * eye[1] + uz * eye[2])};
        float[] b = {bx, by, bz, -(bx * eye[0] + by * eye[1] + bz * eye[2])};
        for (int c = 0; c < 4; c++) {
            viewProjection[c * 4] = fx * r[c];
            // 위아래를 뒤집어 그려 glReadPixels 의 첫 줄이 화면 맨 위가 되게 한다.
            viewProjection[c * 4 + 1] = -(fy * u[c] + sy * b[c]);
            viewProjection[c * 4 + 2] = m22 * b[c] + (c == 3 ? m23 : 0f);
            viewProjection[c * 4 + 3] = -b[c];
        }
    }

    private boolean project(float x, float y, float z, float[] out) {
        float[] m = viewProjection;
        float w = m[3] * x + m[7] * y + m[11] * z + m[15];
        if (w < NEAR) return false;
        out[0] = ((m[0] * x + m[4] * y + m[8] * z + m[12]) / w + 1f) * 0.5f * SCREEN_W;
        out[1] = ((m[1] * x + m[5] * y + m[9] * z + m[13]) / w + 1f) * 0.5f * HEIGHT;
        return true;
    }

    static float clamp(float v, float lo, float hi) {
        return Math.max(lo, Math.min(hi, v));
    }

    private static float smooth(float a, float b, float x) {
        float t = clamp((x - a) / (b - a), 0f, 1f);
        return t * t * (3f - 2f * t);
    }

    private static float[] linear(int rgb) {
        float[] out = new float[3];
        for (int i = 0; i < 3; i++) {
            float v = (rgb >> (16 - 8 * i) & 255) / 255f;
            out[i] = v <= 0.04045f ? v / 12.92f : (float) Math.pow((v + 0.055) / 1.055, 2.4);
        }
        return out;
    }

    // ── GL 준비 ──────────────────────────────────────────────────────────

    private static final String SRGB =
            "precision highp float;\n"
            + "vec3 srgb(vec3 c){c=clamp(c,0.0,1.0);return mix(1.055*pow(max(c,vec3(1e-6)),vec3(1.0/2.4))-0.055,c*12.92,step(c,vec3(0.0031308)));}\n";
    private static final String FLAT_VS =
            "uniform mat4 uVp;attribute vec3 aP;attribute vec3 aC;varying highp vec3 vC;\n"
            + "void main(){vC=aC;gl_Position=uVp*vec4(aP,1.0);}";
    private static final String FLAT_FS = SRGB + "varying highp vec3 vC;void main(){gl_FragColor=vec4(srgb(vC),1.0);}";
    private static final String SHADOW_VS =
            "uniform mat4 uVp;attribute vec4 aP;varying mediump vec2 vQ;\n"
            + "void main(){vQ=aP.zw;gl_Position=uVp*vec4(aP.x,0.0,aP.y,1.0);}";
    private static final String SHADOW_FS =
            "precision mediump float;varying vec2 vQ;uniform float uDark,uSoft;\n"
            + "void main(){float r=clamp((length(vQ)*64.0-10.0)/54.0,0.0,1.0);\n"
            + "gl_FragColor=vec4(0.0,0.0,0.0,uDark*mix(1.0,1.0-r*r,uSoft)*(r<0.6?mix(0.95,0.6,r/0.6):mix(0.6,0.0,(r-0.6)/0.4)));}";
    private static final String GLOW_VS =
            "uniform mat4 uVp;attribute vec3 aP;attribute vec2 aQ;varying mediump vec2 vQ;\n"
            + "void main(){vQ=aQ;gl_Position=uVp*vec4(aP,1.0);}";
    private static final String GLOW_FS =
            "precision mediump float;varying vec2 vQ;uniform vec4 uTint;\n"
            + "void main(){float r=max(0.0,1.0-length(vQ));gl_FragColor=vec4(uTint.rgb,uTint.a*r*r);}";
    private static final String MARK_VS =
            "uniform mat4 uVp;attribute vec2 aP;attribute vec4 aC;varying highp vec4 vC;\n"
            + "void main(){vC=aC;gl_Position=uVp*vec4(aP.x,0.0,aP.y,1.0);}";
    private static final String MARK_FS = SRGB + "varying highp vec4 vC;void main(){gl_FragColor=vec4(srgb(vC.rgb),vC.a);}";
    private static final String CLAY_VS =
            "uniform mat4 uVp;uniform vec4 uPlace;uniform float uUnit;attribute vec3 aP;attribute float aL;varying mediump float vL;\n"
            + "void main(){vec3 v=aP*uUnit;vL=aL;\n"
            + " gl_Position=uVp*vec4(uPlace.z*v.x+uPlace.w*v.z+uPlace.x,v.y,-uPlace.w*v.x+uPlace.z*v.z+uPlace.y,1.0);}";
    private static final String CLAY_FS =
            "precision mediump float;uniform vec3 uColor;uniform float uAlpha;varying mediump float vL;\n"
            + "void main(){gl_FragColor=vec4(uColor*vL,uAlpha);}";
    private static final String CAR_VS =
            "uniform mat4 uVp;uniform vec4 uPlace;uniform float uUnit;attribute vec3 aP;attribute vec3 aN;varying highp vec3 vP;varying highp vec3 vN;\n"
            + "vec3 turn(vec3 v){return vec3(uPlace.z*v.x+uPlace.w*v.z,v.y,-uPlace.w*v.x+uPlace.z*v.z);}\n"
            + "void main(){vec3 p=turn(aP*uUnit)+vec3(uPlace.x,0.0,uPlace.y);vP=p;vN=turn(aN);gl_Position=uVp*vec4(p,1.0);}";
    /** 물리 기반 재질: 구워 둔 주변 빛 + 해 하나 + 투명 코팅, 필름 톤. */
    private static final String CAR_FS = SRGB
            + "varying highp vec3 vP;varying highp vec3 vN;\n"
            + "uniform vec3 uEye,uColor,uRange;uniform vec4 uLook;uniform float uCoat,uPlain,uAlpha;\n"
            + "uniform sampler2D uEnv0,uEnv1,uEnv2;\n"
            + "vec2 around(vec3 d){return vec2(atan(d.x,-d.z)*0.15915494+0.5,asin(clamp(d.y,-1.0,1.0))*0.31830989+0.5);}\n"
            + "vec3 sharp(vec3 d){vec3 t=texture2D(uEnv0,around(d)).rgb;return t*t*uRange.x*0.55;}\n"
            + "vec3 soft(vec3 d){vec3 t=texture2D(uEnv1,around(d)).rgb;return t*t*uRange.y*0.55;}\n"
            + "vec3 diffuseLight(vec3 d){vec3 t=texture2D(uEnv2,around(d)).rgb;return t*t*uRange.z*0.55;}\n"
            + "vec2 dfg(float rough,float nv){vec4 r=rough*vec4(-1.0,-0.0275,-0.572,0.022)+vec4(1.0,0.0425,1.04,-0.04);\n"
            + " float a=min(r.x*r.x,exp2(-9.28*nv))*r.x+r.y;return vec2(-1.04,1.04)*a+r.zw;}\n"
            + "vec3 ggx(vec3 f0,float rough,vec3 n,vec3 v,vec3 l){float a=rough*rough,a2=a*a;vec3 h=normalize(l+v);\n"
            + " float nl=max(dot(n,l),0.0),nv=max(dot(n,v),0.0),nh=max(dot(n,h),0.0),vh=max(dot(v,h),0.0);\n"
            + " float g=0.5/max(nl*sqrt(a2+(1.0-a2)*nv*nv)+nv*sqrt(a2+(1.0-a2)*nl*nl),1e-4),d=nh*nh*(a2-1.0)+1.0;\n"
            + " vec3 f=f0+(1.0-f0)*pow(1.0-vh,5.0);return f*g*a2/(3.14159265*d*d)*nl*1.6;}\n"
            + "vec3 film(vec3 c){c=mat3(0.59719,0.076,0.0284,0.35458,0.90834,0.13383,0.04823,0.01566,0.83777)*(c/0.6);\n"
            + " c=(c*(c+0.0245786)-0.000090537)/(c*(0.983729*c+0.432951)+0.238081);\n"
            + " return mat3(1.60475,-0.10208,-0.00327,-0.53108,1.10813,-0.07276,-0.07367,-0.00605,1.07602)*c;}\n"
            + "void main(){\n"
            + " if(uPlain>0.5){gl_FragColor=vec4(srgb(film(uColor)),uAlpha);return;}\n"
            + " vec3 v=normalize(uEye-vP),n=normalize(vN);if(dot(n,v)<0.0)n=-n;\n"
            + " vec3 l=vec3(-0.34874292,0.81373347,0.46499055);float nv=max(dot(n,v),0.0);\n"
            + " vec3 r=reflect(-v,n),f0=mix(vec3(0.04),uColor,uLook.x);vec2 f=dfg(uLook.y,nv);\n"
            + " float r4=uLook.y*uLook.y*uLook.y*uLook.y;vec3 rr=normalize(mix(r,n,r4));\n"
            + " vec3 light=uLook.w<0.5?sharp(rr):uLook.w<1.5?soft(rr):diffuseLight(rr);\n"
            + " vec3 single=f0*f.x+f.y;float ess=f.x+f.y;vec3 avg=f0+(1.0-f0)*0.047619;\n"
            + " vec3 multi=single*avg/(1.0-(1.0-ess)*avg)*(1.0-ess);\n"
            + " vec3 base=uColor*(1.0-uLook.x);\n"
            + " vec3 c=base*(diffuseLight(n)*(1.0-single-multi)+max(dot(n,l),0.0)*1.6*0.31830989);\n"
            + " c+=light*(single+multi)+ggx(f0,uLook.y,n,v,l);\n"
            + " if(uLook.z>0.5){float fc=0.04+0.96*pow(1.0-nv,5.0);vec2 g=dfg(uCoat,nv);\n"
            + "  c=c*(1.0-fc)+sharp(r)*(0.04*g.x+g.y)+ggx(vec3(0.04),max(uCoat,0.045),n,v,l);}\n"
            + " gl_FragColor=vec4(srgb(film(c)),uAlpha);}";

    private void ensureGl() throws IOException {
        if (carProgram != 0) return;
        display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY);
        int[] version = new int[2];
        if (display == EGL14.EGL_NO_DISPLAY || !EGL14.eglInitialize(display, version, 0, version, 1)) {
            throw new IllegalStateException("EGL display");
        }
        EGLConfig config = config(4, 24);
        if (config == null) config = config(4, 16);
        if (config == null) config = config(0, 16);
        if (config == null) throw new IllegalStateException("EGL config");
        gl = EGL14.eglCreateContext(display, config, EGL14.EGL_NO_CONTEXT,
                new int[] {EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE}, 0);
        surface = EGL14.eglCreatePbufferSurface(display, config,
                new int[] {EGL14.EGL_WIDTH, WIDTH, EGL14.EGL_HEIGHT, HEIGHT, EGL14.EGL_NONE}, 0);
        if (gl == EGL14.EGL_NO_CONTEXT || surface == EGL14.EGL_NO_SURFACE
                || !EGL14.eglMakeCurrent(display, surface, surface, gl)) {
            throw new IllegalStateException("EGL context");
        }
        GLES20.glDisable(GLES20.GL_CULL_FACE);
        flatProgram = program(FLAT_VS, FLAT_FS);
        shadowProgram = program(SHADOW_VS, SHADOW_FS);
        glowProgram = program(GLOW_VS, GLOW_FS);
        markProgram = program(MARK_VS, MARK_FS);
        loadCar();
        loadLight();
        carProgram = program(CAR_VS, CAR_FS);
        clayProgram = program(CLAY_VS, CLAY_FS);
    }

    private EGLConfig config(int samples, int depth) {
        int[] attrs = {EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT, EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
                EGL14.EGL_DEPTH_SIZE, depth, EGL14.EGL_SAMPLE_BUFFERS, samples > 0 ? 1 : 0, EGL14.EGL_SAMPLES, samples,
                EGL14.EGL_NONE};
        EGLConfig[] configs = new EGLConfig[1];
        int[] count = new int[1];
        return EGL14.eglChooseConfig(display, attrs, 0, configs, 0, 1, count, 0) && count[0] > 0 ? configs[0] : null;
    }

    private static int program(String vertex, String fragment) {
        int program = GLES20.glCreateProgram();
        for (int i = 0; i < 2; i++) {
            int shader = GLES20.glCreateShader(i == 0 ? GLES20.GL_VERTEX_SHADER : GLES20.GL_FRAGMENT_SHADER);
            GLES20.glShaderSource(shader, i == 0 ? vertex : fragment);
            GLES20.glCompileShader(shader);
            int[] ok = new int[1];
            GLES20.glGetShaderiv(shader, GLES20.GL_COMPILE_STATUS, ok, 0);
            if (ok[0] == 0) throw new IllegalStateException("shader: " + GLES20.glGetShaderInfoLog(shader));
            GLES20.glAttachShader(program, shader);
            GLES20.glDeleteShader(shader);
        }
        GLES20.glLinkProgram(program);
        int[] ok = new int[1];
        GLES20.glGetProgramiv(program, GLES20.GL_LINK_STATUS, ok, 0);
        if (ok[0] == 0) throw new IllegalStateException("link: " + GLES20.glGetProgramInfoLog(program));
        return program;
    }

    private void loadCar() throws IOException {
        ByteBuffer data = asset("tesla_car.bin");
        if (data.getInt() != 0x52414354) throw new IOException("tesla_car.bin");   // "TCAR"
        data.getShort();
        int parts = data.getShort(), vertices = data.getInt(), indices = data.getInt();
        if (parts != PART_COLOR.length) throw new IOException("tesla_car.bin parts");
        own = shape(data, 0.0001f, vertices, indices, 12, PART_COLOR.length);
        data = asset("tesla_clay.bin");
        if (data.getInt() != 0x594C4354 || data.getShort() != 1 || data.getShort() != 4) throw new IOException("tesla_clay.bin");   // "TCLY"
        for (int i = CAR; i <= PERSON; i++) shapes[i] = shape(data, data.getFloat(), data.getInt(), data.getInt(), 8, 0);
    }

    /** 이어지는 부품 범위, 꼭짓점, 순서를 읽어 GPU 에 올린다. */
    private static Shape shape(ByteBuffer data, float unit, int vertices, int indices, int stride, int parts) {
        Shape out = new Shape();
        out.unit = unit;
        out.count = indices;
        out.ranges = new int[parts * 2];
        for (int i = 0; i < out.ranges.length; i++) out.ranges[i] = data.getInt();
        int[] buffers = new int[2];
        GLES20.glGenBuffers(2, buffers, 0);
        out.vertices = buffers[0];
        out.indices = buffers[1];
        ByteBuffer v = direct(data, vertices * stride), n = direct(data, indices * 2);
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, out.vertices);
        GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, v.remaining(), v, GLES20.GL_STATIC_DRAW);
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
        GLES20.glBindBuffer(GLES20.GL_ELEMENT_ARRAY_BUFFER, out.indices);
        GLES20.glBufferData(GLES20.GL_ELEMENT_ARRAY_BUFFER, n.remaining(), n, GLES20.GL_STATIC_DRAW);
        GLES20.glBindBuffer(GLES20.GL_ELEMENT_ARRAY_BUFFER, 0);
        return out;
    }

    private void loadLight() throws IOException {
        ByteBuffer data = asset("tesla_env.bin");
        if (data.getInt() != 0x564E4554 || data.getInt() != 3) throw new IOException("tesla_env.bin");   // "TENV"
        GLES20.glGenTextures(3, envTextures, 0);
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1);
        for (int i = 0; i < 3; i++) {
            int w = data.getShort(), h = data.getShort();
            envRange[i] = data.getFloat();
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, envTextures[i]);
            GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGB, w, h, 0, GLES20.GL_RGB,
                    GLES20.GL_UNSIGNED_BYTE, direct(data, w * h * 3));
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR);
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR);
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_REPEAT);
            GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE);
        }
    }

    private ByteBuffer asset(String name) throws IOException {
        try (InputStream in = context.getAssets().open(name)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] chunk = new byte[16384];
            for (int n; (n = in.read(chunk)) > 0; ) out.write(chunk, 0, n);
            return ByteBuffer.wrap(out.toByteArray()).order(ByteOrder.LITTLE_ENDIAN);
        }
    }

    private static ByteBuffer direct(ByteBuffer from, int size) {
        byte[] bytes = new byte[size];
        from.get(bytes);
        ByteBuffer out = ByteBuffer.allocateDirect(size).order(ByteOrder.nativeOrder());
        out.put(bytes);
        out.position(0);
        return out;
    }

    void release() {
        frameReady = false;
        carProgram = clayProgram = flatProgram = shadowProgram = glowProgram = markProgram = 0;
        if (display != EGL14.EGL_NO_DISPLAY) {
            EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT);
            if (surface != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(display, surface);
            if (gl != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(display, gl);
        }
        // 디스플레이는 끊지 않는다: G80모드의 3D(ModelWorldGL)가 같은 디스플레이를 쓴다.
        display = EGL14.EGL_NO_DISPLAY;
        surface = EGL14.EGL_NO_SURFACE;
        gl = EGL14.EGL_NO_CONTEXT;
    }
}
