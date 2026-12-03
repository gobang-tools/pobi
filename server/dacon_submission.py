"""Owner-reviewed DACON submissions through the published DACON Python SDK."""

import errno
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from ledger import LedgerError

FILE_LIMIT = 100 * 1024**2  # Official normal-file limit, in bytes.
CODE_LIMIT = (
    10 * 1024**3
)  # Local staging limit. DACON validates each contest's own cap.
CHUNK = 1024**2
UNCERTAIN = "데이콘 접수 여부를 확인할 수 없어요. 공식 제출 내역을 확인해 주세요. 자동으로 다시 보내지 않아요."
COLUMNS = "id,contest_id,team,kind,filename,size,sha256,state,detail,created_at"


class SetupRequired(Exception):
    """The worker could not load the SDK; no transmission took place."""


def read_token():
    token = os.environ.get("POBI_DACON_TOKEN")
    if not token and sys.platform == "darwin":
        try:
            from keyring.backends.macOS import Keyring
            from keyring.errors import KeyringError
        except ImportError:
            return None
        try:
            token = Keyring().get_password("Pobi DACON", "submission")
        except (KeyringError, OSError):
            token = None
    return token


# The SDK calls input() before a code upload, patches requests.Session in that
# process, and can print raw exceptions. Run one isolated interpreter per consent.
# Only the owner's one-shot affirmative input and our local result leave the pipe.
_WORKER = """
import contextlib, importlib.metadata, json, os, sys
request = json.loads(sys.stdin.readline())
with open(os.devnull, 'w') as quiet, contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
    try:
        if importlib.metadata.version('dacon_submit_api') != '0.2.2':
            raise ImportError()
        from dacon_submit_api import dacon_submit_api as sdk
    except Exception:
        sys.exit(78)
    # SDK 0.2.2's final decoders ignore HTTP status. The code decoder also labels
    # every unfamiliar organizer message a rejection, even after a full upload.
    def require_receipt(decoder, known_messages):
        def decode(response, *args):
            if not 200 <= response.status_code < 300:
                return None
            payload = response.json()
            if not isinstance(payload, dict) or payload.get('message') not in known_messages:
                return None
            return decoder(response, *args)
        return decode
    outcomes = ('ok', 'day_max_count', 'over_max_count')
    sdk.decode_submission_response = require_receipt(sdk.decode_submission_response, (*outcomes, 'wrong'))
    sdk.decode_code_submission_response = require_receipt(sdk.decode_code_submission_response, outcomes)
    fn = sdk.post_submission_file if request['kind'] == 'file' else sdk.post_code_submission_file
    result = fn(request['path'], request['token'], request['contest_id'], request['team'], '')
if isinstance(result, dict):
    detail = result.get('detail')
    if not isinstance(detail, str) or not detail.strip() or detail.startswith('exception occurs.'):
        result = None
    else:
        # Never relay or store remote text which might contain private data.
        result = {'isSubmitted': result.get('isSubmitted'), 'detail': 'DACON'}
print(json.dumps(result))
"""


def sdk_transport(review, path, token):
    request = {key: review[key] for key in ("contest_id", "team", "kind")}
    request.update(path=str(path), token=token)
    worker = subprocess.run(
        [sys.executable, "-I", "-c", _WORKER],
        input=json.dumps(request) + "\ny\n",
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=900,
        check=False,
        env={
            key: os.environ[key]
            for key in ("HOME", "LANG", "TMPDIR", "SYSTEMROOT")
            if key in os.environ
        },
    )
    if worker.returncode == 78:
        raise SetupRequired()
    if worker.returncode:
        return None
    return json.loads(worker.stdout)


def _private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError("데이콘 저장 폴더의 소유자와 권한(0700)을 확인해 주세요.")


def _valid_name(name):
    return (
        isinstance(name, str)
        and name.isprintable()
        and 0 < len(os.fsencode(name)) <= 240
        and name == name.strip()
        and not name.startswith(".")
        and "/" not in name
        and "\\" not in name
    )


def _safe_file(info):
    return (
        stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
    )


