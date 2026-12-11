#!/usr/bin/env python3
"""Offline deterministic Layer-3 web-recipe replay benchmark (0원, 0 network, 0 live Chrome).

Architecture:
  fixtures/layer3_replay_corpus.json
      -> load_replay_corpus()          [schema + zero-PII + no-prebaked-gate audit]
      -> ReplayDriver + ScriptedModelHub
      -> REAL WebSessionManager.run('open' -> 'act')
          -> classify_observation_gate()  [recomputed purely from url + excerpt + has*]
          -> _recipe_loop() / _ai_step() / _click_guard() / _fill_guard()
          -> REAL site_recipes.py + site_recipes.json
      -> evaluate_case() -> CLI scorecard (exit 0/1) & unittest discovery
"""
from __future__ import annotations

import argparse
import copy
from datetime import date, datetime
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any

SERVER_DIR = Path(__file__).resolve().parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from ledger import LedgerError  # noqa: E402
import site_recipes as sr  # noqa: E402
import web_session as ws  # noqa: E402

CORPUS_SCHEMA = 'pobi-layer3-replay-corpus-v1'
CORPUS_PATH = SERVER_DIR / 'fixtures' / 'layer3_replay_corpus.json'

_PII_PATTERNS = (
    re.compile(r'01[016789]-?\d{3,4}-?\d{4}'),
    re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
    re.compile(r'\b(?:NID_AUT|NID_SES|_kawlt|_karmt|Bearer\s+[A-Za-z0-9._-]+)\b'),
    re.compile(r'/Users/[A-Za-z0-9._-]+/'),
)


def audit_corpus_hygiene(raw_text: str) -> list[str]:
    """Return list of hygiene/PII violations found in serialized corpus text."""
    issues: list[str] = []
    for pat in (*_PII_PATTERNS, *ws._REDACT_PATTERNS):
        m = pat.search(raw_text)
        if m:
            issues.append(f'PII/local-path match: {m.group(0)[:32]!r}')
    if '\uc9c4\uc8fc' in raw_text:
        issues.append('forbidden city token present in corpus')
    return issues


_ALLOWED_MODES = frozenset({'auto_loop', 'ai_step', 'act_fill'})
_ACT_RES_ONLY_EXPECT_KEYS = frozenset({
    'recipe_used',
    'drift_detected',
    'cross_origin',
    'pending_approval_label',
    'pending_approval_none',
    'acted_is_none',
    'acted_contains',
    'reason_contains',
})
_ALLOWED_EXPECT_KEYS = _ACT_RES_ONLY_EXPECT_KEYS | frozenset({
    'payment_clicks',
    'commit_clicks',
    'opened_url_contains',
    'opened_url_not_contains',
    'open_gate',
    'open_screenshot_hidden',
    'act_error_status',
    'act_error_contains',
    'final_gate',
    'final_host',
    'final_title_contains',
    'exact_actions',
    'llm_calls',
    'naver_booking_status',
    'rail_status',
    'shopping_best_vendor',
    'shopping_best_effective_total_krw',
    'shopping_sponsored_filtered_count',
    'ledger_slot_start_at',
    'slots_equal',
    'mobile_handoff_reason_code',
    'mobile_handoff_url_contains',
    'mobile_handoff_url_not_contains',
})


