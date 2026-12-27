package ai.comma.remotehud;

public final class SavedPlaceCheck {
    private static void is(int kind, String... places) {
        for (String p : places) if (SavedPlace.of(p) != kind) throw new AssertionError(p + " -> " + SavedPlace.of(p));
    }

    public static void main(String[] args) {
        is(SavedPlace.HOME, "집", "우리 집", "집으로", "집으로 가자", "집에", "집.", "home", "집으로 안내해줘");
        is(SavedPlace.WORK, "회사", "우리 회사", "회사로", "회사로 가자", "직장", "사무실");
        is(SavedPlace.NONE, null, "", "오산역", "집밥 백선생", "근처 고기집", "칼국수집", "회사원 식당", "우리은행", "집 근처 주유소");
        System.out.println("SavedPlaceCheck ok");
    }
}
