package ai.comma.remotehud;

import android.util.Log;

import java.lang.reflect.Field;
import java.lang.reflect.Modifier;

import de.robv.android.xposed.IXposedHookLoadPackage;
import de.robv.android.xposed.callbacks.XC_LoadPackage.LoadPackageParam;

/**
 * LSPosed hook in nMirror: its AI assistant's destination search goes to the navigation app in use.
 *
 * nMirror puts a text of shell functions before every command its assistant runs, held in a static String of
 * AssistantProvider (the class name is kept, the field name is not: found by its content). `navigate PLACE` there
 * opens geo: without an app. The added functions are in NmirrorNavigate. When nMirror changes that text's shape,
 * nothing is changed and the log says so.
 */
public final class NmirrorAssistantHook implements IXposedHookLoadPackage {
    private static final String TAG = "NmirrorAssistant";
    private static final String PROVIDER = NmirrorGpsHook.PACKAGE + ".voice.AssistantProvider";

    @Override
    public void handleLoadPackage(LoadPackageParam lpparam) {
        if (!NmirrorGpsHook.PACKAGE.equals(lpparam.packageName)) return;
        try {
            for (Field field : Class.forName(PROVIDER, true, lpparam.classLoader).getDeclaredFields()) {
                if (field.getType() != String.class || !Modifier.isStatic(field.getModifiers())) continue;
                field.setAccessible(true);
                String patched = NmirrorNavigate.patched((String) field.get(null));
                if (patched == null) continue;
                field.set(null, patched);
                Log.i(TAG, "navigate follows the navigation app in use: "
                        + patched.equals(field.get(null)));
                return;
            }
            Log.w(TAG, "assistant functions not found in this nMirror");
        } catch (Throwable t) {
            Log.w(TAG, "assistant hook", t);
        }
    }
}
