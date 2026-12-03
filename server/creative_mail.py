"""Private artwork inbox and owner-reviewed Apple Mail drafts. Never sends mail."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import tempfile
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from ledger import LedgerError
from repurchase_store import prepare_private_file

# Date-only announcement. These instants bound the KST dates, not an advertised closing hour.
_MIME_NOTICE = "https://www.mimefestival.com/library/contestView?no=1249"
_MIME_FIRST_DAY = datetime(2026, 11, 10, 15, tzinfo=UTC)
_MIME_LAST_DAY = datetime(2026, 12, 3, 15, tzinfo=UTC)
_MIME_AFTER = datetime(2026, 12, 4, 15, tzinfo=UTC)

_FORMATS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".pdf",
    ".ai",
    ".psd",
    ".svg",
    ".zip",
    ".hwp",
    ".hwpx",
    ".doc",
    ".docx",
    ".pptx",
    ".webp",
}
_LIMIT = 25 * 1024 * 1024
_MAIL_SCRIPT = """
on run argv
    set targetAddress to item 1 of argv
    set mailSubject to item 2 of argv
    set mailBody to item 3 of argv
    set attachedFiles to {}
    repeat with n from 4 to count of argv
        set end of attachedFiles to ((POSIX file (item n of argv)) as alias)
    end repeat
    tell application "Mail"
        set outgoing to make new outgoing message with properties {subject:mailSubject, content:mailBody & return, visible:false}
        tell outgoing
            make new to recipient at end of to recipients with properties {address:targetAddress}
            repeat with attachedFile in attachedFiles
                tell content to make new attachment with properties {file name:(contents of attachedFile)} at after last paragraph
            end repeat
            if (count of attachments of content) is not (count of attachedFiles) then error "Attachment count mismatch"
            save
            set visible to true
        end tell
        activate
    end tell
