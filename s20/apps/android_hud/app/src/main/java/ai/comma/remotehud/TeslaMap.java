package ai.comma.remotehud;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.Rect;

/**
 * 테슬라모드의 지도 칸: 내비 앱이 보낸 지도 그림을 검은 화면에 어울리는 어두운 지도로 바꾼다.
 *
 * 하얀 낮 지도는 밝기를 뒤집고(땅은 거의 검게, 길은 회색, 글자는 밝게), 어두운 밤 지도는 톤만 맞춘다.
 * 경로와 교통 정보처럼 진한 색은 색을 살린다. 새 지도 그림이 올 때 한 번만 계산한다. 렌더 스레드에서만 쓴다.
 */
final class TeslaMap {
    private static final int THEME_COLS = 16, THEME_ROWS = 12;
    /** 밝기 0~255 → 바꾼 밝기: {원래, 바꾼 값} 사이를 곧게 잇는다. */
    private static final int[] DAY = curve(0, 226, 70, 214, 130, 150, 190, 74, 220, 36, 236, 22, 244, 26, 255, 62);
    private static final int[] NIGHT = curve(0, 6, 28, 14, 48, 24, 75, 52, 110, 96, 170, 168, 255, 226);

    private final Bitmap pane;
    private final Canvas canvas;
    private final int[] pixels;
    private final int[] sample = new int[THEME_COLS * THEME_ROWS];
    private final Matrix place = new Matrix();
    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
    private final int width, height;
    private boolean night;
    private long key = Long.MIN_VALUE;
    private Bitmap from;

    TeslaMap(int width, int height) {
        this.width = width;
        this.height = height;
        pane = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        canvas = new Canvas(pane);
        pixels = new int[width * height];
    }

    /**
     * source: map 에서 쓰는 부분. 그 부분이 fullWidth x height 크기로 놓이고 칸은 그 가운데를 본다.
     * 같은 그림(key)이면 지난 결과를 그대로 준다.
     */
    Bitmap toned(Bitmap map, Rect source, float fullWidth, long key) {
        if (key == this.key && map == from) return pane;
        float scale = height / (float) source.height();
        place.setScale(fullWidth / source.width(), scale);
        place.preTranslate(-source.left, -source.top);
        place.postTranslate((width - fullWidth) / 2f, 0f);
        canvas.drawColor(TeslaView.BACKGROUND);
        canvas.drawBitmap(map, place, paint);
        pane.getPixels(pixels, 0, width, 0, 0, width, height);
        look();
        tone(pixels, night);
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

    private static int brightness(int[] pixels) {
        long sum = 0L;
        for (int c : pixels) sum += 54 * (c >> 16 & 255) + 183 * (c >> 8 & 255) + 19 * (c & 255) >> 8;
        return (int) (sum / pixels.length);
    }

    static void tone(int[] pixels, boolean night) {
        int[] curve = night ? NIGHT : DAY;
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
