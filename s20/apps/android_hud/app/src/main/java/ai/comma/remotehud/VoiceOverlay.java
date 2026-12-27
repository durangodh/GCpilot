package ai.comma.remotehud;

import android.graphics.Canvas;
import android.graphics.ComposeShader;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.os.SystemClock;

import java.util.List;

/**
 * The assistant on the HUD as nMirrorOS shows it on the car screen (SystemUI CarVoiceOverlayController): coloured
 * waves at the bottom centre with up to two lines of white text over them. Sizes are its dp values times the scale
 * that keeps their share of the screen height; the text size is nMirror's "화면 글자 크기". Render thread only.
 */
final class VoiceOverlay {
    static final int LISTENING = 1, WORKING = 2, ANSWERING = 3;

    private static final int[] COLORS = {0xff2f7dff, 0xffff3d9a, 0xff22e3c4, 0xffa55cff};
    private static final float[] CYCLES = {1.35f, 2.1f, 2.85f, 0.95f};
    private static final float[] SPEED = {1.9f, -2.6f, 3.3f, -1.4f};
    private static final float[] SCALE = {1f, 0.82f, 0.64f, 0.9f};
    private static final float[] CENTER = {-0.1f, 0.14f, -0.02f, 0.06f};
    private static final Typeface MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    private static final float SLIDE_MS = 260f;

    private final Paint scrim = new Paint();
    private final Paint lobe = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();
    private float shaderWidth, shaderHeight;
    private float time, level = 0.07f;
    private long lastFrame, opened;

    VoiceOverlay() {
        lobe.setStyle(Paint.Style.FILL);
        lobe.setXfermode(new PorterDuffXfermode(PorterDuff.Mode.SCREEN));
        line.setStyle(Paint.Style.STROKE);
        line.setStrokeCap(Paint.Cap.ROUND);
        text.setTypeface(MEDIUM);
        text.setTextAlign(Paint.Align.CENTER);
    }

    /** Not drawn in this frame: the next one slides in again. */
    void closed() {
        lastFrame = 0L;
    }

    /**
     * left..right, bottom: where on the HUD. dp: HUD pixels for one dp of the car screen. voice: the microphone's
     * level 0..1 while listening. head: a coloured line over the text, or empty.
     */
    void draw(Canvas c, float left, float right, float bottom, float dp, int phase, float voice, boolean speech,
              String head, int headColor, String caption, int captionSp) {
        long now = SystemClock.elapsedRealtime();
        if (lastFrame == 0L) {
            opened = now;
            level = 0.07f;
        }
        float seconds = lastFrame == 0L ? 0f : Math.min(0.2f, (now - lastFrame) / 1000f);
        lastFrame = now;
        time += seconds;
        float in = Math.min(1f, (now - opened) / SLIDE_MS);
        in = 1f - (1f - in) * (1f - in);

        float target;
        if (phase == WORKING) {
            target = 0.16f;
        } else if (phase == ANSWERING) {
            target = 0.42f + (float) Math.sin(time * 5.1f) * 0.2f + (float) Math.sin(time * 8.7f + 1.3f) * 0.12f;
        } else {
            voice = Math.max(0f, Math.min(1f, voice));
            target = speech ? voice * 0.68f + 0.32f : voice * 0.1f + 0.07f;
        }
        level += Math.min(1f, seconds * (target > level ? 18f : 5f)) * (target - level);

        float width = right - left, height = 320f * dp;
        shaders(width, height);
        int save = c.save();
        c.clipRect(left, bottom - height, right, bottom);
        c.translate(left, bottom - height + 48f * dp * (1f - in));
        scrim.setAlpha(Math.round(255f * in));
        c.drawRect(0f, 0f, width, height, scrim);
        waves(c, width, height - 52f * dp, dp, phase, in);
        caption(c, width / 2f, width - 80f * dp, height - 118f * dp, dp, in, head, headColor, caption, captionSp);
        c.restoreToCount(save);
    }