end run
"""


def _open_mail(payload, paths):
    subprocess.run(
        [
            "/usr/bin/osascript",
            "-",
            payload["recipient"],
            payload["subject"],
            payload["message"],
            *map(str, paths),
        ],
        input=_MAIL_SCRIPT,
        text=True,
        capture_output=True,
        timeout=60,
        check=True,
    )


def _short(value, limit, *, empty=False, multiline=False):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or (not empty and not value.strip())
    ):
        raise LedgerError(400, "공고 정보와 제출 내용을 다시 확인해 주세요.")
    if not all(c.isprintable() or (multiline and c == "\n") for c in value):
        raise LedgerError(400, "제출 내용에 읽을 수 없는 문자가 있어요.")
    return value.strip()


def _parts(body):
    payload = {
        key: _short(
            body.get(key),
            size,
            empty=key == "required_docs",
            multiline=key == "message",
        )
        for key, size in (
            ("organizer", 120),
            ("notice", 1500),
            ("recipient", 254),
            ("subject", 200),
            ("message", 4000),
            ("closes_at", 48),
            ("required_docs", 300),
        )
    }
    mime = payload["notice"] == _MIME_NOTICE
    if mime:
        subject = re.fullmatch(
            r"\[2027_춘천마임축제_메인포스터_([^\[\]]{1,80})\]", payload["subject"]
        )
        if (
            body.get("eligible") is not True
            or type(body.get("deadline_confirmed")) is not bool
            or payload["organizer"] != "(사)춘천마임축제"
            or payload["recipient"] != "pr@mimefestival.com"
            or payload["closes_at"] != "2026-12-04"
            or not payload["required_docs"]
            or not subject
            or subject[1].strip() in ("", "참가자명")
        ):
            raise LedgerError(
                400,
                "춘천마임축제 공고의 접수처와 마감, 참가자명, 직접 창작한 작품과 지원 자격을 확인해 주세요.",
            )
        payload.update(eligible=True, deadline_confirmed=body["deadline_confirmed"])
    try:
        url = urlsplit(payload["notice"])
        valid_notice = (
            url.scheme == "https"
            and url.hostname
            and "." in url.hostname
            and url.username is None
            and url.port in (None, 443)
            and not url.fragment
            and not re.search(r"[\s\\]", payload["notice"])
            and url.path not in ("", "/")
        )
        closes = _MIME_AFTER if mime else datetime.fromisoformat(payload["closes_at"])
        if closes.tzinfo is None or not valid_notice:
            raise ValueError()
    except (ValueError, OverflowError):
        raise LedgerError(
            400, "공식 공고 상세 주소와 시간대 있는 마감을 확인해 주세요."
        ) from None
    if not re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
        payload["recipient"],
    ):
        raise LedgerError(400, "공고에 적힌 메일 주소 하나를 입력해 주세요.")
    if body.get("verified") is not True or set(body) != {
        *payload,
        "files",
        "verified",
        "request_id",
    }:
        raise LedgerError(
            400, "공식 공고의 주최자·접수처·마감·필수 서류 확인이 필요해요."
        )
    files = body["files"]
    if (
        not isinstance(files, list)
        or not 1 <= len(files) <= 12
        or not all(
            isinstance(f, dict)
            and set(f) == {"name", "version", "role"}
            and _eligible_name(f["name"])
            and isinstance(f["version"], str)
            and re.fullmatch(r"[a-f0-9]{64}", f["version"])
            and f["role"] in ("artwork", "document")
            for f in files
        )
    ):
        raise LedgerError(400, "맥 제출 폴더에서 작품과 서류를 다시 선택해 주세요.")
    roles = {f["role"] for f in files}
    if (
        len({f["name"] for f in files}) != len(files)
        or "artwork" not in roles
        or (payload["required_docs"] and "document" not in roles)
    ):
        raise LedgerError(400, "최종 작품과 공고가 요구한 서류를 각각 선택해 주세요.")
    key = body.get("request_id")
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{48}", key):
        raise LedgerError(400, "초안 요청을 다시 시작해 주세요.")
    return payload | {"files": files}, closes, key


def _eligible_name(name):
    return (
        isinstance(name, str)
        and 0 < len(name) <= 240
        and name.isprintable()
        and not name.startswith(".")
        and "/" not in name
        and "\\" not in name
        and Path(name).suffix.lower() in _FORMATS
    )


def _version(info):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or not 0 < info.st_size <= _LIMIT
    ):
        return None
    return hashlib.sha256(
        str(
            (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        ).encode()
    ).hexdigest()


class CreativeMail:
    def __init__(self, path, *, composer=_open_mail, clock=None):
        self.path = Path(path)
        self.inbox = self.path.with_name("creative-inbox")
        self.composer = composer
        self.clock = clock or (lambda: datetime.now(UTC))
        prepare_private_file(self.path)
        self.inbox.mkdir(mode=0o700, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS creative (
                id TEXT NOT NULL, device TEXT NOT NULL, spec TEXT NOT NULL, entry TEXT NOT NULL,
                PRIMARY KEY(id, device), UNIQUE(device, spec))""")

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @contextmanager
    def _folder(self):
        try:
            fd = os.open(self.inbox, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            raise LedgerError(409, "맥의 개인 제출 폴더를 확인해 주세요.") from None
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise LedgerError(
                    409,
                    "맥 제출 폴더의 접근 권한을 소유자 전용(0700)으로 설정해 주세요.",
                )
            yield fd
        finally:
            os.close(fd)

    def _files(self):
        result = []
        with self._folder() as folder:
            for name in sorted(os.listdir(folder)):
                if _eligible_name(name):
                    try:
                        version = _version(
                            os.stat(name, dir_fd=folder, follow_symlinks=False)
                        )
                    except FileNotFoundError:
                        continue
                    if version:
                        result.append({"name": name, "version": version})
        return result

    def _snapshot(self, files, destination):
        paths = []
        total = 0
        with self._folder() as folder:
            for file in files:
                name, version = file["name"], file["version"]
                try:
                    fd = os.open(
                        name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder
                    )
                    with os.fdopen(fd, "rb") as source:
                        before = os.fstat(fd)
                        if (
                            _version(before) != version
                            or before.st_size + total > _LIMIT
                        ):
                            raise ValueError()
                        data = source.read(before.st_size + 1)
                        if (
                            len(data) != before.st_size
                            or _version(os.fstat(fd)) != version
                        ):
                            raise ValueError()
                    target = destination / name
                    with target.open("xb") as output:
                        output.write(data)
                    total += len(data)
                    paths.append(target)
                except (OSError, ValueError):
                    raise LedgerError(
                        409,
                        "첨부가 바뀌었거나 총 25MB를 넘었어요. 목록을 새로 읽고 다시 선택해 주세요.",
                    ) from None
        return paths

    def run(self, action, body, device):
        if action == "list" and not body:
            with self._db() as db:
                entries = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT entry FROM creative WHERE device=? ORDER BY rowid DESC",
                        (device,),
                    )
                ]
            return {
                "files": self._files(),
                "entries": entries,
                "inbox": str(self.inbox),
            }
        if action == "record":
            return self._record(body, device)
        if action != "compose":
            raise LedgerError(404, "작품 제출 작업을 찾을 수 없어요.")
        payload, closes, key = _parts(body)
        spec = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with tempfile.TemporaryDirectory(
            dir=self.path.parent, prefix="creative-"
        ) as tmp:
            with self._db() as db:
                existing = db.execute(
                    "SELECT id,spec,entry FROM creative WHERE device=? AND (id=? OR spec=?)",
                    (device, key, spec),
                ).fetchall()
                if any(row[1] != spec for row in existing):
                    raise LedgerError(409, "같은 요청 번호의 제출 내용이 달라졌어요.")
                if existing:
                    return json.loads(existing[0][2])
                now = self.clock()
                if payload["notice"] == _MIME_NOTICE and (
                    now < _MIME_FIRST_DAY
                    or (
                        _MIME_LAST_DAY <= now < _MIME_AFTER
                        and not payload["deadline_confirmed"]
                    )
                ):
                    raise LedgerError(
                        409,
                        "공고에 마감 시각이 없어요. 마감일에는 주최 측이 아직 접수 중인지 확인해 주세요.",
                    )
                if closes <= now:
                    raise LedgerError(409, "입력한 접수 마감이 지났어요.")
                paths = self._snapshot(payload["files"], Path(tmp))
                entry = dict(
                    payload,
                    id=key,
                    state="check_mail",
                    created_at=datetime.now(UTC).isoformat(),
                )
                db.execute(
                    "INSERT INTO creative VALUES(?,?,?,?)",
                    (key, device, spec, json.dumps(entry)),
                )
            try:
                self.composer(payload, paths)
            except (OSError, subprocess.SubprocessError):
                return entry
            with self._db() as db:
                row = db.execute(
                    "SELECT entry FROM creative WHERE device=? AND id=?", (device, key)
                ).fetchone()
                entry = json.loads(row[0])
                if entry["state"] == "check_mail":
                    entry["state"] = "draft"
                    db.execute(
                        "UPDATE creative SET entry=? WHERE id=? AND device=?",
                        (json.dumps(entry), key, device),
                    )
                return entry

    def _record(self, body, device):
        if set(body) != {"id", "state", "evidence"} or not isinstance(
            body.get("id"), str
        ):
            raise LedgerError(400, "기록할 작품을 선택해 주세요.")
        state = body.get("state")
        evidence = _short(body.get("evidence"), 300)
        with self._db() as db:
            row = db.execute(
                "SELECT entry FROM creative WHERE id=? AND device=?",
                (body["id"], device),
            ).fetchone()
            if not row:
                raise LedgerError(404, "이 기기의 작품 기록을 찾을 수 없어요.")
            entry = json.loads(row[0])
            if state not in ("sent", "received"):
                raise LedgerError(400, "확인한 발송 또는 접수 상태를 선택해 주세요.")
            field = "sent_evidence" if state == "sent" else "receipt_evidence"
            if entry.get(field) == evidence:
                return entry
            if not (
                (state == "sent" and entry["state"] in ("draft", "check_mail"))
                or (state == "received" and entry["state"] == "sent")
            ):
                raise LedgerError(409, "최근 발송·접수 상태를 다시 확인해 주세요.")
            entry.update(
                state=state,
                **{field: evidence, state + "_at": datetime.now(UTC).isoformat()},
            )
            db.execute(
                "UPDATE creative SET entry=? WHERE id=? AND device=?",
                (json.dumps(entry), entry["id"], device),
            )
            return entry
