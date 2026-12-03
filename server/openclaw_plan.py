"""Optional local OpenClaw Gateway AI backend (gracefully disabled when absent)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request

from free_chat import FREE_INSTRUCTIONS
from ledger import LedgerError

DEFAULT_AGENT_ID = 'main'
DEFAULT_SESSION_KEY = 'agent:main:pobi-mobile'
_PROXY_KEYS = ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'all_proxy', 'ALL_PROXY')


def resolve_openclaw_binary(env: dict[str, str] | os._Environ[str] | None = None) -> Path | None:
    """Locate the OpenClaw CLI binary without failing on open-source hosts without OpenClaw."""
    active_env = os.environ if env is None else env
    override = str(active_env.get('POBI_OPENCLAW_BIN', '')).strip()
    if override:
        candidate = Path(override).expanduser()
        return candidate if candidate.is_file() else None

    found = shutil.which('openclaw')
    if found:
        return Path(found)

    for candidate in (
        Path.home() / '.npm-global' / 'bin' / 'openclaw',
        Path('/opt/homebrew/bin/openclaw'),
        Path('/usr/local/bin/openclaw'),
    ):
        if candidate.is_file():
            return candidate
    return None


def _probe_gateway(port: str) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{port}/', timeout=0.6) as resp:
            return resp.status == 200
    except Exception:
        return False


def _clean_subprocess_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _PROXY_KEYS}
    extra_bins = [str(Path.home() / '.npm-global' / 'bin'), '/opt/homebrew/bin', '/usr/local/bin']
    current_path = env.get('PATH', '')
    parts = [p for p in current_path.split(os.pathsep) if p]
    merged = extra_bins + [p for p in parts if p not in extra_bins]
    env['PATH'] = os.pathsep.join(merged)
    env.setdefault('LANG', 'en_US.UTF-8')
    return env


def _extract_reply_text(raw_stdout: str) -> str:
    text = (raw_stdout or '').strip()
    if not text:
        raise LedgerError(502, 'OpenClaw 응답을 확인하지 못했어요.')
    try:
        obj = json.loads(text)
    except ValueError:
        return text

    if not isinstance(obj, dict):
        raise LedgerError(502, 'OpenClaw 응답 형식을 확인하지 못했어요.')

    containers = [obj]
    if isinstance(obj.get('result'), dict):
        containers.insert(0, obj['result'])
    for container in containers:
        payloads = container.get('payloads')
        if isinstance(payloads, list):
            parts = [
                str(p.get('text')).strip()
                for p in payloads
                if isinstance(p, dict) and isinstance(p.get('text'), str) and p.get('text').strip()
            ]
            if parts:
                return '\n'.join(parts)
        for key in ('text', 'reply', 'answer', 'message'):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    raise LedgerError(502, 'OpenClaw에서 완성된 답변을 받지 못했어요.')


class OpenClawPlan:
    """Routes Pobi prompts through the owner's running OpenClaw Gateway session when opted in."""

    def __init__(self, root: Path, *, gateway_probe=None):
        self.root = Path(root)
        self._marker = self.root / 'openclaw-disconnected'
        self._probe = _probe_gateway if gateway_probe is None else gateway_probe

    def _port(self) -> str:
        port = str(os.getenv('POBI_OPENCLAW_PORT') or '18789').strip()
        return port if port.isdecimal() and 1 <= int(port) <= 65535 else '18789'

    def status(self) -> dict:
        binary = resolve_openclaw_binary()
        if binary is None:
            return {'connected': False, 'installed': False, 'agent': DEFAULT_AGENT_ID}
        port = self._port()
        gateway_up = bool(self._probe(port))
        if self._marker.is_file() or not gateway_up:
            return {
                'connected': False,
                'installed': True,
                'gateway': gateway_up,
                'agent': DEFAULT_AGENT_ID,
            }
        return {
            'connected': True,
            'installed': True,
            'gateway': True,
            'agent': str(os.getenv('POBI_OPENCLAW_AGENT') or DEFAULT_AGENT_ID),
        }

    def connect(self) -> dict:
        binary = resolve_openclaw_binary()
        if binary is None:
            raise LedgerError(409, '이 맥에는 OpenClaw CLI가 설치되어 있지 않아요. Gemini 또는 ChatGPT를 이용해 주세요.')
        port = self._port()
        if not self._probe(port):
            raise LedgerError(409, f'맥의 OpenClaw 게이트웨이({port})가 실행 중인지 먼저 확인해 주세요.')
        self._marker.unlink(missing_ok=True)
        return self.status()

    def disconnect(self) -> dict:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self._marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write('disconnected\n')
        os.chmod(self._marker, 0o600)
        return {'connected': False}

    def _ask(self, message: str) -> str:
        binary = resolve_openclaw_binary()
        if binary is None or self._marker.is_file() or not self._probe(self._port()):
            raise LedgerError(409, '먼저 포비에 OpenClaw 연결을 확인해 주세요.')
        session_key = str(os.getenv('POBI_OPENCLAW_SESSION_KEY') or DEFAULT_SESSION_KEY).strip() or DEFAULT_SESSION_KEY
        argv = [
            str(binary),
            'agent',
            '--session-key',
            session_key,
            '--message',
            message,
            '--json',
            '--timeout',
            '110',
        ]
        try:
            proc = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=120,
                env=_clean_subprocess_env(),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise LedgerError(504, 'OpenClaw 응답 시간이 초과됐어요. 잠시 후 다시 시도해 주세요.') from None
        except OSError:
            raise LedgerError(503, 'OpenClaw 에이전트를 실행하지 못했어요.') from None

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or '').lower()
            if 'rate limit' in err or '429' in err or 'quota' in err:
                raise LedgerError(429, 'OpenClaw 모델 사용 한도에 도달했어요. 잠시 뒤 다시 시도해 주세요.')
            raise LedgerError(502, 'OpenClaw 게이트웨이에서 답변을 받지 못했어요.')
        return _extract_reply_text(proc.stdout)

    def answer(self, question: str, facts: str) -> str:
        prompt = f'{question}\n\n[참고 사실]\n{facts}' if facts else question
        return self._ask(prompt)

    def answer_free(self, prompt: str, history=None) -> str:
        lines = [FREE_INSTRUCTIONS]
        if history:
            lines.append('[최근 대화]')
            for turn in history[-6:]:
                lines.append(f"{turn['role']}: {turn['text']}")
        lines.append(f'[사용자 요청]\n{prompt}')
        return self._ask('\n\n'.join(lines))

    def answer_with_instructions(self, instructions: str, prompt: str, history=None) -> str:
        lines = [instructions]
        if history:
            lines.append('[최근 대화]')
            for turn in history[-6:]:
                lines.append(f"{turn['role']}: {turn['text']}")
        lines.append(f'[사용자 요청]\n{prompt}')
        return self._ask('\n\n'.join(lines))
