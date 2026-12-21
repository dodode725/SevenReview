"""Read the two finalized source tracks while the portable MP4 is being rendered."""

from pathlib import Path

import numpy as np
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter, QTransform

from sevenreview.playback.movie import Movie
from sevenreview.recording.mixdown import Layout
from sevenreview.recording.screen import FULL, rect


class DirectMovie:
    def __init__(self, folder, meta):
        self.path = Path(folder) / "game.mp4"
        self.game = Movie(self.path)
        self.camera = None
        try:
            c = meta["settings"]
            if c.get("camera"):
                self.camera = Movie(self.path.with_name("camera.mp4"))
            self.audio_path = self.path.with_name("sound.wav") if c.get("audio") else None
            self.delay = c.get("cam_ms", 0) * 1000
            self.flip = c.get("rotate", False)
            self.w, self.h = 1920, 1080
            self.times, self.last, self.end, self.rate = (
                self.game.times,
                self.game.last,
                self.game.end,
                self.game.rate,
            )
            if c.get("play_low"):
                self.end = round(meta["duration_ns"] / 1000)
            layout = Layout(c, [])

            def blank(m):
                return np.zeros((m.h, m.w, 3), np.uint8)

            layout.frame(blank(self.game), blank(self.camera) if self.camera else None, 0)
            self.boxes = layout.crops

            def source(m, b):
                x, y, r, u = rect(b, m.w, m.h)
                return QRect(x, y, r - x, u - y)

            self.lane = source(self.game, c["lane"])
            self.keys = source(self.game, c["keys"])
            if self.camera:
                self.hand = source(self.camera, c.get("hand", FULL))
        except Exception:
            self.close()
            raise

    def nearest(self, t):
        return self.game.nearest(t)

    def close(self):
        self.game.close()
        if self.camera:
            self.camera.close()

    def crops(self):
        return [b[:] for b in self.boxes]

    def frame(self, i, delay=0):
        g = self.game.frame(i)
        cam = self.camera
        if cam:
            h = cam.frame(cam.nearest(self.times[i] + self.delay + delay)).copy(self.hand)
            if self.flip:
                h = h.transformed(QTransform().rotate(180))
        canvas = QImage(self.w, self.h, QImage.Format_RGB32)
        canvas.fill(0xFF131B24)
        painter = QPainter(canvas)
        try:
            painter.drawImage(QRect(*self.boxes[0]), g, self.lane)
            painter.drawImage(QRect(*self.boxes[2]), g, self.keys)
            if cam:
                painter.drawImage(QRect(*self.boxes[1]), h)
        finally:
            painter.end()
        return canvas

    def parts(self, i, crops, rotate, delay=0):
        frame = self.frame(i, delay)
        hand = frame.copy(*crops[1])
        if rotate:
            hand = hand.transformed(QTransform().rotate(180))
        return frame.copy(*crops[0]), hand, frame.copy(*crops[2])
