"""Read-only public product search on the Mac. Only the validated query leaves the device."""
import json
import re
import subprocess
import time
import unicodedata
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import quote

_ORIGIN = "https://www.10x10.co.kr"
_SEARCH = _ORIGIN + "/search/renewal/index.asp?rect="
_PRODUCT = re.compile(re.escape(_ORIGIN + "/shopping/category_prd.asp?itemid=") + r"([1-9][0-9]{0,9})")
_QUERY = re.compile(r"[A-Za-z0-9가-힣 +./()×-]{2,64}")
_PRIVATE = re.compile(
    r"//|www\.|[A-Za-z0-9-]+\.[A-Za-z]{2,}(?![A-Za-z])"
    r"|(?:[0-9][ ()./-]*){9,}"
    r"|(?:전화번호|주민등록|계좌번호|카드번호|비밀번호|배송지|집주소|받는\s*사람|수령인|우편번호)"
    r"|주소\s+[가-힣0-9]+(?:로|길)\s*[0-9]+"
    r"|[가-힣]+(?:시|구|읍|면)\s+[가-힣0-9]+(?:번길|로|길|동|리)\s*[0-9]+"
    r"|(?:[가-힣]{3,}(?<!프)로|[가-힣0-9]+(?:대로|길))\s*[0-9]+"
    r"|[가-힣]+(?:동|리)\s*[0-9]+-[0-9]+"
    r"|[0-9]+동\s*[0-9]+호",
    re.IGNORECASE,
)
_PAGE_BYTES = 1_500_000
_RESULT_LIMIT = 5
_CONDITION = "상품 상세 표시가 · 옵션별 가격, 쿠폰 적용 조건과 배송비는 판매 페이지에서 확인"


def validate_product_query(value):
    """Keep simple product keywords, rejecting controls and recognizable personal identifiers."""
    error = "상품명과 규격을 2~64자로 입력해 주세요. 개인정보와 링크는 사용할 수 없어요."
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError(error)
    text = re.sub(" +", " ", unicodedata.normalize("NFC", value)).strip(" ")
    if not _QUERY.fullmatch(text) or not re.search("[A-Za-z가-힣]", text) or _PRIVATE.search(text):
        raise ValueError(error)
    return text


class _CatalogueHTML(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.records = []
        self.description = ""
        self.in_json = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "script":
            self.in_json = values.get("type") == "application/ld+json"
        elif tag == "meta" and values.get("name") == "description":
            self.description = values.get("content") or ""

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_json = False

    def handle_data(self, data):
        if self.in_json:
            try:
                record = json.loads(data)
            except (ValueError, RecursionError):
                return
            if isinstance(record, dict):
                self.records.append(record)


def _fetch_page(url, deadline):
    # stdin keeps the private product keyword out of the process argument list.
    # curl ignores .curlrc, never follows redirects, and enforces a wall-clock limit.
    remaining = min(4.0, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError
    process = subprocess.run([
        "/usr/bin/curl", "-q", "--silent", "--proto", "=https", "--globoff",
        "--user-agent", "PobiProductSearch/1.0", "--max-time", f"{remaining:.3f}",
        "--max-filesize", str(_PAGE_BYTES), "--write-out", r"\n%{http_code} %{content_type}",
        "--config", "-",
    ], input=f'url = "{url}"\n'.encode("ascii"), stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, timeout=remaining + 0.25, check=False)
    body, _, metadata = process.stdout.rpartition(b"\n")
    if (process.returncode or len(body) > _PAGE_BYTES or
            metadata.partition(b";")[0].strip().lower() != b"200 text/html"):
        raise OSError("상품 페이지를 읽을 수 없어요.")
    return body.decode("utf-8")


def _name(value):
    if not isinstance(value, str):
        return ""
    name = " ".join(unescape(value).split())
    if len(name) > 180 or any(unicodedata.category(char).startswith("C") for char in name):
        return ""
    return name


def _catalogue_links(page, query):
    for record in page.records:
        if record.get("@type") != "ItemList" or record.get("name") != query + " 검색결과":
            continue
        rows = record.get("itemListElement")
        if not isinstance(rows, list):
            continue
        links = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("@type") != "ListItem":
                continue
            url, name = row.get("url"), _name(row.get("name"))
            if isinstance(url, str) and _PRODUCT.fullmatch(url) and name:
                links.setdefault(url, name)
                if len(links) >= _RESULT_LIMIT:
                    break
        return links
    return {}


def _current_offer(page, url, name):
    sku = _PRODUCT.fullmatch(url)[1]
    for product in page.records:
        if (product.get("@type") != "Product" or product.get("sku") != sku or
                _name(product.get("name")) != name):
            continue
        offer = product.get("offers")
        if not isinstance(offer, dict) or offer.get("@type") != "Offer":
            continue
        price = str(offer.get("price"))
        if (offer.get("url") == url and offer.get("priceCurrency") == "KRW" and
                offer.get("availability") == "https://schema.org/InStock" and
                re.fullmatch(r"[1-9][0-9]{0,8}", price)):
            return {"name": name, "url": url, "price": int(price), "condition": _CONDITION}
    return None


def search_web(query):
    query = validate_product_query(query)
    result = {"source": "텐바이텐", "searched_at": datetime.now(timezone.utc).isoformat(),
              "items": [], "status": "unavailable"}
    deadline = time.monotonic() + 10
    read_errors = (OSError, subprocess.TimeoutExpired, UnicodeError, ValueError, AssertionError)
    try:
        search = _CatalogueHTML(_fetch_page(_SEARCH + quote(query, safe=""), deadline))
    except read_errors:
        return result
    if search.description.startswith(query + " 관련 상품 0개를"):
        result["status"] = "empty"
        return result
    for url, name in _catalogue_links(search, query).items():
        if time.monotonic() >= deadline:
            break
        try:
            offer = _current_offer(_CatalogueHTML(_fetch_page(url, deadline)), url, name)
        except read_errors:
            continue
        if offer:
            result["items"].append(offer)
    if result["items"]:
        result["status"] = "ok"
    return result
