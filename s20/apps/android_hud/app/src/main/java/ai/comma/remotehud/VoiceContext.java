package ai.comma.remotehud;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

/** What the assistant cannot know by itself: the time and the place. Without Android classes. */
final class VoiceContext {
    private VoiceContext() {
    }

    /** place: a name such as "경기도 오산시", or empty; here: {lat, lon} or null. */
    static String text(long nowMs, String place, double[] here) {
        SimpleDateFormat format = new SimpleDateFormat("yyyy년 M월 d일 EEEE HH:mm", Locale.KOREAN);
        format.setTimeZone(TimeZone.getTimeZone("Asia/Seoul"));
        String text = " 지금은 " + format.format(new Date(nowMs)) + "(한국 시간)이다. ";
        if (place != null && !place.isEmpty()) {
            text += "차의 현재 위치는 " + place + "이다. ";
        } else if (here != null) {
            text += String.format(Locale.US, "차의 현재 위치는 북위 %.2f, 동경 %.2f 부근이다. ", here[0], here[1]);
        } else {
            text += "차의 현재 위치는 지금 알 수 없다. ";
        }
        return text + "'오늘'·'내일'·'여기'는 이 날짜와 위치로 이해하고, 네 기억 속 날짜를 쓰지 않는다. "
                + "날씨·뉴스·가격·경기·인물의 현재 직책처럼 바뀌는 것은 반드시 찾아보고 답하며, 찾지 못했거나 확실하지 "
                + "않으면 지어내지 말고 '확인하지 못했어요'라고 말한다. "
                + "음성 인식이 틀려 말이 안 되는 문장이면 추측해 답하지 말고 무엇을 원하는지 짧게 되묻는다.";
    }

    static double km(double[] a, double[] b) {
        double y = (a[0] - b[0]) * 111.2, x = (a[1] - b[1]) * 111.2 * Math.cos(Math.toRadians(a[0]));
        return Math.sqrt(x * x + y * y);
    }
}
