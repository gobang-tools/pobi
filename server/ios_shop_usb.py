"""Launch just the requested shop, on one explicitly pinned physical iPhone."""
import hashlib
import json
import os
import plistlib
import re
import uuid
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.parsers.expat import ExpatError

import executors as ex
from shop_catalog import SHOPS


BUNDLES = {key: shop.ios_bundle for key, shop in SHOPS.items()}
# Only these finite states can leave the host. Never emit device/plist/CLI text.
REASONS = {
    "usb_pin": "맥에서 보조 아이폰 지정값을 확인해 주세요.",
    "usb_missing": "지정한 보조 아이폰의 USB 연결을 확인해 주세요.",
    "usb_binding": "맥이 USB로 연결한 보조 아이폰을 개발 기기로 식별하지 못했습니다.",
    "usb_locked": "지정한 보조 아이폰에서 잠금을 풀고 이어해 주세요.",
    "usb_lock_unknown": "맥에서 보조 아이폰의 잠금 상태를 확인할 수 없습니다.",
    "usb_app": "지정한 보조 아이폰에서 요청한 쇼핑 앱의 설치를 확인하지 못했습니다.",
    "usb_launch": "지정한 보조 아이폰의 쇼핑 앱 실행 응답을 확인하지 못했습니다.",
    "usb_opened": "맥이 지정한 보조 아이폰에 {app} 앱 열기를 요청했고 실행 응답을 받았습니다.",
}
IOREG = ["/usr/sbin/ioreg", "-p", "IOUSB", "-a", "-l", "-w", "0"]


class _Stop(Exception):
    def __init__(self, code):
        self.code = code


def _udid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9-]{12,64}", value):
        return ""
    return value.lower().replace("-", "")


def _usb_serial(pin, run):
    try:
        nodes = plistlib.loads(run(IOREG).encode("utf-8"))
    except (plistlib.InvalidFileException, ValueError, TypeError, ExpatError):
        raise _Stop("usb_missing") from None
    if isinstance(nodes, dict):
        nodes = [nodes]
    if not isinstance(nodes, list):
        raise _Stop("usb_missing")
    pending, found = list(nodes), []
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            raise _Stop("usb_missing")
        children = node.get("IORegistryEntryChildren", [])
        if not isinstance(children, list):
            raise _Stop("usb_missing")
        pending.extend(children)
        if node.get("idVendor") != 1452 or node.get("USB Product Name") != "iPhone":
            continue
        serial = _udid(node.get("USB Serial Number"))
        if serial and hashlib.sha256(serial.encode("ascii")).hexdigest() == pin:
            found.append(serial)
    if len(found) != 1:
        raise _Stop("usb_missing")
    return found[0]


def _devicectl(run, command, *args):
    response = json.loads(run(["xcrun", "devicectl", *command, "--timeout", "8", "--json-output", "-", *args]))
    if not isinstance(response, dict) or not isinstance(response.get("info"), dict):
        raise ValueError("device command")
    result = response.get("result")
    if response["info"].get("outcome") != "success" or not isinstance(result, dict):
        raise ValueError("device command")
    return result


def _binding(pin, run):
    serial = _usb_serial(pin, run)
    # CoreDevice uses a hyphen after the first eight hex characters on recent
    # phones. Older UDIDs have forty uninterrupted characters.
    candidates = [serial] if len(serial) != 24 else [serial, serial[:8] + "-" + serial[8:]]
    predicate = " OR ".join("hardwareProperties.udid ==[c] '" + v + "'" for v in candidates)
    listing = _devicectl(run, ("list", "devices"), "--filter", predicate).get("devices")
    if not isinstance(listing, list) or len(listing) != 1 or not isinstance(listing[0], dict):
        raise _Stop("usb_binding")
    device = listing[0]
    hardware = device.get("hardwareProperties")
    connection = device.get("connectionProperties")
    if (not isinstance(hardware, dict) or _udid(hardware.get("udid")) != serial
            or not isinstance(connection, dict) or connection.get("transportType") != "wired"):
        raise _Stop("usb_binding")
    identifier = device.get("identifier")
    try:
        if str(uuid.UUID(identifier)) != identifier.lower():
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise _Stop("usb_binding") from None
    return identifier


def _bound_result(result, identifier):
    actual = result.get("deviceIdentifier")
    return isinstance(actual, str) and actual.lower() == identifier.lower()


def launch_shop(place, pin, check):
    if not re.fullmatch(r"[a-fA-F0-9]{64}", pin):
        return "usb_pin"
    pin = pin.lower()

    def run(argv):
        ex._current(check)
        if argv[0] == "xcrun":
            # Xcode propagates DEVICECTL_CHILD_* into the launched application.
            return ex._run(argv, env={k: v for k, v in os.environ.items() if not k.startswith("DEVICECTL_CHILD_")})
        return ex._run(argv)

    stage = "usb_binding"
    try:
        identifier = _binding(pin, run)
        stage = "usb_lock_unknown"
        lock = _devicectl(run, ("device", "info", "lockState"), "--device", identifier)
        if (not _bound_result(lock, identifier) or type(lock.get("passcodeRequired")) is not bool or
                type(lock.get("unlockedSinceBoot")) is not bool):
            return stage
        if lock["passcodeRequired"] or not lock["unlockedSinceBoot"]:
            return "usb_locked"
        bundle = BUNDLES[place]
        stage = "usb_app"
        listing = _devicectl(run, ("device", "info", "apps"), "--device", identifier,
                             "--include-default-apps", "--bundle-id", bundle)
        apps = listing.get("apps")
        if (not _bound_result(listing, identifier) or not isinstance(apps, list) or len(apps) != 1
                or not isinstance(apps[0], dict) or apps[0].get("bundleIdentifier") != bundle):
            return stage
        directory = _file_path(apps[0].get("url"))
        if directory is None or directory.suffix != ".app":
            return stage
        stage = "usb_binding"
        if _binding(pin, run) != identifier:
            return stage
        stage = "usb_launch"
        link = SHOPS[place].ios_link
        payload = ("--payload-url", link) if link else ()
        launched = _devicectl(run, ("device", "process", "launch"), "--device", identifier,
                              "--activate", *payload, bundle)
        if not _confirmed_launch(launched, identifier, directory):
            return stage
        stage = "usb_binding"
        if _binding(pin, run) != identifier:
            return stage
        ex._current(check)
        return "usb_opened"
    except _Stop as stop:
        return stop.code
    except (*ex.COMMAND_ERRORS, RecursionError):
        return stage


def _file_path(value):
    if not isinstance(value, str):
        return None
    url = urlsplit(value)
    if url.scheme != "file" or url.netloc or url.query or url.fragment:
        return None
    path = PurePosixPath(unquote(url.path))
    if not path.is_absolute() or ".." in path.parts:
        return None
    if path.parts[1:3] == ("private", "var"):
        path = PurePosixPath("/", *path.parts[2:])
    return path


def _confirmed_launch(result, identifier, directory):
    process = result.get("process")
    options = result.get("launchOptions")
    if (not _bound_result(result, identifier) or not isinstance(options, dict)
            or options.get("activatedWhenStarted") is not True or not isinstance(process, dict)
            or type(process.get("processIdentifier")) is not int or process["processIdentifier"] <= 0):
        return False
    executable = _file_path(process.get("executable"))
    return executable is not None and executable.parent == directory
