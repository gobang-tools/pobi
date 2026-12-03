"""Render local editorial drafts from comparable price observations only."""
import re
from datetime import date, datetime, timezone

from ledger import LedgerError
from product_web import _PRIVATE
from repurchase_price import _PRODUCT_LINKS, KST, STORES

_DISPLAY = {"텐바이텐", "쿠팡", "토스쇼핑"}
_CHECKOUT = set(STORES.values())
_PILOT_STORES = {"G마켓 CJ온스타일", "아토앤오투 공식몰"}
_MONEY = r"(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3}){0,3})"
_DISPLAY_LINE = re.compile(rf"(텐바이텐|쿠팡|토스쇼핑) · 표시가 ({_MONEY})원")
_CHECKOUT_LINE = re.compile(r"(쿠팡|네이버) · .+ · ([0-9-]{10} [0-9:]{5}) KST")
_FORMULA = re.compile(rf"상품 ({_MONEY})원 − 적용 쿠폰 ({_MONEY})원 "
                      rf"\+ 배송비 ({_MONEY})원 = ({_MONEY})원")
_SOURCE_URL = re.compile(r"https://www\.10x10\.co\.kr/shopping/category_prd\.asp\?itemid=[1-9][0-9]{0,9}")
_SCOPES = {
    "예시 주문서로 계산한 금액": (True, True),
    "샘플 주문서로 계산한 예시": (True, True),
    "내 쿠폰과 배송비를 반영한 예상 금액": (True, False),
    "조회한 계정의 쿠폰과 배송비를 포함한 결제 예상액": (True, False),
    "상품 화면에 나온 가격": (False, False),
    "상품 화면 표시가": (False, False),
}


def _projection(title, day, sample, offers):
    if (not isinstance(title, str) or not 1 <= len(title) <= 350 or not title.strip()
            or not title.isprintable() or _PRIVATE.search(title)
            or re.search(r"@|주문\s*(번호|ID)|https?:", title, re.IGNORECASE)
            or type(sample) is not bool or not isinstance(offers, list) or len(offers) != 2):
        return None
    try:
        if date.fromisoformat(day).isoformat() != day:
            return None
    except (TypeError, ValueError):
        return None
    names, clean = set(), []
    for row in offers:
        if not isinstance(row, dict) or set(row) != {"name", "price", "shipping"}:
            return None
        name, price, shipping = row["name"], row["price"], row["shipping"]
        if not isinstance(name, str) or name in names or type(price) is not int or not 0 <= price <= 999999999:
            return None
        if shipping is not None and (type(shipping) is not int or not 0 <= shipping <= 999999999):
            return None
        names.add(name)
        clean.append({"name": name, "price": price, "shipping": shipping})
    if all(row["shipping"] is None for row in clean):
        if not names <= _DISPLAY or sample or any(row["price"] == 0 for row in clean):
            return None
    elif ((names != _CHECKOUT and not (names == _PILOT_STORES and not sample))
          or any(row["shipping"] is None for row in clean)):
        return None
    return {"title": title, "day": day, "sample": sample, "offers": clean}


def _legacy_offers(lines, day, checkout):
    """Recover only the exact rows written by the two historical renderers."""
    offers = []
    for _ in range(2):
        if not lines:
            return None
        match = (_CHECKOUT_LINE if checkout else _DISPLAY_LINE).fullmatch(lines.pop(0))
        if not match:
            return None
        name, value = match.groups()
        if checkout:
            try:
                checked = datetime.strptime(value, "%Y-%m-%d %H:%M")
            except ValueError:
                return None
            match = _FORMULA.fullmatch(lines.pop(0)) if lines else None
            if checked.date().isoformat() != day or not match:
                return None
            price, discount, shipping, total = (int(n.replace(",", "")) for n in match.groups())
            if discount > price or price - discount + shipping != total:
                return None
        else:
            price, shipping = int(value.replace(",", "")), None
        offers.append({"name": name, "price": price, "shipping": shipping})
        if lines and lines[0].startswith("https://"):
            url = lines.pop(0)
            if checkout:
                store = next(key for key, label in STORES.items() if label == name)
                if not _PRODUCT_LINKS[store].fullmatch(url):
                    return None
            elif name != "텐바이텐" or not _SOURCE_URL.fullmatch(url):
                return None
    return None if lines else offers


