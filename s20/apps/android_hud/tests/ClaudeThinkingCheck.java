package ai.comma.remotehud;

public final class ClaudeThinkingCheck {
    private static void is(boolean want, String s) {
        if (ClaudeThinking.has(s) != want) throw new AssertionError(s);
    }

    public static void main(String[] args) {
        is(true, "{\"messages\":[{\"content\":[{\"type\":\"thinking\",\"thinking\":\"\",\"signature\":\"x\"}]}]}");
        is(true, "[{\"signature\":\"x\",\n\"type\": \"thinking\"}]");
        is(true, "[{\"type\":\"redacted_thinking\",\"data\":\"x\"}]");
        is(false, "{\"messages\":[{\"role\":\"user\",\"content\":\"thinking\"}]}");
        is(false, "[{\"content\":\"{\\\"type\\\":\\\"thinking\\\"}\"}]");
        StringBuilder big = new StringBuilder("[");
        for (int i = 0; i < 40_000; i++) big.append("{\"a\":1},");
        is(false, big.toString());
        System.out.println("ClaudeThinkingCheck ok");
    }
}
