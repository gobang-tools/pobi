# 포비 (Pobi · Pocket Assistant)

**휴대폰에서 내 데스크톱의 전용 Chrome·AI 에이전트·예약 도구를 안전하게 조작하는 오픈소스 개인 비서**

포비(Pobi)는 모바일(iOS/Android) 채팅과 내 개인 컴퓨터(macOS/Linux/Windows)의 로컬 서버를 Tailscale TLS 등으로 연결해, 일상용 Chrome 프로필을 건드리지 않고 **격리된 전용 브라우저 프로필**과 **명시적 승인 게이트(Zero-Bypass)** 위에서 식당·버스·열차·장보기·공모전 작업을 도와주는 셀프호스팅 어시스턴트입니다.

---

## 주요 기능

- **AI-First 대화 & 도구 오케스트레이션 (`server/agent_chat.py`)**
  - 연결된 **Gemini**, **ChatGPT**, 또는 선택형 **OpenClaw** 백엔드가 내 데스크의 준비 상태(`/v1/readiness`)와 단골 설정(`USER_PREFS`)을 읽고 적절한 실행 카드(`bus_booking`, `web_session`, `dining_heyyumi`, `rail_korail`, `watch_create` 등)를 제안합니다.
  - 금융·카드번호·전화번호·이메일·비밀번호·토큰 등 민감 정보는 기기(`mobile/`)와 서버(`server/free_chat.py`) 양쪽에서 Fail-Closed 차단됩니다.
- **격리된 전용 Chrome 웹 에이전트 (`server/web_session.py`, `server/custom_sites.py`)**
  - 일상 Chrome 프로필(`Default`)에 절대 접근하지 않고 `0700` 권한의 별도 프로필(`WebSessionBrowser/profile`, 루프백 CDP `9336`)만 사용합니다.
  - macOS / Linux / Windows Chrome·Chromium 자동 탐색(`POBI_CHROME_PATH` 환경변수 지원).
  - **22종 기본 프리셋 + 한국형 네이버 슈퍼허브 + 사용자 HTTPS 도메인 등록**: `catchtable`, `naver_booking`(식당·미용실·병원·네일·숙소 카테고리별 탐색 및 `booking.naver.com` 확정 직전 정지), `naver_shopping`(광고 제외 가격비교·`target="_blank"` 2탭 왕복 `back_tab`·쿠팡 차순위 대안), `naver_search`, `korail`, `srt`, `kobus`, `tmoney_bus`, `coupang`, `11st`, `gmarket`, `kurly`, `daisomall`, `oliveyoung`, `musinsa`, `ohouse`, `cgv`, `yes24_ticket`, `interpark_ticket`, `gov24`, `yeyak_seoul`, `tabling` 기본 프리셋과 커머스 장바구니 유지 플레이북(`cart`-preservation)을 지원합니다. 소유자가 추가한 `https://` 커스텀 도메인(`0600`, 최대 24개)은 사설/루프백 IP를 차단하는 DNS 글로벌 IP SSRF 가드와 신뢰 도메인 1회 cross-site hop(`max_hops=1`) 제어 위에서 동작합니다.
  - **네이티브 네이버 지도 연동 (`openNaverMap`) & 실시간 1초 진행률 / 일정 충돌 브리핑**: 역·터미널·네이버 예약 매장에서 `nmap://` 앱 또는 웹 지도를 바로 열고, 락 프리 `/v1/web-session/progress` 폴링으로 `auto_loop` 진행 단계를 1초마다 표시합니다. 또한 `reservation_ledger.json`·식당·단골 버스를 대조해 `±2시간` 일정 충돌 경고를 브리핑에 띄웁니다.
  - **대화형 Zero-Network 미니앱 비서 & `.pobiapp` 공유 (`server/mini_apps.py`, `mobile/lib/mini_apps_page.dart`)**: 허용된 선언형 블록 6종(`checklist`, `decision_picker`, `split_calc`, `tracker_log`, `comparison_table`, 로컬 읽기 전용 `live_source_bind`)만 실행되는 미니앱 보관함(최대 32개·홈 핀 2개·오프라인 스타터 3종)과 개인 체크 기록을 완전히 비우는 `.pobiapp` 템플릿 공유·가져오기를 제공합니다.
  - **세션 관리 & Zero-Bypass 보안 게이트**: 사이트별 로그인 배지, `1-tap clear_cookies`, 쿠키 TTL(`7`/`14`/`30`일)을 지원합니다. 로그인·2FA·CAPTCHA/Cloudflare(`Attention Required!`)·결제 화면 감지 시 즉시 멈추고 스크린샷을 가리거나 사용자 직접 확인(Takeover)을 안내합니다. 최종 확정(`commit`) 버튼은 모바일 확인 대화상자 승인(`approved: true`) 없이는 실행되지 않으며, 결제 버튼은 `403`으로 원천 차단됩니다.
  - **외출 중 사람 직접 확인 인계 (`_HumanHandoffCard`)**: 데스크 창 앞으로 가져오기(`POST /v1/web-session/focus`), 포트(`:18875`)를 제외한 순수 Tailscale 호스트 복사, `vnc://` 화면 공유 조건부 실행, 0스크린샷 경량 게이트 폴링(`0.3s` `GET /v1/web-session/gate_status`, 3초 간격·최대 90초, 해제 시 1회 자동 `observe`·자동 클릭 0회)을 제공합니다.
  - **Pi 스타일 다단계 자동 진행(`auto_loop`) & 실시간 조향(`steer`)**: 탐색 동작만 최대 4~6단계까지 진행하다가 게이트·확정 버튼 앞에서 멈추며, 실행 중에도 지시를 추가 반영할 수 있습니다.
