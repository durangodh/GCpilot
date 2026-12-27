package ai.comma.remotehud;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;
import android.os.Process;

/**
 * nMirror's AI assistant on this HUD (NmirrorAssistantHook):
 *  - query .../speed --where 100: a command from its shell (Android's shell uid only), run by VoiceAssistant with the
 *    same checks and button confirmation as this app's own assistant;
 *  - call "card" / "level": what it hears and answers, from nMirror's process only. A Bundle back means the HUD
 *    shows it; null means it does not (panel off), and nMirror shows it on the car screen as usual.
 */
public final class HudAssistantProvider extends ContentProvider {
    static final String AUTHORITY = "ai.comma.remotehud.assistant";
    static final String CARD = "card";
    static final String LEVEL = "level";
    /** The recording of what the driver said, for a better transcript (CloudSpeech). */
    static final String SPEECH = "speech";
    /** The time and place, for nMirror's system prompt. */
    static final String CONTEXT = "context";
    private static final Object COMMAND_LOCK = new Object();

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        int uid = Binder.getCallingUid();
        if (uid != Process.SHELL_UID && uid != Process.myUid()) throw new SecurityException("Not available to uid " + uid);
        VoiceAssistant assistant = VoiceAssistant.get();
        String line;
        if (assistant == null) {
            line = "{\"ok\":false,\"error\":\"HUD 서비스가 꺼져 있음\"}";
        } else {
            synchronized (COMMAND_LOCK) {
                line = assistant.runCommand(HudCommand.parse(uri.getLastPathSegment(), selection));
            }
        }
        MatrixCursor cursor = new MatrixCursor(new String[]{"line"}, 1);
        cursor.addRow(new Object[]{line});
        return cursor;
    }

    @Override
    public Bundle call(String method, String arg, Bundle extras) {
        if (!NmirrorGpsHook.PACKAGE.equals(getCallingPackage())) throw new SecurityException("nMirror only");
        VoiceAssistant assistant = VoiceAssistant.get();
        if (CONTEXT.equals(method) && assistant != null) {
            Bundle now = new Bundle();
            now.putString("text", assistant.nowAndHere());
            return now;
        }
        if (SPEECH.equals(method) && extras != null && assistant != null) {
            byte[] pcm = extras.getByteArray("pcm");
            String text = pcm == null ? null : assistant.transcribe(pcm, extras.getString("local", ""),
                    extras.getString("words", ""));
            if (text == null) return null;
            Bundle heard = new Bundle();
            heard.putString("text", text);
            return heard;
        }
        if (extras == null || assistant == null || !HudService.panelShowing()) return null;
        if (CARD.equals(method)) {
            assistant.onNmirrorStyle(extras.getInt("sp"), extras.getFloat("dp"));
            assistant.onNmirrorCard(extras.getInt("state"), extras.getString("text", ""));
        } else if (LEVEL.equals(method)) {
            assistant.onNmirrorLevel(extras.getFloat("level"), extras.getBoolean("speech"));
        } else {
            return null;
        }
        return new Bundle();   // on the HUD: nMirror leaves it off the car screen
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException();
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException();
    }
}
