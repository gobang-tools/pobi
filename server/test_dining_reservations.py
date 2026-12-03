import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from dining_provider import ProviderError
from dining_reservations import DiningReservations
from ledger import LedgerError


class Provider:
    def __init__(self):
        self.places = [
            {"place_id": "123", "name": "테스트 식당", "address": "서울 1"},
            {"place_id": "124", "name": "기록하지 않을 지점", "address": "서울 2"},
        ]
        self.queries = []
        self.bookings = []
        self.polls = []
        self.answer = {
            "status": "available_now",
            "scope": "now",
            "place_id": "123",
            "party_size": 2,
            "query_id": "query-1",
            "verified_at": "2030-01-01T18:00:00+09:00",
            "valid_until": "2030-01-01T18:05:00+09:00",
            "verified_by": "screen",
            "note": "",
        }
        self.receipt = {
            "status": "pending",
            "place_id": "123",
            "reservation_id": "reserve-42",
            "note": "",
        }

    def search(self, query):
        return self.places

    def availability(self, place_id, party, reservation_time, *, ask, query_id):
        self.queries.append((place_id, party, reservation_time, ask, query_id))
        return self.answer

    def create(self, place_id, party, slot, phone, key, *, guest_email):
        self.bookings.append((place_id, party, slot, phone, key, guest_email))
        return self.receipt

    def status(self, ident):
        self.polls.append(ident)
        return self.receipt


class DiningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime.fromisoformat("2030-01-01T18:00:10+09:00").timestamp()
        self.provider = Provider()
        self.db = self.open()
        self.search()
        self.inquiry = {
            "place_id": "123",
            "party": 2,
            "approved": True,
            "request_id": "a" * 48,
        }
        self.slot = {"date": "2030-01-01", "time": "18:04"}

    def open(self):
        return DiningReservations(
            self.root / "dining", provider=self.provider, clock=lambda: self.now
        )

    def search(self, device="phone"):
        return self.db.run("search", {"query": "테스트"}, device)

    def inquire(self, device="phone", **changes):
        return self.db.run("inquire", self.inquiry | changes, device)

    def prepare(self, row=None, device="phone", **changes):
        row = row or self.inquire(device)
        return self.db.run("prepare", self.slot | {"id": row["id"]} | changes, device)

    def approve(self, row, device="phone", **changes):
        return self.db.run(
            "submit",
            {
                "id": row["id"],
                "offer_token": row["offer_token"],
                "guest_phone": "+12125550101",
                "guest_email": "private@example.invalid",
                "approved": True,
            }
            | changes,
            device,
        )

    def status(self, row, device="phone"):
        return self.db.run("status", {"id": row["id"]}, device)

    def test_merchant_and_booking_are_separate_and_private(self):
        self.assertEqual(self.provider.queries, [])
        self.provider.answer["status"] = "pending"
        row = self.inquire()
        self.assertEqual(row["state"], "inquiry_pending")
        self.assertEqual(self.inquire(), row)
        self.assertEqual(self.provider.queries, [("123", 2, None, True, None)])
        self.provider.answer["status"] = "available_now"
        row = self.status(row)
        self.assertEqual(self.provider.queries[-1], ("123", 2, None, False, "query-1"))
        self.assertEqual((row["state"], row["verified_by"]), ("available", "screen"))
        self.assertNotIn("offer_token", row)
        self.assertEqual(row["date"], "")
        row = self.prepare(row)
        self.assertEqual(self.prepare(row), row)
        self.assertEqual(self.provider.bookings, [])
        first = self.approve(row)
        self.assertEqual(first["state"], "booking_pending")
        self.assertEqual(first["receipt_id"], "reserve-42")
        self.assertEqual(
            self.provider.bookings,
            [
                (
                    "123",
                    2,
                    "2030-01-01T18:04:00+09:00",
                    "+12125550101",
                    row["id"],
                    "private@example.invalid",
                )
            ],
        )
        self.assertEqual(self.approve(row), first)
        self.db = self.open()
        self.db.recover()
        self.assertEqual(self.inquire()["id"], row["id"])
        self.provider.receipt.update(
            status="confirmed", party_size=2, reservation_time="2030-01-01T09:04:00Z"
        )
        confirmed = self.status(row)
        self.assertEqual(confirmed["state"], "confirmed")
        self.assertEqual(self.approve(row), confirmed)
        self.assertEqual(len(self.provider.bookings), 1)
        self.assertEqual(self.provider.polls, ["reserve-42"])
        self.assertNotIn("offer_token", confirmed)
        for value in ["private@example.invalid", "+12125550101", "기록하지 않을 지점"]:
            self.assertNotIn(value, str(self.db.run("history", {}, "phone")))
            self.assertNotIn(value.encode(), self.db.path.read_bytes())

    def test_device_bound_candidate_approval_and_history(self):
        with self.assertRaises(LedgerError):
            self.inquire("other")
        row = self.prepare()
        for fn in [
            lambda: self.status(row, "other"),
            lambda: self.prepare(row, "other"),
            lambda: self.approve(row, "other"),
        ]:
            with self.assertRaises(LedgerError) as error:
                fn()
            self.assertEqual(error.exception.status, 404)
        self.assertEqual(self.db.run("history", {}, "other"), {"reservations": []})
        self.assertEqual(self.provider.bookings, [])

    def test_no_unsolicited_inquiry_or_booking_and_frozen_option(self):
        for changes in [
            {"approved": 1},
            {"party": True},
            {"party": 0},
            {"place_id": "missing"},
            {"request_id": "abc"},
        ]:
            with self.assertRaises(LedgerError):
                self.inquire(**changes)
        self.assertFalse(self.provider.queries)
        row = self.prepare()
        with self.assertRaises(LedgerError):
            self.inquire(party=3)
        with self.assertRaises(LedgerError):
            self.prepare(row, time="18:03")
        for changes in [
            {"offer_token": "0" * 48},
            {"approved": "yes"},
            {"date": "2031-01-01"},
            {"party": 4},
        ]:
            with self.assertRaises(LedgerError):
                self.approve(row, **changes)
        self.assertFalse(self.provider.bookings)
        self.assertEqual(len(self.provider.queries), 1)

    def test_ambiguous_or_mismatched_signals_cannot_be_approved(self):
        for index, changes in enumerate(
            [
                {"status": "limited"},
                {"status": "soon"},
                {"status": "no_response"},
                {"status": "future_unverified"},
                {"status": "unavailable_now"},
                {"scope": "scheduled"},
                {"party_size": True},
                {"party_size": 4},
                {"place_id": "999"},
                {"query_id": None},
                {"note": "2인 중 1인만 가능"},
                {"note": None},
                {"verified_by": "anonymous"},
                {"verified_at": "2030-01-01T18:01:00+09:00"},
                {"valid_until": "2030-01-01T18:00:09+09:00"},
                {"valid_until": "2030-01-01T18:07:00+09:00"},
                {"verified_at": "2030-01-01T18:00:00"},
            ]
        ):
            with self.subTest(changes=changes):
                original = self.provider.answer
                self.provider.answer = original | changes
                row = self.inquire(request_id=f"{index:048x}")
                self.assertIn(row["state"], ("unverified", "unavailable"))
                self.assertNotIn("offer_token", row)
                with self.assertRaises(LedgerError):
                    self.prepare(row)
                self.provider.answer = original
        self.assertFalse(self.provider.bookings)

    def test_older_query_and_superseded_offer_are_never_used(self):
        row = self.prepare()
        self.provider.answer["status"] = "pending"
        new = self.inquire(request_id="b" * 48)
        self.assertEqual(self.approve(row)["state"], "superseded")
        self.provider.answer.update(status="available_now", query_id="different")
        self.assertEqual(self.status(new)["state"], "unverified")
        self.assertFalse(self.provider.bookings)

    def test_future_arrival_must_be_inside_current_answer(self):
        row = self.inquire()
        for changes in [
            {"time": "18:00"},
            {"time": "18:06"},
            {"date": "2030-01-02"},
            {"time": "18:99"},
            {"date": "2030-01-01T00:00"},
        ]:
            with self.assertRaises(LedgerError):
                self.prepare(row, **changes)
        prepared = self.prepare(row, time="18:05")
        self.now += 291
        self.assertEqual(self.approve(prepared)["state"], "expired")
        self.assertNotIn(
            "offer_token", self.db.run("history", {}, "phone")["reservations"][0]
        )
        self.assertFalse(self.provider.bookings)

    def test_pending_receipt_conflicts_and_qualified_confirmation(self):
        for i, conflict in enumerate(
            [
                {"place_id": "777"},
                {"party_size": 3},
                {"reservation_id": "wrong"},
                {"reservation_time": "2030-01-01T18:05:00+09:00"},
            ]
        ):
            self.provider.receipt = {
                "status": "pending",
                "place_id": "123",
                "reservation_id": f"ref{i}",
                "note": "",
            }
            row = self.prepare(
                self.inquire(request_id=f"{i:048x}"), time=f"18:0{i + 1}"
            )
            self.assertEqual(self.approve(row)["state"], "booking_pending")
            self.provider.receipt.update(
                status="confirmed",
                party_size=2,
                reservation_time=f"2030-01-01T18:0{i + 1}:00+09:00",
            )
            self.provider.receipt.update(conflict)
            with self.subTest(conflict=conflict):
                reviewed = self.status(row)
                self.assertEqual(reviewed["state"], "uncertain")
                self.assertEqual(reviewed["receipt_id"], f"ref{i}")

    def test_venue_condition_is_visible_for_selected_row_without_retention(self):
        self.provider.answer["note"] = "따로 앉을 수 있어요"
        conditional = self.inquire()
        self.assertEqual(conditional["state"], "unverified")
        self.assertIn("따로 앉을 수 있어요", conditional["detail"])
        self.assertNotIn("따로 앉을 수 있어요", str(self.db.run("history", {}, "phone")))
        self.provider.answer["note"] = ""
        row = self.prepare(self.inquire(request_id="c" * 48))
        self.approve(row)
        self.provider.receipt.update(status="confirmed", note="창가로 오세요", party_size=2,
                                     reservation_time="2030-01-01T18:04:00+09:00")
        confirmed = self.status(row)
        self.assertEqual(confirmed["state"], "confirmed")
        self.assertIn("창가로 오세요", confirmed["detail"])
        self.provider.receipt.update(status="cancelled", note="오늘은 조기 마감입니다")
        self.assertIn("오늘은 조기 마감입니다", self.status(row)["detail"])

    def test_closed_does_not_claim_the_venue_answered(self):
        self.provider.answer.update(status="closed_now", query_id=None)
        reply = self.inquire()
        self.assertEqual(reply["state"], "closed")
        self.assertNotIn("답했어요", reply["detail"])

    def test_receipt_poll_failure_can_be_retried_without_resubmission(self):
        row = self.prepare()
        self.approve(row)
        original = self.provider.status

        def offline(ident):
            raise ProviderError("provider_unreachable")

        self.provider.status = offline
        with self.assertRaises(LedgerError):
            self.status(row)
        self.provider.status = original
        self.provider.receipt.update(status="cancelled")
        self.assertEqual(self.status(row)["state"], "cancelled")
        self.assertEqual(self.approve(row)["state"], "cancelled")
        self.assertEqual(len(self.provider.bookings), 1)

    def test_timeout_and_process_crash_do_not_replay_post(self):
        for i, failure in enumerate([TimeoutError("sensitive"), KeyboardInterrupt()]):
            row = self.prepare(
                self.inquire(request_id=f"{i:048x}"), time=f"18:0{i + 1}"
            )

            def die(*args, failure=failure, **kwargs):
                self.provider.bookings.append(args)
                raise failure

            self.provider.create = die
            if isinstance(failure, KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    self.approve(row)
            else:
                self.assertNotIn("sensitive", str(self.approve(row)))
            self.db = self.open()
            self.db.recover()
            self.assertEqual(self.approve(row)["state"], "uncertain")
            self.search()
        self.assertEqual(len(self.provider.bookings), 2)

    def test_same_request_id_crashed_inquiry_not_replayed(self):
        def die(*args, **kwargs):
            self.provider.queries.append(args)
            raise KeyboardInterrupt()

        self.provider.availability = die
        with self.assertRaises(KeyboardInterrupt):
            self.inquire()
        self.db = self.open()
        self.db.recover()
        self.assertEqual(self.inquire()["state"], "inquiry_uncertain")
        self.assertEqual(len(self.provider.queries), 1)

    def test_cross_device_duplicate_slot_and_racing_submits(self):
        row = self.prepare()
        self.search("other")
        other = self.prepare(device="other")
        started, release = threading.Event(), threading.Event()
        create = self.provider.create

        def blocked(*args, **kwargs):
            started.set()
            if not release.wait(timeout=5):
                raise AssertionError("call did not release")
            return create(*args, **kwargs)

        self.provider.create = blocked
        with ThreadPoolExecutor(2) as executor:
            future = executor.submit(self.approve, row)
            try:
                self.assertTrue(started.wait(timeout=5))
                self.assertEqual(self.approve(row)["state"], "booking_sending")
                with self.assertRaises(LedgerError) as error:
                    self.approve(other, "other")
                self.assertEqual(error.exception.status, 409)
            finally:
                release.set()
            self.assertEqual(future.result()["state"], "booking_pending")
        self.assertEqual(len(self.provider.bookings), 1)

    def test_concurrent_or_interrupted_inquiry_returns_single_merchant_push(self):
        started, release = threading.Event(), threading.Event()
        availability = self.provider.availability

        def blocked(*args, **kwargs):
            started.set()
            if not release.wait(timeout=5):
                raise AssertionError("call did not release")
            return availability(*args, **kwargs)

        self.provider.availability = blocked
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(self.inquire)
            try:
                self.assertTrue(started.wait(timeout=5))
                seen = self.inquire()
                self.assertEqual(seen["state"], "inquiring")
            finally:
                release.set()
            self.assertEqual(future.result()["id"], seen["id"])
        self.assertEqual(len(self.provider.queries), 1)

    def test_expired_or_missing_search_requires_fresh_selection(self):
        self.now += 900
        with self.assertRaises(LedgerError):
            self.inquire()
        self.search()
        self.db = self.open()
        with self.assertRaises(LedgerError):
            self.inquire()
        self.assertFalse(self.provider.queries)

    def test_compact_create_confirmation_needs_matching_detail(self):
        row = self.prepare()
        self.provider.receipt.update(status="confirmed")
        self.assertEqual(self.approve(row)["state"], "booking_pending")
        self.assertEqual(self.status(row)["state"], "uncertain")
        self.provider.receipt.update(
            party_size=2, reservation_time="2030-01-01T09:04:00Z"
        )
        self.assertEqual(self.status(row)["state"], "confirmed")
        self.assertEqual(len(self.provider.bookings), 1)

    def test_validation_failure_cannot_restore_offer_replaced_during_submit(self):
        row = self.prepare()
        started, release = threading.Event(), threading.Event()

        def invalid_phone(*args, **kwargs):
            started.set()
            release.wait(timeout=5)
            raise ProviderError("guest_phone_required")

        self.provider.create = invalid_phone
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.approve, row)
            try:
                self.assertTrue(started.wait(timeout=5))
                self.provider.answer.update(status="unavailable_now")
                self.assertEqual(
                    self.inquire(request_id="b" * 48)["state"], "unavailable"
                )
            finally:
                release.set()
            with self.assertRaises(LedgerError):
                future.result()
        self.assertEqual(self.status(row)["state"], "superseded")

    def test_venue_detail_rejection_blocks_merchant_inquiry(self):
        def excluded(*args, **kwargs):
            raise ProviderError("reservation_not_available")

        self.provider.availability = excluded
        self.assertEqual(self.inquire()["state"], "unverified")
        self.assertFalse(self.provider.bookings)

    def test_configuration_failure_has_actionable_safe_message(self):
        def missing(query):
            raise ProviderError("provider_not_configured")

        self.provider.search = missing
        with self.assertRaises(LedgerError) as missing:
            self.search()
        self.assertEqual(missing.exception.status, 503)
        self.assertIn("API 키", str(missing.exception))


if __name__ == "__main__":
    unittest.main()
