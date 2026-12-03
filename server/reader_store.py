"""Anonymous comparison pages and episode-level interactions, isolated from the owner's orders."""
import json
import re
import secrets
import sqlite3
from contextlib import closing, contextmanager

from product_web import validate_product_query
from repurchase_store import prepare_private_file

_SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    draft TEXT PRIMARY KEY, slug TEXT UNIQUE, snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    draft TEXT NOT NULL REFERENCES episodes(draft), kind TEXT NOT NULL,
    event_id TEXT NOT NULL, product TEXT, PRIMARY KEY(draft,kind,event_id)
);
"""
_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")


class ReaderStore:
    def __init__(self, path):
        self.path = path
        prepare_private_file(path)
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def connection(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def activate(self, draft, projection):
        # Only reader_projection supplies snapshots. The owner confirms these fields before issuing a link.
        with self.connection(write=True) as db:
            db.execute("""INSERT INTO episodes(draft,slug,snapshot) VALUES (?,?,?)
                          ON CONFLICT(draft) DO UPDATE SET slug=coalesce(episodes.slug,excluded.slug),
                          snapshot=excluded.snapshot""",
                       (draft, secrets.token_hex(16), json.dumps(projection, ensure_ascii=False)))

    def close(self, draft):
        with self.connection(write=True) as db:
            db.execute("UPDATE episodes SET slug=NULL WHERE draft=?", (draft,))

    def reader_page(self, slug):
        with self.connection() as db:
            row = db.execute("SELECT snapshot FROM episodes WHERE slug=?", (slug,)).fetchone()
            return json.loads(row[0]) if row else None

    def reader_event(self, slug, kind, event_id, product=None):
        if kind not in ("open", "calculate", "request") or not isinstance(event_id, str) or not _ID.fullmatch(event_id):
            raise ValueError("잘못된 활동 번호입니다.")
        if kind == "request":
            product = validate_product_query(product)
        elif product is not None:
            raise ValueError("상품 요청에서만 이름을 받을 수 있어요.")
        with self.connection(write=True) as db:
            episode = db.execute("SELECT draft FROM episodes WHERE slug=?", (slug,)).fetchone()
            if not episode:
                raise KeyError("닫힌 비교표입니다.")
            key = episode[0], kind, event_id
            prior = db.execute("SELECT product FROM events WHERE draft=? AND kind=? AND event_id=?", key).fetchone()
            if prior and prior[0] != product:
                raise ValueError("다른 요청에 사용된 번호입니다.")
            if prior is None:
                db.execute("INSERT INTO events VALUES(?,?,?,?)", (*key, product))

    def summaries(self):
        summaries = {}
        with self.connection() as db:
            for draft, slug in db.execute("SELECT draft,slug FROM episodes"):
                summaries[draft] = {"slug": slug, "opens": 0, "calculations": 0, "requests": []}
            for draft, kind, product, count in db.execute(
                """SELECT draft,kind,product,count(*) AS n FROM events
                   GROUP BY draft,kind,product ORDER BY n DESC,product"""
            ):
                if kind == "request":
                    summaries[draft]["requests"].append({"product": product, "count": count})
                else:
                    summaries[draft]["opens" if kind == "open" else "calculations"] = count
        return summaries