def reader_projection(draft):
    """Return a public comparison built solely from a reviewed draft's price evidence."""
    if not isinstance(draft, dict):
        return None
    if "calculator" in draft:
        data = draft["calculator"]
        if not isinstance(data, dict) or set(data) != {"title", "day", "sample", "offers"}:
            return None
        # A sample must keep its label when it crosses into an anonymous page.
        if data["sample"] is not draft.get("sample"):
            return None
        return _projection(**data)
    scope, title, blog = (draft.get(k) for k in ("scope", "title", "blog"))
    if not all(isinstance(s, str) for s in (scope, title, blog)) or len(blog) > 8000:
        return None
    day, _, wording = scope.partition(" KST · ")
    if wording not in _SCOPES:
        return None
    checkout, sample = _SCOPES[wording]
    if draft.get("sample") is not sample:
        return None
    sections = blog.split("\n\n")
    if len(sections) != 4 or sections[:2] != [title + " 가격 비교", scope]:
        return None
    if sample:
        if not title.startswith(("예시 · ", "샘플 · ")):
            return None
        title = title.split(" · ", 1)[1]
    offers = _legacy_offers(sections[2].splitlines(), day, checkout)
    return _projection(title, day, sample, offers)


def _copy(title, scope, prices, evidence, caveat, *, day, offers, sample=False, example=None):
    first, second = prices
    low, high = sorted(prices, key=lambda x: x[1])
    difference = high[1] - low[1]
    result = (f"{low[0]} 쪽이 {difference:,}원 더 저렴해요." if difference else
              f"두 곳 모두 {low[1]:,}원으로 같았어요.")
    heading = ("예시 · " if sample else "") + title
    reel = (f"{heading}, 상품 화면에 나온 가격은 어디가 더 저렴할까요?\n{scope}\n"
            f"{first[0]} {first[1]:,}원, {second[0]} {second[1]:,}원. {result}\n{caveat}")
    if example:
        label, row = example
        subtotal = row["items_total"] - row["discount"]
        kind = "쿠폰가" if row["discount"] else "상품 가격"
        reel = (f"{heading}\n{label} {kind} {subtotal:,}원인데 배송비까지 내면 얼마예요?\n"
                f"배송비 {row['shipping']:,}원을 더하면 {row['total']:,}원이에요.\n{scope}\n{caveat}")
    blog = f"{heading} 가격 비교\n\n{scope}\n\n" + "\n".join(evidence) + f"\n\n{result}\n{caveat}"
    return {"title": heading, "scope": scope, "reel": reel, "blog": blog, "sample": sample,
            "calculator": _projection(title, day, sample, offers)}


def checkout_draft(item, offers, sample):
    prices, evidence, times, selected = [], [], [], []
    for store, label in STORES.items():
        choices = [row for row in offers if row["store"] == store and row["total"] is not None]
        if not choices:
            return None
        row = min(choices, key=lambda r: r["total"])
        checked = datetime.fromisoformat(row["checked_at"]).astimezone(KST)
        selected.append((label, row))
        times.append(checked)
        prices.append((label, row["total"]))
        evidence.append(f"{label} · {row['seller']} · {checked:%Y-%m-%d %H:%M} KST\n"
                        f"상품 {row['items_total']:,}원 − 적용 쿠폰 {row['discount']:,}원 "
                        f"+ 배송비 {row['shipping']:,}원 = {row['total']:,}원")
        if "product_url" in row:
            evidence.append(row["product_url"])
    title = f"{item['product_name']} · {item['option']} · 주문 수량 {item['quantity']}"
    scope = "예시 주문서로 계산한 금액" if sample else "내 쿠폰과 배송비를 반영한 예상 금액"
    scope = f"{min(times):%Y-%m-%d} KST · {scope}"
    reader_offers = [{"name": label, "price": row["items_total"], "shipping": row["shipping"]}
                     for label, row in selected]
    example = max(selected, key=lambda pair: (pair[1]["discount"] > 0, pair[1]["shipping"] > 0))
    return _copy(title, scope, prices, evidence, "계정과 배송 조건에 따라 금액이 달라질 수 있어요.",
                 day=min(times).date().isoformat(), offers=reader_offers, sample=sample, example=example)


