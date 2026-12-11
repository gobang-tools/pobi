"""Bounded general-chat validation and fail-closed PII/finance guards."""
import re

from ledger import LedgerError

MAX_PROMPT_CHARS = 2000
MAX_HISTORY_TURNS = 6
MAX_TURN_CHARS = 1000

FREE_INSTRUCTIONS = (
    '당신은 소유자의 개인 비서 "포비(Pobi)"입니다. 한국어로 따뜻하고 명확하며 간결하게 답하세요. '
    '제공된 대화 문맥만 참고하고, 조건이 부족하면 한두 문장으로 되물어 정리하세요. '
    '사용자가 요청한 외부 결제, 예약, 제출, 전화, 휴대폰 조작 또는 캐치테이블·코레일+ 등 타 앱 안의 버튼 터치를 실제로 수행했다고 말하지 마세요. '
    'iOS 보안 정책상 다른 앱 내부 화면을 대신 조작할 수 없음을 솔직히 알리고, 포비의 전용 도구'
    '(헤이유미 실시간 식당 빈자리·예약, 캐치테이블·코레일+ 조건 복사 후 앱 열기, 장보기·재구매·열차·행사·공모전·카드·보험)를 안내하세요.'
)

_BLOCK_REASON = '금융·개인정보 또는 인증 정보가 포함된 내용은 일반 AI 대화로 보낼 수 없어요.'

_SENSITIVE_PATTERNS = (
    re.compile(
        r'비밀번호|패스워드|(?:내|계정|로그인|카드|통장)\s*비번|비번(?:은|이|을|번호|\s*[:=])|주민번호|주민등록|인증번호|보안카드|카드번호|계좌번호|통장번호|'
        r'여권번호|연락처|카드\s*혜택|보유\s*카드|내\s*카드|내\s*보험|보험료|계좌\s*잔액|'
        r'(?<![A-Za-z0-9])(?:cvv|cvc|otp)(?![A-Za-z0-9])',
        re.IGNORECASE,
    ),
    re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
    re.compile(r'(?<!\d)01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    re.compile(r'(?<!\d)0(?:2|[3-6]\d)[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)'),
    re.compile(r'(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)'),
    re.compile(r'(?<!\d)(?:\d[- ]?){13,}(?!\d)'),
    re.compile(
        r'(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gh[po]_[A-Za-z0-9]{20,}|'
        r'xox[baprs]-[A-Za-z0-9-]{10,}|BEGIN [A-Z ]*PRIVATE KEY)'
    ),
)


def contains_sensitive_text(text: str) -> str | None:
    """Return a generic Korean reason when text matches PII, finance, or secret patterns."""
    if not isinstance(text, str):
        return _BLOCK_REASON
    for pattern in _SENSITIVE_PATTERNS:
        if pattern.search(text):
            return _BLOCK_REASON
    return None


def _clean_text(value, *, limit: int, field_label: str) -> str:
    if not isinstance(value, str):
        raise LedgerError(400, f'{field_label} 형식을 확인해 주세요.')
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit:
        raise LedgerError(400, f'{field_label} 길이를 확인해 주세요.')
    if any(ord(ch) < 32 and ch not in '\n\t\r' for ch in cleaned):
        raise LedgerError(400, f'{field_label}에 사용할 수 없는 문자가 있어요.')
    blocked = contains_sensitive_text(cleaned)
    if blocked:
        raise LedgerError(400, blocked)
    return cleaned


def validate_free_request(data: dict) -> tuple[str, list[dict[str, str]]]:
    """Validate an opt-in general AI chat payload before acquiring locks or calling models."""
    if not isinstance(data, dict) or not set(data) <= {'prompt', 'history', 'confirm_external'}:
        raise LedgerError(400, '일반 대화 요청 형식을 확인해 주세요.')
    if data.get('confirm_external') is not True:
        raise LedgerError(400, '일반 AI 대화 전달 동의가 필요해요.')
    prompt = _clean_text(data.get('prompt'), limit=MAX_PROMPT_CHARS, field_label='질문')
    raw_history = data.get('history', [])
    if not isinstance(raw_history, list) or len(raw_history) > MAX_HISTORY_TURNS:
        raise LedgerError(400, '대화 문맥은 최근 6개까지만 보낼 수 있어요.')
    history: list[dict[str, str]] = []
    for item in raw_history:
        if not isinstance(item, dict) or set(item) != {'role', 'text'}:
            raise LedgerError(400, '대화 문맥 형식을 확인해 주세요.')
        role = item.get('role')
        if role not in ('user', 'assistant'):
            raise LedgerError(400, '대화 문맥 역할을 확인해 주세요.')
        text = _clean_text(item.get('text'), limit=MAX_TURN_CHARS, field_label='대화 문맥')
        history.append({'role': role, 'text': text})
    return prompt, history
