import csv
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from sevenreview.analysis.latency import MIN_HITS, Probe, comparison, export
from sevenreview.recording.recorder import Recording
from tests.test_recording import fake_config, fake_device, test_source
from tests.verify_latency import game


def hit(t, k=1, length=60):
    return dict(key=str(k), t=t * 1000, end=(t + length) * 1000)


def sample(lag):
    p = Probe()
    for t in range(0, 4900, 10):
        p.observe(t, game(t, lag)[:, :480])
    r = p.measure([hit(350 + i * 120, i % 7 + 1) for i in range(35)], 4900)
    r.update(profile={"fps": 60}, mode="A", session="test", simulation=True)
    return r


class TestLatency(unittest.TestCase):
    def test_known_delay(self):
        a, b = sample(50), dict(sample(100), mode="B")
        self.assertEqual((a["valid"], b["valid"]), (35, 35))
        self.assertEqual((a["p50"], b["p95"]), (50, 100))
        self.assertEqual(comparison(a, b)[0], 50)
        self.assertIsNone(comparison(b, a)[0])
        self.assertIsNone(comparison(a, a)[0])
        self.assertIsNone(comparison(b, b)[0])
        self.assertEqual(comparison(dict(b, mode="A"), dict(a, mode="B"))[0], -50)

    def test_missing_or_small(self):
        a = sample(60)
        self.assertIsNone(comparison(None, a)[0])
        self.assertIsNone(comparison(a, dict(a, mode="B", valid=MIN_HITS - 1))[0])
        for item in [
            dict(profile={"fps": 30}),
            dict(uid="other"),
            dict(trial="song"),
            dict(simulation=False),
        ]:
            self.assertIsNone(comparison(a, dict(a, mode="B", **item))[0])

    def test_unresolved(self):
        p = Probe()
        p.samples = [(t, 0, 5) for t in range(0, 1200, 10)]
        r = p.measure([hit(100), hit(200, 2, 5), hit(300, "皿左")], 1200)
        self.assertEqual(r["total"], 2)
        self.assertIsNone(r["p50"])
        self.assertEqual(r["rows"][0][4], "点灯なし")
        self.assertEqual(r["rows"][1][4], "短い押下・解放不明")

    def test_unique_flash_only(self):
        p = Probe()
        p.samples = [(t, int(t in (300, 700, 800)), 2) for t in range(0, 1000, 10)]
        r = p.measure([hit(110), hit(200), hit(550)], 1000)
        self.assertEqual([v[4] for v in r["rows"]], ["対応重複", "対応重複", "複数候補"])
        self.assertEqual(r["valid"], 0)

    def test_rejected_hit_cannot_donate_flash(self):
        p = Probe()
        p.samples = [(t, int(t == 260), 2) for t in range(0, 1000, 10)]
        r = p.measure([hit(100), hit(220, length=10)], 1000)
        self.assertEqual([row[-1] for row in r["rows"]], ["対応重複", "短い押下・解放不明"])
        self.assertEqual(r["valid"], 0)

    def test_ambiguous_flash_cannot_be_reused(self):
        p = Probe()
        p.samples = [(t, int(t in (160, 280)), 2) for t in range(0, 1000, 10)]
        r = p.measure([hit(100), hit(220)], 1000)
        self.assertEqual([row[-1] for row in r["rows"]], ["複数候補", "対応重複"])
        self.assertEqual(r["valid"], 0)

    def test_freeze_and_capture_gap(self):
        p = Probe()
        p.samples = [
            (t, int(t == 600), 0 if 240 < t <= 530 else 4)
            for t in range(0, 1500, 10)
            if not 840 < t < 1120
        ]
        r = p.measure([hit(350), hit(900)], 1500)
        self.assertEqual(r["longest"], 290)
        self.assertEqual([i[2] for i in r["stops"]], ["映像静止", "取得停止"])
        self.assertTrue(all(x[-1] == "停止付近" for x in r["rows"]))

    def test_no_bar_and_no_hits(self):
        p = Probe()
        for t in range(0, 600, 10):
            p.observe(t, game(0, 50)[:280, :480])
        self.assertEqual(p.measure([hit(100)], 600)["rows"][0][-1], "鍵盤未検出")
        self.assertIsNone(p.measure([], 600)["p95"])

    def test_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pair.csv"
            a = sample(60)
            export(path, [a, dict(a, mode="B")])
            with path.open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 70)
            self.assertEqual(rows[0]["条件"], "A")
            self.assertEqual(rows[-1]["条件"], "B")

    def test_no_recording_ever(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = fake_config(tmp)
            c["diagnostic"] = "A"
            src = test_source()
            r = Recording(c, fake_device(), sources=src)
            self.assertTrue(c["audio"] and c["camera"])
            with (
                patch("sevenreview.recording.recorder.choose_codec", side_effect=AssertionError),
                patch("sevenreview.recording.recorder.av.open", side_effect=AssertionError),
                patch("sevenreview.recording.recorder.CameraFeed", side_effect=AssertionError),
            ):
                r.begin()
                self.assertTrue(r.go.wait(10))
                time.sleep(0.32)
                r.stop()
                self.assertTrue(r.finished.wait(10))
            self.assertEqual({f.suffix for f in r.session.iterdir()}, {".csv", ".json"})
            result = json.loads((r.session / "latency.json").read_text("utf8"))
            self.assertEqual(result["mode"], "A")
            self.assertFalse(result["audio"])
            self.assertIsNone(result["camera"])
            self.assertIsNone(result["p50"])


if __name__ == "__main__":
    unittest.main()
