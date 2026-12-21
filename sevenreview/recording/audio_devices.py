"""WASAPI endpoint selection, negotiation and microphone checks."""

import math
import time
from contextlib import ExitStack

import numpy as np


def outputs():
    import pyaudiowpatch as pa

    with pa.PyAudio() as p:
        devices = [(int(d["index"]), d["name"]) for d in p.get_loopback_device_info_generator()]
        try:
            default = p.get_default_wasapi_loopback()["index"]
        except Exception:
            default = -1
        return sorted(devices, key=lambda d: d[0] != default)


def input_devices(p):
    import pyaudiowpatch as pa

    host = p.get_host_api_info_by_type(pa.paWASAPI)["index"]
    for i in range(p.get_device_count()):
        d = p.get_device_info_by_index(i)
        if d["hostApi"] == host and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice"):
            yield d


def microphones():
    import pyaudiowpatch as pa

    with pa.PyAudio() as p:
        return [(int(d["index"]), d["name"], "mic") for d in input_devices(p)]


def is_mic(selected):
    return bool(selected and len(selected) == 3 and selected[2] == "mic")


class AudioUnavailable(RuntimeError):
    """Only endpoint setup failures are eligible for silent capture."""


def open_audio_input(stack, selected, callback, *, start=True):
    import pyaudiowpatch as pa

    mic = is_mic(selected)
    try:
        p = stack.enter_context(pa.PyAudio())
        idx, name = selected[:2]
        devices = input_devices(p) if mic else p.get_loopback_device_info_generator()
        matches = [
            d for d in devices if bool(d.get("isLoopbackDevice")) != mic and d["name"] == name
        ]
        d = next((d for d in matches if d["index"] == idx), None)
        if d is None and len(matches) == 1:
            d = matches[0]
        if d is None:
            raise AudioUnavailable("選択した機器を特定できません。音声を選び直してください。")
        rate, ch = int(d["defaultSampleRate"]), int(d["maxInputChannels"])
        if not 1 <= ch <= 8:
            raise AudioUnavailable("音声チャンネル数が未対応です。")
        s = p.open(
            format=pa.paInt16,
            channels=ch,
            rate=rate,
            input=True,
            input_device_index=d["index"],
            frames_per_buffer=round(rate / 100),
            stream_callback=callback,
            start=start,
        )
        stack.callback(s.close)
        return rate, ch
    except (OSError, ValueError) as ex:
        if mic:
            raise AudioUnavailable(
                f"マイク入力を開けません。接続とWindowsのマイク権限を確認してください。（{ex}）"
            ) from ex
        raise AudioUnavailable(
            "再生音声を開けません。WASAPI排他使用中は「使用しない」を選ぶか、ゲームを共有モードにしてください。"
            + f"（{ex}）"
        ) from ex


def check_audio(selected):
    # Open and close the same format without starting capture or saving any samples.
    import pyaudiowpatch as pa

    with ExitStack() as stack:
        return open_audio_input(stack, selected, lambda *a: (None, pa.paContinue), start=False)


def mic_level(selected, duration=1.0):
    """Explicit one-second test, retaining peak only. Never writes audio."""
    import pyaudiowpatch as pa

    if not is_mic(selected):
        raise AudioUnavailable("マイクを選択してください")
    peak = None

    def receive(buf, count, info, status):
        nonlocal peak
        if buf:
            peak = max(
                peak or 0, int(np.max(np.abs(np.frombuffer(buf, dtype="<i2").astype(np.int32))))
            )
        return None, pa.paContinue

    with ExitStack() as stack:
        open_audio_input(stack, selected, receive)
        time.sleep(duration)
    if peak is None:
        raise AudioUnavailable("入力データがありません。機器と権限を確認してください。")
    return 20 * math.log10(max(peak, 1) / 32768)
