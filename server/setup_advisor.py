"""Hardware spec advisor, 5W1H + Cause/Effect device matrix, and zero-token conversational setup helper."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import urllib.request


PLATFORM_GUIDELINES: list[dict] = [
    {
        'id': 'windows_pc',
        'title': '윈도우 PC 사양별 AI · 서버 추천',
        'badge': 'RTX 3060/4060 = 젬마 이포비(Gemma 4 E4B) 최적',
        'summary': '윈도우 컴퓨터는 외장 그래픽카드(VRAM) 유무에 따라 무료 API 체인과 로컬 Gemma 4 E4B를 자동 선택하면 끊김 없이 0원으로 쓸 수 있어요.',
        'tiers': [
            {
                'spec_label': '사무용/내장그래픽 (RAM 8~16GB · 외장 GPU 없음)',
                'recommended_ai': 'Groq 무료 + Gemini 무료 이어달리기 (로컬 비상용: Gemma 4 E2B)',
                'ollama_cmd': 'ollama run gemma4:e2b',
                'min_ram_gb': 8,
                'min_vram_gb': 0,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
            {
                'spec_label': '메인스트림 데스크톱/노트북 (RTX 3060/4060 · VRAM 6~8GB + RAM 16GB)',
                'recommended_ai': '젬마 이포비 (Gemma 4 E4B) 로컬 0원 상주 + 무료 API 보조',
                'ollama_cmd': 'ollama run gemma4:e4b',
                'min_ram_gb': 16,
                'min_vram_gb': 6,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
            {
                'spec_label': '고사양 PC (RTX 3080/4070+ · VRAM 12~24GB + RAM 32GB)',
                'recommended_ai': 'Gemma 3 12B / Qwen 3 14B 로컬 + MCP 다중 도구',
                'ollama_cmd': 'ollama run gemma3:12b',
                'min_ram_gb': 32,
                'min_vram_gb': 12,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
        ],
        'six_w': {
            'who': '윈도우 데스크톱이나 노트북을 가진 일반 사용자·게이머',
            'when': '무료 API 하루 한도가 찼거나 인터넷 없이도 내 PC에서 0원으로 쓰고 싶을 때',
            'where': '집/사무실 윈도우 PC의 Ollama(포트 11434)와 포비 서버',
            'what': 'RTX 6~8GB VRAM이면 젬마 이포비(Gemma 4 E4B), 내장GPU면 Groq·Gemini 무료 체인 연결',
            'how': 'Ollama 설치 후 `ollama run gemma4:e4b` 1줄 실행 → 앱 [AI 허브]에서 원탭 자동 감지',
            'why': 'VRAM 안에 모델이 통째로 올라가 응답이 빠르고(초당 30~60토큰), 토큰 과금이 영구 0원이기 때문',
        },
        'cause_effect': [
            {
                'cause': 'VRAM 6~8GB(RTX 3060/4060급)에 4비트 양자화된 Gemma 4 E4B(~4.5~6GB)를 올림',
                'effect': '시스템 RAM 스왑 없이 GPU만으로 한국어 대화·영수증 정리·도구 JSON 출력을 빠르게 무제한 처리함',
                'fallback': '외장 GPU가 없으면 자동 감지해 Groq → Gemini → OpenRouter 무료 클라우드 체인으로 전환(속도 0.5초)',
            },
            {
                'cause': '내장 그래픽 PC에서 무리하게 큰 12B 이상 로컬 모델을 실행함',
                'effect': '응답이 30초 이상 멈추고 PC 전체가 버벅거림',
                'fallback': '내장 GPU PC는 무료 클라우드 체인을 1순위로 두고, 오프라인 비상용으로만 `gemma4:e2b`(4~6GB) 사용',
            },
        ],
    },
    {
        'id': 'iphone_pro_max',
        'title': '아이폰 프로맥스 단독 · 서버 역할 기준',
        'badge': '15/16/17 Pro Max (8GB RAM+) 권장 · 24시간 무인 서버는 제한',
        'summary': '아이폰 프로맥스만 있어도 휴대용 비서로 바로 쓸 수 있지만, 화면이 꺼진 뒤 24시간 감시 서버로 돌리는 데에는 iOS 정책상 한계가 있어요.',
        'tiers': [
            {
                'spec_label': '아이폰 13/14 Pro Max (RAM 6GB · 저장여유 8GB+)',
                'recommended_ai': '무료 클라우드(Groq·Gemini) + 오프라인 미니앱 (로컬은 Gemma 4 E2B 한계)',
                'ollama_cmd': '모바일 온디바이스 GGUF(E2B) 또는 무료 API 모드',
                'min_ram_gb': 6,
                'min_vram_gb': 0,
                'can_be_24_7_server': False,
                'can_run_desktop_chrome': False,
            },
            {
                'spec_label': '아이폰 15/16/17 Pro Max 이상 (A17 Pro+ · RAM 8GB+ · 저장여유 10GB+)',
                'recommended_ai': '온디바이스 Gemma 4 E4B(단문/오프라인) + 무료 API 체인(실전 메인)',
                'ollama_cmd': 'iPhone 15 Pro Max 이상 8GB RAM에서 E4B Q4 로딩 가능',
                'min_ram_gb': 8,
                'min_vram_gb': 0,
                'can_be_24_7_server': False,
                'can_run_desktop_chrome': False,
            },
        ],
        'six_w': {
            'who': '맥이나 PC 서버 없이 아이폰 프로맥스 한 대만 가진 사용자',
            'when': '외출 중 바로 비서와 대화하거나 영수증 N빵·오프라인 미니앱·원격 MCP 조회를 쓰고 싶을 때',
            'where': '아이폰 내부 앱 화면(전면 실행 중) 및 연결된 클라우드 무료 API',
            'what': '온디바이스 Gemma 4 E4B 최소 기준(RAM 8GB / 15 Pro Max+)과 서버 역할 불가 사유 구분',
            'how': '앱을 연 상태에서는 휴대용 비서로 즉시 쓰고, 24시간 감시·텔레그램은 집의 맥미니/윈도우/안드로이드 공기계에 위임',
            'why': 'iOS가 배터리를 지키려 화면 꺼짐 후 백그라운드 소켓·데스크톱 브라우저를 강제 정지시키기 때문',
        },
        'cause_effect': [
            {
                'cause': 'iOS 운영체제가 앱 백그라운드 전환 약 30초 후 네트워크 수신 소켓과 백그라운드 CPU를 일시 정지함',
                'effect': '아이폰 프로맥스 사양이 아무리 높아도 화면을 끈 채 24시간 빈자리 감시·텔레그램 상시 봇 서버로는 쓸 수 없음',
                'fallback': '24시간 상시 대기 서버가 필요하면 집의 맥미니(8GB+), 윈도우 PC, 또는 남는 안드로이드 공기계를 서버로 연결',
            },
            {
                'cause': 'Gemma 4 E4B 모델 자체가 4비트 기준 약 4.5~6GB RAM을 차지하고 iOS 앱당 메모리 상한이 엄격함',
                'effect': 'RAM 6GB 이하 아이폰에서는 E4B 실행 시 메모리 부족으로 앱이 튕기며, 8GB(15 Pro Max 이상)가 최저선임',
                'fallback': '구형 아이폰은 로컬 모델 대신 무료 Groq·Gemini API + 오프라인 미니앱 모드로 가볍게 사용',
            },
        ],
    },
    {
        'id': 'android_server',
        'title': '안드로이드 폰 · 남는 공기계 24시간 서버 기준',
        'badge': 'RAM 8GB 최소 / 12GB 권장 · 24시간 홈 서버 가능',
        'summary': '안드로이드는 백그라운드 상시 실행(포그라운드 서비스)을 허용하므로 남는 플래그십 공기계를 월 전기세 수백 원짜리 24시간 AI 서버로 쓸 수 있어요.',
        'tiers': [
            {
                'spec_label': '공기계 서버 기본형 (Snapdragon 8 Gen 1+ · RAM 8GB · 여유 10GB)',
                'recommended_ai': '무료 API 체인(Groq/Gemini/OpenRouter) + 텔레그램 봇 + 캘린더·MCP 허브',
                'ollama_cmd': 'Termux + Python 3.11 + 무료 API 체인 (로컬 LLM은 E2B 권장)',
                'min_ram_gb': 8,
                'min_vram_gb': 0,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': False,
            },
            {
                'spec_label': '공기계 온디바이스 완전체 (Snapdragon 8 Gen 2/3+ · RAM 12GB+ · 여유 12GB)',
                'recommended_ai': '로컬 젬마 이포비(Gemma 4 E4B) + 24시간 텔레그램/MCP/기억 서버',
                'ollama_cmd': '12GB RAM 환경에서 Gemma 4 E4B 상주 + 상시 충전 연결',
                'min_ram_gb': 12,
                'min_vram_gb': 0,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': False,
            },
        ],
        'six_w': {
            'who': '서랍 속 안드로이드 공기계(갤럭시 S23/S24 울트라 등)를 미니 서버로 재활용하려는 사용자',
            'when': '맥미니나 PC를 24시간 켜두기 부담스럽고 조용한 초저전력 홈 서버를 만들고 싶을 때',
            'where': '집 와이파이에 꽂힌 안드로이드 공기계(Termux/상시 포그라운드 서비스)',
            'what': '무료 API 체인·텔레그램·캘린더·MCP 허브 24시간 응답 (12GB RAM 이상이면 Gemma 4 E4B 온디바이스 겸용)',
            'how': '충전기 상시 연결 + [앱 배터리 사용량: 제한 없음] + 포그라운드 알림 고정 설정 후 포비 서버 구동',
            'why': '안드로이드는 OS가 상시 데몬 실행을 허용하고 소비전력이 3~5W로 맥/PC보다 훨씬 저렴하기 때문',
        },
        'cause_effect': [
            {
                'cause': '안드로이드 배터리 최적화(절전 모드)를 끄지 않고 서버만 실행함',
                'effect': '몇 시간 뒤 도즈(Doze) 모드가 네트워크를 끊어 텔레그램과 휴대폰 연결이 응답하지 않음',
                'fallback': '설정 → 앱 → 배터리 [제한 없음] + 상시 와이파이 절전 해제를 1회 체크하면 24시간 유지됨',
            },
            {
                'cause': '모바일 안드로이드 OS에는 데스크톱 전용 Chrome/Playwright 격리 브라우저가 내장되지 않음',
                'effect': '대화·일정·영수증·MCP·텔레그램은 완벽하지만 코레일/네이버 웹 화면 클릭 자동화는 제한됨',
                'fallback': '웹 자동화가 꼭 필요할 때만 맥 또는 윈도우 PC 에이전트를 보조 노드로 추가 연결',
            },
        ],
    },
    {
        'id': 'mac_server',
        'title': '맥미니 · 맥북 상시 서버 기준 (8GB vs 16GB+)',
        'badge': 'M1 8GB = 무료 체인+Chrome 절약 모드 · M4 16GB+ = Gemma 4 E4B',
        'summary': '8GB 맥미니는 무료 API 체인 + Chrome 5분 자동 종료로 스왑 없이 쾌적하게 돌고, 16GB 이상 맥은 로컬 Gemma 4 E4B까지 함께 품을 수 있어요.',
        'tiers': [
            {
                'spec_label': 'Mac mini M1/M2 (통합 메모리 8GB)',
                'recommended_ai': '로컬 LLM 미설치 + Groq→Gemini→OpenRouter 무료 체인 + 무과금 잠금',
                'ollama_cmd': '8GB는 로컬 LLM 생략(무료 API 체인 + Chrome 300초 유휴 자동 종료)',
                'min_ram_gb': 8,
                'min_vram_gb': 0,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
            {
                'spec_label': 'Mac mini M4 / MacBook / Mac Studio (통합 메모리 16GB 이상)',
                'recommended_ai': '로컬 젬마 이포비(Gemma 4 E4B) + 격리 Chrome 웹 에이전트 동시 구동',
                'ollama_cmd': 'ollama run gemma4:e4b',
                'min_ram_gb': 16,
                'min_vram_gb': 0,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
        ],
        'six_w': {
            'who': '맥미니나 남는 맥북으로 웹 자동화(코레일·네이버·캐치테이블)까지 24시간 다 쓰고 싶은 사용자',
            'when': '집 밖 아이폰/텔레그램으로 지시하면 집 맥이 격리 Chrome으로 대신 준비해 주길 원할 때',
            'where': 'macOS `launchd` 백그라운드 데몬 + `~/.openclaw/.env` 키 보관소',
            'what': '8GB는 무료 API 체인+Chrome 유휴 회수, 16GB+는 로컬 Gemma 4 E4B까지 풀스택 가동',
            'how': '`service.py install-launchd` 등록 + `pmset` 절전 0 확인 후 폰에서 QR 1회 페어링',
            'why': '가정용 IP + 데스크톱 Chrome 격리 프로필 조합이라 클라우드 봇 차단에 안 걸리고 보안이 완벽하기 때문',
        },
        'cause_effect': [
            {
                'cause': '8GB 맥미니에서 Chrome 여러 탭과 5GB 로컬 LLM을 동시에 띄워 둠',
                'effect': 'SSD 스왑 메모리가 폭증해 전체 서버 응답이 느려지고 강제 종료됨',
                'fallback': '8GB 맥미니는 `zero_cost_lock` + 무료 클라우드 API 체인을 쓰고 Chrome은 5분 유휴 시 자동 종료해 RAM 1GB 미만 유지',
            },
        ],
    },
    {
        'id': 'opensource_selfhost',
        'title': '오픈소스 셀프호스팅 최소 · 권장 사양 (리눅스/미니PC/파이)',
        'badge': 'API 중계 모드 RAM 4GB · 로컬 AI 완전체 RAM 16GB+',
        'summary': '오픈소스 서버로 직접 구축할 때는 "무료 API 연결형"인지 "로컬 AI 내장형"인지에 따라 요구 사양이 크게 갈립니다.',
        'tiers': [
            {
                'spec_label': '최소 사양 — 무료 API 연결형 (N100 미니PC · 구형 노트북 · Raspberry Pi 5)',
                'recommended_ai': 'Groq · Gemini · OpenRouter 무료 키 + SQLite FTS5 기억',
                'ollama_cmd': '로컬 모델 불필요 (Python 3.11 + Chromium만 설치)',
                'min_ram_gb': 4,
                'min_vram_gb': 0,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
            {
                'spec_label': '권장 사양 — 로컬 LLM 자립형 (x86_64/ARM64 리눅스 또는 맥)',
                'recommended_ai': '젬마 이포비(Gemma 4 E4B) + 전 기능 24시간 운영',
                'ollama_cmd': 'ollama run gemma4:e4b',
                'min_ram_gb': 16,
                'min_vram_gb': 8,
                'can_be_24_7_server': True,
                'can_run_desktop_chrome': True,
            },
        ],
        'six_w': {
            'who': '오픈소스 코드를 직접 내려받아 집 서버·리눅스·도커에 호스팅하려는 사용자',
            'when': '내 데이터가 외부 클라우드 플랫폼에 전혀 남지 않는 독립 비서를 구축할 때',
            'where': 'Python 3.11+ 실행 가능한 맥·리눅스·윈도우·라즈베리파이5 환경',
            'what': '외부 의존 패키지 없는 표준 라이브러리 서버 + Playwright Chrome(선택)',
            'how': '`.venv` 생성 후 `python server/service.py serve --port 18874` 실행',
            'why': '무거운 Vector DB(Chroma/Torch)를 빼고 SQLite FTS5만 써서 4GB 저사양 장비에서도 거뜬히 돌기 때문',
        },
        'cause_effect': [
            {
                'cause': '표준 Python `sqlite3` FTS5 검색과 온디맨드(호출 시 실행) MCP 구조를 채택함',
                'effect': '상시 대기 RAM이 80~150MB 수준으로 유지되어 4GB RAM 미니PC에서도 24시간 안정 운영 가능',
                'fallback': 'FTS5 미지원 구형 SQLite에서도 자동으로 LIKE 키워드 검색으로 폴백',
            },
        ],
    },
]


def _probe_ram_gb() -> int:
    sys_name = platform.system()
    try:
        if sys_name == 'Darwin':
            out = subprocess.check_output(['/usr/sbin/sysctl', '-n', 'hw.memsize'], text=True, timeout=1.5).strip()
            return max(1, round(int(out) / (1024 ** 3)))
        if sys_name == 'Linux':
            meminfo = Path('/proc/meminfo')
            if meminfo.is_file():
                for line in meminfo.read_text(encoding='utf-8', errors='replace').splitlines():
                    if line.startswith('MemTotal:'):
                        kb = int(line.split()[1])
                        return max(1, round(kb / (1024 ** 2)))
        if sys_name == 'Windows':
            import ctypes
            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ('dwLength', ctypes.c_ulong),
                    ('dwMemoryLoad', ctypes.c_ulong),
                    ('ullTotalPhys', ctypes.c_ulonglong),
                    ('ullAvailPhys', ctypes.c_ulonglong),
                    ('ullTotalPageFile', ctypes.c_ulonglong),
                    ('ullAvailPageFile', ctypes.c_ulonglong),
                    ('ullTotalVirtual', ctypes.c_ulonglong),
                    ('ullAvailVirtual', ctypes.c_ulonglong),
                    ('sullAvailExtendedVirtual', ctypes.c_ulonglong),
                ]
            stat = _MemStatus()
            stat.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return max(1, round(stat.ullTotalPhys / (1024 ** 3)))
    except Exception:
        pass
    return 8


def _probe_nvidia_gpu() -> dict | None:
    if not shutil.which('nvidia-smi'):
        return None
    try:
        out = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
            text=True,
            timeout=1.5,
        ).strip()
        first = out.splitlines()[0] if out else ''
        if ',' in first:
            name, mib = [part.strip() for part in first.split(',', 1)]
            return {'name': name[:60], 'vram_gb': round(int(mib) / 1024, 1)}
    except Exception:
        pass
    return None


def _probe_ollama() -> tuple[bool, list[str]]:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:11434/api/tags', timeout=0.5) as resp:
            if resp.status != 200:
                return False, []
            payload = json.loads(resp.read().decode('utf-8', errors='replace'))
            models = [
                str(m.get('name'))
                for m in (payload.get('models') or [])
                if isinstance(m, dict) and m.get('name')
            ]
            return True, models[:20]
    except Exception:
        return False, []


def inspect_host_hardware(*, data_dir: Path | None = None) -> dict:
    """Inspect current host OS, RAM, GPU VRAM, disk, and Ollama status and output a 5W1H recommendation."""
    sys_name = platform.system()
    arch = platform.machine()
    ram_gb = _probe_ram_gb()
    gpu = _probe_nvidia_gpu()
    vram_gb = gpu['vram_gb'] if gpu else 0.0
    disk_target = Path(data_dir) if data_dir is not None else Path.home()
    try:
        free_disk_gb = round(shutil.disk_usage(disk_target).free / (1024 ** 3), 1)
    except OSError:
        free_disk_gb = 0.0
    ollama_running, ollama_models = _probe_ollama()

    if vram_gb >= 12 or (sys_name == 'Darwin' and 'arm' in arch.lower() and ram_gb >= 32):
        mode = 'ollama_12b_plus'
        rec_title = '고사양 로컬 AI + 무료 클라우드 하이브리드 추천'
        cause = f'현재 기기는 RAM {ram_gb}GB' + (f' · GPU VRAM {vram_gb}GB' if vram_gb else '') + '로 여유 메모리가 넉넉합니다.'
        effect = '12B급 로컬 LLM(`gemma3:12b`)과 격리 Chrome을 동시에 24시간 돌려도 속도 저하가 없습니다.'
        rec_cmd = 'ollama run gemma3:12b'
    elif vram_gb >= 6 or (sys_name == 'Darwin' and 'arm' in arch.lower() and ram_gb >= 16) or (ram_gb >= 24):
        mode = 'ollama_gemma4_e4b'
        rec_title = '젬마 이포비 (Gemma 4 E4B) 로컬 + 무료 API 체인 추천'
        cause = f'현재 기기는 RAM {ram_gb}GB' + (f' · GPU VRAM {vram_gb}GB' if vram_gb else '') + '로 Gemma 4 E4B(4.5~6GB)가 메모리에 딱 맞게 올라갑니다.'
        effect = '무료 클라우드 한도가 끝나도 내 컴퓨터에서 무제한 0원으로 한국어 비서·영수증 정리를 계속할 수 있습니다.'
        rec_cmd = 'ollama run gemma4:e4b'
    else:
        mode = 'free_cloud_8gb'
        rec_title = '8GB 절약형 0원 모드 (Groq → Gemini → OpenRouter 무료 체인)'
        cause = f'현재 기기는 RAM {ram_gb}GB(외장 VRAM {vram_gb}GB)라 로컬 LLM을 상주시키면 Chrome 실행 시 메모리가 빠듯해집니다.'
        effect = '로컬 LLM 없이 무료 API 이어달리기 + 유휴 Chrome 5분 자동 종료를 켜면 메모리 1GB 미만으로 24시간 쾌적하게 동작합니다.'
        rec_cmd = '로컬 모델 설치 불필요 (무료 Groq·Gemini 키만 연결)'

    return {
        'os': sys_name,
        'arch': arch,
        'ram_gb': ram_gb,
        'gpu': gpu,
        'free_disk_gb': free_disk_gb,
        'ollama_running': ollama_running,
        'ollama_models': ollama_models,
        'recommendation': {
            'mode': mode,
            'title': rec_title,
            'cause': cause,
            'effect': effect,
            'suggested_command': rec_cmd,
        },
        'platforms': PLATFORM_GUIDELINES,
    }


def _format_profile_guide(profile: dict) -> str:
    lines = [f"[{profile['title']}]", profile['summary'], '', '[육하원칙 안내]']
    six = profile['six_w']
    lines.append(f"• 누가: {six['who']}")
    lines.append(f"• 언제: {six['when']}")
    lines.append(f"• 어디서: {six['where']}")
    lines.append(f"• 무엇을: {six['what']}")
    lines.append(f"• 어떻게: {six['how']}")
    lines.append(f"• 왜: {six['why']}")
    lines.append('')
    lines.append('[원인과 결과]')
    for ce in profile['cause_effect']:
        lines.append(f"• 원인: {ce['cause']} → 결과: {ce['effect']} (대안: {ce['fallback']})")
    lines.append('')
    lines.append('[사양별 추천표]')
    for tier in profile['tiers']:
        lines.append(f"• {tier['spec_label']} ⇒ {tier['recommended_ai']}")
    return '\n'.join(lines)


_SPEC_INTENT_WORDS = (
    '사양', '서버', '돌리', '돌려', '돌아가', '기준', '세팅', '설정', '설치', '로컬',
    '메모리', '램', 'ram', 'vram', 'gb', 'rtx', '24시간', '단독', '백그라운드',
    '이포비', 'gemma', '젬마', 'e4b', 'e2b', 'ollama', 'lm studio', 'termux',
    '오픈소스', '가이드', '렉', '발열', '방화벽', '포트', '격리 프로필', '배터리',
    '충전', '와이파이', 'wi-fi', '전기세', '클라우드', '잠자기', 'caffeinate',
    '재시작', '최소', '권장', '조합', '한계', '대신', '버튼', '무료 api', '맥 없이',
    '켜면', '버틸', '충분', '무리', '깔아', '붙여도', '밤샘', '연결하면',
)
_MCP_SETUP_INTENT_WORDS = (
    '연결', '설정', '등록', '추가', '붙여', '붙이', '연동', '어떻게', '방법',
    '가이드', '처음', '설치', '세팅', '쓰는 법', '쓰는법', '토큰', '발급',
    '어디서', '뭐야', 'url', '막힘', '해결', '주의점', '절차', '허브', '연결법',
    '보내려면', '명령',
)


def build_conversational_setup_guide(prompt: str) -> dict:
    """Zero-token deterministic advisor when users ask about MCP plugins, free-tier value, or device specs."""
    if not isinstance(prompt, str) or not prompt.strip():
        return {'matched': False, 'answer': '', 'action': None, 'setup_draft': None}
    q = ' '.join(prompt.split()).strip()
    ql = q.lower()

    # Never hijack explicit shopping/reservation queries into setup guides
    has_shopping_or_booking = any(
        k in ql for k in ('최저가', '케이스', '파우치', '선크림', '세제', '요거트', '선반', '쇼핑', '결제하기', '장바구니', '배송비')
    )
    if has_shopping_or_booking and not any(k in ql for k in ('사양', '서버', 'vram', 'rtx', '24시간', 'ollama', 'gemma', '젬마')):
        return {'matched': False, 'answer': '', 'action': None, 'setup_draft': None}

    has_spec_intent = any(k in ql for k in _SPEC_INTENT_WORDS)
    has_mac_word = any(k in ql for k in ('맥미니', 'mac mini', '맥북', '맥스튜디오', '맥 서버', 'mac 서버', '8gb 맥'))
    has_iphone_word = any(k in ql for k in ('아이폰', '프로맥스', 'iphone', 'pro max'))
    has_android_word = any(k in ql for k in ('안드로이드', '공기계', '갤럭시', 'android', 'termux'))
    has_windows_word = any(k in ql for k in ('윈도우', 'windows', '그래픽카드', 'rtx', 'vram'))

    # 1. Explicit iPhone Pro Max / standalone capability question (before generic Gemma rule)
    if 'ios 서버' in ql or (
        has_iphone_word
        and '웹훅' not in ql
        and (has_spec_intent or any(k in ql for k in ('가능해', '되나', '없으면', '앱 결제', '예약까지', '결제 직접')))
    ):
        prof = next(p for p in PLATFORM_GUIDELINES if p['id'] == 'iphone_pro_max')
        return {
            'matched': True,
            'topic': 'iphone_pro_max',
            'answer': _format_profile_guide(prof),
            'setup_draft': None,
            'action': {'tool': 'ai_mcp_hub', 'tab': 'guide', 'preset': 'iphone_pro_max'},
        }

    # 2. Android phone / leftover device 24/7 server question (before generic Gemma rule)
    if has_android_word and (
        has_spec_intent or any(k in ql for k in ('태블릿', '재활용', '괜찮', '방법', '팁'))
    ):
        prof = next(p for p in PLATFORM_GUIDELINES if p['id'] == 'android_server')
        return {
            'matched': True,
            'topic': 'android_server',
            'answer': _format_profile_guide(prof),
            'setup_draft': None,
            'action': {'tool': 'ai_mcp_hub', 'tab': 'guide', 'preset': 'android_server'},
        }

    # 3. Mac mini / Apple Silicon / open-source self-host spec question (before generic Gemma rule)
    if has_mac_word or (
        not has_windows_word
        and any(k in ql for k in ('오픈소스', '최소 사양', '권장 사양', '셀프호스팅', '서버 사양', '사양 가이드'))
    ):
        prof_id = 'mac_server' if ('맥' in ql or 'mac' in ql) else 'opensource_selfhost'
        prof = next(p for p in PLATFORM_GUIDELINES if p['id'] == prof_id)
        return {
            'matched': True,
            'topic': prof_id,
            'answer': _format_profile_guide(prof),
            'setup_draft': None,
            'action': {'tool': 'ai_mcp_hub', 'tab': 'guide', 'preset': prof_id},
        }

    # 4. Pure cost/offline-zero pricing question without Windows hardware terms
    if any(k in ql for k in ('무료 한도', '무료한도', '그록', 'groq', '오픈라우터', 'openrouter', '무과금', '요금 0원', '돈 안', '0원으로', '0원이야', '비용 0원', '무료 티어', '과금 폭탄', '유료 api 과금', 'gemini 무료', '무료 api 키', '이어달리기 설명', '한도 초과')) and not (
        has_windows_word and any(k in ql for k in ('컴퓨터', 'pc', '노트북', '데스크톱', '사양', 'vram', 'rtx'))
    ):
        answer = '\n'.join([
            '[무료 한도(Groq · Gemini · GPT · 로컬)만으로도 하루 종일 꽉 찬 비서 쓰는 법]',
            '',
            '[육하원칙 안내]',
            '• 누가: 유료 API 결제가 부담스럽거나 기존 ChatGPT/Claude 유료 쿼터를 아끼고 싶은 소유자',
            '• 언제: 매일 반복되는 브리핑·일정 확인·예약 준비·영수증 정리를 24시간 쓸 때',
            '• 어디서: [AI 허브 → 무료 AI·모델 허브] 탭의 무과금 잠금 + 자동 이어달리기 체인',
            '• 무엇을: Groq 무료(초고속·음성 Whisper) → Gemini 2.5 Flash 무료 → OpenRouter 무료 → 로컬 Gemma 4 E4B',
            '• 어떻게: `무과금·구독 보호 잠금` 스위치를 ON으로 켜고 1·2·3순위 무료 키만 저장',
            '• 왜: 초경량 요약 프롬프트(토큰 60% 절약) + 단순 조회 0토큰 Fast-Path + 한도(429) 시 0.1초 자동 바통터치로 한도 초과 걱정이 사라지기 때문',
            '',
            '[원인과 결과]',
            '• 원인: 한 모델만 쓰면 분당·일일 무료 한도(429)에 걸려 대화가 끊김 → 결과: 이어달리기 체인을 켜면 막힌 순간 즉시 다음 무료/로컬 AI가 이어받아 하루 종일 끊기지 않음',
            '• 원인: 일반 챗봇에 전체 도구 설명을 매번 다 넣으면 토큰이 낭비됨 → 결과: 포비는 질문과 관련된 도구 3개만 압축 전달해 무료 한도 효율을 3배 높임',
            '',
            '[1분 실행 순서]',
            '1) 아래 [AI · MCP 허브 열기] 버튼을 눌러 첫 화면에서 `무과금·구독 보호 잠금`을 켜세요.',
            '2) Groq 또는 Gemini 무료 API 키 중 1개만 먼저 붙이면 즉시 작동합니다(둘 다 붙이면 훨씬 튼튼함).',
            '3) 내 PC 사양이 넉넉하면 로컬 `Gemma 4 E4B`를 체인 맨 끝에 두어 오프라인 비상 안전망까지 완성하세요.',
        ])
        return {
            'matched': True,
            'topic': 'free_tier_value',
            'answer': answer,
            'setup_draft': {'zero_cost_lock': True, 'active_mode': 'chain'},
            'action': {'tool': 'ai_mcp_hub', 'tab': 'models', 'preset': 'zero_cost_chain'},
        }

    # 5. Windows / Gemma E4B / Local LLM spec question
    if any(k in ql for k in ('이포비', 'gemma', '젬마', 'e4b', 'e2b', 'vram', 'rtx')) or (
        has_windows_word and (has_spec_intent or any(k in ql for k in ('어때', '가능', '무료 api', '방법', '열어야', '지원', '무리')))
    ):
        prof = next(p for p in PLATFORM_GUIDELINES if p['id'] == 'windows_pc')
        return {
            'matched': True,
            'topic': 'windows_pc',
            'answer': _format_profile_guide(prof),
            'setup_draft': {'mode': 'ollama_gemma_e4b', 'model': 'gemma4:e4b'},
            'action': {'tool': 'ai_mcp_hub', 'tab': 'guide', 'preset': 'windows_pc'},
        }

    # 6. Conversational MCP / Plugin connection assistant (only when setup intent is present)
    if any(k in ql for k in ('mcp', '엠씨피', '엠시피', '플러그인', '노션', 'notion', '깃허브', 'github', '리니어', 'linear', '웹훅', '단축어', '텔레그램', '옵시디언', '피그마', '지라', '슬랙')) and any(
        k in ql for k in _MCP_SETUP_INTENT_WORDS
    ):
        preset = 'notion_mcp'
        target_name = '노션(Notion)'
        if '깃허브' in ql or 'github' in ql:
            preset, target_name = 'github_mcp', '깃허브(GitHub)'
        elif '리니어' in ql or 'linear' in ql:
            preset, target_name = 'linear_mcp', '리니어(Linear)'
        elif '브레이브' in ql or 'brave' in ql:
            preset, target_name = 'brave_search_mcp', '브레이브 검색(Brave Search)'
        elif '단축어' in ql or '웹훅' in ql:
            preset, target_name = 'ios_shortcut_webhook', '아이폰 단축어 웹훅'

        answer = '\n'.join([
            f'[내장 AI가 도와주는 MCP 플러그인 연결 도우미 · {target_name}]',
            '',
            '[육하원칙 안내]',
            '• 누가: 터미널이나 JSON 설정 파일이 낯선 첫 사용자',
            f'• 언제: 포비 대화창에서 {target_name} 같은 외부 도구를 읽고 쓰게 만들고 싶을 때',
            '• 어디서: [AI 허브 → AI로 쉽게 연결하는 MCP] 탭',
            f'• 무엇을: {target_name} MCP 주소와 읽기/쓰기 승인 규칙을 클릭 몇 번으로 등록',
            '• 어떻게: 아래 버튼으로 이동 → 추천 템플릿 선택 → 연결 테스트 1회 누르기(쓰기 작업은 항상 폰에서 `[승인]` 확인 후 실행)',
            '• 왜: 읽기는 바로 답해주고, 글 쓰기·일정 수정 같은 위험 작업은 내 승인을 거치게 분리해야 무료/로컬 AI가 실수로 자료를 지우지 않기 때문',
            '',
            '[원인과 결과]',
            '• 원인: 처음부터 터미널 명령어와 JSON-RPC 주소를 외워 적으면 오타·권한 오류가 잦음 → 결과: 내장 도우미가 주소·헤더·안전 규칙 초안을 자동으로 채워줘 1분 만에 연결됨',
            '• 원인: 로컬 stdio MCP는 평소 꺼두고 호출할 때만 잠깐 켰다 끔 → 결과: 맥미니 8GB에서도 상시 메모리 낭비 없이 여러 플러그인을 붙일 수 있음',
        ])
        return {
            'matched': True,
            'topic': 'mcp_setup',
            'answer': answer,
            'setup_draft': {'preset': preset},
            'action': {'tool': 'ai_mcp_hub', 'tab': 'mcp', 'preset': preset},
        }

    if any(k in ql for k in ('구글 캘린더', '캘린더 연결', '일정 연결', '캘린더', 'icloud', 'ics', '회의 시간 충돌', '일정 ±2시간')) and any(
        k in ql for k in ('방법', '연결', '어떻게', '처음', '설정', '가이드', '어디서', '읽을', '동기화', '충돌', '경고', '해제', '준비물', '변경', '공개', '쓰기', '유출', '잡아', '붙이', '겹치', '버퍼')
    ):
        answer = '\n'.join([
            '[구글 · 애플 · 네이버 캘린더 1분 연결 안내]',
            '',
            '[육하원칙 안내]',
            '• 누가: 개인 일정과 버스·기차·식당 예약을 한 화면에서 충돌 없이 관리하려는 소유자',
            '• 언제: 아침 브리핑과 예약 확인 시 `±2시간 일정 겹침 경고`를 자동으로 받고 싶을 때',
            '• 어디서: [AI 허브 → 캘린더·텔레그램·영수증] 탭',
            '• 무엇을: 복잡한 Google 개발자 콘솔 없이 `.ics` 비공개 주소(또는 Google PKCE OAuth) 연결',
            '• 어떻게: 캘린더 설정에서 `.ics` 주소 1줄 복사 → 붙여넣고 [일정 불러오기] 터치',
            '• 왜: 일정을 먼저 읽어둬야 새 예약을 잡기 전에 "2시간 뒤 회의와 겹쳐요!"라고 미리 막아주기 때문',
            '',
            '[원인과 결과]',
            '• 원인: Google OAuth 콘솔 설정이 복잡해 중도 포기하기 쉬움 → 결과: `.ics` 비공개 주소 방식이 기본 제공되어 개발자 키 없이도 30초 만에 읽기 연동 완료',
        ])
        return {
            'matched': True,
            'topic': 'calendar_setup',
            'answer': answer,
            'setup_draft': {'tab': 'calendar'},
            'action': {'tool': 'ai_mcp_hub', 'tab': 'calendar', 'preset': 'calendar'},
        }

    return {'matched': False, 'answer': '', 'action': None, 'setup_draft': None}
