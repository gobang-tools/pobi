import hashlib
import importlib.util
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from ledger import LedgerError

try:
    import dacon_submission as dacon
except ModuleNotFoundError as exc:
    if exc.name != "dacon_submission":
        raise
    dacon = None


class SubmissionsTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(dacon, "DACON submission backend not implemented")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "dacon"
        self.calls = []
        self.result = {"isSubmitted": True, "detail": "Success"}

        def upload(review, path, token):
            self.calls.append((review.copy(), path.name, path.read_bytes(), token))
            return self.result

        self.db = dacon.DaconSubmissions(
            self.root, transport=upload, token_reader=lambda: "fake-private"
        )
        self.inbox = self.root / "inbox"
        (self.inbox / "final.csv").write_bytes(b"id,y\n1,4\n")
        self.body = {
            "contest_id": "236111",
            "team": "우리 팀",
            "kind": "file",
            "filename": "final.csv",
        }

    def prepare(self, **changes):
        return self.db.run("prepare", self.body | changes, "phone-a")

    def submit(self, row, device="phone-a", **changes):
        body = {"id": row["id"], "sha256": row["sha256"], "approved": True} | changes
        return self.db.run("submit", body, device)

    def test_only_reviewed_bytes_and_basename_are_sent_once(self):
        row = self.prepare()
        self.assertEqual(row["sha256"], hashlib.sha256(b"id,y\n1,4\n").hexdigest())
        self.assertEqual(row["state"], "prepared")
        (self.inbox / "final.csv").write_bytes(b"new")
        self.assertEqual(self.submit(row)["state"], "submitted")
        self.assertEqual(self.submit(row)["state"], "submitted")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(
            self.calls[0][1:], ("final.csv", b"id,y\n1,4\n", "fake-private")
        )
        self.assertEqual(
            [self.calls[0][0][k] for k in ("contest_id", "team", "kind")],
            ["236111", "우리 팀", "file"],
        )
        history = self.db.run("history", {}, "phone-a")["submissions"]
        self.assertEqual([r["id"] for r in history], [row["id"]])
        self.assertNotIn("fake-private", str(history))

    def test_unauthorized_or_wrong_digest_never_sends(self):
        row = self.prepare()
        for args in (
            {"device": "phone-b"},
            {"approved": False},
            {"approved": 1},
            {"sha256": "0" * 64},
        ):
            with self.subTest(args=args), self.assertRaises(LedgerError):
                self.submit(row, **args)
        self.assertEqual(self.db.run("history", {}, "phone-b"), {"submissions": []})
        self.assertFalse(self.calls)

    def test_inbox_ignores_unsafe_files_and_never_follows_links(self):
        (self.root / "secret").write_bytes(b"private")
        (self.inbox / "link.csv").symlink_to(self.root / "secret")
        os.link(self.root / "secret", self.inbox / "double.csv")
        (self.inbox / ".hidden").write_bytes(b"hidden")
        (self.inbox / "sub").mkdir()
        (self.inbox / "zero.csv").touch()
        os.mkfifo(self.inbox / "pipe")
        files = self.db.run("files", {}, "phone-a")
        self.assertEqual(files["files"], [{"name": "final.csv", "size": 9}])
        for name in [
            "../secret",
            str(self.root / "secret"),
            "sub/other",
            "link.csv",
            "double.csv",
            ".hidden",
            "pipe",
            "zero.csv",
            "sub",
        ]:
            with self.subTest(name=name), self.assertRaises(LedgerError):
                self.prepare(filename=name)

    def test_inbox_symlink_replacement_fails_closed(self):
        before = self.root / "old"
        self.inbox.rename(before)
        self.inbox.symlink_to(before, target_is_directory=True)
        with self.assertRaises(LedgerError):
            self.prepare()

    def test_request_cannot_supply_a_token_endpoint_or_an_unreviewed_team(self):
        for key in ("token", "url"):
            with self.assertRaises(LedgerError):
                self.prepare(**{key: "untrusted"})
        row = self.prepare()
        with self.assertRaises(LedgerError):
            self.submit(row, team="another")
        self.assertFalse(self.calls)

    def test_dacon_code_filename_rules_and_destination_fields(self):
        for name in ("long" * 8 + ".zip", "bad name.zip", "한글.zip", "final.csv"):
            (self.inbox / name).write_bytes(b"bytes")
            with self.assertRaises(LedgerError):
                self.prepare(kind="code", filename=name)
        for changes in [
            {"contest_id": "https://example.org"},
            {"team": "bot\nname"},
            {"kind": "shell"},
        ]:
            with self.assertRaises(LedgerError):
                self.prepare(**changes)
        (self.inbox / "model_v2.zip").write_bytes(b"zip bytes")
        self.assertEqual(
            self.submit(self.prepare(kind="code", filename="model_v2.zip"))["state"],
            "submitted",
        )
        self.assertEqual(self.calls[0][0]["kind"], "code")

    def test_duplicate_prepare_and_concurrent_consent_do_not_duplicate_upload(self):
        row = self.prepare()
        self.assertEqual(self.prepare()["id"], row["id"])
        started = threading.Event()
        release = threading.Event()

        def upload(review, path, token):
            self.calls.append(path.read_bytes())
            started.set()
            release.wait(3)
            return self.result

        self.db.transport = upload
        with ThreadPoolExecutor(max_workers=2) as ex:
            pending = ex.submit(self.submit, row)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(self.submit(row)["state"], "sending")
            finally:
                release.set()
            self.assertEqual(pending.result()["state"], "submitted")
        self.assertEqual(len(self.calls), 1)

    def test_same_content_cannot_be_resent_from_another_review_or_paired_device(self):
        a = self.prepare()
        b = self.db.run("prepare", self.body, "phone-b")
        (self.inbox / "other.csv").write_bytes((self.inbox / "final.csv").read_bytes())
        c = self.prepare(filename="other.csv")
        self.assertEqual(self.submit(a)["state"], "submitted")
        for row, device in [(b, "phone-b"), (c, "phone-a")]:
            with self.assertRaises(LedgerError):
                self.submit(row, device=device)
        self.assertEqual(len(self.calls), 1)

    def test_tampered_review_never_sends_and_same_source_can_prepare_again(self):
        row = self.prepare()
        staged = self.root / "reviews" / row["id"] / row["filename"]
        staged.chmod(0o600)
        staged.write_bytes(b"different")
        with self.assertRaises(LedgerError):
            self.submit(row)
        self.assertFalse(self.calls)
        self.assertEqual(self.submit(self.prepare())["state"], "submitted")

    def test_retains_history_without_archiving_private_payload_after_submission(self):
        self.assertEqual(self.submit(self.prepare())["state"], "submitted")
        self.assertEqual(list((self.root / "reviews").rglob("final.csv")), [])
        self.assertTrue((self.inbox / "final.csv").exists())

    def test_recovery_never_removes_files_through_a_replaced_review_directory(self):
        row = self.prepare()
        self.submit(row)
        other = self.root / "other"
        other.mkdir()
        protected = other / "final.csv"
        protected.write_text("preserve")
        (self.root / "reviews" / row["id"]).symlink_to(other, target_is_directory=True)
        self.db.recover()
        self.assertEqual(protected.read_text(), "preserve")

    def test_missing_token_is_retryable_setup_not_external_attempt(self):
        row = self.prepare()
        self.db.token_reader = lambda: None
        with self.assertRaises(LedgerError):
            self.submit(row)
        self.assertFalse(self.calls)
        self.db.token_reader = lambda: "token"
        self.assertEqual(self.submit(row)["state"], "submitted")

    def test_missing_wheel_is_a_retryable_setup_failure(self):
        def missing(*args):
            raise dacon.SetupRequired()

        row = self.prepare()
        self.db.transport = missing
        with self.assertRaises(LedgerError):
            self.submit(row)
        self.assertEqual(self.prepare()["state"], "prepared")

    def test_interrupted_send_recovers_without_replay(self):
        def crash(*args):
            raise KeyboardInterrupt()

        self.db.transport = crash
        row = self.prepare()
        with self.assertRaises(KeyboardInterrupt):
            self.submit(row)
        self.db = dacon.DaconSubmissions(
            self.root,
            transport=lambda *a: self.fail("replayed"),
            token_reader=lambda: "token",
        )
        self.db.recover()
        self.assertEqual(self.submit(row)["state"], "uncertain")
        self.assertEqual(self.prepare()["id"], row["id"])

    def test_sdk_transport_errors_never_become_rejection_or_disclose_tokens(self):
        for i, outcome in enumerate(
            (
                None,
                {},
                {"isSubmitted": 1},
                {
                    "isSubmitted": False,
                    "detail": "exception occurs. 예외가 발생했습니다: fake-private",
                },
                TimeoutError("fake-private"),
            )
        ):

            def upload(*args, outcome=outcome):
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

            self.db.transport = upload
            row = self.prepare(team=str(i))
            completed = self.submit(row)
            self.assertEqual(completed["state"], "uncertain")
            self.assertNotIn("fake-private", str(completed))
            self.assertEqual(self.submit(row), completed)

    def test_explicit_refusal_is_distinct_from_unknown_and_can_review_again(self):
        self.result = {"isSubmitted": False, "detail": "일일 제출 횟수 초과"}
        first = self.prepare()
        self.assertEqual(self.submit(first)["state"], "rejected")
        second = self.prepare()
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(self.submit(first)["state"], "rejected")
        self.assertEqual(len(self.calls), 1)

    @unittest.skipUnless(
        importlib.util.find_spec("dacon_submit_api"),
        "official SDK not installed in this interpreter",
    )
    def test_official_file_and_code_functions_consume_approved_data_without_network(
        self,
    ):
        # Exercise the installed SDK and worker in separate real interpreters.
        # Replace only SDK network I/O; reject every unexpected socket connection.
        boundary = """
import socket
import requests
from tusclient import client
from pathlib import Path
def blocked(*args, **kwargs):
    raise AssertionError('unexpected socket connection')
socket.socket.connect = blocked
class Response:
    text = 'data'
    url = 'https://example.invalid/files'
    status_code = 200
    def __init__(self, data):
        self.data = data
    def json(self):
        return self.data
def post(url, *, data, files=None, timeout=None):
    if files:
        assert files['file'].read() == b'id,y\\n1,4\\n'
        assert (data['file_name'], data['api_token'], data['team_name'], data['cpt_id']) == ('final.csv','fake-private','우리 팀','236111')
        return Response({'message':'ok'})
    assert (data['apiToken'],data['teamName'],data['cptId']) == ('fake-private','우리 팀','236111')
    if 'dusFileId' not in data:
        return Response({'quota':1, 'upload_filesize_limit':80})
    assert data['fileName'] == 'model.zip' and data['dusFileId'] == 'test-only'
    return Response({'message':'ok'})
requests.post = post
def reply(self, method, url, **kw):
    response = Response({'dus_file_id':'test-only'})
    for hook in kw['hooks']['response']:
        hook(response)
    return response
requests.Session.request = reply
class FakeTus:
    def __init__(self, url, headers):
        assert headers['X-Api-Token'] == 'fake-private'
    def uploader(self, file_path, **kw):
        assert Path(file_path).read_bytes() == b'zip'
        self.offset = 3
        return self
    def upload(self):
        requests.Session().request('POST', 'https://example.invalid/files')
    def get_offset(self):
        return 3
client.TusClient = FakeTus
"""
        self.db.transport = dacon.sdk_transport
        (self.inbox / "model.zip").write_bytes(b"zip")
        with patch.object(dacon, "_WORKER", boundary + dacon._WORKER):
            self.assertEqual(self.submit(self.prepare())["state"], "submitted")
            self.assertEqual(
                self.submit(self.prepare(kind="code", filename="model.zip"))["state"],
                "submitted",
            )
        # A malformed response after the final upload has no rejection evidence.
        for team, reply, http in [
            ("응답누락", None, 200),
            ("오류메시지", "upstream_error", 200),
            ("오류상태", "ok", 503),
        ]:
            malformed = (
                boundary.replace("'우리 팀'", repr(team))
                .replace(
                    "return Response({'message':'ok'})",
                    f"return Response({{'message':{reply!r}}})",
                )
                .replace("status_code = 200", f"status_code = {http}")
            )
            with (
                self.subTest(team=team),
                patch.object(dacon, "_WORKER", malformed + dacon._WORKER),
            ):
                pending = self.prepare(kind="code", filename="model.zip", team=team)
                self.assertEqual(self.submit(pending)["state"], "uncertain")
                self.assertEqual(
                    self.prepare(kind="code", filename="model.zip", team=team)["id"],
                    pending["id"],
                )


if __name__ == "__main__":
    unittest.main()
