"""Owner-scoped merchant seat inquiries and one-shot restaurant reservations."""

import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from dining_provider import KST, HeyYumiProvider, ProviderError
from ledger import LedgerError
from repurchase_store import prepare_private_file

DETAIL = {
    "inquiring": "매장에 현재 좌석을 문의하고 있어요.",
    "inquiry_pending": "매장의 현재 좌석 답변을 기다리고 있어요.",
    "available": "이 인원이 지금 앉을 수 있다는 답변이에요. 도착 시각을 고르면 예약을 요청할 수 있어요.",
    "prepared": "매장이 답한 현재 좌석을 기준으로 선택한 시각에 예약을 요청해요. 매장 확정은 별도예요.",
    "expired": "좌석 답변의 유효시간이나 선택한 도착 시각이 지났어요. 현재 좌석을 다시 문의해 주세요.",
    "superseded": "같은 매장과 인원으로 새 문의를 시작했어요. 최신 답변을 확인해 주세요.",
    "closed": "영업시간이 아니어서 매장에 좌석 문의가 전달되지 않았어요.",
    "unavailable": "매장에서 현재 이 인원이 바로 앉을 수 없다고 답했어요.",
    "unverified": "현재 이 인원이 바로 앉을 수 있다는 답변을 확인하지 못했어요.",
    "inquiry_uncertain": "좌석 문의 전달 여부를 확인할 수 없어요. 예약은 요청하지 않았어요.",
    "booking_sending": "승인한 예약 요청을 전달하고 있어요.",
    "booking_pending": "예약 요청이 접수됐어요. 매장 확정을 기다리고 있어요.",
    "confirmed": "업체 예약 내역에서 예약 확정을 확인했어요.",
    "rejected": "업체에서 이 예약 요청을 받을 수 없다고 응답했어요.",
    "cancelled": "업체 예약 내역에서 취소를 확인했어요.",
    "booking_expired": "업체 예약 내역에서 예약 만료를 확인했어요.",
    "no_show": "업체 예약 내역에 미방문으로 표시됐어요.",
    "uncertain": "예약 처리 결과를 확인할 수 없어요. 매장에 확인해 주세요. 자동으로 다시 보내지 않아요.",
}
REF = re.compile(r"[A-Za-z0-9_-]{1,128}")
KEY = re.compile(r"[a-f0-9]{48}")
RECEIPT_STATES = {
    "pending": "booking_pending",
    "confirmed": "confirmed",
    "cancelled": "cancelled",
    "expired": "booking_expired",
    "no_show": "no_show",
}
REFUSALS = {
    "reservation_not_available",
    "reservation_requests_closed",
    "venue_closed_at_requested_time",
    "reservation_too_close_to_closing",
    "walk_in_only_day",
    "venue_day_off",
    "reservation_time_past",
}
SAFE_FAILURES = {
    "provider_not_configured": (503, "맥 서비스에 헤이유미 API 키를 설정해 주세요."),
    "provider_auth_failed": (503, "맥 서비스의 헤이유미 인증 상태를 확인해 주세요."),
    "provider_quota_exceeded": (429, "헤이유미 사용 한도에 도달했어요."),
    "guest_phone_required": (400, "예약 연락처를 확인해 주세요."),
    "guest_email_required": (
        400,
        "이메일을 확인해 주세요. 해외 번호는 이메일이 필요해요.",
    ),
    "invalid_reservation_time": (400, "현재보다 뒤의 도착 시각을 골라 주세요."),
}
PUBLIC_FIELDS = ("id", "place_id", "name", "address", "party", "date", "time", "state")
NEW_INQUIRY_REPLACES = ("inquiring", "inquiry_pending", "available", "prepared")


