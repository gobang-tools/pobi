import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from event_applications import Applications
from event_discovery import discover
from ledger import LedgerError


class Discover(unittest.TestCase):
    def test_seoul_official_free_current_only_and_deduplicate(self):
        now = datetime.fromisoformat("2026-11-28T23:59:00+09:00").timestamp()
        def card(key, status="접수중", price="무료", period="2026.11.28 ~ 2026.11.28", host=""):
            return (f'<a class="item" title="산책" href="{host}/web/reservation/selectReservView.do?rsv_svc_id=S{key:018d}">'
                    f'<span>{status}</span><span>{price}</span><li><b>접수기간</b> {period}</li></a>')
        html = ''.join([card(1), card(1), card(2, price="유료"), card(3, status="접수마감"),
                        card(4, period="2026.11.30 ~ 2026.12.30"), card(5, host="https://other.example"),
                        card(6, period="2026.11.24 ~ 2026.11.31")]).encode()
        found = discover(now, lambda: html)
        self.assertEqual(len(found), 1)
        row = next(iter(found.values()))
        self.assertFalse(row["auto_supported"])
        self.assertTrue(row["date_only"])
        self.assertEqual(row["closes_at"], "2026-11-29T00:00:00+09:00")
        self.assertEqual(discover(now+60, lambda: html), {})
        for bad in (b'<p>error</p>', b'x'*2_000_001):
            with self.assertRaises(ValueError):
                discover(now, lambda data=bad: data)

    def test_cache_and_offline_preserve_readable_catalog(self):
        now = [datetime.fromisoformat("2026-11-28T11:00:00+09:00").timestamp()]
        calls = []
        def fetch(at):
            calls.append(at)
            if len(calls) > 1:
                raise OSError("offline")
            return {"seoul-new":{"title":"주말 산책","closes_at":"2026-12-12T00:00:00+09:00",
                    "source_url":"https://yeyak.seoul.go.kr/test","auto_supported":False}}
        with TemporaryDirectory() as temp:
            db = Applications(Path(temp)/"events", clock=lambda:now[0], discoverer=fetch)
            self.assertTrue(any(e["id"]=="seoul-new" for e in db.discover()["events"]))
            db.discover()
            self.assertEqual(len(calls), 1)
            now[0] += 61
            with self.assertRaises(LedgerError):
                db.discover()
            self.assertTrue(any(e["id"]=="seoul-new" for e in db.list()["events"]))
            now[0] += 86400
            self.assertFalse(any(e["id"]=="seoul-new" for e in db.list()["events"]))
