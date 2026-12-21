"""Bounded video work. Only acquisition and encoding threads run below normal."""

import ctypes
import math
import threading
import time
from contextlib import ExitStack
from fractions import Fraction

import av
import cv2
import numpy as np

from sevenreview.core.clock import NS
from sevenreview.recording import encoding
from sevenreview.recording import screen as display_capture
from sevenreview.recording.camera_feed import CameraFeed, camera_size

now = time.perf_counter_ns
FLAGS = {"movflags": "frag_keyframe+empty_moov+default_base_moof"}


def background() -> bool:
    try:
        k = ctypes.windll.kernel32
        k.GetCurrentThread.restype = ctypes.c_void_p
        return bool(k.SetThreadPriority(ctypes.c_void_p(k.GetCurrentThread()), -1))
    except (AttributeError, OSError):
        return False


def resolve(settings: dict) -> dict:
    """Operate in physical pixels within the user's selected monitor region."""
    c = settings.copy()
    if not c.get("play_low") or c.get("low_resolved"):
        return c
    c.update(show_monitor=False, low_resolved=True)
    if not c.get("lane_only", True):
        return c
    W, H = c["monitor"][2:]
    x, y, r, b = display_capture.rect(c["region"], W, H)
    w, h = r - x, b - y
    boxes = {k: display_capture.rect(c[k], w, h) for k in ("lane", "keys")}
    pad = round(w * 0.04)
    left = max(0, min(box[0] for box in boxes.values()) - pad)
    right = min(w, max(box[2] for box in boxes.values()) + pad)
    if (right - left) % 2:
        if right < w:
            right += 1
        elif left:
            left -= 1
    c["region"] = [(x + left) / W, y / H, (right - left) / W, h / H]
    for key, (a, t, z, u) in boxes.items():
        c[key] = [(a - left) / (right - left), t / h, (z - a) / (right - left), (u - t) / h]
    return c


def track(out, codec, w, h, fps, fmt):
    s = encoding.video_track(out, codec, w, h, fps)
    s.cctx.time_base = Fraction(1, fps)
    if codec == "h264_nvenc":
        s.cctx.pix_fmt = fmt
        s.cctx.options = {
            "preset": "p1",
            "tune": "ull",
            "rc": "vbr",
            "cq": "20",
            "zerolatency": "1",
            "rc-lookahead": "0",
        }
    else:
        s.cctx.options = {**s.cctx.options, "threads": "2"}
    out.start_encoding()
    return s


def write(out, stream, a, index, fps):
    if isinstance(a, av.Packet):
        a.stream = stream
        a.pts = a.dts = index
        a.time_base = Fraction(1, fps)
        a.duration = 1
        a.is_keyframe = True
        out.mux(a)
        return
    if isinstance(a, av.VideoFrame):
        f = a
    else:
        f = av.VideoFrame.from_ndarray(
            np.ascontiguousarray(a), format="bgra" if a.shape[2] == 4 else "bgr24"
        )
    f.pts = index
    f.time_base = Fraction(1, fps)
    for p in stream.encode(f):
        out.mux(p)


class Latest:
    """Single replaceable slot. Closing drains at most one pending sample."""

    def __init__(self):
        self.cv = threading.Condition()
        self.item = None
        self.closed = False
        self.drops = 0

    def put(self, item):
        with self.cv:
            if self.item is not None:
                self.drops += 1
            self.item = item
            self.cv.notify()

    def take(self):
        with self.cv:
            self.cv.wait_for(lambda: self.item is not None or self.closed)
            item, self.item = self.item, None
            return item

    def close(self):
        with self.cv:
            self.closed = True
            self.cv.notify_all()


def metrics(times: list[int]) -> dict:
    dt = np.diff(times) / 1e6
    return dict(
        interval_p95_ms=round(float(np.percentile(dt, 95)), 2) if dt.size else None,
        interval_p99_ms=round(float(np.percentile(dt, 99)), 2) if dt.size else None,
        interval_max_ms=round(float(dt.max()), 2) if dt.size else None,
        over_25ms=int((dt > 25).sum()),
        over_33ms=int((dt > 33.34).sum()),
    )


def frames(job, fps: int) -> int:
    return max(1, math.ceil((job.end_ns - job.start_ns) * fps / NS))


