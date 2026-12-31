package ai.comma.remotehud;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffColorFilter;
import android.graphics.PorterDuffXfermode;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.os.SystemClock;
import android.text.TextPaint;
import android.text.TextUtils;

import org.json.JSONObject;

import java.util.Locale;

/**
 * 테슬라모드 화면(1920x720)의 글자·칸: 왼쪽 속도, 가운데 회전 안내·도착정보, 오른쪽 온도·시계.
 * 3D 도로(TeslaWorldGL), 지도, 경고 팝업은 HudService.drawTeslaFrame 이 이 그림 사이사이에 놓는다.
 */
final class TeslaView {
    static final float CENTER_X = 960f;
    /** 오른쪽 지도 칸 */
    static final float MAP_LEFT = 1330f, MAP_RIGHT = 1920f, MAP_TOP = 92f, MAP_BOTTOM = 712f;
    static final float MAP_CX = (MAP_LEFT + MAP_RIGHT) / 2f;

    private static final int WHITE = Color.WHITE;
    /** 밤과 낮의 색. 차례는 colors() 와 같다. */
    private static final int[] NIGHT = {TeslaWorldGL.BACKGROUND, Color.WHITE, Color.rgb(230, 234, 240), Color.rgb(169, 178, 192), Color.rgb(139, 149, 165),
            Color.rgb(104, 113, 131), Color.rgb(74, 82, 98), Color.rgb(42, 48, 59), Color.rgb(38, 43, 53), Color.rgb(58, 66, 82),
            Color.rgb(77, 155, 255), Color.rgb(255, 72, 64), Color.argb(242, 18, 24, 36), Color.rgb(36, 48, 70), Color.argb(232, 13, 18, 28),
            Color.rgb(255, 148, 118)};
    private static final int[] DAY = {TeslaWorldGL.DAY_BACKGROUND, Color.rgb(20, 24, 31), Color.rgb(32, 37, 45), Color.rgb(82, 91, 104), Color.rgb(88, 97, 110),
            Color.rgb(106, 115, 128), Color.rgb(160, 168, 179), Color.rgb(198, 204, 212), Color.rgb(200, 206, 214), Color.rgb(186, 193, 202),
            Color.rgb(20, 108, 230), Color.rgb(214, 40, 34), Color.argb(244, 255, 255, 255), Color.rgb(204, 210, 218), Color.argb(238, 243, 245, 248),
            Color.rgb(190, 70, 30)};
    private int background, ink, inkSoft, label, soft, scale, faint, track, empty, rule, blue, red, card, cardEdge, cardLow, notice;
    private boolean day;
    private final PorterDuffColorFilter dayIcon = new PorterDuffColorFilter(DAY[1], PorterDuff.Mode.SRC_IN);
    private static final float LEFT_X = 260f, BAR_W = 372f;
    /** 설정속도 옆 핸들: 반지름, 다음 글자까지, 세로 자리. 그림은 부르는 쪽이 wheelX 에 그린다(NaN 이면 없음). */
    static final float WHEEL_R = 33f, WHEEL_Y = 452f;
    private static final float WHEEL_W = 88f;
    float wheelX = Float.NaN;
    static final float BAR_LEFT = 74f, FUEL_Y = 643f;

    private static final PorterDuffXfermode ERASE = new PorterDuffXfermode(PorterDuff.Mode.DST_OUT);

    private final Typeface light, bold;
    private final RectF box = new RectF();
    private final Path shape = new Path();
    private final TextPaint fit = new TextPaint();
    private final Shader nightGlow = new LinearGradient(0f, 600f, 0f, 720f, 0x000F7A3C, 0x990F7A3C, Shader.TileMode.CLAMP),
            dayGlow = new LinearGradient(0f, 600f, 0f, 720f, 0x002FBF73, 0x8C2FBF73, Shader.TileMode.CLAMP);
    private Shader fadeLeft, fadeRight;
    private final Shader mapLeft = fade(MAP_LEFT, 0f, MAP_LEFT + 130f, 0f, Color.BLACK), mapRight = fade(MAP_RIGHT, 0f, MAP_RIGHT - 90f, 0f, Color.BLACK),
            mapTop = fade(0f, MAP_TOP, 0f, MAP_TOP + 90f, Color.BLACK), mapBottom = fade(0f, MAP_BOTTOM, 0f, MAP_BOTTOM - 130f, Color.BLACK);

    // 회전 안내 막대: 이 회전 안내가 처음 나왔을 때의 거리
    private String turnKey = "";
    private int turnFrom, turnLast;

