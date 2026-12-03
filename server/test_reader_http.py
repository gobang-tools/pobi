import json
import sqlite3
import threading
import unittest
import uuid
from http.client import HTTPConnection
from unittest.mock import patch

from reader_http import normalize_reader_origin, reader_listener

SLUG = "a" * 32
PAGE = "/c/" + SLUG
EVENTS = PAGE + "/events"


class Store:
    def __init__(self):
        self.events = {}

    def reader_page(self, slug):
        if slug == SLUG:
            return {"title": '세제 <무향>', "day": "2026-11-27", "sample": True,
                    "private": "미공개 원본", "offers": [
                        {"name": "쿠팡", "price": 26070, "shipping": 3000},
                        {"name": "네이버", "price": 25500, "shipping": None}]}

    def reader_event(self, slug, kind, event_id, product=None):
        if slug != SLUG:
            raise KeyError(slug)
        self.events.setdefault((slug, event_id), (kind, product))


class ReaderOriginTests(unittest.TestCase):
    def test_origin_matches_browser_serialization(self):
        self.assertIsNone(normalize_reader_origin(None))
        self.assertEqual(normalize_reader_origin("https://News.Example:443/"), "https://news.example")
        self.assertEqual(normalize_reader_origin("http://[::1]:42"), "http://[::1]:42")
        for origin in ("https://read.example/path", "https://user@read.example", "https://bad_host",
                       "https://read.example?query", "https://read.example#", "https://read.example:99999",
                       "https://[::1]bad", "https://read.example:0", "https://read.example:",
                       "http://read.example", "https://read.exa\nmple"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                normalize_reader_origin(origin)


class ReaderHTTPTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.origin = "https://read.example"
        self.server = reader_listener(0, self.store, self.origin)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode()
        finally:
            conn.close()

    def event(self, body, *, path=EVENTS, origin="https://read.example", mime="application/json"):
        headers = {"Content-Type": mime}
        if origin is not None:
            headers["Origin"] = origin
        return self.request("POST", path, json.dumps(body), headers)[0]

    def test_public_allowlist_and_no_counts_from_prefetch(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, headers, html = self.request("GET", PAGE + "?from=blog")
        self.assertEqual(status, 200)
        self.assertIn("세제 &lt;무향&gt;", html)
        self.assertIn("예시 가격", html)
        self.assertIn("배송비 · 확인 필요", html)
        self.assertNotIn("미공개 원본", html)
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(self.request("HEAD", PAGE)[2], "")
        for path in ("/", "/admin", "/v1/creator/drafts", "/c/invalid", "/c/" + "b" * 32):
            self.assertEqual(self.request("GET", path)[0], 404)
        for asset in ("reader.css", "reader.js"):
            self.assertEqual(self.request("GET", "/reader-assets/" + asset)[0], 200)
        self.assertFalse(self.store.events)

    def test_blog_links_to_its_own_reader_and_does_not_track_or_leak_private_fields(self):
        path = "/b/" + SLUG
        status, _, html = self.request("GET", path)
        self.assertEqual(status, 200)
        self.assertIn(f'href="{PAGE}">내 쿠폰으로 계산하기</a>', html)
        self.assertIn("세제 &lt;무향&gt;", html)
        self.assertIn("쿠팡</dt><dd>상품 금액 26,070원 · 배송비 3,000원 = 29,070원", html)
        self.assertIn("네이버</dt><dd>상품 금액 25,500원 · 배송비 확인 필요", html)
        self.assertIn("예시 가격 · 2026-11-27 확인", html)
        self.assertNotIn("미공개 원본", html)
        self.assertNotIn("<script", html)
        self.assertFalse(self.store.events)
        self.assertEqual(self.request("GET", "/b/" + "b" * 32)[0], 404)
        self.assertEqual(self.event({}, path=path + "/events"), 404)

    def test_origin_shape_and_bounded_input(self):
        event = {"kind": "calculate", "event_id": str(uuid.uuid4())}
        for origin in (None, "https://other.example", "null"):
            self.assertEqual(self.event(event, origin=origin), 403)
        self.assertEqual(self.event(event, mime="text/plain"), 415)
        self.assertEqual(self.event(dict(event, coupon=3000)), 400)
        self.assertEqual(self.event(dict(event, kind="request", product="x" * 5000)), 413)
        self.assertEqual(self.event(dict(event, kind="request", product="bad@example.net")), 400)
        self.assertEqual(self.event(dict(event, kind="request")), 400)
        self.assertEqual(self.event(dict(event, event_id="invalid")), 400)
        self.assertEqual(self.event(event, path="/c/" + "b"*32 + "/events"), 404)
        self.assertEqual(self.event(event, path="/admin"), 404)
        self.assertFalse(self.store.events)

    def test_store_temporarily_unavailable(self):
        with patch.object(self.store, "reader_page", side_effect=sqlite3.OperationalError):
            self.assertEqual(self.request("GET", PAGE)[0], 503)
        with patch.object(self.store, "reader_event", side_effect=sqlite3.OperationalError):
            self.assertEqual(self.event({"kind": "open", "event_id": str(uuid.uuid4())}), 503)
        self.assertFalse(self.store.events)

    def test_bounded_event_rate_recovers(self):
        body = {"kind": "open", "event_id": str(uuid.uuid4())}
        with patch("reader_http.monotonic", return_value=10**9) as clock:
            for _ in range(120):
                self.assertEqual(self.event(body), 204)
            self.assertEqual(self.event(body), 429)
            clock.return_value += 1
            self.assertEqual(self.event(body), 204)

    def test_retries_reach_store_with_stable_ids_and_valid_product(self):
        for kind in ("open", "calculate", "request"):
            event = {"kind": kind, "event_id": str(uuid.uuid4())}
            if kind == "request":
                event["product"] = " 무향   세탁세제 2L "
            for attempt in range(2):
                self.assertEqual(self.event(event), 204)
        self.assertCountEqual(self.store.events.values(),
                              [("open", None), ("calculate", None), ("request", "무향 세탁세제 2L")])


if __name__ == "__main__":
    unittest.main()
