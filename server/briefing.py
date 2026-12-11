"""Read-only local daily morning briefing aggregator (zero external HTTP calls or autonomous bookings)."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import sqlite3
import threading

from agent_memory import KST, AgentMemory, _atomic_write_json_0600
from event_catalog import EVENTS
from ledger import LedgerError
from reservation_ledger import ReservationLedger, detect_schedule_conflicts, parse_kst_iso


class BriefingManager:
    """Builds and caches today's read-only owner briefing once per KST day."""

    def __init__(
        self,
        root: Path,
        *,
        memory: AgentMemory | None = None,
        watches=None,
        dining=None,
        applications=None,
        events_catalog: dict | None = None,
        ledger: ReservationLedger | None = None,
        delegations=None,
    ):
        self.root = Path(root)
        self.path = self.root / 'briefing_state.json'
        self.memory = memory or AgentMemory(self.root)
        self.watches = watches
        self.dining = dining
        self.applications = applications
        self.events_catalog = EVENTS if events_catalog is None else events_catalog
        self.ledger = ledger if ledger is not None else ReservationLedger(self.root)
        self.delegations = delegations
        self._lock = threading.Lock()

    def _load_locked(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def _save_locked(self, state: dict) -> None:
        _atomic_write_json_0600(self.path, state)

    def _safe_dining_counts(self) -> dict:
        if self.dining is None or not hasattr(self.dining, 'active_summary'):
            return {'confirmed': 0, 'booking_pending': 0, 'inquiry_pending': 0}
        try:
            res = self.dining.active_summary()
            return res if isinstance(res, dict) else {'confirmed': 0, 'booking_pending': 0, 'inquiry_pending': 0}
        except (OSError, ValueError, RuntimeError, sqlite3.Error, LedgerError) as exc:
            logging.warning('Briefing dining summary skipped (%s)', type(exc).__name__)
            return {'confirmed': 0, 'booking_pending': 0, 'inquiry_pending': 0}

    def _safe_event_counts_and_closing(self, *, now: datetime) -> tuple[int, list[dict]]:
        scheduled_count = 0
        if self.applications is not None and hasattr(self.applications, 'list'):
            try:
                listed = self.applications.list()
                for ev in listed.get('events') or []:
                    app = ev.get('application')
                    if isinstance(app, dict) and app.get('state') in ('scheduled', 'prepared', 'needs_user'):
                        scheduled_count += 1
            except (OSError, ValueError, RuntimeError, sqlite3.Error, LedgerError) as exc:
                logging.warning('Briefing applications summary skipped (%s)', type(exc).__name__)

        closing_soon: list[dict] = []
        horizon = now + timedelta(days=3)
        try:
            for key, ev in (self.events_catalog or {}).items():
                if not isinstance(ev, dict):
                    continue
                raw_close = ev.get('closes_at')
                if not isinstance(raw_close, str):
                    continue
                try:
                    closes = datetime.fromisoformat(raw_close)
                except ValueError:
                    continue
                if closes.tzinfo is None:
                    closes = closes.replace(tzinfo=KST)
                else:
                    closes = closes.astimezone(KST)
                if now <= closes <= horizon:
                    closing_soon.append({
                        'id': key,
                        'title': str(ev.get('title') or key)[:60],
                        'closes_at': closes.isoformat(),
                        'days_left': max(0, (closes.date() - now.date()).days),
                    })
        except (TypeError, ValueError) as exc:
            logging.warning('Briefing catalog scan skipped (%s)', type(exc).__name__)
        closing_soon.sort(key=lambda item: item['closes_at'])
        return scheduled_count, closing_soon[:2]

    def build_today(self, *, now: datetime | None = None) -> dict:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        today_str = ref_now.date().isoformat()
        prefs = self.memory.get_prefs()
        bus = self.memory.next_favorite_bus(now=ref_now)

        watch_rows: list[dict] = []
        if self.watches is not None:
            try:
                watch_rows = list(self.watches.list_watches())
            except (OSError, ValueError, RuntimeError, LedgerError) as exc:
                logging.warning('Briefing watches skipped (%s)', type(exc).__name__)
        watching_count = sum(1 for r in watch_rows if r.get('state') == 'watching')
        ready_count = sum(1 for r in watch_rows if r.get('state') == 'ready_for_approval')
        attention_count = sum(1 for r in watch_rows if r.get('state') == 'attention_needed')

        dining_counts = self._safe_dining_counts()
        dining_active = sum(int(dining_counts.get(k, 0)) for k in ('confirmed', 'booking_pending', 'inquiry_pending'))
        event_active, closing_events = self._safe_event_counts_and_closing(now=ref_now)

        urgent_ready: list[dict] = []
        for r in watch_rows:
            if r.get('state') != 'ready_for_approval':
                continue
            urgent_ready.append({
                'id': str(r.get('id') or ''),
                'site': str(r.get('site') or ''),
                'title': str(r.get('title') or r.get('label') or r.get('goal') or r.get('query') or '승인 대기 작업')[:60],
                'date': str(r.get('date') or ''),
                'time': str(r.get('time') or ''),
                'detail': str(r.get('last_summary') or r.get('goal') or '')[:100],
            })

        schedule_slots: list[dict] = []
        if self.ledger is not None:
            try:
                schedule_slots.extend(self.ledger.upcoming_slots(now=ref_now))
            except (OSError, ValueError, RuntimeError, LedgerError) as exc:
                logging.warning('Briefing ledger slots skipped (%s)', type(exc).__name__)
        if self.dining is not None and hasattr(self.dining, 'upcoming_slots'):
            try:
                dining_slots = self.dining.upcoming_slots()
                if isinstance(dining_slots, list):
                    schedule_slots.extend(dining_slots)
            except (OSError, ValueError, RuntimeError, TypeError, sqlite3.Error, LedgerError) as exc:
                logging.warning('Briefing dining slots skipped (%s)', type(exc).__name__)

        bus_date = str(bus.get('date') or '').strip()
        bus_time = str(bus.get('time') or '').strip()
        if len(bus_date) == 10 and len(bus_time) == 5:
            schedule_slots.append({
                'id': 'favorite_bus:next',
                'kind': 'bus',
                'title': f"단골 버스 ({bus.get('origin', '')}→{bus.get('destination', '')})",
                'start_at': f'{bus_date}T{bus_time}:00+09:00',
                'location_query': str(bus.get('origin') or ''),
                'status': 'confirmed',
            })
        for r in watch_rows:
            if r.get('state') != 'ready_for_approval':
                continue
            wd, wt = str(r.get('date') or '').strip(), str(r.get('time') or '').strip()
            if len(wd) == 10 and len(wt) == 5:
                if wd == bus_date and wt == bus_time and r.get('site') in ('kobus', 'tmoney_bus'):
                    continue
                schedule_slots.append({
                    'id': f"watch:{r.get('id', '')}",
                    'kind': 'watch',
                    'title': str(r.get('title') or r.get('label') or r.get('goal') or '승인 대기 일정')[:40],
                    'start_at': f'{wd}T{wt}:00+09:00',
                    'location_query': '',
                    'status': 'ready_for_approval',
                })

        win_low = ref_now - timedelta(hours=1)
        win_high = ref_now + timedelta(days=14)
        filtered_slots = []
        for s in schedule_slots:
            dt = parse_kst_iso(s.get('start_at'))
            if dt is not None and win_low <= dt <= win_high:
                filtered_slots.append(s)

        conflicts = detect_schedule_conflicts(filtered_slots, window_minutes=120)[:4]

        bus_line = f"{bus.get('date', '')}({bus.get('weekday', '금요일')}) {bus.get('time', '18:00')} {bus.get('origin', '')}→{bus.get('destination', '')}".strip()
        summary_lines = [
            f"단골 버스: {bus_line}",
            f"활성 감시·루틴 {watching_count}건 · 승인 대기 {ready_count}건 · 식당 {dining_active}건 · 행사 {event_active}건",
        ]
        if conflicts:
            summary_lines.append(conflicts[0]['message'])
        if closing_events:
            first = closing_events[0]
            summary_lines.append(f"마감 임박 행사: {first['title']} (D-{first['days_left']})")
        elif attention_count:
            summary_lines.append(f"직접 확인이 필요한 감시 항목 {attention_count}건이 있어요.")

        delegation_summary = None
        if self.delegations is not None and hasattr(self.delegations, 'status'):
            try:
                dst = self.delegations.status()
                st_stats = dst.get('stats') if isinstance(dst, dict) else {}
                overnight_done = int(st_stats.get('overnight_completed', 0))
                need_app = int(st_stats.get('tasks_needs_approval', 0))
                saved_min = int(st_stats.get('estimated_minutes_saved', 0))
                delegation_summary = {
                    'overnight_completed': overnight_done,
                    'needs_approval': need_app,
                    'estimated_minutes_saved': saved_min,
                }
                if overnight_done or need_app:
                    summary_lines.append(
                        f"야간·병렬 위임: 밤새 완료 {overnight_done}건 · 승인 대기 {need_app}건 (절약 {saved_min}분)"
                    )
            except Exception as exc:
                logging.warning('Briefing delegations summary skipped (%s)', type(exc).__name__)

        with self._lock:
            state = self._load_locked()
            dismissed_date = state.get('dismissed_date')
            dismissed = dismissed_date == today_str
            digest = {
                'date': today_str,
                'generated_at': ref_now.isoformat(),
                'enabled': bool(prefs.get('briefing_enabled', True)),
                'hour_kst': int(prefs.get('briefing_hour_kst', 8)),
                'dismissed': dismissed,
                'bus': bus,
                'watches': {
                    'watching': watching_count,
                    'ready_for_approval': ready_count,
                    'attention_needed': attention_count,
                },
                'urgent_ready': urgent_ready,
                'conflicts': conflicts,
                'dining': dining_counts,
                'events': {
                    'active': event_active,
                    'closing_soon': closing_events,
                },
                'delegations': delegation_summary,
                'finance_check_available': True,
                'lines': summary_lines,
            }
            state['last_digest'] = digest
            self._save_locked(state)
            return digest

    def maybe_generate_daily(self, *, now: datetime | None = None) -> dict | None:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        prefs = self.memory.get_prefs()
        if not prefs.get('briefing_enabled', True):
            return None
        hour_kst = int(prefs.get('briefing_hour_kst', 8))
        if ref_now.hour < hour_kst:
            return None
        today_str = ref_now.date().isoformat()
        with self._lock:
            state = self._load_locked()
            if state.get('generated_date') == today_str:
                return None
        digest = self.build_today(now=ref_now)
        with self._lock:
            state = self._load_locked()
            digest['dismissed'] = state.get('dismissed_date') == today_str
            state['generated_date'] = today_str
            state['last_digest'] = digest
            self._save_locked(state)
        return digest

    def dismiss(self, *, now: datetime | None = None) -> dict:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        today_str = ref_now.date().isoformat()
        with self._lock:
            state = self._load_locked()
            state['dismissed_date'] = today_str
            if isinstance(state.get('last_digest'), dict) and state['last_digest'].get('date') == today_str:
                state['last_digest']['dismissed'] = True
            self._save_locked(state)
        return {'dismissed': True, 'date': today_str}

    def configure(self, body: dict) -> dict:
        if not isinstance(body, dict) or not set(body) <= {'enabled', 'hour_kst'}:
            raise LedgerError(400, '아침 브리핑 설정 항목을 확인해 주세요.')
        patch = {}
        if 'enabled' in body:
            patch['briefing_enabled'] = body['enabled']
        if 'hour_kst' in body:
            patch['briefing_hour_kst'] = body['hour_kst']
        if not patch:
            raise LedgerError(400, '변경할 브리핑 설정을 선택해 주세요.')
        updated = self.memory.update_prefs(patch)
        return {
            'enabled': updated['briefing_enabled'],
            'hour_kst': updated['briefing_hour_kst'],
        }
