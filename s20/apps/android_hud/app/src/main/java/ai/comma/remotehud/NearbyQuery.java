package ai.comma.remotehud;

/**
 * A spoken place read as "the nearest one": "근처 주유소", "제일 가까운 이마트", or a plain kind of place ("주유소").
 * "오산역 근처 주유소" is about Osan station, not the car, and stays an ordinary search. No Android classes (tests/).
 */
final class NearbyQuery {
    /** Kinds of places and Kakao's category_group_code, which keeps car parks, ATMs and the like out of the results. */
    private static final String[][] KINDS = {
            {"주유소", "OL7"}, {"편의점", "CS2"}, {"주차장", "PK6"}, {"카페", "CE7"}, {"커피숍", "CE7"},
            {"음식점", "FD6"}, {"식당", "FD6"}, {"맛집", "FD6"}, {"병원", "HP8"}, {"약국", "PM9"}, {"은행", "BK9"},
            {"대형마트", "MT1"}, {"지하철역", "SW8"}, {"충전소", ""}, {"휴게소", ""}, {"화장실", ""}, {"세차장", ""}, {"정비소", ""},
    };
    private static final String[] NEAR = {"근처", "주변", "부근", "인근", "가까운", "가까이"};
    private static final String[] BEFORE = {"여기", "여기서", "이", "내", "현재", "위치", "현위치", "제일", "가장", "젤"};
    private static final String[] AFTER = {"에", "에서", "에있는", "의", "있는", "가장", "제일", "가까운"};
    /** Parts of a place, nearer than the place itself. */
    private static final String[] PARTS = {"주차장", "ATM", "충전소", "입구", "출구", "정문", "후문", "정류장"};

    /** What to search for, without the words that ask for the nearest. */
    final String words;
    /** Kakao category_group_code, or "" for any. */
    final String category;
    final boolean nearest;

    private NearbyQuery(String words, String category, boolean nearest) {
        this.words = words;
        this.category = category;
        this.nearest = nearest;
    }

    static NearbyQuery of(String place) {
        String all = place == null ? "" : place.trim().replaceAll("\\s+", " ");
        String[] w = all.split(" ");
        int i = 0;
        while (i < w.length && in(BEFORE, w[i])) i++;
        boolean near = false;
        if (i < w.length) {
            for (String n : NEAR) {
                if (w[i].startsWith(n) && (w[i].length() == n.length() || in(AFTER, w[i].substring(n.length())))) near = true;
            }
        }
        if (near) {
            i++;
            while (i < w.length && in(AFTER, w[i])) i++;
        }
        String rest = near ? join(w, i) : all;
        if (rest.isEmpty()) return new NearbyQuery(all, "", false);
        for (String[] kind : KINDS) {
            if (kind[0].equals(rest.replace(" ", ""))) return new NearbyQuery(kind[0], kind[1], true);
        }
        return new NearbyQuery(rest, "", near);
    }

    /** 0 the place itself, 1 only related by name or kind, 2 a part of one (its car park, an ATM): nearest first within each. */
    int rank(String name) {
        String n = name == null ? "" : name.trim();
        for (String part : PARTS) {
            if (n.endsWith(part) && !words.endsWith(part)) return 2;
        }
        return !category.isEmpty() || n.equals(words) || n.startsWith(words + " ") || isKind() ? 0 : 1;
    }

    private boolean isKind() {
        for (String[] kind : KINDS) if (kind[0].equals(words)) return true;
        return false;
    }

    private static boolean in(String[] list, String word) {
        for (String s : list) if (s.equals(word)) return true;
        return false;
    }

    private static String join(String[] w, int from) {
        StringBuilder out = new StringBuilder();
        for (int i = from; i < w.length; i++) out.append(out.length() > 0 ? " " : "").append(w[i]);
        return out.toString();
    }
}
