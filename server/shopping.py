"""Read today's visible shop offers on the designated phone. Results stay in the paired app."""
import base64
import hashlib
import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

import executors as ex
import ios_shop_usb
from product_web import validate_product_query
# Local QA clients also import the two published Coupang links from this module.
from shop_catalog import GOLD_BOX, GOLD_BOX_NAV, SHOPS


SHOP_KINDS = ("android_shop", "ios_shop")
SHOP_NAMES = {key: shop.name for key, shop in SHOPS.items()}
PACKAGES = {key: shop.android_package for key, shop in SHOPS.items()}
PROBE_PACKAGE = "dev.pobi.shoppingprobe"
PROBE_APK = Path(__file__).resolve().parent.parent / "android-shop-probe" / "build" / "probe.apk"
MAX_PRICE = 99_999_999
MAX_ITEMS = 3
PRICE_LABEL = "화면 표시가"
WOW_LABEL = "와우회원 표시가"
NATIVE_DETAIL = "지정한 집 안드로이드에서 오늘 상품 구역의 상품명과 같은 카드에 표시된 가격을 읽었습니다."
PRIVATE = ("needs_user", "", "권한 또는 인증 화면이 열려 있습니다. 지정한 폰에서 직접 처리한 뒤 오늘 상품 화면으로 이동해 주세요.")
WAITING_TAB = "INSTRUMENTATION_RESULT: pobi_shop_status=waiting_tab\nINSTRUMENTATION_CODE: -1"

# Accept a short product label only. Deny account/order/contact data, control
# characters, links and extra price conditions in both manual and probe input.
_NAME = re.compile(r"[가-힣ㄱ-ㅎㅏ-ㅣA-Za-z0-9 ()\[\],.+&/%×·'’~_\-]{2,80}")
_PRIVATE = re.compile(
    r"(?:로그인|비밀번호|인증번호|주문번호|계좌|잔액|주민등록|카드번호|비밀코드|주소지|배송지|연락처|전화번호|수취인|받는사람|"
    r"님(?:의|을위한)|마이페이지|결제수단|고객명|성명|포인트잔액|머니잔액|쿠폰|회원가|와우할인|카드할인|"
    r"password|passcode|account|bankbalance|phonenumber|emailaddress|coupon|https?|www\.|\d원)", re.I)
_CONTACT = re.compile(
    r"\d{7,}|(?:\d[- ()./+]*){9,}|[a-z0-9]+\.[a-z]{2,}(?:\b|/)|"
    r"[가-힣]+(?:로|길|동)\s+\d{1,5}(?:번지|[-,\s]|$)", re.I)


def _validated_items(items):
    if type(items) is not list or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("상품은 1~3개만 입력해 주세요.")
    checked = []
    seen = set()
    for row in items:
        if type(row) is not dict or set(row) != {"name", "price"}:
            raise ValueError("상품명과 표시 가격을 입력해 주세요.")
        name, price = row["name"], row["price"]
        if (not isinstance(name, str) or not _NAME.fullmatch(name) or
                _PRIVATE.search(name.replace(" ", "")) or _CONTACT.search(name)):
            raise ValueError("개인 정보와 가격 조건을 제외한 상품명만 2~80자로 입력해 주세요.")
        name = " ".join(name.split())
        if len(name) < 2 or not re.search(r"[가-힣A-Za-z]", name):
            raise ValueError("상품명을 확인해 주세요.")
        if type(price) is not int or not 1 <= price <= MAX_PRICE:
            raise ValueError("표시 가격을 1~99,999,999원 사이의 정수로 입력해 주세요.")
        key = name.replace(" ", "").casefold()
        if key in seen:
            raise ValueError("같은 상품은 한 번만 입력해 주세요.")
        seen.add(key)
        checked.append((name, price))
    return checked


def _shop_title(place):
    if not isinstance(place, str) or place not in SHOP_NAMES:
        raise ValueError("지원하는 쇼핑 앱을 선택해 주세요.")
    return SHOP_NAMES[place] + " 오늘 상품"


