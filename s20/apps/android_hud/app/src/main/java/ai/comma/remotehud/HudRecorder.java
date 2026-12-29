package ai.comma.remotehud;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.media.MediaRecorder;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.ParcelFileDescriptor;
import android.os.StatFs;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.view.Surface;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 외부 HUD 로 나가는 1920x720 그림을 그대로 mp4 로 저장한다(동영상/S20Fe HUD). 소리는 없다.
 *
 * 저장은 자기 스레드에서 한다. 렌더 스레드는 그림 한 장을 복사만 하고, 앞의 것이 아직 안 끝났으면 그 장은 건너뛴다.
 * 허드 폰은 시동을 끄면 전원이 바로 끊기고, 그러면 쓰던 파일은 못 쓰게 된다. 그래서 기어가 P 가 되면 그때까지를 바로
 * 끝맺고, 달리는 동안에도 3분마다 파일을 나눈다. 다 못 쓴 파일은 갤러리에 보이지 않고 다음 시작 때 지운다. 모두 합쳐 4 GB 가 넘으면 오래된 것부터 지우고, "보관_" 이 붙은 것은 지우지 않는다.
 */
final class HudRecorder {
    static final String FOLDER = Environment.DIRECTORY_MOVIES + "/S20Fe HUD/";
    static final String KEPT = "보관_";
    private static final int WIDTH = 1920, HEIGHT = 720, FPS = 15, BIT_RATE = 8_000_000;
    private static final long PART_MS = 3 * 60_000L;
    static final long TOTAL_BYTES = 4_000_000_000L;
    private static final long FREE_BYTES = 1_000_000_000L;
    /** S20 신호가 이만큼 끊기면 끝낸다: 끄는 것을 잊어도 밤새 찍지 않게. */
    private static final long SILENT_MS = 60_000L;

    static final class Item {
        final Uri uri;
        final String name;
        final long bytes, millis, seconds;

        Item(Uri uri, String name, long bytes, long seconds, long millis) {
            this.uri = uri;
            this.name = name;
            this.bytes = bytes;
            this.seconds = seconds;
            this.millis = millis;
        }

        boolean kept() {
            return name.startsWith(KEPT);
        }
    }

    private final Context context;
    private final Rect whole = new Rect(0, 0, WIDTH, HEIGHT);
    private final Paint paint = new Paint();
    private final AtomicBoolean busy = new AtomicBoolean();
    private volatile boolean on;
    private volatile long since;
    private volatile String note = "";
    private volatile boolean parked;
    private HandlerThread thread;
    private Handler handler;
    private Bitmap copy;
    private Canvas copyCanvas;
    // 아래는 녹화 스레드만 쓴다
    private MediaRecorder recorder;
    private Surface surface;
    private ParcelFileDescriptor file;
    private Uri uri;
    private long partSince;
    private int drawn;
    private boolean wasParked, software;

    HudRecorder(Context context) {
        this.context = context.getApplicationContext();
    }

    static boolean supported() {
        return Build.VERSION.SDK_INT >= 29;   // 저장 권한 없이 동영상 폴더에 쓸 수 있는 버전
    }

    boolean isOn() {
        return on;
    }

    long seconds() {
        return on ? (SystemClock.elapsedRealtime() - since) / 1000L : 0L;
    }

    /** 마지막으로 멈춘 까닭. 사용자가 멈췄으면 빈 글자. */
    String note() {
        return note;
    }

    synchronized void start() {
        if (on || !supported()) return;
        if (thread == null) {
            thread = new HandlerThread("hud-recorder", android.os.Process.THREAD_PRIORITY_BACKGROUND);
            thread.start();
            handler = new Handler(thread.getLooper());
        }
        note = "";
        since = SystemClock.elapsedRealtime();
        on = true;
        handler.post(this::removeUnfinished);
    }

    /** 멈춘다. 쓰던 파일은 녹화 스레드가 마무리한다. */
    synchronized void stop(String why) {
        if (!on) return;
        on = false;
        note = why;
        handler.post(this::finishPart);
    }