def display_draft(body):
    # Input is the matched pair selected in the paired app, not raw task/OCR text.
    error = LedgerError(400, "가격 비교 화면에서 같은 상품을 다시 선택해 주세요.")
    day, title = body.get("day"), body.get("title")
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise error
    except (TypeError, ValueError):
        raise error from None
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200 or not title.isprintable():
        raise error
    prices, evidence = [], []
    for side in ("first", "second"):
        row = body.get(side)
        if not isinstance(row, dict) or set(row) not in ({"source", "price"}, {"source", "price", "url"}):
            raise error
        name, price = row["source"], row["price"]
        if not isinstance(name, str) or name not in _DISPLAY or type(price) is not int or not 1 <= price <= 999999999:
            raise error
        line = f"{name} · 표시가 {price:,}원"
        if "url" in row:
            url = row["url"]
            if (name != "텐바이텐" or not isinstance(url, str) or not _SOURCE_URL.fullmatch(url)):
                raise error
            line += f"\n{url}"
        evidence.append(line)
        prices.append((name, price))
    if prices[0][0] == prices[1][0]:
        raise error
    return _copy(title.strip(), f"{day} KST · 상품 화면에 나온 가격", prices,
                 evidence,
                 "배송비와 내 쿠폰은 주문서에서 확인해 주세요.", day=day,
                 offers=[{"name": name, "price": price, "shipping": None} for name, price in prices])


def pilot_draft():
    """POB-001, frozen public observations in docs/creator/pilot-01/확인기록.md."""
    title = "아토앤오투 프리미엄 세탁세제 · 무향 1L × 2개"
    day = "2026-11-27"
    scope = f"{day} KST · 공개 상품가와 한 묶음 일반 배송비"
    offers = [{"name": "G마켓 CJ온스타일", "price": 24800, "shipping": 3000},
              {"name": "아토앤오투 공식몰", "price": 33900, "shipping": 0}]
    prices = [(row["name"], row["price"] + row["shipping"]) for row in offers]
    lines = [f"{row['name']} · 상품 {row['price']:,}원 + 일반 배송 {row['shipping']:,}원 = {total:,}원"
             for row, (_, total) in zip(offers, prices)]
    caveat = "배송 지역과 주문서의 쿠폰 적용 조건에 따라 달라질 수 있어요."
    draft = _copy(title, scope, prices, lines, caveat, day=day, offers=offers)
    coupon = 1730
    subtotal = offers[0]["price"] - coupon
    total = subtotal + offers[0]["shipping"]
    draft["reel"] = (f"{title}\n쿠폰가 {subtotal:,}원인데 배송비까지 내면 얼마예요?\n"
                     f"G마켓에 안내된 {coupon:,}원 쿠폰을 쓸 수 있다면, 일반 배송비 "
                     f"{offers[0]['shipping']:,}원을 더해 {total:,}원이에요.\n{scope}\n{caveat}")
    return draft


def import_pilot(state_directory):
    """Save the reviewed pilot to the owner library, never enabling public access."""
    from pathlib import Path

    from repurchase_store import RepurchaseStore

    directory = Path(state_directory)
    if not directory.is_dir():
        raise ValueError("포비 서버의 기존 데이터 폴더를 선택해 주세요.")
    store = RepurchaseStore(directory / "repurchase.sqlite")
    now = datetime.now(timezone.utc)
    draft = store.preview_draft(pilot_draft(), now)
    store.save_draft(draft["id"], now)
    return draft["id"]


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="POB-001을 포비의 내 콘텐츠 보관함에 한 번 저장합니다.")
    parser.add_argument("action", choices=["import-pilot"])
    parser.add_argument("--state-dir", required=True, help="포비 서버 데이터베이스가 있는 폴더")
    args = parser.parse_args()
    print(import_pilot(args.state_dir))
