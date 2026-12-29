package ai.comma.remotehud;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.MediaController;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.VideoView;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/** 녹화한 허드 화면의 목록. 줄을 누르면 이 화면에서 바로 재생한다. */
public final class RecordingsActivity extends Activity {
    private static final int BLUE = Color.rgb(40, 92, 132), GREEN = Color.rgb(28, 132, 92), RED = Color.rgb(150, 60, 50),
            GREY = Color.rgb(190, 200, 210);
    private VideoView video;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        showList();
    }

    @Override
    public void onBackPressed() {
        if (video == null) super.onBackPressed();
        else showList();
    }

    @Override
    protected void onPause() {
        if (video != null) video.pause();
        super.onPause();
    }

    private void showList() {
        if (video != null) video.stopPlayback();
        video = null;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        List<HudRecorder.Item> items;
        try {
            items = HudRecorder.list(this);
        } catch (RuntimeException e) {
            HudDiagnostics.log("hud-record list " + e);
            items = new java.util.ArrayList<>();
        }
        setContentView(listOf(items));
    }

    View listOf(List<HudRecorder.Item> items) {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.rgb(7, 11, 16));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(22), dp(20), dp(28));
        scroll.addView(root);
        root.addView(text("허드 녹화 목록", 25f, Color.WHITE, Typeface.BOLD));
        long all = 0L;
        for (HudRecorder.Item one : items) all += one.bytes;
        TextView told = text(items.isEmpty() ? "저장된 영상이 없습니다." : items.size() + "개 · " + size(all) + " / "
                + size(HudRecorder.TOTAL_BYTES) + "\n가득 차면 오래된 것부터 지웁니다. '보관'한 영상은 지우지 않습니다."
                + "\n지도와 목적지가 찍혀 있으니 공유하기 전에 확인하세요.", 14f, GREY, Typeface.NORMAL);
        told.setLineSpacing(0f, 1.18f);
        told.setPadding(0, dp(6), 0, dp(14));
        root.addView(told);
        for (HudRecorder.Item one : items) root.addView(row(one), below());
        return scroll;
    }

    private View row(HudRecorder.Item item) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(15), dp(13), dp(15), dp(13));
        card.setBackgroundColor(Color.rgb(18, 25, 33));
        String when = new SimpleDateFormat("M월 d일 (E) HH:mm", Locale.KOREAN).format(new Date(item.millis));
        TextView title = text("▶  " + when, 18f, Color.WHITE, Typeface.BOLD);
        card.addView(title);
        card.addView(text(String.format(Locale.US, "%d분 %d초 · ", item.seconds / 60, item.seconds % 60) + size(item.bytes)
                + (item.kept() ? " · 보관함" : ""), 14f, item.kept() ? Color.rgb(120, 210, 150) : GREY, Typeface.NORMAL));
        card.setOnClickListener(v -> play(item));
        LinearLayout buttons = new LinearLayout(this);
        buttons.setPadding(0, dp(9), 0, 0);
        buttons.addView(button("재생", GREEN, v -> play(item)), share(0));
        buttons.addView(button("공유", BLUE, v -> send(item)), share(6));
        buttons.addView(button(item.kept() ? "보관 풀기" : "보관", BLUE, v -> change(() -> HudRecorder.keep(this, item, !item.kept()))), share(6));
        buttons.addView(button("삭제", RED, v -> new AlertDialog.Builder(this).setTitle("영상 삭제").setMessage(when + " 영상을 지울까요?")
                .setPositiveButton("삭제", (dialog, which) -> change(() -> HudRecorder.delete(this, item)))
                .setNegativeButton("취소", null).show()), share(6));
        card.addView(buttons);
        return card;
    }

    private void change(Runnable what) {
        try {
            what.run();
        } catch (RuntimeException e) {
            HudDiagnostics.log("hud-record change " + e);
            tell("바꾸지 못했습니다. 갤러리에서 해 주세요.");
        }
        showList();
    }

    private void play(HudRecorder.Item item) {
        FrameLayout whole = new FrameLayout(this);
        whole.setBackgroundColor(Color.BLACK);
        video = new VideoView(this);
        whole.addView(video, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER));
        MediaController controls = new MediaController(this);
        controls.setAnchorView(video);
        video.setMediaController(controls);
        video.setOnErrorListener((player, what, extra) -> {
            tell("재생하지 못했습니다.");
            showList();
            return true;
        });
        FrameLayout.LayoutParams corner = new FrameLayout.LayoutParams(dp(110), dp(48), Gravity.TOP | Gravity.START);
        corner.setMargins(dp(12), dp(12), 0, 0);
        whole.addView(button("← 목록", BLUE, v -> showList()), corner);
        setContentView(whole);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        video.setVideoURI(item.uri);
        video.start();
    }

    private void send(HudRecorder.Item item) {
        Intent send = new Intent(Intent.ACTION_SEND).setType("video/mp4").putExtra(Intent.EXTRA_STREAM, item.uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        send.setClipData(android.content.ClipData.newRawUri("", item.uri));
        startActivity(Intent.createChooser(send, "영상 공유"));
    }

    private void tell(String what) {
        android.widget.Toast.makeText(this, what, android.widget.Toast.LENGTH_LONG).show();
    }

    static String size(long bytes) {
        return bytes >= 1_000_000_000L ? String.format(Locale.US, "%.1fGB", bytes / 1e9) : Math.max(1L, Math.round(bytes / 1e6)) + "MB";
    }

    private LinearLayout.LayoutParams below() {
        LinearLayout.LayoutParams out = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        out.setMargins(0, 0, 0, dp(10));
        return out;
    }

    private LinearLayout.LayoutParams share(int before) {
        LinearLayout.LayoutParams out = new LinearLayout.LayoutParams(0, dp(46), 1f);
        out.setMargins(dp(before), 0, 0, 0);
        return out;
    }

    private TextView text(String content, float size, int color, int style) {
        TextView view = new TextView(this);
        view.setText(content);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setTypeface(Typeface.create("sans", style));
        return view;
    }

    private Button button(String label, int color, View.OnClickListener does) {
        Button view = new Button(this);
        view.setText(label);
        view.setTextColor(Color.WHITE);
        view.setTextSize(14f);
        view.setAllCaps(false);
        view.setPadding(0, 0, 0, 0);
        view.setBackgroundColor(color);
        view.setOnClickListener(does);
        return view;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
