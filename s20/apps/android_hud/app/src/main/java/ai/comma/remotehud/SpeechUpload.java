package ai.comma.remotehud;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/** One utterance for OpenAI's /v1/audio/transcriptions (multipart form). Without Android classes. */
final class SpeechUpload {
    static final String BOUNDARY = "gcpilot-speech-7d1f0c";
    static final int RATE = 16000;
    private static final int MAX_KEYWORDS = 60;

    private static final String PROMPT = "운전자가 차 안에서 음성 비서에게 하는 짧은 한국어 말이다. 도로 소음이 섞여 있다. "
            + "목적지 안내, 크루즈 속도, 차간거리, 와이퍼, 차 상태, 음악, 전화, 날씨나 검색 질문을 한다.";
    private static final String[] KEYWORDS = {"안내해줘", "가자", "네이버지도", "티맵", "카카오내비", "근처 주유소",
            "휴게소", "크루즈", "설정속도", "차간거리", "한 칸", "와이퍼", "타이어 공기압", "차 상태", "다음 곡", "오픈파일럿"};

    private SpeechUpload() {
    }

    /** 16-bit mono PCM at 16 kHz with a WAV header. */
    static byte[] wav(byte[] pcm) {
        byte[] out = new byte[44 + pcm.length];
        ascii(out, 0, "RIFF");
        le(out, 4, 36 + pcm.length, 4);
        ascii(out, 8, "WAVEfmt ");
        le(out, 16, 16, 4);
        le(out, 20, 1, 2);
        le(out, 22, 1, 2);
        le(out, 24, RATE, 4);
        le(out, 28, RATE * 2, 4);
        le(out, 32, 2, 2);
        le(out, 34, 16, 2);
        ascii(out, 36, "data");
        le(out, 40, pcm.length, 4);
        System.arraycopy(pcm, 0, out, 44, pcm.length);
        return out;
    }

    /** words: the driver's own (nMirror "자주 쓰는 단어") and place names. The API refuses line breaks, < and >. */
    static Set<String> keywords(List<String> words) {
        Set<String> all = new LinkedHashSet<>();
        for (String word : words) add(all, word);
        for (String word : KEYWORDS) add(all, word);
        return all;
    }

    private static void add(Set<String> all, String word) {
        String clean = word == null ? "" : word.replaceAll("[<>\\r\\n]", " ").trim();
        if (!clean.isEmpty() && clean.length() <= 40 && all.size() < MAX_KEYWORDS) all.add(clean);
    }

    static byte[] body(byte[] wav, List<String> words) {
        ByteArrayOutputStream out = new ByteArrayOutputStream(wav.length + 4096);
        field(out, "model", "gpt-transcribe");
        field(out, "prompt", PROMPT);
        field(out, "languages[]", "ko");
        for (String word : keywords(words)) field(out, "keywords[]", word);
        text(out, "--" + BOUNDARY + "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\n"
                + "Content-Type: audio/wav\r\n\r\n");
        out.write(wav, 0, wav.length);
        text(out, "\r\n--" + BOUNDARY + "--\r\n");
        return out.toByteArray();
    }

    private static void field(ByteArrayOutputStream out, String name, String value) {
        text(out, "--" + BOUNDARY + "\r\nContent-Disposition: form-data; name=\"" + name + "\"\r\n\r\n" + value + "\r\n");
    }

    private static void text(ByteArrayOutputStream out, String s) {
        byte[] b = s.getBytes(StandardCharsets.UTF_8);
        out.write(b, 0, b.length);
    }

    private static void ascii(byte[] out, int at, String s) {
        for (int i = 0; i < s.length(); i++) out[at + i] = (byte) s.charAt(i);
    }

    private static void le(byte[] out, int at, int value, int bytes) {
        for (int i = 0; i < bytes; i++) out[at + i] = (byte) (value >> (8 * i));
    }

    /** Loudest sample in dB below full scale. */
    static int peakDb(byte[] pcm) {
        int peak = 0;
        for (int i = 0; i + 1 < pcm.length; i += 2) {
            peak = Math.max(peak, Math.abs((short) ((pcm[i] & 0xff) | pcm[i + 1] << 8)));
        }
        return peak == 0 ? -100 : (int) Math.round(20 * Math.log10(peak / 32768.0));
    }
}
