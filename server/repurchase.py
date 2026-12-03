"""Owner-side repurchase flows. The sample source never opens a seller account."""
import fcntl
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from creator_drafts import checkout_draft, display_draft, reader_projection
from reader_store import ReaderStore
from ledger import LedgerError
from repurchase_price import compare_offers
from repurchase_store import RepurchaseStore


def _orders(today):
    def order(number, ago, status, option):
        return {
            "store": "coupang", "order_id": f"sample-{number}",
            "date": (today - timedelta(days=ago)).isoformat(), "status": status,
            "items": [{"product_id": "demo-detergent", "name": "세제", "option": option,
                       "quantity": 1, "paid": 19800}],
        }
    return [order(1, 30, "completed", "무향 본품 1L × 2"),
            order(2, 5, "completed", "무향 본품 1L × 2"),
            order(3, 3, "completed", "무향 본품 1L × 2"),
            order(3, 3, "returned", "무향 본품 1L × 2"),
            order(4, 4, "completed", "라벤더 본품 1L × 2")]


def comparison_key(item):
    """Bind observed checkout amounts to the selected variant and order quantity."""
    spec = json.dumps([item["key"], item["quantity"]], separators=(",", ":"))
    return hashlib.sha256(spec.encode()).hexdigest()


def sample_offers(item, now):
    if (item["product_id"], item["option"], item["quantity"]) != (
            "demo-detergent", "무향 본품 1L × 2", 1):
        return []
    key = comparison_key(item)
    rows = []
    for store, seller, price, shipping in [
        ("coupang", "쿠팡", 21000, 0), ("naver", "네이버 A스토어", 20000, 500),
    ]:
        coupon = {"id": "sample-discount", "status": "applied", "seller": seller,
                  "product_key": key, "amount": 3000, "minimum": 0, "eligible": True,
                  "group": "store", "expires_at": (now + timedelta(days=1)).isoformat()}
        rows.append({"store": store, "seller": seller, "product_key": key,
                     "checked_at": now.isoformat(), "account_verified": True,
                     "standalone": True, "items_total": price, "shipping": shipping,
                     "coupons": [coupon]})
    return rows


