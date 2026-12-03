"""Owner-local, network-free receipt and shortcut storage. Prices are confirmed line totals in KRW."""
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

STORES = ("coupang", "naver")
REVERSALS = ("cancelled", "returned")
_REQUEST_ID = re.compile(r"[a-f0-9]{48}|(?i:[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS creator_drafts (
    id TEXT PRIMARY KEY, content TEXT NOT NULL, created_at TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders (
    receipt TEXT PRIMARY KEY, store TEXT NOT NULL, day TEXT NOT NULL, reversed INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lines (
    receipt TEXT NOT NULL REFERENCES orders(receipt) ON DELETE CASCADE,
    key TEXT NOT NULL, product_id TEXT NOT NULL, name TEXT NOT NULL, option TEXT NOT NULL,
    quantity INTEGER NOT NULL, paid INTEGER, PRIMARY KEY(receipt, key)
);
CREATE INDEX IF NOT EXISTS lines_by_key ON lines(key);
CREATE TABLE IF NOT EXISTS reversed_variants (
    receipt TEXT NOT NULL REFERENCES orders(receipt) ON DELETE CASCADE,
    key TEXT NOT NULL, PRIMARY KEY(receipt, key)
);
CREATE TABLE IF NOT EXISTS shortcuts (
    key TEXT PRIMARY KEY, state TEXT NOT NULL, name TEXT, quantity INTEGER,
    preferred_store TEXT, budget INTEGER
);
CREATE TABLE IF NOT EXISTS shortcut_uses (
    request_id TEXT PRIMARY KEY, key TEXT NOT NULL, used_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS uses_by_key ON shortcut_uses(key, used_at);
"""
_ITEMS = """
WITH ranked AS (
    SELECT l.*, o.day, o.store,
           COUNT(*) OVER (PARTITION BY l.key) AS count,
           ROW_NUMBER() OVER (PARTITION BY l.key ORDER BY o.day DESC, o.receipt) AS position
      FROM lines l JOIN orders o USING (receipt)
), usage AS (
    SELECT key, COUNT(*) AS uses, MAX(used_at) AS last_used FROM shortcut_uses GROUP BY key
)
SELECT r.key, r.product_id, r.name AS product_name, COALESCE(s.name, r.name) AS name,
       r.option, r.count, r.quantity AS last_quantity, COALESCE(s.quantity,r.quantity) AS quantity,
       r.paid AS last_paid, r.day AS last_date, r.store AS last_store, s.budget, s.preferred_store,
       COALESCE(u.uses, 0) AS uses, u.last_used,
       COALESCE(s.state, CASE WHEN r.count >= 2 THEN 'suggested' ELSE 'purchased' END) AS state
  FROM ranked r LEFT JOIN shortcuts s USING (key) LEFT JOIN usage u USING (key) WHERE position=1
"""


def _seoul_today():
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def _digest(*parts):
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _text(value, limit=240):
    if isinstance(value, str) and 0 < len(value.strip()) <= limit and value.strip().isprintable():
        return value.strip()
    return None


def _integer(value, minimum):
    return type(value) is int and minimum <= value <= 9223372036854775807


def _store(value):
    if value not in STORES:
        raise ValueError("지원하는 판매처를 선택하세요.")
    return value


def _group_lines(items):
    """A receipt snapshot can list the same exact variant on multiple lines."""
    grouped = {}
    reversals = set()
    skipped = 0
    if not isinstance(items, list):
        return grouped, reversals, 1
    for item in items:
        if not isinstance(item, dict):
            skipped += 1
            continue
        product = _text(item.get("product_id"))
        name = _text(item.get("name"))
        option = _text(item.get("option"))
        quantity = item.get("quantity")
        if not product or not option:
            skipped += 1
            continue
        key = _digest(product, option)
        status = item.get("status", "completed")
        if status in REVERSALS:
            reversals.add(key)
            continue
        if status != "completed" or not name or not _integer(quantity, 1):
            skipped += 1
            continue
        paid = item.get("paid")
        if not _integer(paid, 0):
            paid = None
        if key in grouped:
            _, _, _, previous_quantity, previous_paid = grouped[key]
            quantity += previous_quantity
            paid = None if None in (paid, previous_paid) else paid + previous_paid
            if not _integer(quantity, 1) or (paid is not None and not _integer(paid, 0)):
                raise ValueError("영수증 합계가 저장 범위를 넘었습니다.")
        grouped[key] = (product, name, option, quantity, paid)
    return grouped, reversals, skipped


def prepare_private_file(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise PermissionError("구매내역은 소유자 전용 폴더(0700)에 저장하세요.")
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise PermissionError("구매내역 파일의 소유자를 확인하세요.")
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


class RepurchaseStore:
    """One private SQLite sidecar per owner/data source. Operations use fresh connections."""

    def __init__(self, path, *, today=None):
        self.path = Path(path)
        self._today = today or _seoul_today
        prepare_private_file(self.path)
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _prune_shortcuts(db):
        db.execute("DELETE FROM shortcuts WHERE NOT EXISTS (SELECT 1 FROM lines WHERE lines.key=shortcuts.key)")
        db.execute("DELETE FROM shortcut_uses WHERE NOT EXISTS (SELECT 1 FROM lines WHERE lines.key=shortcut_uses.key)")

    def _prune(self, db, today):
        start = (today - timedelta(days=89)).isoformat()
        db.execute("DELETE FROM orders WHERE day < ?", (start,))
        self._prune_shortcuts(db)
        return start

    def sync_orders(self, orders, *, today=None):
        """Merge each observed (order,variant). Omitted orders/variants indicate incomplete coverage.

        Each provided variant describes all its receipt lines for the observation. Omit
        unknown variants from partial reads. A terminal order observation wins over any
        completed snapshot, including one replayed later.
        """
        if not isinstance(orders, list):
            raise TypeError("주문 목록을 입력하세요.")
        today = today or self._today()
        end = today.isoformat()
        imported = skipped = 0
        with self._transaction() as db:
            start = self._prune(db, today)
            for order in orders:
                if not isinstance(order, dict):
                    skipped += 1
                    continue
                store = order.get("store")
                receipt_id = _text(order.get("order_id"))
                status = order.get("status")
                if store not in STORES or not receipt_id or status not in ("completed", *REVERSALS):
                    skipped += 1
                    continue
                receipt = _digest(store, receipt_id)
                existing = db.execute("SELECT day, reversed FROM orders WHERE receipt=?", (receipt,)).fetchone()
                if status in REVERSALS:
                    # Undated terminal notices may arrive before the completed snapshot.
                    day = existing["day"] if existing else order.get("date", end)
                else:
                    day = order.get("date")
                try:
                    day = date.fromisoformat(day).isoformat()
                except (TypeError, ValueError):
                    skipped += 1
                    continue
                if not start <= day <= end or (existing and existing["reversed"]):
                    skipped += 1
                    continue
                if status in REVERSALS:
                    db.execute("INSERT INTO orders VALUES(?,?,?,1) ON CONFLICT(receipt) DO UPDATE SET reversed=1",
                               (receipt, store, day))
                    db.execute("DELETE FROM lines WHERE receipt=?", (receipt,))
                else:
                    grouped, reversals, invalid = _group_lines(order.get("items"))
                    skipped += invalid
                    if not (grouped or reversals):
                        continue
                    db.execute("INSERT INTO orders VALUES(?,?,?,0) ON CONFLICT(receipt) DO UPDATE SET day=excluded.day",
                               (receipt, store, day))
                    for key in reversals:
                        db.execute("INSERT OR IGNORE INTO reversed_variants VALUES(?,?)", (receipt, key))
                        db.execute("DELETE FROM lines WHERE receipt=? AND key=?", (receipt, key))
                    # A mixed receipt snapshot can explicitly report remaining units of the
                    # affected variant. A later stale, completed-only replay cannot overwrite them.
                    blocked = {row["key"] for row in db.execute(
                        "SELECT key FROM reversed_variants WHERE receipt=?", (receipt,))} - reversals
                    db.executemany(
                        """INSERT INTO lines VALUES(?,?,?,?,?,?,?) ON CONFLICT(receipt,key)
                           DO UPDATE SET name=excluded.name, quantity=excluded.quantity,
                                         paid=CASE WHEN excluded.quantity=lines.quantity
                                                   THEN COALESCE(excluded.paid,lines.paid)
                                                   ELSE excluded.paid END""",
                        ((receipt, key, *fields) for key, fields in grouped.items() if key not in blocked))
                imported += 1
            self._prune_shortcuts(db)
        return {"processed": imported, "skipped": skipped}

    def items(self):
        with self._transaction() as db:
            self._prune(db, self._today())
            return [dict(row) for row in db.execute(_ITEMS + " ORDER BY r.day DESC, r.key")]

    def history(self, store=None):
        where, args = ("", ()) if store is None else (" WHERE o.store=?", (_store(store),))
        with self._transaction() as db:
            self._prune(db, self._today())
            rows = db.execute("""SELECT l.key, o.store, o.day AS date, l.product_id, l.name,
                                        l.option, l.quantity, l.paid
                                   FROM lines l JOIN orders o USING (receipt)""" + where +
                              " ORDER BY o.day DESC, o.receipt, l.key", args)
            return [dict(row) for row in rows]

    def clear_history(self, store=None):
        where, args = ("", ()) if store is None else (" WHERE store=?", (_store(store),))
        with self._transaction() as db:
            removed = db.execute("DELETE FROM orders" + where, args).rowcount
            self._prune_shortcuts(db)
            return {"cleared": removed}

    def preview_draft(self, content, now):
        # Keep the exact reviewed amounts through retries and later price changes.
        key = _digest(content)
        stamp = now.isoformat()
        with self._transaction() as db:
            db.execute("DELETE FROM creator_drafts WHERE saved=0 AND created_at < ?",
                       ((now - timedelta(days=1)).isoformat(),))
            db.execute("""INSERT INTO creator_drafts(id,content,created_at) VALUES(?,?,?)
                       ON CONFLICT(id) DO UPDATE SET created_at=excluded.created_at WHERE saved=0""",
                       (key, json.dumps(content, ensure_ascii=False), stamp))
        return {**content, "id": key}

    def save_draft(self, key, now):
        with self._transaction() as db:
            updated = db.execute("""UPDATE creator_drafts SET saved=1
                                 WHERE id=? AND (saved=1 OR created_at>=?)""",
                                 (key, (now - timedelta(days=1)).isoformat()))
            if not updated.rowcount:
                raise KeyError(key)

    def saved_draft(self, key):
        with self._transaction() as db:
            row = db.execute("SELECT content FROM creator_drafts WHERE id=? AND saved=1", (key,)).fetchone()
            return json.loads(row["content"]) if row else None

    def drafts(self):
        with self._transaction() as db:
            return [{**json.loads(row["content"]), "id": row["id"]} for row in
                    db.execute("SELECT id,content FROM creator_drafts WHERE saved=1 ORDER BY created_at DESC,id")]

    def record_use(self, key, request_id):
        """Record a confirmed comparison once. A checkout or purchase is a separate event."""
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise ValueError("가격 비교 요청 번호를 확인하세요.")
        request_id = request_id.lower()
        with self._transaction() as db:
            self._prune(db, self._today())
            if not db.execute("SELECT 1 FROM lines WHERE key=? LIMIT 1", (key,)).fetchone():
                raise KeyError(key)
            prior = db.execute("SELECT key FROM shortcut_uses WHERE request_id=?", (request_id,)).fetchone()
            if prior:
                if prior["key"] != key:
                    raise ValueError("다른 상품에서 사용한 가격 비교 요청 번호입니다.")
                return
            db.execute("""INSERT INTO shortcut_uses VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))""",
                       (request_id, key))

    def configure(self, key, action, **changes):
        if action not in ("pin", "hide", "edit", "delete"):
            raise ValueError("바로가기 작업을 확인하세요.")
        if set(changes) - {"name", "quantity", "preferred_store", "budget"}:
            raise ValueError("지원하지 않는 바로가기 설정입니다.")
        if changes and action not in ("edit", "pin"):
            raise ValueError("고정하거나 수정할 때 설정을 바꿀 수 있어요.")
        if "name" in changes:
            changes["name"] = _text(changes["name"], 120)
            if not changes["name"]:
                raise ValueError("이름을 1~120자로 입력하세요.")
        if "quantity" in changes and not _integer(changes["quantity"], 1):
            raise ValueError("수량을 1 이상의 정수로 입력하세요.")
        if changes.get("budget") is not None and not _integer(changes["budget"], 0):
            raise ValueError("예산을 0 이상의 정수로 입력하세요.")
        if changes.get("preferred_store") is not None:
            _store(changes["preferred_store"])

        with self._transaction() as db:
            self._prune(db, self._today())
            current = db.execute(_ITEMS + " AND r.key=?", (key,)).fetchone()
            if not current:
                raise KeyError(key)
            if action == "delete":
                db.execute("DELETE FROM shortcuts WHERE key=?", (key,))
            state = "hidden" if action in ("hide", "delete") else "pinned"
            db.execute("""INSERT INTO shortcuts(key,state) VALUES(?,?)
                          ON CONFLICT(key) DO UPDATE SET state=excluded.state""", (key, state))
            if state == "pinned":
                changes.setdefault("name", current["name"])
                changes.setdefault("quantity", current["quantity"])
            if changes:
                # Field names are validated against the fixed allowlist above.
                assignments = ", ".join(field + "=?" for field in changes)
                db.execute("UPDATE shortcuts SET " + assignments + " WHERE key=?", (*changes.values(), key))
            return dict(db.execute(_ITEMS + " AND r.key=?", (key,)).fetchone())
