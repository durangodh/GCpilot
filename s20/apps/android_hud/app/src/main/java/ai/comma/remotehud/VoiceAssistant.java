package ai.comma.remotehud;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.os.Build;
import android.os.Bundle;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * Remote-button voice assistant (2026-11-07).
 *
 * EON bt_remote "voice" press -> packet voiceReq -> VoiceActivity (speech, ko-KR) ->
 * Claude Messages API with three setting tools (answered by EON over HUDPRM1) and the
 * web search server tool -> a short card over the HUD map area.
 *
 * Safety: EON range-checks every write and blocks non-cruise/longitudinal settings while
 * moving. A value the AI proposes (not spoken by the driver) is only stored as pending and
 * applied when the driver presses the same remote button again within CONFIRM_MS.
 */
public final class VoiceAssistant {
    private static final String TAG = "HudVoice";
    private static final String API_URL = "https://api.anthropic.com/v1/messages";
    private static final int MAX_ROUNDS = 6;
    private static final long CONTEXT_KEEP_MS = 60_000L;
    private static final long CONFIRM_MS = 12_000L;
    private static final long RESULT_MS = 7_000L;
    private static final long ERROR_MS = 5_000L;
    private static final long LISTEN_TIMEOUT_MS = 15_000L;
    private static final long EON_TIMEOUT_MS = 1_500L;
    /** Destination found: guidance starts on its own after this, unless the call button is pressed. */
    private static final long NAV_AUTO_MS = 3_000L;
    /** HUD destination list stays up this long; a spoken number is accepted within NAV_LIST_KEEP_MS. */
    private static final long NAV_LIST_MS = 20_000L;
    private static final long NAV_LIST_KEEP_MS = 120_000L;

    enum State { IDLE, LISTENING, THINKING, RESULT, CONFIRM, ERROR }

    /** Sends one datagram to EON; returns false when EON is unknown. */
    interface EonLink {
        boolean send(byte[] data);
    }

    private static volatile VoiceAssistant instance;

    /** Current cruise gap step (1..4) from the latest EON packet, 0 when unknown. */
    volatile java.util.function.IntSupplier gapReader = () -> 0;
    /** Latest EON packet and its age in ms (Long.MAX_VALUE when none yet). */
    volatile java.util.function.Supplier<JSONObject> packetReader = () -> null;
    volatile java.util.function.LongSupplier packetAgeMs = () -> Long.MAX_VALUE;

    private final Context context;
    private final EonLink eon;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<String, JSONObject> eonReplies = new HashMap<>();

    private volatile State state = State.IDLE;
    private volatile String title = "";
    private volatile String body = "";
    private volatile long shownUntil;
    private volatile long stateSince;
    private int lastSeq = -2;
    private volatile int session;

    private JSONArray history = new JSONArray();
    private long historyAt;
    private JSONObject pending;   // {name,title,value}
    /** Last spoken destination list (HUD list mode) and when it was made. */
    private JSONArray navCandidates;
    private long navCandidatesAt;
    /** Set by navigate_to during one request: the answer is a destination list. */
    private volatile boolean navListShown;
    private long pendingAt;
    private TextToSpeech tts;
    private boolean ttsReady;

    VoiceAssistant(Context context, EonLink eon) {
        this.context = context.getApplicationContext();
        this.eon = eon;
        instance = this;
    }

    static VoiceAssistant get() {
        return instance;
    }

    // ── 트리거 ──────────────────────────────────────────────────────────

    /** Called for every EON packet: seq -1 when no fresh voice press is in the packet. */
    void onTelemetry(int seq, String mode) {
        int previous = lastSeq;
        if (seq < 0) {
            if (previous == -2) lastSeq = -1;
            return;
        }
        if (seq == previous) return;
        lastSeq = seq;
        if (previous == -2) return;   // 앱 시작 직전의 누름은 무시
        if ("ai".equals(mode)) {
            onButton();
        } else if ("call".equals(mode)) {
            onCallButton();
        }
    }

    static String navPackage(int navApp) {
        if (navApp == 2) return "com.nhn.android.nmap";
        if (navApp == 3) return "com.locnall.KimGiSa";
        return "com.skt.tmap.ku";
    }

    /** null on success, otherwise a short reason for the card. */
    String openNavVoice() {
        int navApp = AppPrefs.getNavApp(context);
        if (navApp < 1 || navApp > 3) return "선택된 내비 없음";
        if (!NavVoiceService.connected()) {
            NavVoiceService.ensureEnabled(context);
            SystemClock.sleep(800L);
        }
        return NavVoiceService.clickVoice(navPackage(navApp));
    }

    /**
     * Steering wheel call button (2026-11-23 request): one beep, then always a fresh listening
     * screen. Whatever was running (listening, thinking, a proposal) is dropped, never toggled off.
     */
    void onCallButton() {
        synchronized (this) {
            pending = null;
            if (state == State.CONFIRM) state = State.IDLE;
        }
        NmirrorAssistantLink.press(context, this::listenFresh);
    }

    /** The call button on this app's own assistant (nMirror's is off or not there). */
    private synchronized void listenFresh() {
        try {
            // Media stream: it reaches the car speakers like the assistant's voice (the notification
            // stream was silent in the car, 2026-11-23).
            android.media.ToneGenerator tone = new android.media.ToneGenerator(
                    android.media.AudioManager.STREAM_MUSIC, 100);
            tone.startTone(android.media.ToneGenerator.TONE_PROP_BEEP, 150);
            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(tone::release, 400L);
        } catch (Throwable ignored) {
            // no beep, still listen
        }
        pending = null;
        session++;
        cancelRecognition();
        lastPartial = "";
        show(State.LISTENING, "준비 중", "잠시만요", LISTEN_TIMEOUT_MS);
        new Thread(this::launchListener, "hud-voice-launch").start();
    }

    /** Remote button: confirm a pending proposal, cancel a running request, or start listening. */
    synchronized void onButton() {
        long now = SystemClock.elapsedRealtime();
        if (state == State.CONFIRM && pending != null && now - pendingAt <= CONFIRM_MS) {
            final JSONObject p = pending;
            pending = null;
            final int mySession = ++session;
            show(State.THINKING, "적용 중", p.optString("title", p.optString("name")), 0);
            new Thread(() -> applyPending(p, mySession), "hud-voice-apply").start();
            return;
        }
        if (!nmirrorCard && (state == State.LISTENING || state == State.THINKING)) {
            session++;
            cancelRecognition();
            show(State.ERROR, "취소됨", "", 1_500L);
            return;
        }
        pending = null;
        NmirrorAssistantLink.press(context, this::listen);
    }

    private synchronized void listen() {
        pending = null;
        session++;
        // 마이크가 실제로 열리기 전(투명 창 실행·인식기 준비)에는 "준비 중"으로 둔다.
        lastPartial = "";
        show(State.LISTENING, "준비 중", "잠시만요", LISTEN_TIMEOUT_MS);
        new Thread(this::launchListener, "hud-voice-launch").start();
    }

    // ── 엔미러 AI 비서 ───────────────────────────────────────────────────

    /** The card up now is nMirror's (what it hears, does, answers). */
    private volatile boolean nmirrorCard;

    /** A command of nMirror's assistant: the same tools, checks and button confirmation as this app's own. */
    String runCommand(HudCommand command) {
        try {
            if (command.error != null) {
                return new JSONObject().put("ok", false).put("error", command.error).toString();
            }
            JSONObject input = new JSONObject();
            for (Map.Entry<String, Object> e : command.input.entrySet()) {
                Object value = e.getValue();
                input.put(e.getKey(), value instanceof String[] ? new JSONArray(value) : value);
            }
            if ("cruise_gap".equals(command.tool) && input.has("delta")) {
                int current = gapReader.getAsInt();   // unknown: target 0 answers with the reason
                input.put("target", current < 1 || current > 4 ? 0
                        : Math.max(1, Math.min(4, current + input.optInt("delta"))));
            }
            if ("web_ask".equals(command.tool)) return webAsk(input.optString("question")).toString();
            if ("nav_app".equals(command.tool)) {
                int selected = AppPrefs.getNavApp(context);
                return new JSONObject().put("ok", true).put("app", selected == 0 ? "" : navPackage(selected)).toString();
            }
            if ("navigate_to".equals(command.tool)) return nmirrorNavigate(input).toString();
            JSONObject[] proposed = new JSONObject[1];
            String result = runTool(new JSONObject().put("name", command.tool).put("input", input), proposed);
            JSONObject p = proposed[0];
            if (p != null) {
                boolean system = "system".equals(p.optString("kind"));
                synchronized (this) {
                    session++;
                    pending = p;
                    pendingAt = SystemClock.elapsedRealtime();
                    show(State.CONFIRM, system ? "실행할까요?  버튼 = 실행" : "적용할까요?  버튼 = 적용",
                            p.optString("title") + (system ? "" : "  → " + p.optInt("value")), CONFIRM_MS);
                }
            }
            return result;
        } catch (JSONException e) {
            return "{\"ok\":false,\"error\":\"명령 처리 실패\"}";
        }
    }

    /** nMirror's recording through CloudSpeech; the better text also replaces the one on the HUD. */
    String transcribe(byte[] pcm, String local, String words) {
        List<String> hints = new ArrayList<>();
        for (String word : words.split("[\\s,/]+")) hints.add(word);
        synchronized (this) {
            for (String part : placeName.split(" ")) hints.add(part);
        }
        String text = CloudSpeech.transcribe(context, pcm, local, hints);
        synchronized (this) {
            if (text != null && nmirrorCard && state == State.THINKING) body = text;
        }
        return text;
    }

    private static final String WEB_SYSTEM = "너는 운전 중인 사람의 음성 비서를 위해 웹을 찾아보는 도우미다. web_search 로 확인한 "
            + "내용만 한국어 평문 3문장 안쪽으로 정확한 숫자·날짜와 함께 답한다. 마크다운·목록·출처 표기는 쓰지 않는다.";

