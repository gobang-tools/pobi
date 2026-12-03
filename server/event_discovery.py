"""Read current free reservations from one public Seoul listing without an account."""
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from tls_context import client_tls_context

ORIGIN = "https://yeyak.seoul.go.kr"
DETAIL_PATH = "/web/reservation/selectReservView.do"
KST = timezone(timedelta(hours=9))


class _Cards(HTMLParser):
    def __init__(self, now):
        super().__init__(convert_charrefs=True)
        self.today = datetime.fromtimestamp(now, KST).date()
        self.rows = {}
        self.card = None
        self.seen = False

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        self.card = None
        a = dict(attrs)
        link = urlsplit(a.get("href") or "")
        if link.scheme or link.netloc or link.path != DETAIL_PATH or "item" not in (a.get("class") or "").split():
            return
        ids = parse_qs(link.query).get("rsv_svc_id", [])
        title = " ".join((a.get("title") or "").split())
        if len(ids) != 1 or not re.fullmatch(r"S[0-9]{18}", ids[0]) or not 1 <= len(title) <= 180:
            return
        self.seen = True
        self.card = ids[0], title, []

    def handle_data(self, data):
        if self.card and data.strip():
            self.card[2].append(" ".join(data.split()))

    def handle_endtag(self, tag):
        if tag != "a" or not self.card:
            return
        key, title, parts = self.card
        self.card = None
        if "무료" not in parts or "접수중" not in parts or "접수기간" not in parts:
            return
        period = " ".join(parts[parts.index("접수기간")+1:])
        dates = re.match(r"(\d{4}\.\d{2}\.\d{2})\s*~\s*(\d{4}\.\d{2}\.\d{2})(?:\s|$)", period)
        if not dates:
            return
        try:
            start, last = (datetime.strptime(d, "%Y.%m.%d").replace(tzinfo=KST) for d in dates.groups())
        except ValueError:
            return
        if not start.date() <= self.today <= last.date() or len(self.rows) >= 24:
            return
        url = f"{ORIGIN}{DETAIL_PATH}?rsv_svc_id={key}"
        self.rows["seoul-"+key] = {"title": title, "kind": "reservation", "organizer": "서울시 공공서비스예약",
            "source_url": url, "form_url": url, "auto_supported": False, "date_only": True,
            "closes_at": (last + timedelta(days=1)).isoformat(),
            "announcement": "서울시 예약내역에서 확인", "detail": "서울시에서 접수 중으로 표시한 무료 예약이에요. 잔여 회차와 참여 조건은 공식 예약 화면에서 확인하세요."}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def discover(now, fetch=None):
    if fetch is None:
        request = Request(ORIGIN + "/web/main.do", headers={"Accept-Language": "ko-KR"})
        with build_opener(_NoRedirect(), HTTPSHandler(context=client_tls_context())).open(request, timeout=6) as response:
            data = response.read(2_000_001)
    else:
        data = fetch()
    if len(data) > 2_000_000:
        raise ValueError("listing too large")
    parser = _Cards(now)
    parser.feed(data.decode("utf-8"))
    parser.close()
    if not parser.seen:
        raise ValueError("listing changed")
    return parser.rows
