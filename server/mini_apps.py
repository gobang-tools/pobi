"""Declarative Zero-Network Mini-App schema, 0600 Vault (max 32), live local read-only bindings,
and sanitized .pobiapp/.pobiapp template sharing."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import re
import threading
import uuid

from agent_memory import KST, AgentMemory, _atomic_write_json_0600
from free_chat import contains_sensitive_text
from ledger import LedgerError
from reservation_ledger import ReservationLedger

MAX_MINI_APPS = 32
MAX_PINNED = 2
MAX_BLOCKS = 12
MAX_PAYLOAD_BYTES = 32768
MINIAPP_FORMAT = 'pobi-miniapp-v1'
_ACCEPTED_FORMATS = frozenset({'pobi-miniapp-v1', 'pobi-miniapp-v1'})

ALLOWED_BLOCK_TYPES = frozenset({
    'checklist',
    'decision_picker',
    'split_calc',
    'tracker_log',
    'comparison_table',
    'live_source_bind',
})
ALLOWED_CATEGORIES = frozenset({'naver', 'travel', 'money', 'daily'})
ALLOWED_LIVE_SOURCES = frozenset({'briefing', 'watches', 'favorite_bus', 'reservation_ledger'})

_FORBIDDEN_CONTENT_RE = re.compile(
    r'<[^>]*>|on[a-z]+\s*=|(?:javascript|vbscript|file|ftp|data)\s*:|'
    r'https?://|www\.|\b[A-Za-z0-9-]+\.(?:com|net|org|kr|co\.kr|io|ai)\b',
    re.IGNORECASE,
)


def _clean_text(value, *, max_len: int, field: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        if allow_empty and value is None:
            return ''
        raise LedgerError(400, f'{field} 형식을 확인해 주세요.')
    cleaned = ' '.join(value.split()).strip()
    if not cleaned:
        if allow_empty:
            return ''
        raise LedgerError(400, f'{field} 내용을 입력해 주세요.')
    if len(cleaned) > max_len or any(ord(ch) < 32 for ch in cleaned):
        raise LedgerError(400, f'{field} 길이나 문자를 확인해 주세요.')
    if _FORBIDDEN_CONTENT_RE.search(cleaned):
        raise LedgerError(400, f'{field}에는 스크립트나 외부 인터넷 주소를 넣을 수 없어요.')
    if contains_sensitive_text(cleaned):
        raise LedgerError(400, '민감 정보나 금융 정보는 미니앱에 저장할 수 없어요.')
    return cleaned


def _validate_block(raw_blk: dict, idx: int) -> dict:
    if not isinstance(raw_blk, dict):
        raise LedgerError(400, '미니앱 블록 형식을 확인해 주세요.')
    btype = raw_blk.get('type')
    if btype not in ALLOWED_BLOCK_TYPES:
        raise LedgerError(400, '허용된 선언형 블록 종류만 사용할 수 있어요.')
    bid_raw = str(raw_blk.get('id') or f'blk_{idx + 1}').strip()
    if contains_sensitive_text(bid_raw) or _FORBIDDEN_CONTENT_RE.search(bid_raw):
        raise LedgerError(400, '민감 정보나 금지된 문자열을 블록 ID에 넣을 수 없어요.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,24}', bid_raw):
        bid_raw = f'blk_{idx + 1}'
    title = _clean_text(raw_blk.get('title') or btype, max_len=48, field='블록 제목')
    blk: dict = {'id': bid_raw, 'type': btype, 'title': title}

    if btype == 'checklist':
        items_raw = raw_blk.get('items')
        if not isinstance(items_raw, list) or not items_raw or not all(isinstance(it, str) for it in items_raw):
            raise LedgerError(400, '체크리스트에는 1개 이상의 문자열 항목이 필요해요.')
        blk['items'] = [
            _clean_text(item, max_len=60, field='체크리스트 항목')
            for item in items_raw[:20]
        ]
    elif btype == 'decision_picker':
        opts_raw = raw_blk.get('options')
        if not isinstance(opts_raw, list) or len(opts_raw) < 2 or not all(isinstance(opt, str) for opt in opts_raw):
            raise LedgerError(400, '랜덤/결정 고르기에는 2개 이상 문자열 선택지가 필요해요.')
        blk['options'] = [
            _clean_text(opt, max_len=40, field='선택지')
            for opt in opts_raw[:12]
        ]
    elif btype == 'split_calc':
        total = raw_blk.get('total_krw', 0)
        people = raw_blk.get('people', 2)
        if type(total) is not int or total < 0 or total > 100_000_000:
            total = 0
        if type(people) is not int or people < 1 or people > 50:
            people = 2
        blk['total_krw'] = total
        blk['people'] = people
        labels_raw = raw_blk.get('labels') or []
        if not isinstance(labels_raw, list) or not all(isinstance(l, str) for l in labels_raw):
            raise LedgerError(400, '참여자 이름 형식을 확인해 주세요.')
        blk['labels'] = [_clean_text(l, max_len=24, field='참여자') for l in labels_raw[:12]]
    elif btype == 'tracker_log':
        blk['unit'] = _clean_text(raw_blk.get('unit') or '회', max_len=16, field='단위')
        target = raw_blk.get('target')
        blk['target'] = target if type(target) is int and 1 <= target <= 1_000_000 else None
    elif btype == 'comparison_table':
        cols_raw = raw_blk.get('columns') or []
        rows_raw = raw_blk.get('rows') or []
        if not isinstance(cols_raw, list) or not cols_raw or not all(isinstance(c, str) for c in cols_raw):
            raise LedgerError(400, '비교표에는 1개 이상의 문자열 열 이름이 필요해요.')
        cols = [_clean_text(c, max_len=24, field='표 열') for c in cols_raw[:5]]
        rows: list[list[str]] = []
        if isinstance(rows_raw, list):
            for r in rows_raw[:12]:
                if isinstance(r, list) and all(isinstance(cell, str) for cell in r):
                    rows.append([
                        _clean_text(cell, max_len=40, field='표 셀', allow_empty=True)
                        for cell in r[: len(cols)]
                    ])
        blk['columns'] = cols
        blk['rows'] = rows
    elif btype == 'live_source_bind':
        source = raw_blk.get('source')
        if source not in ALLOWED_LIVE_SOURCES:
            raise LedgerError(400, '허용된 로컬 읽기 전용 데이터 소스만 연결할 수 있어요.')
        blk['source'] = source
    return blk


def validate_mini_app_spec(raw: dict) -> dict:
    """Validate and normalize a declarative Zero-Network Mini-App specification."""
    if not isinstance(raw, dict):
        raise LedgerError(400, '미니앱 정의 형식을 확인해 주세요.')
    raw_bytes = len(json.dumps(raw, ensure_ascii=False).encode('utf-8'))
    if raw_bytes > MAX_PAYLOAD_BYTES:
        raise LedgerError(413, '미니앱 데이터 크기는 32KB 이하만 지원해요.')

    title = _clean_text(raw.get('title'), max_len=48, field='미니앱 이름')
    desc = _clean_text(raw.get('description') or '', max_len=140, field='설명', allow_empty=True)
    cat = str(raw.get('category') or 'daily').strip().lower()
    if cat not in ALLOWED_CATEGORIES:
        cat = 'daily'

    blocks_raw = raw.get('blocks')
    if not isinstance(blocks_raw, list) or not blocks_raw:
        raise LedgerError(400, '미니앱에는 최소 1개 블록이 필요해요.')
    if len(blocks_raw) > MAX_BLOCKS:
        raise LedgerError(400, f'미니앱 블록은 최대 {MAX_BLOCKS}개까지 넣을 수 있어요.')

    blocks = [_validate_block(blk, idx) for idx, blk in enumerate(blocks_raw)]
    return {
        'title': title,
        'description': desc,
        'category': cat,
        'blocks': blocks,
    }


def _check_state_node(node) -> None:
    if isinstance(node, str):
        if any(ord(ch) < 32 for ch in node):
            raise LedgerError(400, '상태 값에 제어 문자를 넣을 수 없어요.')
        if _FORBIDDEN_CONTENT_RE.search(node):
            raise LedgerError(400, '상태 값에 스크립트나 외부 인터넷 주소를 넣을 수 없어요.')
        if contains_sensitive_text(node):
            raise LedgerError(400, '민감 정보나 금융 정보는 저장할 수 없어요.')
        return
    if isinstance(node, dict):
        for k, v in node.items():
            _check_state_node(str(k))
            _check_state_node(v)
        return
    if isinstance(node, list):
        for item in node:
            _check_state_node(item)


def _sanitize_state(raw_state) -> dict:
    if not isinstance(raw_state, dict):
        raise LedgerError(400, '미니앱 상태 형식을 확인해 주세요.')
    encoded = json.dumps(raw_state, ensure_ascii=False).encode('utf-8')
    if len(encoded) > 16384:
        raise LedgerError(413, '미니앱 상태 데이터가 너무 커요.')
    _check_state_node(raw_state)
    return deepcopy(raw_state)


_STARTER_TEMPLATES = (
    {
        'template_id': 'naver_outing_pack',
        'title': '네이버 예약·쇼핑 외출 보드',
        'description': '오늘 예약한 일정과 외출 준비물, 귀가 수단 결정을 한 화면에서 확인해요.',
        'category': 'naver',
        'blocks': [
            {'id': 'live_sched', 'type': 'live_source_bind', 'title': '다가오는 예약·브리핑', 'source': 'reservation_ledger'},
            {'id': 'prep_list', 'type': 'checklist', 'title': '외출 전 챙기기', 'items': ['교통카드/모바일 티켓 확인', '보조배터리', '예약 시간 10분 전 도착']},
            {'id': 'pick_move', 'type': 'decision_picker', 'title': '오늘 귀가·저녁 정하기', 'options': ['지하철 이동', '택시 타기', '근처 카페 들르기']},
        ],
    },
    {
        'template_id': 'dutch_pay_calc',
        'title': '모임 정산·N빵 계산기',
        'description': '총액과 인원수만 넣으면 1인당 부담액과 자투리를 바로 계산해요.',
        'category': 'money',
        'blocks': [
            {'id': 'split_main', 'type': 'split_calc', 'title': '더치페이 계산', 'total_krw': 60000, 'people': 3, 'labels': ['1번', '2번', '3번']},
            {'id': 'pay_checks', 'type': 'checklist', 'title': '정산 확인 목록', 'items': ['영수증 합계 확인', '각자 송금 여부 표시']},
            {'id': 'expense_log', 'type': 'tracker_log', 'title': '차수별 지출 기록', 'unit': '원'},
        ],
    },
    {
        'template_id': 'trip_seat_checklist',
        'title': '기차·버스 출장 체크리스트',
        'description': '단골 노선·감시 현황 연동과 출발 전 점검표, 수단별 비교표를 묶었어요.',
        'category': 'travel',
        'blocks': [
            {'id': 'bus_bind', 'type': 'live_source_bind', 'title': '내 단골 버스 연동', 'source': 'favorite_bus'},
            {'id': 'watch_bind', 'type': 'live_source_bind', 'title': '빈자리 감시 현황', 'source': 'watches'},
            {'id': 'pack_list', 'type': 'checklist', 'title': '출발 체크리스트', 'items': ['코레일/티머니 예매 시간 확인', '모바일 승차권 배터리 확인', '우산·외투 챙기기']},
            {
                'id': 'mode_cmp',
                'type': 'comparison_table',
                'title': '이동 수단 빠른 비교',
                'columns': ['수단', '소요', '장점'],
                'rows': [['KTX', '2시간 33분', '가장 빠름'], ['고속버스', '3시간 25분', '직통 좌석']],
            },
        ],
    },
)


def starter_templates() -> list[dict]:
    return [deepcopy(t) for t in _STARTER_TEMPLATES]


def _compose_offline_from_prompt(prompt: str) -> dict:
    low = prompt.lower()
    if any(tok in low for tok in ('더치', 'n빵', '정산', '나누', '계산')):
        base = deepcopy(_STARTER_TEMPLATES[1])
        base['title'] = prompt[:32].strip() if len(prompt.strip()) <= 32 else '모임 정산·N빵 계산기'
        return base
    if any(tok in low for tok in ('기차', '버스', '여행', '출장', '제주', '체크리스트', '준비물')):
        base = deepcopy(_STARTER_TEMPLATES[2])
        base['title'] = prompt[:32].strip() if len(prompt.strip()) <= 32 else base['title']
        return base
    if any(tok in low for tok in ('네이버', '외출', '예약', '쇼핑', '비교')):
        base = deepcopy(_STARTER_TEMPLATES[0])
        base['title'] = prompt[:32].strip() if len(prompt.strip()) <= 32 else base['title']
        return base
    return {
        'title': prompt[:28].strip() or '맞춤 체크리스트 보드',
        'description': '대화 요청을 바탕으로 구성한 선언형 오프라인 미니앱이에요.',
        'category': 'daily',
        'blocks': [
            {'id': 'chk_1', 'type': 'checklist', 'title': '할 일 목록', 'items': ['핵심 준비 1단계', '마무리 확인 2단계']},
            {'id': 'pick_1', 'type': 'decision_picker', 'title': '선택 도우미', 'options': ['A안 진행', 'B안 진행']},
        ],
    }


_MINIAPP_LLM_INSTRUCTIONS = (
    '당신은 소유자의 개인 비서 내부에 들어가는 "선언형 Zero-Network 미니앱" 설계기입니다.\n'
    '절대로 HTML, script, URL, 개인정보, 외부 네트워크 코드를 출력하지 마세요.\n'
    '허용된 블록 type 6종만 사용하세요: checklist, decision_picker, split_calc, tracker_log, comparison_table, live_source_bind.\n'
    'live_source_bind의 source는 briefing, watches, favorite_bus, reservation_ledger 중 하나여야 합니다.\n'
    '반드시 아래 JSON 객체 하나만 출력하세요:\n'
    '{"title":"<48자 이내>","description":"<140자 이내>","category":"naver|travel|money|daily","blocks":[...]}'
)


class MiniAppManager:
    """Thread-safe 0600 Vault for declarative Mini-Apps (max 32) and sanitized .pobiapp/.pobiapp sharing."""

    def __init__(
        self,
        root: Path,
        *,
        chat=None,
        gemini=None,
        openclaw=None,
        memory: AgentMemory | None = None,
        watches=None,
        briefings=None,
        ledger: ReservationLedger | None = None,
    ):
        self.root = Path(root)
        self.path = self.root / 'mini_apps.json'
        self.chat = chat
        self.gemini = gemini
        self.openclaw = openclaw
        self.memory = memory or AgentMemory(self.root)
        self.watches = watches
        self.briefings = briefings
        self.ledger = ledger if ledger is not None else ReservationLedger(self.root)
        self._lock = threading.Lock()

    def _load_locked(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        return [r for r in raw if isinstance(r, dict) and r.get('id')] if isinstance(raw, list) else []

    def _save_locked(self, apps: list[dict]) -> None:
        _atomic_write_json_0600(self.path, apps[:MAX_MINI_APPS])

    def _read_live_source(self, source: str) -> dict:
        if source == 'favorite_bus':
            try:
                bus = self.memory.next_favorite_bus()
                return {
                    'summary': f"{bus.get('date', '')}({bus.get('weekday', '')}) {bus.get('time', '')} {bus.get('origin', '')}→{bus.get('destination', '')}".strip(),
                    'items': [bus],
                }
            except Exception:
                return {'summary': '단골 버스 정보 없음', 'items': []}
        if source == 'watches':
            if self.watches is None:
                return {'summary': '감시 0건', 'items': []}
            try:
                rows = list(self.watches.list_watches())
                summary = f'총 {len(rows)}건 · 승인 대기 {sum(1 for r in rows if r.get("state") == "ready_for_approval")}건'
                return {
                    'summary': summary,
                    'items': [
                        {'title': str(r.get('label') or r.get('goal') or r.get('site') or '감시')[:48], 'state': str(r.get('state') or '')}
                        for r in rows[:5]
                    ],
                }
            except Exception:
                return {'summary': '감시 조회 불가', 'items': []}
        if source == 'reservation_ledger':
            try:
                slots = self.ledger.upcoming_slots()
                return {
                    'summary': f'다가오는 일정 {len(slots)}건' if slots else '등록된 일정 없음',
                    'items': [
                        {'title': str(s.get('title') or ''), 'start_at': str(s.get('start_at') or ''), 'kind': str(s.get('kind') or '')}
                        for s in slots[:5]
                    ],
                }
            except Exception:
                return {'summary': '일정 원장 없음', 'items': []}
        # briefing
        if self.briefings is not None:
            try:
                digest = self.briefings.build_today()
                return {'summary': ' / '.join(digest.get('lines') or [])[:140], 'items': digest.get('conflicts') or []}
            except Exception:
                pass
        return {'summary': '오늘 브리핑 준비 중', 'items': []}

    def _hydrate_app(self, app: dict) -> dict:
        copy_app = deepcopy(app)
        for blk in copy_app.get('blocks') or []:
            if isinstance(blk, dict) and blk.get('type') == 'live_source_bind':
                blk['live_data'] = self._read_live_source(str(blk.get('source') or ''))
        return copy_app

    def list_apps(self) -> dict:
        with self._lock:
            rows = self._load_locked()
        hydrated = [self._hydrate_app(row) for row in rows]
        return {
            'apps': hydrated,
            'templates': starter_templates(),
            'count': len(hydrated),
            'max_apps': MAX_MINI_APPS,
            'max_pinned': MAX_PINNED,
        }

    def _pick_chat_client(self, preferred: str | None):
        if preferred == 'openclaw':
            order = ('openclaw', 'gemini', 'chatgpt')
        elif preferred == 'chatgpt':
            order = ('chatgpt', 'gemini', 'openclaw')
        else:
            order = ('gemini', 'chatgpt', 'openclaw')
        for name in order:
            sub = {'gemini': self.gemini, 'chatgpt': self.chat, 'openclaw': self.openclaw}.get(name)
            if sub is None:
                continue
            try:
                client = sub._client()
                if client.status().get('connected'):
                    return client
            except Exception:
                continue
        return None

    def _synthesize_spec(self, prompt: str, preferred: str | None) -> dict:
        client = self._pick_chat_client(preferred)
        if client is not None:
            try:
                raw_text = client.answer_with_instructions(_MINIAPP_LLM_INSTRUCTIONS, prompt)
                stripped = str(raw_text or '').strip()
                if stripped.startswith('```'):
                    lines = stripped.splitlines()
                    if lines and lines[0].startswith('```'):
                        lines = lines[1:]
                    if lines and lines[-1].strip() == '```':
                        lines = lines[:-1]
                    stripped = '\n'.join(lines).strip()
                start, end = stripped.find('{'), stripped.rfind('}')
                if 0 <= start < end:
                    candidate = json.loads(stripped[start : end + 1])
                    return validate_mini_app_spec(candidate)
            except Exception:
                pass
        return validate_mini_app_spec(_compose_offline_from_prompt(prompt))

    def generate(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict):
            raise LedgerError(400, '미니앱 생성 요청 형식을 확인해 주세요.')
        allowed = {'prompt', 'template_id', 'provider', 'pinned'}
        if set(body) - allowed:
            raise LedgerError(400, '미니앱 생성 항목을 확인해 주세요.')

        tpl_id = body.get('template_id')
        if tpl_id is not None:
            match = next((t for t in _STARTER_TEMPLATES if t['template_id'] == tpl_id), None)
            if match is None:
                raise LedgerError(404, '기본 미니앱 템플릿을 찾을 수 없어요.')
            spec = validate_mini_app_spec(match)
        else:
            prompt = _clean_text(body.get('prompt'), max_len=200, field='미니앱 요청')
            spec = self._synthesize_spec(prompt, body.get('provider') if isinstance(body.get('provider'), str) else None)

        want_pinned = body.get('pinned') is True
        now_iso = datetime.now(KST).isoformat()
        with self._lock:
            rows = self._load_locked()
            if len(rows) >= MAX_MINI_APPS:
                raise LedgerError(409, f'미니앱 보관함이 가득 찼어요(최대 {MAX_MINI_APPS}개). 사용하지 않는 미니앱을 삭제해 주세요.')
            if want_pinned and sum(1 for r in rows if r.get('pinned')) >= MAX_PINNED:
                raise LedgerError(409, f'홈 화면에는 최대 {MAX_PINNED}개까지만 고정할 수 있어요.')
            entry = {
                'id': f'app_{uuid.uuid4().hex[:12]}',
                'title': spec['title'],
                'description': spec['description'],
                'category': spec['category'],
                'pinned': want_pinned,
                'blocks': spec['blocks'],
                'state': {},
                'created_at': now_iso,
                'updated_at': now_iso,
            }
            rows.insert(0, entry)
            self._save_locked(rows)
        return self._hydrate_app(entry)

    def update_state(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict) or 'id' not in body:
            raise LedgerError(400, '미니앱 ID와 상태 값을 확인해 주세요.')
        if set(body) - {'id', 'state', 'pinned'}:
            raise LedgerError(400, '허용된 상태 변경 항목만 보낼 수 있어요.')
        app_id = str(body.get('id') or '').strip()
        with self._lock:
            rows = self._load_locked()
            idx = next((i for i, r in enumerate(rows) if r.get('id') == app_id), None)
            if idx is None:
                raise LedgerError(404, '해당 미니앱을 찾을 수 없어요.')
            target = deepcopy(rows[idx])
            if 'pinned' in body:
                new_pin = body.get('pinned') is True
                if new_pin and not target.get('pinned'):
                    other_pins = sum(1 for i, r in enumerate(rows) if i != idx and r.get('pinned'))
                    if other_pins >= MAX_PINNED:
                        raise LedgerError(409, f'홈 화면에는 최대 {MAX_PINNED}개까지만 고정할 수 있어요.')
                target['pinned'] = new_pin
            if 'state' in body:
                target['state'] = _sanitize_state(body['state'])
            target['updated_at'] = datetime.now(KST).isoformat()
            rows[idx] = target
            self._save_locked(rows)
        return self._hydrate_app(target)

    def delete(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict) or set(body) != {'id'}:
            raise LedgerError(400, '삭제할 미니앱 ID를 확인해 주세요.')
        app_id = str(body.get('id') or '').strip()
        with self._lock:
            rows = self._load_locked()
            filtered = [r for r in rows if r.get('id') != app_id]
            if len(filtered) == len(rows):
                raise LedgerError(404, '해당 미니앱을 찾을 수 없어요.')
            self._save_locked(filtered)
        return {'deleted': True, 'id': app_id, 'count': len(filtered)}

    def export_template(self, body: dict, device: str = 'owner') -> dict:
        """Export a privacy-zero shareable template, stripping all personal state, logs, id, and live_data."""
        if not isinstance(body, dict) or set(body) != {'id'}:
            raise LedgerError(400, '내보낼 미니앱 ID를 확인해 주세요.')
        app_id = str(body.get('id') or '').strip()
        with self._lock:
            rows = self._load_locked()
            target = next((r for r in rows if r.get('id') == app_id), None)
        if target is None:
            raise LedgerError(404, '해당 미니앱을 찾을 수 없어요.')
        spec = validate_mini_app_spec(target)
        # Explicitly sanitize split_calc numbers back to starter defaults if customized? Keep declarative structure without personal logs/state/ids.
        clean_blocks = []
        for blk in spec['blocks']:
            clean_b = deepcopy(blk)
            clean_b.pop('live_data', None)
            if clean_b.get('type') == 'split_calc':
                clean_b['total_krw'] = 0
                clean_b['labels'] = []
            clean_blocks.append(clean_b)
        template = {
            'format': MINIAPP_FORMAT,
            'title': spec['title'],
            'description': spec['description'],
            'category': spec['category'],
            'blocks': clean_blocks,
        }
        if contains_sensitive_text(json.dumps(template, ensure_ascii=False)):
            raise LedgerError(400, '민감 정보가 포함되어 내보낼 수 없어요.')
        return {'format': MINIAPP_FORMAT, 'template': template}

    def import_template(self, body: dict, device: str = 'owner') -> dict:
        if not isinstance(body, dict) or 'template' not in body or set(body) - {'template', 'pinned'}:
            raise LedgerError(400, '가져올 미니앱 템플릿 형식을 확인해 주세요.')
        tpl = body.get('template')
        if not isinstance(tpl, dict) or tpl.get('format') not in _ACCEPTED_FORMATS:
            raise LedgerError(400, '지원하는 .pobiapp 템플릿 형식이 아니에요.')
        spec = validate_mini_app_spec(tpl)
        want_pinned = body.get('pinned') is True
        now_iso = datetime.now(KST).isoformat()
        with self._lock:
            rows = self._load_locked()
            if len(rows) >= MAX_MINI_APPS:
                raise LedgerError(409, f'미니앱 보관함이 가득 찼어요(최대 {MAX_MINI_APPS}개).')
            if want_pinned and sum(1 for r in rows if r.get('pinned')) >= MAX_PINNED:
                raise LedgerError(409, f'홈 화면에는 최대 {MAX_PINNED}개까지만 고정할 수 있어요.')
            entry = {
                'id': f'app_{uuid.uuid4().hex[:12]}',
                'title': spec['title'],
                'description': spec['description'],
                'category': spec['category'],
                'pinned': want_pinned,
                'blocks': spec['blocks'],
                'state': {},
                'created_at': now_iso,
                'updated_at': now_iso,
            }
            rows.insert(0, entry)
            self._save_locked(rows)
        return self._hydrate_app(entry)

    def run(self, operation: str, body: dict, device: str = 'owner') -> dict:
        if operation == 'list':
            return self.list_apps()
        if operation == 'generate':
            return self.generate(body, device)
        if operation == 'state':
            return self.update_state(body, device)
        if operation == 'delete':
            return self.delete(body, device)
        if operation == 'export-template':
            return self.export_template(body, device)
        if operation == 'import-template':
            return self.import_template(body, device)
        raise LedgerError(404, '미니앱 요청을 찾을 수 없어요.')