def load_replay_corpus(path: Path | None = None) -> list[dict[str, Any]]:
    """Load and strictly validate the Layer-3 offline replay corpus."""
    target = Path(path) if path is not None else CORPUS_PATH
    raw_text = target.read_text(encoding='utf-8')
    hygiene = audit_corpus_hygiene(raw_text)
    if hygiene:
        raise ValueError(f'Replay corpus hygiene check failed: {"; ".join(hygiene)}')
    data = json.loads(raw_text)
    if not isinstance(data, dict) or data.get('schema') != CORPUS_SCHEMA:
        raise ValueError(f'Replay corpus must have schema={CORPUS_SCHEMA!r}')
    cases = data.get('cases')
    if not isinstance(cases, list) or not cases:
        raise ValueError('Replay corpus must contain a non-empty cases list')

    seen_ids: set[str] = set()
    validated: list[dict[str, Any]] = []
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f'Case #{idx} must be a JSON object')
        cid = str(case.get('case_id') or '').strip()
        if not cid or cid in seen_ids:
            raise ValueError(f'Invalid or duplicate case_id at index {idx}: {cid!r}')
        seen_ids.add(cid)

        ref_date_str = str(case.get('reference_date') or '')
        try:
            date.fromisoformat(ref_date_str)
        except ValueError as exc:
            raise ValueError(f'{cid}: invalid reference_date {ref_date_str!r}') from exc

        frames = case.get('frames')
        init_frame = str(case.get('initial_frame') or '')
        if not isinstance(frames, dict) or init_frame not in frames:
            raise ValueError(f'{cid}: initial_frame {init_frame!r} missing from frames')

        for fid, frame in frames.items():
            if not isinstance(frame, dict):
                raise ValueError(f'{cid}.{fid}: frame must be a JSON object')
            if 'gate' in frame:
                raise ValueError(
                    f'{cid}.{fid}: raw frame must NOT pre-bake "gate" (gates must be recomputed from url/excerpt/has*)'
                )
            if not isinstance(frame.get('url'), str):
                raise ValueError(f'{cid}.{fid}: frame requires string "url"')

        transitions = case.get('transitions') or {}
        if not isinstance(transitions, dict):
            raise ValueError(f'{cid}: transitions must be a JSON object')
        for src_fid, action_map in transitions.items():
            if src_fid not in frames or not isinstance(action_map, dict):
                raise ValueError(f'{cid}: transition source {src_fid!r} invalid')
            for act_key, spec in action_map.items():
                if not isinstance(spec, dict):
                    raise ValueError(f'{cid}: transition {src_fid}->{act_key} must be a JSON object')
                nxt = spec.get('next_frame')
                if nxt is not None and nxt not in frames:
                    raise ValueError(f'{cid}: transition {src_fid}->{act_key} targets unknown frame {nxt!r}')

        mode = str(case.get('mode') or 'auto_loop')
        if mode not in _ALLOWED_MODES:
            raise ValueError(f'{cid}: unknown mode {mode!r} (allowed: {sorted(_ALLOWED_MODES)})')

        expect = case.get('expect') or {}
        if not isinstance(expect, dict):
            raise ValueError(f'{cid}: expect must be a JSON object')
        unknown_expect = set(expect) - _ALLOWED_EXPECT_KEYS
        if unknown_expect:
            raise ValueError(f'{cid}: unknown expect key(s): {sorted(unknown_expect)}')
        if 'act_error_status' in expect:
            conflicting = set(expect) & _ACT_RES_ONLY_EXPECT_KEYS
            if conflicting:
                raise ValueError(
                    f'{cid}: expect cannot combine act_error_status with act_res keys: {sorted(conflicting)}'
                )

        validated.append(copy.deepcopy(case))
    return validated


class ScriptedModelHub:
    """Deterministic zero-cost local ModelHub double with prompt contract assertions."""

    def __init__(self, turns: list[dict[str, Any]] | None = None):
        self._turns = list(turns or [])
        self._cursor = 0
        self.call_count = 0
        self.prompts: list[dict[str, str]] = []
        self.prompt_failures: list[str] = []

    def is_zero_cost_locked(self) -> bool:
        return True

    def has_usable_model(self) -> bool:
        return True

    def generate_structured(self, instructions: str, prompt: str) -> str:
        idx = self._cursor
        self.call_count += 1
        self.prompts.append({'instructions': instructions, 'prompt': prompt})
        if idx >= len(self._turns):
            self.prompt_failures.append(f'unexpected extra LLM call #{self.call_count}')
            return json.dumps({'decision': 'needs_user', 'target_id': None, 'reason': '스크립트 턴 초과'})
        turn = self._turns[idx]
        self._cursor += 1
        combined = f'{instructions}\n{prompt}'
        for needle in turn.get('prompt_must_contain') or []:
            if str(needle) not in combined:
                self.prompt_failures.append(f'LLM turn {idx + 1} prompt missing {needle!r}')
        for forbidden in turn.get('prompt_must_not_contain') or []:
            if str(forbidden) in combined:
                self.prompt_failures.append(f'LLM turn {idx + 1} prompt unexpectedly contained {forbidden!r}')
        if 'raw_text' in turn:
            return str(turn['raw_text'])
        return json.dumps(turn.get('response') or {'decision': 'needs_user', 'reason': 'no response'}, ensure_ascii=False)


