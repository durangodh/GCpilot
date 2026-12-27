package ai.comma.remotehud;

public final class VoiceContextCheck {
    private static void has(String text, String part) {
        if (!text.contains(part)) throw new AssertionError(part + " not in " + text);
    }

    public static void main(String[] args) {
        long t = 1798339200000L;   // 2026-12-27 02:40 UTC
        has(VoiceContext.text(t, "경기도 오산시", null), "2026년 12월 27일 일요일 11:40");
        has(VoiceContext.text(t, "경기도 오산시", null), "위치는 경기도 오산시이다");
        has(VoiceContext.text(t, "", new double[]{37.1498, 127.0772}), "북위 37.15, 동경 127.08");
        has(VoiceContext.text(t, null, null), "알 수 없다");
        double km = VoiceContext.km(new double[]{37.15, 127.07}, new double[]{37.20, 127.07});
        if (Math.abs(km - 5.56) > 0.1) throw new AssertionError(km);
        System.out.println("VoiceContextCheck ok");
    }
}