    TeslaView(Context context) {
        light = Typeface.createFromAsset(context.getAssets(), "tesla_r.ttf");
        bold = Typeface.createFromAsset(context.getAssets(), "tesla_b.ttf");
        colors(NIGHT);
    }

    /** 낮에는 밝은 바탕에 어두운 글자. */
    void setDay(boolean on) {
        if (on == day) return;
        day = on;
        colors(on ? DAY : NIGHT);
    }

    private float fadeTo(boolean left) {
        return left ? day ? 780f : 690f : day ? 1150f : 1230f;
    }

    int background() {
        return background;
    }

    private void colors(int[] set) {
        background = set[0];
        ink = set[1];
        inkSoft = set[2];
        label = set[3];
        soft = set[4];
        scale = set[5];
        faint = set[6];
        track = set[7];
        empty = set[8];
        rule = set[9];
        blue = set[10];
        red = set[11];
        card = set[12];
        cardEdge = set[13];
        cardLow = set[14];
        notice = set[15];
        // 낮에는 도로가 바탕보다 어두워 옆이 얼룩처럼 보인다: 더 넓게 흐린다
        fadeLeft = fade(500f, 0f, fadeTo(true), 0f, background);
        fadeRight = fade(1400f, 0f, fadeTo(false), 0f, background);
    }

    /** 바탕색에서 투명으로. 곧은 기울기는 끝선이 보여 부드러운 곡선으로 나눈다. */
    private static Shader fade(float x0, float y0, float x1, float y1, int color) {
        int[] colors = new int[9];
        float[] at = new float[9];
        for (int i = 0; i < 9; i++) {
            float t = i / 8f, k = 1f - t * t * (3f - 2f * t);
            at[i] = t;
            colors[i] = Math.round(255f * k) << 24 | color & 0xFFFFFF;
        }
        return new LinearGradient(x0, y0, x1, y1, colors, at, Shader.TileMode.CLAMP);
    }

    void world(Canvas c, Paint p, Bitmap frame) {
        reset(p);
        c.drawBitmap(frame, TeslaWorldGL.LEFT, 0f, p);
        shade(c, p, fadeLeft, 499f, 0f, fadeTo(true), 720f);
        shade(c, p, fadeRight, fadeTo(false), 0f, 1401f, 720f);
    }

    /** 지도 칸을 따로 그리기 시작한다. endMap 이 가장자리를 지우고 3D 화면 위에 얹는다. */
    int beginMap(Canvas c) {
        return c.saveLayer(MAP_LEFT, MAP_TOP, MAP_RIGHT, MAP_BOTTOM, null);
    }

    void endMap(Canvas c, Paint p, int save) {
        reset(p);
        p.setXfermode(ERASE);
        shade(c, p, mapLeft, MAP_LEFT - 1f, MAP_TOP - 1f, MAP_LEFT + 130f, MAP_BOTTOM + 1f);
        shade(c, p, mapRight, MAP_RIGHT - 90f, MAP_TOP - 1f, MAP_RIGHT, MAP_BOTTOM + 1f);
        shade(c, p, mapTop, MAP_LEFT - 1f, MAP_TOP - 1f, MAP_RIGHT, MAP_TOP + 90f);
        shade(c, p, mapBottom, MAP_LEFT - 1f, MAP_BOTTOM - 130f, MAP_RIGHT, MAP_BOTTOM + 1f);
        p.setXfermode(null);
        c.restoreToCount(save);
    }

    void glow(Canvas c, Paint p) {
        reset(p);
        shade(c, p, day ? dayGlow : nightGlow, 0f, 600f, 1920f, 720f);
    }

    // ── 왼쪽: 기어, 제한속도, 속도, 설정속도, 차간 ──────────────────────────

