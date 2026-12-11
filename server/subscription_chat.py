"""Single-owner subscription connections for both of the Mac's listeners."""
from contextlib import contextmanager
import threading

from agent_chat import build_agent_instructions, parse_agent_response
from free_chat import validate_free_request
from harness_constitution import infer_korean_implicit_context
from ledger import LedgerError


@contextmanager
def plan_errors(provider="chatgpt"):
    if provider in ("gemini", "openclaw"):
        yield
        return
    try:
        from chatgpt_plan import PlanError
    except ImportError:
        raise LedgerError(503, '맥에 포비 서버의 구독 연결 패키지를 설치해 주세요.') from None
    try:
        yield
    except PlanError as error:
        # The device remains paired when its model-provider grant expires.
        raise LedgerError(409 if error.status == 401 else error.status, str(error)) from None


class SubscriptionChat:
    def __init__(
        self,
        root,
        provider='chatgpt',
        *,
        model: str | None = None,
        lock_timeout: float = 0.0,
        max_waiters: int = 8,
    ):
        self.name = {'chatgpt': 'ChatGPT', 'gemini': 'Gemini', 'openclaw': 'OpenClaw'}[provider]
        self.provider = provider
        self.root = root
        self.model = model
        self.lock_timeout = max(0.0, float(lock_timeout))
        self.max_waiters = max(0, int(max_waiters))
        self._operation = threading.Lock()
        self._state = threading.Lock()
        self._waiters = 0
        self._connecting = False
        self._connection_error = None

    @contextmanager
    def _acquire_call(self, timeout: float | None = None):
        eff = self.lock_timeout if timeout is None else max(0.0, float(timeout))
        if eff <= 0:
            if not self._operation.acquire(blocking=False):
                raise LedgerError(429, '진행 중인 답변이나 연결을 마친 뒤 다시 물어봐 주세요.')
            try:
                yield
            finally:
                self._operation.release()
            return
        with self._state:
            if self._connecting or (self._operation.locked() and self._waiters >= self.max_waiters):
                raise LedgerError(429, '진행 중인 답변이나 연결을 마친 뒤 다시 물어봐 주세요.')
            self._waiters += 1
        try:
            acquired = self._operation.acquire(timeout=eff)
        finally:
            with self._state:
                self._waiters = max(0, self._waiters - 1)
        if not acquired:
            raise LedgerError(429, '진행 중인 답변이나 연결을 마친 뒤 다시 물어봐 주세요.')
        try:
            yield
        finally:
            self._operation.release()

    def _client(self):
        if self.provider == 'gemini':
            from gemini_plan import DEFAULT_MODEL, GeminiPlan
            return GeminiPlan(
                self.root,
                preferred_model=self.model or DEFAULT_MODEL,
                lock_timeout=self.lock_timeout,
            )
        if self.provider == 'openclaw':
            from openclaw_plan import OpenClawPlan
            return OpenClawPlan(self.root)
        from chatgpt_plan import PlanClient
        return PlanClient(self.root)

    def status(self):
        with self._state:
            if self._connecting:
                return {'connected': False, 'pending': True}
            error = self._connection_error
        state = self._client().status()
        connected = state['connected']
        if error and not connected:
            raise LedgerError(409, error)
        if self.provider == 'gemini':
            result = {'connected': connected, 'pending': False}
            if connected and state.get('plan') in ('Google AI Pro', 'Google AI Ultra'):
                result['plan'] = state['plan']
            return result
        if self.provider == 'openclaw':
            return {
                'connected': connected,
                'pending': False,
                'installed': bool(state.get('installed')),
                'agent': state.get('agent', 'main'),
            }
        return {'connected': connected, 'pending': False,
                'welcomePending': connected and not (self.root / 'chatgpt-welcome-seen').exists()}

    def acknowledge_welcome(self):
        if not self._client().status()['connected']:
            raise LedgerError(409, '먼저 포비에 ChatGPT 구독을 연결해 주세요.')
        try:
            (self.root / 'chatgpt-welcome-seen').touch(mode=0o600)
        except OSError:
            raise LedgerError(503, '맥에 첫 연결 안내를 확인한 상태를 저장하지 못했어요.') from None
        return {'acknowledged': True}

    def connect(self):
        with self._state:
            if self._connecting:
                return {'connected': False, 'pending': True}
            if not self._operation.acquire(blocking=False):
                raise LedgerError(409, '현재 답변을 받은 뒤 계정을 연결해 주세요.')
            try:
                client = self._client()
                self._connection_error = None
                if client.status()['connected']:
                    self._operation.release()
                    return {'connected': True, 'pending': False}
                self._connecting = True
                threading.Thread(target=self._authorize, args=(client,), daemon=True).start()
            except Exception:
                self._connecting = False
                self._operation.release()
                raise
        return {'connected': False, 'pending': True}

    def _authorize(self, client):
        error = None
        try:
            with plan_errors(self.provider):
                if not client.connect()['connected']:
                    error = f'맥에서 {self.name} 계정 연결을 마친 뒤 다시 확인해 주세요.'
        except LedgerError as exc:
            error = str(exc)
        except Exception:
            error = f'{self.name} 연결을 마치지 못했어요. 맥의 브라우저와 로그인 상태를 확인해 주세요.'
        finally:
            with self._state:
                self._connection_error = error
                self._connecting = False
                self._operation.release()

    def disconnect(self):
        if not self._operation.acquire(blocking=False):
            raise LedgerError(409, '진행 중인 연결이나 답변을 마친 뒤 해제해 주세요.')
        try:
            result = self._client().disconnect()
            with self._state:
                self._connection_error = None
            if self.provider == 'openclaw':
                return {'connected': False}
            if self.provider == 'gemini':
                return {'connected': False}
            return {'connected': False, 'revocationConfirmed': result.get('revocationConfirmed') is True}
        finally:
            self._operation.release()

    def answer(self, data):
        from chat_sources import public_request
        with self._acquire_call():
            client = self._client()
            if not client.status()['connected']:
                raise LedgerError(409, f'먼저 포비에 {self.name} 구독을 연결해 주세요.')
            if self.provider == 'gemini' and data == {'topic': 'connection', 'intent': 'explain'}:
                question = '포비 채팅에 연결된 Gemini로서 한국어로 반갑게 한 문장으로 인사해 주세요.'
                facts = '개인 자료를 포함하지 않는 포비의 연결 확인 요청입니다.'
            else:
                question, facts = public_request(data)
            return client.answer(question, facts)

    def answer_free(self, data):
        """Validate an opt-in general prompt before locking or calling the connected subscription."""
        prompt, history = validate_free_request(data)
        with self._acquire_call():
            client = self._client()
            if not client.status()['connected']:
                raise LedgerError(409, f'먼저 포비에 {self.name} 구독을 연결해 주세요.')
            return client.answer_free(prompt, history)

    def answer_agent(self, data, *, readiness_items=None, memory=None, custom_sites=None):
        """Validate a prompt, inject Mac tool readiness + owner prefs/memory, and return a sanitized answer + optional action."""
        prompt, history = validate_free_request(data)
        with self._acquire_call():
            client = self._client()
            if not client.status()['connected']:
                raise LedgerError(409, f'먼저 포비에 {self.name} 구독을 연결해 주세요.')
            prefs = memory.get_prefs() if memory is not None else None
            next_bus = memory.next_favorite_bus() if memory is not None else None
            recent_facts = memory.recent_facts(limit=5) if memory is not None else None
            extra_sites = custom_sites.get_map() if custom_sites is not None else None
            implicit = infer_korean_implicit_context(prompt, prefs=prefs, recent_facts=recent_facts)
            instructions = build_agent_instructions(
                readiness_items,
                prefs=prefs,
                next_bus=next_bus,
                recent_facts=recent_facts,
                extra_sites=extra_sites,
                implicit_context=implicit,
            )
            raw = client.answer_with_instructions(instructions, prompt, history)
            parsed = parse_agent_response(raw, extra_sites=extra_sites, prompt=prompt, history=history)
            if memory is not None:
                memory.flush_turn(prompt, parsed['answer'], parsed.get('action'))
            return parsed

    def generate_structured(self, instructions: str, prompt: str, *, lock_timeout: float | None = None) -> str:
        """Run an instruction-guided generation while holding the single-owner provider lock."""
        eff_timeout = max(60.0, self.lock_timeout) if lock_timeout is None else lock_timeout
        with self._acquire_call(timeout=eff_timeout), plan_errors(self.provider):
            client = self._client()
            if not client.status().get('connected'):
                raise LedgerError(409, f'먼저 포비에 {self.name} 구독을 연결해 주세요.')
            return client.answer_with_instructions(instructions, prompt)