    /** nMirror has no web search with Claude: a question looked up with this app's key. Within its 30 s command limit. */
    private JSONObject webAsk(String question) throws JSONException {
        if (AppPrefs.getClaudeApiKey(context).isEmpty()) {
            return new JSONObject().put("ok", false).put("error", "HUD 앱에 Claude 키 없음");
        }
        long deadline = SystemClock.elapsedRealtime() + 26_000L;
        try {
            JSONArray messages = new JSONArray().put(new JSONObject().put("role", "user").put("content", question));
            StringBuilder answer = new StringBuilder();
            while (true) {
                int left = (int) (deadline - SystemClock.elapsedRealtime());
                if (left < 2_000) break;
                JSONObject response = callClaude(messages, WEB_SYSTEM + nowAndHere(), new JSONArray().put(webSearch(2)), left);
                JSONArray content = response.optJSONArray("content");
                if (content == null) break;
                for (int i = 0; i < content.length(); i++) {
                    JSONObject block = content.getJSONObject(i);
                    if ("server_tool_use".equals(block.optString("type"))) answer.setLength(0);   // only what follows the search
                    if ("text".equals(block.optString("type"))) answer.append(block.optString("text"));
                }
                if (!"pause_turn".equals(response.optString("stop_reason"))) break;
                messages.put(new JSONObject().put("role", "assistant").put("content", content));
            }
            String text = answer.toString().trim();
            return text.isEmpty() ? new JSONObject().put("ok", false).put("error", "찾지 못함")
                    : new JSONObject().put("ok", true).put("answer", text);
        } catch (ApiError e) {
            return new JSONObject().put("ok", false).put("error", e.getMessage());
        } catch (Exception e) {
            Log.w(TAG, "web ask", e);
            return new JSONObject().put("ok", false).put("error", "검색 연결 실패");
        }
    }

    private static JSONObject webSearch(int uses) throws JSONException {
        return new JSONObject().put("type", "web_search_20250305").put("name", "web_search").put("max_uses", uses)
                .put("user_location", new JSONObject().put("type", "approximate")
                        .put("country", "KR").put("timezone", "Asia/Seoul"));
    }

    /** nMirror has answered since the destination was proposed; before that, its going away is the driver's cancel. */
    private boolean navAnswered;

    /**
     * nMirror's `navigate`, by "목적지 안내 방식": guidance after the 3 s countdown, or a numbered list the driver
     * answers by voice. ok false: nMirror's assistant searches in the navigation app's own screen (that mode, Kakao
     * navi, no key, nothing found).
     */
    private JSONObject nmirrorNavigate(JSONObject input) throws JSONException {
        String app = input.optString("app");
        int navApp = navPackage(1).equals(app) ? 1 : navPackage(2).equals(app) ? 2 : 0;
        int choice = input.optInt("choice", 0);
        if (navApp == 0 || (choice == 0 && AppPrefs.getNavPickMode(context) == AppPrefs.NAV_PICK_TOUCH
                && SavedPlace.of(input.optString("place")) == SavedPlace.NONE)) {
            return new JSONObject().put("ok", false).put("mode", "screen");
        }
        JSONObject[] proposed = new JSONObject[1];
        JSONObject reply = navigateTo(navApp, input.optString("place"), choice, proposed);
        reply.remove("note");   // written for this app's own assistant
        JSONObject p = proposed[0];
        if (p == null) return reply;
        if (!p.optBoolean("auto")) {   // far: asked by voice, then `navigate 1`
            synchronized (this) {
                navCandidates = new JSONArray().put(new JSONObject().put("name", p.optString("name"))
                        .put("lat", p.optDouble("lat")).put("lon", p.optDouble("lon")));
                navCandidatesAt = SystemClock.elapsedRealtime();
            }
            return reply.put("status", "운전자에게 물어볼 것");
        }
        p.put("app", navApp);
        final int mySession;
        synchronized (this) {
            mySession = ++session;
            navAnswered = false;
        }
        startNavCountdown(p, p.optString("name"), mySession, false);
        return reply;
    }

    private final VoiceOverlay overlay = new VoiceOverlay();
    /** nMirror's "화면 글자 크기" and the HUD pixels of one dp of its screen (kept from its last message). */
    private volatile int captionSp = 28;
    private volatile float captionDp = 1f;
    private volatile float voiceLevel;
    private volatile boolean voiceSpeech;

    void onNmirrorLevel(float level, boolean speech) {
        voiceLevel = level;
        voiceSpeech = speech;
    }

    void onNmirrorStyle(int sp, float dpShare) {
        if (sp > 0) captionSp = sp;
        // dpShare: one dp of the car screen as a part of its height
        if (dpShare > 0f) captionDp = Math.max(0.7f, Math.min(2f, dpShare * HudService.LOGICAL_HEIGHT));
    }

    /** nMirror's assistant: 1 listening, 2 working, 3 answering, 0 gone; text as it shows it. */
    synchronized void onNmirrorCard(int phase, String text) {
        long now = SystemClock.elapsedRealtime();
        if (state == State.CONFIRM && pending != null && now <= shownUntil) {
            if ("nav".equals(pending.optString("kind"))) {   // the countdown runs on
                if (phase == 3) {
                    navAnswered = true;
                } else if (phase == 0 && !navAnswered) {
                    pending = null;
                    show(State.ERROR, "안내 취소됨", "", 1_500L);
                }
                return;
            }
            // A proposal stays up; the 12 s count from the answer that tells the driver about it.
            if (phase == 3 && !text.isEmpty()) {
                pendingAt = now;
                show(State.CONFIRM, title, text, CONFIRM_MS);
            }
            return;
        }
        if (phase == 0) {
            if (!nmirrorCard) return;
            if (state == State.RESULT) {
                shownUntil = Math.min(shownUntil, now + 3_000L);
            } else {
                state = State.IDLE;
            }
            nmirrorCard = false;
            return;
        }
        if (phase == 1 && !nmirrorCard && (state == State.LISTENING || state == State.THINKING)) {
            session++;   // this app's own request gives way
            cancelRecognition();
        }
        if (phase == 1) {
            show(State.LISTENING, "", text, 60_000L);
        } else if (phase == 2) {
            show(State.THINKING, "", text, 120_000L);
        } else {
            show(State.RESULT, "", text, 40_000L);
        }
        nmirrorCard = true;
    }

    private static volatile boolean micOpsGranted;
    private SpeechRecognizer recognizer;   // main thread only
    /** Last partial transcript: used when the final result is empty or times out. */
    private volatile String lastPartial = "";
    private AudioFocusRequest listenFocus;  // main thread only

    /**
     * Listens inside the HUD service so nothing is drawn on the phone screen: nMirror
     * mirrors display 0 to the car, and a window there would pause the navigation map.
     * Root grants the microphone app-op as "allow" (not just while in use) for that.
     * If the recognizer still cannot open the microphone, the transparent VoiceActivity
     * is the fallback (the map may pause for those few seconds).
     */
    private void launchListener() {
        final int mySession = session;
        if (!micOpsGranted) {
            String pkg = context.getPackageName();
            try {
                Runtime.getRuntime().exec(new String[]{"su", "-c",
                        "pm grant " + pkg + " android.permission.RECORD_AUDIO; "
                                + "appops set " + pkg + " RECORD_AUDIO allow"}).waitFor();
                micOpsGranted = true;
            } catch (Exception ignored) {
            }
        }
        main.post(() -> startServiceRecognizer(mySession));
    }