    void left(Canvas c, Paint p, JSONObject s, boolean speedLive, boolean live, boolean enabled, boolean overCamera) {
        reset(p);
        String gear = live ? s.optString("gear", "") : "";
        float x = 78f;
        for (String g : new String[] {"P", "R", "N", "D"}) {
            text(c, p, g, x, 67f, 26f, bold, g.equals(gear) ? blue : scale, Paint.Align.LEFT);
            x += p.measureText(g) + 26f;
        }

        int speed = s.optInt("speed", 0);
        String shown = speedLive ? Integer.toString(speed) : "--";
        p.setLetterSpacing(speed > 99 ? -0.047f : -0.038f);
        text(c, p, shown, LEFT_X, 317f, 212f, light, overCamera ? red : speedLive ? ink : faint, Paint.Align.CENTER);
        p.setLetterSpacing(0f);
        text(c, p, "km/h", LEFT_X, 383f, 25f, bold, day ? soft : Color.rgb(124, 134, 150), Paint.Align.CENTER);

        // 핸들, 설정속도, 감속 이유
        int set = live ? s.optInt("set", 0) : 0;
        String setText = set > 0 ? Integer.toString(set) : "--";
        int apply = live && enabled ? HudService.appliedSpeed(s) : -1;
        String source = s.optString("applySource", "");
        float setW = measure(p, setText, 66f, light), badgeW = 0f;
        if (apply >= 0) {
            badgeW = Math.max(measure(p, Integer.toString(apply), 44f, bold),
                    source.isEmpty() ? 0f : measure(p, source, 19f, bold) + 20f);
        }
        x = LEFT_X - ((live ? WHEEL_W : 0f) + setW + (apply >= 0 ? 26f + badgeW : 0f)) / 2f;
        wheelX = live ? x + WHEEL_R : Float.NaN;
        if (live) x += WHEEL_W;
        text(c, p, setText, x, 475f, 66f, light, enabled ? ink : faint, Paint.Align.LEFT);
        x += setW + 26f;
        if (apply >= 0) {
            text(c, p, Integer.toString(apply), x + badgeW / 2f, 453f, 44f, bold, ink, Paint.Align.CENTER);
            if (!source.isEmpty()) {
                fill(c, p, x + badgeW / 2f - (measure(p, source, 19f, bold) + 20f) / 2f, 466f,
                        x + badgeW / 2f + (measure(p, source, 19f, bold) + 20f) / 2f, 491f, 6f, Color.rgb(255, 171, 46));
                text(c, p, source, x + badgeW / 2f, 484f, 19f, bold, Color.rgb(26, 18, 4), Paint.Align.CENTER);
            }
        }

        fill(c, p, BAR_LEFT, 520f, BAR_LEFT + BAR_W, 526f, 3f, track);
        if (speedLive && speed > 0) {
            fill(c, p, BAR_LEFT, 520f, BAR_LEFT + BAR_W * Math.min(200, speed) / 200f, 526f, 3f, ink);
        }
        if (set > 0) {
            float mark = BAR_LEFT + BAR_W * Math.min(200, set) / 200f;
            fill(c, p, mark - 2f, 513f, mark + 3f, 533f, 2f, enabled ? ink : soft);
        }
        for (int i = 0; i <= 4; i++) {
            text(c, p, Integer.toString(i * 50), 66f + i * 94f, 552f, 16f, bold, scale, Paint.Align.CENTER);
        }
        int gap = enabled ? s.optInt("gap", 0) : 0;
        for (int i = 0; i < 4; i++) {
            float left = BAR_LEFT + i * 95.5f;
            fill(c, p, left, 578f, left + 85.5f, 592f, 7f, i < gap ? ink : empty);
        }
        if (live) sign(c, p, s);
    }

    /** 차간 막대 아래 한 줄: 주행가능거리(주유기 그림 옆)와 연료 막대. 음수 거리는 모르는 값. */
    void fuel(Canvas c, Paint p, double km, int cells, int of) {
        reset(p);
        boolean known = Double.isFinite(km) && km >= 0d, low = known && cells <= 2;
        String range = known ? Long.toString(Math.round(km)) : "--";
        text(c, p, range, BAR_LEFT + 34f, FUEL_Y, 32f, bold, low ? red : known ? ink : faint, Paint.Align.LEFT);
        text(c, p, "km", BAR_LEFT + 40f + measure(p, range, 32f, bold), FUEL_Y, 20f, bold, soft, Paint.Align.LEFT);
        float left = 258f, right = 424f, y = FUEL_Y - 11f;
        text(c, p, "E", left - 10f, y + 7f, 19f, bold, low ? red : soft, Paint.Align.RIGHT);
        text(c, p, "F", right + 10f, y + 7f, 19f, bold, soft, Paint.Align.LEFT);
        fill(c, p, left, y - 4f, right, y + 4f, 4f, track);
        if (cells > 0) fill(c, p, left, y - 4f, left + (right - left) * cells / of, y + 4f, 4f, low ? red : ink);
    }

