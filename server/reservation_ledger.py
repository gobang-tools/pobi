"""Owner-scoped local schedule slot ledger and ±2h conflict detector (0600 JSON, zero network)."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import threading

from agent_memory import KST, _atomic_write_json_0600, _clean_safe_str
from ledger import LedgerError

MAX_SLOTS = 40
_ALLOWED_KINDS = frozenset({'rail', 'bus', 'dining', 'naver_booking', 'watch', 'event', 'gcal', 'ics'})
_ACTIVE_STATUSES = frozenset({'confirmed', 'ready_for_approval', 'pre_confirm', 'booking_pending', 'scheduled'})


def parse_kst_iso(raw: str | None) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def detect_schedule_conflicts(slots: list[dict], *, window_minutes: int = 120) -> list[dict]:
    """Return pairs of active upcoming slots whose start times fall within ±window_minutes."""
    parsed: list[tuple[datetime, dict]] = []
    for item in slots or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get('status') or 'confirmed')
        if status not in _ACTIVE_STATUSES:
            continue
        dt = parse_kst_iso(item.get('start_at'))
        if dt is None:
            continue
        parsed.append((dt, item))

    parsed.sort(key=lambda pair: pair[0])
    conflicts: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    limit_sec = max(1, int(window_minutes)) * 60

    for idx in range(len(parsed)):
        a_dt, a = parsed[idx]
        a_ident = a.get('id') or f"{a.get('title') or ''}:{idx}"
        a_key = f"{a.get('kind', '')}:{a_ident}"
        for j in range(idx + 1, len(parsed)):
            b_dt, b = parsed[j]
            diff_sec = (b_dt - a_dt).total_seconds()
            if diff_sec > limit_sec:
                break
            b_ident = b.get('id') or f"{b.get('title') or ''}:{j}"
            b_key = f"{b.get('kind', '')}:{b_ident}"
            if a_key == b_key:
                continue
            pair_id = tuple(sorted((a_key, b_key)))
            if pair_id in seen_pairs:
                continue
            seen_pairs.add(pair_id)
            gap_min = int(round(diff_sec / 60.0))
            a_title = str(a.get('title') or '일정 A')[:40]
            b_title = str(b.get('title') or '일정 B')[:40]
            gap_text = '동시' if gap_min == 0 else f'{gap_min}분 간격'
            conflicts.append({
                'left': {
                    'id': str(a.get('id') or ''),
                    'kind': str(a.get('kind') or ''),
                    'title': a_title,
                    'start_at': a_dt.isoformat(),
                    'location_query': str(a.get('location_query') or ''),
                },
                'right': {
                    'id': str(b.get('id') or ''),
                    'kind': str(b.get('kind') or ''),
                    'title': b_title,
                    'start_at': b_dt.isoformat(),
                    'location_query': str(b.get('location_query') or ''),
                },
                'gap_minutes': gap_min,
                'message': f"일정 충돌 경고 ({gap_text}): {a_dt.strftime('%H:%M')} {a_title} ↔ {b_dt.strftime('%H:%M')} {b_title}",
            })
    return conflicts


class ReservationLedger:
    """Thread-safe 0600 JSON ledger of upcoming confirmed/pending reservation timestamps."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / 'reservation_ledger.json'
        self._lock = threading.Lock()

    def _load_locked(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        return [row for row in raw if isinstance(row, dict) and row.get('id')]

    def _save_locked(self, rows: list[dict]) -> None:
        cutoff = datetime.now(KST) - timedelta(hours=1)
        active_future = []
        others = []
        for row in rows:
            dt = parse_kst_iso(row.get('start_at'))
            if row.get('status') in _ACTIVE_STATUSES and dt is not None and dt >= cutoff:
                active_future.append(row)
            else:
                others.append(row)
        if len(active_future) >= MAX_SLOTS:
            trimmed = active_future[-MAX_SLOTS:]
        else:
            keep_other = MAX_SLOTS - len(active_future)
            trimmed = others[-keep_other:] + active_future if keep_other > 0 else active_future
        _atomic_write_json_0600(self.path, trimmed[-MAX_SLOTS:])

    def upsert_slot(
        self,
        *,
        slot_id: str,
        kind: str,
        title: str,
        start_at: str,
        end_at: str | None = None,
        location_query: str = '',
        status: str = 'confirmed',
    ) -> dict:
        if kind not in _ALLOWED_KINDS:
            raise LedgerError(400, '일정 종류를 확인해 주세요.')
        if status not in _ACTIVE_STATUSES and status != 'cancelled':
            raise LedgerError(400, '일정 상태를 확인해 주세요.')
        clean_id = _clean_safe_str(slot_id, max_len=64, field='일정 ID')
        clean_title = _clean_safe_str(title, max_len=80, field='일정 제목')
        parsed_start = parse_kst_iso(start_at)
        if parsed_start is None:
            raise LedgerError(400, '일정 시작 시각 형식을 확인해 주세요.')
        parsed_end = parse_kst_iso(end_at) if end_at else None
        clean_loc = _clean_safe_str(location_query, max_len=60, field='장소') if location_query else ''

        entry = {
            'id': clean_id,
            'kind': kind,
            'title': clean_title,
            'start_at': parsed_start.isoformat(),
            'end_at': parsed_end.isoformat() if parsed_end is not None else None,
            'location_query': clean_loc,
            'status': status,
            'updated_at': datetime.now(KST).isoformat(),
        }
        with self._lock:
            rows = [r for r in self._load_locked() if r.get('id') != clean_id]
            rows.append(entry)
            self._save_locked(rows)
        return entry

    def remove_slot(self, slot_id: str) -> bool:
        with self._lock:
            rows = self._load_locked()
            filtered = [r for r in rows if r.get('id') != slot_id]
            if len(filtered) == len(rows):
                return False
            self._save_locked(filtered)
            return True

    def upcoming_slots(self, *, now: datetime | None = None, horizon_days: int = 14) -> list[dict]:
        ref = now.astimezone(KST) if now is not None else datetime.now(KST)
        low = ref - timedelta(hours=1)
        high = ref + timedelta(days=max(1, horizon_days))
        with self._lock:
            rows = list(self._load_locked())
        result: list[tuple[datetime, dict]] = []
        for row in rows:
            if row.get('status') not in _ACTIVE_STATUSES:
                continue
            dt = parse_kst_iso(row.get('start_at'))
            if dt is None:
                continue
            if low <= dt <= high:
                result.append((dt, row))
        result.sort(key=lambda pair: pair[0])
        return [row for _, row in result]
