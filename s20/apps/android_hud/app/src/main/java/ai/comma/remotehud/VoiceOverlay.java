package ai.comma.remotehud;

import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PorterDuff;
import android.graphics.PorterDuffXfermode;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.Typeface;
import android.os.SystemClock;

import java.util.List;

/**
 * The assistant on the HUD: nMirrorOS's coloured waves and white text (SystemUI CarVoiceOverlayController) in a small
 * translucent box over the road ahead of the car (2026-12-27: at the bottom, as on the car screen, it hid the car, the
 * lane guidance and its distance). The text size is nMirror's "화면 글자 크기" at the same share of the screen height.
 * Render thread only.
 */
final class VoiceOverlay {
    static final int LISTENING = 1, WORKING = 2, ANSWERING = 3;

    private static final int[] COLORS = {0xff2f7dff, 0xffff3d9a, 0xff22e3c4, 0xffa55cff};
    private static final float[] CYCLES = {1.35f, 2.1f, 2.85f, 0.95f};
    private static final float[] SPEED = {1.9f, -2.6f, 3.3f, -1.4f};
    private static final float[] SCALE = {1f, 0.82f, 0.64f, 0.9f};
    private static final float[] CENTER = {-0.1f, 0.14f, -0.02f, 0.06f};
    private static final Typeface MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    private static final float SLIDE_MS = 260f, MIN_WIDTH = 360f;

    private final Paint panel = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF box = new RectF();
    private final Paint lobe = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();
    private float shaderWidth;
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
     * The box stands on bottom, over centre while it fits, and never leaves left..right: a wide one grows to the
     * right. dp: HUD pixels for one dp of the car screen. voice: the microphone's level 0..1 while listening. head: a
     * coloured line over the text, or empty.
     */
    void draw(Canvas c, float centre, float left, float right, float bottom, float dp, int phase, float voice, boolean speech,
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

        float size = Math.max(16, Math.min(56, captionSp)) * dp;
        text.setTextSize(size);
        float side = 32f * dp, lineHeight = size * 1.2f;
        List<String> lines = VoiceAssistant.wrap(caption, right - left - 2f * side, text, head.isEmpty() ? 3 : 2);
        float widest = head.isEmpty() ? 0f : text.measureText(head);
        for (String each : lines) widest = Math.max(widest, text.measureText(each));
        float width = Math.min(right - left, Math.max(MIN_WIDTH, widest + 2f * side));
        int rows = Math.max(1, lines.size() + (head.isEmpty() ? 0 : 1));   // the box does not jump at the first word
        float height = 16f * dp + rows * lineHeight + 42f * dp;
        float x = Math.max(left, Math.min(right - width, centre - width / 2f));

        int save = c.save();
        c.translate(x, bottom - height + 16f * dp * (1f - in));
        box.set(0f, 0f, width, height);
        panel.setStyle(Paint.Style.FILL);
        panel.setColor(0xff060910);
        panel.setAlpha(Math.round(205f * in));
        c.drawRoundRect(box, 20f * dp, 20f * dp, panel);
        panel.setStyle(Paint.Style.STROKE);   // its edge on the dark map
        panel.setStrokeWidth(1.5f);
        panel.setColor(0xffffffff);
        panel.setAlpha(Math.round(48f * in));
        c.drawRoundRect(box, 20f * dp, 20f * dp, panel);

        float y = 16f * dp + size * 0.9f;
        if (!head.isEmpty()) {
            text.setColor(headColor);
            text.setAlpha(Math.round(255f * in));
            c.drawText(head, width / 2f, y, text);
            y += lineHeight;
        }
        text.setColor(0xffffffff);
        text.setAlpha(Math.round(255f * in));
        for (String each : lines) {
            c.drawText(each, width / 2f, y, text);
            y += lineHeight;
        }
        c.translate(24f * dp, 0f);
        waves(c, width - 48f * dp, height - 22f * dp, dp, phase, in);
        c.restoreToCount(save);
    }

    private void waves(Canvas c, float width, float y, float dp, int phase, float in) {
        if (width != shaderWidth) {
            shaderWidth = width;
            line.setShader(new LinearGradient(0f, 0f, width, 0f,
                    new int[]{0x002f7dff, 0xff5aa0ff, 0xffffffff, 0xffff7ac0, 0x00ff3d9a},
                    new float[]{0f, 0.25f, 0.5f, 0.75f, 1f}, Shader.TileMode.CLAMP));
        }
        float amplitude = 18f * dp * Math.min(1f, level * 1.4f);
        float sway = phase == WORKING ? (float) Math.sin(time * 1.6f) * 0.55f : 0f;
        float step = Math.max(4f, 3f * dp);
        for (int i = 0; i < COLORS.length; i++) {
            path.rewind();
            float shift = i * 1.7f + time * SPEED[i];
            path.moveTo(0f, y);
            for (float x = step; x < width; x += step) path.lineTo(x, y - lobe(i, x / width, shift, sway) * amplitude);
            path.lineTo(width, y);
            for (float x = width - step; x > 0f; x -= step) {
                path.lineTo(x, y + lobe(i, x / width, shift, sway) * amplitude * 0.7f);
            }
            path.close();
            lobe.setColor(COLORS[i]);
            lobe.setAlpha(Math.round(Math.min(1f, level * 0.65f + 0.35f) * 255f * in));
            c.drawPath(path, lobe);
        }
        line.setStrokeWidth(1.5f * dp);
        line.setAlpha(Math.round((Math.min(1f, level * 2f) * 0.45f + 0.55f) * 255f * in));
        c.drawLine(width * 0.06f, y, width * 0.94f, y, line);
    }

    private static float lobe(int i, float at, float shift, float sway) {
        float off = (at * 2f - 1f - CENTER[i] - sway) / 0.82f;
        float envelope = 1f - off * off;
        if (envelope <= 0f) return 0f;
        return Math.abs((float) Math.sin(at * CYCLES[i] * 2f * Math.PI + shift)) * envelope * envelope * SCALE[i];
    }
}