    /** 왼쪽 맨 아래에 작게: 이 폰의 CPU 온도와 사용량. 음수는 모르는 값. */
    void phone(Canvas c, Paint p, String name, float temp, float cpu) {
        reset(p);
        int value = day ? inkSoft : Color.rgb(200, 206, 216);
        String label = name + " CPU", heat = temp < 0f ? "--" : Math.round(temp) + "°C", use = cpu < 0f ? "--" : Math.round(cpu) + "%";
        // 자리는 두 자리 숫자로 잡아 둔다: 값의 폭이 바뀔 때마다 줄 전체가 움직이면 깜박이는 것처럼 보인다.
        float a = measure(p, label, 20f, bold) + 16f, b = measure(p, "88°C", 26f, bold) + 18f;
        float x = LEFT_X - (a + b + measure(p, "88%", 26f, bold)) / 2f;
        text(c, p, label, x, 684f, 20f, bold, soft, Paint.Align.LEFT);
        text(c, p, heat, x + a, 684f, 26f, bold, temp >= 70f ? red : value, Paint.Align.LEFT);
        text(c, p, use, x + a + b, 684f, 26f, bold, cpu >= 90f ? red : value, Paint.Align.LEFT);
    }

    /** 제한속도. 과속카메라가 있으면 그 속도와 남은 거리, 방지턱은 그 아래에 남은 거리. */
    private void sign(Canvas c, Paint p, JSONObject s) {
        int camera = s.optInt("camera", 0), cameraDist = s.optInt("cameraDist", 0);
        boolean cam = camera > 0 && cameraDist > 0;
        int value = cam ? camera : s.optInt("limit", 0);
        if (value > 0 && value < 255) {
            p.setColor(Color.rgb(229, 53, 43));
            c.drawCircle(450f, 78f, 42f, p);
            p.setColor(WHITE);
            c.drawCircle(450f, 78f, 32f, p);
            float size = value > 99 ? 30f : 36f;
            text(c, p, Integer.toString(value), 450f, 78f + size * 0.36f, size, bold, Color.rgb(17, 17, 17), Paint.Align.CENTER);
        }
        if (cam) {
            String kind = s.optBoolean("cameraSection") ? "구간 " : s.optBoolean("cameraRearHold") ? "후면 유지 "
                    : s.optBoolean("cameraRear") ? "후면 " : "";
            text(c, p, kind + distance(cameraDist), 450f, 146f, 22f, bold, ink, Paint.Align.CENTER);
            int average = s.optInt("cameraSectionAvg", 0);
            if (s.optBoolean("cameraSection") && average > 0) {
                text(c, p, "평균 " + average, 392f, 86f, 22f, bold, average > camera ? red : ink, Paint.Align.RIGHT);
            }
        }
        int bump = (int) Math.round(s.optDouble("bumpDist", 0d));
        if (bump > 0) {
            // 왼쪽 위는 표시등 줄이라 제한속도 아래에 둔다.
            shape.rewind();
            shape.moveTo(462f, 176f);
            shape.lineTo(492f, 228f);
            shape.lineTo(432f, 228f);
            shape.close();
            p.setStyle(Paint.Style.FILL);
            p.setColor(Color.rgb(255, 196, 40));
            c.drawPath(shape, p);
            p.setColor(Color.rgb(26, 18, 4));
            box.set(445f, 207f, 479f, 234f);
            c.drawArc(box, 180f, 180f, false, p);
            text(c, p, distance(bump), 462f, 254f, 22f, bold, ink, Paint.Align.CENTER);
        }
    }

    // ── 가운데: 앞차, 깜빡이, 회전 안내, 도착정보 ──────────────────────────

    /** 앞차 위에 거리를 크게, 그 옆에 앞차 속도를 작게. 회전 안내 칸 밑으로는 올라가지 않는다. */
    void leadLabel(Canvas c, Paint p, float x, float y, float distance, int speed) {
        reset(p);
        String d = distance < 100f ? String.format(Locale.US, "%.1f", distance) : Integer.toString(Math.round(distance));
        String v = Integer.toString(speed);
        float dw = measure(p, d, 31f, bold), mw = measure(p, "m", 24f, bold), vw = measure(p, v, 19f, bold);
        float left = x - (dw + 5f + mw) / 2f, base = x > 780f && x < 1150f ? Math.max(y - 5f, 213f) : y - 5f;
        // 차 위에서도 읽히게 테두리를 먼저 두른다
        int rim = day ? Color.argb(215, 255, 255, 255) : Color.argb(200, 0, 0, 0);
        outline(c, p, d, left, base, 31f, rim);
        outline(c, p, "m", left + dw + 5f, base, 24f, rim);
        outline(c, p, v, left + dw + 5f + mw + 12f, base, 19f, rim);
        p.setShadowLayer(7f, 0f, 1f, day ? Color.WHITE : Color.BLACK);
        text(c, p, d, left, base, 31f, bold, ink, Paint.Align.LEFT);
        text(c, p, "m", left + dw + 5f, base, 24f, bold, ink, Paint.Align.LEFT);
        text(c, p, v, left + dw + 5f + mw + 12f, base, 19f, bold, day ? inkSoft : Color.rgb(214, 220, 229), Paint.Align.LEFT);
        p.clearShadowLayer();
    }

