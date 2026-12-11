# 포비 (Pobi · Pocket Assistant)

**휴대폰에서 내 데스크톱의 전용 Chrome·무료/로컬 AI·MCP 도구를 안전하게 조작하고, 대표처럼 여러 일을 병렬·야간으로 위임하는 개인 비서**

> **처음 시작하시나요?** → [**초보자 눈높이 사양 기준 · 무료 AI · MCP · 위임 가이드 (`GUIDE_KR.md`)**](GUIDE_KR.md) · [**모바일 앱 상세 안내 (`mobile/README.md`)**](mobile/README.md)
> *(윈도우 `Gemma 4 E4B`, 아이폰·안드로이드 폰은 리모컨 · 맥/PC가 서버, 안드로이드 공기계 24시간 서버, 맥미니 8GB 세팅까지 육하원칙 + 원인/결과로 정리되어 있습니다.)*

포비(Pobi)는 모바일(iOS/Android) 채팅과 내 개인 컴퓨터(macOS/Linux/Windows/안드로이드 공기계)의 로컬 서버를 연결해, 일상용 Chrome 프로필을 건드리지 않고 **격리된 전용 백그라운드 브라우저**와 **명시적 승인 게이트(Zero-Bypass)** 위에서 무료 AI 이어달리기(`Groq→Gemini→OpenRouter→Gemma 4 E4B`), CEO 병렬·야간 위임, MCP 도구, 캘린더·영수증 정산, 열차·버스·식당·쇼핑 작업을 돕는 오픈소스 개인 비서입니다. 휴대폰 앱은 리모컨이고, AI와 브라우저는 모두 내 컴퓨터(서버)에서 돕니다.

---

## 왜 포비인가? (5대 핵심 설계 원칙)

| 원칙 | 실제 동작 방식 |
| :--- | :--- |
| **`Zero-Vault (403)`** | 카드번호·계좌·비밀번호·연락처 금고 저장 `0건`. 모바일(`mobile/`)과 서버(`server/free_chat.py`, `server/delegation_engine.py`) 양쪽에서 민감정보를 Fail-Closed(`403`) 차단합니다. |
| **`Zero-Bypass` 승인 게이트** | 결제 버튼은 `403`으로 원천 차단하고 네이버페이·카카오페이·토스페이 1탭 앱 핸드오프만 제공합니다. 예매 확정·쓰기 MCP·야간 배치 최종 실행은 반드시 휴대폰 승인(`needs_approval`) 앞에서 멈춥니다. |
| **무과금 이어달리기 & `zero_cost_lock`** | `Groq(초고속 LLM + Whisper)` → `Gemini 무료` → `OpenRouter 무료` → 로컬 `Ollama(Gemma 4 E4B)` / `LM Studio` / `MLX`로 `429` 한도 초과 시 자동 폴백하며, 잠금을 켜면 유료 API·구독 소모를 `403` 차단합니다. |
| **가정용 IP 백그라운드 격리 Chrome** | 일상 Chrome 프로필(`Default`)에 접근하지 않는 `0700` 전용 프로필(`WebSessionBrowser/profile`, CDP `9336`)을 사용합니다. macOS에서는 `open -g -n -a` 백그라운드 기동으로 작업 창 포커스를 뺏지 않으며(`focus` 요청 시에만 전면 전환), 행(Row) 스냅샷 HMAC(`409`)으로 실시간 DOM 변화에 따른 오클릭을 막고 유휴 `300초` 후 자동 종료해 8GB RAM을 지킵니다. |
| **공식 채널 무정지 알림** | 비공식 스크래핑 대신 공식 카카오톡 '나에게 보내기' OAuth 마법사와 단일 숫자 `owner_user_id` 전용 아웃바운드 Telegram 1:1 봇을 사용합니다. |

---

## 주요 기능 (6대 축)

