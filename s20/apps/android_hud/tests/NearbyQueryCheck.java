package ai.comma.remotehud;

public final class NearbyQueryCheck {
    private static void check(String place, String words, String category, boolean nearest) {
        NearbyQuery q = NearbyQuery.of(place);
        if (!q.words.equals(words) || !q.category.equals(category) || q.nearest != nearest) {
            throw new AssertionError(place + " -> " + q.words + "/" + q.category + "/" + q.nearest);
        }
    }

    private static void rank(String place, String name, int rank) {
        int r = NearbyQuery.of(place).rank(name);
        if (r != rank) throw new AssertionError(place + ": " + name + " -> " + r);
    }

    public static void main(String[] args) {
        check("근처 주유소", "주유소", "OL7", true);
        check("주유소", "주유소", "OL7", true);
        check("제일 가까운 이마트", "이마트", "", true);
        check("여기서 가장 가까운 스타벅스", "스타벅스", "", true);
        check("이 근처에 있는 편의점", "편의점", "CS2", true);
        check("주변에서 가장 가까운 맛집", "맛집", "FD6", true);
        check("근처 전기차 충전소", "전기차 충전소", "", true);
        check("오산역", "오산역", "", false);
        check("오산역 근처 주유소", "오산역 근처 주유소", "", false);
        check("동탄 이마트", "동탄 이마트", "", false);
        check("이마트", "이마트", "", false);
        check("근처", "근처", "", false);
        check("", "", "", false);
        check(null, "", "", false);
        rank("가까운 이마트", "이마트 오산점", 0);
        rank("가까운 이마트", "이마트24 궐동점", 1);
        rank("가까운 이마트", "이마트 오산점 주차장", 2);
        rank("근처 주차장", "오산역 공영주차장", 0);
        rank("근처 주유소", "SK에너지 오산", 0);
        rank("근처 충전소", "오산 전기차충전소", 0);
        System.out.println("NearbyQuery OK");
    }
}