    private float lightX = Float.NaN, lightY, lightAside;
    private long lightAt;

    /**
     * 앞 신호등을 길 위에. x, y: 그 자리의 화면 좌표, ahead: 몇 m 앞, labelY: 앞차 거리 글자의 밑줄(없으면 NaN). 가까울수록
     * 크고, 위로는 "다음" 칸에 닿지 않는다. 앞차 거리 글자와 겹치면 그 왼쪽으로 비켜난다.
     */
    void trafficLight(Canvas c, Paint p, int lamps, float x, float y, float ahead, float labelX, float labelY) {
        long now = SystemClock.elapsedRealtime();
        float size = LIGHT_SMALL + (LIGHT_LARGE - LIGHT_SMALL) * Math.max(0f, Math.min(1f, (60f - ahead) / 45f));
        float high = 27f * size;
        y = Math.max(LIGHT_TOP + high, Math.min(LIGHT_LOW, y));
        boolean meets = !Float.isNaN(labelY) && labelY - 30f < y + high && Math.abs(labelX - x) < 75f + 98f * size;
        float aside = meets ? labelX - x - 85f - 98f * size : 0f;
        float k = Float.isNaN(lightX) || now - lightAt > 700L ? 1f : 1f - (float) Math.exp(-(now - lightAt) / 250f);
        if (k == 1f) lightX = x;
        lightX += (x - lightX) * k;
        lightY = k == 1f ? y : lightY + (y - lightY) * k;
        lightAside = k == 1f ? aside : lightAside + (aside - lightAside) * k;
        lightAt = now;
        int save = c.save();
        c.translate(lightX + lightAside - (LIGHT_LEFT + 98f) * size, lightY - 71f * size);
        c.scale(size, size);
        trafficLight(c, p, lamps);
        c.restoreToCount(save);
    }

    /** 신호등. 한국 신호등 순서: 빨강, 노랑, 왼쪽 화살표, 초록. 비트 1, 2, 4, 8. 3D 도로가 없을 때는 회전 안내 왼쪽에. */
    void trafficLight(Canvas c, Paint p, int lamps) {
        reset(p);
        box(c, p, LIGHT_LEFT, 44f, LIGHT_LEFT + 196f, 98f, 27f, NIGHT[12], NIGHT[13]);   // 신호등 통은 낮에도 어둡다
        int off = Color.rgb(38, 43, 53), green = Color.rgb(40, 214, 120);
        int[] color = {Color.rgb(255, 59, 48), Color.rgb(255, 190, 30), green, green};
        for (int i = 0; i < 4; i++) {
            float x = LIGHT_LEFT + 29f + 46f * i, y = 71f;
            boolean on = (lamps >> i & 1) != 0;
            if (on) {
                p.setColor(color[i] & 0xFFFFFF | 0x46000000);
                c.drawCircle(x, y, 24f, p);
            }
            p.setColor(on && i != 2 ? color[i] : off);
            c.drawCircle(x, y, 18f, p);
            if (i != 2) continue;
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeWidth(4.5f);
            p.setStrokeCap(Paint.Cap.ROUND);
            p.setStrokeJoin(Paint.Join.ROUND);
            p.setColor(on ? green : Color.rgb(66, 73, 87));
            shape.rewind();
            shape.moveTo(x + 10f, y);
            shape.lineTo(x - 10f, y);
            shape.moveTo(x - 2f, y - 8f);
            shape.lineTo(x - 10f, y);
            shape.lineTo(x - 2f, y + 8f);
            c.drawPath(shape, p);
            p.setStyle(Paint.Style.FILL);
        }
    }

    private static final float LIGHT_LEFT = 532f;
    /** 길 위 신호등: 멀 때와 가까울 때의 크기, "다음" 칸 바로 밑과 가장 낮은 자리(가운데) */
    private static final float LIGHT_SMALL = 0.62f, LIGHT_LARGE = 0.95f, LIGHT_TOP = 188f, LIGHT_LOW = 236f;

