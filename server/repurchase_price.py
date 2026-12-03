"""Compare normalized KRW evidence from each authorized buyer's standalone checkout.

Adapters supply an opaque product_key identifying the exact variant AND order
quantity. account_verified attests to the expected signed-in buyer for this store.
items_total is the whole line's selling price before any *additional* coupons,
shipping, or point redemption. shipping is the confirmed charge on that checkout.
An empty coupons list attests to a completed check. Missing evidence is unknown.
A claimable coupon may include claim_shipping from a conditional checkout preview
for that coupon and the applied stack. Current shipping may differ after claiming.
"""
import re
from datetime import UTC, datetime, timedelta, timezone

STORES = {"coupang": "쿠팡", "naver": "네이버"}
KST = timezone(timedelta(hours=9))
MAX_AGE = timedelta(minutes=15)
_PRODUCT_ID = r"[1-9][0-9]{0,19}"
_PRODUCT_LINKS = {
    "naver": re.compile(rf"https://smartstore\.naver\.com/[a-z0-9][a-z0-9_-]{{0,49}}/products/{_PRODUCT_ID}"),
    "coupang": re.compile(rf"https://www\.coupang\.com/vp/products/{_PRODUCT_ID}"
                          rf"\?itemId={_PRODUCT_ID}&vendorItemId={_PRODUCT_ID}"),
}


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            return parsed.astimezone(UTC)
    except (OverflowError, ValueError):
        pass
    return None


def _amount(value):
    return type(value) is int and value >= 0


def _label(value):
    return isinstance(value, str) and 0 < len(value) <= 160 and value.strip() and value.isprintable()


def _meets_minimum(coupon, offer, has_other_applied):
    """Order thresholds may use an amount reduced by earlier item discounts.

    qualification_base is the merchant's basis for this coupon. For a positive
    order minimum (or an unspecified scope in a stack), threshold_verified
    explicitly attests the merchant verified this minimum at the same checkout.
    """
    minimum = coupon.get("minimum")
    scope = coupon.get("scope")
    if not _amount(minimum) or scope not in (None, "item", "order"):
        return None
    if "qualification_base" in coupon:
        basis = coupon["qualification_base"]
        if not _amount(basis) or basis > offer["items_total"]:
            return None
        return basis >= minimum
    if minimum > offer["items_total"]:
        return False
    if minimum and (scope == "order" or (scope is None and has_other_applied)):
        return True if coupon.get("threshold_verified") is True else None
    return True


def _coupon_state(coupon, offer, now, has_other_applied):
    """Return applied, claimable, excluded, or unknown from normalized checkout evidence."""
    if not isinstance(coupon, dict):
        return "unknown"
    state = coupon.get("status")
    if state in ("included", "ineligible"):
        return "excluded"
    for field in ("seller", "product_key"):
        if not _label(coupon.get(field)):
            return "unknown"
        if coupon[field] != offer[field]:
            return "excluded"
    end = _time(coupon.get("expires_at"))
    if end and end <= now:
        return "excluded"
    qualified = _meets_minimum(coupon, offer, has_other_applied)
    if qualified is False or coupon.get("eligible") is False:
        return "excluded"
    valid = (end is not None and qualified is True and coupon.get("eligible") is True
             and _label(coupon.get("id")) and _label(coupon.get("group"))
             and _amount(coupon.get("amount")) and coupon["amount"] <= offer["items_total"])
    if valid and state in ("applied", "claimable"):
        return state
    return "unknown"


def _discounts(offer, now):
    """A claim preview prices one new coupon; stacking requires checkout attestation."""
    coupons = offer.get("coupons")
    if not isinstance(coupons, list):
        return None, None
    applied, claimable = [], []
    applied_count = sum(isinstance(c, dict) and c.get("status") == "applied" for c in coupons)
    for coupon in coupons:
        is_applied = isinstance(coupon, dict) and coupon.get("status") == "applied"
        state = _coupon_state(coupon, offer, now, applied_count > int(is_applied))
        if state == "applied":
            applied.append(coupon)
        elif state == "claimable":
            claimable.append(coupon)
        elif state == "unknown":
            if isinstance(coupon, dict) and coupon.get("status") == "claimable":
                continue  # An unverified future claim cannot change the current checkout.
            return None, None
    groups = {c["group"] for c in applied}
    ids = {c["id"] for c in applied}
    if (len(groups) != len(applied) or len(ids) != len(applied)
            or (len(applied) > 1 and offer.get("stack_verified") is not True)):
        return None, None
    discount = sum(c["amount"] for c in applied)
    if discount > offer["items_total"]:
        return None, None
    previews = []
    if not applied or offer.get("claim_stack_verified") is True:
        for coupon in claimable:
            shipping = coupon.get("claim_shipping")
            subtotal = offer["items_total"] - discount - coupon["amount"]
            if (coupon["id"] not in ids and coupon["group"] not in groups
                    and _amount(shipping) and subtotal >= 0):
                previews.append(subtotal + shipping)
    return discount, min(previews, default=None)