    /** 서비스가 끝날 때: 파일이 마무리될 때까지 잠깐 기다린다. */
    void release() {
        stop("");
        HandlerThread old;
        synchronized (this) {
            old = thread;
            thread = null;
        }
        if (old == null) return;
        old.quitSafely();
        try {
            old.join(3000L);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    /** 렌더 스레드: 방금 그린 화면. heardAt: S20 이 마지막으로 보낸 때(elapsedRealtime). inPark: 기어가 P */
    void frame(Bitmap shown, long heardAt, boolean inPark) {
        if (!on || shown == null) return;
        parked = inPark;
        long now = SystemClock.elapsedRealtime();
        if (now - Math.max(heardAt, since) > SILENT_MS) {
            stop("S20 신호가 1분 동안 없어 녹화를 끝냈습니다");
            return;
        }
        if (!busy.compareAndSet(false, true)) return;
        if (copy == null) {
            copy = HudPixelBuffer.create(WIDTH, HEIGHT);
            copyCanvas = new Canvas(copy);
        }
        HudPixelBuffer.copy(copyCanvas, shown, whole, paint);
        synchronized (this) {
            if (on) handler.post(this::write);
            else busy.set(false);
        }
    }

    // ── 녹화 스레드 ──────────────────────────────────────────────────────

    private void write() {
        try {
            if (!on) return;
            boolean stopped = parked && !wasParked;
            wasParked = parked;
            if (recorder != null && (stopped || SystemClock.elapsedRealtime() - partSince > PART_MS)) finishPart();
            if (recorder == null) beginPart();
            Canvas canvas = lock();
            try {
                canvas.drawBitmap(copy, null, whole, null);
            } finally {
                surface.unlockCanvasAndPost(canvas);
            }
            drawn++;
        } catch (Throwable e) {
            HudDiagnostics.log("hud-record " + e);
            stop(e instanceof FullException ? e.getMessage() : "녹화하지 못했습니다: " + e.getClass().getSimpleName());
            finishPart();
        } finally {
            busy.set(false);
        }
    }

    /** GPU 로 그린다. 인코더가 안 받으면 CPU 로. */
    private Canvas lock() {
        if (!software) {
            try {
                return surface.lockHardwareCanvas();
            } catch (RuntimeException e) {
                HudDiagnostics.log("hud-record gpu " + e);
                software = true;
            }
        }
        return surface.lockCanvas(null);
    }

    private static final class FullException extends java.io.IOException {
        FullException(String message) {
            super(message);
        }
    }

    private void beginPart() throws java.io.IOException {
        makeRoom();
        if (new StatFs(Environment.getExternalStorageDirectory().getPath()).getAvailableBytes() < FREE_BYTES) {
            throw new FullException("폰의 남은 공간이 1GB 보다 적어 녹화를 끝냈습니다");
        }
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, fileName(new Date()));
        values.put(MediaStore.MediaColumns.MIME_TYPE, "video/mp4");
        values.put(MediaStore.MediaColumns.RELATIVE_PATH, FOLDER);
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        uri = context.getContentResolver().insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values);
        file = uri == null ? null : context.getContentResolver().openFileDescriptor(uri, "rw");
        if (file == null) throw new java.io.IOException("no file");
        recorder = Build.VERSION.SDK_INT >= 31 ? new MediaRecorder(context) : new MediaRecorder();
        recorder.setVideoSource(MediaRecorder.VideoSource.SURFACE);
        recorder.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
        recorder.setOutputFile(file.getFileDescriptor());
        recorder.setVideoEncoder(MediaRecorder.VideoEncoder.H264);
        recorder.setVideoSize(WIDTH, HEIGHT);
        recorder.setVideoFrameRate(FPS);
        recorder.setVideoEncodingBitRate(BIT_RATE);
        recorder.prepare();
        surface = recorder.getSurface();
        recorder.start();
        drawn = 0;
        partSince = SystemClock.elapsedRealtime();
    }

