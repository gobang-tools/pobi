import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from grocery import Grocery
from ledger import LedgerError


class GroceryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "owner" / "grocery.sqlite"
        self.now = datetime(2026, 11, 27, 2, tzinfo=UTC)
        self.shop = Grocery(self.path, clock=lambda: self.now)
        self.plan = {"id": str(uuid4()), "title": "주말 장보기", "usual": "coupang",
                     "deadline": self.at(600), "items": [{"name": "우유", "spec": "1L", "quantity": 2}]}
        self.record = self.shop.run("create", self.plan)
        self.offer = {"store": "coupang", "items_total": 12000, "coupon": 1000, "shipping": 1000,
                      "extra": 0, "matched": True, "dawn": True, "eta": self.at(360), "minimum_met": True}
        self.receipt = {"store": "kurly", "paid": 8500, "points": 1500, "matched": True,
                        "status": "paid", "arrived_at": None, "unplanned": False}

    def at(self, minutes):
        return (self.now + timedelta(minutes=minutes)).isoformat()

    def write(self, action, data):
        body = {"id": self.plan["id"], "version": self.record["version"], **data}
        self.record = self.shop.run(action, body)
        return self.record

    def quote(self, **fields):
        return self.write("quote", {**self.offer, "checked_at": self.at(0), **fields})

    def actual(self, **fields):
        return self.write("actual", {**self.receipt, **fields})

    def two_quotes(self):
        self.quote()
        self.quote(store="kurly", items_total=10000)

    def test_price_includes_extras_coupon_applied_once_and_ties(self):
        self.quote()
        self.assertIsNone(self.record["expected_saving"])
        row = self.quote(store="kurly", items_total=7000, shipping=2000, extra=1000)
        self.assertEqual((row["quotes"]["kurly"]["total"], row["expected_saving"]), (9000, 3000))
        self.assertIn("확인된 곳 중", row["reason"])
        row = self.quote(store="naver", items_total=9000)
        self.assertEqual(row["winners"], ["kurly", "naver"])

    def test_independent_checkout_survives_restart_and_excludes_cheapest(self):
        self.quote(checkout_total=12000)
        row = self.quote(store="kurly", items_total=8000, checkout_total=8500)
        self.assertEqual(row["winners"], ["coupang"])
        self.assertIsNone(row["expected_saving"])
        with closing(sqlite3.connect(self.path)) as db:
            stored = json.loads(db.execute("SELECT record FROM baskets").fetchone()[0])["quotes"]["kurly"]
            self.assertEqual((stored["total"], stored["checkout_total"]), (8000, 8500))
        fresh = Grocery(self.path, clock=lambda: self.now).run("list", {})["baskets"][0]
        self.assertEqual(row, fresh)
        self.assertEqual(fresh["quotes"]["kurly"]["checkout_delta"], 500)
        self.assertEqual(fresh["quotes"]["kurly"]["checkout_match"], "mismatch")
        self.assertFalse(fresh["quotes"]["kurly"]["eligible"])
        self.actual(status="delivered", paid_at=self.at(0), arrived_at=self.at(0))
        self.assertIsNone(self.record["actual_saving"])

    def test_previous_record_without_saved_totals_keeps_its_result(self):
        self.two_quotes()
        before = self.actual(status="delivered", paid_at=self.at(0), arrived_at=self.at(0))
        with closing(sqlite3.connect(self.path)) as db, db:
            record = json.loads(db.execute("SELECT record FROM baskets").fetchone()[0])
            for quote in record["quotes"].values():
                del quote["total"], quote["checkout_total"]
            db.execute("UPDATE baskets SET record=? WHERE id=?", (json.dumps(record), record["id"]))
        restored = self.shop.run("list", {})["baskets"][0]
        self.assertEqual(restored, before)
        self.assertEqual(restored["quotes"]["coupang"]["checkout_match"], "unverified")

    def test_checkout_unknown_zero_and_new_observations(self):
        for invalid in (-1, True, "0", 3.5, 1000000000):
            with self.subTest(invalid=invalid), self.assertRaises(LedgerError):
                self.quote(checkout_total=invalid)

        def read(**fields):
            return self.quote(**fields)["quotes"]["coupang"]

        zero = read(checkout_total=0, items_total=0, coupon=0, shipping=0)
        self.assertEqual((zero["checkout_match"], zero["checkout_delta"]), ("matched", 0))
        self.assertTrue(zero["eligible"])
        for fields in ({}, {"checkout_total": None}, {"checkout_total": 0, "shipping": None}):
            quote = read(**fields)
            self.assertEqual(quote["checkout_match"], "unverified")
            self.assertIsNone(quote["checkout_delta"])
            self.assertEqual(quote["eligible"], "shipping" not in fields)
        self.assertEqual(read(checkout_total=11500)["checkout_delta"], -500)
        self.assertFalse(read(checkout_total=12000, dawn=False)["eligible"])

    def test_unknown_mismatched_and_late_quotes_do_not_compete(self):
        self.quote()
        for field, value in (("items_total", None), ("coupon", None), ("shipping", None), ("extra", None),
                             ("matched", False), ("dawn", None), ("dawn", False), ("eta", None),
                             ("minimum_met", False), ("minimum_met", None),
                             ("eta", self.at(601)), ("eta", self.at(-1)), ("expires_at", self.at(0))):
            with self.subTest(field=field, value=value):
                row = self.quote(**{"store": "kurly", "items_total": 1000, field: value})
                self.assertFalse(row["quotes"]["kurly"]["eligible"])
                self.assertEqual(row["winners"], ["coupang"])
                self.assertIsNone(row["expected_saving"])

    def test_reject_invalid_inputs_before_mutating_evidence(self):
        for field, value in (("items_total", False), ("coupon", -1), ("shipping", 10.5),
                             ("extra", "0"), ("coupon", 99999), ("dawn", 1), ("matched", None),
                             ("minimum_met", 0), ("eta", "2026-11-27"), ("store", []),
                             ("checked_at", self.at(1)), ("receipt", "unrequested")):
            with self.subTest(field=field), self.assertRaises(LedgerError):
                self.quote(**{field: value})
        for field, value in (("paid", True), ("points", None), ("matched", 1), ("status", []),
                             ("arrived_at", self.at(5)), ("paid_at", self.at(-1))):
            with self.subTest(field=field), self.assertRaises(LedgerError):
                self.actual(**{field: value})
        for change in ({"deadline": self.at(-1)}, {"deadline": "2026-11-27 10:00"},
                       {"items": []}, {"items": [{"name": "우유", "spec": "", "quantity": 1}]},
                       {"items": [{"name": "우유", "spec": "1L", "quantity": True}]}, {"usual": "other"}):
            with self.subTest(change=change), self.assertRaises(LedgerError):
                self.shop.run("create", {**self.plan, "id": str(uuid4()), **change})
        self.assertEqual(self.shop.run("list", {})["baskets"], [self.record])

    def test_delivery_freezes_original_comparison_and_reversals_clear_result(self):
        self.two_quotes()
        row = self.actual()
        self.assertIsNone(row["actual_saving"])
        with self.assertRaises(LedgerError):
            self.quote(store="kurly", coupon=9999)
        self.now += timedelta(hours=5)
        arrived = self.at(0)
        row = self.actual(status="delivered", arrived_at=arrived)
        self.assertEqual((row["on_time"], row["actual_saving"], row["expected_saving"]), (True, 2000, 2000))
        row = self.actual(status="delivered", matched=False, arrived_at=arrived)
        self.assertIsNone(row["actual_saving"])
        row = self.actual(status="delivered", paid=12000, arrived_at=arrived)
        self.assertEqual(row["actual_saving"], -1500)
        for status in ("returned", "cancelled"):
            row = self.actual(status=status)
            self.assertIsNone(row["actual_saving"])
            self.assertIsNone(row["on_time"])
        reopened = Grocery(self.path, clock=lambda: self.now)
        self.assertEqual(reopened.run("list", {})["baskets"], [row])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_late_delivery_excludes_positive_records_and_preserves_overspend(self):
        self.two_quotes()
        self.actual()
        self.now += timedelta(hours=12)
        late = self.actual(status="delivered", arrived_at=self.at(0))
        self.assertEqual((late["on_time"], late["actual_saving"]), (False, None))
        late = self.actual(status="delivered", arrived_at=self.at(0), paid=12000)
        self.assertEqual((late["on_time"], late["actual_saving"]), (False, -1500))

    def test_expired_baseline_and_quote_cutoff(self):
        self.quote(expires_at=self.at(5))
        self.now += timedelta(minutes=6)
        row = self.quote(store="kurly", items_total=10000)
        self.assertEqual(row["winners"], ["kurly"])
        self.assertIsNone(row["expected_saving"])
        row = self.actual(status="delivered", paid_at=self.at(0), arrived_at=self.at(0))
        self.assertIsNone(row["actual_saving"])

    def test_wall_clock_ages_unpurchased_quotes_and_missing_baseline(self):
        self.quote(store="kurly")
        self.now += timedelta(minutes=16)
        row, = self.shop.run("list", {})["baskets"]
        self.assertFalse(row["quotes"]["kurly"]["eligible"])
        self.assertEqual(row["winners"], [])
        self.quote(store="kurly")
        row = self.actual(status="delivered", paid_at=self.at(0), arrived_at=self.at(0))
        self.assertIsNone(row["actual_saving"])

    def test_all_in_savings_and_break_even_include_extras_and_points(self):
        self.quote()
        self.quote(store="kurly", items_total=9000, extra=1000)
        self.actual()
        row = self.actual(status="delivered", arrived_at=self.at(0))
        self.assertEqual((row["actual_saving"], row["expected_saving"]), (2000, 2000))
        row = self.actual(status="delivered", paid=10500, arrived_at=self.at(0))
        self.assertEqual(row["actual_saving"], 0)

    def test_actual_unplanned_spend_keeps_cash_delta_without_claiming_success(self):
        self.two_quotes()
        self.actual()
        for unplanned in (True, None):
            row = self.actual(status="delivered", arrived_at=self.at(0), unplanned=unplanned)
            self.assertEqual(row["cash_difference"], 2000)
            self.assertIsNone(row["actual_saving"])
        row = self.actual(status="delivered", arrived_at=self.at(0), unplanned=True, paid=14000)
        self.assertEqual(row["actual_saving"], -3500)

    def test_new_checkout_needs_its_own_observation_and_changed_store_its_payment_time(self):
        self.two_quotes()
        self.now += timedelta(minutes=20)
        with self.assertRaises(LedgerError):
            self.write("quote", self.offer)
        row = self.quote(checked_at=self.at(-20))
        self.assertFalse(row["quotes"]["coupang"]["eligible"])
        self.actual()
        with self.assertRaises(LedgerError):
            self.actual(store="naver", status="delivered", arrived_at=self.at(0))

    def test_list_cursor_keeps_history_distinct_when_new_plan_arrives(self):
        for i in range(14):
            self.shop.run("create", {**self.plan, "id": str(uuid4()), "title":str(i)})
        first = self.shop.run("list", {})
        self.shop.run("create", {**self.plan, "id": str(uuid4()), "title":"새 장바구니"})
        rest = self.shop.run("list", {"before": first["next_before"]})
        self.assertNotIn("next_before", rest)
        self.assertEqual(len({r["id"] for r in first["baskets"] + rest["baskets"]}),15)

    def test_optional_extras_in_baseline_do_not_inflate_savings(self):
        self.quote(extra=2000)
        self.quote(store="kurly", items_total=9000)
        row = self.actual(status="delivered", paid_at=self.at(0), arrived_at=self.at(0))
        self.assertIsNone(row["actual_saving"])
        self.assertIsNone(row["expected_saving"])

    def test_receipt_entered_later_uses_actual_payment_time(self):
        self.two_quotes()
        self.now += timedelta(hours=8)
        row = self.actual(status="delivered", arrived_at=self.at(0))
        self.assertIsNone(row["actual_saving"])
        row = self.actual(status="delivered", paid_at=self.at(-475), arrived_at=self.at(-10))
        self.assertEqual(row["actual_saving"], 2000)
        for paid_at, arrived in ((self.at(-9), self.at(-10)), (self.at(0), self.at(1))):
            with self.assertRaises(LedgerError):
                self.actual(status="delivered", paid_at=paid_at, arrived_at=arrived)

    def test_backdated_checkout_was_not_saved_before_purchase(self):
        self.quote()
        self.now += timedelta(minutes=3)
        self.quote(store="kurly", checked_at=self.at(-2))
        row = self.actual(status="delivered", paid_at=self.at(-1), arrived_at=self.at(0))
        self.assertIsNone(row["actual_saving"])
        self.assertFalse(row["quotes"]["kurly"]["eligible"])

    def test_conflicts_retries_and_parallel_updates_survive_restart(self):
        first = {"id": self.plan["id"], "version": 1, **self.offer}
        rival = {**first, "store": "kurly"}
        def attempt(body):
            try:
                return self.shop.run("quote", body)["version"]
            except LedgerError as error:
                return error.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, [first, rival]))
        self.assertCountEqual(results, [2, 409])
        winner = [first, rival][results.index(2)]
        self.record = self.shop.run("quote", winner)
        newest = self.quote(store="naver")
        reopened = Grocery(self.path, clock=lambda: self.now)
        self.assertEqual(reopened.run("quote", winner), newest)
        self.assertEqual(reopened.run("create", self.plan), newest)
        with self.assertRaises(LedgerError):
            reopened.run("create", {**self.plan, "title": "다른 장보기"})