def screen(job):
    priority = background()
    fps = job.cfg["fps"]
    with ExitStack() as stack:
        if job.sources:

            def grab():
                return display_capture.crop(job.sources["game"](), job.cfg["region"])
        else:
            g = display_capture.grabber(job.cfg, "BGRA" if job.codec == "h264_nvenc" else "BGR")
            stack.callback(g.release)

            def grab():
                return g.grab(new_frame_only=False, copy=True)

        for _ in range(60):
            if job.stop_event.is_set():
                return
            first = grab()
            if first is not None:
                break
            job.stop_event.wait(0.03)
        if first is None:
            raise RuntimeError("画面が取得できません。")
        h0, w0 = first.shape[:2]
        w, h = encoding.size_for(w0, h0)
        fmt = "bgra" if first.shape[2] == 4 else "yuv420p"
        out = stack.enter_context(av.open(str(job.session / "game.mp4"), "w", options=FLAGS))
        s = track(out, job.codec, w, h, fps, fmt)
        latest = Latest()
        cost = []
        times = []

        def consume():
            background()
            while True:
                item = latest.take()
                if item is None:
                    break
                n, a = item
                start = now()
                if a.shape[:2] != (h, w):
                    a = cv2.resize(a, (w, h))
                write(out, s, a, n if cost else 0, fps)
                ms = (now() - start) / 1e6
                cost.append(ms)
                if job.probe:
                    job.probe.cost.append(ms)
            encoding.encode(out, s)

        worker = threading.Thread(target=job.guarded, args=(consume,), daemon=True)
        worker.start()
        try:
            job.ready.put("game")
            job.go.wait()
            if not job.start_ns:
                return
            n = 0
            missing = 0
            while not job.stop_event.is_set():
                due = job.start_ns + round(n * NS / fps)
                wait = (due - now()) / NS
                if wait > 0:
                    time.sleep(wait)
                if job.stop_event.is_set():
                    break
                a = grab()
                stamp = now()
                if job.stop_event.is_set():
                    break
                index = max(n, (stamp - job.start_ns) * fps // NS)
                n = index + 1
                if a is None:
                    missing += 1
                    if missing > 2 * fps:
                        raise RuntimeError("画面を2秒以上取得できません。")
                    continue
                missing = 0
                times.append(stamp)
                latest.put((index, a))
                job.game_counts = (n, len(times), n - len(times) + latest.drops)
                if job.probe:
                    roi = display_capture.crop(a, job.cfg["lane"])
                    job.probe.observe((stamp - job.start_ns) / 1e6, roi[:, :, :3])
        finally:
            latest.close()
            worker.join()
        if not cost:
            return
        goal = frames(job, fps)
        job.stats["game"] = dict(
            frames=goal,
            encoded_frames=len(cost),
            fps=fps,
            reads=len(times),
            duplicates=max(0, goal - len(cost)),
            queue_drops=latest.drops,
            missed_ticks=max(0, goal - len(times)),
            width=w,
            height=h,
            source_width=w0,
            source_height=h0,
            pixel_format=fmt,
            below_normal=priority,
            encode_p95_ms=round(float(np.percentile(cost, 95)), 2),
            **metrics(times),
        )


def camera(job):
    background()
    fps = 30
    with ExitStack() as stack:
        feed = CameraFeed(
            dict(job.cfg, low_feed=True), job.sources["camera"] if job.sources else None
        )
        job.camera_feed = feed
        stack.callback(feed.close)
        while not job.stop_event.is_set():
            first = feed.snapshot()
            if first:
                break
            job.stop_event.wait(0.01)
        if job.stop_event.is_set():
            return
        raw = first[2]
        packet = isinstance(raw, av.Packet)
        if packet:
            w0, h0 = raw.stream.cctx.width, raw.stream.cctx.height
        elif isinstance(raw, av.VideoFrame):
            w0, h0 = raw.width, raw.height
        else:
            h0, w0 = raw.shape[:2]
        w, h = (w0, h0) if packet else encoding.size_for(w0, h0, camera_size(job.cfg))
        out = stack.enter_context(av.open(str(job.session / "camera.mp4"), "w", options=FLAGS))
        if packet:
            s = out.add_stream("mjpeg", rate=fps)
            s.cctx.width = w
            s.cctx.height = h
            s.cctx.pix_fmt = "yuvj420p"
            s.time_base = Fraction(1, fps)
            out.start_encoding()
        else:
            s = track(out, job.codec, w, h, fps, "yuv420p")
        job.ready.put("camera")
        job.go.wait()
        if not job.start_ns:
            return
        prev = last = -1
        times = []
        skipped = 0
        initial = feed.count
        while not job.stop_event.is_set():
            with feed.cv:
                feed.cv.wait_for(
                    lambda: feed.count > prev or feed.error or job.stop_event.is_set(), 0.08
                )
                idx, ts, a = feed.snapshot()
            if job.stop_event.is_set():
                break
            if now() - ts > 2 * NS:
                raise RuntimeError("手元映像が2秒以上停止しました。")
            if idx <= prev:
                continue
            if prev >= 0:
                skipped += idx - prev - 1
            prev = idx
            n = max(0, round((ts - job.start_ns) * fps / NS)) if times else 0
            if n <= last:
                continue
            if job.probe and times:
                job.probe.camera.append((ts - times[-1]) / 1e6)
            if not packet and (w, h) != (w0, h0):
                a = (
                    a.reformat(width=w, height=h, format="yuv420p")
                    if isinstance(a, av.VideoFrame)
                    else cv2.resize(a, (w, h))
                )
            write(out, s, a, n, fps)
            times.append(ts)
            last = n
        received = max(0, feed.count - initial)
        feed.close(False)
        if not packet:
            encoding.encode(out, s)
        if not times:
            raise RuntimeError("カメラ映像を保存できませんでした。")
        goal = frames(job, fps)
        job.stats["camera"] = dict(
            frames=goal,
            encoded_frames=len(times),
            fps=fps,
            reads=len(times),
            duplicates=max(0, goal - len(times)),
            queue_drops=skipped,
            width=w,
            height=h,
            received=received,
            source_fps=round(received * NS / max(1, job.end_ns - job.start_ns), 2),
            capture_format=feed.mode,
            source_width=w0,
            source_height=h0,
            passthrough=packet,
            **metrics(times),
        )


def hold(decoded, fps: int, total: int):
    """Expand gaps by presentation timestamp only when exporting, never while playing."""
    it = iter(decoded)
    last = next(it, None)
    if last is None:
        raise RuntimeError("素材に映像フレームがありません。")
    index = 0
    for f in it:
        boundary = min(total, round(f.pts * f.time_base * fps))
        while index < boundary:
            yield last
            index += 1
        last = f
    while index < total:
        yield last
        index += 1
