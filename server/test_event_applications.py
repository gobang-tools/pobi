import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from event_applications import Applications
from ledger import LedgerError


class Browser:
    class NeedsUser(Exception):
        pass

    def __init__(self):
        self.signature = 'filled form 1'
        self.dispatched = 0

    def open_form(self, event):
        pass

    def observe(self, event):
        return {"fingerprint": self.signature, "summary": "직접 작성한 신청서"}

    def submit(self, event, signature):
        if signature != self.signature:
            return {"state": "needs_user", "detail": "내용 변경"}
        self.dispatched += 1
        return {"state": "confirmed", "detail": "접수 확인"}


class EventFlow(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 1796000000
        self.browser = Browser()
        self.store = Applications(Path(folder.name) / "events", browser=self.browser, clock=lambda: self.now)
        self.key = "kdca-health-talk-2026"

    def preview(self):
        return self.store.run("prepare", {"id": self.key}, "phone")["fingerprint"]

    def grant(self, token, delay=0):
        return {"id": self.key, "approved": True, "fingerprint": token,
                "due_at": datetime.fromtimestamp(self.now + delay, UTC).isoformat()}

    def authorize(self, body, who="phone"):
        return self.store.run("authorize", body, who)

    def test_once_under_threads_and_retries(self):
        grant = self.grant(self.preview(), 20)
        self.assertEqual(self.authorize(grant), self.authorize(grant))
        self.assertFalse(self.store.dispatch_one(lambda _: True))
        self.now += 21
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(lambda _: self.store.dispatch_one(lambda _: True), range(4))), 1)
        self.assertEqual(self.browser.dispatched, 1)
        self.assertEqual(self.authorize(grant)["state"], "confirmed")
        with self.assertRaises(LedgerError):
            self.preview()

    def test_only_device_and_fresh_explicit_review(self):
        grant = self.grant(self.preview())
        for bad in [dict(grant, approved=False), dict(grant, id="not-an-event"),
                    dict(grant, fingerprint="0"*64), dict(grant, due_at="2026-12-01")]:
            with self.assertRaises(LedgerError):
                self.authorize(bad)
        with self.assertRaises(LedgerError):
            self.authorize(grant, "other")
        self.now += 601
        with self.assertRaises(LedgerError):
            self.authorize(grant)
        self.assertFalse(self.store.dispatch_one(lambda _: True))

    def test_cancel_changed_form_revoked_device_and_missed_time(self):
        grant = self.grant(self.preview())
        self.authorize(grant)
        self.store.run("cancel", {"id": self.key}, "phone")
        self.assertEqual(self.authorize(grant)["state"], "cancelled")
        self.assertFalse(self.store.dispatch_one(lambda _: True))
        self.authorize(self.grant(self.preview()))
        self.browser.signature = "different"
        self.store.dispatch_one(lambda _: True)
        self.assertEqual(self.store.list()["events"][0]["application"]["state"], "needs_user")
        self.authorize(self.grant(self.preview()))
        self.store.dispatch_one(lambda _: False)
        self.authorize(self.grant(self.preview()))
        self.now += 301
        self.store.dispatch_one(lambda _: True)
        self.assertEqual(self.browser.dispatched, 0)

    def test_contact_lost_and_restart_cannot_replay(self):
        self.authorize(self.grant(self.preview()))
        def lost(*args):
            self.browser.dispatched += 1
            raise TimeoutError()
        self.browser.submit = lost
        self.store.dispatch_one(lambda _: True)
        self.assertEqual(self.store.list()["events"][0]["application"]["state"], "unknown")
        with self.store._db() as db:
            db.execute("UPDATE entries SET state='submitting'")
        self.store.recover()
        self.assertFalse(self.store.dispatch_one(lambda _: True))
        with self.assertRaises(LedgerError):
            self.preview()
        self.assertEqual(self.browser.dispatched, 1)

    def test_manual_and_closed_forms_and_no_private_data_in_list(self):
        with self.assertRaises(LedgerError):
            self.store.run("prepare", {"id":"seoul-future-sports-202612"}, "phone")
        grant = self.grant(self.preview())
        self.authorize(grant)
        self.now = 1900000000
        self.store.dispatch_one(lambda _: True)
        records = self.store.list()["events"]
        self.assertEqual(len(records), 1)
        self.assertNotIn(grant["fingerprint"], str(records))
        self.assertNotIn(self.browser.signature, str(records))
        self.assertEqual(self.browser.dispatched, 0)
