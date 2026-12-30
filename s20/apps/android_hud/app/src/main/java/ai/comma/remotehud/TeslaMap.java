package ai.comma.remotehud;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.Rect;

/**
 * 테슬라모드의 지도 칸: 내비 앱이 보낸 지도 그림을 검은 화면에 어울리는 어두운 지도로 바꾼다. 낮의 밝은 화면에서는 낮 지도를 그대로 두고 밤 지도는 밝게 뒤집는다.
 *
 * 하얀 낮 지도는 밝기를 뒤집고(땅은 거의 검게, 길은 회색, 글자는 밝게), 어두운 밤 지도는 톤만 맞춘다.
 * 경로와 교통 정보처럼 진한 색은 색을 살리고, 내비 앱의 하얗고 둥근 내 차 표시는 그대로 둔다. 새 지도 그림이 올 때 한 번만 계산한다. 렌더 스레드에서만 쓴다.
 */
final class TeslaMap {
    private static final int THEME_COLS = 16, THEME_ROWS = 12;
    /** 밝기 0~255 → 바꾼 밝기: {원래, 바꾼 값} 사이를 곧게 잇는다. */
    private static final int[] DAY = curve(0, 226, 70, 214, 130, 150, 190, 74, 220, 36, 236, 22, 244, 26, 255, 62);
    private static final int[] NIGHT = curve(0, 6, 28, 14, 48, 24, 75, 52, 110, 96, 170, 168, 255, 226),
            LIGHT = curve(0, 214, 28, 226, 60, 240, 90, 252, 130, 200, 170, 90, 255, 24);   // 밤 지도를 밝은 화면에(터널 등)

    private final Bitmap pane;
    private final Canvas canvas;
    private final int[] pixels;
    private final int[] sample = new int[THEME_COLS * THEME_ROWS];
    private final Matrix place = new Matrix();
    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final int width, height;
    private boolean night, bright;              // bright: 밝은 화면
    private long key = Long.MIN_VALUE;
    private Bitmap from;

    TeslaMap(int width, int height) {
        this.width = width;
        this.height = height;
        pane = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        canvas = new Canvas(pane);
        pixels = new int[width * height];
    }

    void setDay(boolean on) {
        if (on == bright) return;
        bright = on;
        key = Long.MIN_VALUE;
    }

    /**
     * source: map 에서 쓰는 부분. 그 부분이 fullWidth x height 크기로 놓이고 칸은 그 가운데를 본다.
     * 같은 그림(key)이면 지난 결과를 그대로 준다. markerY: 내 차 표시의 세로 자리(map 높이에 대한 비율, 모르면 음수).
     */
    Bitmap toned(Bitmap map, Rect source, float fullWidth, long key, float markerY) {
        if (key == this.key && map == from) return pane;
        float scale = height / (float) source.height();
        place.setScale(fullWidth / source.width(), scale);
        place.preTranslate(-source.left, -source.top);
        place.postTranslate((width - fullWidth) / 2f, 0f);
        canvas.drawColor(bright ? TeslaWorldGL.DAY_BACKGROUND : TeslaWorldGL.BACKGROUND);
        canvas.drawBitmap(map, place, paint);
        pane.getPixels(pixels, 0, width, 0, 0, width, height);
        look();
        if (bright && !night) {
            this.key = key;
            from = map;
            return pane;
        }
        float cx = width / 2f + ((map.getWidth() / 2f - source.left) / source.width() - 0.5f) * fullWidth;
        float cy = (map.getHeight() * markerY - source.top) * scale;
        float[] marker = markerY <= 0f ? null : disc(pixels, width, height, cx, cy);
        int[] kept = marker == null ? null : part(marker);
        tone(pixels, bright ? LIGHT : night ? NIGHT : DAY);
        if (kept != null) restore(marker, kept);
        pane.setPixels(pixels, 0, width, 0, 0, width, height);
        this.key = key;
        from = map;
        return pane;
    }

    Bitmap last() {
        return from == null ? null : pane;
    }

