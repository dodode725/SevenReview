import tempfile
import unittest
from pathlib import Path

import av
import numpy as np

from sevenreview.playback.direct_review import DirectMovie
from sevenreview.recording.encoding import encode, video_track
from sevenreview.recording.screen import FULL
from sevenreview.ui.record_monitor import thumbnail


class TestDirect(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.cfg = dict(
            camera=[0, "test"],
            fps=60,
            keys=[0, 0.6, 0.4, 0.4],
            lane=[0, 0, 0.4, 1],
            hand=FULL,
            audio=None,
            rotate=True,
            cam_ms=100,
        )
        for name, rate in [("game", 60), ("camera", 30)]:
            with av.open(
                str(self.folder / (name + ".mp4")),
                "w",
                options={"movflags": "frag_keyframe+empty_moov+default_base_moof"},
            ) as out:
                s = video_track(out, "libx264", 160, 100, rate)
                for i in range(rate):
                    a = np.zeros((100, 160, 3), np.uint8)
                    a[:50] = [0, 0, 230]
                    a[50:] = [min(255, 5 * i), 120, 0]
                    encode(out, s, a, i)
                encode(out, s)

    def movie(self):
        m = DirectMovie(self.folder, dict(settings=self.cfg))
        self.addCleanup(m.close)
        return m

    def test_direct_seek(self):
        m = self.movie()
        self.assertEqual(m.last, 59)
        self.assertEqual(m.nearest(500000), 30)
        for n in [0, 37, 36, 59, 0]:
            lane, hand, keys = m.parts(n, m.crops(), False)
            self.assertEqual(hand.width(), m.crops()[1][2])
            self.assertGreater(lane.pixelColor(10, 10).red(), 200)
            self.assertGreater(keys.pixelColor(10, 10).green(), 90)

    def test_direct_rotation_and_offset(self):
        m = self.movie()

        def hand(n, d=0, r=False):
            return m.parts(n, m.crops(), r, d)[1].pixelColor(20, 20)

        self.assertGreater(hand(0, r=True).red(), 200)
        self.assertAlmostEqual(hand(0).blue(), 15, delta=6)
        self.assertAlmostEqual(hand(0, 200000).blue(), 45, delta=6)
        self.assertAlmostEqual(hand(59, 200000).blue(), 145, delta=6)

    def test_direct_no_camera(self):
        self.cfg.update(camera=None)
        m = self.movie()
        self.assertIsNone(m.audio_path)
        self.assertIsNone(m.camera)
        self.assertFalse(m.parts(1, m.crops(), False)[1].isNull())

    def test_preview_crop(self):
        a = np.zeros((50, 100, 3), np.uint8)
        a[0, 10] = [20, 40, 220]
        image = thumbnail(a[:, 10:70], 640)
        self.assertEqual(image.pixelColor(0, 0).red(), 220)
        self.assertEqual(thumbnail(a[:, 10:70], 640, True).pixelColor(59, 49).red(), 220)
        self.assertEqual(thumbnail(a, 50).height(), 25)


if __name__ == "__main__":
    unittest.main()