def _result_text(place, items, source, price_label, *, search=False):
    title = SHOP_NAMES[place] + " 상품 검색" if search else _shop_title(place)
    return "\n".join([f"{title} · {source} · {price_label}",
                      *(f"{name} · {price:,}원" for name, price in _validated_items(items))])


def manual_shop_result(place, items):
    return _result_text(place, items, "사용자 확인", PRICE_LABEL)


def _valid_query(value):
    try:
        return isinstance(value, str) and validate_product_query(value) == value
    except ValueError:
        return False


def _search_detail(query):
    return f"지정한 집 안드로이드에서 ‘{query}’ 검색 결과의 상품명과 같은 카드에 표시된 가격을 읽었습니다."


def _native_result(place, items, *, wow=False, product_query=None):
    if wow and place != "coupang":
        raise ValueError("지원하지 않는 회원 가격입니다.")
    if product_query is not None and not _valid_query(product_query):
        raise ValueError("상품 검색어를 확인해 주세요.")
    text = _result_text(place, items, "집 안드로이드", WOW_LABEL if wow else PRICE_LABEL,
                        search=product_query is not None)
    return ("succeeded", text, _search_detail(product_query) if product_query is not None else NATIVE_DETAIL)


SEARCH_FORM = "상품 검색칸이나 검색 실행을 확인하지 못했습니다."
SEARCH_ROWS = "검색어와 일치하는 결과 구역에서 상품명과 표시 가격을 함께 확인하지 못했습니다."
SEARCH_PRIVATE = "인증·주문 또는 금융 화면이 열려 상품 검색을 중단했습니다."


def _android_guidance(place, reason, *, product_query=None):
    if product_query is not None:
        return ("needs_user", "", f"{reason} 지정한 집 안드로이드에서 {SHOP_NAMES[place]} 상품 검색 화면을 확인한 뒤 이어해 주세요.")
    target = "쿠팡의 골드박스 또는 오늘 상품" if place == "coupang" else "토스 쇼핑 탭의 오늘의 상품 또는 하루특가"
    return ("needs_user", "", f"{reason} 지정한 집 안드로이드에서 {target} 화면을 연 뒤 이어하거나, 상품명과 표시 가격을 직접 기록해 주세요.")


FOCUS = "현재 작업의 쇼핑 화면을 계속 확인할 수 없습니다."
OPEN = "쇼핑 앱을 여는 데 필요한 화면을 확인하지 못했습니다."
MISSING = "지정한 기기에서 쇼핑 앱을 열 수 없습니다."
NO_PROBE = "지정한 기기의 쇼핑 판독기를 확인할 수 없습니다."
NO_ROWS = "오늘 상품 구역에서 상품명과 가격을 함께 확인하지 못했습니다."
TOSS_TAB = "집 안드로이드에서 토스 쇼핑 탭이 선택된 화면을 확인하지 못했습니다."


def ios_shop_handoff(place, code=None):
    reasons = {
        "setup": "맥의 iPhone 미러링 최초 설정이 열려 있습니다.",
        "connection_failed": "맥이 미러링 대상으로 선택한 아이폰에 연결하지 못했습니다.",
        "unbound": "맥의 미러링 창에서 대상 아이폰과 쇼핑 앱을 식별할 수 없습니다.",
    }
    if code == "usb_opened" and place == "coupang":
        reason = "지정한 보조 아이폰에 쿠팡 골드박스 링크를 보냈고 쿠팡의 실행 응답을 받았습니다."
    elif code in ios_shop_usb.REASONS:
        app = "쿠팡" if place == "coupang" else "토스"
        reason = ios_shop_usb.REASONS[code].format(app=app)
    else:
        reason = reasons.get(code, ex.IOS_AX_REASONS.get(code, "아이폰 자동 가격 판독은 지원 대기 중입니다."))
    section = "쿠팡의 오늘 상품" if place == "coupang" else "토스 쇼핑 탭의 오늘 상품"
    return ("needs_user", "", f"{reason} 지정한 보조 아이폰에서 {section}을 확인하고 상품명과 표시 가격을 포비에 기록해 주세요.")