def _match(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


def _iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def _slot(day, clock):
    if _match(day, re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")) and _match(
        clock, re.compile(r"[0-9]{2}:[0-9]{2}")
    ):
        try:
            return datetime.fromisoformat(day + "T" + clock).replace(tzinfo=KST)
        except ValueError:
            pass
    raise LedgerError(400, "한국 날짜와 도착 시각을 다시 확인해 주세요.")


def _view(row):
    result = {field: row[field] for field in PUBLIC_FIELDS}
    result["detail"] = DETAIL[row["state"]]
    for key in ("verified_at", "valid_until"):
        if row[key] is not None:
            result[key] = _iso(row[key])
    if row["verified_by"]:
        result["verified_by"] = row["verified_by"]
    if row["state"] == "prepared":
        result["offer_token"] = row["offer_token"]
    if row["receipt_id"]:
        result["receipt_id"] = row["receipt_id"]
    return result


def _with_venue_message(view, expected_state, note):
    # Return the note only to the paired owner, never to the stored history or chat model.
    if view["state"] == expected_state and isinstance(note, str) and note and len(note) <= 1000:
        view["detail"] += "\n매장 안내 · " + note
    return view


def _provider_failure(code):
    status, message = SAFE_FAILURES.get(
        code, (502, "헤이유미 응답을 확인할 수 없어요.")
    )
    return LedgerError(status, message)


class DiningReservations:
    def __init__(self, state_dir, *, provider=None, clock=time.time):
        self.path = Path(state_dir) / "reservations.sqlite"
        self.provider = HeyYumiProvider() if provider is None else provider
        self.clock = clock
        # Search listings are never written to disk. Keep only the latest page per paired device.
        self._places = {}
        self._places_lock = Lock()
        prepare_private_file(self.path)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reservations (
                    id TEXT PRIMARY KEY, device TEXT NOT NULL, request_id TEXT NOT NULL,
                    place_id TEXT NOT NULL, name TEXT NOT NULL, address TEXT NOT NULL,
                    party INTEGER NOT NULL, state TEXT NOT NULL,
                    query_id TEXT, verified_at REAL, valid_until REAL, verified_by TEXT,
                    date TEXT NOT NULL DEFAULT '', time TEXT NOT NULL DEFAULT '', arrival REAL,
                    offer_token TEXT, receipt_id TEXT, UNIQUE (device, request_id));
                CREATE INDEX IF NOT EXISTS dining_slot ON reservations(place_id, party, arrival);
            """)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def recover(self):
        # Elected server process calls once before serving. Neither POST is replayed.
        with self._db() as db:
            db.execute(
                "UPDATE reservations SET state='inquiry_uncertain' WHERE state='inquiring'"
            )
            db.execute(
                "UPDATE reservations SET state='uncertain' WHERE state='booking_sending'"
            )

    def _expire(self, db, device):
        now = self.clock()
        db.execute(
            """UPDATE reservations SET state='expired' WHERE device=?
            AND state IN ('available','prepared') AND (valid_until<=? OR arrival<=?)""",
            (device, now, now),
        )

    def _row(self, db, ident, device):
        self._expire(db, device)
        row = db.execute(
            "SELECT * FROM reservations WHERE id=? AND device=?", (ident, device)
        ).fetchone()
        if row is None:
            raise LedgerError(404, "이 기기에서 시작한 예약 내역을 찾을 수 없어요.")
        return row

    def run(self, action, body, device):
        fields = {
            "search": {"query"},
            "history": set(),
            "inquire": {"place_id", "party", "approved", "request_id"},
            "prepare": {"id", "date", "time"},
            "status": {"id"},
            "submit": {"id", "offer_token", "approved", "guest_phone"},
        }
        if action not in fields:
            raise LedgerError(404, "식당 예약 요청을 찾을 수 없어요.")
        required = fields[action]
        optional = {"guest_email"} if action == "submit" else set()
        if (
            not isinstance(body, dict)
            or not required <= body.keys() <= required | optional
        ):
            raise LedgerError(400, "식당 예약 요청 항목을 확인해 주세요.")
        if ("id" in required and not _match(body["id"], KEY)) or (
            "approved" in required and body["approved"] is not True
        ):
            raise LedgerError(400, "이 기기의 요청 내역과 승인을 확인해 주세요.")
        return getattr(self, "_" + action)(body, device)

    def _search(self, body, device):
        query = body["query"]
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 120
            or not query.isprintable()
        ):
            raise LedgerError(400, "찾을 식당 또는 지점 이름을 입력해 주세요.")
        try:
            places = self.provider.search(query)
        except ProviderError as exc:
            raise _provider_failure(exc.code) from None
        now = self.clock()
        with self._places_lock:
            self._places = {
                owner: page for owner, page in self._places.items() if page[0] > now
            }
            self._places[device] = (now + 900, {p["place_id"]: p for p in places})
        return {"places": places}

    def _history(self, body, device):
        with self._db() as db:
            self._expire(db, device)
            rows = db.execute(
                "SELECT * FROM reservations WHERE device=? ORDER BY rowid DESC",
                (device,),
            )
            return {"reservations": [_view(row) for row in rows]}

    def _inquire(self, body, device):
        place_id, party, key = body["place_id"], body["party"], body["request_id"]
        if (
            not _match(place_id, re.compile(r"[0-9]{1,30}"))
            or not _match(key, KEY)
            or (type(party) is not int or not 1 <= party <= 2**31 - 1)
        ):
            raise LedgerError(400, "선택한 매장과 인원, 문의 번호를 확인해 주세요.")
        with self._db() as db:
            old = db.execute(
                "SELECT * FROM reservations WHERE device=? AND request_id=?",
                (device, key),
            ).fetchone()
            if old:
                if old["place_id"] != place_id or old["party"] != party:
                    raise LedgerError(409, "이미 다른 조건으로 사용한 문의 번호예요.")
                return _view(self._row(db, old["id"], device))
            with self._places_lock:
                until, page = self._places.get(device, (0, {}))
                place = page.get(place_id) if self.clock() < until else None
            if not place:
                raise LedgerError(
                    404, "이 기기의 검색 결과에서 식당과 지점을 골라 주세요."
                )
            db.execute(
                """UPDATE reservations SET state='superseded' WHERE device=? AND place_id=? AND party=?
                AND state IN (?,?,?,?)""",
                (device, place_id, party, *NEW_INQUIRY_REPLACES),
            )
            ident = secrets.token_hex(24)
            db.execute(
                """INSERT INTO reservations(id,device,request_id,place_id,name,address,party,state)
                VALUES (?,?,?,?,?,?,?,'inquiring')""",
                (ident, device, key, place_id, place["name"], place["address"], party),
            )
            row = self._row(db, ident, device)
        return self._availability(row, ask=True)

    def _availability(self, row, *, ask):
        try:
            reply = self.provider.availability(
                row["place_id"], row["party"], None, ask=ask, query_id=row["query_id"]
            )
        except Exception as exc:  # noqa: BLE001 - post-dispatch faults must not trigger replay.
            code = exc.code if isinstance(exc, ProviderError) else None
            if not ask:
                raise _provider_failure(code) from None
            state = (
                "unverified"
                if code in SAFE_FAILURES
                or code in REFUSALS
                or code == "live_status_not_available"
                else "inquiry_uncertain"
            )
            if code == "venue_day_off":
                state = "closed"
            result = self._update(row, state)
            if code == "live_status_not_available" and result["state"] == "unverified":
                result["detail"] = "이 매장은 헤이유미에서 실시간 좌석 문의를 받을 수 없어요."
            if code == "reservation_not_available" and result["state"] == "unverified":
                result["detail"] = "이 매장은 헤이유미에서 예약 요청을 받을 수 없어요."
            if code in SAFE_FAILURES:
                raise _provider_failure(code) from None
            return result
        if not isinstance(reply, dict):
            reply = {}
        query = reply.get("query_id")
        if (
            reply.get("scope") != "now"
            or reply.get("place_id") != row["place_id"]
            or type(reply.get("party_size")) is not int
            or reply["party_size"] != row["party"]
        ):
            return self._update(row, "unverified")
        if reply.get("status") == "closed_now":
            return self._update(row, "closed")
        matches = _match(query, REF) and (
            not row["query_id"] or row["query_id"] == query
        )
        if not matches:
            return self._update(row, "unverified")
        outcome = reply.get("status")
        if outcome == "pending":
            return self._update(row, "inquiry_pending", query_id=query)
        if outcome == "unavailable_now":
            return _with_venue_message(self._update(row, "unavailable"), "unavailable", reply.get("note"))
        start, end = _stamp(reply.get("verified_at")), _stamp(reply.get("valid_until"))
        ttl = {"merchant": 900, "screen": 300}.get(reply.get("verified_by"), 0)
        if (
            outcome != "available_now"
            or reply.get("note") != ""
            or start is None
            or end is None
            or not start <= self.clock() < end
            or end - start > ttl
        ):
            return _with_venue_message(self._update(row, "unverified"), "unverified", reply.get("note"))
        return self._update(
            row,
            "available",
            query_id=query,
            verified_at=start,
            valid_until=end,
            verified_by=reply["verified_by"],
        )

    def _update(self, row, state, **fields):
        # Guard each compare-and-set against a later poll, explicit new inquiry, or recovery.
        assignments = ", ".join(f"{key}=?" for key in ("state", *fields))
        with self._db() as db:
            db.execute(
                f"UPDATE reservations SET {assignments} WHERE id=? AND device=? AND state=?",
                (state, *fields.values(), row["id"], row["device"], row["state"]),
            )
            return _view(self._row(db, row["id"], row["device"]))

    def _prepare(self, body, device):
        slot = _slot(body["date"], body["time"])
        with self._db() as db:
            row = self._row(db, body["id"], device)
            if row["offer_token"]:
                if (row["date"], row["time"]) != (body["date"], body["time"]):
                    raise LedgerError(409, "이미 다른 도착 시각으로 준비한 예약이에요.")
                return _view(row)
            if row["state"] != "available":
                raise LedgerError(
                    409, "유효한 현재 좌석 답변이 필요해요. 문의 내역을 확인해 주세요."
                )
            if not self.clock() < slot.timestamp() <= row["valid_until"]:
                raise LedgerError(
                    409,
                    "현재보다 뒤이면서 좌석 답변 유효시간 안에 있는 도착 시각을 골라 주세요.",
                )
            db.execute(
                """UPDATE reservations SET state='prepared', date=?, time=?, arrival=?, offer_token=? WHERE id=?""",
                (
                    body["date"],
                    body["time"],
                    slot.timestamp(),
                    secrets.token_hex(24),
                    row["id"],
                ),
            )
            return _view(self._row(db, row["id"], device))

    def _submit(self, body, device):
        if not isinstance(body["guest_phone"], str) or not isinstance(
            body.get("guest_email", ""), str
        ):
            raise LedgerError(400, "예약 연락처와 이메일을 확인해 주세요.")
        if not _match(body["offer_token"], KEY):
            raise LedgerError(400, "검토한 식당·인원·도착 시각의 승인이 필요해요.")
        with self._db() as db:
            row = self._row(db, body["id"], device)
            if row["offer_token"] != body["offer_token"]:
                raise LedgerError(409, "검토한 예약 내용과 달라요.")
            if row["state"] != "prepared":
                return _view(row)
            duplicate = db.execute(
                """SELECT 1 FROM reservations WHERE place_id=? AND party=? AND arrival=?
                AND state IN ('booking_sending','booking_pending','confirmed','uncertain')""",
                (row["place_id"], row["party"], row["arrival"]),
            ).fetchone()
            if duplicate:
                raise LedgerError(
                    409, "같은 매장·인원·도착 시각으로 보낸 기록이 있어요."
                )
            db.execute(
                "UPDATE reservations SET state='booking_sending' WHERE id=?",
                (row["id"],),
            )
            row = self._row(db, row["id"], device)
        try:
            reply = self.provider.create(
                row["place_id"],
                row["party"],
                _slot(row["date"], row["time"]).isoformat(),
                body["guest_phone"],
                row["id"],
                guest_email=body.get("guest_email", ""),
            )
        except Exception as exc:  # noqa: BLE001 - post-dispatch faults must not trigger replay.
            code = exc.code if isinstance(exc, ProviderError) else None
            if code in SAFE_FAILURES:
                # These codes identify local validation/setup failures or explicit HTTP rejection.
                with self._db() as db:
                    db.execute(
                        """UPDATE reservations AS old SET state=CASE WHEN EXISTS (
                        SELECT 1 FROM reservations AS newer WHERE newer.rowid>old.rowid
                        AND newer.device=old.device AND newer.place_id=old.place_id AND newer.party=old.party
                    ) THEN 'superseded' ELSE 'prepared' END WHERE id=? AND state='booking_sending'""",
                        (row["id"],),
                    )
                raise _provider_failure(code) from None
            return self._update(row, "rejected" if code in REFUSALS else "uncertain")
        return self._receipt(row, reply)

    def _receipt(self, row, reply):
        if not isinstance(reply, dict):
            reply = {}
        receipt = reply.get("reservation_id")
        party, when = reply.get("party_size"), reply.get("reservation_time")
        if (
            not _match(receipt, REF)
            or receipt.startswith("sbx_")
            or reply.get("place_id") != row["place_id"]
            or (row["receipt_id"] and receipt != row["receipt_id"])
            or (party is not None and (type(party) is not int or party != row["party"]))
            or (when is not None and _stamp(when) != row["arrival"])
            or reply.get("status") not in RECEIPT_STATES
        ):
            return self._update(row, "uncertain")
        state = RECEIPT_STATES[reply["status"]]
        if state == "confirmed" and (party is None or when is None):
            # A compact create receipt must be checked against the approved slot.
            state = "uncertain" if row["receipt_id"] else "booking_pending"
        if row["state"] == "confirmed" and state == "booking_pending":
            return self._update(row, "uncertain")
        result = self._update(row, state, receipt_id=receipt)
        return _with_venue_message(result, state, reply.get("note"))

    def _status(self, body, device):
        with self._db() as db:
            row = self._row(db, body["id"], device)
        if row["state"] == "inquiry_pending":
            return self._availability(row, ask=False)
        if row["receipt_id"] and row["state"] in (
            "booking_pending",
            "confirmed",
            "cancelled",
            "uncertain",
        ):
            try:
                reply = self.provider.status(row["receipt_id"])
            except ProviderError as exc:
                raise _provider_failure(exc.code) from None
            return self._receipt(row, reply)
        return _view(row)

    def active_summary(self, device=None):
        """Read-only summary of pending/confirmed dining reservations without hitting provider APIs."""
        now = self.clock()
        cutoff = now - 3600
        with self._db() as db:
            if device:
                self._expire(db, device)
                rows = db.execute(
                    "SELECT state FROM reservations WHERE device=? AND (arrival IS NULL OR arrival >= ?)",
                    (device, cutoff),
                ).fetchall()
            else:
                db.execute(
                    "UPDATE reservations SET state='expired' WHERE state IN ('available','prepared') AND (valid_until<=? OR arrival<=?)",
                    (now, now),
                )
                rows = db.execute(
                    "SELECT state FROM reservations WHERE arrival IS NULL OR arrival >= ?",
                    (cutoff,),
                ).fetchall()
        counts = {"confirmed": 0, "booking_pending": 0, "inquiry_pending": 0}
        for r in rows:
            st = r["state"]
            if st in counts:
                counts[st] += 1
        return counts

    def upcoming_slots(self, device=None):
        """Return active dining reservation slots with KST timestamps for conflict checking."""
        now = self.clock()
        cutoff = now - 3600
        with self._db() as db:
            if device:
                self._expire(db, device)
                query = (
                    "SELECT id, name, address, date, time, state FROM reservations "
                    "WHERE device=? AND state IN ('confirmed', 'booking_pending', 'inquiry_pending', 'prepared', 'available') "
                    "AND (arrival IS NULL OR arrival >= ?)"
                )
                params = (device, cutoff)
            else:
                db.execute(
                    "UPDATE reservations SET state='expired' WHERE state IN ('available','prepared') AND (valid_until<=? OR arrival<=?)",
                    (now, now),
                )
                query = (
                    "SELECT id, name, address, date, time, state FROM reservations "
                    "WHERE state IN ('confirmed', 'booking_pending', 'inquiry_pending', 'prepared', 'available') "
                    "AND (arrival IS NULL OR arrival >= ?)"
                )
                params = (cutoff,)
            rows = db.execute(query, params).fetchall()
        slots = []
        for r in rows:
            day = (r["date"] or "").strip()
            clock = (r["time"] or "").strip()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not re.fullmatch(r"\d{2}:\d{2}", clock):
                continue
            slots.append({
                "id": f"dining:{r['id']}",
                "kind": "dining",
                "title": r["name"] or "식당 예약",
                "start_at": f"{day}T{clock}:00+09:00",
                "location_query": r["address"] or r["name"] or "",
                "status": "confirmed" if r["state"] == "confirmed" else "booking_pending",
            })
        return slots
