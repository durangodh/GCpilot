package ai.comma.remotehud;

import android.content.Context;
import android.os.SystemClock;
import android.util.Log;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * What the driver said to nMirror's assistant, transcribed again by OpenAI (gpt-transcribe) from the same recording.
 * nMirror's own model still decides when the driver has finished, and its text is used when this fails or has no key.
 * The last recordings stay on this phone (Android/data/ai.comma.remotehud/files/voice) to compare recognizers.
 */
final class CloudSpeech {
    private static final String TAG = "HudVoice";
    private static final String URL_ = "https://api.openai.com/v1/audio/transcriptions";
    private static final int KEEP = 20;
    /** The last result, for the settings screen. */
    static volatile String status = "";

    private CloudSpeech() {
    }

    /** null: use nMirror's own text. */
    static String transcribe(Context context, byte[] pcm, String local, List<String> words) {
        String key = AppPrefs.getOpenAiKey(context);
        String text = null, note;
        long start = SystemClock.elapsedRealtime();
        if (key.isEmpty()) {
            note = "키 없음(내장 모델 사용)";
        } else {
            HttpURLConnection conn = null;
            try {
                byte[] body = SpeechUpload.body(SpeechUpload.wav(pcm), words);
                conn = (HttpURLConnection) new URL(URL_).openConnection();
                conn.setRequestMethod("POST");
                conn.setConnectTimeout(2_500);
                conn.setReadTimeout(6_000);
                conn.setDoOutput(true);
                conn.setFixedLengthStreamingMode(body.length);
                conn.setRequestProperty("Authorization", "Bearer " + key);
                conn.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + SpeechUpload.BOUNDARY);
                try (OutputStream out = conn.getOutputStream()) {
                    out.write(body);
                }
                int code = conn.getResponseCode();
                String raw = read(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
                if (code == 200) {
                    text = new JSONObject(raw).optString("text").trim();
                    note = String.format(Locale.US, "성공 %.1f초", (SystemClock.elapsedRealtime() - start) / 1000f);
                    if (text.isEmpty()) text = null;
                } else {
                    note = code == 401 ? "키 오류" : code == 429 ? "잔액 부족 또는 한도 초과" : "오류 " + code;
                    Log.w(TAG, "speech " + code + " " + raw.substring(0, Math.min(300, raw.length())));
                }
            } catch (Exception e) {
                note = "연결 실패(내장 모델 사용)";
                Log.w(TAG, "speech", e);
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        // both texts and the loudness: one look at the settings screen tells a bad recording from a bad recognizer
        status = new SimpleDateFormat("HH:mm", Locale.US).format(new Date()) + " " + note
                + "\n  내장: " + (local.isEmpty() ? "-" : local) + "\n  GPT: " + (text == null ? "-" : text)
                + "\n  소리 크기: 최대 " + SpeechUpload.peakDb(pcm) + " dB, "
                + String.format(Locale.US, "%.1f초", pcm.length / 2f / SpeechUpload.RATE);
        keep(context, pcm, local, text, note);
        return text;
    }

    private static synchronized void keep(Context context, byte[] pcm, String local, String cloud, String note) {
        File dir = context.getExternalFilesDir("voice");
        if (dir == null) return;
        String name = new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date());
        try (FileOutputStream sound = new FileOutputStream(new File(dir, name + ".wav"));
             FileOutputStream words = new FileOutputStream(new File(dir, name + ".txt"))) {
            sound.write(SpeechUpload.wav(pcm));
            words.write(("내장: " + local + "\nGPT: " + (cloud == null ? "-" : cloud) + "\n" + note + ", 최대 "
                    + SpeechUpload.peakDb(pcm) + " dB\n").getBytes(StandardCharsets.UTF_8));
        } catch (java.io.IOException e) {
            Log.w(TAG, "keep recording", e);
        }
        File[] files = dir.listFiles();
        if (files == null || files.length <= KEEP * 2) return;
        Arrays.sort(files);
        for (int i = 0; i < files.length - KEEP * 2; i++) files[i].delete();
    }

    private static String read(InputStream in) throws java.io.IOException {
        if (in == null) return "";
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int n;
        while ((n = in.read(chunk)) > 0) buffer.write(chunk, 0, n);
        in.close();
        return new String(buffer.toByteArray(), StandardCharsets.UTF_8);
    }
}
