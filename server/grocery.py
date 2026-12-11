"""Private, manually confirmed checkout comparisons for the owner's planned groceries."""
import hashlib
import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple
from uuid import UUID

from ledger import LedgerError
from repurchase_price import MAX_AGE
from repurchase_store import prepare_private_file
from shared_store import harden_wal_sidecars, open_wal_sqlite

STORES = ("coupang", "kurly", "naver")
AMOUNTS = ("items_total", "coupon", "shipping", "extra")
_SCHEMA_STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS baskets (id TEXT PRIMARY KEY, record TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS grocery_writes (
    basket TEXT NOT NULL REFERENCES baskets(id), version INTEGER NOT NULL,
    digest TEXT NOT NULL, PRIMARY KEY(basket,version)
)""",
)


def _fields(body, required, optional=()):
    if not isinstance(body, dict) or not set(required) <= body.keys() <= set(required) | set(optional):
        raise LedgerError(400, "입력 항목을 확인해 주세요.")


def _text(value, label, limit=120):
    if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value.strip()) <= limit:
        raise LedgerError(400, f"{label}을(를) 1~{limit}자로 입력하세요.")
    return value.strip()


def _integer(value, label, minimum=0):
    if type(value) is not int or not minimum <= value <= 999_999_999:
        raise LedgerError(400, f"{label}에 {minimum} 이상의 정수를 입력하세요.")
    return value


def _flag(value, nullable=False):
    if type(value) is bool or (nullable and value is None):
        return value
    raise LedgerError(400, "주문 조건의 확인 상태를 확인해 주세요.")


def _stamp(value):
    if isinstance(value, str) and len(value) <= 48:
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is not None:
                return parsed.astimezone(UTC).isoformat()
        except (ValueError, OverflowError):
            pass
    raise LedgerError(400, "날짜와 시각에 시간대까지 입력하세요.")


def _store(value):
    if value not in STORES:
        raise LedgerError(400, "쿠팡·컬리·네이버 중 판매처를 선택하세요.")
    return value


def _plan(body, now):
    _fields(body, ("id", "title", "usual", "deadline", "items"))
    deadline = _stamp(body["deadline"])
    if deadline <= now:
        raise LedgerError(400, "앞으로 필요한 도착 시각을 입력하세요.")
    if not isinstance(body["items"], list) or not 1 <= len(body["items"]) <= 80:
        raise LedgerError(400, "살 품목을 1~80개 입력하세요.")
    items = []
    for row in body["items"]:
        _fields(row, ("name", "spec", "quantity"))
        items.append({"name": _text(row["name"], "품목"), "spec": _text(row["spec"], "규격"),
                      "quantity": _integer(row["quantity"], "수량", 1)})
    return {"id": body["id"], "title": _text(body["title"], "이름"), "usual": _store(body["usual"]),
            "items": items, "deadline": deadline, "created_at": now, "version": 1,
            "quotes": {}, "actual": None, "frozen_at": None}


def _calculated_total(row):
    if any(row[key] is None for key in AMOUNTS):
        return None
    return row["items_total"] - row["coupon"] + row["shipping"] + row["extra"]


def _quote(body, now):
    _fields(body, ("id", "version", "store", *AMOUNTS, "matched", "dawn", "eta", "minimum_met"),
            ("checked_at", "expires_at", "checkout_total"))
    _store(body["store"])
    row = {key: None if body[key] is None else _integer(body[key], key) for key in AMOUNTS}
    if (row["coupon"] is not None and row["items_total"] is not None and row["extra"] is not None
            and row["coupon"] > row["items_total"] + row["extra"]):
        raise LedgerError(400, "적용 쿠폰이 상품과 추가 구매액의 합보다 큽니다.")
    checked = _stamp(body["checked_at"]) if "checked_at" in body else now
    if checked > now:
        raise LedgerError(400, "주문서를 확인한 시각이 미래입니다.")
    checkout = body.get("checkout_total")
    return {**row, "total": _calculated_total(row),
            "checkout_total": _integer(checkout, "주문서 합계") if checkout is not None else None,
            "store": body["store"], "matched": _flag(body["matched"]),
            "dawn": _flag(body["dawn"], True), "minimum_met": _flag(body["minimum_met"], True),
            "eta": _stamp(body["eta"]) if body["eta"] is not None else None,
            "checked_at": checked, "saved_at": now,
            "expires_at": _stamp(body["expires_at"]) if body.get("expires_at") is not None else None}


def _checked(row, at, deadline):
    total = row["total"] if "total" in row else _calculated_total(row)
    checkout = row.get("checkout_total")
    delta = checkout - total if checkout is not None and total is not None else None
    match = "unverified" if delta is None else ("matched" if delta == 0 else "mismatch")
    if row["saved_at"] > at:
        reason = "결제 전에 기록한 주문서가 없어요."
    elif row["expires_at"] and row["expires_at"] <= at:
        reason = "주문서의 쿠폰 또는 주문 마감이 지났어요."
    elif datetime.fromisoformat(at) - datetime.fromisoformat(row["checked_at"]) > MAX_AGE:
        reason = "주문서 확인 후 15분이 지나 다시 확인해야 해요."
    elif not row["matched"]:
        reason = "예정한 품목·규격·수량이 모두 맞는지 확인해 주세요."
    elif total is None:
        reason = "상품·쿠폰·배송비·추가 구매액을 모두 확인해 주세요."
    elif match == "mismatch":
        reason = "계산액과 주문서 합계가 달라 추천에서 제외했어요."
    elif row["minimum_met"] is False:
        reason = "최소 주문액에 못 미쳐 이대로 주문할 수 없어요."
    elif row["minimum_met"] is None:
        reason = "최소 주문액 충족이 확인되지 않았어요."
    elif row["dawn"] is False:
        reason = "우리 주소에서 새벽배송을 이용할 수 없어요."
    elif row["dawn"] is None or row["eta"] is None:
        reason = "우리 주소의 새벽배송과 도착 예정 시각을 확인해 주세요."
    elif at >= row["eta"] or at >= deadline:
        reason = "주문할 수 있는 배송 시각이 지났어요."
    elif row["eta"] > deadline:
        reason = "필요한 시각보다 늦게 도착할 예정이에요."
    else:
        reason = "주문 조건 확인"
    return {**row, "total": total, "checkout_total": checkout, "checkout_delta": delta,
            "checkout_match": match, "eligible": reason == "주문 조건 확인", "reason": reason}


def _actual(body, record, now):
    _fields(body, ("id", "version", "store", "paid", "points", "arrived_at", "matched", "status"),
            ("paid_at", "unplanned"))
    status = body["status"]
    if status not in ("paid", "delivered", "cancelled", "returned"):
        raise LedgerError(400, "주문 상태를 확인해 주세요.")
    arrived = _stamp(body["arrived_at"]) if body["arrived_at"] is not None else None
    if arrived and status not in ("delivered", "returned"):
        raise LedgerError(400, "도착 시각은 배송 완료 또는 반품 주문에 입력하세요.")
    previous = record["actual"] or {}
    if previous and previous["store"] != body["store"] and not body.get("paid_at"):
        raise LedgerError(400, "구매처를 바꾸면 해당 주문의 결제 시각도 확인해 주세요.")
    paid_at = body.get("paid_at", previous.get("paid_at"))
    if paid_at is not None:
        paid_at = _stamp(paid_at)
    elif status == "paid" and not previous:
        paid_at = now
    for when in (paid_at, arrived):
        if when and not record["created_at"] <= when <= now:
            raise LedgerError(400, "결제·도착 시각은 계획을 만든 뒤부터 현재까지 입력하세요.")
    if paid_at and arrived and paid_at > arrived:
        raise LedgerError(400, "실제 도착 시각이 결제 시각보다 이릅니다.")
    return {"store": _store(body["store"]), "paid": _integer(body["paid"], "실결제액"),
            "points": _integer(body["points"], "사용 포인트"), "matched": _flag(body["matched"]),
            "status": status, "paid_at": paid_at, "arrived_at": arrived,
            "unplanned": _flag(body.get("unplanned"), True)}


class Outcome(NamedTuple):
    reason: str = ""
    on_time: bool | None = None
    cash_difference: int | None = None
    actual_saving: int | None = None


def _result(record, quotes, baseline):
    actual = record["actual"]
    if not actual:
        return Outcome()
    if actual["status"] in ("cancelled", "returned"):
        return Outcome("취소·반품 주문은 절약 실적에서 제외해요.")
    on_time = (actual["arrived_at"] <= record["deadline"]
               if actual["status"] == "delivered" and actual["arrived_at"] else None)
    if not actual["matched"]:
        return Outcome("실제 품목·규격·수량이 계획과 일치하는지 확인해 주세요.", on_time)
    if not actual["paid_at"]:
        return Outcome("결제 당시 주문서와 대조할 실제 결제 시각이 필요해요.", on_time)
    if not baseline or not baseline["eligible"]:
        return Outcome("결제 시점에 유효한 평소 판매처 주문서가 필요해요.", on_time)
    if baseline["extra"]:
        return Outcome("평소 판매처 기준에 계획 밖 지출이 들어 있어 차액 계산을 보류해요.", on_time)
    chosen = quotes.get(actual["store"])
    if not chosen or not chosen["eligible"]:
        return Outcome("결제한 판매처의 구매 전 주문 조건을 확인할 수 없어요.", on_time)
    difference = baseline["total"] - actual["paid"] - actual["points"]
    if on_time is None:
        return Outcome("실제 도착 시각을 확인하면 절약 기록에 반영해요.", None, difference)
    if not on_time:
        return Outcome("필요한 시각보다 늦게 도착했어요. 초과 지출만 누적에 반영해요.",
                       False, difference, difference if difference < 0 else None)
    if difference > 0 and actual.get("unplanned") is not False:
        reason = ("계획 밖 상품을 사서 이번 차액은 절약 실적에서 제외해요."
                  if actual.get("unplanned") else "계획 밖 상품 구매 여부를 확인하면 절약 기록에 반영해요.")
        return Outcome(reason, True, difference)
    return Outcome("평소 주문액과 실제 지출(결제액 + 사용 포인트)을 비교했어요.",
                   True, difference, difference)


def _view(record, now):
    actual = record["actual"]
    # Quote observations are immutable from the first receipt, including after returns.
    comparison_at = (actual or {}).get("paid_at") or record["frozen_at"] or now
    quotes = {store: _checked(row, comparison_at, record["deadline"])
              for store, row in record["quotes"].items()}
    eligible = [s for s in STORES if s in quotes and quotes[s]["eligible"]]
    lowest = min((quotes[s]["total"] for s in eligible), default=None)
    winners = [s for s in eligible if quotes[s]["total"] == lowest]
    baseline = quotes.get(record["usual"])
    expected = None
    if not eligible:
        reason = "지금 비교할 수 있는 주문서가 없어요."
    elif len(eligible) == 1:
        reason = "주문 조건이 확인된 곳은 한 곳이에요."
    elif len(eligible) < len(STORES):
        reason = "조건이 확인된 곳 중 가장 낮은 주문액이에요."
    else:
        reason = "세 곳의 같은 장바구니 주문액을 비교했어요."
    if (baseline and baseline["eligible"] and len(eligible) > 1 and not baseline["extra"]
            and (not actual or actual["paid_at"])):
        expected = baseline["total"] - lowest
    elif eligible and not actual and (not baseline or not baseline["eligible"]):
        reason += " 평소 판매처의 유효한 주문서가 필요해요."
    elif baseline and baseline["extra"] and not actual:
        reason += " 평소 판매처 기준에 계획 밖 지출이 있어 예상 절약액을 보류해요."
    outcome = _result(record, quotes, baseline)
    return {**record, "quotes": quotes, "winners": winners, "expected_saving": expected,
            "actual_saving": outcome.actual_saving, "cash_difference": outcome.cash_difference,
            "on_time": outcome.on_time, "reason": " ".join(filter(None, (reason, outcome.reason)))}


class Grocery:
    def __init__(self, path, *, clock=None):
        self.path = Path(path)
        self.clock = clock or (lambda: datetime.now(UTC))
        prepare_private_file(self.path)
        with closing(open_wal_sqlite(self.path)) as db:
            table_count = db.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('baskets', 'grocery_writes')"
            ).fetchone()[0]
            if table_count < 2:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    for stmt in _SCHEMA_STATEMENTS:
                        db.execute(stmt)
            harden_wal_sidecars(self.path)

    def run(self, action, body):
        if action not in ("list", "create", "quote", "actual"):
            raise LedgerError(404, "장바구니 작업을 찾지 못했어요.")
        with closing(open_wal_sqlite(self.path)) as db:
            try:
                with db:
                    db.execute("BEGIN" if action == "list" else "BEGIN IMMEDIATE")
                    harden_wal_sidecars(self.path)
                    now = self.clock().astimezone(UTC).isoformat()
                    if action == "list":
                        _fields(body, (), ("before",))
                        before = body.get("before", 9223372036854775807)
                        if type(before) is not int or not 0 < before <= 9223372036854775807:
                            raise LedgerError(400, "장보기 목록 위치를 확인해 주세요.")
                        rows = db.execute("SELECT rowid,record FROM baskets WHERE rowid < ? ORDER BY rowid DESC LIMIT 13",
                                          (before,)).fetchall()
                        page = {"baskets": [_view(json.loads(row[1]), now) for row in rows[:12]]}
                        if len(rows) > 12:
                            page["next_before"] = rows[11][0]
                        return page
                    if not isinstance(body, dict) or not isinstance(body.get("id"), str):
                        raise LedgerError(400, "장바구니 번호를 확인하세요.")
                    key = body["id"]
                    try:
                        if str(UUID(key)) != key:
                            raise ValueError
                    except ValueError:
                        raise LedgerError(400, "장바구니 번호를 확인하세요.") from None
                    version = 0 if action == "create" else _integer(body.get("version"), "버전", 1)
                    digest = hashlib.sha256(json.dumps([action, body], sort_keys=True).encode()).hexdigest()
                    row = db.execute("SELECT record FROM baskets WHERE id=?", (key,)).fetchone()
                    record = json.loads(row[0]) if row else None
                    replay = db.execute("SELECT digest FROM grocery_writes WHERE basket=? AND version=?",
                                        (key, version)).fetchone()
                    if replay:
                        if replay[0] == digest:
                            return _view(record, now)
                        raise LedgerError(409, "다른 변경이 저장됐어요. 최신 장바구니를 확인하세요.")
                    if action == "create":
                        record = _plan(body, now)
                        db.execute("INSERT INTO baskets VALUES (?,?)", (key, json.dumps(record)))
                    else:
                        if not record:
                            raise LedgerError(404, "장바구니를 찾지 못했어요.")
                        if version != record["version"]:
                            raise LedgerError(409, "최신 장바구니를 다시 열어 주세요.")
                        if action == "quote":
                            if record["actual"]:
                                raise LedgerError(409, "실제 주문을 기록한 뒤에는 구매 전 주문서를 바꿀 수 없어요.")
                            quote = _quote(body, now)
                            if quote["store"] in record["quotes"] and "checked_at" not in body:
                                raise LedgerError(400, "견적을 갱신하려면 주문서를 다시 확인한 시각이 필요해요.")
                            record["quotes"][quote["store"]] = quote
                        else:
                            record["actual"] = _actual(body, record, now)
                            record["frozen_at"] = record["frozen_at"] or now
                        record["version"] += 1
                        db.execute("UPDATE baskets SET record=? WHERE id=?", (json.dumps(record), key))
                    db.execute("INSERT INTO grocery_writes VALUES(?,?,?)", (key, version, digest))
                    return _view(record, now)
            finally:
                harden_wal_sidecars(self.path)