    private void startServiceRecognizer(int mySession) {
        if (mySession != session || state != State.LISTENING) return;
        destroyRecognizer();
        try {
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                show(State.ERROR, "음성 인식 서비스 없음", "Google 앱을 확인하세요", ERROR_MS);
                return;
            }
            recognizer = SpeechRecognizer.createSpeechRecognizer(context);
            recognizer.setRecognitionListener(new ServiceListener(mySession));
            holdListenFocus();
            watchRecordings();
            recognizer.startListening(recognizerIntent(context));
        } catch (Exception e) {
            Log.w(TAG, "service recognizer failed", e);
            launchActivityFallback();
        }
    }

    /** Words the recognizer should prefer (Android 13+): this assistant's settings vocabulary. */
    private static final String[] BIAS_WORDS = {
            "크루즈", "크루즈 속도", "설정속도", "차간거리", "차간", "조향비", "조향", "횡제어", "종제어",
            "오픈파일럿", "롱컨", "가속", "감속", "최저", "최고", "올려", "내려", "설정", "찾아줘",
            "차 상태", "타이어", "공기압", "배터리", "내비", "목적지", "길안내", "네이버", "티맵", "카카오",
    };

    static Intent recognizerIntent(Context context) {
        // Several hypotheses, so a misheard first one can be corrected (direct commands try
        // them in order, Claude sees them all). Longer silence before the end of speech:
        // with road noise and a pause between words 1 s cut sentences short.
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "ko-KR")
                .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5)
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, false)
                .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1800L)
                .putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 1500L)
                .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.getPackageName());
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            ArrayList<String> bias = new ArrayList<>();
            java.util.Collections.addAll(bias, BIAS_WORDS);
            intent.putStringArrayListExtra(RecognizerIntent.EXTRA_BIASING_STRINGS, bias);
        }
        return intent;
    }

    /** All hypotheses of a result bundle, best first, without blanks or repeats (at most 5). */
    static List<String> candidates(Bundle results) {
        List<String> out = new ArrayList<>();
        ArrayList<String> list = results == null ? null
                : results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
        for (int i = 0; list != null && i < list.size() && out.size() < 5; i++) {
            String text = list.get(i) == null ? "" : list.get(i).trim();
            if (!text.isEmpty() && !out.contains(text)) out.add(text);
        }
        return out;
    }

    /**
     * While listening, other audio on the phone (navi voice, music) is paused so the
     * microphone hears only the driver.
     */
    private void holdListenFocus() {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null || listenFocus != null) return;
        listenFocus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE)
                .setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ASSISTANT)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .build();
        try {
            audio.requestAudioFocus(listenFocus);
        } catch (Exception e) {
            listenFocus = null;
        }
    }

    private void releaseListenFocus() {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio != null && listenFocus != null) audio.abandonAudioFocusRequest(listenFocus);
        listenFocus = null;
    }

    /**
     * Diagnostics (2026-12-04): with nMirror's "Android 녹음에 차량 마이크 사용" on, the navigation
     * apps' voice search hears the car microphone but this assistant does not. nMirror injects the
     * car microphone into recordings of the usual sources unless the recording "uses another input".
     * While listening, log every active recording's source and input device (25 = the injected
     * mix, 15 = the phone's own microphone) to hud-session.log, so the recognizer's actual route
     * is known before anything is changed.
     */
    private AudioManager.AudioRecordingCallback recordingWatch;   // main thread only
    private String lastRecordingNote = "";

    private void watchRecordings() {
        final AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null || recordingWatch != null) return;
        lastRecordingNote = "";
        recordingWatch = new AudioManager.AudioRecordingCallback() {
            @Override
            public void onRecordingConfigChanged(List<android.media.AudioRecordingConfiguration> configs) {
                noteRecordings(configs);
            }
        };
        try {
            audio.registerAudioRecordingCallback(recordingWatch, main);
            noteRecordings(audio.getActiveRecordingConfigurations());
        } catch (Exception e) {
            recordingWatch = null;
        }
    }

    private void noteRecordings(List<android.media.AudioRecordingConfiguration> configs) {
        StringBuilder out = new StringBuilder();
        for (android.media.AudioRecordingConfiguration c : configs) {
            android.media.AudioDeviceInfo device = null;
            try {
                device = c.getAudioDevice();
            } catch (Exception ignored) {
            }
            out.append(" [src=").append(c.getClientAudioSource())
                    .append(" dev=").append(device == null ? "?" : String.valueOf(device.getType()))
                    .append(device == null || device.getAddress().isEmpty() ? "" : "/" + device.getAddress())
                    .append(" rate=").append(c.getClientFormat().getSampleRate())
                    .append(Build.VERSION.SDK_INT >= 29 && c.isClientSilenced() ? " silenced" : "")
                    .append(']');
        }
        String note = out.length() == 0 ? " none" : out.toString();
        if (note.equals(lastRecordingNote)) return;
        lastRecordingNote = note;
        HudDiagnostics.log("voice-rec:" + note);
    }

    private void unwatchRecordings() {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio != null && recordingWatch != null) {
            try {
                audio.unregisterAudioRecordingCallback(recordingWatch);
            } catch (Exception ignored) {
            }
        }
        recordingWatch = null;
    }

    private void destroyRecognizer() {
        unwatchRecordings();
        releaseListenFocus();
        if (recognizer != null) {
            try {
                recognizer.cancel();
                recognizer.destroy();
            } catch (Exception ignored) {
            }
            recognizer = null;
        }
    }

    private void cancelRecognition() {
        main.post(this::destroyRecognizer);
        VoiceActivity.cancelActive();
    }

    private void launchActivityFallback() {
        main.post(this::destroyRecognizer);
        new Thread(() -> {
            try {
                int code = Runtime.getRuntime().exec(new String[]{"su", "-c",
                        "am start -n " + context.getPackageName() + "/.VoiceActivity"}).waitFor();
                if (code != 0) throw new IllegalStateException("am start " + code);
            } catch (Exception e) {
                show(State.ERROR, "음성 인식 실행 실패", String.valueOf(e.getMessage()), ERROR_MS);
            }
        }, "hud-voice-fallback").start();
    }

    private final class ServiceListener implements RecognitionListener {
        private final int mySession;
        private boolean ready;

        ServiceListener(int mySession) {
            this.mySession = mySession;
        }

        private boolean current() {
            return mySession == session;
        }

        @Override
        public void onReadyForSpeech(Bundle params) {
            ready = true;
            if (current()) onReady();
        }

        @Override
        public void onPartialResults(Bundle partial) {
            if (current()) onPartial(VoiceActivity.first(partial));
        }

        @Override
        public void onResults(Bundle results) {
            destroyRecognizer();
            if (current()) onSpeechCandidates(candidates(results));
        }

        @Override
        public void onError(int error) {
            destroyRecognizer();
            if (!current()) return;
            boolean micBlocked = error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS
                    || error == SpeechRecognizer.ERROR_AUDIO || error == SpeechRecognizer.ERROR_CLIENT;
            boolean unheard = error == SpeechRecognizer.ERROR_NO_MATCH
                    || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT;
            if (!ready && micBlocked) {
                Log.w(TAG, "background microphone blocked (" + error + "), using VoiceActivity");
                launchActivityFallback();
            } else if (unheard && !lastPartial.isEmpty()) {
                // The final pass gave nothing, but words were already shown while listening.
                onSpeech(lastPartial);
            } else {
                onSpeechError(VoiceActivity.errorText(error));
            }
        }

        @Override public void onBeginningOfSpeech() { }
        @Override public void onRmsChanged(float rmsdB) { }
        @Override public void onBufferReceived(byte[] buffer) { }
        @Override public void onEndOfSpeech() { }
        @Override public void onEvent(int eventType, Bundle params) { }
    }

    // ── VoiceActivity 콜백 ─────────────────────────────────────────────

    /** 인식기가 소리를 받기 시작함: 이때부터 말하면 된다. */
    void onReady() {
        if (state == State.LISTENING) {
            title = "듣는 중";
            body = "말씀하세요";
        }
    }

    void onPartial(String text) {
        if (state == State.LISTENING && text != null && !text.isEmpty()) {
            lastPartial = text.trim();
            body = "\"" + text + "\"";
        }
    }

    void onSpeech(String text) {
        List<String> list = new ArrayList<>();
        if (text != null && !text.trim().isEmpty()) list.add(text.trim());
        onSpeechCandidates(list);
    }

    void onSpeechCandidates(List<String> list) {
        if (state != State.LISTENING) return;
        if (list.isEmpty() && !lastPartial.isEmpty()) list.add(lastPartial);
        if (list.isEmpty()) {
            show(State.ERROR, "못 알아들었어요", "버튼을 다시 누르고 말씀하세요", ERROR_MS);
            return;
        }
        final List<String> heard = new ArrayList<>(list);
        final int mySession = session;
        show(State.THINKING, "확인 중", "\"" + heard.get(0) + "\"", 0);
        new Thread(() -> handleSpeech(heard, mySession), "hud-voice-command").start();
    }

    private void handleSpeech(List<String> heard, int mySession) {
        try {
            // Direct commands: the best hypothesis first, then up to two alternatives.
            String said = heard.get(0);
            JSONObject reply = askEon(new JSONObject().put("op", "direct").put("text", said));
            for (int i = 1; i < Math.min(heard.size(), 3) && !reply.optBoolean("handled")
                    && reply.has("handled") && mySession == session; i++) {
                JSONObject alt = askEon(new JSONObject().put("op", "direct").put("text", heard.get(i)));
                if (alt.optBoolean("handled")) {
                    reply = alt;
                    said = heard.get(i);
                }
            }
            if (mySession != session) return;
            if (reply.optBoolean("handled")) {
                if (!reply.optBoolean("ok")) {
                    finish(State.ERROR, "직접 명령", reply.optString("error"));
                    return;
                }
                JSONObject proposal = reply.optJSONObject("proposal");
                if (proposal != null) {
                    String name = proposal.optString("name");
                    int target = reply.getInt("target");
                    synchronized (this) {
                        if (mySession != session) return;
                        pending = new JSONObject().put("kind", "direct-setting").put("name", name)
                                .put("title", proposal.optString("title", name)).put("value", target);
                        pendingAt = SystemClock.elapsedRealtime();
                        finish(State.CONFIRM, "설정 변경 확인", proposal.optString("title", name)
                                + " " + target + "로 저장하려면 음성 버튼을 다시 누르세요.");
                    }
                    return;
                }
                JSONObject setting = reply.optJSONObject("setting");
                if (setting != null) {
                    String detail = setting.optString("value");
                    if (reply.optBoolean("explain")) detail += ". " + setting.optString("descr");
                    finish(State.RESULT, setting.optString("title"), detail);
                    return;
                }
                JSONArray results = reply.optJSONArray("results");
                StringBuilder result = new StringBuilder();
                for (int i = 0; results != null && i < Math.min(results.length(), 3); i++) {
                    JSONObject item = results.optJSONObject(i);
                    if (item == null) continue;
                    if (result.length() > 0) result.append(", ");
                    result.append(item.optString("title")).append(" ").append(item.optString("value"));
                }
                finish(State.RESULT, "설정 검색", result.length() == 0 ? "일치하는 설정이 없습니다." : result.toString());
                return;
            }
            if (!AppPrefs.getClaudeApiKey(context).isEmpty()) {
                converse(withAlternatives(heard), mySession);
            } else if (!reply.has("handled")) {
                finish(State.ERROR, "직접 명령 연결 확인", reply.optString("error"));
            } else {
                finish(State.ERROR, "직접 명령 예시", "최저 크루즈 속도 얼마야? 또는 조향비 설정 찾아줘");
            }
        } catch (JSONException e) {
            if (mySession == session) finish(State.ERROR, "직접 명령 실패", e.getMessage());
        }
    }

    /** The driver's words for Claude, with the recognizer's other hypotheses when there are any. */
    private static String withAlternatives(List<String> heard) {
        if (heard.size() < 2) return heard.get(0);
        StringBuilder text = new StringBuilder(heard.get(0));
        text.append("\n\n(음성 인식 결과입니다. 위 문장이 어색하면 다음 다른 인식 후보 중 차 안에서 할 법한 말로 이해하세요: ");
        for (int i = 1; i < heard.size(); i++) {
            if (i > 1) text.append(" / ");
            text.append(heard.get(i));
        }
        return text.append(")").toString();
    }

    void onSpeechError(String message) {
        if (state == State.LISTENING) show(State.ERROR, "음성 인식 실패", message, ERROR_MS);
    }

    // ── EON (HUDPRM1) ─────────────────────────────────────────────────

    /** Called from the UDP receive loop for a datagram that starts with HUDPRM1R. */
    void onEonReply(byte[] data, int offset, int length) {
        try {
            String raw = new String(data, offset, length, StandardCharsets.UTF_8);
            JSONObject reply = new JSONObject(raw.substring("HUDPRM1R ".length()));
            String id = reply.optString("id", "");
            synchronized (eonReplies) {
                eonReplies.put(id, reply);
                eonReplies.notifyAll();
            }
        } catch (Exception e) {
            Log.w(TAG, "bad EON reply", e);
        }
    }

    private JSONObject askEon(JSONObject request) throws JSONException {
        String id = UUID.randomUUID().toString().substring(0, 12);
        request.put("id", id);
        byte[] data = ("HUDPRM1 " + request).getBytes(StandardCharsets.UTF_8);
        long deadline = SystemClock.elapsedRealtime() + EON_TIMEOUT_MS * 2;
        long nextSend = 0;
        synchronized (eonReplies) {
            while (true) {
                long now = SystemClock.elapsedRealtime();
                JSONObject reply = eonReplies.remove(id);
                if (reply != null) return reply;
                if (now >= deadline) break;
                if (now >= nextSend) {
                    if (!eon.send(data)) break;
                    nextSend = now + 400L;   // UDP 손실 대비 재전송(요청은 멱등)
                }
                try {
                    eonReplies.wait(Math.max(10L, Math.min(nextSend, deadline) - now));
                } catch (InterruptedException e) {
                    break;
                }
            }
        }
        return new JSONObject().put("ok", false).put("error", "S20Fe 응답 없음(연결 확인)");
    }

    private static final String[][] WARNINGS = {
            {"engineWarning", "엔진 경고등"}, {"airbagWarning", "에어백 경고등"},
            {"batteryWarning", "충전 경고등"}, {"oilPressureWarning", "엔진오일 압력 경고등"},
            {"absWarning", "ABS 경고등"}, {"steerFaultPermanent", "조향(MDPS) 고장"},
            {"steerFaultTemporary", "조향(MDPS) 일시 오류"}, {"aebSystemFault", "AEB 시스템 고장"},
            {"blindSpotSystemFault", "후측방(BSD) 시스템 고장"}, {"lowFuelWarning", "연료 부족"},
            {"parkingBrake", "주차브레이크 체결"}, {"seatbeltUnlatched", "안전벨트 미착용"}};
    private static final String[][] OPENINGS = {
            {"fl", "운전석"}, {"fr", "조수석"}, {"rl", "뒤 왼쪽"}, {"rr", "뒤 오른쪽"},
            {"trunk", "트렁크"}, {"hood", "보닛"}};

    /** Vehicle health from the HUD packet the app already receives (no extra EON work). */
    private JSONObject vehicleStatus() throws JSONException {
        JSONObject s = packetReader.get();
        long age = packetAgeMs.getAsLong();
        if (s == null || age > 3_000L) {
            return new JSONObject().put("ok", false).put("error", "S20Fe 데이터 없음(연결 확인)");
        }
        JSONObject out = new JSONObject().put("ok", true);
        JSONArray warnings = new JSONArray();
        for (String[] w : WARNINGS) if (s.optBoolean(w[0], false)) warnings.put(w[1]);
        out.put("warnings", warnings);
        JSONObject tpms = s.optJSONObject("tpms");
        if (tpms != null && tpms.optDouble("fl", -1) > 0) {
            out.put("tpms_psi", new JSONObject().put("앞왼쪽", tpms.optDouble("fl")).put("앞오른쪽", tpms.optDouble("fr"))
                    .put("뒤왼쪽", tpms.optDouble("rl")).put("뒤오른쪽", tpms.optDouble("rr")));
        }
        double volt = s.optDouble("batteryVoltage", -1);
        if (volt > 0) out.put("battery_v", volt);
        if (s.optDouble("fuelLevel", -1) >= 0) out.put("fuel_level", s.optDouble("fuelLevel"));
        if (s.optDouble("distanceToEmpty", -1) >= 0) out.put("range_km", s.optDouble("distanceToEmpty"));
        if (s.optDouble("odometer", -1) >= 0) out.put("odometer_km", s.optDouble("odometer"));
        if (s.optDouble("outsideTemp", -1000) > -100) out.put("outside_c", s.optDouble("outsideTemp"));
        JSONObject sys = s.optJSONObject("system");
        if (sys != null) {
            if (!sys.isNull("engineTemp")) out.put("engine_oil_c", sys.opt("engineTemp"));
            if (!sys.isNull("coolantTemp")) out.put("coolant_c", sys.opt("coolantTemp"));
            out.put("s20fe", new JSONObject().put("temp_c", sys.optDouble("temp")).put("cpu", sys.optDouble("cpu")));
        }
        JSONArray open = new JSONArray();
        JSONObject doors = s.optJSONObject("doors");
        if (doors != null) for (String[] d : OPENINGS) if (doors.optBoolean(d[0], false)) open.put(d[1] + " 문");
        JSONObject windows = s.optJSONObject("windows");
        if (windows != null) for (int i = 0; i < 4; i++) {
            if (windows.optBoolean(OPENINGS[i][0], false)) open.put(OPENINGS[i][1] + " 창문");
        }
        out.put("open", open);
        JSONObject alert = s.optJSONObject("alert");
        if (alert != null && !alert.optString("text1", "").isEmpty()) {
            out.put("openpilot_alert", (alert.optString("text1") + " " + alert.optString("text2", "")).trim());
        }
        return out;
    }

    static String systemLabel(String action) {
        if ("pull".equals(action)) return "git pull";
        if ("reboot".equals(action)) return "S20Fe 재부팅";
        return "git pull + 재부팅";
    }

    /** Runs the confirmed git pull / reboot on EON and follows it until it finishes. */
    private void applySystem(JSONObject p, int mySession) throws JSONException {
        String action = p.optString("action");
        JSONObject r = askEon(new JSONObject().put("op", "system").put("action", action));
        if (!r.optBoolean("ok")) {
            finish(State.ERROR, "실행 안 됨", r.optString("error"));
            return;
        }
        String job = r.optString("job");
        long deadline = SystemClock.elapsedRealtime() + 150_000L;
        while (SystemClock.elapsedRealtime() < deadline) {
            if (mySession != session) return;
            show(State.THINKING, systemLabel(action), "S20Fe 에서 실행 중", 0);
            SystemClock.sleep(1_000L);
            JSONObject st = askEon(new JSONObject().put("op", "system_status").put("job", job));
            if (st.optBoolean("running")) continue;
            if (st.has("result")) {
                finish(st.optBoolean("ok") ? State.RESULT : State.ERROR, systemLabel(action), st.optString("result"));
                return;
            }
            if (action.contains("reboot") && "S20Fe 응답 없음(연결 확인)".equals(st.optString("error"))) {
                finish(State.RESULT, systemLabel(action), "S20Fe 재부팅 중");
                return;
            }
        }
        finish(State.ERROR, systemLabel(action), "시간 초과(S20Fe 상태 확인)");
    }

    /**
     * Destination card. Near (auto): guidance starts after NAV_AUTO_MS; the remote button starts
     * it at once and the call button drops it (fresh listening). Far: the usual button confirm.
     */
    private void startNavCountdown(JSONObject p, String answer, int mySession) {
        startNavCountdown(p, answer, mySession, true);
    }

    private void startNavCountdown(JSONObject p, String answer, int mySession, boolean aloud) {
        String place = p.optString("name");
        synchronized (this) {
            pending = p;
            pendingAt = SystemClock.elapsedRealtime();
        }
        if (!p.optBoolean("auto")) {
            finish(State.CONFIRM, "안내할까요?  버튼 = 안내", answer.isEmpty() ? place : answer);
            return;
        }
        // A little longer than the countdown so the card is still up when guidance starts.
        show(State.CONFIRM, "안내 시작", answer.isEmpty() ? place + "(으)로 안내할게요" : answer, NAV_AUTO_MS + 400L);
        if (aloud) speak(answer.isEmpty() ? place + "(으)로 안내할게요" : answer);
        main.postDelayed(() -> {
            JSONObject go;
            synchronized (this) {
                if (pending != p || session != mySession) return;   // 취소·새 요청·버튼으로 이미 시작
                pending = null;
                go = p;
            }
            final int s = ++session;
            new Thread(() -> applyPending(go, s), "hud-voice-nav").start();
        }, NAV_AUTO_MS);
    }

    private void applyPending(JSONObject p, int mySession) {
        try {
            if ("nav".equals(p.optString("kind"))) {
                String error = NavDestination.launch(context, p.optInt("app", AppPrefs.getNavApp(context)),
                        p.optString("name"), p.optDouble("lat"), p.optDouble("lon"));
                if (mySession != session) return;
                if (error == null) {
                    show(State.RESULT, "안내 시작", p.optString("name"), RESULT_MS);   // 이미 말했으니 다시 읽지 않음
                } else {
                    finish(State.ERROR, "안내 실패", error);
                }
                return;
            }
            if ("system".equals(p.optString("kind"))) {
                applySystem(p, mySession);
                return;
            }
            String op = "direct-setting".equals(p.optString("kind")) ? "direct_set" : "set";
            JSONObject r = askEon(new JSONObject().put("op", op)
                    .put("name", p.optString("name")).put("value", p.optInt("value")));
            if (mySession != session) return;
            if (r.optBoolean("ok")) {
                finish(State.RESULT, "적용됨", p.optString("title", p.optString("name"))
                        + "  " + r.optInt("before") + " → " + r.optInt("after"));
            } else {
                finish(State.ERROR, "적용 안 됨", r.optString("error"));
            }
        } catch (JSONException e) {
            finish(State.ERROR, "적용 실패", e.getMessage());
        }
    }

    // ── Claude ────────────────────────────────────────────────────────

    private static final String SYSTEM = "너는 제네시스 DH 차량의 오픈파일럿(S20Fe) 외부 HUD 음성 비서다. "
            + "운전 중이므로 최종 답은 한국어 평문 2문장, 70자 안쪽으로 짧게(검색·지식 질문은 3문장, 130자까지). 마크다운·목록·이모지·출처 표기 금지. "
            + "오픈파일럿 설정 질문이면 search_settings 로 찾는다. 설정 제목은 영어, 설명은 한국어이므로 "
            + "한국어 키워드와 영어 키워드(예: 차간→follow, gap / 가속→accel / 정지→stop)를 함께 넣는다. "
            + "값을 알려줄 때는 현재값과 범위를 말한다. "
            + "search_settings 결과에 이미 현재값(value)·범위가 들어 있으니 get_setting 을 다시 부르지 말고 "
            + "바로 답하거나 set_setting 한다(응답 속도). get_setting 은 이름을 정확히 알 때만 쓴다. "
            + "운전자가 숫자를 직접 말했으면 set_setting 에 user_stated_value=true. "
            + "'10 내려', '5 올려'처럼 변화량을 말한 경우도 운전자가 정한 값이니 검색 결과의 현재값에 "
            + "더하거나 뺀 값을 user_stated_value=true 로 바로 설정한다. "
            + "운전자가 '부드럽게' 같은 말만 했고 네가 값을 정했으면 user_stated_value=false 로 한 번만 제안한다. "
            + "그러면 앱이 운전자 확인을 받으니, 버튼을 누르면 적용된다고 짧게 말한다. "
            + "후보가 여러 개면 가장 맞는 것을 고르고, 애매하면 상위 2~3개 제목을 짧게 말해 다시 묻는다. "
            + "설정속도 요청은 cruise_speed 를 쓰고 결과는 '설정속도 80→100'처럼 말한다. "
            + "차간거리 몇 칸·단계 요청은 cruise_gap 을 쓴다(TFollowGap 설정이 아님). "
            + "'한 칸 늘려'는 현재 단계+1, '줄여'는 -1. 결과는 '차간 2→3단'처럼 말한다. "
            + "길안내·목적지 요청(예: 오산역 가자, 근처 주유소 안내해줘)은 navigate_to 에 장소 이름만 넣는다"
            + "('가자'·'안내해줘'·'으로' 같은 말은 뺀다. '근처'·'가까운'은 빼지 말고 앞에 둔다: '근처 주유소', '가까운 이마트' → 가까운 순으로 찾는다). "
            + "결과가 nearest=true 면 가장 가까운 곳이니 거리도 말한다. 결과가 auto=true 면 '○○로 안내할게요'처럼 짧게, "
            + "auto=false 면 거리와 함께 '버튼을 누르면 안내해요'라고 답한다. "
            + "결과가 mode=list 면 후보를 '1 오산역 2km, 2 오산대역 5km'처럼 번호·짧은 이름·거리만 한 줄로 나열하고 "
            + "'몇 번으로 갈까요?'로 끝낸다(주소는 이름이 같을 때만 동네 이름 정도). "
            + "운전자가 '1번', '두 번째', '첫 번째 거'처럼 번호로 고르면 navigate_to 에 choice 만 넣는다. "
            + "결과가 mode=touch 면 '내비 화면에서 골라 주세요'라고만 답한다. "
            + "집·회사도 navigate_to 에 '집', '회사'로 넣는다(주소가 없다고 하면 그대로 알린다). 경유지 추가, navigate_to 가 실패한 경우는 open_nav_voice 로 내비 음성창을 열고 "
            + "'내비에 목적지를 말씀하세요'라고만 답한다. "
            + "음악 요청은 music 을 쓴다(재생·일시정지·다음 곡·이전 곡·지금 곡, '○○ 틀어줘'는 action=search). "
            + "분위기만 말하면('신나는 노래') 어울리는 검색어를 네가 정해 search 한다. 결과는 '○○ 틀게요'처럼 짧게. "
            + "차 상태·경고등·타이어·배터리 질문은 vehicle_status 를 쓰고, 이상 있는 것만 짧게 말한다(없으면 '이상 없어요'). "
            + "깃풀·재부팅 요청은 system_command 로 확인 카드만 띄우고 '버튼을 누르면 실행해요'라고 답한다. "
            + "날씨·뉴스 같은 일반 질문은 web_search 를 쓴다. 차량 조작(조향·가감속 직접 명령)은 하지 않는다.";

    private static JSONArray tools() throws JSONException {
        JSONArray t = new JSONArray();
        t.put(new JSONObject().put("name", "search_settings")
                .put("description", "오픈파일럿 설정(APM 목록)을 키워드로 검색. 이름·제목·설명·현재값·범위를 돌려준다.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject().put("keywords", new JSONObject()
                                .put("type", "array").put("items", new JSONObject().put("type", "string"))
                                .put("description", "한국어와 영어 키워드 2~6개")))
                        .put("required", new JSONArray().put("keywords"))));
        t.put(new JSONObject().put("name", "get_setting")
                .put("description", "설정 하나의 현재값·범위·기본값·설명.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject().put("name", new JSONObject().put("type", "string")))
                        .put("required", new JSONArray().put("name"))));
        t.put(new JSONObject().put("name", "set_setting")
                .put("description", "설정값 변경. S20Fe 가 범위를 검사하고 주행 중에는 크루즈·종방향 그룹만 바꾼다.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject()
                                .put("name", new JSONObject().put("type", "string"))
                                .put("value", new JSONObject().put("type", "integer"))
                                .put("user_stated_value", new JSONObject().put("type", "boolean")
                                        .put("description", "운전자가 이 숫자를 직접 말했으면 true")))
                        .put("required", new JSONArray().put("name").put("value").put("user_stated_value"))));
        t.put(new JSONObject().put("name", "cruise_gap")
                .put("description", "크루즈 차간 단계(1~4칸)를 목표 단계로 맞춘다. 차간 단계는 설정값이 아니라 GAP 버튼 상태이므로 "
                        + "'차간거리 한 칸 늘려줘' 같은 요청에 쓴다. 현재 단계는 current_gap 으로 먼저 확인할 수 있다.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject()
                                .put("target", new JSONObject().put("type", "integer")
                                        .put("description", "목표 단계 1~4. 0 이면 현재 단계만 읽는다")))
                        .put("required", new JSONArray().put("target"))));
        t.put(new JSONObject().put("name", "system_command")
                .put("description", "S20Fe git pull / 재부팅. 인게이지 중이 아니면 가능. 바로 실행되지 않고 운전자가 리모컨 "
                        + "버튼으로 확인해야 실행된다. 'pull 하고 재부팅'은 pull_reboot.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject().put("action", new JSONObject().put("type", "string")
                                .put("enum", new JSONArray().put("pull").put("reboot").put("pull_reboot"))))
                        .put("required", new JSONArray().put("action"))));
        t.put(new JSONObject().put("name", "cruise_speed")
                .put("description", "크루즈 설정속도(km/h)를 바꾼다. '속도 100으로'는 target=100, '10 올려'는 delta=10, "
                        + "'속도 내려'처럼 숫자가 없으면 delta=-10. 크루즈가 켜져 있어야 한다.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject()
                                .put("target", new JSONObject().put("type", "integer").put("description", "목표 km/h"))
                                .put("delta", new JSONObject().put("type", "integer").put("description", "변화량 km/h")))));
        t.put(new JSONObject().put("name", "vehicle_status")
                .put("description", "차량 상태 진단: 켜진 경고등, 타이어 공기압(psi), 배터리 전압, 연료·주행가능거리, "
                        + "엔진오일·냉각수 온도, 열린 문·창문, 주차브레이크, 오파 경고, S20Fe 온도. '차 상태 어때?' 등에 쓴다.")
                .put("input_schema", new JSONObject().put("type", "object").put("properties", new JSONObject())));
        t.put(new JSONObject().put("name", "car_wiper")
                .put("description", "앞 유리 와이퍼를 한 번 닦는다(B-CAN). 워셔액은 나오지 않는다(이 차는 B-CAN 으로 "
                        + "워셔 펌프를 켤 수 없음). '와이퍼 한 번', '유리 닦아' 등에 쓴다. 워셔액을 달라고 하면 "
                        + "와이퍼만 가능하다고 알려 준다.")
                .put("input_schema", new JSONObject().put("type", "object").put("properties", new JSONObject())));
        t.put(new JSONObject().put("name", "open_nav_voice")
                .put("description", "선택된 내비(티맵·네이버·카카오)의 자체 음성 검색창을 연다. 길안내·목적지·경유지 요청일 때 쓴다. "
                        + "열린 뒤 운전자가 내비에 목적지를 다시 말해야 한다.")
                .put("input_schema", new JSONObject().put("type", "object").put("properties", new JSONObject())));
        t.put(new JSONObject().put("name", "navigate_to")
                .put("description", "장소를 찾아 선택된 내비(티맵·네이버)로 안내한다. 운전자 설정에 따라 바로 안내(mode=direct: "
                        + "가까우면 auto=true 로 3초 뒤 시작, 멀면 버튼 확인), HUD 번호 목록(mode=list: 운전자가 번호를 말하면 "
                        + "choice 로 다시 부른다), 내비 검색 목록 열기(mode=touch) 중 하나로 동작한다.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject()
                                .put("place", new JSONObject().put("type", "string")
                                        .put("description", "검색할 장소 이름. 예: 오산역, 동탄 이마트, 근처 주유소, 가까운 이마트"))
                                .put("choice", new JSONObject().put("type", "integer")
                                        .put("description", "앞서 보여준 목록에서 운전자가 고른 번호(1부터). 이때 place 는 비워도 된다")))));
        t.put(new JSONObject().put("name", "music")
                .put("description", "폰의 음악 앱 조작(소리는 차량 스피커). search 는 곡·가수·분위기 검색어로 재생.")
                .put("input_schema", new JSONObject().put("type", "object")
                        .put("properties", new JSONObject()
                                .put("action", new JSONObject().put("type", "string").put("enum", new JSONArray()
                                        .put("play").put("pause").put("next").put("previous")
                                        .put("search").put("now_playing")))
                                .put("query", new JSONObject().put("type", "string")
                                        .put("description", "search 일 때 검색어"))
                                .put("app", new JSONObject().put("type", "string")
                                        .put("description", "운전자가 앱을 말했을 때만")
                                        .put("enum", musicAppNames())))
                        .put("required", new JSONArray().put("action"))));
        t.put(webSearch(3));
        return t;
    }

    private static JSONArray musicAppNames() {
        JSONArray names = new JSONArray();
        for (String[] a : MusicControl.APPS) names.put(a[0]);
        return names;
    }

    private void converse(String said, int mySession) {
        navListShown = false;
        try {
            JSONArray messages;
            synchronized (this) {
                long now = SystemClock.elapsedRealtime();
                messages = now - historyAt <= CONTEXT_KEEP_MS ? history : new JSONArray();
            }
            messages.put(new JSONObject().put("role", "user").put("content", said));
            JSONObject proposal = null;
            String answer = "";
            for (int round = 0; round < MAX_ROUNDS; round++) {
                if (mySession != session) return;
                JSONObject response = callClaude(messages);
                JSONArray content = response.optJSONArray("content");
                if (content == null) content = new JSONArray();
                messages.put(new JSONObject().put("role", "assistant").put("content", content));
                String stop = response.optString("stop_reason");
                StringBuilder text = new StringBuilder();
                JSONArray results = new JSONArray();
                for (int i = 0; i < content.length(); i++) {
                    JSONObject block = content.getJSONObject(i);
                    String type = block.optString("type");
                    if ("text".equals(type)) {
                        text.append(block.optString("text"));
                    } else if ("tool_use".equals(type)) {
                        if (mySession == session) show(State.THINKING, "확인 중", toolLabel(block), 0);
                        JSONObject[] proposed = new JSONObject[1];
                        String result = runTool(block, proposed);
                        if (proposed[0] != null) proposal = proposed[0];
                        results.put(new JSONObject().put("type", "tool_result")
                                .put("tool_use_id", block.optString("id")).put("content", result));
                    } else if ("server_tool_use".equals(type) && mySession == session) {
                        show(State.THINKING, "검색 중", block.optJSONObject("input") == null ? ""
                                : block.optJSONObject("input").optString("query"), 0);
                    }
                }
                answer = text.toString().trim();
                if ("tool_use".equals(stop) && results.length() > 0) {
                    messages.put(new JSONObject().put("role", "user").put("content", results));
                    continue;
                }
                if ("pause_turn".equals(stop)) continue;   // 서버 검색이 길어진 경우 그대로 이어서 보낸다
                break;
            }
            synchronized (this) {
                history = messages;
                historyAt = SystemClock.elapsedRealtime();
            }
            if (mySession != session) return;
            if (answer.isEmpty()) answer = "답을 만들지 못했어요";
            if (proposal != null && "nav".equals(proposal.optString("kind"))) {
                startNavCountdown(proposal, answer, mySession);
            } else if (proposal == null && navListShown) {
                // 목록은 읽고 고를 시간이 필요하다.
                show(State.RESULT, "번호로 고르기", answer, NAV_LIST_MS);
                speak(answer);
            } else if (proposal != null) {
                synchronized (this) {
                    pending = proposal;
                    pendingAt = SystemClock.elapsedRealtime();
                }
                boolean system = "system".equals(proposal.optString("kind"));
                finish(State.CONFIRM, system ? "실행할까요?  버튼 = 실행" : "적용할까요?  버튼 = 적용",
                        system ? proposal.optString("title") + " · " + answer : answer);
            } else {
                finish(State.RESULT, "AI", answer);
            }
        } catch (ApiError e) {
            if (mySession == session) finish(State.ERROR, "AI 오류", e.getMessage());
        } catch (Exception e) {
            Log.w(TAG, "converse failed", e);
            if (mySession == session) finish(State.ERROR, "AI 연결 실패", "인터넷(LTE) 연결을 확인하세요");
        }
    }

    private static String toolLabel(JSONObject block) {
        String name = block.optString("name");
        if ("search_settings".equals(name)) return "설정 찾는 중";
        if ("get_setting".equals(name)) return "현재값 읽는 중";
        if ("set_setting".equals(name)) return "설정 바꾸는 중";
        if ("open_nav_voice".equals(name)) return "내비 음성창 여는 중";
        if ("cruise_gap".equals(name)) return "차간 단계 맞추는 중";
        if ("system_command".equals(name)) return "실행 가능 여부 확인 중";
        if ("vehicle_status".equals(name)) return "차량 상태 확인 중";
        if ("cruise_speed".equals(name)) return "설정속도 맞추는 중";
        if ("car_wiper".equals(name)) return "와이퍼 닦는 중";
        if ("navigate_to".equals(name)) return "장소 찾는 중";
        if ("music".equals(name)) return "음악 조작 중";
        return name;
    }

    private String runTool(JSONObject block, JSONObject[] proposed) throws JSONException {
        JSONObject input = block.optJSONObject("input");
        if (input == null) input = new JSONObject();
        String name = block.optString("name");
        JSONObject reply;
        if ("search_settings".equals(name)) {
            reply = askEon(new JSONObject().put("op", "search")
                    .put("keywords", input.optJSONArray("keywords") == null ? new JSONArray()
                            : input.optJSONArray("keywords")));
        } else if ("get_setting".equals(name)) {
            reply = askEon(new JSONObject().put("op", "get").put("name", input.optString("name")));
        } else if ("set_setting".equals(name)) {
            if (!input.optBoolean("user_stated_value", false)) {
                // 운전자가 말하지 않은 값: 먼저 이름·범위를 확인만 하고, 적용은 버튼 확인 뒤에.
                JSONObject check = askEon(new JSONObject().put("op", "get").put("name", input.optString("name")));
                if (!check.optBoolean("ok")) return check.toString();
                JSONObject s = check.optJSONObject("setting");
                int value = input.optInt("value");
                if (s != null && (value < s.optInt("min", Integer.MIN_VALUE) || value > s.optInt("max", Integer.MAX_VALUE))) {
                    return new JSONObject().put("ok", false).put("error", "범위 밖 값").put("setting", s).toString();
                }
                proposed[0] = new JSONObject().put("name", input.optString("name")).put("value", value)
                        .put("title", s == null ? input.optString("name") : s.optString("title"));
                return new JSONObject().put("ok", true).put("status", "운전자 확인 대기")
                        .put("note", "아직 적용 안 됨. 운전자가 리모컨 버튼을 다시 누르면 적용된다.")
                        .put("current", s == null ? JSONObject.NULL : s.opt("value")).toString();
            }
            reply = askEon(new JSONObject().put("op", "set").put("name", input.optString("name"))
                    .put("value", input.optInt("value")));
        } else if ("cruise_speed".equals(name)) {
            reply = cruiseSpeed(input.has("target") ? input.optInt("target") : Integer.MIN_VALUE,
                    input.optInt("delta", 0));
        } else if ("vehicle_status".equals(name)) {
            reply = vehicleStatus();
        } else if ("system_command".equals(name)) {
            String action = input.optString("action");
            reply = askEon(new JSONObject().put("op", "system_check").put("action", action));
            if (reply.optBoolean("ok")) {
                proposed[0] = new JSONObject().put("kind", "system").put("action", action)
                        .put("title", systemLabel(action));
                reply = new JSONObject().put("ok", true).put("status", "운전자 확인 대기")
                        .put("note", "아직 실행 안 됨. 운전자가 리모컨 버튼을 누르면 실행된다.");
            }
        } else if ("cruise_gap".equals(name)) {
            reply = cruiseGap(input.optInt("target", 0));
        } else if ("car_wiper".equals(name)) {
            reply = askEon(new JSONObject().put("op", "washer"));
        } else if ("navigate_to".equals(name)) {
            reply = navigateTo(input.optString("place"), input.optInt("choice", 0), proposed);
        } else if ("music".equals(name)) {
            reply = MusicControl.run(context, input.optString("action"), input.optString("query"),
                    input.optString("app"));
        } else if ("open_nav_voice".equals(name)) {
            String error = openNavVoice();
            reply = error == null
                    ? new JSONObject().put("ok", true).put("note", "내비 음성창이 열림. 운전자에게 목적지를 내비에 말하라고 안내")
                    : new JSONObject().put("ok", false).put("error", error);
        } else {
            reply = new JSONObject().put("ok", false).put("error", "알 수 없는 도구");
        }
        return reply.toString();
    }

    /** Looks the place up and proposes guidance; the app starts it (see converse / applyPending). */
    private JSONObject navigateTo(String place, int choice, JSONObject[] proposed) throws JSONException {
        return navigateTo(AppPrefs.getNavApp(context), place, choice, proposed);
    }

    private JSONObject navigateTo(int navApp, String place, int choice, JSONObject[] proposed) throws JSONException {
        String key = AppPrefs.getKakaoRestKey(context);
        int mode = AppPrefs.getNavPickMode(context);
        if (choice > 0) {
            JSONArray list;
            synchronized (this) {
                list = SystemClock.elapsedRealtime() - navCandidatesAt <= NAV_LIST_KEEP_MS ? navCandidates : null;
            }
            if (list == null || choice > list.length()) {
                return new JSONObject().put("ok", false).put("error", list == null
                        ? "고를 목록이 없음(장소를 다시 말해 달라고 안내)" : "목록에 " + choice + "번 없음");
            }
            JSONObject c = list.getJSONObject(choice - 1);
            proposed[0] = new JSONObject().put("kind", "nav").put("auto", true)
                    .put("title", c.optString("name")).put("name", c.optString("name"))
                    .put("lat", c.optDouble("lat")).put("lon", c.optDouble("lon"));
            return new JSONObject().put("ok", true).put("mode", "direct").put("auto", true)
                    .put("status", "3초 뒤 자동 안내").put("place", c.optString("name"));
        }
        int saved = SavedPlace.of(place);
        if (saved != SavedPlace.NONE) return navigateSaved(navApp, saved, key, proposed);
        if (mode == AppPrefs.NAV_PICK_TOUCH && (navApp == 1 || navApp == 2)) {
            String error = NavDestination.openSearch(context, navApp, place);
            return error == null
                    ? new JSONObject().put("ok", true).put("mode", "touch").put("note", "내비 검색 목록이 열림")
                    : new JSONObject().put("ok", false).put("error", error).put("note", "open_nav_voice 로 내비 음성창을 열 것");
        }
        if (navApp != 1 && navApp != 2) {
            return new JSONObject().put("ok", false)
                    .put("error", navApp == 3 ? "카카오내비는 바로 안내 미지원" : "선택된 내비 없음")
                    .put("note", "open_nav_voice 로 내비 음성창을 열 것");
        }
        if (key.isEmpty()) {
            return new JSONObject().put("ok", false).put("error", "카카오 REST 키 없음(HUD 앱 AI 설정)")
                    .put("note", "open_nav_voice 로 내비 음성창을 열 것");
        }
        JSONObject packet = packetReader.get();
        JSONObject found = NavDestination.search(key, place, NearbyQuery.of(place).nearest
                ? NavDestination.exactPosition(packet) : NavDestination.position(packet));
        if (!found.optBoolean("ok")) return found;
        JSONArray candidates = found.optJSONArray("candidates");
        if (mode == AppPrefs.NAV_PICK_VOICE && candidates != null && candidates.length() > 1) {
            synchronized (this) {
                navCandidates = candidates;
                navCandidatesAt = SystemClock.elapsedRealtime();
            }
            navListShown = true;
            JSONArray spoken = new JSONArray();
            for (int i = 0; i < candidates.length(); i++) {
                JSONObject c = candidates.getJSONObject(i);
                Object d = c.opt("distance_m");
                spoken.put(new JSONObject().put("no", i + 1).put("name", c.optString("name"))
                        .put("address", c.optString("address"))
                        .put("distance_km", d instanceof Number
                                ? Math.round(((Number) d).doubleValue() / 100d) / 10d : JSONObject.NULL));
            }
            return new JSONObject().put("ok", true).put("mode", "list").put("candidates", spoken)
                    .put("nearest", found.optBoolean("nearest"))
                    .put("note", "운전자가 통화 버튼을 누르고 번호를 말하면 choice 로 안내");
        }
        boolean auto = !found.optBoolean("far", true);
        proposed[0] = new JSONObject().put("kind", "nav").put("auto", auto)
                .put("title", found.optString("name")).put("name", found.optString("name"))
                .put("lat", found.optDouble("lat")).put("lon", found.optDouble("lon"));
        Object dist = found.opt("distance_m");
        return new JSONObject().put("ok", true).put("mode", "direct")
                .put("status", auto ? "3초 뒤 자동 안내" : "운전자 버튼 확인 대기")
                .put("auto", auto)
                .put("place", found.optString("name"))
                .put("address", found.optString("address"))
                .put("distance_km", dist instanceof Number
                        ? Math.round(((Number) dist).doubleValue() / 100d) / 10d : JSONObject.NULL)
                .put("nearest", found.optBoolean("nearest"))
                .put("others", found.optJSONArray("others"));
    }

    /** "집"·"회사": guidance to the address in the settings, never a list. "saved" keeps nMirror from searching the word. */
    private JSONObject navigateSaved(int navApp, int kind, String key, JSONObject[] proposed) throws JSONException {
        String label = SavedPlace.label(kind);
        String address = AppPrefs.getSavedPlace(context, kind);
        JSONObject failed = new JSONObject().put("ok", false).put("mode", "saved");
        if (navApp != 1 && navApp != 2) return failed.put("error", "네이버·티맵에서만 바로 안내됨");
        if (address.isEmpty()) return failed.put("error", "HUD 앱 AI 설정에 " + label + " 주소가 없음");
        if (key.isEmpty()) return failed.put("error", "카카오 REST 키 없음(HUD 앱 AI 설정)");
        JSONObject found = NavDestination.searchAddress(key, address, NavDestination.position(packetReader.get()));
        if (!found.optBoolean("ok")) return failed.put("error", label + ": " + found.optString("error"));
        proposed[0] = new JSONObject().put("kind", "nav").put("auto", true).put("title", label).put("name", label)
                .put("lat", found.optDouble("lat")).put("lon", found.optDouble("lon"));
        Object d = found.opt("distance_m");
        return new JSONObject().put("ok", true).put("mode", "direct").put("auto", true)
                .put("status", "3초 뒤 자동 안내").put("place", label).put("address", found.optString("address"))
                .put("distance_km", d instanceof Number
                        ? Math.round(((Number) d).doubleValue() / 100d) / 10d : JSONObject.NULL);
    }

    private static final int SPEED_MIN = 30;
    private static final int SPEED_MAX = 150;

    private int setSpeed() {
        JSONObject s = packetReader.get();
        int v = s == null ? 0 : s.optInt("set", 0);
        return v > 0 && v < 250 ? v : 0;
    }

    /**
     * Steps the cruise set speed with the virtual RES/SET buttons (long = 10 km/h steps),
     * reading the real set speed back from the HUD packet after each press.
     */
    private JSONObject cruiseSpeed(int target, int delta) throws JSONException {
        int current = setSpeed();
        if (current == 0 || packetAgeMs.getAsLong() > 3_000L) {
            return new JSONObject().put("ok", false).put("error", "크루즈 설정속도가 없음(크루즈 켠 뒤 다시)");
        }
        if (target == Integer.MIN_VALUE) target = current + (delta == 0 ? 0 : delta);
        target = Math.max(SPEED_MIN, Math.min(SPEED_MAX, target));
        int before = current;
        for (int press = 0; press < 25 && current != target; press++) {
            int diff = target - current;
            String cmd = Math.abs(diff) >= 10 ? (diff > 0 ? "res_long" : "set_long") : (diff > 0 ? "res" : "set");
            JSONObject r = askEon(new JSONObject().put("op", "press").put("cmd", cmd));
            if (!r.optBoolean("ok")) {
                return r.put("before", before).put("after", setSpeed());
            }
            int seen = current;
            long wait = cmd.endsWith("_long") ? 2_000L : 1_200L;   // 길게 누름은 0.4초 이상 눌렀다 뗀다
            long until = SystemClock.elapsedRealtime() + wait;
            while (seen == current && SystemClock.elapsedRealtime() < until) {
                SystemClock.sleep(100L);
                seen = setSpeed();
            }
            if (seen == current) {
                return new JSONObject().put("ok", false).put("error", "설정속도가 바뀌지 않음")
                        .put("before", before).put("after", current);
            }
            current = seen;
            // 짧게 누름으로 목표를 지나쳤으면(버튼 단위가 1 이 아닌 경우) 그 자리에서 멈춘다.
            // 길게 누름(10 단위)이 넘친 경우는 다음 루프에서 짧게 눌러 되돌린다.
            if (!cmd.endsWith("_long") && Integer.signum(target - current) == -Integer.signum(diff)) break;
        }
        return new JSONObject().put("ok", current == target).put("before", before).put("after", current)
                .put("error", current == target ? "" : "목표에 도달하지 못함");
    }

    /**
     * Presses GAP until the HUD packet shows the target step (max 4 presses), reading the
     * real step back after each press because the car decides the cycle order.
     */
    private JSONObject cruiseGap(int target) throws JSONException {
        int current = gapReader.getAsInt();
        if (current < 1 || current > 4) {
            return new JSONObject().put("ok", false).put("error", "현재 차간 단계를 알 수 없음(시동·크루즈 확인)");
        }
        if (target == 0 || target == current) {
            return new JSONObject().put("ok", true).put("gap", current);
        }
        if (target < 1 || target > 4) {
            return new JSONObject().put("ok", false).put("error", "차간 단계는 1~4").put("gap", current);
        }
        int before = current;
        for (int press = 0; press < 4; press++) {
            JSONObject r = askEon(new JSONObject().put("op", "press").put("cmd", "gap"));
            if (!r.optBoolean("ok")) {
                return r.put("gap", gapReader.getAsInt()).put("before", before);
            }
            // 버튼 → 차량 → 다음 패킷까지 기다렸다가 실제 단계를 다시 읽는다.
            int seen = current;
            for (int wait = 0; wait < 10 && seen == current; wait++) {
                SystemClock.sleep(120L);
                seen = gapReader.getAsInt();
            }
            current = seen;
            if (current == target) {
                return new JSONObject().put("ok", true).put("before", before).put("after", current);
            }
        }
        return new JSONObject().put("ok", false).put("error", "목표 단계에 도달하지 못함")
                .put("before", before).put("after", current);
    }

    static final class ApiError extends Exception {
        ApiError(String message) {
            super(message);
        }
    }

    private String placeName = "";
    private double[] placeAt;

    /** The time and place for the system prompt (this app's assistant and nMirror's). Not on the main thread. */
    String nowAndHere() {
        double[] here = NavDestination.position(packetReader.get());
        return VoiceContext.text(System.currentTimeMillis(), here == null ? "" : place(here), here);
    }

    /** City and district from Android's geocoder; empty when it is slow or not there (then the coordinates are used). */
    private String place(double[] here) {
        synchronized (this) {
            if (placeAt != null && VoiceContext.km(placeAt, here) < 2d) return placeName;
        }
        Thread lookup = new Thread(() -> {
            try {
                List<android.location.Address> found = new android.location.Geocoder(context, Locale.KOREA)
                        .getFromLocation(here[0], here[1], 1);
                if (found == null || found.isEmpty()) return;
                android.location.Address a = found.get(0);
                StringBuilder name = new StringBuilder();
                for (String part : new String[]{a.getAdminArea(), a.getLocality(), a.getSubLocality(), a.getThoroughfare()}) {
                    if (part != null && name.indexOf(part) < 0) name.append(name.length() == 0 ? "" : " ").append(part);
                }
                if (name.length() == 0) return;
                synchronized (this) {
                    placeName = name.toString();
                    placeAt = here;
                }
            } catch (Exception e) {
                Log.w(TAG, "place name", e);
            }
        }, "hud-voice-place");
        lookup.setDaemon(true);
        lookup.start();
        try {
            lookup.join(1_200L);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        synchronized (this) {
            return placeAt != null && VoiceContext.km(placeAt, here) < 2d ? placeName : "";
        }
    }

    private JSONObject callClaude(JSONArray messages) throws Exception {
        return callClaude(messages, SYSTEM + nowAndHere(), tools(), 25_000);
    }

    private JSONObject callClaude(JSONArray messages, String system, JSONArray tools, int timeoutMs) throws Exception {
        JSONObject body = new JSONObject()
                .put("model", AppPrefs.getClaudeModel(context))
                .put("max_tokens", 1000)
                .put("system", system)
                .put("tools", tools)
                .put("messages", messages);
        boolean thought = ClaudeThinking.has(messages.toString());   // the time in the system prompt has moved on since
        if (thought) {
            body.put("thinking", new JSONObject().put("type", "adaptive")
                    .put("block_binding", new JSONObject().put("prefix_mismatch_behavior", "drop_block")));
        }
        HttpURLConnection conn = (HttpURLConnection) new URL(API_URL).openConnection();
        try {
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(Math.min(8_000, timeoutMs));
            conn.setReadTimeout(timeoutMs);
            conn.setDoOutput(true);
            conn.setRequestProperty("content-type", "application/json");
            conn.setRequestProperty("anthropic-version", "2023-06-01");
            if (thought) conn.setRequestProperty("anthropic-beta", ClaudeThinking.BETA);
            conn.setRequestProperty("x-api-key", AppPrefs.getClaudeApiKey(context));
            String workspace = AppPrefs.getClaudeWorkspaceId(context);
            if (!workspace.isEmpty()) conn.setRequestProperty("anthropic-workspace-id", workspace);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int code = conn.getResponseCode();
            InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String raw = in == null ? "" : readAll(in);
            if (code == 401) throw new ApiError("API 키가 올바르지 않아요");
            if (code == 429) throw new ApiError("요청이 많아요. 잠시 후 다시");
            if (code == 529 || code >= 500) throw new ApiError("AI 서버 혼잡. 잠시 후 다시");
            if (code == 400 && raw.contains("workspace")) {
                throw new ApiError("워크스페이스 ID 필요: HUD 앱 AI 설정에 wrkspc_ 입력");
            }
            if (code == 404 && raw.contains("workspace")) throw new ApiError("워크스페이스 ID가 맞지 않아요");
            if (code >= 400) {
                String message = "요청 오류 " + code;
                try {
                    message += ": " + new JSONObject(raw).getJSONObject("error").optString("message");
                } catch (JSONException ignored) {
                }
                throw new ApiError(message);
            }
            return new JSONObject(raw);
        } finally {
            conn.disconnect();
        }
    }

    private static String readAll(InputStream in) throws java.io.IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[8192];
        int n;
        while ((n = in.read(chunk)) > 0) buffer.write(chunk, 0, n);
        in.close();
        return new String(buffer.toByteArray(), StandardCharsets.UTF_8);
    }

    // ── 상태·음성 출력 ─────────────────────────────────────────────────

    private void show(State s, String t, String b, long durationMs) {
        nmirrorCard = false;
        state = s;
        title = t == null ? "" : t;
        body = b == null ? "" : b;
        stateSince = SystemClock.elapsedRealtime();
        shownUntil = durationMs > 0 ? stateSince + durationMs : Long.MAX_VALUE;
    }

    private void finish(State s, String t, String b) {
        show(s, t, b, s == State.CONFIRM ? CONFIRM_MS : s == State.ERROR ? ERROR_MS : RESULT_MS);
        if (s != State.ERROR) speak(b);
    }

    /**
     * 내비 안내 음성과 같은 용도(USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)로 낸다. 안드로이드오토는
     * 이 소리를 안내 채널로 보내 라디오·음악 중에도 차량 스피커에서 (배경음을 줄이고) 들린다.
     */
    private static final AudioAttributes SPEECH = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build();
    private AudioFocusRequest focus;

    private void speak(final String text) {
        if (!AppPrefs.isVoiceTtsEnabled(context) || text == null || text.isEmpty()) return;
        main.post(() -> {
            if (tts == null) {
                tts = new TextToSpeech(context, status -> {
                    ttsReady = status == TextToSpeech.SUCCESS;
                    if (ttsReady) {
                        tts.setLanguage(Locale.KOREAN);
                        tts.setAudioAttributes(SPEECH);
                        tts.setOnUtteranceProgressListener(new android.speech.tts.UtteranceProgressListener() {
                            @Override public void onStart(String id) { }
                            @Override public void onDone(String id) { main.post(VoiceAssistant.this::releaseFocus); }
                            @Override public void onError(String id) { main.post(VoiceAssistant.this::releaseFocus); }
                        });
                        say(text);
                    }
                });
            } else if (ttsReady) {
                say(text);
            }
        });
    }

    private void say(String text) {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio != null && focus == null) {
            focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                    .setAudioAttributes(SPEECH).build();
            audio.requestAudioFocus(focus);
        }
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "hud-voice");
    }

    private void releaseFocus() {
        AudioManager audio = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
        if (audio != null && focus != null) audio.abandonAudioFocusRequest(focus);
        focus = null;
    }

    void shutdown() {
        session++;
        cancelRecognition();
        main.post(() -> {
            releaseFocus();
            if (tts != null) tts.shutdown();
            tts = null;
            ttsReady = false;
        });
        if (instance == this) instance = null;
    }

    // ── HUD 카드 ──────────────────────────────────────────────────────

    /** True while the assistant is on the HUD. */
    boolean isActive() {
        State s = state;
        if (s == State.IDLE) return false;
        if (SystemClock.elapsedRealtime() <= shownUntil) return true;
        if (s == State.LISTENING && !nmirrorCard) cancelRecognition();
        nmirrorCard = false;
        if (s == State.CONFIRM) {
            synchronized (this) {
                pending = null;
            }
        }
        state = State.IDLE;
        return false;
    }

    /**
     * Draws the assistant's box over the road ahead of the car (VoiceOverlay).
     * nMirror's own states have only its text; this app's (a proposal, an error) have a coloured title over it.
     */
    void draw(Canvas c, float centre, float left, float right, float bottom) {
        if (!isActive()) {
            overlay.closed();
            return;
        }
        State s = state;
        int phase = s == State.LISTENING ? VoiceOverlay.LISTENING
                : s == State.THINKING ? VoiceOverlay.WORKING : VoiceOverlay.ANSWERING;
        int accent;
        switch (s) {
            case LISTENING: accent = Color.rgb(90, 160, 255); break;
            case THINKING: accent = Color.rgb(190, 200, 210); break;
            case RESULT: accent = Color.rgb(60, 200, 120); break;
            case CONFIRM: accent = Color.rgb(255, 184, 48); break;
            default: accent = Color.rgb(255, 110, 100); break;
        }
        String head = title;
        if (s == State.CONFIRM) {
            head += "  " + Math.max(0L, (shownUntil - SystemClock.elapsedRealtime() + 999L) / 1000L) + "초";
        }
        overlay.draw(c, centre, left, right, bottom, captionDp, phase, nmirrorCard ? voiceLevel : 0.5f,
                nmirrorCard && voiceSpeech, head, accent, body, captionSp);
    }

    /** Greedy character wrap (Korean has few spaces); the last line gets an ellipsis. */
    static List<String> wrap(String text, float maxWidth, Paint p, int maxLines) {
        List<String> out = new ArrayList<>();
        if (text == null) return out;
        String rest = text.replace('\n', ' ').trim();
        while (!rest.isEmpty() && out.size() < maxLines) {
            int n = p.breakText(rest, true, maxWidth, null);
            if (n <= 0) break;
            if (n < rest.length()) {
                int space = rest.lastIndexOf(' ', n);
                if (space > n / 2) n = space;
            }
            String line = rest.substring(0, n).trim();
            rest = rest.substring(n).trim();
            if (out.size() == maxLines - 1 && !rest.isEmpty()) {
                int cut = p.breakText(line + "…", true, maxWidth, null);
                line = (cut < line.length() + 1 ? line.substring(0, Math.max(0, cut - 1)) : line) + "…";
            }
            out.add(line);
        }
        return out;
    }
}
