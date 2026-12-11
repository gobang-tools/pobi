"""Single-owner persistent task ledger. Privileged pairing/revocation methods are local CLI calls."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from executors import ANDROID_HANDOFF, is_public_outcome
from product_web import validate_product_query
from shopping import SHOP_KINDS, SHOP_NAMES, is_shop_outcome, manual_shop_result

PLACES = ("서울역", "부산역", "광화문")
PUBLIC_KINDS = ("web_place", "web_rail", "android_place", "ios_place")
TARGETS = {"web_place": "맥 웹", "web_rail": "맥 열차 조회", "android_place": "집 안드로이드", "ios_place": "맥 근처 아이폰",
           "android_shop": "집 안드로이드", "ios_shop": "맥 근처 아이폰",
           "mock_order": "맥의 로컬 모의 주문기"}
MOCK_LABEL = "모의 주문 1,000원"
MOCK_TERMS = json.dumps({"merchant": "포비 모의 상점", "item": "시험 상품", "quantity": 1,
                         "amount": 1000, "currency": "KRW"}, ensure_ascii=False, sort_keys=True)
PAIR_TTL = 300
APPROVAL_TTL = 300
CHALLENGE_TTL = 60
SEARCH_STAGES = ("foreground", "query_verified", "submitted")
TERMINAL = ("succeeded", "cancelled", "failed")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY, label TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('mobile', 'discord')),
    token_hash TEXT NOT NULL UNIQUE, public_key TEXT, revoked INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, last_seen_at REAL
);
CREATE TABLE IF NOT EXISTS pairing (code_hash TEXT PRIMARY KEY, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, place TEXT NOT NULL, state TEXT NOT NULL,
    version INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
    result TEXT, detail TEXT, terms TEXT, approval_expires REAL, attempt_id TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS tasks_by_state ON tasks(state,created_at);
-- A deleted task's request hash remains reserved. No place, amount, or result survives.
CREATE TABLE IF NOT EXISTS requests (key_hash TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS shop_comparisons (
    first_task TEXT NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
    second_task TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS product_task_queries (
    task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE, query TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS product_search_progress (
    task_id TEXT NOT NULL REFERENCES product_task_queries(task_id) ON DELETE CASCADE,
    stage TEXT NOT NULL CHECK(stage IN ('foreground','query_verified','submitted','results_read')),
    observed_at REAL NOT NULL, item_count INTEGER,
    PRIMARY KEY(task_id,stage)
);
CREATE VIEW IF NOT EXISTS task_details AS
    SELECT t.*, q.query AS product_query FROM tasks t LEFT JOIN product_task_queries q ON q.task_id=t.id;
CREATE TABLE IF NOT EXISTS challenges (
    task_id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
    device_id TEXT REFERENCES devices(id), version INTEGER NOT NULL, challenge_hash TEXT NOT NULL,
    expires_at REAL NOT NULL, PRIMARY KEY(task_id,device_id)
);
CREATE TABLE IF NOT EXISTS mock_receipts (
    task_id TEXT PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE, attempt_id TEXT UNIQUE NOT NULL
);
"""


class LedgerError(Exception):
    def __init__(self, status, message, payload=None):
        self.status = status
        self.message = message
        self.payload = dict(payload) if isinstance(payload, dict) else None
        super().__init__(message)


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def _valid_label(label):
    if not isinstance(label, str) or not label.strip() or len(label) > 48 or not label.isprintable():
        raise LedgerError(400, "기기 이름을 1~48자로 입력하세요.")
    return label.strip()


def _key_hash(key):
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", key):
        raise LedgerError(400, "요청 키 형식을 확인하세요.")
    return _digest(key)


def _version_matches(row, version):
    return type(version) is int and row["version"] == version


