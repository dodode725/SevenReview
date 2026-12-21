"""Select a display and crop in source coordinates."""

import re
import time
from collections.abc import Sequence

import numpy as np

DEFAULT_LANE = [0, 0, 0.32, 1]
DEFAULT_KEYS = [0, 0.65, 0.32, 0.2]
FULL = [0, 0, 1, 1]


def monitors() -> list[tuple[int, ...]]:
    import dxcam

    return [
        tuple(map(int, m))
        for m in re.findall(
            r"Device\[(\d+)\] Output\[(\d+)\]: Res:\((\d+), (\d+)\)", dxcam.output_info()
        )
    ]


def rect(box: Sequence[float], w: int, h: int) -> tuple[int, int, int, int]:
    """Convert a normalized crop to exclusive pixel bounds."""
    x, y, a, b = box
    x1 = max(0, round(x * w))
    y1 = max(0, round(y * h))
    x2 = min(w, round((x + a) * w))
    y2 = min(h, round((y + b) * h))
    if x2 - x1 < 4 or y2 - y1 < 4:
        raise ValueError("切り抜き範囲が小さすぎます")
    return x1, y1, x2, y2


def crop(frame: np.ndarray, box: Sequence[float]) -> np.ndarray:
    x, y, r, b = rect(box, frame.shape[1], frame.shape[0])
    return frame[y:b, x:r]


def grabber(cfg, color="BGR"):
    import dxcam

    dev, out, w, h = cfg["monitor"]
    if tuple(cfg["monitor"]) not in monitors():
        raise ValueError("画面構成が変更されました。録画設定を開き直してください")
    region = rect(cfg["region"], w, h)
    return dxcam.create(device_idx=dev, output_idx=out, output_color=color, region=region)


def still(cfg: dict) -> np.ndarray:
    g = grabber(cfg)
    try:
        for _ in range(80):
            a = g.grab(new_frame_only=False)
            if a is not None:
                return a
            time.sleep(0.02)
        raise RuntimeError("画面の取得に失敗しました。ボーダーレス表示を試してください")
    finally:
        g.release()
