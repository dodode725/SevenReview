"""PTS-indexed video. All external video coordinates are integer microseconds."""

import bisect
from collections import OrderedDict
from pathlib import Path

import av
from PySide6.QtGui import QImage, QTransform


def stamp(us: int | float) -> str:
    ms = round(us / 1000)
    return f"{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def parse(s: str) -> int:
    p = s.strip().replace("：", ":").split(":")
    if len(p) > 3:
        raise ValueError("時刻は 分:秒.小数 または秒で指定してください")
    return round(sum(float(x) * 60**i for i, x in enumerate(reversed(p))) * 1e6)


class Movie:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise ValueError("動画ファイルを選択してください")
        self.c = av.open(str(self.path), options={"protocol_whitelist": "file"})
        if not self.c.streams.video:
            self.c.close()
            raise ValueError("映像トラックがありません")
        self.s = s = self.c.streams.video[0]
        s.cctx.thread_type = "FRAME"
        s.cctx.thread_count = 4
        self.w, self.h = s.cctx.width, s.cctx.height
        self.offset_reader = None
        self.rate = float(s.average_rate or 60)
        self.pts = sorted(set(p.pts for p in self.c.demux(s) if p.pts is not None and p.size))
        if not self.pts:
            self.c.close()
            raise ValueError("映像の表示時刻がありません")
        self.times = [round((x - self.pts[0]) * s.time_base * 1000000) for x in self.pts]
        self.last = len(self.pts) - 1
        self.end = self.times[-1] + round(1e6 / self.rate)
        self.cache = OrderedDict()
        self.pos = -999
        self.limit = max(3, min(60, 160000000 // (self.w * self.h * 3)))

    def nearest(self, t: int | float) -> int:
        i = min(self.last, bisect.bisect_left(self.times, t))
        return i - 1 if i and t - self.times[i - 1] < self.times[i] - t else i

    def frame(self, i: int) -> QImage:
        i = max(0, min(i, self.last))
        if i in self.cache:
            return self.cache[i]
        if i <= self.pos or i - self.pos > 32:
            self.c.seek(self.pts[i], stream=self.s, backward=True)
            self.it = self.c.decode(self.s)
        for f in self.it:
            if f.pts is None:
                continue
            j = bisect.bisect_left(self.pts, f.pts)
            self.pos = j
            if j < i - self.limit + 1:
                continue
            a = f.to_ndarray(format="rgb24")
            if not a.flags.c_contiguous:
                a = a.copy()
            im = QImage(a.data, f.width, f.height, a.strides[0], QImage.Format_RGB888).copy()
            self.cache[j] = im
            while len(self.cache) > self.limit:
                self.cache.popitem(last=False)
            if j == i:
                return im
            if j > i:
                break
        self.pos = -999
        raise ValueError(f"フレーム {i} を復号できません")

    def close(self) -> None:
        if self.offset_reader:
            self.offset_reader.close()
        self.c.close()

    def crops(self) -> list[list[int]]:
        return [
            [0, 0, self.w // 3, self.h],
            [self.w // 3, self.h // 3, self.w * 2 // 3, self.h * 2 // 3],
            [0, self.h * 2 // 3, self.w // 3, self.h // 3],
        ]

    def parts(self, i, crops, rotate, delay=0):
        full = self.frame(i)
        j = self.nearest(self.times[i] + delay)
        if abs(i - j) >= self.limit - 2:
            if not self.offset_reader:
                # A second decoder avoids seeking back and forth on every frame.
                self.offset_reader = Movie(self.path)
            hand = self.offset_reader.frame(j)
        else:
            hand = self.frame(j) if delay else full
        hand = hand.copy(*crops[1])
        if rotate:
            hand = hand.transformed(QTransform().rotate(180))
        return full.copy(*crops[0]), hand, full.copy(*crops[2])
