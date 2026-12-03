import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path

from creative_mail import CreativeMail
from ledger import LedgerError


class CreativeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "entry.sqlite"
        self.deliveries = []
        self.store = CreativeMail(self.db, composer=self.compose)
        self.run_action("list")
        for name in ("final.png", "consent.pdf"):
            (self.store.inbox / name).write_bytes(name.encode())
        files = self.run_action("list")["files"]
        self.body = {
            "request_id": "a" * 48,
            "organizer": "Fixture Arts",
            "notice": "https://arts.example.org/calls/7",
            "recipient": "entries@arts.example.org",
            "subject": "Poster entry",
            "message": "Please find my entry attached.",
            "closes_at": "2099-12-01T17:00:00+09:00",
            "required_docs": "Signed consent",
            "verified": True,
            "files": [
                dict(next(f for f in files if f["name"] == name), role=role)
                for name, role in [
                    ("final.png", "artwork"),
                    ("consent.pdf", "document"),
                ]
            ],
        }

    def run_action(self, action, body=None, device="phone"):
        return self.store.run(action, body or {}, device)

    def compose(self, payload, paths):
        self.deliveries.append(
            (payload["recipient"], [(p.name, p.read_bytes()) for p in paths])
        )

    def test_selected_bytes_and_device_records_survive_retry_restart(self):
        first = self.run_action("compose", self.body)
        self.assertEqual(first["state"], "draft")
        self.assertEqual(
            self.deliveries,
            [
                (
                    "entries@arts.example.org",
                    [("final.png", b"final.png"), ("consent.pdf", b"consent.pdf")],
                )
            ],
        )
        self.store = CreativeMail(self.db, composer=self.compose)
        self.assertEqual(self.run_action("compose", self.body), first)
        self.assertEqual(self.run_action("list", device="other")["entries"], [])
        self.assertEqual(len(self.deliveries), 1)
        with self.assertRaises(LedgerError):
            self.run_action("compose", dict(self.body, subject="Other"))

        # Transport success is owner-observed. Receipt needs independent organizer evidence.
        def record(state, evidence, device="phone"):
            return self.run_action(
                "record",
                {"id": first["id"], "state": state, "evidence": evidence},
                device,
            )

        for state, evidence, device in [
            ("received", "receipt", "phone"),
            ("sent", "", "phone"),
            ("sent", "outbox", "other"),
        ]:
            with self.assertRaises(LedgerError):
                record(state, evidence, device)
        sent = record("sent", "Sent mailbox 12:34")
        self.assertEqual(sent["state"], "sent")
        receipt = record("received", "Organizer accepted, ref AB-21")
        self.assertEqual(receipt["sent_evidence"], "Sent mailbox 12:34")
        self.assertEqual(receipt["receipt_evidence"], "Organizer accepted, ref AB-21")
        self.assertEqual(self.run_action("list")["entries"], [receipt])

    def test_stale_file_or_missing_requirement_does_not_compose(self):
        for change in [
            {"verified": False},
            {"recipient": "to@org.example\nbcc: x@other.example"},
            {"notice": "https://org.example@unrelated.example/call"},
            {"closes_at": "2000-01-01T00:00:00Z"},
            {"files": self.body["files"][:1]},
            {"files": self.body["files"][1:]},
            {
                "files": [
                    dict(self.body["files"][0], name="../outside.pdf"),
                    self.body["files"][1],
                ]
            },
        ]:
            with self.subTest(change=change), self.assertRaises(LedgerError):
                self.run_action("compose", dict(self.body, **change))
        (self.store.inbox / "final.png").write_bytes(b"edited since review")
        with self.assertRaises(LedgerError):
            self.run_action("compose", self.body)
        self.assertFalse(self.deliveries)

    def test_curated_call_marks_date_only_blocks_AI_ineligible_and_requires_last_day_confirmation(
        self,
    ):
        self.store = CreativeMail(
            self.db,
            composer=self.compose,
            clock=lambda: datetime(2026, 12, 4, 0, tzinfo=UTC),
        )
        body = {
            **self.body,
            "organizer": "(사)춘천마임축제",
            "notice": "https://www.mimefestival.com/library/contestView?no=1249",
            "recipient": "pr@mimefestival.com",
            "subject": "[2027_춘천마임축제_메인포스터_김하나]",
            "closes_at": "2026-12-04",
            "eligible": True,
            "deadline_confirmed": True,
        }
        for changes in (
            {"eligible": False},
            {"deadline_confirmed": False},
            {"recipient": "mimefestival@mimefestival.com"},
            {"subject": "[2027_춘천마임축제_메인포스터_참가자명]"},
            {"closes_at": "2099-01-01T13:30:00Z"},
        ):
            with self.subTest(changes=changes), self.assertRaises(LedgerError):
                self.run_action("compose", body | changes)
        self.assertEqual(self.run_action("compose", body)["closes_at"], "2026-12-04")
        self.store = CreativeMail(
            self.db,
            composer=self.compose,
            clock=lambda: datetime(2026, 12, 4, 15, tzinfo=UTC),
        )
        with self.assertRaises(LedgerError):
            self.run_action(
                "compose", body | {"request_id": "b" * 48, "message": "새 출품"}
            )

    def test_inbox_does_not_expose_unselected_directories_links_or_secrets(self):
        (self.store.inbox / "linked.pdf").symlink_to(self.db)
        (self.store.inbox / ".token.png").write_bytes(b"hide")
        (self.store.inbox / "project.pdf").mkdir()
        self.assertEqual(
            sorted(f["name"] for f in self.run_action("list")["files"]),
            ["consent.pdf", "final.png"],
        )

    def test_failed_mail_result_survives_restart_and_does_not_replay(self):
        def lost(*_args):
            raise TimeoutError()

        self.store = CreativeMail(self.db, composer=lost)
        self.assertEqual(self.run_action("compose", self.body)["state"], "check_mail")
        self.store = CreativeMail(self.db, composer=self.compose)
        self.assertEqual(self.run_action("compose", self.body)["state"], "check_mail")
        self.assertFalse(self.deliveries)

    def test_two_overlapping_requests_open_only_one_draft(self):
        started, finish = threading.Event(), threading.Event()

        def slow(payload, paths):
            started.set()
            self.assertTrue(finish.wait(3))
            self.compose(payload, paths)

        self.store = CreativeMail(self.db, composer=slow)
        thread = threading.Thread(target=lambda: self.run_action("compose", self.body))
        thread.start()
        try:
            self.assertTrue(started.wait(3))
            self.assertEqual(
                self.run_action("compose", self.body)["state"], "check_mail"
            )
        finally:
            finish.set()
            thread.join(3)
        self.assertEqual(len(self.deliveries), 1)