class Ledger:
    """One instance per server. All state changes serialize across connections and processes."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA secure_delete = ON")
        return db

    @contextmanager
    def _transaction(self):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _device(db, label, role, public_key):
        label = _valid_label(label)
        if role not in ("mobile", "discord"):
            raise LedgerError(400, "지원하지 않는 기기 역할입니다.")
        if public_key is not None and (role != "mobile" or not isinstance(public_key, str)
                                       or not re.fullmatch(r"[A-Za-z0-9+/=]{40,512}", public_key)):
            raise LedgerError(400, "승인 공개키 형식을 확인하세요.")
        token, device_id = secrets.token_urlsafe(32), str(uuid.uuid4())
        db.execute("INSERT INTO devices(id,label,role,token_hash,public_key,created_at) VALUES(?,?,?,?,?,?)",
                   (device_id, label, role, _digest(token), public_key, time.time()))
        return {"token": token, "device_id": device_id}

    def create_device(self, label, role="mobile", approval_public_key=None):
        with self._transaction() as db:
            return self._device(db, label, role, approval_public_key)

    def issue_pair_code(self):
        code = secrets.token_urlsafe(16)
        with self._transaction() as db:
            db.execute("DELETE FROM pairing WHERE expires_at <= ?", (time.time(),))
            db.execute("INSERT INTO pairing VALUES (?,?)", (_digest(code), time.time() + PAIR_TTL))
        return code

    def pair(self, code, label, approval_public_key=None):
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{22}", code):
            raise LedgerError(403, "등록 코드가 유효하지 않습니다.")
        with self._transaction() as db:
            db.execute("DELETE FROM pairing WHERE expires_at<=?", (time.time(),))
            used = db.execute("DELETE FROM pairing WHERE code_hash=? AND expires_at>?",
                              (_digest(code), time.time())).rowcount
            if not used:
                db.commit()
                raise LedgerError(403, "등록 코드가 유효하지 않습니다.")
            return self._device(db, label, "mobile", approval_public_key)

    def authenticate(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise LedgerError(401, "등록된 기기로 연결하세요.")
        with self._transaction() as db:
            row = db.execute("SELECT id,role FROM devices WHERE token_hash=? AND revoked=0",
                             (_digest(token),)).fetchone()
            if not row:
                raise LedgerError(401, "등록된 기기로 연결하세요.")
            db.execute("UPDATE devices SET last_seen_at=? WHERE id=?", (time.time(), row["id"]))
            return dict(row)

    @staticmethod
    def _principal(db, principal):
        # Recheck in the operation's own transaction. A previously authenticated device may be revoked.
        if not isinstance(principal, dict) or not isinstance(principal.get("id"), str):
            raise LedgerError(401, "등록된 기기로 연결하세요.")
        device = db.execute("SELECT * FROM devices WHERE id=? AND revoked=0", (principal["id"],)).fetchone()
        if not device or principal.get("role") != device["role"]:
            raise LedgerError(401, "등록된 기기로 연결하세요.")
        return device

    def devices(self, principal=None):
        with self._transaction() as db:
            query = "SELECT * FROM devices"
            if principal is not None:
                if self._principal(db, principal)["role"] != "mobile":
                    raise LedgerError(403, "등록된 앱에서 기기를 관리하세요.")
                query += " WHERE role='mobile'"
            return [{"id": row["id"], "label": row["label"], "role": row["role"],
                     "revoked": bool(row["revoked"]), "created_at": _iso(row["created_at"]),
                     "last_seen_at": _iso(row["last_seen_at"]) if row["last_seen_at"] else None}
                    for row in db.execute(query + " ORDER BY created_at, id")]

    def revoke(self, device_id, principal=None):
        with self._transaction() as db:
            update = "UPDATE devices SET revoked=1, public_key=NULL WHERE id=?"
            if principal is not None:
                if self._principal(db, principal)["role"] != "mobile":
                    raise LedgerError(403, "등록된 앱에서 기기를 관리하세요.")
                update += " AND role='mobile'"
            if not db.execute(update, (device_id,)).rowcount:
                raise LedgerError(404, "기기를 찾을 수 없습니다.")
            db.execute("DELETE FROM challenges WHERE device_id=?", (device_id,))

    @staticmethod
    def _task(db, task_id):
        row = db.execute("SELECT * FROM task_details WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise LedgerError(404, "작업을 찾을 수 없습니다.")
        return row

    @staticmethod
    def _view(row, role):
        view = {"id": row["id"], "state": row["state"]}
        kind = row["kind"]
        if role == "discord" and kind not in PUBLIC_KINDS:
            return view
        if (role == "mobile" and kind in ("android_place", "android_shop")
                and (row["state"], row["result"] or "", row["detail"]) == ANDROID_HANDOFF):
            view["handoff"] = "android_home_on_target"
        approval = None
        if row["state"] == "needs_approval" and row["terms"] == MOCK_TERMS:
            approval = dict(json.loads(row["terms"]), expires_at=_iso(row["approval_expires"]),
                            version=row["version"])
        summary = row["place"] + " 위치 조회"
        if kind == "mock_order":
            summary = MOCK_LABEL
        elif kind == "web_rail":
            summary = row["place"] + " 오전 서울역 → 부산역 열차 조회"
        elif kind in SHOP_KINDS:
            if row["product_query"] is not None:
                view["product_query"] = row["product_query"]
                summary = f"{SHOP_NAMES[row['place']]} · {row['product_query']} 상품 검색"
            else:
                summary = SHOP_NAMES[row["place"]] + " 오늘 상품명과 표시 가격 조회"
        return dict(view, kind=kind, place=row["place"], target=TARGETS[kind],
                    summary=summary,
                    version=row["version"], created_at=_iso(row["created_at"]), updated_at=_iso(row["updated_at"]),
                    result=row["result"], detail=row["detail"], approval=approval)

    @staticmethod
    def _expire(db):
        now = time.time()
        db.execute("""UPDATE tasks SET state='failed', detail='승인 시간이 지났습니다.',
                      updated_at=?, version=version+1 WHERE state='needs_approval' AND approval_expires<=?""",
                   (now, now))
        db.execute("DELETE FROM challenges WHERE expires_at<=?", (now,))

    def create(self, principal, request_key, kind, place=None):
        with self._transaction() as db:
            device = self._principal(db, principal)
            key = _key_hash(request_key)
            if not isinstance(kind, str) or kind not in TARGETS:
                raise LedgerError(400, "지원하지 않는 작업입니다.")
            is_mock = kind == "mock_order"
            if kind == "web_rail":
                if place not in (None, ""):
                    raise LedgerError(400, "열차 조회는 내일 오전 서울역에서 부산역까지 지원합니다.")
            elif kind in SHOP_KINDS:
                if not isinstance(place, str) or place not in SHOP_NAMES:
                    raise LedgerError(400, "허용된 요청 항목을 선택하세요.")
            elif is_mock and place in (None, "", MOCK_LABEL):
                place = MOCK_LABEL
            elif is_mock or place not in PLACES:
                raise LedgerError(400, "허용된 요청 항목을 선택하세요.")
            self._expire(db)
            task_id = self._create_or_replay(db, key, kind, place)
            return self._detail(db, task_id, device["role"])

    def create_shop_comparison(self, principal, request_key, *, query=None):
        with self._transaction() as db:
            if self._principal(db, principal)["role"] != "mobile":
                raise LedgerError(403, "등록된 앱에서 비교해 주세요.")
            key = _key_hash(request_key)
            namespace = "shop-comparison"
            if query is not None:
                try:
                    query = validate_product_query(query)
                except ValueError as exc:
                    raise LedgerError(400, str(exc)) from None
                namespace = "product-search"
            ids = {}
            for shop in ("coupang", "toss"):
                # The slash keeps child keys outside the single-task request namespace.
                child_key = _digest(f"{namespace}/{key}/{shop}")
                ids[shop] = self._create_or_replay(db, child_key, "android_shop", shop, query)
            db.execute("""INSERT INTO shop_comparisons(first_task,second_task) VALUES(?,?)
                          ON CONFLICT(second_task) DO NOTHING""", (ids["coupang"], ids["toss"]))
            return ids

    @staticmethod
    def _create_or_replay(db, key, kind, place, query=None):
        entry = db.execute("SELECT task_id FROM requests WHERE key_hash=?", (key,)).fetchone()
        if entry:
            row = db.execute("SELECT * FROM task_details WHERE id=?", (entry["task_id"],)).fetchone()
            if not row:
                raise LedgerError(410, "이미 삭제된 작업입니다.")
            if row["kind"] != kind or (kind != "web_rail" and row["place"] != place) or row["product_query"] != query:
                raise LedgerError(409, "요청 키가 다른 작업에 사용되었습니다.")
            return row["id"]
        is_mock = kind == "mock_order"
        task_id, now = str(uuid.uuid4()), time.time()
        if kind == "web_rail":
            today = datetime.fromtimestamp(now, ZoneInfo("Asia/Seoul")).date()
            place = (today + timedelta(days=1)).isoformat()
        db.execute("INSERT INTO requests VALUES (?,?)", (key, task_id))
        db.execute("""INSERT INTO tasks(id,kind,place,state,version,created_at,updated_at,terms,approval_expires)
                      VALUES(?,?,?,?,1,?,?,?,?)""",
                   (task_id, kind, place, "needs_approval" if is_mock else "queued", now, now,
                    MOCK_TERMS if is_mock else None, now + APPROVAL_TTL if is_mock else None))
        if query is not None:
            db.execute("INSERT INTO product_task_queries(task_id,query) VALUES(?,?)", (task_id, query))
        return task_id

    @staticmethod
    def _search_progress(db, task_id=None):
        query = "SELECT task_id,stage,observed_at,item_count FROM product_search_progress"
        params = () if task_id is None else (task_id,)
        if params:
            query += " WHERE task_id=?"
        progress = {}
        for row in db.execute(query + " ORDER BY rowid", params):
            observation = {"stage": row["stage"], "at": _iso(row["observed_at"])}
            if row["item_count"] is not None:
                observation["count"] = row["item_count"]
            progress.setdefault(row["task_id"], []).append(observation)
        return progress

    def _detail(self, db, task_id, role):
        view = self._view(self._task(db, task_id), role)
        if "product_query" in view:
            view["search_progress"] = self._search_progress(db, task_id).get(task_id, [])
        return view

    def list_tasks(self, principal):
        with self._transaction() as db:
            device = self._principal(db, principal)
            self._expire(db)
            tasks = [self._view(row, device["role"])
                     for row in db.execute("SELECT * FROM task_details ORDER BY created_at DESC, id")]
            if device["role"] == "mobile":
                progress = self._search_progress(db)
                for task in tasks:
                    if "product_query" in task:
                        task["search_progress"] = progress.get(task["id"], [])
            return tasks

    def get(self, principal, task_id):
        with self._transaction() as db:
            device = self._principal(db, principal)
            self._expire(db)
            return self._detail(db, task_id, device["role"])

    @staticmethod
    def _approval_gate(db, device, row, version):
        if device["role"] != "mobile" or not device["public_key"]:
            raise LedgerError(403, "서명 키가 등록된 앱에서 승인하세요.")
        if row["state"] == "needs_approval" and row["approval_expires"] <= time.time():
            Ledger._expire(db)
            db.commit()
            raise LedgerError(409, "승인 시간이 지났습니다.")
        if (row["kind"] != "mock_order" or row["state"] != "needs_approval"
                or not _version_matches(row, version) or row["terms"] != MOCK_TERMS
                or row["attempt_id"] is not None):
            raise LedgerError(409, "지금 승인할 수 없는 작업입니다. 상태를 새로 확인하세요.")

    def issue_challenge(self, principal, task_id, version):
        with self._transaction() as db:
            device = self._principal(db, principal)
            row = self._task(db, task_id)
            self._approval_gate(db, device, row, version)
            challenge = secrets.token_urlsafe(32)
            expires = min(row["approval_expires"], time.time() + CHALLENGE_TTL)
            db.execute("INSERT OR REPLACE INTO challenges VALUES(?,?,?,?,?)",
                       (task_id, device["id"], version, _digest(challenge), expires))
            return {"challenge": challenge, "expires_at": _iso(expires)}

    @staticmethod
    def _submit_mock(db, device, row, version, challenge, signature):
        from approval_crypto import verify_signature

        Ledger._approval_gate(db, device, row, version)
        if (not isinstance(challenge, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge)
                or not isinstance(signature, str) or len(signature) > 512):
            raise LedgerError(403, "기기 서명을 다시 확인하세요.")
        proof = db.execute("""SELECT expires_at FROM challenges
                              WHERE task_id=? AND device_id=? AND version=? AND challenge_hash=?""",
                           (row["id"], device["id"], version, _digest(challenge))).fetchone()
        if not proof:
            raise LedgerError(403, "기기 서명을 다시 확인하세요.")
        verified = verify_signature(device["public_key"], challenge, signature)
        if proof["expires_at"] <= time.time() or row["approval_expires"] <= time.time():
            Ledger._expire(db)
            db.commit()
            raise LedgerError(409, "승인 시간이 지났습니다.")
        if not verified:
            raise LedgerError(403, "기기 서명을 다시 확인하세요.")
        attempt_id = str(uuid.uuid4())
        db.execute("""UPDATE tasks SET state='uncertain',version=version+1,updated_at=?,attempt_id=?,
                      detail='모의 제출을 기록했습니다. 영수증 확인이 필요합니다.' WHERE id=?""",
                   (time.time(), attempt_id, row["id"]))
        db.execute("DELETE FROM challenges WHERE task_id=?", (row["id"],))
        # The only submission effect is this local synthetic receipt. No network client or external credentials.
        db.execute("INSERT INTO mock_receipts VALUES(?,?)", (row["id"], attempt_id))

    @staticmethod
    def _reconcile_mock(db, task_id):
        db.execute("""UPDATE tasks SET state='succeeded',version=version+1,updated_at=?,detail=NULL,
                      result='모의 주문 1,000원 · 로컬 시험 영수증 ' || attempt_id
                      WHERE id=? AND state='uncertain' AND kind='mock_order' AND EXISTS(
                        SELECT 1 FROM mock_receipts r WHERE r.task_id=tasks.id AND r.attempt_id=tasks.attempt_id)""",
                   (time.time(), task_id))

    def action(self, principal, task_id, action, version=None, challenge=None, signature=None):
        with self._transaction() as db:
            device = self._principal(db, principal)
            row = self._task(db, task_id)
            if device["role"] != "mobile" and (row["kind"] not in PUBLIC_KINDS or action != "cancel"):
                raise LedgerError(403, "등록된 앱에서 처리하세요.")
            if (action == "resume" or version is not None) and not _version_matches(row, version):
                raise LedgerError(409, "작업 상태가 바뀌었습니다. 다시 확인하세요.")
            if action == "approve":
                self._submit_mock(db, device, row, version, challenge, signature)
            else:
                state = row["state"]
                if action == "cancel" and state in ("queued", "running", "waiting_device", "needs_user", "needs_approval"):
                    new_state = "cancelled"
                elif action == "reject" and state == "needs_approval" and _version_matches(row, version):
                    new_state = "cancelled"
                elif action == "resume" and state in ("waiting_device", "needs_user") and row["kind"] != "mock_order":
                    new_state = "queued"
                else:
                    raise LedgerError(409, "현재 상태에서는 이 동작을 처리할 수 없습니다.")
                if state == "needs_approval" and row["approval_expires"] <= time.time():
                    self._expire(db)
                    db.commit()
                    raise LedgerError(409, "승인 시간이 지났습니다.")
                db.execute("UPDATE tasks SET state=?,version=version+1,updated_at=?,detail=NULL WHERE id=?",
                           (new_state, time.time(), task_id))
                if new_state == "queued" and row["product_query"] is not None:
                    db.execute("DELETE FROM product_search_progress WHERE task_id=?", (task_id,))
                db.execute("DELETE FROM challenges WHERE task_id=?", (task_id,))
                return self._detail(db, task_id, device["role"])
        # A lost reply or restart between the two transactions must only read the existing receipt.
        with self._transaction() as db:
            device = self._principal(db, principal)
            self._reconcile_mock(db, task_id)
            return self._detail(db, task_id, device["role"])

    def report_shop(self, principal, task_id, version, items):
        with self._transaction() as db:
            device = self._principal(db, principal)
            if device["role"] != "mobile":
                raise LedgerError(403, "등록된 앱에서 처리하세요.")
            row = self._task(db, task_id)
            if (row["kind"] not in SHOP_KINDS or row["product_query"] is not None or row["state"] != "needs_user"
                    or not _version_matches(row, version)):
                raise LedgerError(409, "작업 상태를 다시 확인해 주세요.")
            try:
                result = manual_shop_result(row["place"], items)
            except ValueError:
                raise LedgerError(400, "상품명과 표시 가격을 확인해 주세요.") from None
            db.execute("""UPDATE tasks SET state='succeeded',version=version+1,updated_at=?,result=?,detail=NULL
                          WHERE id=?""", (time.time(), result, task_id))
            return self._detail(db, task_id, device["role"])

    def delete(self, principal, task_id):
        with self._transaction() as db:
            device = self._principal(db, principal)
            if device["role"] != "mobile":
                raise LedgerError(403, "등록된 앱에서 삭제하세요.")
            self._expire(db)
            if self._task(db, task_id)["state"] not in TERMINAL:
                raise LedgerError(409, "진행 중이거나 결과를 확인할 작업은 삭제할 수 없습니다.")
            db.execute("DELETE FROM tasks WHERE id=?", (task_id,))

    def claim(self):
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM tasks WHERE state='running' LIMIT 1").fetchone():
                return None
            row = db.execute("""SELECT id FROM tasks WHERE state='queued' AND kind!='mock_order'
                                AND NOT EXISTS (
                                    SELECT 1 FROM shop_comparisons c JOIN tasks first ON first.id=c.first_task
                                    WHERE c.second_task=tasks.id AND first.state='queued'
                                ) ORDER BY created_at,id LIMIT 1""").fetchone()
            if not row:
                return None
            db.execute("UPDATE tasks SET state='running',version=version+1,updated_at=? WHERE id=?",
                       (time.time(), row["id"]))
            claim = self._view(self._task(db, row["id"]), "mobile")
            if claim["kind"] == "android_shop" and claim["place"] == "toss":
                first = db.execute("""SELECT t.* FROM shop_comparisons c JOIN task_details t ON t.id=c.first_task
                                      WHERE c.second_task=? AND t.kind='android_shop'
                                      AND t.place='coupang' AND t.state='succeeded'""", (row["id"],)).fetchone()
                if (first and first["product_query"] == claim.get("product_query")
                        and is_shop_outcome(first["kind"], first["place"], first["state"],
                                            first["result"], first["detail"], product_query=first["product_query"])):
                    claim["comparison_previous_shop"] = first["place"]
            return claim

    def is_current(self, task_id, version):
        if type(version) is not int:
            return False
        with self._transaction() as db:
            return db.execute("SELECT 1 FROM tasks WHERE id=? AND state='running' AND version=?",
                              (task_id, version)).fetchone() is not None

    def record_search_progress(self, task_id, version, stage):
        """Accept an ordered observation only from the active product-search attempt."""
        if stage not in SEARCH_STAGES or type(version) is not int:
            return False
        with self._transaction() as db:
            current = db.execute("""SELECT 1 FROM task_details WHERE id=? AND state='running'
                                    AND version=? AND product_query IS NOT NULL""", (task_id, version)).fetchone()
            if not current:
                return False
            total = db.execute("SELECT count(*) FROM product_search_progress WHERE task_id=?", (task_id,)).fetchone()[0]
            index = SEARCH_STAGES.index(stage)
            if index < total:
                return True
            if index != total:
                return False
            db.execute("INSERT INTO product_search_progress(task_id,stage,observed_at) VALUES(?,?,?)",
                       (task_id, stage, time.time()))
            return True

    def finish(self, task_id, version, state, result=None, detail=None):
        with self._transaction() as db:
            row = db.execute("SELECT * FROM task_details WHERE id=?", (task_id,)).fetchone()
            if not row or row["state"] != "running" or not _version_matches(row, version):
                return False
            if state not in ("succeeded", "waiting_device", "needs_user", "uncertain", "failed"):
                raise LedgerError(400, "허용되지 않는 실행 결과입니다.")
            worker_error = state == "failed" and result is None and detail == "조회 결과를 확인할 수 없습니다."
            if not worker_error:
                evidence = (row["kind"], row["place"], state, result, detail)
                valid = (is_shop_outcome(*evidence, product_query=row["product_query"])
                         if row["kind"] in SHOP_KINDS else is_public_outcome(*evidence))
                if not valid:
                    raise LedgerError(400, "허용된 실행 결과 근거가 필요합니다.")
            if state == "succeeded" and row["product_query"] is not None:
                total = db.execute("SELECT count(*) FROM product_search_progress WHERE task_id=?", (task_id,)).fetchone()[0]
                if total != len(SEARCH_STAGES):
                    raise LedgerError(400, "검색 실행 확인이 끝나지 않았습니다.")
                db.execute("INSERT INTO product_search_progress(task_id,stage,observed_at,item_count) VALUES(?,?,?,?)",
                           (task_id, "results_read", time.time(), len(result.split("\n")) - 1))
            db.execute("UPDATE tasks SET state=?,result=?,detail=?,version=version+1,updated_at=? WHERE id=?",
                       (state, result or None, detail or None, time.time(), task_id))
            return True

    def recover(self):
        with self._transaction() as db:
            self._expire(db)
            db.execute("""UPDATE tasks SET state='needs_user',version=version+1,updated_at=?,
                          detail='맥이 중단되었습니다. 실행 대상을 확인한 뒤 이어가세요.'
                          WHERE state='running' AND kind!='mock_order'""", (time.time(),))
            for row in db.execute("SELECT id FROM tasks WHERE kind='mock_order' AND state='uncertain'").fetchall():
                self._reconcile_mock(db, row["id"])
