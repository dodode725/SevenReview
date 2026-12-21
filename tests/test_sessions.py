"""Check compatibility with the 2.6.1 review files."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from sevenreview.core.storage import state_path, write_json
from sevenreview.playback.session import load_review


class SessionCompatibility(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "game.mp4"
        self.path.write_bytes(b"stub")
        self.movie = MagicMock(path=self.path, w=640, h=480, end=1000000)
        self.movie.crops.return_value = [[0, 0, 100, 100]] * 3

    def test_original_video_identity(self):
        stat = self.path.stat()
        signature = f"{str(self.path).casefold()}|{stat.st_size}|{stat.st_mtime_ns}"
        name = hashlib.sha256(signature.encode()).hexdigest()[:24] + ".json"
        self.assertEqual(state_path(self.root, self.path, None), self.root / name)

    def test_original_review_id_is_shared_by_composite(self):
        metadata = {"review_id": "same-session"}
        expected = hashlib.sha256(
            (str(self.root).casefold() + "|same-session").encode()
        ).hexdigest()[:24]
        for name in ("game.mp4", "review.mp4"):
            self.assertEqual(
                state_path(self.root, self.root / name, metadata), self.root / (expected + ".json")
            )

    def test_legacy_cache_and_explicit_clear(self):
        fp = state_path(self.root, self.path, None)
        notes = [{"t": 50000, "key": "4", "source": "期待", "auto": True}]
        write_json(fp.with_suffix(".lane.json"), notes)
        with patch("sevenreview.playback.session.Movie", return_value=self.movie):
            self.assertEqual(load_review(self.root, self.path).data["auto_notes"], notes)
            write_json(fp, {"auto_notes": [], "i": 8})
            reopened = load_review(self.root, self.path)
            self.assertEqual(reopened.data["auto_notes"], [])
            self.movie.frame.assert_called_with(8)

    def test_broken_state_closes_new_decoder(self):
        fp = state_path(self.root, self.path, None)
        fp.write_text("{", encoding="utf8")
        with patch("sevenreview.playback.session.Movie", return_value=self.movie):
            with self.assertRaises(ValueError):
                load_review(self.root, self.path)
        self.movie.close.assert_called_once()

    def test_independent_game_video_ignores_foreign_session(self):
        write_json(
            self.root / "session.json", {"schema": "foreign", "settings": {"play_low": True}}
        )
        with patch("sevenreview.playback.session.Movie", return_value=self.movie):
            self.assertFalse(load_review(self.root, self.path).direct)
