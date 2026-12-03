"""Keep reader-facing evidence independent of buyer conditions and editorial copy."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from creator_drafts import (
    checkout_draft,
    display_draft,
    import_pilot,
    pilot_draft,
    reader_projection,
)
from repurchase_store import RepurchaseStore


class ReaderEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.item = {"product_name": "세탁세제", "option": "무향 1L × 2개", "quantity": 1}
        self.rows = [
            {"store": "naver", "items_total": 33900, "discount": 0, "shipping": 0,
             "total": 33900, "seller": "개인 판매자", "checked_at": "2026-11-27T09:30:00+00:00"},
            {"store": "coupang", "items_total": 24800, "discount": 1730, "shipping": 3000,
             "total": 26070, "seller": "비공개 판매처", "checked_at": "2026-11-27T09:31:00+00:00",
             "order_id": "personal-order", "product_url": "https://www.coupang.com/vp/products/11?itemId=12&vendorItemId=13"},
        ]
        self.display = {"title": "세탁세제 무향 2개", "day": "2026-11-27",
                        "first": {"source": "텐바이텐", "price": 8000,
                                  "url": "https://www.10x10.co.kr/shopping/category_prd.asp?itemid=18"},
                        "second": {"source": "쿠팡", "price": 8000}}

    def test_checkout_question_uses_verified_example_and_projection_uses_price_before_coupon(self):
        draft = checkout_draft(self.item, self.rows, False)
        self.assertEqual(draft["reel"].count("?"), 1)
        for text in ("쿠폰가 23,070원", "배송비 3,000원", "26,070원"):
            self.assertIn(text, draft["reel"])
        self.assertEqual(reader_projection(draft), {
            "title": "세탁세제 · 무향 1L × 2개 · 주문 수량 1", "day": "2026-11-27", "sample": False,
            "offers": [{"name": "쿠팡", "price": 24800, "shipping": 3000},
                       {"name": "네이버", "price": 33900, "shipping": 0}]})

    def test_display_unknown_shipping_is_not_a_free_shipping_claim(self):
        draft = display_draft(self.display)
        self.assertIn("상품 화면에 나온 가격", draft["reel"])
        self.assertEqual(draft["reel"].count("?"), 1)
        self.assertNotIn("쿠폰가", draft["reel"])
        self.assertEqual(draft["calculator"]["offers"], [{"name": "텐바이텐", "price": 8000, "shipping": None},
                                                        {"name": "쿠팡", "price": 8000, "shipping": None}])
        self.assertNotIn("https:", str(reader_projection(draft)))
        for title in ("입금 test@example.com", "세제 · 배송지 서울시", "쿠폰 주문번호 123"):
            self.assertIsNone(reader_projection(display_draft({**self.display, "title": title})))

    def test_legacy_evidence_is_recovered_without_exposing_private_copy(self):
        replacements = [
            (checkout_draft(self.item, self.rows, True),
             {"예시 주문서로 계산한 금액": "샘플 주문서로 계산한 예시", "예시 · ": "샘플 · "}),
            (checkout_draft(self.item, self.rows, False),
             {"내 쿠폰과 배송비를 반영한 예상 금액": "조회한 계정의 쿠폰과 배송비를 포함한 결제 예상액"}),
            (display_draft(self.display), {"상품 화면에 나온 가격": "상품 화면 표시가"}),
        ]
        for draft, changes in replacements:
            expected = draft.pop("calculator")
            self.assertEqual(reader_projection(draft), expected)
            for key, value in list(draft.items()):
                if isinstance(value, str):
                    for before, after in changes.items():
                        value = value.replace(before, after)
                    draft[key] = value
            self.assertEqual(reader_projection(draft), expected)

    def test_malformed_legacy_sources_and_conflicting_evidence_are_not_projected(self):
        draft = checkout_draft(self.item, self.rows, False)
        draft.pop("calculator")
        for before, after in [("26,070원", "26,000원"), ("11-27 18:30", "11-28 18:30"),
                              ("원 − 적용 쿠폰", "원 − 미확인 쿠폰"), ("vendorItemId=13", "secret=x"),
                              ("원 + 배송비", "원 + 예상 배송비")]:
            broken = {**draft, "blog": draft["blog"].replace(before, after)}
            self.assertNotEqual(broken["blog"], draft["blog"])
            self.assertIsNone(reader_projection(broken))
        self.assertIsNone(reader_projection({**draft, "sample": True}))
        self.assertIsNone(reader_projection({**draft, "calculator": None}))
        self.assertIsNone(reader_projection({**checkout_draft(self.item, self.rows, True), "sample": False}))
        for extra in ({"order_id": "secret"}, {"price": True}, {"shipping": None}, {"name": ["쿠팡"]}):
            broken = checkout_draft(self.item, self.rows, False)
            broken["calculator"]["offers"][0].update(extra)
            self.assertIsNone(reader_projection(broken))

    def test_pob001_import_is_local_repeatable_and_matches_the_source(self):
        draft = pilot_draft()
        self.assertEqual(draft["reel"].count("?"), 1)
        self.assertIn("쓸 수 있다면", draft["reel"])
        self.assertIn("26,070원", draft["reel"])
        self.assertNotIn("1,730", draft["blog"])
        facts = reader_projection(draft)
        self.assertFalse(facts["sample"])
        self.assertEqual(facts["day"], "2026-11-27")
        self.assertEqual(facts["offers"], [{"name": "G마켓 CJ온스타일", "price": 24800, "shipping": 3000},
                                          {"name": "아토앤오투 공식몰", "price": 33900, "shipping": 0}])
        with TemporaryDirectory() as tmp:
            key = import_pilot(tmp)
            self.assertEqual(key, import_pilot(tmp))
            db = RepurchaseStore(Path(tmp) / "repurchase.sqlite")
            self.assertEqual(db.drafts(), [{**draft, "id": key}])
            self.assertFalse((Path(tmp) / "repurchase-sample.sqlite").exists())


if __name__ == "__main__":
    unittest.main()