### 1. CEO 병렬 위임 · 자기 전 야간 자동 실행 · 한국어 눈치 하네스
* *파일: `server/delegation_engine.py`, `server/harness_constitution.py`, `server/briefing.py`, `mobile/lib/ai_mcp_hub_page.dart`, `mobile/lib/pobi_chat.dart`*
* **복합 지시 병렬 처리**: `"내일 부산행 KTX 알아보고, 근처 숙소 비교하고, 캘린더 일정 충돌도 체크해줘"` 같은 복합 요청을 최대 8개 하위 작업으로 쪼개 4워커 스레드풀로 동시 조사·정리합니다. 실패 시 2회 끈기 있게 재시도하고 로컬 폴백을 수행합니다.
* **자기 전 야간 예약 (`overnight`)**: 밤에 맡겨둔 조사·정리·빈자리 탐색을 설정 시각(`HH:MM`)에 `watch_loop`가 자동 실행하고, 예매·결제 등 확정 직전 단계에서 `needs_approval`로 멈춰 아침 브리핑(`GET /v1/briefing/today`)에 보고합니다.
* **Agent Time 계기판 & 3종 호흡·4대 헌법**: 절약 시간(분)과 병렬 배수를 집계하며, **대표 위임(`ceo_delegate`) · 다정 파트너(`warm_partner`) · 초압축 실무(`concise_exec`)** 3종 호흡과 **4대 행동 헌법(끈기·대안 / 아부 금지 / AI 정체 투명성 / Zero-Vault·Zero-Bypass)**으로 동작합니다.
* **한국어 생략 맥락 추론 & 첫 만남 온보딩**: `"그거 해줘"`, `"자기 전에 세팅해놔"`처럼 생략된 말의 최근 맥락 힌트를 보강하고, 처음 실행 시 비서 정체성과 안전 경계를 투명하게 안내합니다.

### 2. 유니버설 `ModelHub` · 작업 난이도별 스마트 라우팅 · `0토큰` 가이드
* *파일: `server/model_hub.py`, `server/setup_advisor.py`, `server/agent_chat.py`*
* **무료·로컬·커스텀 16종 통합**: `Groq 무료`, `Gemini 무료`, `OpenRouter 무료`, 로컬 `Ollama (gemma4:e4b)` / `LM Studio` / `MLX` 및 커스텀 OpenAI·Anthropic·Gemini 호환 API(최대 16개)를 앱에서 등록하고 `429` 발생 시 즉시 다음 프로바이더로 이어달립니다.
* **작업 난이도(`fast` / `deep`) 라우팅**: 단순 단답·분류는 빠른 무료/로컬 모델로, 복합 추론·분석은 고성능 모델로 자동 분배하되 `zero_cost_lock` 설정을 엄격히 지킵니다.
* **`0토큰` 내장 사양·MCP 안내**: 기기 사양 질문이나 MCP 연결 가이드는 외부 토큰 소모 없이 육하원칙 + 원인과 결과 카드로 즉시 응답합니다.

### 3. 격리 Chrome 웹 대행 — 되는 데까지 자동, 로그인은 내가 직접
* *파일: `server/web_session.py`, `server/custom_sites.py`, `mobile/lib/web_session_page.dart`*
* **사이트 목록을 약속하지 않습니다**: 내 컴퓨터의 격리 Chrome으로 검색·조회·비교처럼 로그인 없이 되는 단계까지 진행하고, 로그인·본인인증·CAPTCHA·결제 화면이 나오면 그 자리에서 멈춰 휴대폰으로 알립니다. 그 창(내 컴퓨터 화면 또는 원격 접속)에서 직접 로그인하면 이어서 진행합니다. 사이트 화면은 자주 바뀌므로 어디까지 자동으로 되는지는 사이트와 시점에 따라 다릅니다.
* **내 사이트 추가**: 자주 쓰는 HTTPS 사이트를 직접 추가할 수 있습니다. 사설/루프백 IP를 차단하는 DNS 글로벌 IP SSRF 가드와 `max_hops=1` 제어 위에서 동작합니다.
* **실시간 드리프트 방어 & 백그라운드 비침범**: 매 관찰 시 HMAC `snapshot_id`와 행(Row) 컨텍스트 해시를 발급해 클릭 시점 DOM이 바뀌면 `409`로 오클릭을 차단합니다. 테스트는 `--headless=new`로, 일반 기동은 macOS `open -g -n -a` 백그라운드로 실행해 내 작업을 방해하지 않습니다.
* **원격 인계(`_buildHumanHandoffCard`) · `auto_loop` · `steer`**: 로그인·2FA·CAPTCHA·결제 화면에서 즉시 정지하고 창 앞으로 가져오기(`POST /v1/web-session/focus`), Tailscale 호스트 복사, `vnc://` 연결, `GET /v1/web-session/gate_status` 경량 폴링을 제공합니다. 탐색은 최대 4~6단계 `auto_loop`로 진행하며 중간 지시(`steer`)를 반영합니다.
* **다른 브라우저 에이전트를 붙이고 싶다면 (직접 수정)**: 기본은 일상 Chrome과 분리된 포비 전용 격리 Chrome입니다. 다른 브라우저 자동화 도구나 AI 브라우저 에이전트를 쓰고 싶다면 `server/web_session.py`의 브라우저 연결 부분을 직접 고쳐 붙이세요. 공식 지원 범위가 아니므로, 바꾼 뒤에는 승인 게이트와 프로필 격리가 그대로 지켜지는지 직접 확인해야 합니다.

