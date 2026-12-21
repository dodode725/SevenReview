import time

from sevenreview.playback.movie import parse, stamp
from sevenreview.ui.widgets import Region


class PlaybackActions:
    """Playback actions for the SevenReview window."""

    def book(self, a, b):
        self.data.update(a=a * 1000000, b=b * 1000000)
        self.loop.setChecked(True)
        self.goto(a * 1000000)
        self.refresh()

    def bound(self, k):
        if not self.movie:
            return
        if (k == "a" and self.t >= self.data["b"]) or (k == "b" and self.t <= self.data["a"]):
            raise ValueError("A は B より前に設定してください")
        self.data[k] = self.t
        self.refresh()

    def showFrame(self, i):
        m = self.movie
        if not m:
            return
        i = max(0, min(i, m.last))
        d = self.data
        lane, hand, keys = m.parts(i, d["crops"], d["rotate"], d["cam"] * 1000)
        self.i = i
        self.t = m.times[i]
        self.line.t = self.t
        self.line.update()
        self.overview.t = self.t
        self.overview.update()
        self.slider.blockSignals(True)
        self.slider.setValue(i)
        self.slider.blockSignals(False)
        self.clock.setText(stamp(self.t))
        self.frame.setText(f"F {i:,}")
        self.lane.showImage(lane)
        self.keys.showImage(keys)
        self.last_hand = hand
        self.drawHand(hand)

    def drawHand(self, hand):
        dots = []
        text = "1鍵と7鍵の向きを確認してください  ・  鍵領域で枠を指定"
        if self.track.isChecked() and self.tracker:
            dots, text = self.tracker.detect(hand, self.data["boxes"], self.i, self.t)
        self.hand.showImage(hand, self.data["boxes"], dots)
        self.handText.setText(text)
        self.handText.setToolTip(text)

    def trackToggle(self):
        if not self.movie:
            self.track.setChecked(False)
            return
        self.pause()
        if self.track.isChecked() and not self.tracker:
            try:
                from sevenreview.analysis.fingertips import Tracker

                self.tracker = Tracker()
            except Exception:
                self.track.setChecked(False)
                raise
        self.showFrame(self.i)

    def anchor(self):
        self.base = self.t
        self.start = time.perf_counter_ns()
        if self.playing:
            self.soundChange()

    def soundChange(self):
        self.audio.stop()
        if self.movie and self.playing and self.sound.isChecked():
            m = self.movie
            audio, offset = (
                (m.audio_path, 0)
                if hasattr(m, "audio_path")
                else (m.path, round(m.pts[0] * m.s.time_base * 1e6))
            )
            self.audio.play(
                audio,
                self.t,
                [0.25, 0.5, 1][self.speed.currentIndex()],
                time.perf_counter_ns(),
                offset,
            )

    def pause(self):
        self.audio.stop()
        self.playing = False
        self.timer.stop()
        self.play.setText("▶  再生")

    def toggle(self):
        if not self.movie:
            return
        if self.playing:
            self.pause()
            return
        if self.loop.isChecked() and not self.data["a"] <= self.t < self.data["b"]:
            self.goto(self.data["a"])
        elif self.i == self.movie.last:
            self.goto(0)
        self.playing = True
        self.anchor()
        self.play.setText("Ⅱ  停止")
        self.timer.start()

    def tick(self):
        if not self.playing:
            return
        t = (
            self.base
            + (time.perf_counter_ns() - self.start)
            / 1000
            * [0.25, 0.5, 1][self.speed.currentIndex()]
        )
        if self.loop.isChecked() and (
            t >= self.data["b"] or self.movie.times[self.movie.nearest(t)] >= self.data["b"]
        ):
            self.showFrame(self.movie.nearest(self.data["a"]))
            self.anchor()
            return
        if t >= self.movie.end:
            self.pause()
            self.showFrame(self.movie.last)
            return
        i = self.movie.nearest(t)
        if i != self.i:
            self.showFrame(i)

    def goto(self, t):
        if self.movie:
            self.seekIndex(self.movie.nearest(t))

    def seekIndex(self, i):
        self.pause()
        self.showFrame(i)

    def step(self, n):
        self.seekIndex(self.i + n)

    def jumpTo(self):
        self.goto(parse(self.jump.text()))
        self.jump.clearFocus()

    def rotate(self):
        if not self.movie:
            return
        self.pause()
        self.data["rotate"] = self.rot.isChecked()
        self.data["boxes"] = {
            k: [1 - x - w, 1 - y - h, w, h] for k, (x, y, w, h) in self.data["boxes"].items()
        }
        self.showFrame(self.i)
        self.save()

    def crop(self):
        if not self.movie:
            return
        self.pause()
        m = self.movie
        names = ["レーン", "手元", "鍵盤表示"]
        boxes = {
            k: [x / m.w, y / m.h, w / m.w, h / m.h]
            for k, (x, y, w, h) in zip(names, self.data["crops"])
        }
        d = Region(self, m.frame(self.i), boxes, names)
        if d.exec():
            if len(d.boxes) != 3:
                raise ValueError("3か所すべてを指定してください")
            crops = [
                [round(a * b) for a, b in zip(d.boxes[k], [m.w, m.h, m.w, m.h])] for k in names
            ]
            if crops[1] != self.data["crops"][1]:
                self.data["boxes"] = {}
            changed = crops[0] != self.data["crops"][0]
            self.data["crops"] = crops
            self.showFrame(self.i)
            self.save()
            if changed and self.timing.pending is not None:
                self.timing.cancel_auto()
                self.timing.begin_auto()

    def boxes(self):
        if not self.movie:
            return
        self.pause()
        d = Region(self, self.last_hand, self.data["boxes"], list("1234567"))
        if d.exec():
            self.data["boxes"] = d.boxes
            self.showFrame(self.i)
            self.save()
