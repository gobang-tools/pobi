"""Allowlisted lookup workers for the Mac and its designated phones."""
from __future__ import annotations

import http.client
import json
import os
import re
import secrets
import selectors
import shlex
import signal
import subprocess
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit


@dataclass(frozen=True)
class Place:
    name: str
    article: str
    city: str
    latitude: float
    longitude: float
    maps_place_id: str | None = None

    @property
    def url(self):
        return "https://en.wikipedia.org/wiki/" + self.article.replace(" ", "_")


PLACES = {p.name: p for p in (
    Place("서울역", "Seoul Station", "서울", 37.55319, 126.97260, "ChIJlU6-zWiifDURBCDQ_VkAI7s"),
    Place("부산역", "Busan station", "부산", 35.11520, 129.04137),
    Place("광화문", "Gwanghwamun", "서울", 37.57604, 126.97702),
)}
MAPS = "com.google.android.apps.maps"
ACTIVITY = "com.google.android.maps.MapsActivity"
BROWSER_WAIT = ("waiting_device", "", "맥의 인증된 OpenClaw 전용 브라우저 연결을 확인한 뒤 이어 주세요.")
WEB_UNKNOWN = ("needs_user", "", "공개 장소 페이지의 주소와 위치를 함께 확인하지 못했습니다. 다시 조회할 수 있습니다.")
WEB_TAB_CHANGED = ("needs_user", "", "맥에서 이 작업의 조회 페이지를 계속 확인할 수 없어 멈췄습니다. 이어하기를 누르면 새 탭에서 조회합니다.")
DEVICE_WAIT = ("waiting_device", "", "허용한 집 안드로이드 한 대만 USB로 연결하고 디버깅 권한을 확인해 주세요.")
ANDROID_BUSY = ("needs_user", "", "집 안드로이드의 잠금을 풀고 기본 홈 화면 또는 Google 지도를 연 뒤 이어 주세요.")
ANDROID_HANDOFF = ("needs_user", "", "지정한 안드로이드에 포비가 열려 있습니다. 그 폰에서 홈으로 이동한 뒤 이어 주세요.")
POBI_PACKAGES = ("dev.pobi.pobi_mobile", "dev.pobi.pobi_mobile.ownerqa")
HANDOFF_ACTION = "dev.pobi.pobi_mobile.MAP_HANDOFF"
MAP_LINK_UNAVAILABLE = ("needs_user", "", "집 안드로이드에서 Google 지도 링크를 열 수 있는지 확인하지 못했습니다. Google 지도가 설치되어 있고 사용 설정되어 있는지 확인한 뒤 이어 주세요.")
MAP_FOCUS_LOST = ("needs_user", "", "Google 지도가 계속 앞에 열려 있는지 확인할 수 없어 멈췄습니다. 지정한 안드로이드에서 기본 홈 화면 또는 Google 지도를 열고 이어 주세요.")
MAP_UNKNOWN = ("needs_user", "", "집 안드로이드의 Google 지도에서 장소 카드를 확인해 주세요. 자동 확인이 끝나지 않았습니다.")
MAP_PRIVATE = ("needs_user", "", "로그인·권한 요청 또는 다른 앱 화면이 감지되어 지도 확인을 멈췄습니다. 지정한 폰에서 직접 확인해 주세요.")
INVALID = ("failed", "", "지원하는 공개 장소 조회를 선택해 주세요.")
STALE = ("failed", "", "작업 실행권이 만료되어 중단했습니다.")
# Only sanitized, task-specific outcomes may enter the shared ledger.
LIMIT = 2 * 1024 * 1024


def web_result(place):
    return ("succeeded", f"{place.name} · {place.city} · {place.url}", "맥에서 공개 장소 페이지의 제목과 위치를 확인했습니다.")


def android_result(place):
    return ("succeeded", f"집 안드로이드 · Google 지도 · {place.name} 검색 결과", "지정 기기의 전면 지도와 장소 카드 제목을 확인했습니다.")