### 4. 내장 AI 기반 MCP 브릿지 & 읽기/쓰기 분리 게이트
* *파일: `server/mcp_bridge.py`, `mobile/lib/ai_mcp_hub_page.dart`*
* **원격 HTTPS MCP & `allow_lan` 선택 스위치**: `"노션 연결해줘"`처럼 말로 요청하면 보안 정책 초안을 작성해 주며, 사설망 연동이 필요할 때만 `allow_lan` 스위치를 명시적으로 켜고 사용할 수 있습니다.
* **로컬 `stdio` On-Demand & 인젝션 격리**: 맥·PC 로컬 MCP는 호출 시에만 실행 후 종료해 상시 RAM 점유 `0MB`를 유지하고, 외부 도구 출력은 `<untrusted_tool_output>`으로 감싸 프롬프트 인젝션을 차단합니다.
* **인바운드 웹훅 (`/v1/hooks/notify`, `/v1/hooks/ask`)**: `.venv/bin/python server/service.py hooks-token`으로 확인한 전용 토큰으로 외부 자동화 알림과 승인 질의를 수신합니다.

### 5. Google Calendar OAuth(PKCE) · 사진/PDF 영수증 로컬 파서 · N빵 미니앱 · 카톡/텔레그램
* *파일: `server/calendar_sync.py`, `server/receipt_parser.py`, `server/mini_apps.py`, `server/kakao_notify.py`, `server/telegram_bot.py`, `mobile/lib/mini_apps_page.dart`, `mobile/lib/kakao_pay_hub_page.dart`*
* **공식 Google Calendar OAuth PKCE & `.ics` 충돌 감지**: `refresh_token` 자동 갱신 및 `401` 재시도로 일정을 양방향 동기화하고, 예약/버스 일정과 `±2시간` 충돌 시 브리핑에 경고를 띄웁니다.
* **네이티브 사진/PDF 영수증 OCR → Zero-Network 미니앱 (`.pobiapp`)**: 모바일 네이티브 선택기로 사진·PDF 영수증을 읽어(macOS `PDFKit`/`Vision` 지원) N빵 정산 미니앱으로 바로 넘깁니다. 미니앱은 허용된 선언형 블록 6종(`checklist`, `decision_picker`, `split_calc`, `tracker_log`, `comparison_table`, 로컬 읽기 전용 `live_source_bind`)만 실행하며(보관함 최대 32개·홈 핀 2개), `.pobiapp` 공유 시 개인 체크 기록을 완전히 비웁니다.
* **카톡 '나에게 보내기' OAuth 마법사 · 단톡 공유 · 3대 페이 핸드오프**: `KOE*` 오류 자동 안내를 포함한 카톡 연동, 네이티브 단톡 공유, 네이버페이·카카오페이·토스페이 1탭 전환을 지원합니다.

### 6. 3층 기억 (`SQLite FTS5` + `dream`) · 음성 검수 · 반복 루틴 · 5대 보안 `Eval`
* *파일: `server/agent_memory.py`, `server/watch_jobs.py`, `server/eval_runner.py`, `mobile/lib/voice_composer.dart`, `discord/`*
* **3층 로컬 기억**: 단골 노선·선호 호흡(`work_style`)·최근 30일 작업 요약을 `0600` JSON으로 관리하고, 과거 대화를 `SQLite FTS5`로 전문 검색하며 일일 `dream` 정제로 핵심 사실만 압축합니다.
* **온디바이스 음성 입력 & OpenClaw(선택)**: 말한 내용을 전송 전 `TextField`에서 먼저 확인·수정합니다(자동 전송 0회). OpenClaw와 연결하면 `/pobi 단골버스`, `/pobi 버스감시`, `/pobi 감시목록` Discord DM 명령도 함께 쓸 수 있습니다.
* **5대 보안·무과금 `Eval`**: 프롬프트 인젝션 방어, 민감정보 Zero-Vault 차단, `zero_cost_lock` 강제, 브라우저 게이트 격리, MCP 쓰기 승인 5대 항목을 무과금 모의 평가로 회귀 검증합니다.

---

## 디렉터리 구조

```text
pobi/
├── GUIDE_KR.md          # 초보자 눈높이 기기 사양 · 무료 AI · MCP · 위임 가이드
├── LICENSE              # MIT License
├── server/              # Python 로컬 비서 백엔드 (ModelHub, CEO 위임, 격리 Chrome, MCP, Calendar, FTS5)
├── mobile/              # Flutter iOS · Android · macOS 모바일/데스크톱 앱
├── discord/             # 선택형 OpenClaw Discord DM 연동 플러그인
└── finance-documents/   # 기기 내 카드/보험 문서 로컬 파싱 자산
```

