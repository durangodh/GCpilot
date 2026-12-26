package ai.comma.remotehud;

import android.content.Intent;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.ParcelFileDescriptor;
import android.speech.RecognizerIntent;
import android.util.Log;

import java.io.FileOutputStream;
import java.io.IOException;

/**
 * The HUD app records the microphone itself and hands the sound to the speech recognizer
 * (RecognizerIntent.EXTRA_AUDIO_SOURCE, Android 13+), 2026-12-27 request.
 *
 * Why: with nMirror's "Android 녹음에 차량 마이크 사용" on, the navigation apps' own recordings
 * get the car microphone, but the recognizer records in the Google app's background service
 * and gets the phone's microphone. A recording made by this app (the usual MIC source, like
 * the navigation apps) is one nMirror can route to the car microphone too. Whether it does is
 * logged as before (voice-rec: dev=25 is nMirror's mix, 15 the phone's own microphone).
 */
final class VoiceAudioFeed {
    private static final String TAG = "HudVoiceFeed";
    static final int RATE = 16_000;
    /** The navigation apps' kind of recording, which nMirror routes to the car microphone. */
    private static final int SOURCE = MediaRecorder.AudioSource.MIC;

    private AudioRecord record;
    private ParcelFileDescriptor readEnd;
    private ParcelFileDescriptor writeEnd;
    private Thread pump;
    private volatile boolean running;
    /** Loudness of the last 20 ms and the loudest so far, dBFS (-90 = silence). */
    volatile int levelDb = -90;
    volatile int peakDb = -90;

    static boolean supported() {
        return Build.VERSION.SDK_INT >= 33;
    }

    /** Starts recording and puts the pipe on the intent. False (nothing left open) if it cannot. */
    boolean start(Intent intent) {
        if (!supported()) return false;
        try {
            int min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (min <= 0) return false;
            record = new AudioRecord(SOURCE, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                    Math.max(min * 2, RATE / 5 * 2));   // at least 200 ms
            if (record.getState() != AudioRecord.STATE_INITIALIZED) {
                stop();
                return false;
            }
            ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createPipe();
            readEnd = pipe[0];
            writeEnd = pipe[1];
            record.startRecording();
            if (record.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                stop();
                return false;
            }
            intent.putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, readEnd)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                    .putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, RATE);
            running = true;
            final AudioRecord rec = record;
            final ParcelFileDescriptor out = writeEnd;
            pump = new Thread(() -> copy(rec, out), "hud-voice-feed");
            pump.start();
            return true;
        } catch (Exception | Error e) {   // SecurityException without the microphone grant
            Log.w(TAG, "own recording failed", e);
            stop();
            return false;
        }
    }

    /** The recognizer has its own copy of the read end once startListening returned. */
    void releaseReadEnd() {
        closeQuietly(readEnd);
        readEnd = null;
    }

    private void copy(AudioRecord rec, ParcelFileDescriptor out) {
        byte[] chunk = new byte[RATE / 50 * 2];   // 20 ms
        // AutoCloseOutputStream closes the ParcelFileDescriptor itself (closing it twice is safe,
        // unlike a raw FileOutputStream on the same descriptor number).
        try (FileOutputStream sink = new ParcelFileDescriptor.AutoCloseOutputStream(out)) {
            while (running) {
                int n = rec.read(chunk, 0, chunk.length);
                if (n < 0) break;
                if (n > 0) {
                    measure(chunk, n);
                    sink.write(chunk, 0, n);
                }
            }
        } catch (IOException e) {
            // The recognizer closed its end: it has what it needs.
        }
    }

    private void measure(byte[] pcm, int n) {
        int max = 0;
        for (int i = 0; i + 1 < n; i += 2) {
            int v = Math.abs((short) ((pcm[i] & 0xff) | (pcm[i + 1] << 8)));
            if (v > max) max = v;
        }
        int db = max <= 1 ? -90 : (int) Math.round(20.0 * Math.log10(max / 32768.0));
        levelDb = db;
        if (db > peakDb) peakDb = db;
    }

    void stop() {
        running = false;
        AudioRecord rec = record;
        record = null;
        if (rec != null) {
            try {
                rec.stop();
            } catch (Exception ignored) {
            }
            rec.release();
        }
        Thread t = pump;
        pump = null;
        if (t != null) {
            try {
                t.join(300);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }
        closeQuietly(writeEnd);
        writeEnd = null;
        closeQuietly(readEnd);
        readEnd = null;
    }

    private static void closeQuietly(ParcelFileDescriptor fd) {
        if (fd == null) return;
        try {
            fd.close();
        } catch (IOException ignored) {
        }
    }
}