def _checkout(product_key, offer, now):
    store, seller = offer["store"], offer.get("seller")
    row = {"store": store, "seller": seller if _label(seller) else "", "total": None}
    checked = _time(offer.get("checked_at"))
    if offer.get("account_verified") is not True:
        reason = "연결한 구매자 계정의 로그인 확인 필요"
    elif not row["seller"]:
        reason = "판매자 확인 필요"
    elif not _label(product_key) or offer.get("product_key") != product_key:
        reason = "같은 상품·옵션·수량인지 확인 필요"
    elif offer.get("standalone") is not True:
        reason = "이 상품의 단독 구매 금액 확인 필요"
    elif (checked is None or not timedelta(0) <= now - checked <= MAX_AGE
          or checked.astimezone(KST).date() != now.astimezone(KST).date()):
        reason = "오늘 주문서의 최근 조회 시각 확인 필요"
    else:
        return _price_row(row, offer, now, checked)
    row["detail"] = reason
    return row


def _price_row(row, offer, now, checked):
    row["checked_at"] = checked.isoformat()
    parts = []
    items, shipping = offer.get("items_total"), offer.get("shipping")
    if _amount(items):
        row["items_total"] = items
        parts.append(f"상품 {items:,}원")
        discount, claim_total = _discounts(offer, now)
    else:
        parts.append("상품 금액 미확인")
        discount, claim_total = None, None
    if discount is None:
        parts.append("쿠폰 확인 필요")
    else:
        row["discount"] = discount
        parts.append(f"쿠폰 할인 {discount:,}원")
    if _amount(shipping):
        row["shipping"] = shipping
        parts.append(f"배송비 {shipping:,}원")
    else:
        parts.append("배송비 미확인")
    if discount is not None and _amount(shipping):
        row["total"] = items - discount + shipping
        # The adapter separately attests that opening this exact URL selects the
        # requested variant and quantity. A product-family landing page is insufficient.
        url = offer.get("product_url")
        if (offer.get("url_product_key") == offer["product_key"] and isinstance(url, str)
                and _PRODUCT_LINKS[row["store"]].fullmatch(url)):
            row["product_url"] = url
        if claim_total is not None:
            row["claimable_total"] = claim_total
            parts.append(f"쿠폰을 받으면 가능한 가격 {row['claimable_total']:,}원")
    for key, label in (("points_used", "사용 포인트"), ("points_earned", "적립 예정")):
        if _amount(offer.get(key)):
            row[key] = offer[key]
            parts.append(f"{label} {offer[key]:,}P")
    row["detail"] = " · ".join(parts)
    return row


def compare_offers(product_key, offers, now):
    """Compare each store's best confirmed offer; partial rows keep only known facts."""
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("조회 기준 시각에는 시간대가 필요합니다.")
    rows = []
    for offer in offers:
        if isinstance(offer, dict) and isinstance(offer.get("store"), str) and offer["store"] in STORES:
            rows.append(_checkout(product_key, offer, now))
    best = []
    for store in STORES:
        choices = [r for r in rows if r["store"] == store]
        verified = [r for r in choices if r["total"] is not None]
        if verified:
            best.append(min(verified, key=lambda r: r["total"]))
        if not choices:
            rows.append({"store": store, "seller": "", "total": None, "detail": "오늘 주문서 미확인"})

    if len(best) < len(STORES):
        summary = "두 곳 모두 같은 상품의 결제 금액을 확인해야 가격을 비교할 수 있어요."
    elif best[0]["total"] == best[1]["total"]:
        summary = f"두 곳 모두 결제 예상 금액이 {best[0]['total']:,}원으로 같아요."
    else:
        winner, other = sorted(best, key=lambda r: r["total"])
        difference = other["total"] - winner["total"]
        name = STORES[winner["store"]]
        seller = winner["seller"]
        display = seller if seller.startswith(name) else f"{name} {seller}"
        summary = f"비교한 두 곳 중 {display} 쪽이 {difference:,}원 더 저렴해요."
    return {"offers": rows, "summary": summary}
