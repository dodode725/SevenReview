import csv
import json
import tempfile
import unittest
from pathlib import Path

import av
import numpy as np

from sevenreview.analysis.lane_notes import LEFT, WIDTH, Detector, find_bar, fit, scan
from sevenreview.analysis.timing import make_rows, relevant, write_rows
from sevenreview.recording.encoding import encode, video_track
from sevenreview.recording.mixdown import compose
from sevenreview.recording.screen import FULL


def inputs(keys, times, source="USB"):
    return [dict(t=ms * 1000, key=k, source=source) for k, ms in zip(keys, times)]


def generate(t):
    a = np.zeros((760, 540, 3), dtype=np.uint8)
    a[717:723, 60:492] = (0, 0, 245)
    a[260:262, 60:492] = (155, 155, 155)
    for key, target in zip((4, 3, 2, 1), (800, 920, 1040, 1160)):
        y = round(720 - (target - t) * 0.9)
        if y < 102 or y > 704:
            continue
        x = 60 + LEFT[key - 1]
        w = WIDTH[key - 1]
        for j in range(w):
            c = int(np.interp(j / w, [0, 0.15, 0.26, 0.45, 0.78, 1], [125, 166, 235, 145, 57, 86]))
            a[y - 5 : y + 6, x + j] = (c, c, c) if key % 2 else (220, c, max(0, c - 30))
    return a


class TestTiming(unittest.TestCase):
    def setUp(self):
        self.E = inputs("4321", [800, 920, 1040, 1160], "期待")

    def test_read_motion(self):
        d = Detector()
        for n in range(90):
            if n % 11:
                d.frame(round(n * 1e6 / 60), generate(n * 1000 / 60))
        notes = d.result()
        self.assertEqual("".join(e["key"] for e in notes), "4321")
        for e, q in zip(self.E, notes):
            self.assertLess(abs(e["t"] - q["t"]), 14000)

    def test_static_and_wrong_direction(self):
        d = Detector()
        for i in range(50):
            d.frame(i * 16667, generate(500))
        self.assertEqual(d.result(), [])
        self.assertIsNone(fit([(n * 16667, 50 + n * 20) for n in range(18)]))
        self.assertIsNone(find_bar(np.zeros((400, 300, 3), dtype=np.uint8)))

    def test_swap_delta(self):
        rows = make_rows(self.E, inputs("4231", [800, 920, 1040, 1160]))
        self.assertEqual([r["delta"] for r in rows], [0, 120, -120, 0])
        self.assertEqual([r["state"] for r in rows], ["正常", "順序違い", "順序違い", "正常"])

    def test_chord_collapse(self):
        rows = make_rows(self.E, inputs("4321", [800, 920, 1040, 1042]))
        self.assertEqual([r["state"] for r in rows], ["正常", "正常", "同時化", "同時化"])
        rows = make_rows(inputs("43", [800, 800], "期待"), inputs("34", [799, 801]))
        self.assertTrue(all(r["state"] == "正常" for r in rows))

    def test_gap_and_extra(self):
        r = make_rows(self.E, inputs("431", [800, 920, 1160]))
        self.assertEqual(r[2]["state"], "抜け")
        self.assertIsNone(r[2]["delta"])
        self.assertEqual(r[2]["pattern"][0][:2], ("4321", 3))
        self.assertEqual(r[3]["delta"], 0)
        r = make_rows(self.E, inputs("43221", [800, 920, 1040, 1085, 1160]))
        self.assertEqual(r[3]["state"], "余分")
        self.assertIsNone(r[3]["expected"])

    def test_no_input(self):
        self.assertEqual(make_rows([], self.E), [])
        self.assertTrue(all(r["state"] == "未照合" for r in make_rows(self.E, [])))

    def test_auto_excludes_menus_and_scratch(self):
        E = [dict(e, auto=True) for e in self.E]
        A = inputs("14321", [50, 820, 905, 1049, 1166]) + inputs(["皿左"], [920])
        self.assertEqual(len(relevant(E, A)), 4)
        self.assertEqual(len(relevant(self.E, A)), 6)
        self.assertEqual([r["delta"] for r in make_rows(E, A)], [20, -15, 9, 6])

    def test_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "timing.csv"
            write_rows(p, make_rows(self.E, inputs("431", [800, 920, 1160])), 50)
            with p.open(encoding="utf-8-sig") as f:
                data = list(csv.DictReader(f))
            self.assertEqual(data[2]["実入力_ms"], "")
            self.assertEqual(data[2]["独自判定"], "抜け")

    def test_flat_blocks_are_not_notes(self):
        detector = Detector()
        for i in range(31):
            a = np.zeros((760, 540, 3), dtype=np.uint8)
            a[717:723, 60:492] = (0, 0, 245)
            y = 110 + i * 18
            a[y : y + 10, 150:184] = (244, 198, 98)
            detector.frame(i * 16667, a)
        self.assertFalse(detector.result())

    def test_composition_and_rescan(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with av.open(str(folder / "game.mp4"), "w") as out:
                s = video_track(out, "libx264", 540, 760, 30)
                for i in range(45):
                    encode(out, s, generate(i * 1000 / 30), i)
                encode(out, s)
            cfg = dict(fps=30, lane=FULL, keys=[0, 0.7, 1, 0.3], cpu=True, camera=None, audio=None)
            result = compose(
                folder, dict(settings=cfg, stats={"game": {"frames": 45}}, duration_ns=1500000000)
            )
            m = json.loads(result.with_suffix(".json").read_text("utf8"))
            self.assertEqual("".join(e["key"] for e in m["auto_notes"]), "4321")
            notes, _ = scan(result, m["crops"][0])
            self.assertEqual("".join(e["key"] for e in notes), "4321")
            self.assertIsNone(scan(result, m["crops"][0], cancel=lambda: True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
