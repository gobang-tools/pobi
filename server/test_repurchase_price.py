"""Synthetic checkout evidence only. No merchant or device access."""
import unittest
from datetime import UTC, datetime, timedelta

from repurchase_price import compare_offers

NOW = datetime(2026, 11, 27, 3, tzinfo=UTC)
KEY = "test:detergent:unscented:bottle:1000ml:2"


def offer(store="naver", **changes):
    return {"store": store, "seller": "가상 A" if store == "naver" else "가상 B",
            "product_key": KEY, "checked_at": NOW.isoformat(), "account_verified": True,
            "standalone": True, "items_total": 20_000, "shipping": 500, "coupons": [], **changes}


def coupon(**changes):
    return {"id": "A1", "status": "applied", "seller": "가상 A", "product_key": KEY,
            "amount": 3000, "minimum": 0, "eligible": True, "group": "seller",
            "expires_at": (NOW + timedelta(hours=1)).isoformat(), **changes}


def compare(*rows, now=NOW):
    return compare_offers(KEY, list(rows), now)


def naver(result):
    return next(row for row in result["offers"] if row["store"] == "naver")


class CheckoutTest(unittest.TestCase):
    def test_two_stores_rank_after_shipping_for_the_exact_quantity(self):
        c = offer("coupang", items_total=18000, shipping=0)
        result = compare(c, offer(coupons=[coupon()]))
        self.assertEqual(naver(result)["total"], 17500)
        self.assertIn("가상 A", result["summary"])
        self.assertIn("500원", result["summary"])
        result = compare(c, offer(shipping=2500, coupons=[coupon()]))
        self.assertIn("쿠팡", result["summary"])
        self.assertIn("1,500원", result["summary"])

    def test_tie_and_multiple_naver_sellers(self):
        c = offer("coupang", items_total=18000, shipping=0)
        result = compare(offer(), c, offer(seller="별도 가상", items_total=17500))
        self.assertIn("같", result["summary"])
        self.assertEqual(len(result["offers"]), 3)

    def test_unavailable_rows_and_missing_stores_do_not_rank(self):
        for changes, phrase in [
            ({"shipping": None}, "배송비"), ({"items_total": False}, "상품"),
            ({"standalone": False}, "단독"), ({"account_verified": False}, "계정"),
            ({"product_key": KEY.replace("bottle", "refill")}, "옵션"),
            ({"product_key": KEY[:-1] + "3"}, "옵션"),
            ({"product_key": KEY.replace("unscented", "rose")}, "옵션"),
            ({"checked_at": (NOW - timedelta(minutes=16)).isoformat()}, "시각"),
            ({"checked_at": (NOW + timedelta(seconds=1)).isoformat()}, "시각"),
            ({"checked_at": "2026-11-27T03:00:00"}, "시각"),
            ({"coupons": None}, "쿠폰"), ({"shipping": -1}, "배송비"),
            ({"seller": ""}, "판매자"),
        ]:
            with self.subTest(changes=changes):
                result = compare(offer("coupang"), offer(**changes))
                self.assertIsNone(naver(result)["total"])
                self.assertIn(phrase, naver(result)["detail"])
                self.assertIn("확인해야 가격을 비교", result["summary"])
        result = compare(offer("coupang"))
        self.assertIsNone(naver(result)["total"])
        self.assertIn("확인해야 가격을 비교", result["summary"])
        self.assertEqual(len(compare()["offers"]), 2)

    def test_kst_rollover_and_nonexpired_inclusive_freshness(self):
        midnight = NOW.replace(hour=15)
        row = offer(checked_at=(midnight - timedelta(seconds=1)).isoformat())
        self.assertIsNone(naver(compare(row, now=midnight))["total"])
        at_limit = offer(checked_at=(NOW - timedelta(minutes=15)).isoformat())
        self.assertEqual(naver(compare(at_limit))["total"], 20500)

    def test_wrong_scope_threshold_expired_and_included_never_deduct(self):
        for changes in [{"seller": "다른 가상점"}, {"product_key": KEY + "x"},
                        {"minimum": 20100}, {"eligible": False}, {"status": "included"},
                        {"status": "ineligible"}, {"expires_at": NOW.isoformat()}]:
            with self.subTest(changes=changes):
                row = naver(compare(offer(coupons=[coupon(**changes)])))
                self.assertEqual(row["total"], 20500)
        self.assertEqual(naver(compare(offer(coupons=[coupon(minimum=20000)])))["total"], 17500)

    def test_unknown_applied_conditions_do_not_become_verified_total(self):
        for field in ("expires_at", "minimum", "eligible", "amount", "group", "id", "seller", "product_key"):
            with self.subTest(field=field):
                unknown = coupon()
                del unknown[field]
                row = naver(compare(offer(coupons=[unknown])))
                self.assertIsNone(row["total"])
                self.assertEqual(row["items_total"], 20000)
                self.assertIn("쿠폰", row["detail"])
        for changes in [{"eligible": 1}, {"amount": 20100}, {"amount": 3.5}, {"status": "unknown"}]:
            with self.subTest(changes=changes):
                self.assertIsNone(naver(compare(offer(coupons=[coupon(**changes)])))["total"])

    def test_only_verified_compatible_combinations_deduct(self):
        other = coupon(id="B", group="member", amount=1000)
        for extra, stack in [(other, False), (coupon(id="B"), True), (coupon(group="other"), True)]:
            with self.subTest(extra=extra, stack=stack):
                result = compare(offer("coupang"), offer(coupons=[coupon(), extra], stack_verified=stack))
                self.assertIsNone(naver(result)["total"])
                self.assertIn("확인해야 가격을 비교", result["summary"])
        valid = offer(coupons=[coupon(), other], stack_verified=True)
        self.assertEqual(naver(compare(valid))["discount"], 4000)

    def test_points_and_claimable_price_stay_separate_from_current_total(self):
        row = naver(compare(offer(coupons=[coupon(status="claimable", claim_shipping=500)], points_used=5000, points_earned=200)))
        self.assertEqual(row["total"], 20500)
        self.assertEqual(row["claimable_total"], 17500)
        self.assertEqual((row["points_used"], row["points_earned"]), (5000, 200))
        for value in ("받으면", "5,000", "200"):
            self.assertIn(value, row["detail"])
        other = coupon(id="B", status="claimable", group="new", amount=1000, claim_shipping=500)
        row = naver(compare(offer(coupons=[coupon(), other])))
        self.assertEqual(row["total"], 17500)
        self.assertNotIn("claimable_total", row)
        row = naver(compare(offer(coupons=[coupon(), other], claim_stack_verified=True)))
        self.assertEqual(row["claimable_total"], 16500)

    def test_product_url_requires_official_destination_and_second_variant_attestation(self):
        n = "https://smartstore.naver.com/test-shop/products/34567"
        c = "https://www.coupang.com/vp/products/1000?itemId=20&vendorItemId=30"
        for store, url in [("naver", n), ("coupang", c)]:
            good = offer(store, product_url=url, url_product_key=KEY)
            result = compare(good)
            self.assertEqual(next(r for r in result["offers"] if r["store"] == store)["product_url"], url)
            for changes in ({"url_product_key": None}, {"url_product_key": KEY + "x"},
                            {"product_key": KEY + "x"}, {"account_verified": False}, {"shipping": None},
                            {"checked_at": (NOW - timedelta(hours=1)).isoformat()}):
                with self.subTest(changes=changes):
                    checked = next(r for r in compare(good | changes)["offers"] if r["store"] == store)
                    self.assertNotIn("product_url", checked)
        for url in [c, n.replace("https:", "http:"), n + "#item", n + "?url=https://example.test",
                    n.replace(".com/", ".com:443/"), n.replace(".com/", ".com.evil.test/"),
                    n.replace("smartstore", "id@smartstore"), n.replace("test-shop", ".."),
                    n.replace("test-shop", "%2ftest-shop"), n.replace("34567", "1／2"), n + "\n"]:
            with self.subTest(url=url):
                self.assertNotIn("product_url", naver(compare(offer(product_url=url, url_product_key=KEY))))
        for url in [n, c.split("?")[0], c + "&itemId=5", c.replace("itemId=20", "itemId=%32%30"),
                    c + "&next=offsite", c.replace("www.", "link.")]:
            with self.subTest(url=url):
                r = compare(offer("coupang", product_url=url, url_product_key=KEY))
                self.assertNotIn("product_url", next(row for row in r["offers"] if row["store"] == "coupang"))

    def test_order_threshold_uses_actual_base_after_item_coupon(self):
        item = coupon(amount=3000)
        order = coupon(id="order2", scope="order", group="order", minimum=18000, amount=2000)
        def priced(**fields):
            return naver(compare(offer(coupons=[item, order | fields], stack_verified=True)))
        self.assertEqual(priced(qualification_base=17000)["discount"], 3000)
        self.assertIsNone(priced()["total"])
        self.assertIsNone(priced(qualification_base=99999)["total"])
        self.assertEqual(priced(threshold_verified=True)["discount"], 5000)
        self.assertEqual(priced(qualification_base=18000)["discount"], 5000)
        ambiguous = order.copy()
        del ambiguous["scope"]
        r = naver(compare(offer(coupons=[item, ambiguous], stack_verified=True)))
        self.assertIsNone(r["total"])

    def test_future_coupon_cannot_assume_same_delivery_charge(self):
        future = coupon(status="claimable")
        self.assertNotIn("claimable_total", naver(compare(offer(coupons=[future]))))
        future["claim_shipping"] = 2500
        self.assertEqual(naver(compare(offer(coupons=[future])))["claimable_total"], 19500)

    def test_invalid_or_private_fields_never_echo_from_stale_or_wrong_account(self):
        result = compare(offer("coupang"), offer(account_verified=False, points_used=1234,
                                                items_total=67890, address="비공개 배송 원문"))
        self.assertNotIn("비공개 배송 원문", str(result))
        self.assertNotIn("67890", str(result))
        self.assertNotIn("1234", str(result))
        result = compare(None, {"store": "other"}, offer("coupang"))
        self.assertIn("확인해야 가격을 비교", result["summary"])

    def test_partial_shipping_displays_only_known_amounts(self):
        row = naver(compare(offer(shipping=None, coupons=[coupon()])))
        self.assertEqual(row["discount"], 3000)
        self.assertEqual(row["items_total"], 20000)
        self.assertIn("20,000원", row["detail"])
        self.assertIn("배송비 미확인", row["detail"])
        self.assertIsNone(row["total"])


if __name__ == "__main__":
    unittest.main()