@contextmanager
def _inbox_fd(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        raise LedgerError(409, "맥의 데이콘 받은 파일 폴더를 확인해 주세요.") from None
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise LedgerError(
                409, "맥의 데이콘 받은 파일 폴더 권한(0700)을 확인해 주세요."
            )
        yield fd
    finally:
        os.close(fd)


def _copy_hash(source, limit, target=None):
    digest = hashlib.sha256()
    size = 0
    while block := source.read(CHUNK):
        size += len(block)
        if size > limit:
            raise LedgerError(413, "제출 파일이 허용 크기를 넘었어요.")
        digest.update(block)
        if target is not None:
            target.write(block)
    if size == 0:
        raise LedgerError(400, "빈 파일은 제출할 수 없어요.")
    return size, digest.hexdigest()


class DaconSubmissions:
    def __init__(self, state_dir, *, transport=None, token_reader=None):
        self.root = Path(state_dir).absolute()
        self.inbox = self.root / "inbox"
        self.snapshots = self.root / "reviews"
        for path in (self.root, self.inbox, self.snapshots):
            _private_dir(path)
        self.path = self.root / "submissions.sqlite"
        fd = os.open(
            self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
        )
        try:
            if not _safe_file(os.fstat(fd)):
                raise PermissionError(
                    "데이콘 제출 내역 파일의 소유자와 권한을 확인해 주세요."
                )
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        self.transport = transport or sdk_transport
        self.token_reader = token_reader or read_token
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS submissions (
                id TEXT PRIMARY KEY, device TEXT NOT NULL, contest_id TEXT NOT NULL, team TEXT NOT NULL,
                kind TEXT NOT NULL, filename TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                state TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL)""")
            db.execute(
                "CREATE INDEX IF NOT EXISTS by_file ON submissions(contest_id,team,kind,sha256)"
            )

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def recover(self):
        # Called only by the newly elected service process, before accepting requests.
        with self._db() as db:
            db.execute(
                "UPDATE submissions SET state='uncertain', detail=? WHERE state='sending'",
                (UNCERTAIN,),
            )
            finished = db.execute(
                "SELECT id,filename FROM submissions WHERE state IN ('uncertain','submitted','rejected')"
            ).fetchall()
        for row in finished:
            self._discard_snapshot(row["id"], row["filename"])

    def run(self, action, body, device):
        required = {
            "files": set(),
            "history": set(),
            "prepare": {"contest_id", "team", "kind", "filename"},
            "submit": {"id", "sha256", "approved"},
        }
        if action not in required:
            raise LedgerError(404, "데이콘 요청을 찾을 수 없어요.")
        if not isinstance(body, dict) or set(body) != required[action]:
            raise LedgerError(400, "데이콘 요청 항목을 확인해 주세요.")
        if action == "files":
            return self.files()
        if action == "history":
            with self._db() as db:
                rows = db.execute(
                    f"SELECT {COLUMNS} FROM submissions WHERE device=? ORDER BY rowid DESC",
                    (device,),
                )
                return {"submissions": [dict(row) for row in rows]}
        if action == "prepare":
            return self.prepare(body, device)
        return self.submit(body, device)

    def files(self):
        files = []
        with _inbox_fd(self.inbox) as fd:
            for name in sorted(os.listdir(fd)):
                if not _valid_name(name):
                    continue
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if _safe_file(info) and 0 < info.st_size <= CODE_LIMIT:
                    files.append({"name": name, "size": info.st_size})
        return {
            "files": files,
            "inbox_path": str(self.inbox),
            "max_bytes": CODE_LIMIT,
            "max_file_bytes": FILE_LIMIT,
        }

    def _snapshot(self, name, dest, limit):
        with _inbox_fd(self.inbox) as folder:
            try:
                fd = os.open(
                    name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder
                )
            except OSError:
                raise LedgerError(
                    400, "맥의 받은 파일 목록에서 제출 파일을 골라 주세요."
                ) from None
            try:
                info = os.fstat(fd)
                if not _safe_file(info):
                    raise LedgerError(
                        400, "맥의 받은 파일 폴더에 일반 파일을 복사해 주세요."
                    )
                if info.st_size > limit:
                    raise LedgerError(413, "제출 파일이 허용 크기를 넘었어요.")
                with (
                    os.fdopen(fd, "rb", closefd=False) as source,
                    dest.open("xb") as target,
                ):
                    result = _copy_hash(source, limit, target)
                    target.flush()
                    os.fsync(target.fileno())
                    os.fchmod(target.fileno(), 0o400)
                after = os.fstat(fd)
                if (info.st_mtime_ns, info.st_size) != (
                    after.st_mtime_ns,
                    after.st_size,
                ):
                    raise LedgerError(
                        409,
                        "파일이 복사 도중 바뀌었어요. 저장이 끝난 뒤 다시 골라 주세요.",
                    )
                return result
            finally:
                os.close(fd)

    def prepare(self, body, device):
        contest = body.get("contest_id")
        team = body.get("team")
        kind = body.get("kind")
        name = body.get("filename")
        if not isinstance(contest, str) or not re.fullmatch(
            r"[1-9][0-9]{0,11}", contest
        ):
            raise LedgerError(
                400, "공식 대회 주소에 있는 숫자 대회 ID를 입력해 주세요."
            )
        if (
            not isinstance(team, str)
            or not 0 < len(team) <= 100
            or not team.isprintable()
            or team != team.strip()
        ):
            raise LedgerError(400, "데이콘 팀 탭에 표시된 팀 이름을 입력해 주세요.")
        if kind not in ("file", "code") or not _valid_name(name):
            raise LedgerError(400, "제출 방식과 파일 이름을 확인해 주세요.")
        if kind == "code" and (
            len(name) > 30 or not re.fullmatch(r"[A-Za-z0-9._~-]+\.zip", name)
        ):
            raise LedgerError(
                400,
                "코드 제출은 영문·숫자·._~- 조합의 30자 이하 .zip 파일을 골라 주세요.",
            )
        limit = FILE_LIMIT if kind == "file" else CODE_LIMIT
        with tempfile.TemporaryDirectory(
            dir=self.snapshots, prefix=".preparing-"
        ) as stage:
            size, digest = self._snapshot(name, Path(stage) / name, limit)
            with self._db() as db:
                args = (device, contest, team, kind, name, digest)
                existing = db.execute(
                    f"""SELECT {COLUMNS} FROM submissions WHERE device=? AND contest_id=?
                    AND team=? AND kind=? AND filename=? AND sha256=? AND state!='rejected'""",
                    args,
                ).fetchone()
                if existing:
                    if existing["state"] == "prepared":
                        target = self.snapshots / existing["id"]
                        _private_dir(target)
                        (Path(stage) / name).replace(target / name)
                    return dict(existing)
                ident = secrets.token_hex(24)
                target = self.snapshots / ident
                target.mkdir(mode=0o700)
                try:
                    (Path(stage) / name).rename(target / name)
                    db.execute(
                        """INSERT INTO submissions VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            ident,
                            device,
                            contest,
                            team,
                            kind,
                            name,
                            size,
                            digest,
                            "prepared",
                            "대회·팀·제출 방식·파일을 확인한 뒤 한 번 제출할 수 있어요.",
                            datetime.now(UTC).isoformat(),
                        ),
                    )
                except BaseException:
                    (target / name).unlink(missing_ok=True)
                    target.rmdir()
                    raise
                return self._row(db, ident, device)

    @staticmethod
    def _row(db, ident, device):
        row = db.execute(
            f"SELECT {COLUMNS} FROM submissions WHERE id=? AND device=?",
            (ident, device),
        ).fetchone()
        if not row:
            raise LedgerError(404, "이 기기에서 준비한 제출 내역을 찾을 수 없어요.")
        return dict(row)

    def submit(self, body, device):
        ident = body.get("id")
        digest = body.get("sha256")
        if (
            body.get("approved") is not True
            or not isinstance(ident, str)
            or not re.fullmatch(r"[0-9a-f]{48}", ident)
            or not isinstance(digest, str)
        ):
            raise LedgerError(400, "검토한 파일과 대회에 대한 제출 승인이 필요해요.")
        with self._db() as db:
            row = self._row(db, ident, device)
            if row["sha256"] != digest:
                raise LedgerError(
                    409, "검토한 파일의 지문과 달라요. 제출 내용을 다시 확인해 주세요."
                )
            if row["state"] != "prepared":
                return row
        token = self.token_reader()
        if not token:
            raise LedgerError(
                503,
                "맥의 키체인(Pobi DACON / submission) 또는 POBI_DACON_TOKEN에 데이콘 토큰을 설정해 주세요.",
            )
        path = self.snapshots / ident / row["filename"]
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(path, flags), "rb") as source:
                if not _safe_file(os.fstat(source.fileno())):
                    raise ValueError()
                if _copy_hash(source, row["size"]) != (row["size"], digest):
                    raise ValueError()
        except (OSError, ValueError, LedgerError):
            with self._db() as db:
                current = self._row(db, ident, device)
                if current["state"] != "prepared":
                    return current
            raise LedgerError(
                409, "검토한 파일 사본을 확인할 수 없어 전송을 멈췄어요."
            ) from None
        with self._db() as db:
            current = self._row(db, ident, device)
            if current["state"] != "prepared":
                return current
            duplicate = db.execute(
                """SELECT 1 FROM submissions WHERE contest_id=? AND team=? AND kind=?
                AND sha256=? AND state IN ('sending','submitted','uncertain') LIMIT 1""",
                (row["contest_id"], row["team"], row["kind"], digest),
            ).fetchone()
            if duplicate:
                raise LedgerError(
                    409,
                    "같은 대회와 팀에 이 파일을 보낸 기록이 있어요. 데이콘 제출 내역을 확인해 주세요.",
                )
            db.execute(
                "UPDATE submissions SET state='sending',detail=? WHERE id=?",
                ("데이콘 접수 응답을 기다리고 있어요.", ident),
            )
        try:
            result = self.transport(row, path, token)
        except SetupRequired:
            with self._db() as db:
                db.execute(
                    "UPDATE submissions SET state='prepared',detail=? WHERE id=?",
                    (row["detail"], ident),
                )
            raise LedgerError(
                503, "맥 서비스에 공식 데이콘 제출 도구와 의존 패키지를 설치해 주세요."
            ) from None
        except Exception:  # noqa: BLE001 - any post-dispatch fault has an uncertain outcome.
            result = None
        state, detail = "uncertain", UNCERTAIN
        if isinstance(result, dict):
            if result.get("isSubmitted") is True:
                state, detail = (
                    "submitted",
                    "데이콘이 제출을 접수했어요. 채점 결과는 공식 대회 페이지에서 확인해 주세요.",
                )
            elif (
                result.get("isSubmitted") is False
                and isinstance(result.get("detail"), str)
                and result["detail"]
                and not result["detail"].startswith("exception occurs.")
            ):
                state, detail = (
                    "rejected",
                    "데이콘이 제출을 거절했어요. 팀·제출 형식·남은 횟수를 공식 페이지에서 확인해 주세요.",
                )
        with self._db() as db:
            db.execute(
                "UPDATE submissions SET state=?,detail=? WHERE id=?",
                (state, detail, ident),
            )
            current = self._row(db, ident, device)
        self._discard_snapshot(ident, row["filename"])
        return current

    def _discard_snapshot(self, ident, filename):
        # No caller-supplied paths: both components were recorded at review creation.
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            parent = os.open(self.snapshots, flags)
            try:
                folder = os.open(ident, flags, dir_fd=parent)
                try:
                    try:
                        os.unlink(filename, dir_fd=folder)
                    except FileNotFoundError:
                        pass
                finally:
                    os.close(folder)
                os.rmdir(ident, dir_fd=parent)
            finally:
                os.close(parent)
        except OSError as exc:
            if exc.errno not in (
                errno.ENOENT,
                errno.ENOTDIR,
                errno.ELOOP,
                errno.ENOTEMPTY,
            ):
                raise