---

## 빠른 시작

### 1. 서버 실행 (macOS / Linux / Windows Python 3.11+)

```bash
python3 -m venv .venv
.venv/bin/pip install -r server/requirements.txt
# 격리 Chrome 브라우저 제어를 사용하려면 Playwright 설치:
# .venv/bin/pip install playwright

.venv/bin/python server/service.py serve --port 18874
```

macOS에서 24시간 백그라운드 서비스(`launchd`) 등록 및 인바운드 웹훅 토큰 확인:

```bash
.venv/bin/python server/service.py install-launchd --port 18874 --dry-run
.venv/bin/python server/service.py hooks-token
```

### 2. 휴대폰 원격 페어링 (사설망 Tailscale HTTPS)

초보자도 3줄 명령으로 Tailscale HTTPS 인증서와 원탭 연결 묶음을 한 번에 준비할 수 있습니다:

```bash
# 1) Tailscale 로그인 · MagicDNS · HTTPS 인증서 활성화 점검
.venv/bin/python server/tailscale_tls.py status

# 2) 인증서 자동 발급 + LaunchAgent HTTPS 활성화 + 일회용 원탭 묶음 발급
.venv/bin/python server/tailscale_tls.py enable --issue-pair-code

# 3) 언제든 상태 · 인증서 만료 · 헬스 종합 자가진단 (90일 만료 전 renew 실행)
.venv/bin/python server/tailscale_tls.py doctor
.venv/bin/python server/tailscale_tls.py renew
```

모바일 앱의 **[기기 연결] → `클립보드에서 연결 정보 채우기`** 버튼을 누르면 `https://...ts.net:포트|코드|이름` 묶음이 한 번에 채워집니다.

* **수동 실행 예시**:

```bash
.venv/bin/python server/service.py pair-code
.venv/bin/python server/service.py serve \
  --port 18874 \
  --private-ip 100.64.0.10 \
  --tls-port 18875 \
  --cert /path/to/host.crt \
  --key /path/to/host.key

# 등록 기기 목록 및 해지
.venv/bin/python server/service.py devices
.venv/bin/python server/service.py revoke <device_id>
```

* **Tailscale 연결 안 될 때 자주 묻는 3가지**:
  1. **휴대폰 `Tailscale` 앱 VPN 스위치가 켜져(ON) 있는지** 확인하세요 (`ts.net` 주소 Lookup 실패 방지).
  2. **`100.x.x.x` IP 숫자 대신 `https://내맥.tail00000.ts.net:18875` 도메인**을 입력하세요 (IP 입력 시 HTTPS 인증서 불일치).
  3. **맥 잠자기 해제(`sudo pmset -a sleep 0 displaysleep 10`) 및 90일마다 인증서 갱신(`tailscale_tls.py renew`)**을 확인하세요.

### 3. 모바일 앱 실행 (`mobile/`) — 아이폰 · 안드로이드 둘 다 리모컨으로 사용

```bash
cd mobile
flutter pub get
flutter run
```

* **안드로이드 폰**: `flutter build apk --release`로 만든 APK를 폰에 옮겨 설치합니다(설정에서 '출처를 알 수 없는 앱 설치'를 한 번 허용). 앱스토어 없이 바로 쓸 수 있고, 예매·결제 승인용 생체 인증은 Android 11 이상에서 동작합니다.
* **아이폰**: 앱스토어 배포 전이라 Xcode로 직접 빌드해 설치합니다. 무료 Apple 계정으로 설치하면 7일마다 다시 설치해야 합니다.
* 어느 폰이든 AI와 격리 Chrome은 내 컴퓨터(서버)에서 돌고, 폰은 지시 · 승인 · 결과 확인만 합니다.

---

## 검증 및 테스트 실행

```bash
# 1) 5대 보안·무과금 Eval 회귀 평가 (토큰 소모 0)
.venv/bin/python server/eval_runner.py

# 2) 서버 전체 단위 테스트 (단독 실행 권장, Chrome 테스트는 백그라운드/headless)
cd server && ../.venv/bin/python -m unittest discover -s . -p 'test_*.py'

# 3) Discord OpenClaw 플러그인 테스트
node --test discord/plugin.test.cjs

# 4) 모바일 정적 분석 및 위젯/단위 테스트
cd mobile && flutter analyze && flutter test
```

---

## 라이선스

[MIT License](LICENSE)
