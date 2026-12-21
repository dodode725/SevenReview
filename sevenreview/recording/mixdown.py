"""Render archive-friendly MP4 from retained sources. Audio and video share t=0."""

import shutil
import wave
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from sevenreview.analysis.lane_notes import Detector
from sevenreview.analysis.stairs import report
from sevenreview.core.clock import NS
from sevenreview.core.storage import save
from sevenreview.input.capture import KEYS, read_log
from sevenreview.recording.encoding import choose_codec, encode, video_track
from sevenreview.recording.screen import FULL, crop


def put(im, text, x, y, size=0.58, color=(191, 208, 226), thickness=1):
    cv2.putText(im, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, size, color, thickness, cv2.LINE_AA)


def fit(im, src, box):
    x, y, w, h = box
    r = min(w / src.shape[1], h / src.shape[0])
    W = max(1, round(src.shape[1] * r))
    H = max(1, round(src.shape[0] * r))
    X = x + (w - W) // 2
    Y = y + (h - H) // 2
    cv2.resize(src, (W, H), dst=im[Y : Y + H, X : X + W], interpolation=cv2.INTER_LINEAR)
    return [X, Y, W, H]


def field(im, box, color):
    x, y, w, h = box
    im[y : y + h, x : x + w] = color


class Layout:
    def __init__(self, settings, log, simulation=False):
        self.config = settings
        self.log = log
        self.pos = 0
        self.history = []
        self.base = np.zeros((1080, 1920, 3), np.uint8)
        self.base[:] = (20, 15, 11)
        self.lane = (18, 51, 565, 1008)
        self.hand = (605, 51, 1296, 572)
        self.keys = (605, 676, 860, 226)
        for x, y, w, h in (
            self.lane,
            self.hand,
            self.keys,
            (1483, 676, 418, 226),
            (605, 922, 1296, 137),
        ):
            field(self.base, (x, y, w, h), (36, 27, 19))
        for x, y, t in [
            (18, 34, "01   LANE"),
            (605, 34, "02   HAND CAMERA"),
            (605, 659, "03   GAME KEYS"),
            (1483, 659, "04   USB INPUT"),
        ]:
            put(self.base, t, x, y, 0.65, (193, 227, 104), 2)
        put(self.base, "SevenReview  /  1P + SCRATCH", 1530, 34, 0.65)
        if simulation:
            put(self.base, "SIMULATION", 1170, 34, 0.67, (72, 178, 251), 2)
        if not settings["camera"]:
            put(self.base, "CAMERA OFF", 1116, 345, 0.83)
        if not log:
            put(self.base, "NO MAPPED INPUT", 1510, 733, 0.67)
        self.crops = None

    def frame(self, game, hand, t):
        c = self.config
        im = self.base.copy()
        lane = fit(im, crop(game, c["lane"]), self.lane)
        keys = fit(im, crop(game, c["keys"]), self.keys)
        if hand is not None:
            hand = crop(hand, c.get("hand", FULL))
            if c.get("rotate"):
                hand = cv2.rotate(hand, cv2.ROTATE_180)
            handbox = fit(im, hand, self.hand)
        else:
            handbox = list(self.hand)
        if self.crops is None:
            self.crops = [lane, handbox, keys]
        put(
            im,
            f"{t // 60000000:02}:{t // 1000000 % 60:02}.{t % 1000000 // 1000:03}",
            1509,
            884,
            1.15,
            (205, 234, 241),
            2,
        )
        while self.pos < len(self.log) and self.log[self.pos]["t"] <= t:
            self.history.append(self.log[self.pos])
            self.pos += 1
        self.history = [e for e in self.history if max(e["t"] + 1500000, e.get("end", 0)) >= t]
        active = {e["key"] for e in self.history if e.get("end", e["t"] + 50000) > t}
        for i, k in enumerate(KEYS):
            if not self.log:
                break
            x = 1501 + (i % 7) * 55
            y = 705 if i < 7 else 764
            field(im, (x, y, 48, 48), (184, 225, 103) if k in active else (67, 48, 32))
            put(
                im,
                k if i < 7 else ("L", "R")[i - 7],
                x + 13,
                y + 34,
                0.78,
                (22, 34, 23) if k in active else (213, 222, 235),
                2,
            )
        put(im, "USB   /   1.5 s", 622, 960, 0.6)
        put(im, "SC   1 - 7", 622, 1000, 0.56)
        put(im, "NOW", 1830, 948, 0.45)
        for j in range(8):
            y = 935 + j * 15
            field(im, (797, y, 1005, 12), (55, 42, 32) if j % 2 else (49, 37, 27))
            put(im, str(j) if j else "S", 776, y + 11, 0.38)
        for e in self.history:
            y = 935 + (int(e["key"]) if e["key"].isdigit() else 0) * 15
            x = max(797, round(1802 - (t - e["t"]) * 1005 / 1500000))
            r = min(1803, max(x + 5, round(1802 - (t - e.get("end", e["t"])) * 1005 / 1500000)))
            field(im, (x, y, r - x, 12), (229, 188, 97))
        field(im, (1803, 932, 2, 123), (220, 240, 250))
        return im


