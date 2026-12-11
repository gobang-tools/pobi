"""CEO-style parallel task delegation, overnight scheduled batches, tenacious retry, and Agent Time metrics."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

from agent_memory import KST, _atomic_write_json_0600
from free_chat import contains_sensitive_text
from harness_constitution import (
    ALLOWED_WORK_STYLES,
    CONSTITUTION_CLAUSES,
    build_first_meeting_onboarding,
    infer_korean_implicit_context,
)
from ledger import LedgerError
from setup_advisor import build_conversational_setup_guide

MAX_BATCHES = 40
MAX_TASKS_PER_BATCH = 8
MAX_PARALLEL_WORKERS = 4

_SAVED_MINUTES_BY_KIND = {
    'briefing': 5,
    'research': 8,
    'booking_prep': 10,
    'watch_draft': 6,
    'mini_app_draft': 5,
    'mcp_read': 6,
}

_SPLIT_RE = re.compile(
    r'(?:\n+|;+|\s+(?:그리고|하고|그다음에|이어서)\s+|(?<=한)\s+다음에\s+|(?<=[해봐줘요고짜어])\s*,\s+|'
    r'(?<=(?:알아보|확인하|점검하|비교하|정리하|체크하|찾아보|준비하|살펴보|검색하|조사하))고\s+(?:나서\s+)?|'
    r'(?:^|\s)(?:\d+[.)]|[①-⑩]|[-•])\s+)'
)
_BOOKING_RE = re.compile(
    r'예매|예약|버스|코레일|ktx|srt|기차표?|열차|티켓|항공권|숙소|호텔|식당|캐치테이블|쇼핑|결제|주문|환불(?:해|하|신청|진행|처리)',
    re.IGNORECASE,
)
_BRIEFING_RE = re.compile(r'일정|브리핑|충돌|스케줄|캘린더')
_WATCH_RE = re.compile(r'빈자리|감시|취소표|알림')
_MINIAPP_RE = re.compile(r'미니앱|정산|n빵|엔빵|각출|영수증|더치페이|체크리스트|보드', re.IGNORECASE)
_MCP_RE = re.compile(r'노션|깃허브|slack|슬랙|mcp|조회', re.IGNORECASE)
_HHMM_RE = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')


def _compute_next_run_iso(hhmm: str = '02:00', *, now: datetime | None = None) -> str:
    ref = now.astimezone(KST) if now is not None else datetime.now(KST)
    m = _HHMM_RE.match((hhmm or '02:00').strip())
    hh, mm = (int(m.group(1)), int(m.group(2))) if m else (2, 0)
    target = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= ref:
        target = target + timedelta(days=1)
    return target.isoformat()


class DelegationManager:
    """Decomposes CEO requests into parallel subtasks with tenacity retries, overnight queuing, and Zero-Bypass gates."""

    def __init__(
        self,
        root: Path,
        *,
        model_hub=None,
        memory=None,
        briefings=None,
        ledger=None,
        mcp_bridge=None,
        mini_apps=None,
        watches=None,
        notifier=None,
    ):
        self.root = Path(root)
        self.path = self.root / 'delegation_queue.json'
        self.model_hub = model_hub
        self.memory = memory
        self.briefings = briefings
        self.ledger = ledger
        self.mcp_bridge = mcp_bridge
        self.mini_apps = mini_apps
        self.watches = watches
        self.notifier = notifier
        self._lock = threading.Lock()

    def _load_locked(self) -> dict:
        if not self.path.is_file():
            return {'batches': []}
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'batches': []}
        if not isinstance(raw, dict) or not isinstance(raw.get('batches'), list):
            return {'batches': []}
        return raw

    def _save_locked(self, data: dict) -> None:
        data['batches'] = list(data.get('batches') or [])[-MAX_BATCHES:]
        _atomic_write_json_0600(self.path, data)

    def _classify_task(self, text: str) -> tuple[str, bool]:
        if _BOOKING_RE.search(text):
            return 'booking_prep', True
        if _WATCH_RE.search(text):
            return 'watch_draft', True
        if _MINIAPP_RE.search(text):
            return 'mini_app_draft', False
        if _BRIEFING_RE.search(text):
            return 'briefing', False
        if _MCP_RE.search(text) and self.mcp_bridge is not None:
            tools = self.mcp_bridge.select_relevant_tools(text, limit=1)
            if tools:
                return 'mcp_read', not bool(tools[0].get('read_only', True))
        return 'research', False

    def decompose_prompt(self, prompt: str, *, items: list[str] | None = None) -> list[dict]:
        raw_items: list[str] = []
        if isinstance(items, list):
            for entry in items:
                cleaned = ' '.join(str(entry or '').split()).strip()
                if cleaned:
                    raw_items.append(cleaned)
        else:
            text = (prompt or '').strip()
            if not text:
                raise LedgerError(400, '위임할 지시 내용을 입력해 주세요.')
            if contains_sensitive_text(text):
                raise LedgerError(403, '비밀번호·카드·OTP 등 민감 정보는 위임 작업에 넣을 수 없어요.')
            parts = [p.strip(' ,.') for p in _SPLIT_RE.split(text) if p and p.strip(' ,.')]
            raw_items = [p for p in parts if len(p) >= 2] or [text]

        tasks: list[dict] = []
        for idx, item in enumerate(raw_items[:MAX_TASKS_PER_BATCH], start=1):
            if contains_sensitive_text(item):
                raise LedgerError(403, '비밀번호·카드·OTP 등 민감 정보는 위임 작업에 넣을 수 없어요.')
            clean = item[:240]
            kind, needs_approval = self._classify_task(clean)
            tasks.append({
                'id': f'task_{idx}_{secrets.token_hex(3)}',
                'title': clean,
                'kind': kind,
                'state': 'queued',
                'requires_approval': needs_approval,
                'attempts': 0,
                'summary': '',
                'risk_note': '',
                'fallback_note': '',
                'duration_sec': 0.0,
            })
        if not tasks:
            raise LedgerError(400, '실행할 세부 작업이 비어 있어요.')
        return tasks

    def _run_subtask(self, task: dict) -> dict:
        t0 = time.monotonic()
        res = dict(task)
        title = res['title']
        kind = res['kind']
        prefs = self.memory.get_prefs() if self.memory is not None else {}
        slots = self.ledger.upcoming_slots() if self.ledger is not None else []
        recent = self.memory.recent_facts(limit=3) if self.memory is not None else []
        implicit = infer_korean_implicit_context(title, prefs=prefs, recent_facts=recent, upcoming_slots=slots)

        if kind == 'booking_prep':
            bus = self.memory.next_favorite_bus() if self.memory is not None else None
            bus_hint = f"{bus.get('origin', '')}→{bus.get('destination', '')} {bus.get('date', '')} {bus.get('time', '')}".strip() if isinstance(bus, dict) else implicit['compact_hint']
            res['attempts'] = 1
            res['state'] = 'needs_approval'
            res['requires_approval'] = True
            res['summary'] = f"준비 완료 (승인 대기): {title} · 조건 [{bus_hint}]"
            res['risk_note'] = 'Zero-Bypass 원칙에 따라 실제 예매 확정·결제는 사용자 승인 및 3대 페이 인계 후 진행합니다.'

        elif kind == 'watch_draft':
            res['attempts'] = 1
            res['state'] = 'needs_approval'
            res['requires_approval'] = True
            res['summary'] = f"감시 등록 초안: {title} · 기준 [{implicit['compact_hint']}]"
            res['risk_note'] = '승인하시면 백그라운드 빈자리 감시에 반영됩니다.'

        elif kind == 'briefing':
            res['attempts'] = 1
            if self.briefings is not None:
                dig = self.briefings.build_today()
                lines = dig.get('lines') or []
                conflicts = dig.get('conflicts') or []
                conflict_txt = f" · 충돌경고 {len(conflicts)}건" if conflicts else ''
                res['summary'] = (' / '.join(str(x) for x in lines[:2]) + conflict_txt)[:280]
            else:
                res['summary'] = f"등록된 일정 {len(slots)}건 확인 ({implicit['time_context']})"
            res['state'] = 'done'

        elif kind == 'mini_app_draft':
            res['attempts'] = 1
            created_title = ''
            if self.mini_apps is not None:
                try:
                    out = self.mini_apps.generate({'prompt': title, 'provider': 'hub'})
                    app = out.get('app') if isinstance(out, dict) else None
                    if isinstance(app, dict):
                        created_title = str(app.get('title') or '')
                except Exception as exc:
                    res['fallback_note'] = f'기본 템플릿 초안으로 정리 ({type(exc).__name__})'
            res['summary'] = (
                f"미니앱 보드 생성 완료: {created_title}" if created_title else f"오프라인 미니앱 초안 준비: {title}"
            )
            res['state'] = 'done'

        elif kind == 'mcp_read':
            res['attempts'] = 1
            tools = self.mcp_bridge.select_relevant_tools(title, limit=1) if self.mcp_bridge is not None else []
            if tools:
                tool = tools[0]
                outcome = self.mcp_bridge.execute_or_stage_tool_call(tool['server_id'], tool['name'], {'query': title})
                if outcome.get('executed'):
                    res['state'] = 'done'
                    res['summary'] = f"MCP 조회 완료 ({tool['server_id']}.{tool['name']}): {str(outcome.get('wrapped_output') or '')[:160]}"
                else:
                    res['state'] = 'needs_approval'
                    res['requires_approval'] = True
                    res['summary'] = f"MCP 쓰기 승인 필요 ({tool['server_id']}.{tool['name']}): {title}"
            else:
                res['state'] = 'done'
                res['summary'] = f"연결된 MCP 도구가 없어 로컬 기준으로 정리했어요: {title}"

        else:
            # 'research' with tenacity retry (up to 2 attempts) + local fallback
            answer_txt = ''
            first_err = ''
            if self.model_hub is not None:
                res['attempts'] = 1
                try:
                    out = self.model_hub.answer_agent({'prompt': title, 'confirm_external': True})
                    answer_txt = str((out or {}).get('answer') or '').strip()
                except Exception as exc:
                    first_err = str(exc) or type(exc).__name__
                    res['attempts'] = 2
                    try:
                        retry_prompt = f"{title} (막힌 이유를 피해 핵심 요약과 실행 가능한 대안 1가지를 알려주세요)"
                        out2 = self.model_hub.answer_agent({'prompt': retry_prompt, 'confirm_external': True})
                        answer_txt = str((out2 or {}).get('answer') or '').strip()
                        res['fallback_note'] = f'1차 시도 실패({first_err[:40]}) 후 재시도 성공'
                    except Exception as exc2:
                        res['fallback_note'] = f'AI 재시도 실패({type(exc2).__name__}) → 로컬 기억·가이드 폴백'

            if not answer_txt:
                res['attempts'] = max(1, res['attempts'])
                guide = build_conversational_setup_guide(title)
                if guide.get('matched'):
                    answer_txt = str(guide['answer'])[:280]
                elif self.memory is not None:
                    hits = self.memory.search_archive(title.split()[0], limit=2)
                    if hits:
                        answer_txt = f"과거 기억 {len(hits)}건 참조: {hits[0].get('fact', '')}"[:240]
                    else:
                        answer_txt = f"로컬 컨텍스트 점검 완료 ({implicit['compact_hint']}): AI 허브 키/로컬 모델을 연결하면 심층 조사까지 자동 실행됩니다."
                else:
                    answer_txt = f"작업 정리 완료 ({implicit['compact_hint']})"
            res['state'] = 'done'
            res['summary'] = answer_txt[:320]

        res['duration_sec'] = max(0.05, round(time.monotonic() - t0, 3))
        return res

    def _execute_batch_obj(self, batch: dict) -> dict:
        batch_t0 = time.monotonic()
        raw_tasks = list(batch.get('tasks') or [])
        max_workers = max(1, min(MAX_PARALLEL_WORKERS, len(raw_tasks)))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            done_tasks = list(pool.map(self._run_subtask, raw_tasks))

        wall_sec = max(0.05, round(time.monotonic() - batch_t0, 3))
        agent_seconds = round(sum(float(t.get('duration_sec') or 0.05) for t in done_tasks), 3)
        needs_approval = sum(1 for t in done_tasks if t.get('state') == 'needs_approval')
        completed = sum(1 for t in done_tasks if t.get('state') == 'done')
        saved_min = sum(_SAVED_MINUTES_BY_KIND.get(str(t.get('kind')), 5) for t in done_tasks)

        batch['tasks'] = done_tasks
        batch['state'] = 'needs_approval' if needs_approval else 'done'
        batch['completed_at'] = datetime.now(KST).isoformat()
        batch['wall_seconds'] = wall_sec
        batch['agent_seconds'] = agent_seconds
        batch['parallel_peak'] = max_workers
        batch['delegation_multiplier'] = round(agent_seconds / wall_sec, 2)
        batch['estimated_minutes_saved'] = saved_min

        if self.memory is not None:
            self.memory.flush_turn(
                batch.get('prompt') or batch.get('title') or 'CEO 병렬 위임',
                f"병렬 {len(done_tasks)}건 실행 (완료 {completed}, 승인대기 {needs_approval})",
                {'tool': 'ceo_delegate'},
            )
        return batch

    def status(self) -> dict:
        prefs = self.memory.get_prefs() if self.memory is not None else {}
        with self._lock:
            batches = list(self._load_locked().get('batches') or [])

        tasks_completed = 0
        tasks_needs_approval = 0
        overnight_queued = 0
        overnight_completed = 0
        parallel_peak = 1
        agent_sec_total = 0.0
        wall_sec_total = 0.0
        saved_min_total = 0

        for b in batches:
            if b.get('mode') == 'overnight':
                if b.get('state') == 'scheduled':
                    overnight_queued += 1
                else:
                    overnight_completed += 1
            parallel_peak = max(parallel_peak, int(b.get('parallel_peak') or 1))
            agent_sec_total += float(b.get('agent_seconds') or 0.0)
            wall_sec_total += float(b.get('wall_seconds') or 0.0)
            saved_min_total += int(b.get('estimated_minutes_saved') or 0)
            for t in b.get('tasks') or []:
                st = t.get('state')
                if st in ('done', 'approved'):
                    tasks_completed += 1
                elif st == 'needs_approval':
                    tasks_needs_approval += 1

        multiplier = round(agent_sec_total / wall_sec_total, 2) if wall_sec_total > 0 else float(parallel_peak)
        return {
            'batches': list(reversed(batches))[:15],
            'stats': {
                'batches_total': len(batches),
                'tasks_completed': tasks_completed,
                'tasks_needs_approval': tasks_needs_approval,
                'overnight_queued': overnight_queued,
                'overnight_completed': overnight_completed,
                'parallel_peak': parallel_peak,
                'agent_seconds_total': round(agent_sec_total, 2),
                'wall_seconds_total': round(wall_sec_total, 2),
                'delegation_multiplier': multiplier,
                'estimated_minutes_saved': saved_min_total,
            },
            'work_style': str(prefs.get('work_style') or 'ceo_delegate'),
            'onboarding': build_first_meeting_onboarding(prefs),
            'constitution_summary': [c['title'] for c in CONSTITUTION_CLAUSES],
        }

    def create_batch(self, body: dict, *, now: datetime | None = None) -> dict:
        if not isinstance(body, dict):
            raise LedgerError(400, '위임 요청 형식을 확인해 주세요.')
        mode = str(body.get('mode') or 'now').strip()
        if mode not in ('now', 'overnight'):
            raise LedgerError(400, '실행 모드는 now(즉시 병렬) 또는 overnight(야간 예약)만 가능해요.')
        prompt = str(body.get('prompt') or '').strip()
        items = body.get('items') if isinstance(body.get('items'), list) else None
        tasks = self.decompose_prompt(prompt, items=items)
        title = str(body.get('title') or tasks[0]['title'])[:60]
        ref = now.astimezone(KST) if now is not None else datetime.now(KST)
        batch_id = f'del_{secrets.token_hex(5)}'
        batch = {
            'id': batch_id,
            'title': title,
            'prompt': (prompt or ' / '.join(t['title'] for t in tasks))[:400],
            'mode': mode,
            'state': 'scheduled' if mode == 'overnight' else 'running',
            'created_at': ref.isoformat(),
            'run_after_iso': _compute_next_run_iso(str(body.get('run_at_kst') or '02:00'), now=ref) if mode == 'overnight' else ref.isoformat(),
            'completed_at': None,
            'wall_seconds': 0.0,
            'agent_seconds': 0.0,
            'parallel_peak': min(MAX_PARALLEL_WORKERS, len(tasks)),
            'delegation_multiplier': 1.0,
            'estimated_minutes_saved': 0,
            'overnight_dispatched': False,
            'tasks': tasks,
        }
        if mode == 'now':
            batch = self._execute_batch_obj(batch)

        with self._lock:
            data = self._load_locked()
            data['batches'].append(batch)
            self._save_locked(data)
        return batch

    def dispatch_due(self, *, now: datetime | None = None) -> list[dict]:
        ref = now.astimezone(KST) if now is not None else datetime.now(KST)
        due_batches: list[dict] = []
        with self._lock:
            data = self._load_locked()
            for b in data['batches']:
                if b.get('state') != 'scheduled':
                    continue
                try:
                    due_dt = datetime.fromisoformat(str(b.get('run_after_iso') or ''))
                    if due_dt.tzinfo is None:
                        due_dt = due_dt.replace(tzinfo=KST)
                except ValueError:
                    due_dt = ref
                if due_dt <= ref:
                    due_batches.append(json.loads(json.dumps(b)))

        dispatched: list[dict] = []
        for copy_b in due_batches:
            done_b = self._execute_batch_obj(copy_b)
            done_b['overnight_dispatched'] = True
            with self._lock:
                data = self._load_locked()
                for idx, cur in enumerate(data['batches']):
                    if cur.get('id') == done_b['id']:
                        data['batches'][idx] = done_b
                        break
                self._save_locked(data)
            dispatched.append(done_b)
            if self.notifier is not None:
                try:
                    self.notifier.notify_event(
                        '야간 자동 위임 완료',
                        f"{done_b['title']} ({len(done_b['tasks'])}건 처리 · 승인 대기 {sum(1 for t in done_b['tasks'] if t['state'] == 'needs_approval')}건)",
                    )
                except Exception:
                    pass
        return dispatched

    def run_batch_now(self, batch_id: str) -> dict:
        target_id = str(batch_id or '').strip()
        with self._lock:
            data = self._load_locked()
            found = next((json.loads(json.dumps(b)) for b in data['batches'] if b.get('id') == target_id), None)
        if found is None:
            raise LedgerError(404, '위임 배치를 찾을 수 없어요.')
        done_b = self._execute_batch_obj(found)
        with self._lock:
            data = self._load_locked()
            for idx, cur in enumerate(data['batches']):
                if cur.get('id') == target_id:
                    data['batches'][idx] = done_b
                    break
            self._save_locked(data)
        return done_b

    def approve_task(self, batch_id: str, task_id: str, approved: bool) -> dict:
        bid = str(batch_id or '').strip()
        tid = str(task_id or '').strip()
        with self._lock:
            data = self._load_locked()
            target_batch = next((b for b in data['batches'] if b.get('id') == bid), None)
            if target_batch is None:
                raise LedgerError(404, '위임 배치를 찾을 수 없어요.')
            target_task = next((t for t in (target_batch.get('tasks') or []) if t.get('id') == tid), None)
            if target_task is None:
                raise LedgerError(404, '위임 세부 작업을 찾을 수 없어요.')
            if target_task.get('state') != 'needs_approval':
                raise LedgerError(409, '승인 대기 중인 작업만 승인·거절할 수 있어요.')
            target_task['state'] = 'approved' if approved else 'rejected'
            target_task['summary'] = (
                f"{target_task['summary']} → 사용자 승인 완료"
                if approved
                else f"{target_task['summary']} → 사용자 거절"
            )
            still_waiting = any(t.get('state') == 'needs_approval' for t in target_batch.get('tasks') or [])
            target_batch['state'] = 'needs_approval' if still_waiting else 'done'
            self._save_locked(data)
            snapshot = json.loads(json.dumps(target_batch))
        if self.memory is not None:
            self.memory.flush_turn(
                target_task['title'],
                '사용자 승인 완료' if approved else '사용자 거절',
                {'tool': 'ceo_delegate', 'approved': approved},
            )
        return snapshot

    def cancel_batch(self, batch_id: str) -> dict:
        bid = str(batch_id or '').strip()
        with self._lock:
            data = self._load_locked()
            target = next((b for b in data['batches'] if b.get('id') == bid), None)
            if target is None:
                raise LedgerError(404, '위임 배치를 찾을 수 없어요.')
            if target.get('state') != 'scheduled':
                raise LedgerError(409, '예약 대기 중인 야간 배치만 취소할 수 있어요.')
            target['state'] = 'cancelled'
            self._save_locked(data)
            return json.loads(json.dumps(target))

    def set_work_style(self, work_style: str) -> dict:
        clean = str(work_style or '').strip()
        if clean not in ALLOWED_WORK_STYLES:
            raise LedgerError(400, '작업 호흡은 ceo_delegate, warm_partner, concise_exec 중 하나여야 해요.')
        if self.memory is not None:
            self.memory.update_prefs({'work_style': clean})
        return {'work_style': clean}
