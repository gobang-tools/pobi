"""Owner-reviewed one-shot applications. The browser keeps the answers."""
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from event_catalog import EVENTS
from event_discovery import discover
from ledger import LedgerError
from repurchase_store import prepare_private_file


def _timestamp(value):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None:
            return moment.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    raise LedgerError(400, "시간대가 포함된 제출 시각을 선택해 주세요.")


def _status(row):
    return {"state": row["state"], "due_at": datetime.fromtimestamp(row["due"], UTC).isoformat(),
            "detail": row["detail"]}


class Applications:
    def __init__(self, path, *, catalog=None, browser=None, clock=time.time, discoverer=discover):
        self.path = Path(path)
        self.catalog = EVENTS if catalog is None else catalog
        self.clock = clock
        self.discoverer = discoverer
        if browser is None:
            import event_browser as browser
        self.browser = browser
        prepare_private_file(self.path)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS discovery (id INTEGER PRIMARY KEY, observed REAL, events TEXT);
                CREATE TABLE IF NOT EXISTS previews (
                    event TEXT NOT NULL, device TEXT NOT NULL, token TEXT NOT NULL,
                    signature TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(event, device));
                CREATE TABLE IF NOT EXISTS entries (
                    event TEXT PRIMARY KEY, device TEXT NOT NULL, token TEXT NOT NULL,
                    signature TEXT NOT NULL, due REAL NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL);
            """)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _event(self, key):
        if not isinstance(key, str) or key not in self.catalog:
            raise LedgerError(404, "이 행사의 공식 공고를 찾을 수 없어요.")
        return {"id": key, **self.catalog[key]}

    def list(self):
        with self._db() as db:
            entries = {r["event"]: _status(r) for r in db.execute("SELECT * FROM entries")}
            cached = db.execute("SELECT * FROM discovery WHERE id=1").fetchone()
        public = dict(self.catalog)
        if cached and self.clock() - cached["observed"] < 86400:
            existing = {e["source_url"] for e in public.values()}
            public.update({k: v for k, v in json.loads(cached["events"]).items() if v["source_url"] not in existing})
        return {"events": [dict(event, id=key, application=entries.get(key))
                           for key, event in public.items() if key in entries or
                           self.clock() < _timestamp(event["closes_at"])]}

    def discover(self):
        now = self.clock()
        with self._db() as db:
            cached = db.execute("SELECT observed FROM discovery WHERE id=1").fetchone()
        if not cached or now - cached[0] >= 60:
            try:
                rows = self.discoverer(now)
            except (OSError, ValueError):
                raise LedgerError(503, "서울시의 최신 예약 목록을 읽지 못했어요. 잠시 뒤 다시 찾아 주세요.") from None
            with self._db() as db:
                db.execute("INSERT OR REPLACE INTO discovery VALUES(1,?,?)", (now, json.dumps(rows, ensure_ascii=False)))
        return self.list()

    def run(self, action, body, device):
        if action == "list":
            return self.list()
        if action == "discover":
            return self.discover()
        event = self._event(body.get("id"))
        key = event["id"]
        if action == "cancel":
            with self._db() as db:
                if not db.execute("""UPDATE entries SET state='cancelled',detail='제출 예약을 취소했어요.'
                                     WHERE event=? AND state IN ('scheduled','cancelled')""", (key,)).rowcount:
                    raise LedgerError(409, "이미 제출을 시작했거나 취소할 예약이 없어요.")
                return _status(db.execute("SELECT * FROM entries WHERE event=?", (key,)).fetchone())
        closes = _timestamp(event["closes_at"])
        now = self.clock()
        if not event["auto_supported"] or now >= closes:
            raise LedgerError(409, "공식 페이지에서 접수 가능 여부를 확인해 주세요.")
        if action == "prepare":
            with self._db() as db:
                existing = db.execute("SELECT state FROM entries WHERE event=?", (key,)).fetchone()
                if existing and existing[0] not in ("needs_user", "cancelled"):
                    raise LedgerError(409, "이미 진행한 행사의 신청 상태를 확인해 주세요.")
                db.execute("DELETE FROM previews WHERE event=? AND device=?", (key, device))
            try:
                self.browser.open_form(event)
                review = self.browser.observe(event)
            except self.browser.NeedsUser as exc:
                raise LedgerError(409, str(exc)) from None
            token = secrets.token_hex(32)
            with self._db() as db:
                db.execute("INSERT OR REPLACE INTO previews VALUES(?,?,?,?,?)",
                           (key, device, token, review["fingerprint"], self.clock() + 600))
            return {"fingerprint": token, "summary": review["summary"]}
        if action != "authorize":
            raise LedgerError(404, "신청 작업을 찾을 수 없어요.")
        token = body.get("fingerprint")
        if body.get("approved") is not True or not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
            raise LedgerError(400, "이 행사에 대한 제출 허용이 필요해요.")
        due = _timestamp(body.get("due_at"))
        with self._db() as db:
            old = db.execute("SELECT * FROM entries WHERE event=?", (key,)).fetchone()
            if old and old["token"] == token and old["device"] == device and old["due"] == due:
                return _status(old)
            if old and old["state"] not in ("cancelled", "needs_user"):
                raise LedgerError(409, "같은 행사에 두 번 신청할 수 없어요.")
            preview = db.execute("SELECT * FROM previews WHERE event=? AND device=? AND token=?",
                                 (key, device, token)).fetchone()
            now = self.clock()
            if not preview or preview["expires"] <= now:
                raise LedgerError(409, "신청 내용을 다시 확인해 주세요.")
            if due < now - 60 or not due < closes or now >= closes:
                raise LedgerError(400, "행사 마감 전의 제출 시각을 선택해 주세요.")
            db.execute("INSERT OR REPLACE INTO entries VALUES(?,?,?,?,?,'scheduled',?)",
                       (key, device, token, preview["signature"], due, "이 신청서 한 건의 제출을 예약했어요."))
            db.execute("DELETE FROM previews WHERE event=?", (key,))
            return _status(db.execute("SELECT * FROM entries WHERE event=?", (key,)).fetchone())

    def recover(self):
        # Only the service-lock owner calls this at startup. A lost click is never replayed.
        with self._db() as db:
            db.execute("""UPDATE entries SET state='unknown', detail='맥이 재시작됐어요. 주최 측 접수내역을 확인해 주세요.'
                          WHERE state='submitting'""")

    def dispatch_one(self, device_active):
        with self._db() as db:
            row = db.execute("SELECT * FROM entries WHERE state='scheduled' AND due<=? ORDER BY due LIMIT 1",
                             (self.clock(),)).fetchone()
            if row is None:
                return False
            db.execute("UPDATE entries SET state='submitting', detail='제출 여부를 확인 중이에요.' WHERE event=?",
                       (row["event"],))
        event = self.catalog.get(row["event"])
        now = self.clock()
        if not event or not event["auto_supported"] or now >= _timestamp(event["closes_at"]) or now > row["due"] + 300:
            state, detail = "needs_user", "제출할 수 있는 시각이 지났어요. 신청서를 다시 확인해 주세요."
        elif not device_active(row["device"]):
            state, detail = "needs_user", "제출을 허용한 기기의 연결이 해제됐어요."
        else:
            try:
                result = self.browser.submit(self._event(row["event"]), row["signature"])
                state, detail = result["state"], result["detail"]
                if state not in {"confirmed", "unknown", "needs_user"} or not isinstance(detail, str):
                    raise ValueError()
            except Exception:  # noqa: BLE001 -- ambiguous external submit must never be replayed
                state, detail = "unknown", "접수 여부를 확인하지 못했어요. 주최 측에서 확인해 주세요."
        with self._db() as db:
            db.execute("UPDATE entries SET state=?,detail=? WHERE event=? AND state='submitting'",
                       (state, detail, row["event"]))
        return True