def ios_handoff(place):
    return ("needs_user", "", f"지정한 아이폰에서 지도를 열고 ‘{place.name}’을 검색한 뒤 장소 카드를 확인해 주세요. 아이폰 자동 판독은 지원 대기 중입니다.")


IOS_AX_REASONS = {
    "absent": "맥에서 iPhone 미러링이 실행 중이지 않습니다.",
    "ambiguous": "맥의 iPhone 미러링 창을 하나로 식별할 수 없습니다.",
    "background": "맥에서 iPhone 미러링이 전면에 있지 않습니다.",
    "permission": "맥이 미러링 창을 확인할 손쉬운 사용 권한을 허용하지 않았습니다.",
    "unreadable": "맥이 현재 미러링 창의 상태를 확인할 수 없습니다.",
    "dialog": "미러링 창에서 대화상자 또는 인증 단계가 감지됐습니다.",
    "setup": "맥에 iPhone 미러링 최초 설정이 열려 있습니다. 지정한 iPhone에 요청이 표시되면 그 폰에서 설정을 마치고 이 작업에서 {place} 조회를 이어가세요.",
    "connection_failed": "맥이 iPhone에 연결하지 못했습니다. 미러링 대상으로 선택한 iPhone이 맞는지 확인하세요. 그 폰을 잠가 맥 가까이에 두고 ‘다시 시도’를 누른 뒤 {place} 조회를 이어가세요.",
    "unbound": "맥의 미러링 창은 확인했습니다. 연결된 아이폰과 지도 앱의 신원은 확인할 수 없습니다.",
    "unavailable": "맥의 미러링 상태 점검기를 사용할 수 없습니다.",
}
IOS_AX_HELPER = Path(__file__).resolve().parent / ".build" / "ios_mirror_probe"


def ios_observation(place, code):
    reason = IOS_AX_REASONS[code]
    if code in ("setup", "connection_failed"):
        return ("needs_user", "", reason.format(place=place.name))
    return ("needs_user", "", f"{reason} 지정한 아이폰에서 Apple 지도로 ‘{place.name}’을 확인해 주세요.")


def _ios_probe(check):
    _current(check)
    try:
        code = _run([str(IOS_AX_HELPER), "--probe"]).strip()
    except COMMAND_ERRORS:
        code = "unavailable"
    _current(check)
    return code if code in IOS_AX_REASONS else "unavailable"


def _ios(place, check):
    if os.environ.get("POBI_IOS_AX_PROBE") != "1":
        return ios_handoff(place)
    return ios_observation(place, _ios_probe(check))


def is_public_outcome(kind, place, state, result, detail):
    if kind == "web_rail":
        from railway import is_rail_outcome
        return is_rail_outcome({"kind": kind, "place": place}, state, result, detail)
    if not isinstance(place, str) or place not in PLACES:
        return False
    place = PLACES[place]
    expected = {
        "web_place": (web_result(place), WEB_UNKNOWN, WEB_TAB_CHANGED, BROWSER_WAIT, STALE),
        "android_place": (android_result(place), DEVICE_WAIT, ANDROID_BUSY, ANDROID_HANDOFF, MAP_LINK_UNAVAILABLE, MAP_FOCUS_LOST, MAP_UNKNOWN, MAP_PRIVATE, STALE),
        "ios_place": (ios_handoff(place), STALE, *(ios_observation(place, code) for code in IOS_AX_REASONS)),
    }
    return isinstance(kind, str) and (state, result if result is not None else "",
                                       detail if detail is not None else "") in expected.get(kind, ())


class Halt(Exception):
    def __init__(self, outcome):
        self.outcome = outcome


def _current(check):
    if not check():
        raise Halt(STALE)