- **온디바이스 음성 입력 · 루틴 · 읽기 전용 브리핑 (`server/watch_jobs.py`, `server/briefing.py`, `mobile/lib/voice_composer.dart`)**
  - 기기 내 음성 인식(`VoiceComposer`)으로 말한 내용을 전송 전 `TextField`에서 먼저 검수·수정합니다(자동 전송 0회).
  - `interval` 외에 `daily` / `weekly` / `monthly` 반복 감시 루틴, `GET /v1/briefing/today` 읽기 전용 아침 브리핑, 첫 사용자용 `둘러보기` 카드, 비서 말투(`존댓말`/`친근`)·별명 설정을 제공합니다.
- **Hermes 이중 메모리 & 백그라운드 감시 (`server/agent_memory.py`, `server/watch_jobs.py`)**
  - 단골 버스 노선(`예: 강릉 → 서울 · 금요일 18:00`, 사용자 편집 가능)과 최근 작업 요약(30일 감쇠)을 `0600` 로컬 JSON으로 관리합니다.
  - 백그라운드 감시(`watch_loop`)가 일정/빈자리를 주기적으로 확인하고 확정 직전(`ready_for_approval`)까지만 준비합니다.
- **선택형 OpenClaw · Discord DM 연동 (`discord/`, `server/openclaw_plan.py`)**
  - OpenClaw가 없는 환경에서는 Gemini/ChatGPT 단독 모드로 동작하며, OpenClaw가 실행 중이면 `/pobi 단골버스`, `/pobi 버스감시`, `/pobi 감시목록` 등으로 함께 제어할 수 있습니다.

---

## 빠른 시작

### 1. 서버 실행 (macOS / Linux / Windows Python 3.11+)

```bash
python3 -m venv .venv
.venv/bin/pip install -r server/requirements.txt
# 필요 시 격리 Chrome 제어를 위해 Playwright 브라우저 드라이버 설치:
# .venv/bin/pip install playwright

.venv/bin/python server/service.py serve --port 18874
```

모바일 실기기 원격 연결 시 Tailscale HTTPS 인증서 등을 함께 지정할 수 있습니다:

```bash
.venv/bin/python server/service.py pair-code
.venv/bin/python server/service.py serve \
  --port 18874 \
  --private-ip 100.64.0.10 \
  --tls-port 18875 \
  --cert /path/to/host.crt \
  --key /path/to/host.key
```

### 2. 모바일 앱 (`mobile/`)

```bash
cd mobile
flutter pub get
flutter test
flutter run
```

---

## 테스트 실행

```bash
# 서버 전체 테스트
cd server && ../.venv/bin/python -m unittest discover -s . -p 'test_*.py'

# Discord OpenClaw 플러그인 테스트
cd discord && node --test

# 모바일 정적 분석 및 테스트
cd mobile && flutter analyze && flutter test
```

---

## 라이선스

[MIT License](LICENSE)
