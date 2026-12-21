"""Choose and configure the video encoder for recording and export."""

from fractions import Fraction

import av
import numpy as np


def size_for(w: int, h: int, limit: tuple[int, int] = (1920, 1080)) -> tuple[int, int]:
    scale = min(1, limit[0] / w, limit[1] / h)
    return max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2)


def encoder(codec: str, w: int, h: int, fps: int) -> None:
    c = av.CodecContext.create(codec, "w")
    c.width = w
    c.height = h
    c.pix_fmt = "yuv420p"
    c.time_base = Fraction(1, fps)
    c.open()


def choose_codec(force_cpu: bool = False) -> str:
    if not force_cpu:
        try:
            encoder("h264_nvenc", 1920, 1080, 60)
            return "h264_nvenc"
        except Exception:
            pass
    encoder("libx264", 1920, 1080, 60)
    return "libx264"


def video_track(out, codec, w, h, fps):
    s = out.add_stream(codec, rate=fps)
    c = s.cctx
    c.width = w
    c.height = h
    c.pix_fmt = "yuv420p"
    c.gop_size = fps
    c.max_b_frames = 0
    c.bit_rate = int(min(24000000, max(2400000, w * h * fps * 0.135)))
    c.options = (
        {"preset": "p3", "tune": "ll", "rc": "vbr", "cq": "20"}
        if codec == "h264_nvenc"
        else {"preset": "ultrafast", "tune": "zerolatency", "crf": "19", "threads": "4"}
    )
    return s


def encode(out, stream, frame=None, index=0):
    f = None
    if frame is not None:
        f = av.VideoFrame.from_ndarray(np.ascontiguousarray(frame), format="bgr24")
        f.pts = index
        f.time_base = Fraction(1, stream.average_rate)
    for p in stream.encode(f):
        out.mux(p)