    private void shaders(float width, float height) {
        if (width == shaderWidth && height == shaderHeight) return;
        shaderWidth = width;
        shaderHeight = height;
        Shader down = new LinearGradient(0f, 0f, 0f, height, new int[]{0x00060910, 0xb3060910, 0xf2060910},
                new float[]{0f, 0.5f, 1f}, Shader.TileMode.CLAMP);
        // only part of the HUD's width: soft sides instead of the car screen's edges
        Shader sides = new LinearGradient(0f, 0f, width, 0f, new int[]{0, 0xff000000, 0xff000000, 0},
                new float[]{0f, 0.12f, 0.88f, 1f}, Shader.TileMode.CLAMP);
        scrim.setShader(new ComposeShader(down, sides, PorterDuff.Mode.DST_IN));
        line.setShader(new LinearGradient(0f, 0f, width, 0f,
                new int[]{0x002f7dff, 0xff5aa0ff, 0xffffffff, 0xffff7ac0, 0x00ff3d9a},
                new float[]{0f, 0.25f, 0.5f, 0.75f, 1f}, Shader.TileMode.CLAMP));
    }

    private void waves(Canvas c, float width, float y, float dp, int phase, float in) {
        float amplitude = Math.min(y - 8f * dp, 78f * dp) * level;
        float sway = phase == WORKING ? (float) Math.sin(time * 1.6f) * 0.55f : 0f;
        float step = Math.max(4f, 3f * dp);
        for (int i = 0; i < COLORS.length; i++) {
            path.rewind();
            float shift = i * 1.7f + time * SPEED[i];
            path.moveTo(0f, y);
            for (float x = step; x < width; x += step) path.lineTo(x, y - lobe(i, x / width, shift, sway) * amplitude);
            path.lineTo(width, y);
            for (float x = width - step; x > 0f; x -= step) {
                path.lineTo(x, y + lobe(i, x / width, shift, sway) * amplitude * 0.55f);
            }
            path.close();
            lobe.setColor(COLORS[i]);
            lobe.setAlpha(Math.round(Math.min(1f, level * 0.65f + 0.35f) * 255f * in));
            c.drawPath(path, lobe);
        }
        line.setStrokeWidth(2f * dp);
        line.setAlpha(Math.round((Math.min(1f, level * 2f) * 0.45f + 0.55f) * 255f * in));
        c.drawLine(width * 0.06f, y, width * 0.94f, y, line);
    }

    private static float lobe(int i, float at, float shift, float sway) {
        float off = (at * 2f - 1f - CENTER[i] - sway) / 0.82f;
        float envelope = 1f - off * off;
        if (envelope <= 0f) return 0f;
        return Math.abs((float) Math.sin(at * CYCLES[i] * 2f * Math.PI + shift)) * envelope * envelope * SCALE[i];
    }

    private void caption(Canvas c, float cx, float maxWidth, float bottom, float dp, float in,
                         String head, int headColor, String caption, int captionSp) {
        float size = Math.max(16, Math.min(56, captionSp)) * dp;
        text.setTextSize(size);
        text.setShadowLayer(6f * dp, 0f, dp, 0xcc000000);
        List<String> lines = VoiceAssistant.wrap(caption, maxWidth, text, 2);
        float lineHeight = size * 1.17f;
        float y = bottom - size * 0.24f - lineHeight * Math.max(0, lines.size() - 1);
        if (!head.isEmpty()) {
            text.setColor(headColor);
            text.setAlpha(Math.round(255f * in));
            c.drawText(head, cx, lines.isEmpty() ? y : y - lineHeight, text);
        }
        text.setColor(0xffffffff);
        text.setAlpha(Math.round(255f * in));
        for (String each : lines) {
            c.drawText(each, cx, y, text);
            y += lineHeight;
        }
    }
}
