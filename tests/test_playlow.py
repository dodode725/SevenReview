import csv
import json
import tempfile
import time
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

from sevenreview.input.capture import read_log
from sevenreview.recording import playlow as low
from sevenreview.recording.mixdown import compose
from sevenreview.recording.recorder import Recording
from sevenreview.recording.screen import rect
from tests.test_recording import fake_config, fake_device, play_inputs, test_source


class TestPlayLow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = dict(fake_config(temp.name), play_low=True, cam_height=480)

    def job(self, src):
        events = []
        r = Recording(self.cfg, fake_device(), lambda *a: events.append(a), src)
        r.begin()
        play_inputs(r)
        self.assertTrue(r.finished.wait(20))
        self.assertEqual(events[-1][0], "materials", events)
        self.assertFalse((r.session / "review.mp4").exists())
        return r

    def test_roi(self):
        settings = dict(self.cfg, monitor=[0, 0, 1920, 1080])
        c = low.resolve(settings)
        self.assertEqual(rect(c["region"], 1920, 1080), (0, 0, 692, 1080))
        self.assertEqual(rect(c["lane"], 692, 1080), rect(settings["lane"], 1920, 1080))
        self.assertEqual(low.resolve(c), c)
        self.assertFalse(c["show_monitor"])
        self.assertEqual(settings["region"], [0, 0, 1, 1])
        c = low.resolve(
            dict(
                settings,
                region=[0.1, 0.1, 0.8, 0.8],
                lane=[0.2, 0, 0.4, 1],
                keys=[0.5, 0.5, 0.5, 0.1],
            )
        )
        x, y, r, b = rect(c["region"], 1920, 1080)
        self.assertEqual((y, r, b), (108, 1728, 972))
        self.assertEqual(x + rect(c["lane"], r - x, b - y)[0], 192 + round(0.2 * 1536))

    def test_mailbox(self):
        q = low.Latest()
        for i in range(100):
            q.put(i)
        q.close()
        self.assertEqual(q.take(), 99)
        self.assertIsNone(q.take())
        self.assertEqual(q.drops, 99)

    def test_hold(self):
        def frame(i):
            f = av.VideoFrame(20, 20, "yuv420p")
            f.pts = i
            f.time_base = Fraction(1, 60)
            return f

        self.assertEqual(
            [f.pts for f in low.hold(map(frame, [0, 1, 5, 6]), 60, 8)], [0, 1, 1, 1, 1, 5, 6, 6]
        )

    def test_overload(self):
        real = low.write

        def delayed(out, s, a, n, fps):
            if fps == 60:
                time.sleep(0.046)
            real(out, s, a, n, fps)

        with patch.object(low, "write", delayed):
            r = self.job(test_source())
        st = r.stats["game"]
        self.assertGreater(st["queue_drops"], 5)
        self.assertEqual("".join(e["key"] for e in read_log(r.log)), "4321")
        with r.log.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([e["action"] for e in rows], ["START"] + ["DOWN", "UP"] * 4 + ["STOP"])
        self.assertEqual([int(e["seq"]) for e in rows], list(range(1, 11)))
        with wave.open(str(r.session / "sound.wav"), "rb") as f:
            self.assertLess(
                abs(f.getnframes() / f.getframerate() - (r.end_ns - r.start_ns) / 1e9), 0.04
            )
            self.assertGreater(max(f.readframes(30000)), 0)
        with av.open(str(r.result)) as c:
            pts = [round(v.time * 60) for v in c.decode(video=0)]
        self.assertEqual(pts, sorted(set(pts)))
        self.assertEqual(pts[0], 0)
        self.assertGreater(max(np.diff(pts)), 1)
        self.assertLessEqual(st["frames"] - pts[-1], 6)
        meta = json.loads((r.session / "session.json").read_text("utf8"))
        path = compose(r.session, meta)
        with av.open(str(path)) as f:
            self.assertEqual(len(f.streams.audio), 1)
            self.assertEqual(sum(1 for _ in f.decode(video=0)), st["frames"])

    def test_bgra_screen_only(self):
        self.cfg.update(camera=None, audio=None, usb=False, lane_only=False)
        frame = np.full((540, 960, 4), 125, np.uint8)
        r = self.job({"game": lambda: frame})
        with av.open(str(r.result)) as c:
            f = next(c.decode(video=0))
            self.assertEqual(f.width, 960)
            self.assertLess(abs(f.to_ndarray(format="bgr24").mean() - 125), 6)
        self.assertEqual(list(r.stats), ["game"])

    def test_mjpeg_copy(self):
        path = Path(self.cfg["folder"]) / "fixture.mp4"
        with av.open(str(path), "w") as o:
            s = o.add_stream("mjpeg", rate=30)
            s.cctx.width = 640
            s.cctx.height = 480
            s.cctx.pix_fmt = "yuvj420p"
            for n in range(6):
                f = av.VideoFrame.from_ndarray(
                    np.full((480, 640, 3), n * 30, np.uint8), format="bgr24"
                )
                f.pts = n
                for p in s.encode(f):
                    o.mux(p)
            for p in s.encode():
                o.mux(p)
        with av.open(str(path)) as c:
            packets = [p for p in c.demux(video=0) if p.size]
            images = {bytes(p) for p in packets}
            i = iter(range(1000))

            def grab():
                a = av.Packet(bytes(packets[next(i) % 6]))
                a.stream = c.streams.video[0]
                return a

            r = self.job(dict(test_source(), camera=grab))
        self.assertTrue(r.stats["camera"]["passthrough"])
        with av.open(str(r.session / "camera.mp4")) as c:
            video = [bytes(p) for p in c.demux(video=0) if p.size]
            self.assertGreater(len(video), 12)
            self.assertTrue(set(video) <= images)
        with av.open(str(r.session / "camera.mp4")) as c:
            self.assertEqual(next(c.decode(video=0)).height, 480)