    /** 이 그림이 낮 지도인지 밤 지도인지. 확실하지 않으면 앞의 판단을 둔다. */
    private void look() {
        int n = 0;
        for (int row = 0; row < THEME_ROWS; row++) {
            int y = (int) (height * (0.15f + 0.7f * (row + 0.5f) / THEME_ROWS));
            for (int col = 0; col < THEME_COLS; col++) sample[n++] = pixels[y * width + (int) (width * (col + 0.5f) / THEME_COLS)];
        }
        int theme = MapThemePolicy.classify(sample);
        if (theme == MapThemePolicy.DAY) night = false;
        else if (theme == MapThemePolicy.NIGHT) night = true;
        else if (from == null) night = brightness(sample) < 110;
    }

    /**
     * 하얗고 둥근 표시의 {가운데 x, y, 가로 반지름, 세로 반지름}. 가운데에서 사방으로 나가며 하얀 곳이 끝나는 데를 재고, 그것이 한
     * 타원에 맞을 때만 준다. 아니면 null: 하얀 길을 표시로 잘못 알고 밝게 남기지 않게.
     */
    static float[] disc(int[] pixels, int width, int height, float cx, float cy) {
        // 알려 준 자리가 조금 어긋날 수 있다: 찾은 가운데에서 다시 잰다
        for (int i = 0; i < 2; i++) {
            float[] middle = around(pixels, width, height, cx, cy, false);
            if (middle == null) return null;
            cx = middle[0];
            cy = middle[1];
        }
        return around(pixels, width, height, cx, cy, true);
    }

    private static float[] around(int[] pixels, int width, int height, float cx, float cy, boolean fit) {
        final int rays = 48;
        final float most = height * 0.16f;
        float[] x = new float[rays], y = new float[rays];
        boolean[] ends = new boolean[rays];
        for (int i = 0; i < rays; i++) {
            double a = 2 * Math.PI * i / rays;
            float dx = (float) Math.cos(a), dy = (float) Math.sin(a);
            int whites = 0;
            for (float r = 0f; r < most; r += 1f) {
                int px = Math.round(cx + dx * r), py = Math.round(cy + dy * r);
                if (px < 0 || px >= width || py < 0 || py >= height) break;
                int c = pixels[py * width + px], low = Math.min(c >> 16 & 255, Math.min(c >> 8 & 255, c & 255));
                if (low >= 238) whites++;
                else if (whites >= 3) {
                    x[i] = dx * r;
                    y[i] = dy * r;
                    ends[i] = true;
                    break;
                }
            }
        }
        // 마주 보는 두 끝으로 가운데를 바로잡는다
        float mx = 0f, my = 0f;
        int pairs = 0;
        for (int i = 0; i < rays / 2; i++) {
            if (!ends[i] || !ends[i + rays / 2]) continue;
            mx += (x[i] + x[i + rays / 2]) / 2f;
            my += (y[i] + y[i + rays / 2]) / 2f;
            pairs++;
        }
        if (pairs < rays / 2 * 0.7f) return null;
        mx /= pairs;
        my /= pairs;
        if (!fit) return new float[]{cx + mx, cy + my};
        // u x² + v y² = 1
        double xx = 0, xy = 0, yy = 0, bx = 0, by = 0;
        for (int i = 0; i < rays; i++) {
            if (!ends[i]) continue;
            double u = (x[i] - mx) * (x[i] - mx), v = (y[i] - my) * (y[i] - my);
            xx += u * u;
            xy += u * v;
            yy += v * v;
            bx += u;
            by += v;
        }
        double det = xx * yy - xy * xy, u = (bx * yy - by * xy) / det, v = (by * xx - bx * xy) / det;
        if (!(u > 0) || !(v > 0)) return null;
        float a = (float) (1 / Math.sqrt(u)), b = (float) (1 / Math.sqrt(v));
        if (!(a >= height * 0.015f && a < most && b >= height * 0.01f && b < most && b < 1.4f * a && a < 4f * b)) return null;
        int good = 0;
        for (int i = 0; i < rays; i++) {
            if (ends[i] && Math.abs(Math.hypot((x[i] - mx) / a, (y[i] - my) / b) - 1) < 0.14) good++;
        }
        return good < rays * 0.75f ? null : new float[]{cx + mx, cy + my, a, b};
    }

