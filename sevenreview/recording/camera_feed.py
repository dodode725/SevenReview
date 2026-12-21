"""DirectShow negotiation and bounded, continuously drained camera capture."""

import threading
import time
from collections import deque
from contextlib import closing

import av
import cv2

NS = 1_000_000_000
now = time.perf_counter_ns


def cameras():
    from cv2_enumerate_cameras import enumerate_cameras

    return [(int(d.index), d.name) for d in enumerate_cameras(cv2.CAP_DSHOW)]


def camera_size(cfg):
    return {480: (640, 480), 720: (1280, 720), 1080: (1920, 1080)}[cfg.get("cam_height", 720)]


def directshow(cfg, stop):
    idx, name = cfg["camera"]
    devices = cameras()
    if (idx, name) not in devices:
        raise RuntimeError("選択したカメラが見つかりません")
    ordinal = [i for i, n in devices if n == name].index(idx)
    w, h = camera_size(cfg)
    # Request size AND interval in one media type negotiation. At HD this
    # avoids negotiating a slow YUY2 mode on some USB cameras.
    opts = {
        "video_size": f"{w}x{h}",
        "framerate": "30",
        "video_device_number": str(ordinal),
        "rtbufsize": "8M",
        "analyzeduration": "1",
        "probesize": "32768",
    }
    try:
        src = av.open("video=" + name, format="dshow", options=opts, timeout=(4, 2))
    except (OSError, ValueError, av.error.FFmpegError) as ex:
        if stop.is_set():
            return
        yield from compatible(cfg, stop, ex)
        return
    with src:
        v = src.streams.video[0]
        mode = f"DirectShow / {v.cctx.name.upper()}"
        if (
            cfg.get("low_feed")
            and v.cctx.name == "mjpeg"
            and (v.cctx.width, v.cctx.height) == (w, h)
        ):
            for p in src.demux(v):
                if stop.is_set():
                    return
                if p.size:
                    yield p, mode + " / COPY"
            return
        for f in src.decode(v):
            if stop.is_set():
                return
            yield (f if cfg.get("low_feed") else f.to_ndarray(format="bgr24")), mode


def compatible(cfg, stop, original):
    # Some devices reject the FFmpeg graph. Set MJPG last because OpenCV
    # rebuilds the graph when the size or rate is set.
    cap = cv2.VideoCapture(cfg["camera"][0], cv2.CAP_DSHOW)
    try:
        if not cap.isOpened():
            raise RuntimeError(
                "カメラを開けません。ほかのアプリの使用状況を確認してください。"
            ) from original
        w, h = camera_size(cfg)
        for key, val in [
            (cv2.CAP_PROP_FRAME_WIDTH, w),
            (cv2.CAP_PROP_FRAME_HEIGHT, h),
            (cv2.CAP_PROP_FPS, 30),
            (cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")),
        ]:
            if stop.is_set():
                return
            cap.set(key, val)
        fmt = int(cap.get(cv2.CAP_PROP_FOURCC))
        fourcc = "".join(chr(fmt >> (i * 8) & 255) for i in range(4)).strip(chr(0)) or "UNKNOWN"
        while not stop.is_set():
            ok, im = cap.read()
            if not ok:
                raise RuntimeError("カメラの映像を受信できません。")
            yield im, "互換 / " + fourcc
    finally:
        cap.release()


def simulated(grab, stop):
    start = now()
    i = 0
    while not stop.is_set():
        dt = (start + i * NS // 30 - now()) / NS
        if dt > 0:
            time.sleep(dt)
        yield grab(), "SIMULATION"
        i += 1


class CameraFeed:
    """Keep the acquisition clock independent of the renderer and encoders."""

    def __init__(self, cfg, grab=None):
        self.cfg = cfg.copy()
        self.cv = threading.Condition()
        self.stop = threading.Event()
        self.buffer = deque(maxlen=1 if cfg.get("low_feed") else 6)
        self.times = deque(maxlen=61)
        self.error = None
        self.count = 0
        self.mode = ""
        self.started = now()
        self.thread = threading.Thread(target=self._run, args=(grab,), daemon=True)
        self.thread.start()

    def _run(self, grab):
        if self.cfg.get("low_feed"):
            from sevenreview.recording.playlow import background

            background()
        try:
            with closing(
                simulated(grab, self.stop) if grab is not None else directshow(self.cfg, self.stop)
            ) as frames:
                for im, mode in frames:
                    if self.stop.is_set():
                        break
                    if im is None:
                        raise RuntimeError("カメラから画像が届きません。")
                    ts = now()
                    with self.cv:
                        self.count += 1
                        self.mode = mode
                        self.buffer.append((self.count, ts, im))
                        self.times.append(ts)
                        self.cv.notify_all()
                if not self.stop.is_set():
                    raise RuntimeError("カメラの接続が切れました。")
        except Exception as ex:
            with self.cv:
                if not self.stop.is_set():
                    self.error = ex
                self.cv.notify_all()

    def snapshot(self):
        with self.cv:
            if self.error:
                raise self.error
            return self.buffer[-1] if self.buffer else None

    def fps(self):
        with self.cv:
            if len(self.times) < 3:
                return 0.0
            if now() - self.times[-1] > NS:
                return 0.0
            return (len(self.times) - 1) * NS / max(1, self.times[-1] - self.times[0])

    def at(self, target, stop, previous=0):
        # Pick the closest frame to each tick; never accumulate an unbounded queue.
        with self.cv:
            while not self.error and not stop.is_set():
                if self.buffer and self.buffer[-1][1] >= target and self.buffer[-1][0] > previous:
                    break
                remain = (target + NS // 30 - now()) / NS
                if remain <= 0:
                    break
                self.cv.wait(min(0.025, remain))
            if self.error:
                raise self.error
            if not self.buffer or now() - self.buffer[-1][1] > NS * 2:
                raise RuntimeError("手元映像の受信が2秒以上停止しました。")
            # Keep contiguous camera frames through normal USB delivery jitter.
            # Drop old frames if the encoder falls behind by more than a frame.
            if previous:
                for sample in self.buffer:
                    if sample[0] > previous and abs(sample[1] - target) <= NS // 30:
                        return sample
                if self.buffer[-1][0] <= previous:
                    return self.buffer[-1]
            return min(self.buffer, key=lambda v: abs(v[1] - target))

    def close(self, wait=True):
        self.stop.set()
        if wait:
            self.thread.join(3)