def _run(argv, *, env=None):
    """Discard stderr and never put stdout from a device or profile into an error."""
    deadline = time.monotonic() + 18
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True, env=env) as process:
        output = bytearray()
        try:
            with selectors.DefaultSelector() as poller:
                poller.register(process.stdout, selectors.EVENT_READ)
                while poller.select(max(0, deadline - time.monotonic())):
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > LIMIT:
                        raise ValueError("output limit")
                else:
                    raise subprocess.TimeoutExpired(argv[0], 18)
            status = process.wait(timeout=max(0, deadline - time.monotonic()))
            if status:
                raise subprocess.CalledProcessError(status, argv[0])
            return output.decode("utf-8")
        except BaseException:
            # The OpenClaw launcher can spawn another Node process. Stop only our
            # isolated process group so a timed-out command cannot keep running.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise


def _cdp_confirms_tab(port, target):
    # New blank tab must exist on this Mac before any public URL is opened.
    # http.client connects directly to loopback and never follows redirects.
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        client.request("GET", "/json/list")
        response = client.getresponse()
        if response.status != 200:
            return False
        body = response.read(LIMIT + 1)
        if len(body) > LIMIT:
            return False
        tabs = json.loads(body)
        return isinstance(tabs, list) and any(
            isinstance(t, dict) and t.get("id") == target and
            t.get("type") == "page" and t.get("url") == "about:blank" for t in tabs)
    finally:
        client.close()


_PRISTINE_BLANK = """location.href === 'about:blank' && !document.title &&
    document.body && !document.body.hasChildNodes() && !document.body.isContentEditable &&
    document.designMode !== 'on'"""


def _web_probe(place, marker):
    # Keep cleanup authority in this document. Only the public-place match leaves the browser.
    literal = json.dumps([place.url, place.article, place.latitude, place.longitude, marker])
    return """() => {
      const [url, title, lat, lon, marker] = %s;
      if (location.href !== url || document.querySelector('h1')?.textContent.trim() !== title) return false;
      const coordinates = document.querySelector('#coordinates .geo')?.textContent?.trim();
      if (!coordinates) return false;
      const parts = coordinates.split(';').map(x => Number(x.trim()));
      if (!(parts.length === 2 && Math.abs(parts[0] - lat) < 0.003 && Math.abs(parts[1] - lon) < 0.003)) return false;
      const editors = document.querySelectorAll(
        'textarea:enabled:not([readonly]), [contenteditable=""], [contenteditable="true" i], ' +
        '[contenteditable="plaintext-only" i], input:is([type="text"],[type="search"],:not([type]))' +
        ':enabled:not([readonly]):not(:placeholder-shown)');
      const hasVisibleEditor = Array.from(editors).some(node => node.getClientRects().length > 0);
      if (!hasVisibleEditor && document.activeElement === document.body && document.designMode !== 'on') {
        document[marker] = true;
        const watch = new AbortController();
        const keep = () => { delete document[marker]; watch.abort(); };
        for (const event of ['input', 'keydown', 'pointerdown', 'pagehide'])
          window.addEventListener(event, keep, {capture: true, signal: watch.signal});
      }
      return true;
    }""" % literal


COMMAND_ERRORS = (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException)


