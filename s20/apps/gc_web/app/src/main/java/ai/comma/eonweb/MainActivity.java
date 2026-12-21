package ai.comma.eonweb;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.text.InputType;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.HttpAuthHandler;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebViewDatabase;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.Locale;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * GC 웹 (s20/web/gcweb.py) in a WebView: finds the S20 by the broadcast its navigation server sends every second on
 * UDP 7705 ({"ip": ...}, s20/navi/navid.py), signs in as "gc" with the password the S20 screen shows (remembered
 * encrypted with an Android keystore key, sent only to the S20's address on port 7000 when it asks as "GC Web"),
 * and saves logs / videos / backups to Downloads.
 *
 * Voice: the page's 음성 button (shown when window.GcApp is there) has the phone's own speech recognizer listen in
 * Korean (on the phone when it can) and hands the page up to 5 candidates; GC 웹 turns them into a command
 * (s20/web/voice.py) and the app reads its answer out. Only on the S20's page.
 */
public final class MainActivity extends Activity {
    private static final int PORT = 7000;
    private static final int DISCOVERY_PORT = 7705;
    private static final String USER = "gc";
    private static final String REALM = "GC Web";
    private static final String PREF_IP = "ip";
    private static final String PREF_PASSWORD = "password";
    private static final String KEY_ALIAS = "gc_web_password";
    private static final int PICK_FILE = 1;
    private static final int ASK_MIC = 2;
    private static final int BG = Color.rgb(0x10, 0x16, 0x1e), BAR = Color.rgb(0x14, 0x1d, 0x26);

    private WebView web;
    private TextView where;
    private FrameLayout fullscreen;
    private WebChromeClient.CustomViewCallback fullscreenDone;
    private ValueCallback<Uri[]> picked;
    private SharedPreferences prefs;
    private String ip;
    private String password;
    private boolean authAttempted;
    private boolean loadFailed;
    private volatile boolean listening;
    private volatile int listenGen;  // the listening thread's number: a newer one ends the older
    private volatile long searchUntil;
    private long lastAutoLoad;
    private SpeechRecognizer recognizer;
    private boolean onDeviceFailed;  // the phone's own recognizer has no Korean: the default one instead
    private TextToSpeech tts;
    private boolean ttsReady;

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("gc_web", MODE_PRIVATE);
        ip = prefs.getString(PREF_IP, null);
        password = readPassword();

        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(BG);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        LinearLayout bar = new LinearLayout(this);
        bar.setBackgroundColor(BAR);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(10), 0, dp(4), 0);
        where = new TextView(this);
        where.setTextColor(Color.rgb(0xbe, 0xc9, 0xd3));
        where.setTextSize(13);
        where.setSingleLine(true);
        bar.addView(where, new LinearLayout.LayoutParams(0, -2, 1));
        bar.addView(barButton("찾기", v -> search()));
        bar.addView(barButton("주소", v -> editAddress()));
        bar.addView(barButton("새로고침", v -> load()));
        root.addView(bar, new LinearLayout.LayoutParams(-1, dp(48)));

        web = new WebView(this);
        web.setBackgroundColor(BG);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setMediaPlaybackRequiresUserGesture(true);
        web.setWebChromeClient(new Chrome());
        web.setWebViewClient(new Client());
        web.setDownloadListener(this::download);
        web.addJavascriptInterface(new Voice(), "GcApp");
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        frame.addView(root, new FrameLayout.LayoutParams(-1, -1));
        fullscreen = new FrameLayout(this);
        fullscreen.setBackgroundColor(Color.BLACK);
        fullscreen.setVisibility(View.GONE);
        frame.addView(fullscreen, new FrameLayout.LayoutParams(-1, -1));
        setContentView(frame);

        if (ip != null) load();
        else search();
    }

    @Override
    protected void onResume() {
        super.onResume();
        startDiscovery();
    }

    @Override
    protected void onPause() {
        stopDiscovery();
        stopListening();
        if (tts != null) tts.stop();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        stopDiscovery();
        stopListening();
        if (tts != null) tts.shutdown();
        web.destroy();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (fullscreenDone != null) fullscreenDone.onCustomViewHidden();
        else if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    private Button barButton(String label, View.OnClickListener click) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(click);
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private String baseUrl() {
        return "http://" + ip + ":" + PORT + "/";
    }

    private boolean isS20Url(Uri uri) {
        return ip != null && "http".equals(uri.getScheme()) && ip.equals(uri.getHost())
            && uri.getPort() == PORT && uri.getUserInfo() == null;
    }

    private void load() {
        if (ip == null) {
            search();
            return;
        }
        loadFailed = false;
        authAttempted = false;
        where.setText("S20 " + ip);
        web.loadUrl(baseUrl());
    }

    /** switch to an address (found or typed) */
    private void use(String address) {
        if (!address.equals(ip)) {
            ip = address;
            prefs.edit().putString(PREF_IP, ip).apply();
        }
        load();
    }

    // ---------- finding the S20 ----------

    /** look for the S20's broadcast for 8 s and open the first one heard */
    private void search() {
        searchUntil = System.currentTimeMillis() + 8000;
        where.setText("S20 을 찾는 중… (같은 와이파이·핫스팟)");
        if (ip == null) {
            web.loadDataWithBaseURL(null, "<body style='background:#10161e;color:#eff3f7;font:16px sans-serif;padding:20px'>"
                + "<h2>S20 을 찾는 중…</h2><p>이 폰을 S20 과 같은 와이파이(또는 S20 의 핫스팟)에 연결하고, S20 에서 GC 파일럿이 "
                + "켜져 있어야 합니다.</p><p>못 찾으면 위의 '주소'에 S20 화면의 설정 → 네트워크 → GC 웹 주소를 넣으세요.</p></body>",
                "text/html", "UTF-8", null);
        }
        where.postDelayed(() -> {
            if (System.currentTimeMillis() >= searchUntil && searchUntil != 0) {
                searchUntil = 0;
                where.setText(ip == null ? "S20 을 못 찾았습니다 — '주소'로 넣으세요" : "S20 " + ip + " (새로 찾지 못함)");
            }
        }, 8200);
        startDiscovery();
    }

    private synchronized void startDiscovery() {
        if (listening) return;
        listening = true;
        int gen = ++listenGen;
        Thread t = new Thread(() -> listen(gen), "gc-web-discovery");
        t.setDaemon(true);
        t.start();
    }

    private synchronized void stopDiscovery() {
        listening = false;
        listenGen++;
    }

    private void listen(int gen) {
        WifiManager wifi = getApplicationContext().getSystemService(WifiManager.class);
        WifiManager.MulticastLock multicast = wifi == null ? null : wifi.createMulticastLock("gc-web");  // broadcasts too
        if (multicast != null) multicast.setReferenceCounted(false);
        DatagramSocket sock = null;
        try {
            if (multicast != null) multicast.acquire();
            sock = new DatagramSocket(null);
            sock.setReuseAddress(true);  // the navigation modules on this phone may listen too
            sock.setBroadcast(true);
            sock.bind(new InetSocketAddress(DISCOVERY_PORT));
            sock.setSoTimeout(1000);
            byte[] buf = new byte[1024];
            while (gen == listenGen) {
                DatagramPacket packet = new DatagramPacket(buf, buf.length);
                try {
                    sock.receive(packet);
                } catch (SocketTimeoutException e) {
                    continue;
                }
                String found;
                try {
                    found = new JSONObject(new String(packet.getData(), 0, packet.getLength(), StandardCharsets.UTF_8))
                        .optString("ip", "");
                } catch (Exception e) {
                    continue;
                }
                if (!privateIpv4(found)) continue;
                runOnUiThread(() -> heard(found));
            }
        } catch (IOException e) {
            runOnUiThread(() -> { if (searchUntil != 0) where.setText("찾기를 못 함 (" + e.getMessage() + ")"); });
        } finally {
            if (sock != null) sock.close();
            if (multicast != null && multicast.isHeld()) multicast.release();
            synchronized (this) {
                if (gen == listenGen) listening = false;
            }
        }
    }

    /** the S20 said where it is: open it if we were looking, had none, or the page did not load (at most every 5 s) */
    private void heard(String found) {
        long now = System.currentTimeMillis();
        boolean searching = searchUntil != 0 && now < searchUntil;
        if (ip == null || searching || (loadFailed && now - lastAutoLoad > 5000)) {
            searchUntil = 0;
            lastAutoLoad = now;
            if (!found.equals(ip)) Toast.makeText(this, "S20 " + found + " 을 찾았습니다", Toast.LENGTH_SHORT).show();
            use(found);
        }
    }

    // ---------- the page ----------

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return !isS20Url(request.getUrl());
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (url != null && isS20Url(Uri.parse(url))) authAttempted = false;
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (!request.isForMainFrame()) return;
            loadFailed = true;
            where.setText("S20 " + ip + " 연결 안 됨 — 찾는 중");
            searchUntil = System.currentTimeMillis() + 8000;
            startDiscovery();
        }

        @Override
        public void onReceivedHttpAuthRequest(WebView view, HttpAuthHandler handler, String host, String realm) {
            if (!REALM.equals(realm) || ip == null || !(ip.equals(host) || (ip + ":" + PORT).equals(host))) {
                handler.cancel();
                return;
            }
            if (!authAttempted && password != null) {
                authAttempted = true;
                handler.proceed(USER, password);
                return;
            }
            if (authAttempted) forgetPassword();
            askPassword(handler);
        }
    }

    private void askPassword(HttpAuthHandler handler) {
        String loginIp = ip;
        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        input.setHint("비밀번호");
        CheckBox remember = new CheckBox(this);
        remember.setText("비밀번호 기억하기");
        remember.setChecked(true);
        LinearLayout fields = new LinearLayout(this);
        fields.setOrientation(LinearLayout.VERTICAL);
        fields.setPadding(dp(20), 0, dp(20), 0);
        fields.addView(input);
        fields.addView(remember);
        new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("GC 웹 로그인")
            .setMessage("S20 " + ip + " · 아이디 gc\n비밀번호는 S20 화면의 설정 → 네트워크 → GC 웹 → '비밀번호'")
            .setView(fields)
            .setPositiveButton("로그인", (dialog, which) -> {
                if (!loginIp.equals(ip)) {
                    handler.cancel();
                    return;
                }
                password = input.getText().toString().trim();
                if (remember.isChecked()) rememberPassword(password);
                authAttempted = true;
                handler.proceed(USER, password);
            })
            .setNegativeButton("취소", (dialog, which) -> handler.cancel())
            .setOnCancelListener(dialog -> handler.cancel())
            .show();
    }

    private final class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (picked != null) picked.onReceiveValue(null);
            picked = callback;
            try {
                startActivityForResult(params.createIntent(), PICK_FILE);
                return true;
            } catch (RuntimeException e) {
                picked = null;
                return false;
            }
        }

        @Override
        public void onShowCustomView(View view, CustomViewCallback done) {  // a video's full screen
            if (fullscreenDone != null) {
                done.onCustomViewHidden();
                return;
            }
            fullscreenDone = done;
            fullscreen.addView(view, new FrameLayout.LayoutParams(-1, -1));
            fullscreen.setVisibility(View.VISIBLE);
        }

        @Override
        public void onHideCustomView() {
            fullscreen.removeAllViews();
            fullscreen.setVisibility(View.GONE);
            fullscreenDone = null;
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == PICK_FILE && picked != null) {
            picked.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            picked = null;
            return;
        }
        super.onActivityResult(request, result, data);
    }

    private void download(String url, String agent, String disposition, String mime, long length) {
        Uri uri = Uri.parse(url);
        if (!isS20Url(uri)) return;
        String name = URLUtil.guessFileName(url, disposition, mime);
        try {
            DownloadManager.Request request = new DownloadManager.Request(uri)
                .setTitle(name)
                .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name)
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            if (password != null) {
                String auth = Base64.encodeToString((USER + ":" + password).getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
                request.addRequestHeader("Authorization", "Basic " + auth);
            }
            getSystemService(DownloadManager.class).enqueue(request);
            Toast.makeText(this, "다운로드 폴더에 받는 중: " + name, Toast.LENGTH_SHORT).show();
        } catch (RuntimeException error) {
            Toast.makeText(this, "받기를 시작하지 못했습니다.", Toast.LENGTH_SHORT).show();
        }
    }

    // ---------- voice ----------

    /** what the page may ask of the app (window.GcApp): listen, stop listening, read an answer out */
    private final class Voice {
        @JavascriptInterface
        public void listen() {
            runOnUiThread(MainActivity.this::startListening);
        }

        @JavascriptInterface
        public void stop() {
            runOnUiThread(() -> {
                stopListening();
                voiceState("idle", "");
            });
        }

        @JavascriptInterface
        public void say(String text) {
            runOnUiThread(() -> speak(text));
        }
    }

    private boolean onS20Page() {
        String url = web.getUrl();
        return url != null && isS20Url(Uri.parse(url));
    }

    private void startListening() {
        if (!onS20Page()) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            return;
        }
        boolean onDevice = Build.VERSION.SDK_INT >= 31 && !onDeviceFailed && SpeechRecognizer.isOnDeviceRecognitionAvailable(this);
        if (!onDevice && !SpeechRecognizer.isRecognitionAvailable(this)) {
            voiceState("idle", "이 폰에 음성 인식기가 없습니다.");
            return;
        }
        stopListening();
        if (tts != null) tts.stop();
        recognizer = onDevice ? SpeechRecognizer.createOnDeviceSpeechRecognizer(this) : SpeechRecognizer.createSpeechRecognizer(this);
        recognizer.setRecognitionListener(new Heard(onDevice));
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ko-KR")
            .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5)
            .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
            .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, getPackageName());
        recognizer.startListening(intent);
        voiceState("listening", "말씀하세요…");
    }

    private void stopListening() {
        if (recognizer == null) return;
        recognizer.destroy();
        recognizer = null;
    }

    private final class Heard implements RecognitionListener {
        private final boolean onDevice;

        Heard(boolean onDevice) {
            this.onDevice = onDevice;
        }

        @Override public void onReadyForSpeech(Bundle params) { }
        @Override public void onBeginningOfSpeech() { }
        @Override public void onRmsChanged(float rms) { }
        @Override public void onBufferReceived(byte[] buffer) { }
        @Override public void onEndOfSpeech() { }
        @Override public void onPartialResults(Bundle partial) { }
        @Override public void onEvent(int type, Bundle params) { }

        @Override
        public void onError(int error) {
            stopListening();
            if (onDevice && error != SpeechRecognizer.ERROR_NO_MATCH && error != SpeechRecognizer.ERROR_SPEECH_TIMEOUT
                && error != SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                onDeviceFailed = true;  // the phone's own recognizer cannot (no Korean, ...): the default one from now on
                startListening();
                return;
            }
            String why;
            switch (error) {
                case SpeechRecognizer.ERROR_NO_MATCH:
                case SpeechRecognizer.ERROR_SPEECH_TIMEOUT:
                    why = "못 알아들었어요. 다시 눌러 말해 주세요.";
                    break;
                case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS:
                    why = "마이크 권한이 필요해요.";
                    break;
                case SpeechRecognizer.ERROR_NETWORK:
                case SpeechRecognizer.ERROR_NETWORK_TIMEOUT:
                    why = "음성 인식이 인터넷에 연결하지 못했어요.";
                    break;
                case SpeechRecognizer.ERROR_RECOGNIZER_BUSY:
                    why = "음성 인식기가 다른 일을 하고 있어요. 잠시 뒤 다시 눌러 주세요.";
                    break;
                default:
                    why = "음성 인식 오류 (" + error + ")";
            }
            voiceState("idle", why);
        }

        @Override
        public void onResults(Bundle results) {
            stopListening();
            ArrayList<String> heard = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
            JSONArray texts = new JSONArray();
            if (heard != null) {
                for (String t : heard) {
                    if (t != null && texts.length() < 5) texts.put(t);
                }
            }
            try {
                toPage(new JSONObject().put("type", "heard").put("texts", texts));
            } catch (JSONException ignored) {
            }
        }
    }

    private void voiceState(String state, String message) {
        try {
            toPage(new JSONObject().put("type", "state").put("state", state).put("message", message));
        } catch (JSONException ignored) {
        }
    }

    private void toPage(JSONObject message) {
        if (onS20Page()) web.evaluateJavascript("window.gcVoice && window.gcVoice(" + message + ")", null);
    }

    private void speak(String text) {
        if (text == null || text.isEmpty() || !onS20Page()) return;
        String said = text.length() > 300 ? text.substring(0, 300) : text;
        if (tts == null) {
            tts = new TextToSpeech(this, status -> {
                if (status != TextToSpeech.SUCCESS) return;
                int r = tts.setLanguage(Locale.KOREAN);
                ttsReady = r != TextToSpeech.LANG_MISSING_DATA && r != TextToSpeech.LANG_NOT_SUPPORTED;
                if (ttsReady) tts.speak(said, TextToSpeech.QUEUE_FLUSH, null, "gc-voice");
            });
            return;
        }
        if (ttsReady) tts.speak(said, TextToSpeech.QUEUE_FLUSH, null, "gc-voice");
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        if (request != ASK_MIC) {
            super.onRequestPermissionsResult(request, permissions, results);
            return;
        }
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) startListening();
        else voiceState("idle", "마이크 권한이 없어 음성 명령을 쓸 수 없어요.");
    }

    // ---------- address and password ----------

    private void editAddress() {
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setText(ip == null ? "" : ip);
        input.setHint("192.168.0.10");
        input.setInputType(InputType.TYPE_CLASS_PHONE);
        input.setSelectAllOnFocus(true);
        AlertDialog dialog = new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("S20 주소")
            .setMessage("S20 화면의 설정 → 네트워크 → GC 웹 에 나온 주소(IP)를 넣으세요. 포트는 7000 입니다.")
            .setView(input)
            .setPositiveButton("연결", null)
            .setNegativeButton("취소", null)
            .setNeutralButton("비밀번호 지우기", (ignored, which) -> {
                forgetPassword();
                WebViewDatabase.getInstance(this).clearHttpAuthUsernamePassword();
                Toast.makeText(this, "저장된 비밀번호를 지웠습니다.", Toast.LENGTH_SHORT).show();
            })
            .create();
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
            String address = input.getText().toString().trim();
            if (address.startsWith("http://")) address = address.substring(7);
            int colon = address.indexOf(':');
            if (colon >= 0) address = address.substring(0, colon);
            if (address.endsWith("/")) address = address.substring(0, address.length() - 1);
            if (!privateIpv4(address)) {
                input.setError("내부망 IPv4 주소를 넣으세요 (예: 192.168.43.1)");
                return;
            }
            dialog.dismiss();
            searchUntil = 0;
            use(address);
        }));
        dialog.show();
    }

    static boolean privateIpv4(String value) {
        String[] parts = value.split("\\.", -1);
        if (parts.length != 4) return false;
        int[] o = new int[4];
        for (int i = 0; i < 4; i++) {
            if (!parts[i].matches("0|[1-9][0-9]{0,2}")) return false;
            o[i] = Integer.parseInt(parts[i]);
            if (o[i] > 255) return false;
        }
        return o[0] == 10 || (o[0] == 172 && o[1] >= 16 && o[1] <= 31) || (o[0] == 192 && o[1] == 168)
            || (o[0] == 127 && o[1] == 0 && o[2] == 0 && o[3] == 1);
    }

    private static SecretKey passwordKey(boolean create) throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(KEY_ALIAS, null);
        if (key != null || !create) return key;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .build());
        return generator.generateKey();
    }

    private String readPassword() {
        String saved = prefs.getString(PREF_PASSWORD, null);
        if (saved == null) return null;
        try {
            String[] parts = saved.split(":", 2);
            SecretKey key = passwordKey(false);
            if (key == null) throw new GeneralSecurityException("no key");
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
            cipher.updateAAD(REALM.getBytes(StandardCharsets.UTF_8));
            return new String(cipher.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), StandardCharsets.UTF_8);
        } catch (GeneralSecurityException | IOException | IllegalArgumentException | IndexOutOfBoundsException error) {
            prefs.edit().remove(PREF_PASSWORD).apply();
            return null;
        }
    }

    private void rememberPassword(String value) {
        try {
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, passwordKey(true));
            cipher.updateAAD(REALM.getBytes(StandardCharsets.UTF_8));
            String iv = Base64.encodeToString(cipher.getIV(), Base64.NO_WRAP);
            String sealed = Base64.encodeToString(cipher.doFinal(value.getBytes(StandardCharsets.UTF_8)), Base64.NO_WRAP);
            prefs.edit().putString(PREF_PASSWORD, iv + ":" + sealed).apply();
        } catch (GeneralSecurityException | IOException error) {
            Toast.makeText(this, "비밀번호를 기억하지 못했습니다.", Toast.LENGTH_SHORT).show();
        }
    }

    private void forgetPassword() {
        prefs.edit().remove(PREF_PASSWORD).apply();
        password = null;
        authAttempted = false;
    }
}
