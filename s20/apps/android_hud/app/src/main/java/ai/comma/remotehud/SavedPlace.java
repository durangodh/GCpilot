package ai.comma.remotehud;

/** "집" and "회사": addresses kept in this app's settings, not searched for by name. No Android classes (tests/). */
final class SavedPlace {
    static final int NONE = 0, HOME = 1, WORK = 2;

    private SavedPlace() {
    }

    static int of(String place) {
        String p = place == null ? "" : place.replaceAll("[\\s.,!?]+", "");
        p = p.replaceFirst("^(우리|내|저희)", "");
        p = p.replaceFirst("(으로|로|에)?(가자|가줘|갈래|안내|안내해줘|안내해)?$", "");
        switch (p) {
            case "집":
            case "자택":
            case "home":
            case "Home":
                return HOME;
            case "회사":
            case "직장":
            case "사무실":
            case "work":
            case "office":
                return WORK;
            default:
                return NONE;
        }
    }

    static String label(int kind) {
        return kind == HOME ? "집" : "회사";
    }
}