def is_shop_outcome(kind, place, state, result, detail, *, product_query=None):
    """Only the trusted native worker may attest to reading a device."""
    if kind not in SHOP_KINDS or not isinstance(place, str) or place not in SHOP_NAMES:
        return False
    search = product_query is not None
    if search and (kind != "android_shop" or not _valid_query(product_query)):
        return False
    if state != "succeeded":
        normalized = (state, "" if result is None else result, detail)
        if normalized == ex.STALE:
            return True
        if kind == "ios_shop":
            return any(normalized == ios_shop_handoff(place, code) for code in (None, *ex.IOS_AX_REASONS, *ios_shop_usb.REASONS))
        reasons = [FOCUS, OPEN, MISSING, NO_PROBE]
        reasons.extend((SEARCH_FORM, SEARCH_ROWS, SEARCH_PRIVATE) if search else (NO_ROWS,))
        if place == "toss":
            reasons.append(TOSS_TAB)
        guidance = (_android_guidance(place, why, product_query=product_query) for why in reasons)
        return normalized in (ex.DEVICE_WAIT, ex.ANDROID_HANDOFF, *guidance) or (not search and normalized == PRIVATE)
    expected_detail = _search_detail(product_query) if search else NATIVE_DETAIL
    if kind != "android_shop" or detail != expected_detail or not isinstance(result, str) or len(result) > 480:
        return False
    lines = result.split("\n")
    if not 2 <= len(lines) <= MAX_ITEMS + 1:
        return False
    items = []
    for line in lines[1:]:
        name, delim, price = line.rpartition(" · ")
        if not delim or not re.fullmatch(r"[1-9][0-9]{0,2}(?:,[0-9]{3}){0,2}원", price):
            return False
        items.append({"name": name, "price": int(price[:-1].replace(",", ""))})
    try:
        return (state, result, detail) == _native_result(place, items, wow=lines[0].endswith(" · " + WOW_LABEL), product_query=product_query)
    except ValueError:
        return False


def _probe_matches(call):
    # Run only the workspace-built probe. A package with the same identifier
    # may have been installed before Pobi was paired to this phone.
    if not PROBE_APK.is_file():
        return False
    listing = call("shell", "pm", "path", "--user", "0", PROBE_PACKAGE).strip()
    match = re.fullmatch(r"package:(/data/app/(?:[~A-Za-z0-9_=.+-]+/)*dev\.pobi\.shoppingprobe-[A-Za-z0-9_=+-]+/base\.apk)", listing)
    if not match:
        return False
    path = match[1]
    checksum = call("shell", "sha256sum", path).strip()
    with PROBE_APK.open("rb") as apk:
        digest = hashlib.file_digest(apk, "sha256").hexdigest()
    return len(checksum.splitlines()) == 1 and checksum.split() == [digest, path]


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("duplicate probe key")
    return obj


def _probe_result(place, reply, *, product_query=None):
    # Extra status lines, multiple payloads, unknown keys, unbounded text, and
    # unsuccessful instrumentation are all ambiguous and never enter the ledger.
    if not isinstance(reply, str) or len(reply) > 4096:
        raise ValueError("invalid probe output")
    match = re.fullmatch(r"INSTRUMENTATION_RESULT: pobi_shop=([A-Za-z0-9_-]{1,3072}={0,2})\r?\nINSTRUMENTATION_CODE: -1\s*", reply)
    if not match:
        raise ValueError("unconfirmed probe")
    encoded = match[1]
    payload = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_keys)
    keys = {"shop", "items"}
    if product_query is not None:
        keys.add("product_query")
    if (type(data) is not dict or set(data) not in (keys, keys | {"price_condition"}) or
            data.get("product_query") != product_query or
            data["shop"] != place or ("price_condition" in data and data["price_condition"] != "wow")):
        raise ValueError("invalid shop evidence")
    return _native_result(place, data["items"], wow="price_condition" in data, product_query=product_query)


