import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from creator_drafts import pilot_draft, reader_projection
from reader_store import ReaderStore


class ReaderPersistence(unittest.TestCase):
    def test_parallel_replays_and_cross_episode_isolation_survive_restart(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "readers.sqlite"
            store = ReaderStore(path)
            projection = reader_projection(pilot_draft())
            def open_link(_):
                store.activate("first", projection)
                return store.summaries()["first"]["slug"]
            with ThreadPoolExecutor(max_workers=8) as pool:
                urls = set(pool.map(open_link, range(16)))
            self.assertEqual(len(urls), 1)
            slug = urls.pop()
            store.activate("second", projection)
            other = store.summaries()["second"]["slug"]
            request_id = str(uuid4())
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda _: store.reader_event(slug, "request", request_id, "비타민 B12"), range(16)))
            with self.assertRaises(ValueError):
                store.reader_event(slug, "request", request_id, "다른 제품")
            store.reader_event(other, "open", request_id)
            store.close("first")
            self.assertIsNone(store.reader_page(slug))
            with self.assertRaises(KeyError):
                store.reader_event(slug, "open", str(uuid4()))
            saved = ReaderStore(path).summaries()
            self.assertEqual(saved["first"], {"slug": None, "opens": 0, "calculations": 0,
                                                   "requests": [{"product": "비타민 B12", "count": 1}]})
            self.assertEqual(saved["second"], {"slug": other, "opens": 1, "calculations": 0, "requests": []})
