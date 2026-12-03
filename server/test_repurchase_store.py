import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from repurchase_store import RepurchaseStore

TODAY = date(2026, 11, 27)


def line(**overrides):
    return {"product_id": "brand-A/detergent", "name": "세제", "option": "본품 1L 무향",
            "quantity": 1, "paid": 9000, **overrides}


def order(number, *lines, days=0, **overrides):
    return {"store": "coupang", "order_id": number, "status": "completed",
            "date": (TODAY - timedelta(days=days)).isoformat(),
            "items": list(lines), **overrides}


class RepurchaseStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "mac-owner" / "repurchase.sqlite"
        self.store = RepurchaseStore(self.path, today=lambda: TODAY)

    def test_retry_and_duplicate_order_lines_count_once(self):
        entries = [order("receipt-private-01", line(), line(), days=1),
                   order("receipt-private-02", line(paid=None), store="naver"),
                   order("other", line(option="본품 1L 라벤더"))]
        self.store.sync_orders(entries)
        self.store.sync_orders(entries)
        by_option = {i["option"]: i for i in self.store.items()}
        plain = by_option["본품 1L 무향"]
        self.assertEqual((plain["state"], plain["count"], plain["last_store"]),
                         ("suggested", 2, "naver"))
        self.assertIsNone(plain["last_paid"])
        self.assertEqual(by_option["본품 1L 라벤더"]["state"], "purchased")
        past = self.store.history("coupang")
        combined = next(row for row in past if row["option"] == plain["option"])
        self.assertEqual((combined["quantity"], combined["paid"]), (2, 18000))
        self.assertEqual(len(past), 2)
        self.assertNotIn(b"receipt-private-01", self.path.read_bytes())

    def test_partial_batches_and_terminal_reversals_do_not_resurrect(self):
        first = order("q1", line(), days=1)
        second = order("q2", line())
        self.store.sync_orders([first, second])
        self.store.sync_orders([order("q2", line(product_id="other", option="옵션 없음"))])
        self.store.sync_orders([])
        self.assertEqual(len(self.store.items()), 2)
        self.store.sync_orders([{"store": "coupang", "order_id": "q2", "status": "returned"}])
        self.store.sync_orders([second])
        self.assertEqual([(i["count"], i["state"]) for i in self.store.items()], [(1, "purchased")])
        self.store.sync_orders([{"store": "coupang", "order_id": "q1", "status": "cancelled"}])
        self.assertEqual(self.store.items(), [])

    def test_item_reversal_removes_only_its_variant_and_outlives_stale_retries(self):
        valid = line(option="완료 옵션")
        reversed_line = line(option="부분 반품 옵션")
        original = order("mixed", valid, reversed_line)
        self.store.sync_orders([original])
        self.store.sync_orders([order("mixed", {"product_id": reversed_line["product_id"],
                                                "option": reversed_line["option"], "status": "returned"})])
        self.store.sync_orders([original, order("unconfirmed", line(status="pending"))])
        self.assertEqual([(x["option"], x["count"]) for x in self.store.items()], [("완료 옵션", 1)])
        self.assertEqual(len(self.store.history()), 1)
        # Same variant twice, one of its units returned and the other explicitly still purchased.
        self.store.sync_orders([order("split", line(status="returned"), line(status="completed"))])
        self.store.sync_orders([order("split", line(quantity=2, paid=18000))])
        residual = next(row for row in self.store.history() if row["option"] == line()["option"])
        self.assertEqual((residual["quantity"], residual["paid"]), (1, 9000))

    def test_only_completed_inside_90_inclusive_calendar_dates(self):
        self.store.sync_orders([order("future", line(), days=-1), order("expired", line(), days=90),
                                order("start", line(), days=89), order("pending", line(), status="pending")])
        self.assertEqual(self.store.items()[0]["count"], 1)
        self.assertEqual(len(self.store.history()), 1)

    def test_persisted_pin_hidden_and_delete_then_clear_by_source(self):
        self.store.sync_orders([order("same-number", line(), days=1),
                                order("same-number", line(), store="naver")])
        key = self.store.items()[0]["key"]
        self.store.configure(key, "hide")
        self.assertEqual(self.store.items()[0]["state"], "hidden")
        self.store.configure(key, "pin")
        self.store.configure(key, "edit", name="우리 집 세제", quantity=3,
                             preferred_store="naver", budget=20000)
        saved = RepurchaseStore(self.path, today=lambda: TODAY).items()[0]
        self.assertEqual((saved["name"], saved["quantity"], saved["budget"], saved["preferred_store"]),
                         ("우리 집 세제", 3, 20000, "naver"))
        self.store.configure(key, "edit", budget=None, preferred_store=None)
        self.assertIsNone(self.store.items()[0]["budget"])
        self.store.clear_history("naver")
        self.assertEqual(self.store.items()[0]["count"], 1)
        self.assertEqual(self.store.history("naver"), [])
        self.store.configure(key, "delete")
        self.assertEqual(self.store.items()[0]["state"], "hidden")
        self.assertEqual(self.store.items()[0]["name"], "세제")
        self.store.clear_history()
        self.assertEqual(self.store.items(), [])
        self.assertEqual(self.store.history(), [])
        self.store.sync_orders([order("another", line())])
        self.assertEqual(self.store.items()[0]["state"], "purchased")
        self.assertEqual(self.store.configure(key, "pin")["state"], "pinned")

    def test_empty_option_unknown_price_and_invalid_changes(self):
        # A specifically confirmed single variant must have a label. Blank means unknown.
        self.store.sync_orders([order("r", line(option=""), line(product_id="other", paid=None))])
        self.assertEqual(len(self.store.items()), 1)
        item = self.store.items()[0]
        self.assertIsNone(item["last_paid"])
        for invalid in ({"name": ""}, {"quantity": True}, {"quantity": 0},
                        {"budget": -1}, {"preferred_store": "other"}, {"unknown_field": "secret"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.store.configure(item["key"], "edit", **invalid)
        with self.assertRaises(KeyError):
            self.store.configure("missing", "pin")

    def test_pin_remembers_selected_quantity_and_name_across_new_receipts(self):
        self.store.sync_orders([order("r1", line(quantity=2), days=2)])
        key = self.store.items()[0]["key"]
        self.store.configure(key, "pin")
        self.store.sync_orders([order("r2", line(name="새 판매처 상품명", quantity=4), store="naver")])
        saved = self.store.items()[0]
        self.assertEqual((saved["name"], saved["quantity"], saved["last_quantity"]), ("세제", 2, 4))

    def test_incomplete_repeat_keeps_confirmed_payment_only_for_same_quantity(self):
        self.store.sync_orders([order("r", line(paid=3900))])
        self.store.sync_orders([order("r", line(paid=None))])
        self.assertEqual(self.store.items()[0]["last_paid"], 3900)
        self.store.sync_orders([order("r", line(paid=None, quantity=2))])
        self.assertIsNone(self.store.items()[0]["last_paid"])

    def test_prior_reversal_expiry_and_batch_rollback(self):
        self.store.sync_orders([{"store": "coupang", "order_id": "gone", "status": "returned"},
                                order("gone", line()), order("other", line(), days=89)])
        self.assertEqual(self.store.items()[0]["count"], 1)
        with self.assertRaises(ValueError):
            self.store.sync_orders([order("new", line()), order("bad", line(quantity=2**62),
                                                                line(quantity=2**62))])
        self.assertEqual(self.store.items()[0]["count"], 1)
        tomorrow = RepurchaseStore(self.path, today=lambda: TODAY + timedelta(days=1))
        self.assertEqual(tomorrow.history(), [])
        self.assertEqual(tomorrow.items(), [])

    def test_use_is_separate_from_purchases_and_idempotent_under_retry(self):
        self.store.sync_orders([order("r", line(), line(option="다른 옵션"))])
        first, second = self.store.items()
        key = first["key"]
        request = "aabbdde0-aa12-4fbb-8add-e34b92a5aaee"
        self.assertEqual((first["uses"], first["last_used"]), (0, None))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.store.record_use(key, request), range(8)))
        first_timestamp = self.store.items()[0]["last_used"]
        self.assertTrue(first_timestamp.endswith("Z"))
        self.store.record_use(key, request.upper())
        replay = self.store.items()[0]
        self.assertEqual((replay["uses"], replay["last_used"]), (1, first_timestamp))
        self.store.record_use(key, "ab" * 24)
        saved = self.store.items()[0]
        self.assertEqual((saved["uses"], saved["count"], saved["state"]), (2, 1, "purchased"))
        with self.assertRaises(ValueError):
            self.store.record_use(second["key"], request)
        for invalid in [None, 9, "a" * 32, "z" * 48, "A" * 48, "purchase-receipt"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.store.record_use(key, invalid)
        with self.assertRaises(KeyError):
            self.store.record_use("missing", "fe" * 24)

    def test_legacy_sidecar_opens_with_zero_uses_and_last_source_clear_forgets_use(self):
        self.store.sync_orders([order("one", line()), order("two", line(), store="naver")])
        key = self.store.items()[0]["key"]
        self.store.configure(key, "pin", name="기존 바로가기")
        # Recreate the pre-use-record schema on our synthetic sidecar.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE IF EXISTS shortcut_uses")
        reopened = RepurchaseStore(self.path, today=lambda: TODAY)
        row = reopened.items()[0]
        self.assertEqual((row["name"], row["uses"], row["last_used"]), ("기존 바로가기", 0, None))
        reopened.record_use(key, "cd" * 24)
        self.assertEqual(self.store.items()[0]["uses"], 1)
        self.store.clear_history("naver")
        self.assertEqual(self.store.items()[0]["uses"], 1)
        self.store.clear_history("coupang")
        self.store.sync_orders([order("another", line())])
        row = self.store.items()[0]
        self.assertEqual((row["uses"], row["last_used"]), (0, None))

    def test_private_permissions_and_concurrent_retries(self):
        receipt = order("private-receipt", line(), address="privacy-sentinel-address",
                        credit_card="privacy-sentinel-card")
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.store.sync_orders([receipt]), range(8)))
        self.assertEqual(self.store.items()[0]["count"], 1)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.path.parent).st_mode & 0o777, 0o700)
        self.assertNotIn(b"privacy-sentinel", self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
