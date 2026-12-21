"""Clock-following, pitch-changing local playback of the selected video's first audio stream."""

import threading
import time

import av
import numpy as np


class Player:
    def __init__(self, notify):
        self.current = None
        self.notify = notify
        self.lock = threading.Lock()

    def stop(self):
        if self.current:
            self.current.set()
        self.current = None

    def play(self, path, us, rate, origin, offset):
        self.stop()
        token = threading.Event()
        self.current = token
        threading.Thread(
            target=self._worker, args=(token, str(path), us, rate, origin, offset), daemon=True
        ).start()

    def _worker(self, token, path, us, rate, origin, offset):
        try:
            with self.lock:
                if token.is_set():
                    return
                import pyaudiowpatch as pa

                with (
                    av.open(path, options={"protocol_whitelist": "file"}) as src,
                    pa.PyAudio() as p,
                ):
                    if not src.streams.audio:
                        return
                    audio = src.streams.audio[0]
                    target = (us + offset) / 1e6
                    src.seek(max(0, int((target - 0.15) / audio.time_base)), stream=audio)
                    hz = int(p.get_default_output_device_info()["defaultSampleRate"])
                    conv = av.AudioResampler(format="s16", layout="stereo", rate=hz)
                    stream = p.open(
                        rate=hz, format=pa.paInt16, channels=2, output=True, frames_per_buffer=512
                    )
                    try:
                        pos = target
                        for f in src.decode(audio):
                            if token.is_set():
                                return
                            for chunk in conv.resample(f):
                                start = (
                                    float(chunk.pts * chunk.time_base)
                                    if chunk.pts is not None
                                    else pos
                                )
                                end = start + chunk.samples / hz
                                real = target + (time.perf_counter_ns() - origin) * 1e-9 * rate
                                if real - pos > 0.08 * rate:
                                    pos = real
                                if pos >= end:
                                    continue
                                while start - real > 0.04 * rate:
                                    if token.wait(0.008):
                                        return
                                    real = target + (time.perf_counter_ns() - origin) * 1e-9 * rate
                                k = max(0, round((pos - start) * hz))
                                data = chunk.to_ndarray().reshape(-1, 2)[k:]
                                if rate < 1:
                                    data = np.repeat(data, int(1 / rate), axis=0)
                                for j in range(0, len(data), 512):
                                    if token.is_set():
                                        return
                                    stream.write(
                                        data[j : j + 512].tobytes(), exception_on_underflow=False
                                    )
                                pos = end
                    finally:
                        stream.close()
        except Exception as e:
            if not token.is_set():
                self.notify(str(e))
