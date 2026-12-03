package dev.pobi.shoppingprobe;

import java.util.Arrays;
import org.json.JSONObject;
import org.junit.Test;
import static org.junit.Assert.*;

public class ProductCardTest {
    private static JSONObject card(String... labels) throws Exception {
        return ShopProbe.product(Arrays.asList(labels));
    }

    @Test public void joinsOneExplicitPackageOnTheSameCard() throws Exception {
        JSONObject product = card("시험 우유", "1L × 2개", "4,900원");
        assertNotNull("an explicit package label on the same product card", product);
        assertEquals("시험 우유 1L × 2개", product.getString("name"));
        assertEquals(4900, product.getInt("price"));
        assertEquals("시험 우유 500ml x 4팩",
            card("500ml x 4팩", "4,900원", "시험 우유").getString("name"));
    }

    @Test public void multiplicationSignIdentifiesACountEvenWithoutAPieceUnit() throws Exception {
        JSONObject product = card("시험 생수", "0.5L×3", "4,900원");
        assertNotNull(product);
        assertEquals("시험 생수 0.5L×3", product.getString("name"));
        assertNull(card("시험 생수", "0.5L 3", "4,900원"));
        assertNull(card("시험 생수", "0L×3", "4,900원"));
    }

    @Test public void rejectsAmbiguousCardsAndKeepsSpecificationsOutOfTheProductNameSlot() throws Exception {
        assertNull(card("1L × 2개", "4,900원"));
        assertNull(card("시험 우유", "1L × 2개", "500ml × 4팩", "4,900원"));
        assertNull(card("시험 우유", "시험 생수", "1L × 2개", "4,900원"));
        assertNull(card("시험 우유", "1L × 2개", "4,900원", "3,900원"));
        assertNull(card("시험 우유", "1L × 2개", "쿠폰", "4,900원"));
        assertNull(card("시험 우유", "1L × 2개 또는 1개", "4,900원"));
        assertNull(card("시험 우유 1L × 3개", "1L × 2개", "4,900원"));
        assertNull(card("가".repeat(76), "1L × 2개", "4,900원"));
    }

    @Test public void preservesCompactProductNamesAndOriginalPrice() throws Exception {
        JSONObject product = card("시험 우유 1L × 2개", "무료배송", "4,900원");
        assertEquals("시험 우유 1L × 2개", product.getString("name"));
        assertEquals(4900, product.getInt("price"));
    }
}
