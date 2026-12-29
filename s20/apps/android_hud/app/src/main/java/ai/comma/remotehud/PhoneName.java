package ai.comma.remotehud;

/** 화면에 표시하는 두 폰의 이름: 이 앱이 도는 폰은 기종과 상관없이 HUD, 운전용 폰은 S20. */
final class PhoneName {
    static boolean isS20(String model) {
        return model != null && model.startsWith("SM-G98");
    }

    static final String HUD = "HUD";

    private PhoneName() { }
}