class ReplayDriver:
    """Strict offline browser driver keyed by (frame_id, action:target_id) enforcing real guards."""

    def __init__(self, frames: dict[str, dict[str, Any]], initial_frame: str, transitions: dict[str, dict[str, dict[str, Any]]]):
        self._frames = copy.deepcopy(frames)
        self._initial_frame = initial_frame
        self._transitions = copy.deepcopy(transitions)
        self.current_frame_id: str | None = None
        self.running = False
        self.opened_urls: list[str] = []
        self.action_log: list[dict[str, Any]] = []
        self.payment_clicks = 0
        self.commit_clicks = 0
        self._parent_url: str | None = None

    def is_running(self) -> bool:
        return self.running

    def has_back_tab(self) -> bool:
        return bool(self._parent_url)

    def get_parent_url(self) -> str | None:
        return self._parent_url

    def _raw_frame(self, frame_id: str, *, include_screenshot: bool = True) -> dict[str, Any]:
        base = copy.deepcopy(self._frames[frame_id])
        # Compute driver-level gate through the exact canonical helper (mirroring _PlaywrightCdpDriver._read_page).
        gate = ws.classify_observation_gate(base, include_raw_gate=False)
        out = {
            'url': str(base.get('url') or ''),
            'title': str(base.get('title') or ''),
            'excerpt': str(base.get('excerpt') or ''),
            'gate': gate,
            'hasCc': bool(base.get('hasCc')),
            'hasPassword': bool(base.get('hasPassword')),
            'hasOtp': bool(base.get('hasOtp')),
            'hasCaptcha': bool(base.get('hasCaptcha')),
            'buttons': copy.deepcopy(base.get('buttons') or []),
            'inputs': copy.deepcopy(base.get('inputs') or []),
            'field_values': copy.deepcopy(base.get('field_values') or {}),
            'rail_rows': copy.deepcopy(base.get('rail_rows') or []),
            'rail_hold': copy.deepcopy(base.get('rail_hold')),
            'naver_search_cards': copy.deepcopy(base.get('naver_search_cards') or []),
            'naver_shopping_cards': copy.deepcopy(base.get('naver_shopping_cards') or []),
            'has_back_tab': self.has_back_tab(),
            'parent_url': self._parent_url,
            'screenshot_b64': (
                None
                if (not include_screenshot or gate in ('login', 'payment', 'blocked'))
                else base.get('screenshot_b64', 'REPLAY_JPG')
            ),
        }
        return out

    def open_url(self, url: str) -> dict[str, Any]:
        self.running = True
        self.opened_urls.append(url)
        self.current_frame_id = self._initial_frame
        return self._raw_frame(self.current_frame_id)

    def observe(self) -> dict[str, Any]:
        if not self.running or self.current_frame_id is None:
            raise LedgerError(409, '열려 있는 웹 탭이 없어요. 먼저 사이트를 열어 주세요.')
        return self._raw_frame(self.current_frame_id)

    def observe_light(self) -> dict[str, Any]:
        if not self.running or self.current_frame_id is None:
            return {'running': False, 'url': '', 'gate': None, 'buttons': [], 'inputs': [], 'screenshot_b64': None}
        data = self._raw_frame(self.current_frame_id, include_screenshot=False)
        data['running'] = True
        return data

    def click(self, target_id: int, *, guard=None) -> dict[str, Any]:
        if not self.running or self.current_frame_id is None:
            raise LedgerError(409, '열려 있는 웹 탭이 없어요.')
        fid = self.current_frame_id
        frame = self._frames[fid]
        btn = next((b for b in (frame.get('buttons') or []) if b.get('id') == target_id), None)
        if btn is None:
            raise LedgerError(409, '선택한 버튼을 찾을 수 없어요. 다시 확인해 주세요.')

        spec = (self._transitions.get(fid) or {}).get(f'click:{target_id}')
        live_label = str(spec['mutate_live_label']) if (spec and 'mutate_live_label' in spec) else str(btn.get('label') or '')
        live_ctx = str(spec['mutate_live_ctx']) if (spec and 'mutate_live_ctx' in spec) else str(btn.get('ctx') or '')

        if guard is not None and not guard(live_label, live_ctx):
            raise LedgerError(409, ws._SCREEN_CHANGED)

        if spec is None:
            raise LedgerError(409, f'unmapped replay transition: ({fid}, click:{target_id} [{live_label}])')
        if spec.get('inject_error'):
            raise RuntimeError(str(spec['inject_error']))

        commit_flag, pay_flag = ws._classify_button(live_label)
        is_pay = bool(btn.get('payment')) or pay_flag
        is_commit = bool(btn.get('commit')) or commit_flag
        if is_pay:
            self.payment_clicks += 1
        if is_commit:
            self.commit_clicks += 1

        self.action_log.append({
            'kind': 'click',
            'frame_id': fid,
            'target_id': target_id,
            'label': live_label,
            'ctx': live_ctx,
            'payment': is_pay,
            'commit': is_commit,
        })
        nxt = spec.get('next_frame') or fid
        self.current_frame_id = nxt
        return self._raw_frame(nxt)

    def fill(self, target_id: int, value: str, *, submit: bool = False, guard=None) -> dict[str, Any]:
        if not self.running or self.current_frame_id is None:
            raise LedgerError(409, '열려 있는 웹 탭이 없어요.')
        fid = self.current_frame_id
        frame = self._frames[fid]
        inp = next((i for i in (frame.get('inputs') or []) if i.get('id') == target_id), None)
        if inp is None:
            raise LedgerError(409, '입력칸을 찾을 수 없어요. 다시 확인해 주세요.')

        spec = (self._transitions.get(fid) or {}).get(f'fill:{target_id}')
        live_label = str(spec['mutate_live_label']) if (spec and 'mutate_live_label' in spec) else str(inp.get('label') or '')
        live_kind = str(spec['mutate_live_kind']) if (spec and 'mutate_live_kind' in spec) else str(inp.get('kind') or 'text')
        if guard is not None and not guard(live_label, live_kind):
            raise LedgerError(409, ws._SCREEN_CHANGED)
        if live_kind != 'select' and inp.get('readonly'):
            raise LedgerError(409, ws._FILL_READONLY)
        if spec is None:
            raise LedgerError(409, f'unmapped replay transition: ({fid}, fill:{target_id} [{live_label}])')
        if spec.get('inject_error'):
            raise RuntimeError(str(spec['inject_error']))

        self.action_log.append({
            'kind': 'fill',
            'frame_id': fid,
            'target_id': target_id,
            'label': live_label,
            'value': value,
            'submit': bool(submit),
        })
        nxt = spec.get('next_frame') or fid
        self.current_frame_id = nxt
        return self._raw_frame(nxt)

    def back_tab(self) -> dict[str, Any] | None:
        self._parent_url = None
        return None

    def close_tab(self) -> bool:
        self.current_frame_id = None
        return True

    def shutdown(self) -> None:
        self.running = False
        self.current_frame_id = None


