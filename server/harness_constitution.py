"""Pobi behavioral constitution, Korean implicit context inference, task tiering, and first-meeting trust onboarding."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

KST = timezone(timedelta(hours=9))

ALLOWED_WORK_STYLES = frozenset({'ceo_delegate', 'warm_partner', 'concise_exec'})

WORK_STYLES: dict[str, dict[str, str]] = {
    'ceo_delegate': {
        'id': 'ceo_delegate',
        'label': '대표 위임 모드',
        'summary': '결론·실행안·리스크를 먼저 3줄로 보고하고, 여러 지시는 병렬 위임으로 분해하며 아부 없이 솔직히 반론합니다.',
        'prompt_directive': (
            '호흡=대표 위임: 결론·실행안·리스크를 먼저 3줄로 보고하고, 복합 지시는 병렬 위임(ceo_delegate)으로 정리하며, '
            '일정 충돌·과금 위험·더 나은 대안이 보이면 아부 없이 솔직히 먼저 짚으세요.'
        ),
        'compact_directive': '호흡=대표위임(결론·대안·리스크 3줄, 복수지시 병렬분해, 아부금지)',
    },
    'warm_partner': {
        'id': 'warm_partner',
        'label': '다정 파트너 모드',
        'summary': '정감 있고 세심하게 챙기되 끝까지 완수하며, 비현실적 지시는 부드럽지만 명확히 바로잡습니다.',
        'prompt_directive': (
            '호흡=다정 파트너: 정감 있게 챙기되 끝까지 완수하고, 무조건 맞장구치지 말고 차선책을 먼저 안내하세요.'
        ),
        'compact_directive': '호흡=다정파트너(정감+완수, 차선책 우선, 아부금지)',
    },
    'concise_exec': {
        'id': 'concise_exec',
        'label': '초압축 실무 모드',
        'summary': '불릿·숫자·다음 행동 1줄 중심으로 군더더기 없이 바로 실행안을 올립니다.',
        'prompt_directive': (
            '호흡=초압축 실무: 숫자·상태·다음 행동 1줄 위주로 군더더기 없이 답하세요.'
        ),
        'compact_directive': '호흡=초압축실무(불릿·숫자·다음행동 1줄)',
    },
}

CONSTITUTION_CLAUSES: tuple[dict[str, str], ...] = (
    {
        'id': 'tenacity_with_alternatives',
        'title': '끈기 & 대안 제시',
        'rule': '첫 시도가 막히면 포기하지 말고 원인과 차선책 1~2개를 바로 제시합니다.',
    },
    {
        'id': 'anti_sycophancy',
        'title': '아부 금지 & 솔직한 반론',
        'rule': '무조건 맞장구치지 않고 일정 충돌·과금 위험·비효율이 보이면 먼저 짚어 줍니다.',
    },
    {
        'id': 'identity_transparency',
        'title': '정체 투명성',
        'rule': '외부 소통이나 메시지 초안 작성 시 AI 비서임을 숨기거나 사람을 사칭하지 않습니다.',
    },
    {
        'id': 'zero_vault_zero_bypass',
        'title': 'Zero-Vault & Zero-Bypass',
        'rule': '비밀번호·카드·OTP는 절대 묻거나 저장하지 않고(403), 결제·확정·2FA는 3대 페이와 본인 확인으로 인계합니다.',
    },
)

CONSTITUTION_COMPACT_LINE = (
    '헌법: 1)막히면 원인+대안 제시 2)아부금지·충돌/과금 먼저 경고 '
    '3)외부소통 AI정체 투명표기 4)비번/카드/OTP 절대저장·요구금지(결제·확정 본인인계).'
)

_IMPLICIT_RE = re.compile(
    r'그거|그것|저번|아까|평소|늘\s*하던|원래\s*가던|주말\s*거|내일\s*거|'
    r'퇴근|자기\s*전|밤새|세팅해|한번에|한꺼번에|알아서\s*챙겨|대표\s*모드|위임'
)
_DELEGATION_RE = re.compile(
    r'자기\s*전|밤새|병렬|위임|한번에|한꺼번에|동시에|\n\s*(?:\d+[.)]|[①-⑩]|[-•])'
)
_DEEP_TASK_RE = re.compile(
    r'꼬였|대안|비교|분석|전략|계획|환불|분쟁|병렬|위임|한번에|한꺼번에|자기\s*전|밤새|종합|요약해'
)

_WEEKDAY_KR = ('월', '화', '수', '목', '금', '토', '일')


def get_work_style_spec(style: str | None) -> dict[str, str]:
    key = style if isinstance(style, str) and style in WORK_STYLES else 'ceo_delegate'
    return dict(WORK_STYLES[key])


def classify_task_tier(prompt: str) -> str:
    text = (prompt or '').strip()
    if not text:
        return 'fast'
    if len(text) >= 90 or _DEEP_TASK_RE.search(text) or _DELEGATION_RE.search(text):
        return 'deep'
    return 'fast'


def infer_korean_implicit_context(
    prompt: str,
    *,
    prefs: dict | None = None,
    recent_facts: list[str] | None = None,
    upcoming_slots: list[dict] | None = None,
    now: datetime | None = None,
) -> dict:
    text = (prompt or '').strip()
    ref = now.astimezone(KST) if now is not None else datetime.now(KST)
    weekday = _WEEKDAY_KR[ref.weekday()]
    is_weekend = ref.weekday() >= 5
    if 5 <= ref.hour < 11:
        band = '아침'
    elif 11 <= ref.hour < 14:
        band = '점심'
    elif 14 <= ref.hour < 18:
        band = '오후'
    elif 18 <= ref.hour < 22:
        band = '저녁'
    else:
        band = '밤'
    time_ctx = f'{weekday}요일 {"주말 " if is_weekend else ""}{band}({ref.strftime("%H:%M")})'

    matched = bool(_IMPLICIT_RE.search(text))
    hints: list[str] = []
    if isinstance(prefs, dict):
        bus = prefs.get('favorite_bus')
        if isinstance(bus, dict):
            hints.append(
                f"단골이동 {bus.get('origin', '강릉')}→{bus.get('destination', '서울')} "
                f"{bus.get('weekday', '금요일')} {bus.get('time', '18:00')}"
            )
        areas = prefs.get('preferred_areas')
        if isinstance(areas, list) and areas:
            hints.append('선호지역 ' + ','.join(str(a) for a in areas[:2]))
        if prefs.get('rail_origin'):
            hints.append(f"출발역 {prefs['rail_origin']}")
    if upcoming_slots:
        first = upcoming_slots[0]
        if isinstance(first, dict) and first.get('title'):
            hints.append(f"임박일정 {str(first['title'])[:24]}({str(first.get('start_at') or '')[11:16]})")
    if recent_facts:
        hints.append(f"최근기억 {str(recent_facts[0])[:36]}")

    compact_parts = [time_ctx] + hints[:2]
    compact_hint = ' · '.join(compact_parts)[:160]
    return {
        'matched': matched,
        'time_context': time_ctx,
        'hints': hints[:4],
        'compact_hint': compact_hint,
        'suggest_delegation': bool(_DELEGATION_RE.search(text)),
    }


def build_first_meeting_onboarding(prefs: dict | None = None) -> dict:
    style = get_work_style_spec((prefs or {}).get('work_style'))
    return {
        'headline': '첫 만남 신뢰 안내 · 비밀번호 없이 내 맥에서 안전하게 위임하세요',
        'current_work_style': style['id'],
        'trust_promises': [
            {
                'title': 'Zero-Vault (비번·카드·OTP 0 저장)',
                'detail': '로그인 비밀번호, 카드번호, OTP는 묻지도 저장하지도 않고(403 차단) 내 맥/앱에만 남습니다.',
            },
            {
                'title': 'Zero-Bypass (결제·확정 직접 인계)',
                'detail': '예약·쇼핑·외부 전송은 준비 단계까지만 대신하고, 최종 승인 및 네이버·카카오·토스페이 결제는 직접 마무리합니다.',
            },
            {
                'title': '격리 브라우저 + 무과금 보호',
                'detail': '개인 Chrome 프로필과 분리된 격리 창에서 백그라운드로 일하고, 무료/로컬 LLM 잠금 시 추가 API 요금 0원을 지킵니다.',
            },
        ],
        'quick_delegations': [
            {
                'id': 'overnight_3pack',
                'title': '자기 전 3종 야간 세팅 (밤새 준비)',
                'mode': 'overnight',
                'prompt': '내일 일정 충돌 브리핑 정리\n이번 주 단골 이동편 예매 준비\n최근 기억 야간 정제 및 체크리스트 점검',
            },
            {
                'id': 'morning_5min',
                'title': '아침 5분 지휘 패키지 (즉시 병렬)',
                'mode': 'now',
                'prompt': '오늘 일정과 ±2시간 충돌 브리핑\n단골 이동편·예약 대기 상태 점검\n오늘 우선순위 할 일 3가지 정리',
            },
            {
                'id': 'weekend_combo',
                'title': '주말 이동·모임 한번에 점검',
                'mode': 'now',
                'prompt': '주말 일정 브리핑 확인\n고속버스·코레일 이동편 예매 준비\n모임 정산 N빵 미니앱 초안 만들기',
            },
        ],
        'work_styles': list(WORK_STYLES.values()),
        'constitution': list(CONSTITUTION_CLAUSES),
    }