def _web(place, check):
    port = os.getenv("POBI_OPENCLAW_PORT", "18789")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
        return BROWSER_WAIT
    argv = ["openclaw", "browser", "--browser-profile", "openclaw", "--port", port, "--json"]

    def browser(*args):
        _current(check)
        data = json.loads(_run([*argv, *args]))
        if not isinstance(data, dict):
            raise ValueError("browser response")
        return data

    try:
        # --port selects the local gateway. Access uses the operator's existing
        # OpenClaw authentication. Refuse an explicitly unauthenticated gateway.
        _current(check)
        if json.loads(_run(["openclaw", "config", "get", "gateway.auth.mode", "--json"])) not in ("token", "password"):
            return BROWSER_WAIT
        status = browser("status")
        if (status.get("profile") != "openclaw" or status.get("driver") != "openclaw" or
                status.get("transport") != "cdp" or status.get("attachOnly") is not False):
            return BROWSER_WAIT
        cdp = urlsplit(status.get("cdpUrl") or "")
        if (cdp.scheme != "http" or cdp.hostname != "127.0.0.1" or not cdp.port or
                cdp.username or cdp.password or cdp.path not in ("", "/") or cdp.query or cdp.fragment):
            return BROWSER_WAIT
        opened = browser("open", "about:blank")
        target = opened.get("targetId")
        if not isinstance(target, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", target):
            return BROWSER_WAIT
        if not _cdp_confirms_tab(cdp.port, target):
            return WEB_TAB_CHANGED
    except COMMAND_ERRORS:
        return BROWSER_WAIT

    marker = "pobi_" + secrets.token_hex(16)
    close_if = _PRISTINE_BLANK
    page = ["--target-id", target]
    try:
        _current(check)
        # The renderer checks the current document and navigates in the same JS turn.
        url = json.dumps(place.url)
        navigate = f"() => {{ if (!({_PRISTINE_BLANK})) return false; location.replace({url}); return true; }}"
        close_if = (f"location.href === {url} && document[{json.dumps(marker)}] === true"
                    " && document.activeElement === document.body")
        navigation = browser("evaluate", *page, "--fn", navigate)
        if navigation.get("ok") is not True or navigation.get("targetId") != target:
            return WEB_UNKNOWN
        if navigation.get("result") is False or navigation.get("url") not in ("about:blank", place.url):
            return WEB_TAB_CHANGED
        if navigation.get("result") is not True:
            return WEB_UNKNOWN
        loaded = browser("wait", *page, "--url", place.url, "--load", "domcontentloaded", "--timeout-ms", "9000")
        if loaded.get("ok") is not True or loaded.get("targetId") != target or loaded.get("url") != place.url:
            return WEB_UNKNOWN
        proof = browser("evaluate", *page, "--fn", _web_probe(place, marker))
        if proof.get("ok") is True and proof.get("targetId") == target and proof.get("url") != place.url:
            return WEB_TAB_CHANGED
        if (proof.get("ok") is True and proof.get("targetId") == target and
                proof.get("url") == place.url and proof.get("result") is True):
            _current(check)
            return web_result(place)
        return WEB_UNKNOWN
    except COMMAND_ERRORS:
        return WEB_UNKNOWN
    finally:
        # A tab ID survives navigation. Close from the matching document itself,
        # even after lease loss. Closing can end the evaluate RPC before it replies.
        try:
            _run([*argv, "evaluate", *page, "--fn", f"() => {{ if ({close_if}) window.close(); }}"])
        except COMMAND_ERRORS:
            pass


def _transport(devices, serial):
    records = [line.split() for line in devices.splitlines()
               if line.strip() and not line.startswith("List of devices attached")]
    if len(records) != 1 or records[0][:2] != [serial, "device"]:
        return None
    if not any(field.startswith("usb:") and len(field) > 4 for field in records[0][2:]):
        return None
    for field in records[0][2:]:
        match = re.fullmatch(r"transport_id:([1-9][0-9]{0,9})", field)
        if match:
            return match[1]
    return None


def _component(raw):
    match = re.fullmatch(r"([\w.$]+)/([\w.$]+)", raw)
    if not match:
        return ""
    package, activity = match.groups()
    if activity.startswith("."):
        activity = package + activity
    return package + "/" + activity


def _focused_component(windows, displays=""):
    focus_pattern = r"(?m)^[ \t]*mCurrentFocus=([^\n]*)$"
    sections = re.split(r"(?m)^[ \t]*Display: mDisplayId=(\d+)\b[^\n]*$", windows)
    rows = re.findall(focus_pattern, windows)
    if len(sections) == 5 and len(rows) == 2:
        # scrcpy mirrors display 0 onto a private shell-owned display with no focused window.
        focus = {key: re.findall(focus_pattern, body) for key, body in zip(sections[1::2], sections[2::2])}
        if len(focus) != 2 or len(focus.get("0", [])) != 1:
            return ""
        secondary = next(key for key in focus if key != "0")
        if focus[secondary] != ["null"]:
            return ""
        descriptors = re.findall(
            rf'(?m)^[ \t]*mBaseDisplayInfo=DisplayInfo\{{"scrcpy", displayId {secondary},[^\n]*$', displays)
        if len(descriptors) != 1:
            return ""
        descriptor = descriptors[0]
        fields = descriptor.rstrip("}").split(", ")
        if not {"FLAG_PRIVATE", "type VIRTUAL", "owner com.android.shell (uid 2000)"} <= set(fields):
            return ""
        if not re.search(r', uniqueId "virtual:com\.android\.shell,2000,scrcpy,\d+"(?:,|\})', descriptor):
            return ""
        rows = focus["0"]
    elif len(rows) != 1 or (len(sections) != 1 and (len(sections) != 3 or sections[1] != "0")):
        return ""
    match = re.fullmatch(r"Window\{[0-9a-fA-F]+ u0 ([\w.$]+/[\w.$]+)\}\s*", rows[0])
    return _component(match[1]) if match else ""


_AUTH_TEXT = (
    "signin", "login", "signon", "password", "passkey", "passcode", "enterpin", "pincode",
    "chooseanaccount", "verifyyouridentity", "verifyitsyou", "onetimecode", "verificationcode",
    "verification", "twofactor", "2step", "permission", "authenticat", "biometric",
    "로그인", "비밀번호", "암호", "패스키", "계정선택", "계정추가", "인증", "보안코드", "권한",
)


def _map_text(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _private_map_control(node, *, station_toolbar=False):
    if node.get("package") != MAPS or node.get("password", "").casefold() == "true":
        return True
    identifier = node.get("resource-id", "").rsplit("/", 1)[-1]
    if "dialog" in identifier.casefold().split("_") or node.get("class", "").endswith("Dialog"):
        return True
    if node.get("class") == "android.widget.EditText" and identifier not in ("search_omnibox_text_box", "search_box"):
        return True
    description = _map_text(node.get("content-desc", ""))
    if (station_toolbar and node.get("class") == "android.widget.FrameLayout"
            and node.get("clickable") == "true" and not node.get("text")
            and "계정 및 설정" in description):
        # A Maps toolbar badge describes the existing session. Keep checking
        # every other word, including a second sign-in prompt on the same node.
        description = re.sub(r"계정으로 로그인함(?!\w)", "", description, count=1)
    for field in (identifier, node.get("text", ""), description):
        label = re.sub(r"[\W_]+", "", _map_text(field))
        if any(marker in label for marker in _AUTH_TEXT):
            return True
    return False


def _transit_sheet_title(root, names):
    prefix = MAPS + ":id/"
    if root.find(f".//node[@resource-id='{prefix}search_list_layout']") is not None:
        return False
    sheets = root.findall(f".//node[@resource-id='{prefix}custom_slider_container']"
                          f"//node[@resource-id='{prefix}content_container']")
    if len(sheets) != 1:
        return False
    shares = sheets[0].findall(f".//node[@resource-id='{prefix}transit_station_share_icon']")
    if len(shares) != 1 or shares[0].get("class") != "android.widget.Button" or shares[0].get("clickable") != "true":
        return False
    parents = {child: parent for parent in root.iter() for child in parent}

    def ancestors(node):
        while node is not None:
            yield node
            node = parents.get(node)

    branch = list(ancestors(shares[0]))
    # The share button and the single station title belong to one header.
    if ([n.get("class") for n in branch[1:4]] !=
            ["android.widget.FrameLayout", "android.widget.LinearLayout", "android.widget.LinearLayout"]
            or sheets[0] not in branch[4:]):
        return False
    titles = branch[3].findall(".//node[@class='android.widget.TextView']")
    if len(titles) != 1 or _map_text(titles[0].get("text", "")) not in names:
        return False
    return all(n.get("visible-to-user", "true") == "true" and n.get("class") != "android.widget.EditText"
               for n in (*branch, *ancestors(titles[0])))


def _public_map(xml, place):
    # ADB delivers one raw hierarchy to device/host RAM before its controls can
    # be classified. The private PTY and in-process parser create no dump file.
    start, end = xml.find("<?xml"), xml.find("</hierarchy>")
    if start < 0 or end < start or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        return False
    root = ET.fromstring(xml[start:end + len("</hierarchy>")])
    nodes = list(root.iter("node"))
    names = {_map_text(place.name), _map_text(place.article)}
    station = root.tag == "hierarchy" and bool(place.maps_place_id) and _transit_sheet_title(root, names)
    account_badge = None
    if station:
        badges = root.findall(f".//node[@resource-id='{MAPS}:id/mod_search_omnibox_layout']"
                              f"/node[@resource-id='{MAPS}:id/search_omnibox_one_google_account_disc']"
                              f"/node[@resource-id='{MAPS}:id/selected_account_disc']")
        if len(badges) == 1:
            account_badge = badges[0]
    if any(_private_map_control(n, station_toolbar=n is account_badge) for n in nodes):
        raise Halt(MAP_PRIVATE)
    if root.tag != "hierarchy" or not nodes:
        return False
    if station:
        return True
    title_ids = {MAPS + ":id/place_page_title", MAPS + ":id/place_name"}
    if any(n.get("resource-id") in title_ids and n.get("class") == "android.widget.TextView" and
           n.get("visible-to-user", "true") == "true" and _map_text(n.get("text", "")) in names for n in nodes):
        return True
    # Only an identified Maps loading control justifies another observation.
    if any(n.get("class") == "android.widget.ProgressBar" and n.get("visible-to-user", "true") == "true"
           for n in nodes):
        return None
    return False


def _android_channel(check, *, busy=ANDROID_BUSY, private=MAP_PRIVATE):
    serial = os.environ.get("POBI_ANDROID_SERIAL", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", serial) or serial.startswith("emulator-"):
        raise Halt(DEVICE_WAIT)
    adb = ["adb", "-H", "127.0.0.1", "-P", "5037"]
    _current(check)
    transport = _transport(_run([*adb, "devices", "-l"]), serial)
    if not transport:
        raise Halt(DEVICE_WAIT)

    def call(*args):
        _current(check)
        return _run([*adb, "-t", transport, *args])

    def ready():
        _current(check)
        if (_transport(_run([*adb, "devices", "-l"]), serial) != transport or
                call("get-serialno").strip() != serial):
            raise Halt(DEVICE_WAIT)
        if call("shell", "am", "get-current-user").strip() != "0":
            raise Halt(busy)
        # TrustManager emits one block per user. Only user 0's device-lock flag counts.
        trust = call("shell", "dumpsys", "trust")
        primary = re.search(r'(?m)^\s*User "[^"\n]*" \(id=0, [^\n)]*\) \(current\):([^\n]*)', trust)
        if not primary or not re.search(r"\bdeviceLocked=(?:0|false)\b", primary[1]):
            raise Halt(busy)
        windows = call("shell", "dumpsys", "window", "displays")
        displays = call("shell", "dumpsys", "display") if windows.count("mCurrentFocus=") == 2 else ""
        foreground = _focused_component(windows, displays)
        if foreground.partition("/")[0] in ("com.android.permissioncontroller", "com.google.android.permissioncontroller"):
            raise Halt(private)
        return foreground

    return call, ready


def _mark_android_handoff(call, ready, active, task_id, version, proof=None):
    package = active.partition("/")[0]
    if (package not in POBI_PACKAGES or active != package + "/dev.pobi.pobi_mobile.MainActivity"
            or not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", task_id)
            or type(version) is not int or not 0 < version <= 2147483647 or ready() != active):
        return False
    args = ["shell", "am", "broadcast", "--user", "0", "--receiver-registered-only",
            "-a", HANDOFF_ACTION, "-p", package, "--es", "task", task_id, "--ei", "version", str(version)]
    if proof:
        args.extend(["--es", "proof", proof])
    reply = call(*args)
    return bool(re.search(r"(?m)^Broadcast completed: result=1\s*$", reply)) and ready() == active


def android_home_proof(task_id, version, check):
    # A phone can consume the response only if its foreground receiver got the same fresh value over USB.
    try:
        call, ready = _android_channel(check)
        proof = secrets.token_hex(16)
        if _mark_android_handoff(call, ready, ready(), task_id, version, proof) and check():
            return proof
    except (Halt, *COMMAND_ERRORS):
        pass
    return None


def _android(place, task, check):
    call, ready = _android_channel(check)
    maps_activity = f"{MAPS}/{ACTIVITY}"
    home = call("shell", "cmd", "package", "resolve-activity", "--brief", "--user", "0",
                "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME")
    launcher = _component(home.strip().splitlines()[-1]) if home.strip() else ""
    active = ready()
    if active != maps_activity and not (active and active == launcher):
        # finish() publishes the pause at the next ledger version.
        version = task.get("version")
        if type(version) is int and _mark_android_handoff(call, ready, active, task.get("id"), version + 1):
            return ANDROID_HANDOFF
        return ANDROID_BUSY
    name = quote(place.name)
    if place.maps_place_id:
        query = f"https://www.google.com/maps/search/?api=1&query={name}&query_place_id={place.maps_place_id}"
    else:
        query = f"geo:{place.latitude},{place.longitude}?q={name}"
    # adb shell passes arguments to the device shell; keep the URL's '&' inside the data argument.
    intent = ("-a", "android.intent.action.VIEW", "-p", MAPS, "-d", shlex.quote(query))
    try:
        resolved = call("shell", "cmd", "package", "resolve-activity", "--brief", "--user", "0", *intent)
        if ready() != active:
            return ANDROID_BUSY
        lines = resolved.strip().splitlines()
        if not lines or _component(lines[-1]).partition("/")[0] != MAPS:
            return MAP_LINK_UNAVAILABLE
        start = call("shell", "am", "start", "-W", "--user", "0", "--display", "0", *intent)
    except subprocess.CalledProcessError:
        # A lost USB connection also fails shell commands. Check the device before giving Maps guidance.
        if ready() not in (active, maps_activity):
            return ANDROID_BUSY
        return MAP_LINK_UNAVAILABLE
    if not re.search(r"(?m)^Status: ok\s*$", start):
        return MAP_LINK_UNAVAILABLE
    for attempt in range(3):
        if ready() != maps_activity:
            return MAP_FOCUS_LOST
        proof = _public_map(call("shell", "-tt", "uiautomator", "dump", "/dev/tty"), place)
        if ready() != maps_activity:
            return MAP_FOCUS_LOST
        if proof is False:
            return MAP_UNKNOWN
        if proof is True:
            return android_result(place)
        if attempt < 2:
            time.sleep(0.35)
    return MAP_UNKNOWN


def execute(task: dict, *, is_current=lambda: True, report_progress=None) -> tuple[str, str | None, str | None]:
    """Read the trusted server task snapshot. Recheck the worker lease before I/O."""
    if not isinstance(task, dict):
        return INVALID
    kind, name = task.get("kind"), task.get("place")
    if kind == "web_rail":
        from railway import execute_rail
        return execute_rail(task, is_current)
    if kind in ("android_shop", "ios_shop"):
        from shopping import execute_shop
        return execute_shop(task, is_current, report_progress=report_progress)
    try:
        _current(is_current)
        if not isinstance(name, str) or name not in PLACES:
            return INVALID
        place = PLACES[name]
        if kind == "web_place":
            return _web(place, is_current)
        if kind == "android_place":
            try:
                return _android(place, task, is_current)
            except ET.ParseError:
                return MAP_UNKNOWN
            except COMMAND_ERRORS:
                return DEVICE_WAIT
        if kind == "ios_place":
            return _ios(place, is_current)
        return INVALID
    except Halt as stop:
        return stop.outcome