    /** 표시 둘레의 번지는 테두리까지 */
    private static final float RIM = 1.16f;

    private int[] part(float[] m) {
        int l = Math.max(0, (int) (m[0] - m[2] * RIM)), t = Math.max(0, (int) (m[1] - m[3] * RIM));
        int w = Math.min(width, (int) (m[0] + m[2] * RIM) + 1) - l, h = Math.min(height, (int) (m[1] + m[3] * RIM) + 1) - t;
        int[] out = new int[4 + w * h];
        out[0] = l;
        out[1] = t;
        out[2] = w;
        out[3] = h;
        for (int y = 0; y < h; y++) System.arraycopy(pixels, (t + y) * width + l, out, 4 + y * w, w);
        return out;
    }

    private void restore(float[] m, int[] kept) {
        for (int y = 0; y < kept[3]; y++) {
            for (int x = 0; x < kept[2]; x++) {
                float far = (float) Math.hypot((kept[0] + x - m[0]) / m[2], (kept[1] + y - m[1]) / m[3]);
                int k = Math.round(256f * clamp01((RIM - far) / (RIM - 1.02f)));
                if (k <= 0) continue;
                int i = (kept[1] + y) * width + kept[0] + x, a = pixels[i], b = kept[4 + y * kept[2] + x];
                int red = (a >> 16 & 255) * (256 - k) + (b >> 16 & 255) * k >> 8, green = (a >> 8 & 255) * (256 - k) + (b >> 8 & 255) * k >> 8;
                pixels[i] = 0xFF000000 | red << 16 | green << 8 | (a & 255) * (256 - k) + (b & 255) * k >> 8;
            }
        }
    }

    private static float clamp01(float v) {
        return Math.max(0f, Math.min(1f, v));
    }

    private static int brightness(int[] pixels) {
        long sum = 0L;
        for (int c : pixels) sum += 54 * (c >> 16 & 255) + 183 * (c >> 8 & 255) + 19 * (c & 255) >> 8;
        return (int) (sum / pixels.length);
    }

    static void tone(int[] pixels, int[] curve) {
        for (int i = 0; i < pixels.length; i++) {
            int c = pixels[i], r = c >> 16 & 255, g = c >> 8 & 255, b = c & 255;
            int y = 54 * r + 183 * g + 19 * b >> 8;
            int hi = Math.max(r, Math.max(g, b)), spread = hi - Math.min(r, Math.min(g, b));
            int to = curve[y];
            // 땅·길·글자: 새 밝기에 아주 옅은 남색만. 공원과 물은 색을 조금 남긴다(색이 거의 없으면 그림의 얼룩일 뿐이다).
            int keep = clamp((spread - 16) * 7, 0, 160);
            int nr = (to * 236 >> 8) + ((r - y) * keep >> 8), ng = (to * 248 >> 8) + ((g - y) * keep >> 8), nb = to + (to >> 4) + ((b - y) * keep >> 8);
            // 진한 색(경로, 교통): 원래 색을 살짝만 낮춰 그대로. vivid 0~256.
            int vivid = spread < 60 ? 0 : clamp((spread * 256 / hi - 115) * 4, 0, 256);
            if (vivid > 0) {
                vivid = Math.min(vivid, (spread - 60) * 6);
                int rest = 256 - vivid;
                nr = nr * rest + (r * 235 >> 8) * vivid >> 8;
                ng = ng * rest + (g * 235 >> 8) * vivid >> 8;
                nb = nb * rest + (b * 235 >> 8) * vivid >> 8;
            }
            pixels[i] = 0xFF000000 | clamp(nr, 0, 255) << 16 | clamp(ng, 0, 255) << 8 | clamp(nb, 0, 255);
        }
    }

    private static int clamp(int v, int lo, int hi) {
        return v < lo ? lo : Math.min(v, hi);
    }

    private static int[] curve(int... points) {
        int[] out = new int[256];
        for (int i = 0, k = 0; i < 256; i++) {
            while (k + 4 < points.length && i > points[k + 2]) k += 2;
            out[i] = points[k + 1] + Math.round((points[k + 3] - points[k + 1]) * (i - points[k]) / (float) (points[k + 2] - points[k]));
        }
        return out;
    }
}
