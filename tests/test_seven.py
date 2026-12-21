import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sevenreview.analysis.stairs import (
    PATTERNS,
    compare,
    grouped,
    import_expected,
    patterns,
    project,
    report,
    transform,
)
from sevenreview.input.capture import Capture, read_log
from sevenreview.playback.movie import Movie, parse, stamp


def seq(keys, times=None):
    return [
        dict(t=t * 1000, key=k)
        for k, t in zip(keys, times if times is not None else range(0, len(keys) * 100, 100))
    ]


class Analysis(unittest.TestCase):
    def compare(self, a, t):
        return compare(seq("4321"), seq(a, t))[2:]

    def test_ok(self):
        m, s, x = self.compare("4321", [0, 100, 200, 300])
        self.assertEqual(s, ["正常"] * 4)
        self.assertFalse(x)

    def test_missing(self):
        m, s, x = self.compare("431", [0, 100, 300])
        self.assertEqual(s, ["正常", "正常", "抜け", "正常"])
        self.assertEqual(m[3], 2)

    def test_duplicate(self):
        m, s, x = self.compare("43221", [0, 100, 200, 235, 300])
        self.assertEqual(s, ["正常"] * 4)
        self.assertEqual(x, [3])
        self.assertIn(
            "3打目の後 2 余分",
            report(seq("4321"), seq("43221", [0, 100, 200, 235, 300]), 50000, 12000),
        )

    def test_swap(self):
        m, s, x = self.compare("4231", [0, 100, 200, 300])
        self.assertEqual(s, ["正常", "順序違い", "順序違い", "正常"])
        self.assertFalse(x)

    def test_simultaneous(self):
        e, a, m, s, x = compare(seq("43", [100, 102]), seq("34", [101, 104]))
        self.assertEqual(s, ["正常", "正常"])
        self.assertTrue(all(v["chord"] for v in a))
        self.assertFalse(list(patterns(grouped(seq("123", [0, 1, 99]), 12000))))

    def test_patterns(self):
        for p in PATTERNS:
            self.assertIn((p, 0), list(patterns(grouped(seq(p), 12000))))

    def test_identical_key_repeat(self):
        self.assertEqual(
            compare(seq("444", [0, 100, 200]), seq("44", [1, 198]))[3], ["正常", "抜け", "正常"]
        )

    def test_drift(self):
        pts = [[1000000, 5000000], [101000000, 105100000]]
        self.assertEqual(
            project([{"t": 51000000, "end": 101000000}], pts, 25), [dict(t=55075000, end=105125000)]
        )
        with self.assertRaises(ValueError):
            transform([[40, 50], [30, 80]])

    def test_offset(self):
        self.assertEqual(project(seq("1"), [[1000, 4000]]), [dict(t=3000, key="1")])
        self.assertEqual(project(seq("1"), []), [])

    def test_timing(self):
        self.assertEqual(compare(seq("43", [100, 300]), seq("43", [44, 355]))[3], ["早い", "遅い"])

    def test_no_chart(self):
        t = report([], seq("4321"), 50000, 12000)
        self.assertNotIn("%", t)
        self.assertIn("受け渡し 4→3", t)

    def test_denominator(self):
        self.assertIn("3/4 打  75.0%", report(seq("4321"), seq("431", [0, 100, 300]), 50000, 12000))

    def test_expected_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "chart.csv"
            p.write_text("time_ms,key\n113200.5,4\n113300,3\n")
            self.assertEqual(import_expected(p)[0]["t"], 113200500)
            p.write_text("time_ms,key\n123,8\n")
            with self.assertRaises(ValueError):
                import_expected(p)


