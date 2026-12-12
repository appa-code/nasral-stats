import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import api


def page(*ids, cursor=None):
    return {"logs": [{"playerId": 10, "id": i} for i in ids], "nextCursor": cursor}


def events(*ids):
    return {e["id"]: e for e in page(*ids)["logs"]}


class FetchLogsTest(unittest.TestCase):
    def setUp(self):
        requests = patch.object(api, "get")
        self.get = requests.start()
        self.addCleanup(requests.stop)
        sleep = patch.object(api.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_cold_start_and_full_check(self):
        for cached in (None, events(7, 4, 1)):
            with self.subTest(cached=cached):
                self.get.side_effect = [page(7, 4, cursor=4), page(1)]
                self.assertEqual(api.fetch_logs(10, local=cached, full=bool(cached)), (events(7, 4, 1), 2))

    def test_unchanged(self):
        self.get.side_effect = [page(9, 7, cursor=7)]
        local = events(1, 4, 7, 9)
        self.assertEqual(api.fetch_logs(10, local=local), (local, 1))

    def test_multiple_pages_and_overlap(self):
        self.get.side_effect = [page(19, 16, cursor=16), page(12, 9, cursor=9)]
        cached = events(1, 4, 9)
        self.assertEqual(api.fetch_logs(10, local=cached), (events(1, 4, 9, 12, 16, 19), 2))
        self.get.assert_called_with("public/player/10/action-logs?cursor=16", session=False)
        self.assertEqual(cached, events(1, 4, 9))

    def test_rejects_missing_or_changed_history(self):
        changed = page(9, 7, cursor=7)
        changed["logs"][1]["actionData"] = {}
        for data in [changed, page(12, 7, cursor=7), page(9, 4, cursor=4), page(9, 7), page()]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.get.side_effect = [data]
                api.fetch_logs(10, local=events(1, 4, 7, 9))

    def test_rejects_broken_pagination(self):
        for pages in [[page(2, 4)], [page(9, cursor=9), page(9)], [page(cursor=1)],
                      [page(9, cursor=9), page(7, cursor=9)]]:
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.get.side_effect = pages
                api.fetch_logs(10)


class SyncTest(unittest.TestCase):
    def test_auction_cache_and_atomic_failure(self):
        with TemporaryDirectory() as tmp, patch.object(api, "RAW", Path(tmp) / "raw"), \
                patch.object(api, "get") as get, patch.object(api, "build") as build:
            def create_database(staged):
                path = staged / "derived" / "effects.sqlite"
                path.parent.mkdir()
                path.write_bytes(b"test")
                return path

            build.side_effect = create_database
            roster = {"array": [{"player": {"id": 10, "name": "KarmikKoala"}}], "count": 1}
            effects = {"array": [{"name": "test"}], "count": 1}
            history = {"array": [], "count": 0}
            get.side_effect = [roster, effects, page(4, 1), history]
            api.sync()
            auction = api.RAW / "auction-history" / "player-10.json"
            original = auction.read_bytes()
            get.side_effect = [roster, effects, page(4, cursor=4)]
            api.sync()
            self.assertEqual(auction.read_bytes(), original)
            get.side_effect = [roster, effects, page(7, 4, cursor=4), {"array": [{"id": 5}], "count": 1}]
            api.sync()
            self.assertEqual(json.loads(auction.read_bytes())["array"], [{"id": 5}])
            self.assertEqual(api.read_logs(10)[1], events(1, 4, 7))
            before = api.log_path(10).read_bytes()
            get.side_effect = [roster, effects, page(9, 7, cursor=7), OSError("offline")]
            with self.assertRaises(OSError):
                api.sync()
            self.assertEqual(api.log_path(10).read_bytes(), before)
            get.side_effect = [roster, effects, page(7, 4, 1), history]
            api.sync(full=True)
            self.assertEqual(json.loads(auction.read_bytes())["array"], [])