def _launch_shop(place, call, ready, original, *, product_query=None):
    package = PACKAGES[place]
    links = SHOPS[place].android_links
    if links and product_query is None:
        intents = [("-a", "android.intent.action.VIEW", "-p", package, "-d", shlex.quote(url))
                   for url in links]
    else:
        intents = [("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", "-p", package)]
    try:
        for intent in intents:
            resolved = call("shell", "cmd", "package", "resolve-activity", "--brief", "--user", "0", *intent)
            if ready() != original:
                return _android_guidance(place, FOCUS, product_query=product_query)
            lines = resolved.strip().splitlines()
            if lines and ex._component(lines[-1]).partition("/")[0] == package:
                break
        else:
            return _android_guidance(place, MISSING, product_query=product_query)
        started = call("shell", "am", "start", "-W", "--user", "0", "--display", "0", *intent)
        if not re.search(r"(?m)^Status: ok\s*$", started):
            return _android_guidance(place, MISSING, product_query=product_query)
    except subprocess.CalledProcessError:
        ready()  # Report a disconnected device separately from a missing handler.
        return _android_guidance(place, MISSING, product_query=product_query)
    return None


def _on_previous_comparison_screen(task, call, ready, active):
    # A completed sibling is historical evidence. Check the public results or shelf again
    # before moving the same phone away from its current foreground activity.
    if (task.get("comparison_previous_shop") != "coupang" or task.get("place") != "toss"
            or active.partition("/")[0] != PACKAGES["coupang"]):
        return False
    try:
        if not _probe_matches(call) or ready() != active:
            return False
        query = task.get("product_query")
        if query is not None:
            reply = _search_probe(call, "coupang", query, "read")
        else:
            reply = call("shell", "am", "instrument", "--user", "0", "-w", "-e", "shop", "coupang",
                         PROBE_PACKAGE + "/.ShopProbe")
        _probe_result("coupang", reply, product_query=query)
    except (ex.COMMAND_ERRORS + (RecursionError,)):
        return False
    return ready() == active


def _search_probe(call, place, query, step):
    token = base64.urlsafe_b64encode(query.encode("utf-8")).decode("ascii").rstrip("=")
    return call("shell", "am", "instrument", "--user", "0", "-w", "-e", "shop", place,
                "-e", "search_step", step, "-e", "query64", token, PROBE_PACKAGE + "/.ShopProbe")


def _search_shop(place, query, call, ready, active, report):
    package = PACKAGES[place]

    def pause(reason):
        return _android_guidance(place, reason, product_query=query)

    def status(reply):
        match = re.fullmatch(r"INSTRUMENTATION_RESULT: pobi_shop_status=(search_[a-z_]+)\r?\nINSTRUMENTATION_CODE: -1\s*", reply)
        return match[1] if match else None

    # Each command performs at most one semantic action. A revoked lease, locked
    # device or unexpected foreground stops before another command can act.
    for step, expected in (("open", "search_form"), ("type", "search_typed"),
                           ("verify", "search_verified"), ("submit", "search_submitted"), ("read", None)):
        for attempt in range(4):
            if ready() != active:
                return pause(FOCUS)
            try:
                reply = _search_probe(call, place, query, step)
            except ex.COMMAND_ERRORS:
                ready()
                return pause(NO_PROBE)
            observed = status(reply)
            after = ready()
            moved_by_action = observed in ("search_tab_opened", "search_opened", "search_submitted")
            if after != active and not (moved_by_action and after.partition("/")[0] == package):
                return pause(FOCUS)
            active = after
            if observed == "search_private":
                return pause(SEARCH_PRIVATE)
            if step == "read":
                try:
                    return _probe_result(place, reply, product_query=query)
                except (ValueError, RecursionError):
                    if observed != "search_loading" or attempt == 3:
                        return pause(SEARCH_ROWS)
            elif observed == expected or (step in ("open", "open_after_tab") and observed == "search_opened"):
                if step == "verify":
                    report("query_verified")
                elif step == "submit":
                    report("submitted")
                break
            elif observed == "search_tab_opened" and step == "open":
                # After the first tab click, this step may only open the search
                # form. Never click a second tab if navigation did not succeed.
                step = "open_after_tab"
            elif observed != "search_loading":
                return pause(SEARCH_FORM)
            if attempt == 3:
                return pause(SEARCH_FORM)
            time.sleep(0.4)
    return pause(SEARCH_ROWS)


