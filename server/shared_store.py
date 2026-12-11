"""Cross-process SQLite WAL helpers: 0600 files, no symlinks, WAL journal."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3

from ledger import LedgerError


def harden_wal_sidecars(path: Path | str) -> None:
    """Ensure SQLite main file and -wal/-shm sidecars are 0o600 and never symlinks."""
    target = Path(path)
    for suffix in ('', '-wal', '-shm'):
        candidate = Path(f'{target}{suffix}')
        if candidate.is_symlink():
            raise LedgerError(500, '데이터베이스 경로가 심볼릭 링크일 수 없습니다.')
        try:
            if candidate.exists():
                os.chmod(candidate, 0o600)
        except FileNotFoundError:
            continue


def open_wal_sqlite(path: Path | str) -> sqlite3.Connection:
    """Open a WAL-mode SQLite connection under 0o077 umask with 0o600 file and sidecar perms."""
    target = Path(path)
    if target.is_symlink():
        raise LedgerError(500, '데이터베이스 경로가 심볼릭 링크일 수 없습니다.')
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.umask(0o077)
    fd = os.open(target, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise LedgerError(500, '데이터베이스 파일 소유자를 확인할 수 없습니다.')
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)

    db = sqlite3.connect(target, isolation_level=None, timeout=10.0)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout = 5000')
    db.execute('PRAGMA journal_mode = WAL')
    db.execute('PRAGMA synchronous = NORMAL')
    db.execute('PRAGMA foreign_keys = ON')
    db.execute('PRAGMA secure_delete = ON')
    harden_wal_sidecars(target)
    return db
