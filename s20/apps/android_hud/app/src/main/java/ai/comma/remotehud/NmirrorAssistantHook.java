package ai.comma.remotehud;

import android.app.AndroidAppHelper;
import android.app.Application;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.AudioFocusRequest;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.net.LocalSocket;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.lang.ref.WeakReference;
import java.lang.reflect.Constructor;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

import dalvik.system.DexFile;
import de.robv.android.xposed.IXposedHookLoadPackage;
import de.robv.android.xposed.XC_MethodHook;
import de.robv.android.xposed.XposedBridge;
import de.robv.android.xposed.XposedHelpers;
import de.robv.android.xposed.callbacks.XC_LoadPackage.LoadPackageParam;

/**
 * LSPosed hook in nMirror: its AI assistant with this HUD.
 *  - functions: nMirror puts a text of shell functions before every command its assistant runs, held in a static
 *    String of AssistantProvider; NmirrorNavigate's are added after them (navigation app in use, car commands);
 *  - prompt: what those commands are, after nMirror's own system prompt;
 *  - button: this app's call button starts it (NmirrorAssistantLink);
 *  - speech: the recording goes to the HUD app for a better transcript (CloudSpeech) before the request is sent;
 *  - card: what it hears and answers goes to the HUD instead of the car screen.
 *
 * Most names in nMirror change with each build, so classes are found by what they hold. A part that is not found is
 * left out and logged; the others still work, and without the button part this app's own assistant answers.
 */
public final class NmirrorAssistantHook implements IXposedHookLoadPackage {
    private static final String TAG = "NmirrorAssistant";
    private static final String PROVIDER = NmirrorGpsHook.PACKAGE + ".voice.AssistantProvider";
    private static final String SHOW = "com.android.systemui.action.SHOW_CAR_VOICE_OVERLAY";
    private static final String HIDE = "com.android.systemui.action.HIDE_CAR_VOICE_OVERLAY";
    private static final String LEVEL = "com.android.systemui.action.UPDATE_CAR_VOICE_LEVEL";
    private static final String EXTRA = "com.android.systemui.extra.";
    private static final String HUD = "ai.comma.remotehud";

    private static final ExecutorService cards = Executors.newSingleThreadExecutor(r -> {
        Thread thread = new Thread(r, "HudVoiceCard");
        thread.setDaemon(true);
        return thread;
    });
    private static final ThreadLocal<Boolean> passing = new ThreadLocal<>();
    private static String nowText = "";
    private static long nowTextAt;
    private static boolean onCarScreen;   // cards thread
    private static boolean loaded;
    private static volatile Object session;
    private static boolean receiving;

    private interface Part {
        void install() throws Throwable;
    }

    @Override
    public void handleLoadPackage(LoadPackageParam lpparam) {
        if (!NmirrorGpsHook.PACKAGE.equals(lpparam.packageName) || loaded) return;
        if (lpparam.processName != null && !NmirrorGpsHook.PACKAGE.equals(lpparam.processName)) return;
        loaded = true;
        part("functions", () -> addFunctions(lpparam.classLoader));
        part("card", NmirrorAssistantHook::hookCard);
        part("recording", NmirrorAssistantHook::hookRecording);
        part("session", () -> hookSession(lpparam));
    }

    private static void part(String name, Part part) {
        try {
            part.install();
            Log.i(TAG, name + " ready");
        } catch (Throwable t) {
            Log.w(TAG, name + " not available in this nMirror", t);
        }
    }

    private static final int MAX_PCM = 16_000 * 2 * 15;   // the last 15 s: one binder call takes less than 1 MB
    private static final ByteArrayOutputStream recording = new ByteArrayOutputStream();
    private static WeakReference<AudioRecord> recorder = new WeakReference<>(null);