    /** 타이어 공기압: 위에서 본 차 그림과 바퀴 넷의 값. 왼쪽 앞, 오른쪽 앞, 왼쪽 뒤, 오른쪽 뒤 차례. */
    void tires(Canvas c, Paint p, String[] value, boolean[] low) {
        reset(p);
        card(c, p, TIRE_X - 74f, 24f, TIRE_X + 74f, 128f, 24f);
        for (int i = 0; i < 4; i++) {
            float x = TIRE_X + (i % 2 == 0 ? -17f : 17f), y = i < 2 ? 56f : 96f;
            fill(c, p, x - 4f, y - 9f, x + 4f, y + 9f, 3f, low[i] ? red : soft);
        }
        fill(c, p, TIRE_X - 14f, 38f, TIRE_X + 14f, 114f, 11f, day ? track : faint);
        fill(c, p, TIRE_X - 10f, 58f, TIRE_X + 10f, 70f, 4f, card);
        fill(c, p, TIRE_X - 10f, 96f, TIRE_X + 10f, 103f, 3f, card);
        for (int i = 0; i < 4; i++) {
            text(c, p, value[i], TIRE_X + (i % 2 == 0 ? -46f : 46f), i < 2 ? 65f : 105f, 26f, bold, low[i] ? red : ink, Paint.Align.CENTER);
        }
    }

    private static final float TIRE_X = 1262f;

    /** 깜빡이: 다음 회전 안내 칸의 왼쪽이나 오른쪽에 초록 화살표. */
    void blinker(Canvas c, Paint p, boolean left) {
        reset(p);
        float k = left ? 1f : -1f, x = CENTER_X - 172f * k, y = 156f;
        shape.rewind();
        shape.moveTo(x - 29f * k, y);
        shape.lineTo(x - 3f * k, y - 22f);
        shape.lineTo(x - 3f * k, y - 9f);
        shape.lineTo(x + 27f * k, y - 9f);
        shape.lineTo(x + 27f * k, y + 9f);
        shape.lineTo(x - 3f * k, y + 9f);
        shape.lineTo(x - 3f * k, y + 22f);
        shape.close();
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(7f);
        p.setStrokeJoin(Paint.Join.ROUND);
        p.setColor(day ? Color.argb(215, 255, 255, 255) : Color.argb(200, 0, 0, 0));
        c.drawPath(shape, p);
        p.setStyle(Paint.Style.FILL);
        p.setColor(day ? Color.rgb(16, 168, 92) : Color.rgb(53, 208, 127));
        c.drawPath(shape, p);
    }

    /** kind: 회전 종류 글자. icon 이 null 이고 side 가 -1/1 이면 꺾인 화살표를 그린다. */
    void turn(Canvas c, Paint p, int dist, String title, String kind, int side, Bitmap icon) {
        reset(p);
        card(c, p, 748f, 24f, 1172f, 128f, 24f);
        arrow(c, p, 772f, 42f, 62f, side, icon);
        float x = 850f + number(c, p, dist, 850f, 88f, 46f, 24f) + 22f;
        x = Math.max(x, 1012f);
        float room = 1172f - 18f - x, size = 25f;
        if (title.isEmpty()) {
            title = kind;
            kind = "";
        }
        while (size > 19f && measure(p, title, size, bold) > room) size -= 1f;
        p.setTextSize(size);
        p.setTypeface(bold);
        fit.set(p);
        title = TextUtils.ellipsize(title, fit, room, TextUtils.TruncateAt.END).toString();
        text(c, p, title, x, kind.isEmpty() ? 80f : 66f, size, bold, ink, Paint.Align.LEFT);
        if (!kind.isEmpty() && !kind.equals(title)) text(c, p, kind, x, 94f, 19f, bold, soft, Paint.Align.LEFT);

        String key = side + title;
        if (!key.equals(turnKey) || dist > turnLast + 80 || turnFrom <= 0) {
            turnKey = key;
            turnFrom = Math.max(300, dist);
        }
        turnLast = dist;
        float done = TeslaWorldGL.clamp(1f - dist / (float) turnFrom, 0.02f, 1f);
        fill(c, p, 772f, 114f, 772f + 376f * done, 118f, 2f, ink);
    }

    void next(Canvas c, Paint p, int dist, int side, Bitmap icon) {
        reset(p);
        shape.rewind();
        box.set(836f, 130f, 1084f, 182f);
        shape.addRoundRect(box, new float[] {0f, 0f, 0f, 0f, 18f, 18f, 18f, 18f}, Path.Direction.CW);
        p.setColor(cardLow);
        c.drawPath(shape, p);
        float label = measure(p, "다음", 20f, bold);
        String[] d = split(dist);
        float w = label + 9f + 30f + 9f + measure(p, d[0], 27f, bold) + 9f + measure(p, d[1], 17f, bold);
        float x = CENTER_X - w / 2f;
        text(c, p, "다음", x, 163f, 20f, bold, soft, Paint.Align.LEFT);
        x += label + 9f;
        arrow(c, p, x, 141f, 30f, side, icon);
        x += 39f;
        text(c, p, d[0], x, 165f, 27f, bold, ink, Paint.Align.LEFT);
        text(c, p, d[1], x + measure(p, d[0], 27f, bold) + 9f, 163f, 17f, bold, soft, Paint.Align.LEFT);
    }