def input_events(folder, meta):
    name = meta.get("log")
    if not name:
        return []
    try:
        return read_log(folder / Path(name).name)
    except ValueError as e:
        if "DOWN" in str(e):
            return []
        raise


def compose(folder, meta, notify=lambda *_: None, cancel=None):
    folder = Path(folder)
    c = meta["settings"]
    fps = c["fps"]
    events = input_events(folder, meta)
    layout = Layout(c, events, meta.get("simulation"))
    detector = Detector()
    num = meta["stats"]["game"]["frames"]
    codec = choose_codec(c.get("cpu", False))
    if shutil.disk_usage(folder).free < max(100 * 1024**2, meta["duration_ns"] / NS * 2600000):
        raise RuntimeError("合成の空き容量が不足しています。素材は保存済みです")
    output = folder / "review.mp4"
    v = 1
    while output.exists():
        v += 1
        output = folder / f"review_{v}.mp4"
    partial = output.with_suffix(".partial.mp4")
    with ExitStack() as stack:
        game = stack.enter_context(av.open(str(folder / "game.mp4")))
        videos = game.decode(video=0)
        if c.get("play_low"):
            from sevenreview.recording.playlow import hold

            videos = hold(videos, fps, num)
        if c["camera"]:
            cam = stack.enter_context(av.open(str(folder / "camera.mp4")))
            hands = cam.decode(video=0)
            hfps = meta["stats"]["camera"]["fps"]
            if c.get("play_low"):
                hands = hold(hands, hfps, meta["stats"]["camera"]["frames"])
        out = stack.enter_context(av.open(str(partial), "w", options={"movflags": "+faststart"}))
        stream = video_track(out, codec, 1920, 1080, fps)
        if c["audio"]:
            wav = stack.enter_context(wave.open(str(folder / "sound.wav"), "rb"))
            rate = wav.getframerate()
            audio = out.add_stream("aac", rate=rate)
            audio.cctx.layout = "stereo"
            audio.cctx.bit_rate = 192000
            count = 0
        hand = None
        previous = -1
        lastprogress = -1
        for n in range(num):
            if cancel and cancel.is_set():
                raise RuntimeError("合成を中止しました。素材から再合成できます")
            try:
                frame = next(videos).to_ndarray(format="bgr24")
            except StopIteration:
                raise RuntimeError("画面の素材が途中で終了しました")
            if c["camera"]:
                target = max(0, round((n / fps + c.get("cam_ms", 0) / 1000) * hfps))
                while previous < target:
                    f = next(hands, None)
                    if f is None:
                        break
                    hand = f.to_ndarray(format="bgr24")
                    previous += 1
            t = round(n * 1000000 / fps)
            image = layout.frame(frame, hand, t)
            if detector is not None:
                try:
                    detector.frame(t, crop(frame, c["lane"]))
                except (ValueError, IndexError, cv2.error):
                    detector = None
            encode(out, stream, image, n)
            if c["audio"]:
                until = round((n + 1) * rate / fps)
                while count < until:
                    samples = min(1024, until - count)
                    buf = wav.readframes(samples).ljust(samples * 4, b"\x00")
                    a = av.AudioFrame.from_ndarray(
                        np.frombuffer(buf, dtype="<i2").reshape(1, -1),
                        format="s16",
                        layout="stereo",
                    )
                    a.pts = count
                    a.time_base = Fraction(1, rate)
                    a.sample_rate = rate
                    for p in audio.encode(a):
                        out.mux(p)
                    count += samples
            percent = int((n + 1) * 100 / num)
            if percent != lastprogress:
                notify("progress", percent)
                lastprogress = percent
        encode(out, stream)
        if c["audio"]:
            for p in audio.encode():
                out.mux(p)
    partial.replace(output)
    data = dict(
        schema="SevenReview2",
        crops=layout.crops,
        log=meta.get("log"),
        stats=meta["stats"],
        simulation=meta.get("simulation", False),
        settings=c,
        codec=codec,
    )
    if meta.get("review_id"):
        data["review_id"] = meta["review_id"]
    data["auto_notes"] = (
        [e for e in detector.result() if 0 <= e["t"] < num * 1000000 / fps] if detector else []
    )
    save(output.with_suffix(".json"), data)
    text = "模擬入力\n" if meta.get("simulation") else ""
    if data["auto_notes"] and events:
        from sevenreview.analysis.timing import make_rows, relevant, write_rows

        expected = data["auto_notes"]
        rows = make_rows(expected, events)
        write_rows(output.with_name(output.stem + "_timing.csv"), rows, 50)
        text += "映像推定・7鍵のみ。実入力 − 推定到達時刻。公式判定とは別です。\n"
        actual = relevant(expected, events)
        text += (
            report(expected, actual, 50000, 12000)
            if actual
            else "対象区間に実入力なし\n" + report([], events, 50000, 12000)
        )
    else:
        text += (
            report([], events, 50000, 12000)
            if events
            else "割り当て済みUSB入力なし。映像から手動で記録してください。"
        )
    output.with_suffix(".txt").write_text(text, encoding="utf-8-sig")
    return output