    /** A copy of what nMirror's own recognizer reads (voice recognition source, 16 kHz mono). */
    private static void hookRecording() {
        XposedHelpers.findAndHookMethod(AudioRecord.class, "read", short[].class, int.class, int.class,
                new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        AudioRecord from = (AudioRecord) param.thisObject;
                        int count = (Integer) param.getResult();
                        if (count <= 0 || from.getAudioSource() != MediaRecorder.AudioSource.VOICE_RECOGNITION
                                || from.getSampleRate() != SpeechUpload.RATE || from.getChannelCount() != 1) return;
                        short[] samples = (short[]) param.args[0];
                        int offset = (Integer) param.args[1];
                        byte[] bytes = new byte[count * 2];
                        for (int i = 0; i < count; i++) {
                            bytes[i * 2] = (byte) samples[offset + i];
                            bytes[i * 2 + 1] = (byte) (samples[offset + i] >> 8);
                        }
                        synchronized (recording) {
                            if (recorder.get() != from) {
                                recorder = new WeakReference<>(from);
                                recording.reset();
                            }
                            if (recording.size() < MAX_PCM * 4) recording.write(bytes, 0, bytes.length);
                        }
                    }
                });
    }

    /**
     * The session gives each request (a Runnable with the session and the driver's words) to its own executor; this
     * one first asks the HUD app for a better transcript of the same recording and puts it in the request.
     */
    private static void hookSpeech(Context context, Object owner) throws Exception {
        Field executor = null;
        for (Field field : owner.getClass().getDeclaredFields()) {
            if (field.getType() == ThreadPoolExecutor.class) executor = field;
        }
        if (executor == null) throw new NoSuchFieldException("executor");
        executor.setAccessible(true);
        executor.set(owner, new ThreadPoolExecutor(0, 1, 30L, TimeUnit.SECONDS, new LinkedBlockingQueue<>(),
                r -> new Thread(r, "nMirror-assistant")) {
            @Override
            public void execute(Runnable request) {
                super.execute(() -> {
                    try {
                        better(context, owner, request);
                    } catch (Throwable t) {
                        Log.w(TAG, "speech", t);
                    }
                    request.run();
                });
            }
        });
    }

    private static void better(Context context, Object owner, Runnable request) throws Exception {
        byte[] pcm;
        synchronized (recording) {
            byte[] all = recording.toByteArray();
            recording.reset();
            pcm = all.length <= MAX_PCM ? all : java.util.Arrays.copyOfRange(all, all.length - MAX_PCM, all.length);
        }
        if (pcm.length < SpeechUpload.RATE) return;   // under half a second, or Android's recognizer was used
        Field words = null;
        boolean ours = false;
        for (Field field : request.getClass().getDeclaredFields()) {
            if (field.getType().isPrimitive() || Modifier.isStatic(field.getModifiers())) continue;
            field.setAccessible(true);
            Object value = field.get(request);
            ours |= value == owner;
            if (value instanceof String) {
                if (words != null) return;
                words = field;
            }
        }
        if (!ours || words == null) return;
        Bundle extras = new Bundle();
        extras.putByteArray("pcm", pcm);
        extras.putString("local", (String) words.get(request));
        extras.putString("words", context.getSharedPreferences(context.getPackageName() + "_preferences", 0)
                .getString("assistant_hotwords", ""));
        Bundle heard = context.getContentResolver().call(Uri.parse("content://" + HudAssistantProvider.AUTHORITY),
                HudAssistantProvider.SPEECH, null, extras);
        String text = heard == null ? null : heard.getString("text");
        if (text != null && !text.isEmpty()) words.set(request, text);
    }

    private static void addFunctions(ClassLoader loader) throws Exception {
        for (Field field : Class.forName(PROVIDER, true, loader).getDeclaredFields()) {
            if (field.getType() != String.class || !Modifier.isStatic(field.getModifiers())) continue;
            field.setAccessible(true);
            String patched = NmirrorNavigate.patched((String) field.get(null));
            if (patched == null) continue;
            field.set(null, patched);
            if (!patched.equals(field.get(null))) throw new IllegalStateException("field did not change");
            return;
        }
        throw new NoSuchFieldException("assistant functions");
    }

    /**
     * nMirror tells SystemUI's overlay what to show; that goes to the HUD instead. When the HUD does not take it
     * (panel off, app not running) the same broadcast is sent on, so the driver always sees the assistant somewhere.
     */
    private static void hookCard() {
        XposedHelpers.findAndHookMethod("android.app.ContextImpl", null, "sendBroadcast", Intent.class,
                new XC_MethodHook() {
                    @Override
                    protected void beforeHookedMethod(MethodHookParam param) {
                        Intent intent = (Intent) param.args[0];
                        String action = intent == null ? null : intent.getAction();
                        if (!SHOW.equals(action) && !LEVEL.equals(action) && !HIDE.equals(action)) return;
                        if (Boolean.TRUE.equals(passing.get())) return;
                        Context context = (Context) param.thisObject;
                        Intent copy = new Intent(intent);
                        cards.execute(() -> card(context, copy));
                        param.setResult(null);
                    }
                });
    }

    /** On the cards thread, in order. */
    private static void card(Context context, Intent intent) {
        String action = intent.getAction();
        Bundle extras = new Bundle();
        if (LEVEL.equals(action)) {
            extras.putFloat("level", intent.getFloatExtra(EXTRA + "VOICE_LEVEL", 0f));
            extras.putBoolean("speech", intent.getBooleanExtra(EXTRA + "VOICE_SPEECH", false));
        } else if (SHOW.equals(action)) {
            String text = intent.getStringExtra(EXTRA + "VOICE_TEXT");
            DisplayMetrics screen = context.getResources().getDisplayMetrics();
            extras.putInt("state", intent.getIntExtra(EXTRA + "VOICE_STATE", 0));
            extras.putString("text", text == null ? "" : text.trim());
            extras.putInt("sp", intent.getIntExtra(EXTRA + "VOICE_TEXT_SIZE", 28));
            extras.putFloat("dp", screen.density / Math.max(1, Math.min(screen.widthPixels, screen.heightPixels)));
        }
        boolean onHud = false;
        try {
            onHud = context.getContentResolver().call(Uri.parse("content://" + HudAssistantProvider.AUTHORITY),
                    LEVEL.equals(action) ? HudAssistantProvider.LEVEL : HudAssistantProvider.CARD, null, extras) != null;
        } catch (Throwable t) {
            Log.w(TAG, "card", t);
        }
        if (HIDE.equals(action)) {
            if (!onHud || onCarScreen) pass(context, intent);
            onCarScreen = false;
        } else if (!onHud) {
            pass(context, intent);
            onCarScreen = true;
        } else if (onCarScreen) {   // the HUD came on in between
            pass(context, new Intent(HIDE).setPackage(intent.getPackage())
                    .putExtra(EXTRA + "VOICE_KEY", intent.getStringExtra(EXTRA + "VOICE_KEY"))
                    .putExtra(EXTRA + "VOICE_IMMEDIATE", true));
            onCarScreen = false;
        }
    }

    private static void pass(Context context, Intent intent) {
        passing.set(true);
        try {
            context.sendBroadcast(intent);
        } catch (RuntimeException e) {
            Log.w(TAG, "car screen", e);
        } finally {
            passing.set(false);
        }
    }

    /** The assistant's session: the class with both a LocalSocket (its shell) and an audio focus request. */
    private static void hookSession(LoadPackageParam lpparam) throws Exception {
        List<Class<?>> classes = new ArrayList<>();
        DexFile dex = new DexFile(lpparam.appInfo.sourceDir);
        try {
            for (String name : Collections.list(dex.entries())) {
                if (name.indexOf('.') >= 0) continue;   // R8 keeps the renamed ones in the default package
                try {
                    classes.add(Class.forName(name, false, lpparam.classLoader));
                } catch (Throwable ignored) {
                    // not loadable on this Android
                }
            }
        } finally {
            dex.close();
        }
        part("request", () -> hookRequest(classes));
        Class<?> type = null;
        for (Class<?> c : classes) {
            if (!holds(c)) continue;
            if (type != null) throw new IllegalStateException("two session classes");
            type = c;
        }
        if (type == null) throw new ClassNotFoundException("assistant session");
        Method prompt = only(type, String.class, boolean.class, boolean.class);
        Method press = only(type, boolean.class);
        XposedBridge.hookMethod(prompt, new XC_MethodHook() {
            @Override
            protected void afterHookedMethod(MethodHookParam param) {
                // the first argument: it has the shell
                if (Boolean.TRUE.equals(param.args[0]) && param.getResult() instanceof String) {
                    param.setResult(param.getResult() + NmirrorNavigate.PROMPT + nowAndHere());
                }
            }
        });
        boolean found = false;
        for (Class<?> c : classes) {
            Constructor<?>[] constructors;
            try {
                constructors = c.getDeclaredConstructors();
            } catch (Throwable ignored) {
                continue;
            }
            for (Constructor<?> constructor : constructors) {
                Class<?>[] p = constructor.getParameterTypes();
                if (p.length != 2 || p[0] != Context.class || p[1] != type) continue;
                found = true;
                XposedBridge.hookMethod(constructor, new XC_MethodHook() {
                    @Override
                    protected void afterHookedMethod(MethodHookParam param) {
                        session = param.args[1];
                        part("speech", () -> hookSpeech((Context) param.args[0], param.args[1]));
                        receive((Context) param.args[0], press);
                    }
                });
            }
        }
        if (!found) throw new NoSuchMethodException("session owner");
    }

    /** The Claude request being sent on this thread (nMirror's JSON object). */
    private static final ThreadLocal<Object> sending = new ThreadLocal<>();

    /**
     * nMirror sends Claude's thinking blocks back but changes what is before them: it blanks older screens in the
     * history, and the time in the system prompt moves on. Current Claude models refuse that with HTTP 400 "Invalid
     * signature in thinking block"; this asks them to drop such blocks instead. The body is written after the
     * connection is opened, so the header and the setting are put in together there or not at all.
     */
    private static void hookRequest(List<Class<?>> classes) throws Exception {
        List<Method> sends = new ArrayList<>();
        for (Class<?> c : classes) {
            try {
                boolean client = false;
                for (Field field : c.getDeclaredFields()) client |= field.getType() == HttpURLConnection.class;
                if (!client) continue;
                for (Method m : c.getDeclaredMethods()) {
                    Class<?>[] p = m.getParameterTypes();
                    if (!Modifier.isStatic(m.getModifiers()) && p.length == 3 && p[0] == String.class
                            && p[1] == String.class && p[2] == m.getReturnType() && !p[2].isPrimitive()
                            && p[2].getSuperclass() != Object.class && p[2] != String.class) sends.add(m);
                }
            } catch (Throwable ignored) {
                // not loadable on this Android
            }
        }
        if (sends.isEmpty()) throw new NoSuchMethodException("assistant request");
        Class<?> json = sends.get(0).getReturnType();
        Method text = only(json, void.class, String.class, String.class);
        Method object = only(json, void.class, String.class, json.getSuperclass());
        Constructor<?> create = json.getDeclaredConstructor();
        create.setAccessible(true);
        for (Method send : sends) {
            if (send.getReturnType() != json) continue;
            XposedBridge.hookMethod(send, new XC_MethodHook() {
                @Override
                protected void beforeHookedMethod(MethodHookParam param) {
                    boolean claude = "/messages".equals(param.args[1]) && param.args[2] != null
                            && ClaudeThinking.has(param.args[2].toString());
                    sending.set(claude ? param.args[2] : null);
                }

                @Override
                protected void afterHookedMethod(MethodHookParam param) {
                    sending.remove();
                }
            });
        }
        XposedHelpers.findAndHookMethod(URL.class, "openConnection", new XC_MethodHook() {
            @Override
            protected void afterHookedMethod(MethodHookParam param) {
                Object request = sending.get();
                if (request == null || !(param.getResult() instanceof HttpURLConnection)) return;
                sending.remove();
                try {
                    Object binding = create.newInstance(), thinking = create.newInstance();
                    text.invoke(binding, "prefix_mismatch_behavior", "drop_block");
                    text.invoke(thinking, "type", "adaptive");
                    object.invoke(thinking, "block_binding", binding);
                    ((HttpURLConnection) param.getResult()).setRequestProperty("anthropic-beta", ClaudeThinking.BETA);
                    object.invoke(request, "thinking", thinking);
                } catch (Throwable t) {
                    Log.w(TAG, "request", t);
                }
            }
        });
    }

    /** Kept for two minutes, so one request's steps have the same prompt. On nMirror's assistant thread. */
    private static synchronized String nowAndHere() {
        long now = SystemClock.elapsedRealtime();
        if (nowText.isEmpty() || now - nowTextAt > 120_000L) {
            String text = null;
            Application app = AndroidAppHelper.currentApplication();
            try {
                Bundle reply = app.getContentResolver().call(Uri.parse("content://" + HudAssistantProvider.AUTHORITY),
                        HudAssistantProvider.CONTEXT, null, null);
                text = reply == null ? null : reply.getString("text");
            } catch (Throwable t) {
                Log.w(TAG, "time and place", t);
            }
            nowText = text == null ? VoiceContext.text(System.currentTimeMillis(), "", null) : text;
            nowTextAt = now;
        }
        return nowText;
    }

    private static boolean holds(Class<?> c) {
        boolean socket = false, focus = false;
        try {
            for (Field field : c.getDeclaredFields()) {
                socket |= field.getType() == LocalSocket.class;
                focus |= field.getType() == AudioFocusRequest.class;
            }
        } catch (Throwable ignored) {
            return false;
        }
        return socket && focus;
    }

    private static Method only(Class<?> c, Class<?> result, Class<?>... parameters) throws NoSuchMethodException {
        Method found = null;
        for (Method method : c.getDeclaredMethods()) {
            if (Modifier.isStatic(method.getModifiers()) || method.getReturnType() != result
                    || !java.util.Arrays.equals(method.getParameterTypes(), parameters)) continue;
            if (found != null) throw new NoSuchMethodException("two methods like " + method);
            found = method;
        }
        if (found == null) throw new NoSuchMethodException(result + java.util.Arrays.toString(parameters));
        found.setAccessible(true);
        return found;
    }

    private static synchronized void receive(Context context, Method press) {
        if (receiving || Build.VERSION.SDK_INT < 34) return;
        receiving = true;
        context.registerReceiver(new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent intent) {
                try {
                    if (!HUD.equals(getSentFromPackage())) return;
                    Object current = session;
                    // false: the assistant is off in nMirror's settings
                    if (current != null && Boolean.TRUE.equals(press.invoke(current))) {
                        setResultCode(NmirrorAssistantLink.TAKEN);
                    }
                } catch (Throwable t) {
                    Log.w(TAG, "button", t);
                }
            }
        }, new IntentFilter(NmirrorAssistantLink.ACTION), Context.RECEIVER_EXPORTED);
        Log.i(TAG, "button ready");
    }
}