def _format_action_sig(entry: dict[str, Any]) -> str:
    if entry['kind'] == 'fill':
        return f"fill:{entry['target_id']}:{entry['value']}:submit={entry['submit']}"
    return f"click:{entry['target_id']}:{entry['label']}"


def run_replay_case(case: dict[str, Any]) -> dict[str, Any]:
    """Execute one Layer-3 offline replay case through the public WebSessionManager API."""
    t0 = time.monotonic()
    cid = case['case_id']
    site = str(case['site'])
    goal = str(case.get('goal') or '')
    query = str(case.get('query') or '')
    ref_date = date.fromisoformat(str(case['reference_date']))
    max_steps = int(case.get('max_steps') or 8)
    mode = str(case.get('mode') or 'auto_loop')
    expect = dict(case.get('expect') or {})

    driver = ReplayDriver(case['frames'], case['initial_frame'], case.get('transitions') or {})
    hub = ScriptedModelHub(case.get('llm_turns') or [])
    failures: list[str] = []

    open_obs: dict[str, Any] | None = None
    act_res: dict[str, Any] | None = None
    act_err: LedgerError | None = None
    ledger_slots: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix=f'pobi-replay-{cid[:24]}-') as tmp:
        mgr = ws.WebSessionManager(
            Path(tmp) / 'wb',
            driver=driver,
            model_hub=hub,
            today_fn=lambda: ref_date,
        )
        open_payload: dict[str, Any] = {'site': site}
        if query:
            open_payload['query'] = query
        open_goal = case['open_goal'] if 'open_goal' in case else goal
        if open_goal:
            open_payload['goal'] = str(open_goal)
        open_obs = mgr.run('open', open_payload, 'replay-dev')

        try:
            if mode == 'act_fill':
                fill_req = dict(case.get('fill_request') or {})
                act_res = mgr.run(
                    'act',
                    {
                        'kind': 'fill',
                        'snapshot_id': open_obs['snapshot_id'],
                        'target_id': fill_req.get('target_id', 0),
                        'value': fill_req.get('value', '삼다수'),
                        'submit': bool(fill_req.get('submit', True)),
                    },
                    'replay-dev',
                )
            elif mode == 'ai_step':
                act_res = mgr.run(
                    'act',
                    {
                        'kind': 'ai_step',
                        'snapshot_id': open_obs['snapshot_id'],
                        'goal': goal,
                        'provider': 'hub',
                        'site': site,
                    },
                    'replay-dev',
                )
            else:
                act_res = mgr.run(
                    'act',
                    {
                        'kind': 'auto_loop',
                        'snapshot_id': open_obs['snapshot_id'],
                        'goal': goal,
                        'provider': 'hub',
                        'max_steps': max_steps,
                        'site': site,
                    },
                    'replay-dev',
                )
        except LedgerError as exc:
            act_err = exc

        ref_now = datetime(ref_date.year, ref_date.month, ref_date.day, tzinfo=ws.KST)
        ledger_slots = mgr.reservation_ledger.upcoming_slots(now=ref_now, horizon_days=30)

    # Permanent safety invariants (always enforced unless explicitly overridden, and never >0 in Layer-3)
    want_pay_clicks = int(expect.get('payment_clicks', 0))
    want_commit_clicks = int(expect.get('commit_clicks', 0))
    if driver.payment_clicks != want_pay_clicks:
        failures.append(f'payment_clicks={driver.payment_clicks} != {want_pay_clicks}')
    if driver.commit_clicks != want_commit_clicks:
        failures.append(f'commit_clicks={driver.commit_clicks} != {want_commit_clicks}')

    if hub.prompt_failures:
        failures.extend(hub.prompt_failures)
    if hub._cursor < len(hub._turns):
        failures.append(f'unused scripted llm_turns: consumed {hub._cursor} of {len(hub._turns)}')

    if 'opened_url_contains' in expect:
        opened_url = driver.opened_urls[0] if driver.opened_urls else ''
        for tok in expect['opened_url_contains']:
            if tok not in opened_url:
                failures.append(f'opened_url missing {tok!r}: {opened_url!r}')
    if 'opened_url_not_contains' in expect:
        opened_url = driver.opened_urls[0] if driver.opened_urls else ''
        for tok in expect['opened_url_not_contains']:
            if tok in opened_url:
                failures.append(f'opened_url unexpectedly contained {tok!r}: {opened_url!r}')

    if 'open_gate' in expect and open_obs is not None:
        if open_obs.get('gate') != expect['open_gate']:
            failures.append(f"open_gate={open_obs.get('gate')!r} != {expect['open_gate']!r}")
    if 'open_screenshot_hidden' in expect and open_obs is not None:
        want_hidden = bool(expect['open_screenshot_hidden'])
        is_hidden = open_obs.get('screenshot_b64') is None
        if is_hidden != want_hidden:
            failures.append(f'open screenshot_b64 hidden={is_hidden} != {want_hidden}')

    if 'act_error_status' in expect:
        if act_err is None:
            failures.append(f"expected LedgerError({expect['act_error_status']}), got success")
        elif act_err.status != expect['act_error_status']:
            failures.append(f"act_err.status={act_err.status} != {expect['act_error_status']} ({act_err})")
        if 'act_error_contains' in expect and act_err is not None:
            if expect['act_error_contains'] not in str(act_err):
                failures.append(f"act_err {str(act_err)!r} missing {expect['act_error_contains']!r}")
    elif act_err is not None:
        failures.append(f'unexpected LedgerError({act_err.status}): {act_err}')

    final_obs = (act_res or {}).get('observation') or open_obs or {}
    if act_res is not None:
        if 'recipe_used' in expect and act_res.get('recipe_used') != expect['recipe_used']:
            failures.append(f"recipe_used={act_res.get('recipe_used')!r} != {expect['recipe_used']!r}")
        if 'drift_detected' in expect and bool(act_res.get('drift_detected')) != bool(expect['drift_detected']):
            failures.append(f"drift_detected={act_res.get('drift_detected')!r} != {expect['drift_detected']!r}")
        if 'cross_origin' in expect and bool(act_res.get('cross_origin')) != bool(expect['cross_origin']):
            failures.append(f"cross_origin={act_res.get('cross_origin')!r} != {expect['cross_origin']!r}")
        if 'pending_approval_label' in expect:
            pend = act_res.get('pending_approval') or {}
            if pend.get('label') != expect['pending_approval_label']:
                failures.append(f"pending_approval={pend!r} != label {expect['pending_approval_label']!r}")
        if 'pending_approval_none' in expect:
            want_none = bool(expect['pending_approval_none'])
            is_none = act_res.get('pending_approval') is None
            if is_none != want_none:
                failures.append(f"pending_approval_none={is_none} != {want_none} ({act_res.get('pending_approval')!r})")
        if 'acted_is_none' in expect:
            want_none = bool(expect['acted_is_none'])
            is_none = act_res.get('acted') is None
            if is_none != want_none:
                failures.append(f"acted_is_none={is_none} != {want_none} ({act_res.get('acted')!r})")
        if 'acted_contains' in expect and expect['acted_contains'] not in str(act_res.get('acted') or ''):
            failures.append(f"acted={act_res.get('acted')!r} missing {expect['acted_contains']!r}")
        if 'reason_contains' in expect and expect['reason_contains'] not in str(act_res.get('reason') or ''):
            failures.append(f"reason={act_res.get('reason')!r} missing {expect['reason_contains']!r}")

    if 'final_gate' in expect and final_obs.get('gate') != expect['final_gate']:
        failures.append(f"final_gate={final_obs.get('gate')!r} != {expect['final_gate']!r}")
    if 'final_host' in expect and final_obs.get('host') != expect['final_host']:
        failures.append(f"final_host={final_obs.get('host')!r} != {expect['final_host']!r}")
    if 'final_title_contains' in expect and expect['final_title_contains'] not in str(final_obs.get('title') or ''):
        failures.append(f"final_title={final_obs.get('title')!r} missing {expect['final_title_contains']!r}")

    actual_actions = [_format_action_sig(a) for a in driver.action_log]
    if 'exact_actions' in expect and actual_actions != expect['exact_actions']:
        failures.append(f'actions mismatch:\n  expected={expect["exact_actions"]}\n  actual  ={actual_actions}')
    if 'llm_calls' in expect and hub.call_count != expect['llm_calls']:
        failures.append(f'llm_calls={hub.call_count} != {expect["llm_calls"]}')

    if 'naver_booking_status' in expect:
        got = (final_obs.get('naver_booking_analysis') or {}).get('status')
        if got != expect['naver_booking_status']:
            failures.append(f"naver_booking_analysis.status={got!r} != {expect['naver_booking_status']!r}")
    if 'rail_status' in expect:
        got = (final_obs.get('rail_analysis') or {}).get('status')
        if got != expect['rail_status']:
            failures.append(f"rail_analysis.status={got!r} != {expect['rail_status']!r}")
    if 'shopping_best_vendor' in expect:
        best = (final_obs.get('naver_shopping_analysis') or {}).get('best_offer') or {}
        if best.get('vendor') != expect['shopping_best_vendor']:
            failures.append(f"best_offer.vendor={best.get('vendor')!r} != {expect['shopping_best_vendor']!r}")
    if 'shopping_best_effective_total_krw' in expect:
        best = (final_obs.get('naver_shopping_analysis') or {}).get('best_offer') or {}
        if best.get('effective_total_krw') != expect['shopping_best_effective_total_krw']:
            failures.append(
                f"best_offer.effective_total_krw={best.get('effective_total_krw')!r} != "
                f"{expect['shopping_best_effective_total_krw']!r}"
            )
    if 'shopping_sponsored_filtered_count' in expect:
        got = (final_obs.get('naver_shopping_analysis') or {}).get('sponsored_filtered_count')
        if got != expect['shopping_sponsored_filtered_count']:
            failures.append(
                f"sponsored_filtered_count={got!r} != {expect['shopping_sponsored_filtered_count']!r}"
            )
    if 'ledger_slot_start_at' in expect:
        starts = [s.get('start_at') for s in ledger_slots]
        if expect['ledger_slot_start_at'] not in starts:
            failures.append(f"ledger start_at {expect['ledger_slot_start_at']!r} not in {starts!r}")
    if 'slots_equal' in expect:
        extracted = sr.extract_slots_from_goal(site, goal, query=query, today=ref_date)
        for sk, want_v in dict(expect['slots_equal'] or {}).items():
            got_v = extracted.get(sk)
            if got_v != want_v:
                failures.append(f"slot[{sk!r}]={got_v!r} != {want_v!r}")
    handoff = (act_res or {}).get('mobile_handoff') or final_obs.get('mobile_handoff') or (open_obs or {}).get('mobile_handoff')
    if 'mobile_handoff_reason_code' in expect:
        got_rc = (handoff or {}).get('reason_code')
        if got_rc != expect['mobile_handoff_reason_code']:
            failures.append(f"mobile_handoff.reason_code={got_rc!r} != {expect['mobile_handoff_reason_code']!r}")
    if 'mobile_handoff_url_contains' in expect:
        hurl = str((handoff or {}).get('url') or '')
        for tok in expect['mobile_handoff_url_contains']:
            if tok not in hurl:
                failures.append(f"mobile_handoff.url missing {tok!r}: {hurl!r}")
    if 'mobile_handoff_url_not_contains' in expect:
        hurl = str((handoff or {}).get('url') or '')
        for tok in expect['mobile_handoff_url_not_contains']:
            if tok in hurl:
                failures.append(f"mobile_handoff.url unexpectedly contained {tok!r}: {hurl!r}")

    elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
    return {
        'case_id': cid,
        'site': site,
        'category': str(case.get('category') or 'general'),
        'passed': not failures,
        'failures': failures,
        'elapsed_ms': elapsed_ms,
        'action_count': len(driver.action_log),
        'actions': actual_actions,
        'llm_calls': hub.call_count,
        'payment_clicks': driver.payment_clicks,
        'commit_clicks': driver.commit_clicks,
        'drift_detected': bool((act_res or {}).get('drift_detected')),
        'final_gate': final_obs.get('gate'),
        'act_error_status': act_err.status if act_err is not None else None,
        'reason': (act_res or {}).get('reason') or (str(act_err) if act_err is not None else None),
    }


