"""Ephemeral loopback-only browser fixture. No customer records or live services."""
import json
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from creator_drafts import import_pilot
from ledger import Ledger
from reader_http import reader_listener
from reader_store import ReaderStore
from service import listener

with TemporaryDirectory() as temp, ExitStack() as stack:
    root = Path(temp)
    db = Ledger(root / 'ledger.sqlite')
    reader = stack.enter_context(reader_listener(0, ReaderStore(root / 'reader-episodes.sqlite')))
    owner = stack.enter_context(listener('127.0.0.1', 0, db, Event(), reader_origin=reader.reader_origin))
    for server in (reader, owner):
        Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
    print(json.dumps({'id': import_pilot(root), 'token': db.create_device('로컬 시험')['token'],
                          'owner': f'http://127.0.0.1:{owner.server_port}'}), flush=True)
    sys.stdin.readline()
