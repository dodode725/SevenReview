"""MediaPipe runs locally. No detected landmark is ever promoted to a press."""

from pathlib import Path

import numpy as np
from PySide6.QtGui import QImage


class Tracker:
    def __init__(self):
        path = Path(__file__).resolve().parents[2] / "hand_landmarker.task"
        if not path.is_file():
            raise ValueError(
                "指先追跡には別途モデルが必要です。README の「指先追跡」をご覧ください。"
            )
        try:
            import mediapipe as mp
        except ImportError as exc:
            raise ValueError(
                "指先追跡には MediaPipe が必要です。README の「指先追跡」をご覧ください。"
            ) from exc
        self.mp = mp
        self.v = mp.tasks.vision
        model = path.read_bytes()
        self.options = self.v.HandLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_buffer=model),
            running_mode=self.v.RunningMode.VIDEO,
            num_hands=2,
            min_hand_detection_confidence=0.4,
            min_hand_presence_confidence=0.5,
            min_tracking_confidence=0.45,
        )
        self.engine = None
        self.last = -100

    def detect(self, hand, boxes, index, pts_us):
        timestamp_ms = round(pts_us / 1000)
        if (
            self.engine is None
            or index <= self.last
            or index - self.last > 10
            or timestamp_ms <= self.last_ms
        ):
            self.close()
            self.engine = self.v.HandLandmarker.create_from_options(self.options)
        self.last = index
        self.last_ms = timestamp_ms
        img = hand.convertToFormat(QImage.Format_RGB888)
        data = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(
            img.height(), img.bytesPerLine()
        )
        rgb = np.ascontiguousarray(data[:, : img.width() * 3].reshape(img.height(), img.width(), 3))
        frame = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb)
        r = self.engine.detect_for_video(frame, timestamp_ms)
        dots = []
        hits = []
        for n, lms in enumerate(r.hand_landmarks):
            # Unmirrored overhead camera. Handedness remains a hypothesis.
            h = r.handedness[n][0]
            side = ("右" if h.category_name == "Right" else "左") if h.score >= 0.78 else "?"
            for tip, finger in zip([4, 8, 12, 16, 20], "親人中薬小"):
                p = lms[tip]
                prev = lms[tip - 1]
                if not (0.035 < p.x < 0.965 and 0.075 < p.y < 0.965):
                    continue
                if any(v is not None and v < 0.65 for v in (p.visibility, p.presence)):
                    continue
                if (p.x - prev.x) ** 2 + (p.y - prev.y) ** 2 < 0.00012:
                    continue
                if any(
                    (p.x - q.x) ** 2 + (p.y - q.y) ** 2 < 0.0008
                    for hand2 in r.hand_landmarks
                    for q in hand2
                    if q is not p and q is not prev
                ):
                    continue
                name = side + finger
                dots.append((p.x, p.y, name))
                keys = [
                    k
                    for k, (x, y, w, b) in boxes.items()
                    if x <= p.x <= x + w and y <= p.y <= y + b
                ]
                if len(keys) == 1:
                    hits.append(name + "≈" + keys[0])
        status = "  ".join(hits) or ("領域内の候補なし" if boxes else "鍵領域を指定")
        return (
            dots,
            f"位置候補 {len(r.hand_landmarks)} 手  ・  "
            + status
            + "  ｜  遮蔽は不明・押下判定なし",
        )

    def close(self):
        if self.engine:
            self.engine.close()
        self.engine = None