    private void finishPart() {
        boolean good = false;
        if (recorder != null) {
            try {
                recorder.stop();
                good = drawn > 0;
            } catch (RuntimeException e) {   // 한 장도 못 쓴 파일
                HudDiagnostics.log("hud-record stop " + e);
            }
            recorder.release();
            recorder = null;
        }
        if (surface != null) surface.release();
        surface = null;
        if (file != null) {
            try {
                if (good) file.getFileDescriptor().sync();   // P 에 넣고 곧바로 시동을 꺼도 남게
                file.close();
            } catch (java.io.IOException ignored) {
                // 이미 닫혔다
            }
            file = null;
        }
        if (uri == null) return;
        try {
            if (good) {
                ContentValues done = new ContentValues();
                done.put(MediaStore.MediaColumns.IS_PENDING, 0);
                context.getContentResolver().update(uri, done, null, null);
            } else {
                context.getContentResolver().delete(uri, null, null);
            }
        } catch (RuntimeException e) {
            HudDiagnostics.log("hud-record finish " + e);
        }
        uri = null;
    }

    /** 전원이 꺼져 끝맺지 못한 파일 */
    private void removeUnfinished() {
        if (recorder != null) return;
        try {
            for (Item one : query(context, true)) context.getContentResolver().delete(one.uri, null, null);
        } catch (RuntimeException e) {
            HudDiagnostics.log("hud-record unfinished " + e);
        }
    }

    private void makeRoom() {
        for (Item one : tooMuch(list(context), TOTAL_BYTES - PART_MS / 1000L * BIT_RATE / 8L)) {
            context.getContentResolver().delete(one.uri, null, null);
        }
    }

    // ── 파일들 ───────────────────────────────────────────────────────────

    static String fileName(Date when) {
        return "HUD_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(when) + ".mp4";
    }

    /** items: 새것부터. 모두 합쳐 most 보다 많으면 지울 것들을 오래된 것부터. 보관한 것은 세기만 하고 지우지 않는다. */
    static List<Item> tooMuch(List<Item> items, long most) {
        long all = 0L;
        for (Item one : items) all += one.bytes;
        List<Item> out = new ArrayList<>();
        for (int i = items.size() - 1; i >= 0 && all > most; i--) {
            Item one = items.get(i);
            if (one.kept()) continue;
            out.add(one);
            all -= one.bytes;
        }
        return out;
    }

    /** 저장된 영상, 새것부터 */
    static List<Item> list(Context context) {
        return query(context, false);
    }

    private static List<Item> query(Context context, boolean unfinished) {
        List<Item> out = new ArrayList<>();
        if (!supported()) return out;
        Uri videos = MediaStore.Video.Media.EXTERNAL_CONTENT_URI;
        String[] columns = {MediaStore.Video.Media._ID, MediaStore.Video.Media.DISPLAY_NAME, MediaStore.Video.Media.SIZE,
                MediaStore.Video.Media.DURATION, MediaStore.Video.Media.DATE_ADDED};
        if (unfinished) videos = Build.VERSION.SDK_INT >= 30 ? videos : MediaStore.setIncludePending(videos);
        android.os.Bundle ask = new android.os.Bundle();
        ask.putString(ContentResolver.QUERY_ARG_SQL_SELECTION, MediaStore.MediaColumns.RELATIVE_PATH + "=? AND "
                + MediaStore.MediaColumns.OWNER_PACKAGE_NAME + "=? AND " + MediaStore.MediaColumns.IS_PENDING + "=?");
        ask.putStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS,
                new String[]{FOLDER, context.getPackageName(), unfinished ? "1" : "0"});
        ask.putString(ContentResolver.QUERY_ARG_SQL_SORT_ORDER, MediaStore.Video.Media.DATE_ADDED + " DESC, _id DESC");
        if (unfinished && Build.VERSION.SDK_INT >= 30) ask.putInt(MediaStore.QUERY_ARG_MATCH_PENDING, MediaStore.MATCH_INCLUDE);
        try (Cursor c = context.getContentResolver().query(videos, columns, ask, null)) {
            while (c != null && c.moveToNext()) {
                out.add(new Item(ContentUris.withAppendedId(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, c.getLong(0)),
                        c.getString(1) == null ? "" : c.getString(1), c.getLong(2), c.getLong(3) / 1000L, c.getLong(4) * 1000L));
            }
        }
        return out;
    }

    static void keep(Context context, Item item, boolean keep) {
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, keep ? KEPT + item.name : item.name.substring(KEPT.length()));
        context.getContentResolver().update(item.uri, values, null, null);
    }

    static void delete(Context context, Item item) {
        context.getContentResolver().delete(item.uri, null, null);
    }
}