    /** levels: 현재 위치부터 목적지까지의 혼잡도(1 원활 2 서행 3 정체). done: 지나온 비율 0~1. */
    void arrival(Canvas c, Paint p, String clock, int minutes, int metres, String levels, float done) {
        reset(p);
        card(c, p, 736f, 628f, 1184f, 702f, 20f);
        String left = minutes >= 60 ? "(" + minutes / 60 + "시간 " + minutes % 60 + "분)" : "(" + minutes + "분)";
        String km = metres < 10_000 ? String.format(Locale.US, "%.1f", metres / 1000f) : Integer.toString(Math.round(metres / 1000f));
        float a = measure(p, "도착 ", 20f, bold), b = measure(p, clock, 27f, bold), e = minutes > 0 ? measure(p, left, 19f, bold) + 7f : 0f,
                k = measure(p, km, 27f, bold), u = measure(p, "km", 19f, bold) + 6f;
        float x = CENTER_X - (a + b + e + 42f + k + u) / 2f;
        text(c, p, "도착 ", x, 662f, 20f, bold, label, Paint.Align.LEFT);
        text(c, p, clock, x += a, 662f, 27f, bold, ink, Paint.Align.LEFT);
        if (minutes > 0) text(c, p, left, x + b + 7f, 662f, 19f, bold, label, Paint.Align.LEFT);
        x += b + e;
        fill(c, p, x + 20f, 642f, x + 22f, 662f, 0f, rule);
        text(c, p, km, x += 42f, 662f, 27f, bold, ink, Paint.Align.LEFT);
        text(c, p, "km", x + k + 6f, 662f, 19f, bold, label, Paint.Align.LEFT);

        int save = c.save();
        shape.rewind();
        box.set(761f, 677f, 1159f, 684f);
        shape.addRoundRect(box, 3.5f, 3.5f, Path.Direction.CW);
        c.clipPath(shape);
        int n = levels.length();
        if (n == 0) {
            p.setColor(blue);
            c.drawRect(box, p);
        }
        for (int i = 0; i < n; i++) {
            char level = levels.charAt(i);
            p.setColor(level == '1' ? Color.rgb(47, 191, 113) : level == '2' ? Color.rgb(245, 166, 35)
                    : level == '3' ? Color.rgb(236, 75, 67) : Color.rgb(110, 118, 132));
            c.drawRect(761f + 398f * i / n, 677f, 761f + 398f * (i + 1) / n + 0.5f, 684f, p);
        }
        if (done > 0f) {
            p.setColor(rule);
            c.drawRect(761f, 677f, 761f + 398f * Math.min(1f, done), 684f, p);
        }
        c.restoreToCount(save);
    }

    // ── 오른쪽 위: 온도, 시계 ─────────────────────────────────────────────

    void top(Canvas c, Paint p, double temperature, String clock) {
        reset(p);
        text(c, p, clock, 1828f, 67f, 32f, bold, inkSoft, Paint.Align.RIGHT);
        if (!Double.isFinite(temperature) || temperature < -60d || temperature > 80d) return;
        float x = 1828f - measure(p, clock, 32f, bold);
        fill(c, p, x - 22f, 46f, x - 20f, 66f, 0f, rule);
        text(c, p, String.format(Locale.US, "%.1f°C", temperature), x - 42f, 67f, 32f, bold, inkSoft, Paint.Align.RIGHT);
    }

    /** 가운데 아래(위험)나 왼쪽 아래(주의)의 한 줄 경고. */
    void warning(Canvas c, Paint p, String message, float cx, float cy, boolean critical) {
        reset(p);
        float w = measure(p, message, critical ? 34f : 24f, bold) + (critical ? 60f : 40f), h = critical ? 62f : 44f;
        fill(c, p, cx - w / 2f, cy - h / 2f, cx + w / 2f, cy + h / 2f, h / 2f, critical ? Color.rgb(214, 40, 50) : Color.rgb(214, 118, 20));
        text(c, p, message, cx, cy + (critical ? 12f : 9f), critical ? 34f : 24f, bold, WHITE, Paint.Align.CENTER);
    }

    void waiting(Canvas c, Paint p, String message, String detail) {
        reset(p);
        text(c, p, message, CENTER_X, 380f, 34f, bold, notice, Paint.Align.CENTER);
        text(c, p, detail, CENTER_X, 416f, 20f, bold, soft, Paint.Align.CENTER);
    }

    // ── 도구 ─────────────────────────────────────────────────────────────

