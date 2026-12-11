"""Background availability watch manager for buses, dining, and events (zero-bypass; never clicks commit/payment)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import subprocess
import threading
import uuid

from agent_memory import WEEKDAYS, AgentMemory, _atomic_write_json_0600, _clean_safe_str
from custom_sites import resolve_site
from free_chat import contains_sensitive_text
from ledger import LedgerError
from openclaw_plan import _clean_subprocess_env, resolve_openclaw_binary
from web_session import SITES

KST = timezone(timedelta(hours=9))
MAX_WATCHES = 20
_ALLOWED_WATCH_STATES = frozenset({'watching', 'paused', 'attention_needed', 'ready_for_approval'})
_ALLOWED_SCHEDULES = frozenset({'interval', 'daily', 'weekly', 'monthly'})


def _safe_int(val, default: int) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().lstrip('+-').isdecimal():
        try:
            return int(val.strip())
        except ValueError:
            return default
    return default


def compute_next_check_at(watch: dict, *, now: datetime) -> datetime:
    """Compute the next KST check timestamp for interval or daily/weekly/monthly recurring routines."""
    ref = now.astimezone(KST)
    raw_kind = watch.get('schedule_kind')
    kind = raw_kind if isinstance(raw_kind, str) and raw_kind in _ALLOWED_SCHEDULES else 'interval'
    if kind == 'interval':
        interval = _safe_int(watch.get('interval_min'), 15)
        return ref + timedelta(minutes=max(5, min(interval, 120)))

    hh = max(0, min(_safe_int(watch.get('run_hour_kst'), 8), 23))
    mm = max(0, min(_safe_int(watch.get('run_minute_kst'), 0), 59))

    if kind == 'daily':
        candidate = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= ref:
            candidate += timedelta(days=1)
        return candidate

    if kind == 'weekly':
        raw_wd = watch.get('weekday')
        wd_key = raw_wd.strip() if isinstance(raw_wd, str) else '금요일'
        wd = WEEKDAYS.get(wd_key, 4)
        days_ahead = (wd - ref.weekday()) % 7
        candidate = (ref + timedelta(days=days_ahead)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= ref:
            candidate += timedelta(days=7)
        return candidate

    # monthly (clamped to day 1..28 so all months exist)
    dom = max(1, min(_safe_int(watch.get('day_of_month'), 1), 28))
    candidate = ref.replace(day=dom, hour=hh, minute=mm, second=0, microsecond=0)
    if candidate <= ref:
        year = ref.year + (1 if ref.month == 12 else 0)
        month = 1 if ref.month == 12 else ref.month + 1
        candidate = candidate.replace(year=year, month=month, day=dom)
    return candidate


class WatchManager:
    """Stores, checks, and optionally mirrors availability watch jobs & recurring routines."""

    def __init__(self, root: Path, *, memory: AgentMemory | None = None, web_session=None, custom_sites=None, notifier=None):
        self.root = Path(root)
        self.path = self.root / 'watches.json'
        self.memory = memory or AgentMemory(self.root)
        self.web_session = web_session
        self.custom_sites = custom_sites
        self.notifier = notifier
        self._lock = threading.Lock()
        self._in_flight: set[str] = set()

    def _load_locked(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            rows = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        return [r for r in rows if isinstance(r, dict) and r.get('id')] if isinstance(rows, list) else []

    def _save_locked(self, rows: list[dict]) -> None:
        _atomic_write_json_0600(self.path, rows[-MAX_WATCHES:])

    def list_watches(self) -> list[dict]:
        with self._lock:
            return list(self._load_locked())

    def create(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict):
            raise LedgerError(400, '감시 등록 형식을 확인해 주세요.')
        allowed = {
            'preset', 'site', 'origin', 'destination', 'weekday', 'date', 'time',
            'query', 'goal', 'interval_min', 'schedule_kind', 'run_hour_kst',
            'run_minute_kst', 'day_of_month',
        }
        if set(body) - allowed:
            raise LedgerError(400, '감시 등록 항목을 확인해 주세요.')

        now = datetime.now(KST)
        preset = body.get('preset')
        fav = self.memory.next_favorite_bus(now=now) if preset == 'favorite_bus' else {}

        site = str(body.get('site') or fav.get('site') or 'kobus').strip()
        site_spec = resolve_site(site, SITES, self.custom_sites)
        if site_spec is None:
            raise LedgerError(400, '감시할 지원 사이트를 선택해 주세요.')

        origin = _clean_safe_str(body['origin'], max_len=24, field='출발지') if 'origin' in body and body['origin'] else fav.get('origin', '')
        destination = _clean_safe_str(body['destination'], max_len=24, field='도착지') if 'destination' in body and body['destination'] else fav.get('destination', '')
        weekday = _clean_safe_str(body['weekday'], max_len=12, field='요일') if 'weekday' in body and body['weekday'] else fav.get('weekday', '')
        date_str = _clean_safe_str(body['date'], max_len=24, field='날짜') if 'date' in body and body['date'] else fav.get('date', '')
        time_str = _clean_safe_str(body['time'], max_len=12, field='시각') if 'time' in body and body['time'] else fav.get('time', '')
        query = _clean_safe_str(body['query'], max_len=80, field='검색어') if 'query' in body and body['query'] else ''

        schedule_kind = str(body.get('schedule_kind') or 'interval').strip()
        if schedule_kind not in _ALLOWED_SCHEDULES:
            raise LedgerError(400, '반복 주기는 interval, daily, weekly, monthly 중 하나여야 해요.')
        run_hour = body.get('run_hour_kst', 8)
        run_minute = body.get('run_minute_kst', 0)
        dom = body.get('day_of_month', 1)
        if type(run_hour) is not int or not (0 <= run_hour <= 23):
            raise LedgerError(400, '실행 시각(시)은 0~23 사이여야 해요.')
        if type(run_minute) is not int or not (0 <= run_minute <= 59):
            raise LedgerError(400, '실행 시각(분)은 0~59 사이여야 해요.')
        if type(dom) is not int or not (1 <= dom <= 28):
            raise LedgerError(400, '매월 실행일은 1~28일 사이여야 해요.')
        if schedule_kind == 'weekly' and weekday not in WEEKDAYS:
            weekday = '금요일'

        default_goal = (
            f'{origin} → {destination} {weekday or date_str} {time_str} 버스 배차·잔여석 확인'
            if origin and destination
            else f'{site_spec["label"]} 빈자리·일정 확인'
        )
        goal = _clean_safe_str(body['goal'], max_len=160, field='목표') if 'goal' in body and body['goal'] else default_goal
        if contains_sensitive_text(goal) or contains_sensitive_text(query):
            raise LedgerError(400, '민감 정보는 감시 조건에 넣을 수 없어요.')

        raw_interval = body.get('interval_min', 15)
        interval_min = raw_interval if type(raw_interval) is int else 15
        interval_min = max(5, min(interval_min, 120))

        title = f'{origin} → {destination} {weekday or date_str} {time_str}'.strip() if origin and destination else site_spec['label']
        watch = {
            'id': str(uuid.uuid4()),
            'preset': str(preset or ''),
            'title': title[:80],
            'site': site,
            'origin': origin,
            'destination': destination,
            'weekday': weekday,
            'date': date_str,
            'time': time_str,
            'query': query,
            'goal': goal,
            'interval_min': interval_min,
            'schedule_kind': schedule_kind,
            'run_hour_kst': run_hour,
            'run_minute_kst': run_minute,
            'day_of_month': dom,
            'state': 'watching',
            'created_by': device,
            'created_at': now.isoformat(),
            'next_check_at': '',
            'last_checked_at': None,
            'last_summary': '감시 등록됨 (승인 전 자동 예매·결제는 하지 않아요)',
        }
        watch['next_check_at'] = compute_next_check_at(watch, now=now).isoformat()
        with self._lock:
            rows = self._load_locked()
            rows.append(watch)
            self._save_locked(rows)
        return watch

    def _run_probe(self, watch: dict, *, now: datetime) -> dict:
        updated = dict(watch)
        updated['last_checked_at'] = now.isoformat()
        updated['next_check_at'] = compute_next_check_at(watch, now=now).isoformat()

        if self.web_session is None:
            updated['last_summary'] = '맥 전용 Chrome 연결 대기 중'
            return updated

        try:
            obs = self.web_session.run(
                'open',
                {'site': watch['site'], **({'query': watch['query']} if watch.get('query') else {})},
                'watch-daemon',
            )
        except LedgerError as exc:
            updated['state'] = 'attention_needed' if exc.status in (403, 409) else 'watching'
            updated['last_summary'] = str(exc)[:140]
            return updated
        except Exception as exc:
            logging.warning('Watch probe failed (%s)', type(exc).__name__)
            updated['last_summary'] = '화면 확인 중 일시 오류가 발생했어요.'
            return updated

        gate = obs.get('gate')
        if gate in ('captcha', 'login', 'payment', 'blocked'):
            updated['state'] = 'attention_needed'
            updated['last_summary'] = f'보안·로그인·결제 확인 필요 ({gate}) — 맥 전용 Chrome에서 직접 확인해 주세요.'
            return updated

        site_spec = resolve_site(watch['site'], SITES, self.custom_sites) or {'label': watch['site']}
        title = str(obs.get('title') or site_spec['label'])
        buttons = obs.get('buttons') or []
        has_commit = any(isinstance(b, dict) and b.get('commit') and not b.get('payment') for b in buttons)
        excerpt = str(obs.get('excerpt') or '').strip()
        if has_commit:
            updated['state'] = 'ready_for_approval'
            updated['last_summary'] = f'{title} 확인됨 · 확정 버튼 앞에서 사용자 승인을 기다려요.'
        else:
            updated['state'] = 'watching'
            updated['last_summary'] = f'{title} · {excerpt[:90]}' if excerpt else f'{title} 확인 완료'
        return updated

    def check_now(self, watch_id: str, *, now: datetime | None = None) -> dict:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        with self._lock:
            if watch_id in self._in_flight:
                raise LedgerError(409, '이미 확인 중인 감시 항목이에요.')
            rows = self._load_locked()
            target = next((r for r in rows if r.get('id') == watch_id), None)
            if target is None:
                raise LedgerError(404, '감시 항목을 찾을 수 없어요.')
            self._in_flight.add(watch_id)
            snapshot = dict(target)

        try:
            probed = self._run_probe(snapshot, now=ref_now)
            with self._lock:
                rows = self._load_locked()
                idx = next((i for i, r in enumerate(rows) if r.get('id') == watch_id), None)
                if idx is None:
                    raise LedgerError(404, '감시 항목을 찾을 수 없어요.')
                current = rows[idx]
                if current.get('state') == 'paused':
                    return dict(current)
                state_changed = probed.get('state') in ('ready_for_approval', 'attention_needed')
                should_notify = (
                    state_changed
                    and self.notifier is not None
                    and current.get('last_notified_state') != probed.get('state')
                )
                if not state_changed:
                    probed['last_notified_state'] = None
                else:
                    probed['last_notified_state'] = current.get('last_notified_state')

            if should_notify:
                try:
                    preferred = self.memory.get_prefs().get('notify_channel', 'kakao')
                    title = f"🔔 포비 감시 알림 · {probed.get('title', '감시')}"
                    nres = self.notifier.notify_event(
                        title,
                        str(probed.get('last_summary') or ''),
                        preferred_channel='kakao' if preferred == 'kakao' else 'local',
                    )
                    if isinstance(nres, dict) and (nres.get('kakao_sent') or nres.get('local_sent')):
                        probed['last_notified_state'] = probed['state']
                except Exception as exc:
                    logging.warning('Watch notify failed (%s)', type(exc).__name__)

            with self._lock:
                rows = self._load_locked()
                for i, r in enumerate(rows):
                    if r.get('id') == watch_id:
                        if r.get('state') == 'paused':
                            return dict(r)
                        rows[i] = probed
                        self._save_locked(rows)
                        return probed
            raise LedgerError(404, '감시 항목을 찾을 수 없어요.')
        finally:
            with self._lock:
                self._in_flight.discard(watch_id)

    def toggle(self, watch_id: str, *, paused: bool | None = None) -> dict:
        now = datetime.now(KST)
        with self._lock:
            rows = self._load_locked()
            for idx, r in enumerate(rows):
                if r.get('id') == watch_id:
                    currently_paused = r.get('state') == 'paused'
                    target_pause = (not currently_paused) if paused is None else bool(paused)
                    r['state'] = 'paused' if target_pause else 'watching'
                    if not target_pause:
                        r['next_check_at'] = compute_next_check_at(r, now=now).isoformat()
                    rows[idx] = r
                    self._save_locked(rows)
                    return dict(r)
        raise LedgerError(404, '감시 항목을 찾을 수 없어요.')

    def delete(self, watch_id: str) -> dict:
        with self._lock:
            rows = self._load_locked()
            kept = [r for r in rows if r.get('id') != watch_id]
            if len(kept) == len(rows):
                raise LedgerError(404, '감시 항목을 찾을 수 없어요.')
            self._save_locked(kept)
        return {'deleted': True, 'id': watch_id}

    def dispatch_due(self, *, now: datetime | None = None) -> int:
        ref_now = now.astimezone(KST) if now is not None else datetime.now(KST)
        with self._lock:
            rows = self._load_locked()
            due_ids = []
            for r in rows:
                if r.get('state') != 'watching':
                    continue
                due_raw = str(r.get('next_check_at') or '')
                try:
                    due_dt = datetime.fromisoformat(due_raw)
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=KST)
                except ValueError:
                    due_dt = ref_now
                if due_dt <= ref_now:
                    due_ids.append(r['id'])
        checked = 0
        for wid in due_ids:
            try:
                self.check_now(wid, now=ref_now)
                checked += 1
            except Exception as exc:
                logging.warning('Watch dispatch failed (%s)', type(exc).__name__)
                continue
        return checked

    def sync_openclaw_cron(self, watch_id: str) -> dict:
        """Optionally register a read-only OpenClaw Cron notification when OpenClaw is installed."""
        with self._lock:
            rows = self._load_locked()
            watch = next((r for r in rows if r.get('id') == watch_id), None)
        if watch is None:
            raise LedgerError(404, '감시 항목을 찾을 수 없어요.')
        binary = resolve_openclaw_binary()
        if binary is None:
            return {'synced': False, 'reason': 'openclaw_not_installed'}
        every = f"{max(5, int(watch.get('interval_min') or 15))}m"
        name = f"pobi-watch-{watch['id'][:8]}"
        msg = f"포비 감시 확인 ({watch['title']}): {watch['goal']} — 승인 전 자동 예매·결제 금지"
        try:
            proc = subprocess.run(
                [str(binary), 'cron', 'add', name, '--every', every, '--message', msg, '--declaration-key', name],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                env=_clean_subprocess_env(),
                check=False,
            )
            return {'synced': proc.returncode == 0, 'name': name}
        except (OSError, subprocess.SubprocessError):
            return {'synced': False, 'reason': 'cron_sync_failed'}

    def run(self, operation: str, body: dict, device: str) -> dict | list:
        if operation == 'list':
            if body:
                raise LedgerError(400, '요청 항목을 확인해 주세요.')
            return {'watches': self.list_watches()}
        if operation == 'create':
            return self.create(body, device)
        if operation == 'check_now':
            wid = body.get('id')
            if not isinstance(wid, str) or not wid:
                raise LedgerError(400, '감시 항목 번호를 확인해 주세요.')
            return self.check_now(wid)
        if operation == 'toggle':
            wid = body.get('id')
            if not isinstance(wid, str) or not wid:
                raise LedgerError(400, '감시 항목 번호를 확인해 주세요.')
            paused = body.get('paused') if isinstance(body.get('paused'), bool) else None
            return self.toggle(wid, paused=paused)
        if operation == 'delete':
            wid = body.get('id')
            if not isinstance(wid, str) or not wid:
                raise LedgerError(400, '감시 항목 번호를 확인해 주세요.')
            return self.delete(wid)
        raise LedgerError(404, '감시 작업을 찾을 수 없어요.')
