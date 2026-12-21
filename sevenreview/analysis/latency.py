"""Common-clock optical input probe. Never stores pixels or audio."""

import csv
import ctypes
import os
import time
import wave
from bisect import bisect_left, bisect_right
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from sevenreview.analysis.lane_notes import find_bar

VERSION = 2
WINDOW = 300.0
MIN_HITS = 20


def pct(seq, q=50):
    if not len(seq):
        return None
    return round(float(np.percentile(seq, q)), 2)


class Load:
    """Windows total CPU and optional NVIDIA device 0. Called outside capture threads."""

    def __init__(self):
        self.last = None
        self.gpu = None
        try:
            lib = ctypes.WinDLL(str(Path(os.environ["SystemRoot"]) / "System32/nvml.dll"))
            if lib.nvmlInit_v2() == 0:
                self.device = ctypes.c_void_p()
                if not lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.device)):
                    self.gpu = lib
                else:
                    lib.nvmlShutdown()
        except (KeyError, AttributeError, OSError):
            pass
        self.sample()

    def sample(self):
        cpu = gpu = enc = None
        try:
            times = [ctypes.c_ulonglong() for _ in range(3)]
            if ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x) for x in times)):
                idle, k, u = [x.value for x in times]
                total = k + u
                if self.last and total > self.last[1]:
                    cpu = round(100 * (1 - (idle - self.last[0]) / (total - self.last[1])), 1)
                self.last = (idle, total)
        except (AttributeError, OSError):
            pass
        if self.gpu:
            try:
                pair = (ctypes.c_uint * 2)()
                if not self.gpu.nvmlDeviceGetUtilizationRates(self.device, pair):
                    gpu = int(pair[0])
                a = ctypes.c_uint()
                b = ctypes.c_uint()
                if not self.gpu.nvmlDeviceGetEncoderUtilization(
                    self.device, ctypes.byref(a), ctypes.byref(b)
                ):
                    enc = a.value
            except (AttributeError, OSError):
                pass
        return cpu, gpu, enc

    def close(self):
        if self.gpu:
            self.gpu.nvmlShutdown()
            self.gpu = None


