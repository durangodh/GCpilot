package ai.comma.remotehud;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;

public final class SpeechUploadCheck {
    private static void check(boolean ok, String what) {
        if (!ok) throw new AssertionError(what);
    }

    public static void main(String[] args) throws Exception {
        byte[] pcm = new byte[3200];
        pcm[100] = 0;
        pcm[101] = 0x40;   // 16384
        byte[] wav = SpeechUpload.wav(pcm);
        javax.sound.sampled.AudioFormat f = javax.sound.sampled.AudioSystem.getAudioFileFormat(
                new java.io.ByteArrayInputStream(wav)).getFormat();
        check(f.getSampleRate() == 16000f && f.getChannels() == 1 && f.getSampleSizeInBits() == 16, f.toString());
        check(SpeechUpload.peakDb(pcm) == -6 && SpeechUpload.peakDb(new byte[10]) == -100, "peak");
        String body = new String(SpeechUpload.body(wav, Arrays.asList("오산역", "a<b>\nc", "", null, "오산역")),
                StandardCharsets.UTF_8);
        check(body.contains("name=\"model\"\r\n\r\ngpt-transcribe\r\n"), "model");
        check(body.contains("name=\"languages[]\"\r\n\r\nko\r\n"), "language");
        check(body.contains("name=\"keywords[]\"\r\n\r\n오산역\r\n") && body.contains("\r\n\r\na b  c\r\n"), "keywords");
        check(body.endsWith("\r\n--" + SpeechUpload.BOUNDARY + "--\r\n") && !body.contains("name=\"language\""), "end");
        check(SpeechUpload.keywords(Collections.nCopies(100, "x")).size() > 10, "own keywords");
        if (args.length > 0) java.nio.file.Files.write(java.nio.file.Paths.get(args[0]),
                SpeechUpload.body(wav, Arrays.asList("오산역")));
        System.out.println("SpeechUploadCheck ok");
    }
}
