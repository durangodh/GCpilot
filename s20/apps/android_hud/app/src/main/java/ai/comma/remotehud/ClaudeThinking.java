package ai.comma.remotehud;

/** Claude's check of thinking blocks sent back after something before them changed (NmirrorAssistantHook, VoiceAssistant). */
final class ClaudeThinking {
    static final String BETA = "thinking-binding-controls-2026-08-01";

    private static final java.util.regex.Pattern BLOCK =
            java.util.regex.Pattern.compile("[{,]\\s*\"type\"\\s*:\\s*\"(redacted_)?thinking\"");

    private ClaudeThinking() {
    }

    /** Only then: a model that does not think by itself never gets the setting. Quoted text in a message has escaped quotes instead. */
    static boolean has(String request) {
        return BLOCK.matcher(request).find();
    }
}
