package ai.comma.remotehud;

import android.app.BroadcastOptions;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

/** The call / remote button to nMirror's AI assistant; this app's own assistant when it does not take it. */
final class NmirrorAssistantLink {
    static final String ACTION = "ai.comma.remotehud.NMIRROR_ASSISTANT";
    static final int TAKEN = 1;

    private NmirrorAssistantLink() {
    }

    /** otherwise runs on the main thread: hook not loaded, nMirror not running, or its assistant turned off. */
    static void press(Context context, Runnable otherwise) {
        Handler main = new Handler(Looper.getMainLooper());
        if (Build.VERSION.SDK_INT < 34) {
            main.post(otherwise);
            return;
        }
        try {
            Intent intent = new Intent(ACTION).setPackage(NmirrorGpsHook.PACKAGE)
                    .addFlags(Intent.FLAG_RECEIVER_FOREGROUND);
            context.sendOrderedBroadcast(intent, null,
                    BroadcastOptions.makeBasic().setShareIdentityEnabled(true).toBundle(),
                    new BroadcastReceiver() {
                        @Override
                        public void onReceive(Context c, Intent i) {
                            if (getResultCode() != TAKEN) otherwise.run();
                        }
                    }, main, 0, null, null);
        } catch (RuntimeException e) {
            Log.w("HudVoice", "nMirror assistant", e);
            main.post(otherwise);
        }
    }
}