    private static String distance(int metres) {
        String[] d = split(metres);
        return d[0] + d[1];
    }

    private static String[] split(int metres) {
        return metres >= 1000 ? new String[] {String.format(Locale.US, "%.1f", metres / 1000f), "km"}
                : new String[] {Integer.toString(metres), "m"};
    }

    private float number(Canvas c, Paint p, int metres, float x, float y, float size, float unit) {
        String[] d = split(metres);
        text(c, p, d[0], x, y, size, bold, ink, Paint.Align.LEFT);
        float w = p.measureText(d[0]) + 5f;
        text(c, p, d[1], x + w, y, unit, bold, soft, Paint.Align.LEFT);
        return w + p.measureText(d[1]);
    }

    /** 44x44 칸 기준의 꺾인 화살표(왼쪽 -1, 오른쪽 1) 또는 앱의 회전 그림. */
    private void arrow(Canvas c, Paint p, float x, float y, float size, int side, Bitmap icon) {
        if (side == 0) {
            if (icon == null || icon.isRecycled()) return;
            float w = Math.min(size, size * icon.getWidth() / icon.getHeight()), h = w * icon.getHeight() / icon.getWidth();
            box.set(x + (size - w) / 2f, y + (size - h) / 2f, x + (size + w) / 2f, y + (size + h) / 2f);
            p.setAlpha(255);
            p.setColorFilter(day ? dayIcon : null);
            c.drawBitmap(icon, null, box, p);
            p.setColorFilter(null);
            return;
        }
        int save = c.save();
        c.translate(x, y);
        c.scale(size / 44f, size / 44f);
        if (side > 0) c.scale(-1f, 1f, 22f, 22f);
        shape.rewind();
        shape.moveTo(31f, 40f);
        shape.lineTo(31f, 22f);
        shape.quadTo(31f, 15f, 24f, 15f);
        shape.lineTo(10f, 15f);
        shape.moveTo(18f, 6f);
        shape.lineTo(9f, 15f);
        shape.lineTo(18f, 24f);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(5.4f);
        p.setStrokeCap(Paint.Cap.ROUND);
        p.setStrokeJoin(Paint.Join.ROUND);
        p.setColor(ink);
        c.drawPath(shape, p);
        p.setStyle(Paint.Style.FILL);
        c.restoreToCount(save);
    }

    private void card(Canvas c, Paint p, float l, float t, float r, float b, float radius) {
        box(c, p, l, t, r, b, radius, card, cardEdge);
    }

    private void box(Canvas c, Paint p, float l, float t, float r, float b, float radius, int inside, int edge) {
        fill(c, p, l, t, r, b, radius, inside);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(1f);
        p.setColor(edge);
        box.set(l + 0.5f, t + 0.5f, r - 0.5f, b - 0.5f);
        c.drawRoundRect(box, radius, radius, p);
        p.setStyle(Paint.Style.FILL);
    }

    private void fill(Canvas c, Paint p, float l, float t, float r, float b, float radius, int color) {
        p.setStyle(Paint.Style.FILL);
        p.setColor(color);
        box.set(l, t, r, b);
        c.drawRoundRect(box, radius, radius, p);
    }

    private static void shade(Canvas c, Paint p, Shader shader, float l, float t, float r, float b) {
        p.setColor(Color.BLACK);
        p.setShader(shader);
        c.drawRect(l, t, r, b, p);
        p.setShader(null);
    }

    private static float measure(Paint p, String value, float size, Typeface face) {
        p.setTypeface(face);
        p.setTextSize(size);
        return p.measureText(value);
    }

    private static void text(Canvas c, Paint p, String value, float x, float y, float size, Typeface face, int color, Paint.Align align) {
        p.setStyle(Paint.Style.FILL);
        p.setTypeface(face);
        p.setTextSize(size);
        p.setTextAlign(align);
        p.setColor(color);
        c.drawText(value, x, y, p);
        p.setTextAlign(Paint.Align.LEFT);
    }

    private void outline(Canvas c, Paint p, String value, float x, float y, float size, int color) {
        p.setTypeface(bold);
        p.setTextSize(size);
        p.setTextAlign(Paint.Align.LEFT);
        p.setColor(color);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(4f);
        p.setStrokeJoin(Paint.Join.ROUND);
        c.drawText(value, x, y, p);
        p.setStyle(Paint.Style.FILL);
    }

    private static void reset(Paint p) {
        p.reset();
        p.setAntiAlias(true);
        p.setFilterBitmap(true);
        p.setSubpixelText(true);
        p.setDither(true);   // 패널 프레임은 RGB565: 은은한 번짐에 띠가 보이지 않게
    }
}