def _android_shop(task, place, check, report):
    package = PACKAGES[place]
    query = task.get("product_query")

    def pause(reason):
        return _android_guidance(place, reason, product_query=query)

    call, ready = ex._android_channel(check, busy=pause(OPEN), private=pause(SEARCH_PRIVATE) if query else PRIVATE)
    active = ready()
    if active.partition("/")[0] != package:
        version = task.get("version")
        if type(version) is int and ex._mark_android_handoff(call, ready, active, task.get("id"), version + 1):
            return ex.ANDROID_HANDOFF
        home = call("shell", "cmd", "package", "resolve-activity", "--brief", "--user", "0",
                    "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME").strip().splitlines()
        at_home = bool(active and home and active == ex._component(home[-1]))
        if not at_home and not _on_previous_comparison_screen(task, call, ready, active):
            return pause(OPEN)
        paused = _launch_shop(place, call, ready, active, product_query=query)
        if paused:
            return paused
        active = ready()
        if active.partition("/")[0] != package:
            return pause(FOCUS)
    if query is not None:
        report("foreground")
    try:
        if not _probe_matches(call):
            return pause(NO_PROBE)
    except ex.COMMAND_ERRORS:
        ready()
        return pause(NO_PROBE)
    if query is not None:
        return _search_shop(place, query, call, ready, active, report)
    deadline = time.monotonic() + 20
    for attempt in range(5):
        if ready() != active:
            return _android_guidance(place, FOCUS)
        options = ("-e", "enter_shop", "1") if place == "toss" and attempt == 0 else ()
        try:
            reply = call("shell", "am", "instrument", "--user", "0", "-w", "-e", "shop", place,
                         *options, PROBE_PACKAGE + "/.ShopProbe")
        except ex.COMMAND_ERRORS:
            ready()
            return _android_guidance(place, NO_PROBE)
        waiting_tab = place == "toss" and reply.replace("\r\n", "\n").strip() == WAITING_TAB
        after = ready()
        if after != active and not (waiting_tab and after.partition("/")[0] == package):
            return _android_guidance(place, FOCUS)
        if not waiting_tab:
            try:
                return _probe_result(place, reply)
            except (ValueError, RecursionError):
                return _android_guidance(place, NO_ROWS)
        # The on-device reader saw a navigation tab, but the owner has not
        # selected it yet. No other contents from that screen were requested.
        if attempt == 4 or time.monotonic() + 4 >= deadline:
            break
        time.sleep(4)
        active = ready()
        if active.partition("/")[0] != package:
            return _android_guidance(place, FOCUS)
    return _android_guidance(place, TOSS_TAB)


def execute_shop(task, check, *, report_progress=None):
    kind, place = task.get("kind"), task.get("place")
    if kind not in SHOP_KINDS or not isinstance(place, str) or place not in SHOP_NAMES:
        return ("failed", "", "지원하는 쇼핑 조회를 선택해 주세요.")
    if "product_query" in task and task["product_query"] is not None and (
            kind != "android_shop" or not _valid_query(task["product_query"])):
        return ("failed", "", "상품 검색어를 확인해 주세요.")

    def report(stage):
        if report_progress is None:
            return
        ex._current(check)
        try:
            accepted = report_progress(stage)
        except Exception:
            # Losing the progress channel must not leave a worker acting on the phone.
            raise ex.Halt(ex.STALE) from None
        if accepted is False:
            raise ex.Halt(ex.STALE)
        ex._current(check)

    try:
        ex._current(check)
        if kind == "ios_shop":
            code = None
            if "POBI_IOS_USB_SHA256" in os.environ:
                code = ios_shop_usb.launch_shop(place, os.environ["POBI_IOS_USB_SHA256"], check)
            elif os.environ.get("POBI_IOS_AX_PROBE") == "1":
                code = ex._ios_probe(check)
            outcome = ios_shop_handoff(place, code)
        else:
            outcome = _android_shop(task, place, check, report)
        ex._current(check)
        return outcome
    except ex.Halt as stop:
        return stop.outcome
    except ex.COMMAND_ERRORS:
        return ex.DEVICE_WAIT if check() else ex.STALE
