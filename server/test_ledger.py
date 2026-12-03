import base64
import json
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from ledger import APPROVAL_TTL, CHALLENGE_TTL, PAIR_TTL, Ledger, LedgerError


class LedgerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "owner" / "tasks.db"
        self.store = Ledger(self.path)
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        public_key = self.private_key.public_key().public_bytes(serialization.Encoding.DER,
                                                               serialization.PublicFormat.SubjectPublicKeyInfo)
        self.public_key = base64.b64encode(public_key).decode("ascii")
        self.device = self.store.pair(self.store.issue_pair_code(), "아이폰", self.public_key)
        self.mobile = self.store.authenticate(self.device["token"])
        self.second = self.store.authenticate(self.store.create_device("안드로이드")["token"])
        self.discord = self.store.authenticate(self.store.create_device("소유자 DM", "discord")["token"])

    def assert_error(self, status, function, *args, **kwargs):
        with self.assertRaises(LedgerError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.status, status)

    def db_row(self, query, params=()):
        with sqlite3.connect(self.path) as db:
            return db.execute(query, params).fetchone()

    def mock(self, key="payment"):
        return self.store.create(self.mobile, key, "mock_order", "")

    def proof(self, task, who=None):
        nonce = self.store.issue_challenge(who or self.mobile, task["id"], task["version"])["challenge"]
        signature = self.private_key.sign(nonce.encode(), ec.ECDSA(hashes.SHA256()))
        return {"version": task["version"], "signature": base64.b64encode(signature).decode(), "challenge": nonce}

    def test_pair_codes_are_single_use_and_not_stored_in_plaintext(self):
        code = self.store.issue_pair_code()
        self.assert_error(400, self.store.pair, code, "a\nb")
        def pair(_):
            try:
                return self.store.pair(code, "폰")["device_id"]
            except LedgerError as exc:
                return exc.status
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(pair, range(4)))
        self.assertEqual(results.count(403), 3)
        contents = self.path.read_bytes()
        self.assertNotIn(code.encode(), contents)
        self.assertNotIn(self.device["token"].encode(), contents)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_pair_expiry_survives_later_clock_rollback(self):
        code = self.store.issue_pair_code()
        with patch("ledger.time.time", return_value=time.time() + PAIR_TTL + 1):
            self.assert_error(403, self.store.pair, code, "폰")
        self.assert_error(403, self.store.pair, code, "폰")

    def test_request_replay_races_across_devices_and_persists_after_lost_reply(self):
        actors = [self.mobile, self.discord, self.second] * 4
        with ThreadPoolExecutor(6) as pool:
            tasks = list(pool.map(lambda p: self.store.create(p, "same-1", "web_place", "서울역"), actors))
        ids = {task["id"] for task in tasks}
        self.assertEqual(len(ids), 1)
        restarted = Ledger(self.path)
        restarted.recover()
        self.assertEqual(restarted.create(self.second, "same-1", "web_place", "서울역")["id"], ids.pop())
        self.assert_error(409, restarted.create, self.mobile, "same-1", "web_place", "광화문")
        self.assertEqual(len(restarted.list_tasks(self.discord)), 1)

    def test_no_unclassified_task_input_lands_in_db(self):
        secret = "기밀시험값-Q58"
        for kind, place in [(secret, "서울역"), ("web_place", secret), ("mock_order", secret)]:
            self.assert_error(400, self.store.create, self.mobile, "form", kind, place)
        self.assert_error(400, self.store.create, self.mobile, secret, "web_place", "서울역")
        self.assertNotIn(secret.encode(), self.path.read_bytes())
        self.assertEqual([], self.store.list_tasks(self.mobile))

    def test_shops_are_fixed_private_requests_on_the_selected_phone(self):
        for kind, target in (("android_shop", "집 안드로이드"), ("ios_shop", "맥 근처 아이폰")):
            for shop, label in (("toss", "토스쇼핑"), ("coupang", "쿠팡")):
                key = kind + "-" + shop
                receipt = self.store.create(self.discord, key, kind, shop)
                self.assertEqual({"id": receipt["id"], "state": "queued"}, receipt)
                task = self.store.create(self.mobile, key, kind, shop)
                self.assertEqual((target, kind, shop), (task["target"], task["kind"], task["place"]))
                self.assertEqual(label + " 오늘 상품명과 표시 가격 조회", task["summary"])
                self.assertEqual(task, self.store.get(self.second, receipt["id"]))
                self.assert_error(409, self.store.create, self.mobile, key, kind,
                                  "toss" if shop == "coupang" else "coupang")
                self.assert_error(403, self.store.action, self.discord, task["id"], "cancel")
            for invalid in ("서울역", "쿠팡", "Toss", "", None, ["coupang"], {"shop": "toss"}):
                self.assert_error(400, self.store.create, self.mobile, "bad", kind, invalid)
        self.assert_error(400, self.store.create, self.mobile, "bad", "android_place", "toss")
        self.assertTrue(all(set(task) == {"id", "state"} for task in self.store.list_tasks(self.discord)))

    def test_shop_worker_cannot_submit_manual_or_untrusted_evidence(self):
        from executors import android_result, PLACES
        from shopping import ios_shop_handoff, manual_shop_result

        task = self.store.create(self.mobile, "private", "ios_shop", "toss")
        claim = self.store.claim()
        self.assertEqual(task["id"], claim["id"])
        manual = manual_shop_result("toss", [{"name": "면 수건", "price": 12900}])
        canary = "기밀시험값-Q58"
        for outcome in (("succeeded", manual, None), ("needs_user", "", canary),
                        ("needs_user", canary, ios_shop_handoff("toss")[2]),
                        android_result(PLACES["서울역"])):
            self.assert_error(400, self.store.finish, task["id"], claim["version"], *outcome)
        self.assertNotIn(canary.encode(), self.path.read_bytes())
        self.assertTrue(self.store.finish(task["id"], claim["version"], *ios_shop_handoff("toss")))
        paused = self.store.get(self.second, task["id"])
        self.store.action(self.mobile, task["id"], "cancel", paused["version"])
        self.assert_error(409, self.store.report_shop, self.mobile, task["id"], paused["version"],
                          [{"name": "면 수건", "price": 12900}])
        self.assertFalse(self.store.finish(task["id"], claim["version"], *ios_shop_handoff("toss")))
        self.assertEqual({"id": task["id"], "state": "cancelled"}, self.store.get(self.discord, task["id"]))

    def test_map_pause_and_revoked_device_cannot_report_shop_observations(self):
        from executors import ANDROID_BUSY
        items = [{"name": "면 수건", "price": 12900}]
        task = self.store.create(self.mobile, "map", "android_place", "서울역")
        claim = self.store.claim()
        self.store.finish(claim["id"], claim["version"], *ANDROID_BUSY)
        paused = self.store.get(self.mobile, task["id"])
        self.assert_error(409, self.store.report_shop, self.mobile, task["id"], paused["version"], items)
        self.store.revoke(self.second["id"], self.mobile)
        self.assert_error(401, self.store.report_shop, self.second, task["id"], paused["version"], items)

    def test_native_shop_observation_must_match_requested_store_and_stays_private_after_restart(self):
        from shopping import _native_result, manual_shop_result
        items = [{"name": "국산 사과", "price": 8900}]
        task = self.store.create(self.mobile, "read-offers", "android_shop", "coupang")
        claim = self.store.claim()
        success = _native_result("coupang", items)
        for invalid in (_native_result("toss", items), ("succeeded", manual_shop_result("coupang", items), success[2])):
            self.assert_error(400, self.store.finish, task["id"], claim["version"], *invalid)
        self.assertTrue(self.store.finish(task["id"], claim["version"], *success))
        restarted = Ledger(self.path)
        restarted.recover()
        completed = restarted.get(self.second, task["id"])
        self.assertEqual(success, (completed["state"], completed["result"], completed["detail"]))
        self.assertEqual({"id": task["id"], "state": "succeeded"}, restarted.get(self.discord, task["id"]))
        restarted.delete(self.second, task["id"])
        self.assertNotIn("국산 사과".encode(), self.path.read_bytes())
        self.assert_error(410, restarted.create, self.mobile, "read-offers", "android_shop", "coupang")

    def test_device_revocation_checked_inside_every_operation(self):
        task = self.mock()
        proof = self.proof(task)
        self.assertEqual(len(self.store.devices(self.mobile)), 2)
        self.assert_error(404, self.store.revoke, self.discord["id"], self.mobile)
        self.store.revoke(self.mobile["id"], self.second)
        calls = [
            (self.store.authenticate, (self.device["token"],)),
            (self.store.devices, (self.mobile,)),
            (self.store.revoke, (self.second["id"], self.mobile)),
            (self.store.create, (self.mobile, "new", "web_place", "서울역")),
            (self.store.list_tasks, (self.mobile,)),
            (self.store.get, (self.mobile, task["id"])),
            (self.store.delete, (self.mobile, task["id"])),
            (self.store.issue_challenge, (self.mobile, task["id"], task["version"])),
        ]
        for func, args in calls:
            with self.subTest(func=func.__name__):
                self.assert_error(401, func, *args)
        self.assert_error(401, self.store.action, self.mobile, task["id"], "approve", **proof)
        self.assertEqual((0,), self.db_row("SELECT count(*) FROM mock_receipts"))

    def test_discord_sensitive_field_projection_on_every_response(self):
        task = self.store.create(self.discord, "sensitive", "mock_order", "")
        expected = {"id": task["id"], "state": "needs_approval"}
        for view in (task, self.store.get(self.discord, task["id"]), self.store.list_tasks(self.discord)[0],
                     self.store.create(self.discord, "sensitive", "mock_order", "")):
            self.assertEqual(expected, view)
        for action in ["approve", "cancel", "reject", "resume"]:
            self.assert_error(403, self.store.action, self.discord, task["id"], action, 1)
        self.assert_error(403, self.store.issue_challenge, self.discord, task["id"], 1)
        self.assert_error(403, self.store.delete, self.discord, task["id"])
        self.assert_error(401, self.store.get, {"id": self.discord["id"], "role": "mobile"}, task["id"])
        self.store.action(self.mobile, task["id"], "reject", 1)
        self.assertEqual({"id": task["id"], "state": "cancelled"}, self.store.get(self.discord, task["id"]))

    def test_no_approval_without_valid_registered_device_task_version_and_signature(self):
        one, two = self.mock(), self.mock("other")
        proof = self.proof(one)
        self.assert_error(403, self.store.issue_challenge, self.second, one["id"], one["version"])
        self.assert_error(403, self.store.action, self.second, one["id"], "approve", **proof)
        self.assert_error(403, self.store.action, self.mobile, two["id"], "approve", **proof)
        for invalid in ("", {}, "ZmFrZQ=="):
            self.assert_error(403, self.store.action, self.mobile, one["id"], "approve",
                              **dict(proof, signature=invalid))
        self.assert_error(409, self.store.action, self.mobile, one["id"], "approve", **dict(proof, version=2))
        self.assert_error(409, self.store.action, self.mobile, one["id"], "approve", **dict(proof, version=True))
        self.proof(one)  # Issuing a new challenge invalidates the prior one.
        self.assert_error(403, self.store.action, self.mobile, one["id"], "approve", **proof)
        self.assertEqual((0,), self.db_row("SELECT count(*) FROM mock_receipts"))

    def test_mock_approval_after_restart_is_atomic_under_concurrent_retries(self):
        task = self.mock()
        proof = self.proof(task)
        self.store = Ledger(self.path)
        self.store.recover()
        self.assertEqual(self.store.get(self.mobile, task["id"])["approval"], task["approval"])
        def approve(_):
            try:
                return self.store.action(self.mobile, task["id"], "approve", **proof)["state"]
            except LedgerError as exc:
                return exc.status
        with ThreadPoolExecutor(6) as pool:
            states = list(pool.map(approve, range(12)))
        self.assertEqual(states.count("succeeded"), 1)
        self.assertEqual(states.count(409), 11)
        self.assertEqual((1,), self.db_row("SELECT count(*) FROM mock_receipts"))
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.get(self.discord, task["id"]), {"id": task["id"], "state": "succeeded"})
        self.assertIn("로컬 시험 영수증", self.store.get(self.mobile, task["id"])["result"])
        self.assert_error(409, self.store.action, self.mobile, task["id"], "cancel")

    def test_order_and_challenge_expiry_require_fresh_intent(self):
        now = time.time()
        task = self.mock()
        proof = self.proof(task)
        with patch("ledger.time.time", return_value=now + CHALLENGE_TTL + 2):
            self.assert_error(409, self.store.action, self.mobile, task["id"], "approve", **proof)
        self.assert_error(403, self.store.action, self.mobile, task["id"], "approve", **proof)
        fresh = self.proof(task)
        with patch("ledger.time.time", return_value=now + APPROVAL_TTL + 2):
            self.assert_error(409, self.store.action, self.mobile, task["id"], "approve", **fresh)
        self.assertEqual("failed", self.store.get(self.mobile, task["id"])["state"])
        self.assertIsNone(self.store.get(self.mobile, task["id"])["approval"])
        self.assertEqual((0,), self.db_row("SELECT count(*) FROM mock_receipts"))

    def test_changed_terms_and_rejection_block_execution(self):
        task = self.mock()
        proof = self.proof(task)
        terms = json.loads(self.db_row("SELECT terms FROM tasks")[0])
        terms["amount"] *= 10
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE tasks SET terms=? WHERE id=?", (json.dumps(terms), task["id"]))
        self.assert_error(409, self.store.action, self.mobile, task["id"], "approve", **proof)
        self.assert_error(409, self.store.issue_challenge, self.mobile, task["id"], task["version"])
        self.assertEqual("cancelled", self.store.action(self.mobile, task["id"], "reject", 1)["state"])
        self.assert_error(409, self.store.action, self.mobile, task["id"], "approve", **proof)
        self.assert_error(409, self.store.action, self.mobile, task["id"], "resume")
        self.assertEqual((0,), self.db_row("SELECT count(*) FROM mock_receipts"))

    def test_cancel_race_leaves_exactly_one_consistent_outcome(self):
        task = self.mock()
        proof = self.proof(task)
        def act(name):
            try:
                kwargs = proof if name == "approve" else {"version": 1}
                return self.store.action(self.mobile, task["id"], name, **kwargs)["state"]
            except LedgerError as exc:
                return exc.status
        with ThreadPoolExecutor(2) as pool:
            states = list(pool.map(act, ["approve", "cancel"]))
        self.assertIn(409, states)
        state = self.store.get(self.mobile, task["id"])["state"]
        self.assertIn(state, ("succeeded", "cancelled"))
        self.assertEqual((int(state == "succeeded"),), self.db_row("SELECT count(*) FROM mock_receipts"))

    def test_interrupted_mock_confirmation_reconciles_only_existing_receipts(self):
        for receipt_remains in (True, False):
            with self.subTest(receipt_remains=receipt_remains):
                task = self.mock(str(receipt_remains))
                proof = self.proof(task)
                # Simulate loss of process after atomic local submission, before result confirmation.
                with patch.object(self.store, "_reconcile_mock", side_effect=ConnectionError):
                    with self.assertRaises(ConnectionError):
                        self.store.action(self.mobile, task["id"], "approve", **proof)
                self.assertEqual("uncertain", self.store.get(self.mobile, task["id"])["state"])
                if not receipt_remains:
                    with sqlite3.connect(self.path) as db:
                        db.execute("DELETE FROM mock_receipts WHERE task_id=?", (task["id"],))
                self.store = Ledger(self.path)
                for _ in range(2):
                    self.store.recover()
                    self.assertIsNone(self.store.claim())
                expected = "succeeded" if receipt_remains else "uncertain"
                self.assertEqual(expected, self.store.get(self.mobile, task["id"])["state"])
                self.assert_error(409, self.store.action, self.mobile, task["id"], "approve", **proof)
                if not receipt_remains:
                    for action in ("cancel", "resume"):
                        self.assert_error(409, self.store.action, self.mobile, task["id"], action)
                    self.assert_error(409, self.store.delete, self.mobile, task["id"])
                self.assertEqual((int(receipt_remains),), self.db_row(
                    "SELECT count(*) FROM mock_receipts WHERE task_id=?", (task["id"],)))

    def test_stale_worker_cannot_overwrite_cancel_or_recovery(self):
        one = self.store.create(self.mobile, "first", "android_place", "서울역")
        self.store.create(self.mobile, "second", "ios_place", "서울역")
        with ThreadPoolExecutor(4) as pool:
            claims = [v for v in pool.map(lambda _: self.store.claim(), range(4)) if v]
        self.assertEqual([one["id"]], [v["id"] for v in claims])
        claim = claims[0]
        self.assertTrue(self.store.is_current(claim["id"], claim["version"]))
        self.assert_error(409, self.store.delete, self.mobile, one["id"])
        self.store.recover()
        paused = self.store.get(self.second, one["id"])
        self.assertEqual(paused["state"], "needs_user")
        self.assertEqual("집 안드로이드", paused["target"])
        self.assertFalse(self.store.is_current(claim["id"], claim["version"]))
        self.assertFalse(self.store.finish(claim["id"], claim["version"], "succeeded", "stale"))
        resumed = self.store.action(self.second, one["id"], "resume", paused["version"])
        self.assertEqual("queued", resumed["state"])
        new = self.store.claim()
        self.assertGreater(new["version"], claim["version"])
        self.assert_error(409, self.store.action, self.mobile, one["id"], "cancel", claim["version"])
        self.store.action(self.mobile, one["id"], "cancel", new["version"])
        self.assertFalse(self.store.finish(new["id"], new["version"], "failed"))
        self.assertIsNotNone(self.store.claim())

    def test_only_marked_android_task_requests_a_local_handoff_check(self):
        from executors import ANDROID_BUSY, ANDROID_HANDOFF, MAP_PRIVATE
        from shopping import PRIVATE, ios_shop_handoff
        for kind, place, outcomes in (
            ("android_place", "서울역", (ANDROID_BUSY, MAP_PRIVATE, ANDROID_HANDOFF)),
            ("android_shop", "coupang", (PRIVATE, ANDROID_HANDOFF)),
            ("ios_shop", "toss", (ios_shop_handoff("toss"),)),
        ):
            for i, outcome in enumerate(outcomes):
                job = self.store.create(self.mobile, f"{kind}-{i}", kind, place)
                claim = self.store.claim()
                self.assertTrue(self.store.finish(job["id"], claim["version"], *outcome))
                view = self.store.get(self.mobile, job["id"])
                self.assertEqual(view.get("handoff"), "android_home_on_target" if outcome == ANDROID_HANDOFF else None)
                self.assertEqual(view, self.store.get(self.second, job["id"]))
                self.assertNotIn("handoff", self.store.get(self.discord, job["id"]))

    def test_resume_from_another_device_requires_the_displayed_pause_version(self):
        from executors import ANDROID_BUSY
        task = self.store.create(self.mobile, "home-resume", "android_place", "서울역")
        def pause():
            claim = self.store.claim()
            self.assertTrue(self.store.finish(task["id"], claim["version"], *ANDROID_BUSY))
            return self.store.get(self.mobile, task["id"])["version"]
        first = pause()
        self.store.action(self.second, task["id"], "resume", first)
        second = pause()
        for invalid in (None, first, str(second), True):
            self.assert_error(409, self.store.action, self.mobile, task["id"], "resume", invalid)
            self.assertIsNone(self.store.claim())
        self.assertEqual("queued", self.store.action(self.mobile, task["id"], "resume", second)["state"])

    def test_rail_request_freezes_next_korean_morning_across_midnight_and_retries(self):
        early = datetime.fromisoformat("2026-11-25T14:59:59+00:00").timestamp()
        with patch("ledger.time.time", return_value=early):
            first = self.store.create(self.discord, "rail", "web_rail", "")
        self.assertEqual("2026-11-26", first["place"])
        self.assertIn("서울역 → 부산역", first["summary"])
        with patch("ledger.time.time", return_value=early + 1):
            replay = Ledger(self.path).create(self.mobile, "rail", "web_rail", "")
            second = self.store.create(self.mobile, "rail-2", "web_rail", "")
        self.assertEqual(first, replay)
        self.assertEqual("2026-11-27", second["place"])
        self.assert_error(400, self.store.create, self.mobile, "rail", "web_rail", "2030-01-01")

    def test_public_evidence_must_match_claimed_place_and_zero_train_result_date(self):
        from executors import PLACES, web_result
        from railway import timetable
        self.store.create(self.mobile, "place", "web_place", "부산역")
        claim = self.store.claim()
        self.assert_error(400, self.store.finish, claim["id"], claim["version"], *web_result(PLACES["서울역"]))
        self.assertTrue(self.store.finish(claim["id"], claim["version"], *web_result(PLACES["부산역"])))
        self.assertIn(PLACES["부산역"].url, self.store.get(self.discord, claim["id"])["result"])
        rail = self.store.create(self.mobile, "rail", "web_rail", "")
        claim = self.store.claim()
        day = datetime.strptime(rail["place"], "%Y-%m-%d").date()
        empty_page = {"header": {"resultCode": "00"}, "body": {"totalCount": 0}}
        zero_result = timetable(day, empty_page)
        self.assert_error(400, self.store.finish, claim["id"], claim["version"], "succeeded", "")
        self.assert_error(400, self.store.finish, claim["id"], claim["version"], "succeeded",
                          zero_result.replace(rail["place"], "1999-01-01"))
        self.assertTrue(self.store.finish(claim["id"], claim["version"], "succeeded", zero_result))
        self.assertIn("0건", self.store.get(self.discord, claim["id"])["result"])

    def test_failed_work_remains_failed_and_untrusted_result_is_refused(self):
        self.store.create(self.mobile, "read", "web_place", "서울역")
        task = self.store.claim()
        self.assert_error(400, self.store.finish, task["id"], task["version"], "succeeded", "기밀시험값-Q58")
        self.assertNotIn("기밀시험값-Q58".encode(), self.path.read_bytes())
        self.assertTrue(self.store.finish(task["id"], task["version"], "failed", None, "조회 결과를 확인할 수 없습니다."))
        self.assertFalse(self.store.finish(task["id"], task["version"], "failed"))
        self.assertEqual("failed", self.store.get(self.mobile, task["id"])["state"])

    def test_delete_erases_result_and_receipt_but_never_reuses_request(self):
        task = self.mock()
        confirmed = self.store.action(self.mobile, task["id"], "approve", **self.proof(task))
        receipt = confirmed["result"]
        self.store.delete(self.second, task["id"])
        self.assertNotIn(receipt.encode(), self.path.read_bytes())
        self.assertEqual([], self.store.list_tasks(self.mobile))
        self.assert_error(404, self.store.get, self.mobile, task["id"])
        self.assertEqual((0,), self.db_row("SELECT count(*) FROM mock_receipts"))
        self.assertEqual((1,), self.db_row("SELECT count(*) FROM requests"))
        restarted = Ledger(self.path)
        self.assert_error(410, restarted.create, self.second, "payment", "mock_order", "")
        self.assertIsNone(restarted.claim())


if __name__ == "__main__":
    unittest.main()