class Probe:
    def __init__(self):
        self.bar = None
        self.next_search = 0
        self.prev = None
        self.last_line = -5000
        self.samples = []
        self.load = []
        self.cost = []
        self.camera = []
        self.detected = False

    def observe(self, t, roi):
        # t is the completion of the real screen grab, in ms. Never a duplicated PTS.
        if t >= self.next_search:
            b = find_bar(roi)
            self.next_search = t + (450 if b else 180)
            if b and b[1] + b[2] * 0.18 >= roi.shape[0]:
                b = None
            # A hit flare can split the red bar into several short segments.
            if b and self.bar and abs(self.bar[1] - b[1]) < 6 and b[2] <= self.bar[2] + 3:
                self.last_line = t
            elif b:
                self.bar = b
                self.last_line = t
            elif t - self.last_line > 1500:
                self.bar = None
        bar = self.bar
        mask = None
        change = None
        if bar:
            x, y, w = bar
            s = w / 432
            if x + w <= roi.shape[1] and y + 72 * s < roi.shape[0]:
                mask = 0
                white = []
                black = []
                for i in range(7):
                    cx = x + (118 + 48 * i) * s
                    cy = y + (41 if i % 2 else 47) * s
                    patch = roi[
                        round(cy - 24 * s) : round(cy + 24 * s),
                        round(cx - 14 * s) : round(cx + 14 * s),
                    ]
                    b, g, r, _ = cv2.mean(patch)
                    (black if i % 2 else white).append(g)
                    cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b
                    if cr > (139 if i % 2 else 132):
                        mask |= 1 << i
                # White and black key rows must be present. Avoid menus and scene changes.
                if max(white) - min(black) < 18:
                    mask = None
                area = roi[max(0, int(y - 600 * s)) : int(y + 74 * s), x : x + w]
                small = cv2.resize(area, (96, 144), interpolation=cv2.INTER_NEAREST)
                if self.prev is not None:
                    change = round(sum(cv2.mean(cv2.absdiff(small, self.prev))[:3]) / 3, 3)
                self.prev = small
        if mask is None:
            self.prev = None
        else:
            self.detected = True
        self.samples.append((round(t, 3), mask, change))

    def measure(self, events, duration):
        rows = self.samples
        times = [q[0] for q in rows]
        flashes = [[] for _ in range(7)]
        holds = []
        gaps = []
        invalid = []
        quiet = None
        prior = None

        def add(seq, a, b):
            if b - a >= 99.5:
                seq.append((a, b))

        for i, (t, mask, change) in enumerate(rows):
            if i:
                prev = times[i - 1]
                add(gaps, prev, t)
                if mask is not None and prior is not None:
                    for k in range(7):
                        if mask & ~prior & (1 << k):
                            flashes[k].append(t)
                else:
                    invalid.append((prev, t))
                if (
                    mask is not None
                    and prior is not None
                    and change is not None
                    and change < 0.3
                    and t - prev < 100
                ):
                    if quiet is None:
                        quiet = prev
                elif quiet is not None:
                    add(holds, quiet, prev)
                    quiet = None
            prior = mask
        if quiet is not None:
            add(holds, quiet, times[-1])
        if times:
            add(gaps, 0, times[0])
            add(gaps, times[-1], duration)
        stops = sorted(
            [(a, b, "取得停止") for a, b in gaps]
            + [
                (a, b, "映像静止")
                for a, b in holds
                if any(a - 300 <= e["t"] / 1000 <= b + 100 for e in events)
            ]
        )
        bad_end = [b for a, b in invalid]
        results = []
        seen = Counter()
        for hit in events:
            if hit["key"] not in "1234567":
                continue
            t = hit["t"] / 1000
            k = int(hit["key"]) - 1
            end = t + WINDOW
            z = bisect_left(bad_end, t - 20)
            choices = flashes[k][bisect_left(flashes[k], t) : bisect_right(flashes[k], end)]
            state = "採用"
            if hit.get("end", 0) - hit["t"] < 20000:
                state = "短い押下・解放不明"
            elif any(a < end and b >= t - 20 for a, b, _ in stops):
                state = "停止付近"
            elif not times or t - 20 < times[0] or end > times[-1]:
                state = "範囲端"
            elif z < len(invalid) and invalid[z][0] < end:
                state = "鍵盤未検出"
            elif len(choices) != 1:
                state = "点灯なし" if not choices else "複数候補"
            candidate = choices[0] if state == "採用" else None
            # A rejected short press can still be the origin of the same flash.
            for flash in choices:
                seen[(k, flash)] += 1
            results.append([round(t, 3), k + 1, candidate, None, state])
        for row in results:
            t, k, c, _, state = row
            if c is not None:
                if seen[k - 1, c] > 1:
                    row[2] = None
                    row[4] = "対応重複"
                else:
                    row[3] = round(c - t, 3)
        good = [r[3] for r in results if r[3] is not None]
        values = [pct([r[i] for r in self.load if r[i] is not None]) for i in range(1, 4)]
        return dict(
            rows=results,
            stops=stops,
            valid=len(good),
            total=len(results),
            p50=pct(good),
            p95=pct(good, 95),
            p25=pct(good, 25),
            p75=pct(good, 75),
            longest=round(max([b - a for a, b, _ in stops] + [0]), 2),
            samples=len(times),
            visible=sum(r[1] is not None for r in rows),
            interval=pct(np.diff(times), 95),
            encode=pct(self.cost, 95),
            cpu=values[0],
            gpu=values[1],
            nvenc=values[2],
            load=self.load,
            duration=round(duration, 2),
        )

    def save(self, job, meta):
        from sevenreview.core.storage import save
        from sevenreview.input.capture import read_log

        try:
            events = read_log(job.log)
        except ValueError as ex:
            if "DOWN" not in str(ex):
                raise
            events = []
        r = self.measure(events, meta["duration_ns"] / 1e6)
        c = job.cfg
        r.update(
            version=VERSION,
            mode=c["diagnostic"],
            trial=c.get("trial", ""),
            date=time.strftime("%m/%d %H:%M:%S"),
            simulation=meta["simulation"],
            session=job.session.name,
            codec=job.codec,
            profile={k: c.get(k) for k in ("monitor", "region", "lane", "fps")},
            uid=job.cap.uid,
            mapping=job.cap.mapping.copy(),
            camera=meta["stats"].get("camera", {}).get("source_fps"),
            camera_ms=pct(self.camera, 95),
            duplicates=meta["stats"]["game"]["duplicates"],
            audio=bool(c.get("audio")),
            preview=c.get("show_monitor", False),
            mic_peak=None,
        )
        if c.get("audio") and len(c["audio"]) == 3 and c["audio"][2] == "mic":
            try:
                r["mic_peak"] = mic_peak(job.session / "sound.wav", events)
            except (OSError, wave.Error, ValueError, EOFError):
                pass
        export(job.session / "latency.csv", [r])
        with (job.session / "samples.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["画面受信_ms", "点灯ビット_1鍵が最下位", "レーン変化量"])
            w.writerows(self.samples)
        save(job.session / "latency.json", r)
        return r


def mic_peak(path, events):
    # Align high-frequency energy around USB presses. Only aggregate envelopes survive.
    times = [
        r["t"] / 1000 for r in events if r["key"].isdigit() and r.get("end", 0) - r["t"] >= 30000
    ]
    if len(times) < 20:
        return
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        step = rate // 1000
        if rate % 1000 or w.getsampwidth() != 2:
            return
        env = []
        while True:
            data = w.readframes(rate)
            if not data:
                break
            x = np.frombuffer(data, "<i2")[:: w.getnchannels()].astype(np.float32)
            x = np.diff(x, n=2, prepend=x[:2])
            env.extend(
                np.log1p(
                    np.sqrt(np.mean(x[: len(x) // step * step].reshape(-1, step) ** 2, axis=1))
                )
            )
    sig = np.asarray(env)
    hits = [sig[round(t) - 60 : round(t) + 241] for t in times if 61 < t < len(env) - 242]
    if len(hits) < 20:
        return
    a = np.mean(hits, 0)
    if max(a) - np.median(a) > 0.65:
        return int(np.argmax(a)) - 60


def comparison(a, b):
    if not a or not b:
        return None, "A と B をそれぞれ1回以上計測してください。"
    if a.get("mode") != "A" or b.get("mode") != "B":
        return None, "録画なし A と録画あり B を選んでください。"
    if any(
        a.get(k) != b.get(k)
        for k in ("profile", "uid", "mapping", "trial", "simulation", "version")
    ):
        return None, "比較条件が異なります。曲メモ・画面・範囲・fps・専コンをそろえてください。"
    if min(a["valid"], b["valid"]) < MIN_HITS:
        return (
            None,
            "照合不足。各条件で20打以上の照合が必要です。レーンとゲーム内鍵盤の範囲を確認してください。",
        )
    warnings = []
    if min(r["valid"] / r["total"] for r in (a, b)) < 0.6:
        warnings.append("照合率が低いため参考値")
    if max(r["longest"] for r in (a, b)) >= 100:
        warnings.append("停止付近を除外")
    delta = round(b["p50"] - a["p50"], 2)
    if abs(delta) < 1000 / a["profile"]["fps"]:
        warnings.append("差は取得1コマ未満")
    return delta, "　／　".join(warnings)


def export(path, reports):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "条件",
                "セッション",
                "模擬",
                "USB_ms",
                "鍵",
                "点灯_ms",
                "差_ms",
                "結果",
                "中央値_ms",
                "P95_ms",
                "照合数",
                "対象数",
                "最長停止_ms",
                "CPU_%",
                "GPU0_%",
                "NVENC_%",
            ]
        )
        for r in reports:
            for row in r["rows"] or [[None, None, None, None, "入力なし"]]:
                w.writerow(
                    [
                        r["mode"],
                        r["session"],
                        r["simulation"],
                        *row,
                        *[
                            r[k]
                            for k in (
                                "p50",
                                "p95",
                                "valid",
                                "total",
                                "longest",
                                "cpu",
                                "gpu",
                                "nvenc",
                            )
                        ],
                    ]
                )
