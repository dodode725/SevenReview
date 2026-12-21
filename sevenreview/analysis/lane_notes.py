"""Estimate note centre crossing times from the 1P silver/blue lane.
No controller data or judgement text is used for visual detection.
"""

from collections import Counter

import av
import cv2
import numpy as np

# Normalized geometry. Zero is the left edge of the red bar (scratch included).
LEFT = np.array([91, 145, 187, 241, 283, 337, 379])
WIDTH = np.array([54, 42, 54, 42, 54, 42, 54])


def find_bar(roi):
    # Locate a solid red horizontal segment, bridging brief gaps from light effects.
    mask = cv2.inRange(roi, (0, 0, 178), (98, 100, 255))
    h, w = mask.shape
    if w < 100 or h < 120:
        return
    close = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, max(5, min(w, h) // 18)), np.uint8))
    runs = cv2.findContours(close, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    possible = []
    for r in runs:
        x, y, a, b = cv2.boundingRect(r)
        if (
            a >= max(96, w * 0.12)
            and 0.003 <= b / a < 0.036
            and y > a * 0.45
            and cv2.countNonZero(mask[y : y + b, x : x + a]) > a * b * 0.5
        ):
            possible.append((a, x, y + (b - 1) / 2))
    if possible:
        a, x, y = max(possible)
        return x, y, a


def locate(roi, bar):
    # A bright stripe left of centre and a dark stripe on the right distinguish
    # the standard short notes from horizontal measure lines and key beams.
    x, y, w = bar
    scale = w / 432
    top = max(0, int(y - 633 * scale))
    bottom = min(roi.shape[0], int(y - 56 * scale))
    if bottom <= top:
        return []
    xx = x + np.rint(
        (LEFT[:, None] + WIDTH[:, None] * [0.16, 0.24, 0.31, 0.44, 0.68, 0.78]) * scale
    ).astype(int)
    xx = np.clip(xx, 0, roi.shape[1] - 1)
    q = roi[top:bottom, xx].astype(np.int16)
    light = np.maximum(q[:, :, 1], q[:, :, 2])
    m = (
        (light > 113)
        & (light - q[:, :, 4] > 50)
        & (q[:, :, 0] - q[:, :, 5] > 18)
        & (q[:, :, 3] - q[:, :, 5] > 20)
    )
    # A flat rectangle spanning only part of a lane can mimic a falling edge.
    # Require a highlight within the stripe as well as the darker right edge.
    m &= (light - np.minimum(q[:, :, 0], q[:, :, 3])) > 14
    padded = np.pad(m.astype(np.int8), ((1, 1), (0, 0)))
    k, r = np.nonzero(np.diff(padded.T, axis=1))
    if len(k) < 2:
        return []
    a, b = r[::2], r[1::2]
    ok = (b - a >= max(2, scale * 5)) & ((b - a) <= scale * 17)
    return [
        (int(j) + 1, float((y - top - mid) / scale))
        for j, mid in zip(k[::2][ok], ((a + b - 1) / 2)[ok])
    ]


def fit(track):
    if len(track) < 5:
        return None
    t, y = np.array(track, dtype=float).T
    t = (t - t[0]) * 1e-6
    if np.ptp(y) < 95 or min(y) > 365 or max(y) < 235 or t[-1] < 0.045:
        return None
    dy = y[:, None] - y[None, :]
    dt = t[None, :] - t[:, None]
    good = (dt > t[-1] * 0.44) & (dy > 40)
    if not np.any(good):
        return None
    speed = float(np.median(dy[good] / dt[good]))
    if not 150 < speed < 4300:
        return None
    projected = t + y / speed
    target = float(np.median(projected))
    err = float(np.median(abs(projected - target)))
    if err > 0.019:
        return None
    return dict(
        t=int(track[0][0] + round(target * 1e6)),
        frames=len(y),
        spread_ms=round(err * 1000, 2),
        speed=round(speed, 1),
    )


class Detector:
    def __init__(self, bar=None):
        self.bar = bar
        self.fixed = bar is not None
        self.hypotheses = Counter()
        self.tracks = [[] for _ in range(8)]
        self.notes = []
        self.n = 0
        self.bar_seen = 0

    def finish_track(self, key, track):
        hit = fit(track)
        if hit:
            self.notes.append(dict(hit, key=str(key), source="期待", auto=True))

    def frame(self, t, a):
        self.n += 1
        if not self.fixed and (not self.bar or self.n % 15 == 0):
            b = find_bar(a)
            if b:
                self.hypotheses[b] += 1
                best, v = self.hypotheses.most_common(1)[0]
                if v >= 2:
                    self.bar = best
                if self.bar and abs(b[1] - self.bar[1]) < 5:
                    self.bar_seen = t
        if self.bar is None:
            return
        if not self.fixed and t - self.bar_seen > 1000000:
            return
        # Only the green channel is needed once the red bar is located.
        gray = a if a.ndim == 2 else a[:, :, 1]
        positions = [[] for _ in range(8)]
        for k, y in locate(gray, self.bar):
            positions[k].append(y)
        for k in range(1, 8):
            current = []
            remaining = list(positions[k])
            for track in self.tracks[k]:
                last, yp = track[-1]
                gap = (t - last) / 1e6
                if gap > 0.105:
                    self.finish_track(k, track)
                    continue
                slope = None
                if len(track) >= 3:
                    tt, yy = track[-min(len(track), 7)]
                    if last > tt:
                        slope = (yy - yp) * 1e6 / (last - tt)
                prediction = yp - gap * (slope if slope is not None else 920.0)
                allowed = [
                    y
                    for y in remaining
                    if -2 <= yp - y <= max(14, gap * 4400 + 6)
                    and (
                        slope is None
                        or abs(y - prediction) <= max(19, gap * max(slope, 400) * 0.65)
                    )
                ]
                if allowed:
                    nxt = min(allowed, key=lambda y: abs(y - prediction))
                    remaining.remove(nxt)
                    track.append((t, nxt))
                if gap > 0.065 and track[-1][0] != t:
                    self.finish_track(k, track)
                else:
                    current.append(track)
            self.tracks[k] = current + [[(t, y)] for y in remaining]

    def result(self):
        for k in range(1, 8):
            for tr in self.tracks[k]:
                self.finish_track(k, tr)
            self.tracks[k] = []
        result = []
        seen = {}
        for e in sorted(self.notes, key=lambda n: (n["t"], n["key"])):
            old = seen.get(e["key"])
            if old is not None and e["t"] - old["t"] < 55000:
                if old["frames"] < e["frames"]:
                    old.update(e)
            else:
                result.append(e)
                seen[e["key"]] = e
        return sorted(result, key=lambda n: n["t"])


def scan(path, box, begin=0, end=None, bar=None, progress=lambda n: None, cancel=lambda: False):
    detector = Detector(bar)
    x, y, w, h = box
    with av.open(str(path)) as c:
        s = c.streams.video[0]
        s.cctx.thread_count = 4
        s.cctx.thread_type = "FRAME"
        zero = s.start_time or 0
        limit = end or c.duration
        if begin > 3000000:
            c.seek(zero + int((begin - 3000000) / 1e6 / s.time_base), stream=s)
        last = -1
        for f in c.decode(s):
            if cancel():
                return None
            if f.pts is None:
                continue
            t = round((f.pts - zero) * s.time_base * 1e6)
            if t < begin - 3000000:
                continue
            if t >= limit:
                break
            if (
                detector.bar
                and (detector.fixed or (detector.n + 1) % 15)
                and f.format.name in ("yuv420p", "yuvj420p", "nv12")
            ):
                plane = f.planes[0]
                src = np.frombuffer(plane, dtype=np.uint8).reshape(-1, plane.line_size)
            else:
                src = f.to_ndarray(format="bgr24")
            detector.frame(t, src[y : y + h, x : x + w])
            p = max(0, min(100, int(100 * (t - begin) / max(1, limit - begin))))
            if p != last:
                progress(p)
                last = p
    return [e for e in detector.result() if begin <= e["t"] < limit], detector.bar
