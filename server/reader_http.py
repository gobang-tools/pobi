"""Anonymous reader surface, served on a separate loopback listener."""
import json
import re
import sqlite3
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from product_web import validate_product_query

_ASSETS = Path(__file__).with_name("reader_assets")
_PAGE = re.compile(r"/([bc])/([a-f0-9]{32})")
_EVENT = re.compile(r"/c/([a-f0-9]{32})/events")
_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
_MAX_WON = 999_999_999


def _offer_card(offer, article=False):
    name = escape(offer["name"])
    price = offer["price"]
    shipping = offer["shipping"]
    if type(price) is not int or not 0 <= price <= _MAX_WON:
        raise ValueError("invalid price")
    if shipping is not None and (type(shipping) is not int or not 0 <= shipping <= _MAX_WON):
        raise ValueError("invalid shipping")
    if article:
        delivery = ("배송비 확인 필요" if shipping is None else
                    f"배송비 {shipping:,}원 = {price + shipping:,}원")
        return f"<dt>{name}</dt><dd>상품 금액 {price:,}원 · {delivery}</dd>"
    ship_value = "" if shipping is None else str(shipping)
    ship_label = "배송비 · 확인 필요" if shipping is None else "배송비"
    return f"""<fieldset data-price="{price}">
      <legend>{name}</legend>
      <p class="base">상품 금액 <strong>{price:,}원</strong></p>
      <div class="amounts">
        <label>내 쿠폰 할인액<span><input name="coupon" type="text" inputmode="numeric"
          value="0" required maxlength="9" pattern="[0-9]+" autocomplete="off">원</span></label>
        <label>{ship_label}<span><input name="shipping" type="text" inputmode="numeric"
          value="{ship_value}" required maxlength="9" pattern="[0-9]+" placeholder="직접 입력" autocomplete="off">원</span></label>
      </div></fieldset>"""


def normalize_reader_origin(value):
    if value is None or value == "":
        return None
    # Validate the raw text first. urlsplit quietly strips some control characters.
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9.:/\[\]-]{1,300}", value):
        raise ValueError("invalid reader origin")
    parts = urlsplit(value)
    host = parts.hostname
    if not host or len(host) > 253 or parts.path not in ("", "/") or parts.netloc.endswith(":"):
        raise ValueError("invalid reader origin")
    if parts.scheme != "https" and not (parts.scheme == "http" and host in ("127.0.0.1", "::1", "localhost")):
        raise ValueError("reader origin must use HTTPS or a loopback preview")
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if host != "::1" and not all(re.fullmatch(label, part) for part in host.split(".")):
        raise ValueError("invalid reader hostname")
    # Reject text after bracketed IPv6 hosts and normalize browser-default ports.
    authority = "[::1]" if host == "::1" else host
    if not re.fullmatch(re.escape(authority) + r"(?::[0-9]{1,5})?", parts.netloc.lower()):
        raise ValueError("invalid reader authority")
    port = parts.port
    if port == 0:
        raise ValueError("invalid reader port")
    if port is not None and port != (443 if parts.scheme == "https" else 80):
        authority += f":{port}"
    return f"{parts.scheme}://{authority}"


def reader_listener(port, store, origin=None):
    expected_origin = normalize_reader_origin(origin)
    # A single bounded bucket also works behind a proxy without trusting forwarded IPs.
    event_lock = Lock()
    tokens = 120.0
    updated = monotonic()

    def accept_event():
        nonlocal tokens, updated
        with event_lock:
            now = monotonic()
            tokens = min(120.0, tokens + 10 * (now - updated))
            updated = now
            if tokens < 1:
                return False
            tokens -= 1
            return True

    templates = {kind: Template((_ASSETS / filename).read_text(encoding="utf-8"))
                 for kind, filename in (("b", "blog.html"), ("c", "reader.html"))}
    assets = {"/reader-assets/reader.css": ("text/css", (_ASSETS / "reader.css").read_bytes()),
              "/reader-assets/reader.js": ("text/javascript", (_ASSETS / "reader.js").read_bytes())}

    class ReaderHandler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass  # Avoid retaining reader IP addresses, URLs, and proposed products.

        def reply(self, code, data=b"", mime="text/plain", extra=()):
            self.send_response(code)
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; "
                             "script-src 'self'; connect-src 'self'; base-uri 'none'; "
                             "form-action 'none'; frame-ancestors 'none'")
            for key, value in extra:
                self.send_header(key, value)
            self.end_headers()
            if data and self.command != "HEAD":
                self.wfile.write(data)

        def do_GET(self):
            path = self.path.partition("?")[0]
            if path in assets:
                mime, data = assets[path]
                return self.reply(200, data, mime)
            match = _PAGE.fullmatch(path)
            if not match:
                return self.reply(404)
            kind, slug = match.groups()
            try:
                page = store.reader_page(slug)
                if page is None:
                    return self.reply(404, "이 비교표를 찾을 수 없어요. 블로그에서 링크를 다시 확인해 주세요.".encode())
                if len(page["offers"]) != 2:
                    raise ValueError("invalid comparison")
                body = templates[kind].substitute(
                    title=escape(page["title"]), day=escape(page["day"]), slug=slug,
                    sample="예시 가격 · " if page["sample"] else "",
                    offers="".join(_offer_card(offer, article=kind == "b") for offer in page["offers"]))
            except (ValueError, TypeError, AttributeError, KeyError, sqlite3.Error):
                return self.reply(503, "비교표를 준비하고 있어요. 잠시 후 다시 열어 주세요.".encode())
            return self.reply(200, body.encode(), "text/html")

        do_HEAD = do_GET

        def do_POST(self):
            match = _EVENT.fullmatch(self.path)
            if not match:
                return self.reply(404)
            if self.headers.get_all("Origin") != [self.server.reader_origin]:
                return self.reply(403)
            if self.headers.get_content_type() != "application/json":
                return self.reply(415)
            lengths = self.headers.get_all("Content-Length", [])
            if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                    or not re.fullmatch(r"[0-9]{1,4}", lengths[0]) or int(lengths[0]) > 2048):
                return self.reply(413)
            if not accept_event():
                return self.reply(429, extra=(("Retry-After", "1"),))
            try:
                body = json.loads(self.rfile.read(int(lengths[0])))
                if not isinstance(body, dict):
                    return self.reply(400)
                kind = body.get("kind")
                if kind not in ("open", "calculate", "request") or not isinstance(body.get("event_id"), str):
                    raise ValueError
                keys = {"kind", "event_id", "product"} if kind == "request" else {"kind", "event_id"}
                if set(body) != keys or not _ID.fullmatch(body["event_id"]):
                    raise ValueError
                product = validate_product_query(body["product"]) if kind == "request" else None
                store.reader_event(match[1], kind, body["event_id"], product)
            except sqlite3.Error:
                return self.reply(503, extra=(("Retry-After", "1"),))
            except KeyError:
                return self.reply(404)
            except (ValueError, RecursionError):
                return self.reply(400)
            return self.reply(HTTPStatus.NO_CONTENT)

    server = ThreadingHTTPServer(("127.0.0.1", port), ReaderHandler)
    server.reader_origin = expected_origin or f"http://127.0.0.1:{server.server_port}"
    return server
