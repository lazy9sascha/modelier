"""Offline Epoch snapshot tests."""

import io
import json
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from modelier import arena, epoch


INDEX = "Display name,eci,eci_ci_low,eci_ci_high,date\nCrown 2.1,80,75,85,2030-01-01\n"
CURSOR = "Model version,Score,Cost per task,Release date\ncrown-2-1_high,0.68,2.5,2030-01-01\n"


def archive(index=INDEX, cursor=CURSOR):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in ((epoch._INDEX, index), (epoch._CURSOR, cursor)):
            if data is not None:
                z.writestr(path, data)
    return buf.getvalue()


class Epoch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name) / "modelier/epoch.json"
        env = patch.dict(os.environ, XDG_CACHE_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        opener = patch.object(arena, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.warn = Mock()

    def read(self, data):
        self.open.return_value = io.BytesIO(data)
        return epoch.snapshot(True, self.warn)

    def test_scores(self):
        data = self.read(archive(
            INDEX + "Pear,90,80,95,\nPlum,90,80,95,\nBad,nan,0,1,\n,100,99,101,\nBad,2,,3,\n",
            CURSOR + "Bad,1.1,2,\nBad,-0.1,2,\nBad,0.2,-1,\nBad,0.2,inf,\nBad,x,0,\n"
            "Pear_unknown,0,,\nPear_other,1,0,\nPear_XHIGH,0.2,3,\nPear_low,0.2,1,\n"))
        rows = data["rows"]
        self.assertEqual([(r["name"], r["rank"]) for r in rows],
                         [("Pear", 1), ("Plum", 1), ("Crown 2.1", 3), ("Pear_other", 1),
                          ("crown-2-1", 2), ("Pear", 3), ("Pear", 3), ("Pear", 5)])
        self.assertTrue(all(r["published"] is None for r in rows))
        self.assertEqual([r["effort"] for r in rows], [None] * 3 + [None, "high", "xhigh", "low", None])
        self.assertEqual([r["cost_usd"] for r in rows], [None] * 3 + [0, 2.5, 3, 1, None])
        self.assertEqual([(r["low"], r["high"]) for r in (rows[2], rows[4])], [(75, 85), (None, None)])
        request, = self.open.call_args.args
        self.assertEqual(request.full_url, "https://epoch.ai/data/benchmark_data.zip")
        self.assertEqual(request.header_items(), [("User-agent", "modelier")])
        self.assertEqual(self.open.call_args.kwargs, {"timeout": 30})
        self.assertIsNone(request.data)

    def test_incomplete_or_damaged(self):
        for body in (b"MARKER", archive()[:-12], archive(None), archive(cursor=None),
                     archive(INDEX.replace("date", "other")), archive(cursor=CURSOR.replace("Score", "x")),
                     archive(INDEX.replace("80", "bad")), archive(cursor=CURSOR.replace("0.68", "2"))):
            with self.assertRaises(arena.ScoreError) as err:
                self.read(body)
            self.assertNotIn("MARKER", str(err.exception))
        self.assertFalse(self.cache.exists())

    def test_limits_and_false_size(self):
        self.assertEqual((epoch._DOWNLOAD, epoch._LIMIT), (20 << 20, 10 << 20))
        with patch.object(epoch, "_DOWNLOAD", 50), self.assertRaises(arena.ScoreError):
            self.read(archive())
        with patch.object(epoch, "_LIMIT", 1024):
            for index, cursor in ((INDEX + " " * 2000, CURSOR), (INDEX, CURSOR + " " * 2000)):
                with self.assertRaises(arena.ScoreError):
                    self.read(archive(index, cursor))
            # Forge the advertised size and CRC to match only the valid prefix.
            body = bytearray(archive(INDEX + " " * 2000))
            central = body.index(b"PK\x01\x02")
            struct.pack_into("<I", body, central + 24, len(INDEX))
            struct.pack_into("<I", body, central + 16, zipfile.crc32(INDEX.encode()))
            with self.assertRaises(arena.ScoreError):
                self.read(body)

    def test_cache(self):
        old = self.read(archive())
        self.assertEqual(epoch.snapshot(False, self.warn), old)
        self.open.assert_called_once()
        self.assertEqual(self.read(archive(cursor=None)), old)
        self.assertEqual(json.loads(self.cache.read_text()), old)
        self.assertIn("aged", self.warn.call_args.args[0])
        old["rows"].pop()
        self.cache.write_text(json.dumps(old))
        self.open.side_effect = TimeoutError()
        with self.assertRaises(arena.ScoreError):
            epoch.snapshot(False, self.warn)