class Repurchase:
    def __init__(self, directory, *, owner_offers=None, reader_origin=None):
        self.directory = Path(directory)
        self.reader_origin = reader_origin
        # A future owner-authorized store reader supplies observations here.
        self.owner_offers = owner_offers

    def sync_orders(self, orders):
        """In-process input for authorized account readers, separate from the sample store."""
        return RepurchaseStore(self.directory / 'repurchase.sqlite').sync_orders(orders)

    def _store(self, sample, now):
        if not sample:
            return RepurchaseStore(self.directory / 'repurchase.sqlite')
        # Both HTTP listeners share this directory. Clearing sample history must
        # survive a second listener, concurrent opens and service restarts.
        fd = os.open(self.directory / 'repurchase-sample.init', os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'r+b') as marker:
            fcntl.flock(marker, fcntl.LOCK_EX)
            store = RepurchaseStore(self.directory / 'repurchase-sample.sqlite')
            if not marker.read(1):
                seoul = timezone(timedelta(hours=9))
                store.sync_orders(_orders(now.astimezone(seoul).date()))
                marker.write(b'1')
                marker.flush()
                os.fsync(marker.fileno())
            return store

    @property
    def reader_database(self):
        return self.directory / "reader-episodes.sqlite"

    def _reader_details(self, projection, stats):
        slug = stats.get("slug")
        return {"enabled": bool(self.reader_origin), "eligible": bool(projection and not projection["sample"]),
                "url": f"{self.reader_origin}/c/{slug}" if self.reader_origin and slug else None,
                "blog_url": f"{self.reader_origin}/b/{slug}" if self.reader_origin and slug else None,
                "opens": stats.get("opens", 0), "calculations": stats.get("calculations", 0),
                "requests": stats.get("requests", [])}

    def _reader_action(self, store, key, action):
        if not isinstance(key, str) or len(key) != 64:
            raise LedgerError(400, "비교 번호를 확인해 주세요.")
        draft = store.saved_draft(key)
        if draft is None:
            raise LedgerError(404, "콘텐츠 보관함에 저장한 비교를 선택해 주세요.")
        projection = reader_projection(draft)
        if action == "reader-link":
            if not self.reader_origin:
                raise LedgerError(409, "독자용 비교표 주소를 먼저 연결해 주세요.")
            if not projection or projection["sample"]:
                raise LedgerError(409, "공개할 수 있는 두 판매처의 가격을 확인해 주세요.")
        readers = ReaderStore(self.reader_database)
        if action == "reader-link":
            readers.activate(key, projection)
        else:
            readers.close(key)
        return self._reader_details(projection, readers.summaries().get(key, {}))

    def run(self, mode, action, body):
        now = datetime.now(timezone.utc)
        sample = mode == "sample"
        store = self._store(sample, now)
        if action == "drafts":
            drafts = store.drafts()
            if not sample:
                summaries = ReaderStore(self.reader_database).summaries() if self.reader_database.exists() else {}
                for draft in drafts:
                    projection = reader_projection(draft)
                    if projection:
                        draft["calculator"] = projection
                    draft["reader"] = self._reader_details(projection, summaries.get(draft["id"], {}))
            return {"drafts": drafts}
        if action in ("reader-link", "reader-close"):
            if sample:
                raise LedgerError(400, "예시 비교로 독자용 링크를 만들 수 없어요.")
            return self._reader_action(store, body["id"], action)
        if action == "display-preview":
            if sample:
                raise LedgerError(400, "상품 검색은 실제 조회 목록에서 열어 주세요.")
            return store.preview_draft(display_draft(body), now)
        if action == "save-draft":
            key = body["id"]
            if not isinstance(key, str) or len(key) != 64:
                raise LedgerError(400, "초안 번호를 확인해 주세요.")
            try:
                store.save_draft(key, now)
            except KeyError:
                raise LedgerError(404, "비교 결과를 다시 열어 초안을 만들어 주세요.") from None
            return {"saved": True}
        if action == "overview":
            return {"sample": sample, "items": store.items(), "history": store.history()}
        if action == "clear":
            if body.get("store") not in ("coupang", "naver"):
                raise LedgerError(400, "판매처를 선택해 주세요.")
            store.clear_history(body["store"])
            return {"sample": sample, "cleared": True}
        key = body["key"]
        if not isinstance(key, str) or not 1 <= len(key) <= 128:
            raise LedgerError(400, "재구매 항목을 확인해 주세요.")
        if action == "configure":
            try:
                if not isinstance(body['action'], str):
                    raise ValueError()
                store.configure(**body)
            except KeyError:
                raise LedgerError(404, "구매 기록에서 해당 상품을 찾지 못했어요.") from None
            except (ValueError, TypeError):
                raise LedgerError(400, "바로가기 설정을 확인해 주세요.") from None
            return {"sample": sample, "saved": True}
        item = next((row for row in store.items() if row["key"] == key), None)
        if item is None:
            raise LedgerError(404, "구매 기록에서 해당 상품을 찾지 못했어요.")
        source = sample_offers if sample else self.owner_offers
        offers = source(item, now) if source else []
        report = compare_offers(comparison_key(item), offers, now)
        if "request_id" in body and any(row["total"] is not None for row in report["offers"]):
            try:
                store.record_use(key, body["request_id"])
            except ValueError:
                raise LedgerError(400, "가격 확인 요청 번호를 확인해 주세요.") from None
            except KeyError:
                raise LedgerError(404, "구매 기록이 삭제됐어요. 목록을 다시 열어 주세요.") from None
        draft = checkout_draft(item, report["offers"], sample)
        return {**report, "sample": sample, "item": item,
                "creator_preview": store.preview_draft(draft, now) if draft else None}