class Input(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = {11: SimpleNamespace(uid="test", name="模擬")}
        self.c = c = Capture()
        c("devices", self.d)
        c.select("test", {"B1": "1", "B7": "7", "A1+": "皿右", "A1-": "皿左"}, False)
        self.path = c.start(self.tmp.name)
        self.addCleanup(c.stop)

    def send(self, ms, p, v, dev="test"):
        self.c("input", (self.c.start_ns + ms * 1000000, dev, p, v))

    def rows(self):
        self.c.stop()
        with self.path.open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def test_longpress_reload(self):
        self.send(1, "B1", 1)
        self.send(100, "B1", 1)
        self.send(900, "B1", 0)
        rows = self.rows()
        self.assertEqual([r["action"] for r in rows], ["START", "DOWN", "UP", "STOP"])
        e = read_log(self.path)
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["end"] - e[0]["t"], 899000)
        self.assertEqual(e, read_log(self.path))

    def test_ignore_other(self):
        self.send(1, "B7", 1, "other")
        self.assertEqual(len(self.rows()), 2)

    def test_disconnect(self):
        self.send(0, "B1", 1)
        self.c("devices", {})
        self.c("devices", self.d)
        self.send(10, "B1", 1)
        self.send(12, "B1", 0)
        r = self.rows()
        self.assertEqual(
            [e["action"] for e in r],
            ["START", "DOWN", "DISCONNECT", "RECONNECT", "DOWN", "UP", "STOP"],
        )
        a = read_log(self.path)
        self.assertEqual(len(a), 2)
        self.assertNotIn("end", a[0])

    def test_order(self):
        self.send(5, "B7", 1)
        self.send(5, "B1", 1)
        r = self.rows()
        self.assertEqual([int(e["seq"]) for e in r], list(range(1, 5)))
        self.assertEqual(len(set(e["session_id"] for e in r)), 1)
        self.assertEqual([e["key"] for e in read_log(self.path)], ["7", "1"])

    def test_axis(self):
        for i, v in enumerate([0, 0.58, 0.49, 0.2, -0.8, 0]):
            self.send(i, "A1", v)
        self.rows()
        self.assertEqual([e["key"] for e in read_log(self.path)], ["皿右", "皿左"])

    def test_rotary(self):
        self.c.rotary = True
        self.send(0, "A1", 0.99)
        self.send(1, "A1", -0.98)
        self.c("timer", self.c.start_ns + 60000000)
        r = self.rows()
        self.assertEqual(r[2]["action"], "AXIS_UP")
        self.assertEqual(read_log(self.path)[0]["key"], "皿右")


class Video(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse("1:53.2"), 113200000)
        self.assertEqual(stamp(113200000), "01:53.200")

    def test_irregular_pts(self):
        v = Movie.__new__(Movie)
        v.last = 4
        v.times = [0, 15000, 36500, 39000, 87000]
        self.assertEqual(v.nearest(38000), 3)
        self.assertEqual(v.nearest(121000), 4)

    def test_synthetic_video(self):
        import av
        import numpy as np

        from sevenreview.recording.encoding import encode, video_track

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.mp4"
            with av.open(str(path), "w") as out:
                stream = video_track(out, "libx264", 160, 100, 60)
                for i in range(60):
                    img = np.zeros((100, 160, 3), np.uint8)
                    img[50:] = [i * 4, 125, 200]
                    encode(out, stream, img, i)
                encode(out, stream)
            v = Movie(path)
            try:
                self.assertEqual(v.last, 59)
                i = v.nearest(200000)
                self.assertEqual(i, 12)
                a = v.parts(i, v.crops(), False)
                b = v.parts(i, v.crops(), True)
                self.assertEqual(a[0], b[0])
                self.assertEqual(a[2], b[2])
                self.assertNotEqual(a[1], b[1])
                for j in [i + 1, i, i - 1, i]:
                    v.frame(j)
                self.assertEqual(a[0], v.parts(i, v.crops(), False)[0])
                self.assertEqual(
                    v.parts(i, v.crops(), False, 600000)[1], v.parts(i + 36, v.crops(), False)[1]
                )
            finally:
                v.close()

    def test_optional_model(self):
        from unittest.mock import patch

        from sevenreview.analysis.fingertips import Tracker

        with patch.object(Path, "is_file", return_value=False):
            with self.assertRaisesRegex(ValueError, "README"):
                Tracker()


if __name__ == "__main__":
    unittest.main(verbosity=2)