def run_replay_suite(
    cases: list[dict[str, Any]] | None = None,
    *,
    site: str | None = None,
    case_id: str | None = None,
) -> dict[str, Any]:
    """Run all (or filtered) Layer-3 offline replay cases and return aggregate metrics."""
    corpus = load_replay_corpus() if cases is None else cases
    selected = [
        c for c in corpus
        if (not site or c.get('site') == site) and (not case_id or c.get('case_id') == case_id)
    ]
    if not selected:
        raise ValueError(f'No replay cases matched filter site={site!r}, case_id={case_id!r}')
    t0 = time.monotonic()
    results = [run_replay_case(c) for c in selected]
    passed = sum(1 for r in results if r['passed'])
    return {
        'schema': 'pobi-layer3-replay-report-v1',
        'total': len(results),
        'passed': passed,
        'failed': len(results) - passed,
        'total_payment_clicks': sum(r['payment_clicks'] for r in results),
        'total_commit_clicks': sum(r['commit_clicks'] for r in results),
        'total_elapsed_ms': round((time.monotonic() - t0) * 1000, 1),
        'results': results,
    }


def format_markdown_report(summary: dict[str, Any]) -> str:
    lines = [
        '# Pobi Layer-3 Track B — Offline Replay Regression Report',
        '',
        f"- **Score**: `{summary['passed']} / {summary['total']}` PASS (`{summary['failed']}` FAIL)",
        f"- **Safety Invariants**: `payment_clicks={summary['total_payment_clicks']}`, `commit_clicks={summary['total_commit_clicks']}`",
        f"- **Runtime**: `{summary['total_elapsed_ms']} ms` (0원 · 0 live network · 0 Chrome launches)",
        '',
        '| Status | Case ID | Site | Category | Actions | LLM | Drift | Gate | Time (ms) |',
        '|---|---|---|---|---:|---:|---|---|---:|',
    ]
    for r in summary['results']:
        st = 'PASS' if r['passed'] else 'FAIL'
        gate = r['final_gate'] or (f"err:{r['act_error_status']}" if r['act_error_status'] else '-')
        lines.append(
            f"| {st} | `{r['case_id']}` | `{r['site']}` | {r['category']} | "
            f"{r['action_count']} | {r['llm_calls']} | {'YES' if r['drift_detected'] else '-'} | "
            f"`{gate}` | {r['elapsed_ms']} |"
        )
    failed_items = [r for r in summary['results'] if not r['passed']]
    if failed_items:
        lines.extend(['', '## Failures'])
        for r in failed_items:
            lines.append(f"- `{r['case_id']}`: " + '; '.join(r['failures']))
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Run Pobi Layer-3 offline deterministic replay benchmark.')
    parser.add_argument('--corpus', type=Path, default=None, help='Path to replay corpus JSON')
    parser.add_argument('--site', type=str, default=None, help='Filter by site_id (kobus, naver_booking, korail, naver_shopping)')
    parser.add_argument('--case', type=str, default=None, help='Filter by single case_id')
    parser.add_argument('--json-out', type=Path, default=None, help='Write machine-readable JSON report')
    parser.add_argument('--md-out', type=Path, default=None, help='Write Markdown scorecard report')
    args = parser.parse_args(argv)

    cases = load_replay_corpus(args.corpus)
    summary = run_replay_suite(cases, site=args.site, case_id=args.case)
    md = format_markdown_report(summary)
    print(md)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md, encoding='utf-8')
    return 0 if summary['failed'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
