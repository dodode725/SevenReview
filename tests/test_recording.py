import json
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import av
import cv2
import numpy as np

from sevenreview.core.clock import NS, clock
from sevenreview.input.capture import Capture, read_log
from sevenreview.recording.audio_devices import (
    AudioUnavailable,
    check_audio,
    is_mic,
    mic_level,
    microphones,
)
from sevenreview.recording.camera_feed import CameraFeed, camera_size
from sevenreview.recording.encoding import size_for
from sevenreview.recording.mixdown import compose, input_events
from sevenreview.recording.recorder import Recording
from sevenreview.recording.screen import DEFAULT_LANE, FULL, rect


def test_source():
    game = np.zeros((540, 960, 3), dtype=np.uint8)
    game[:, :300] = (45, 32, 23)
    for i in range(8):
        x = 12 + i * 35
        cv2.line(game, (x, 0), (x, 465), (99, 83, 66), 1)
        cv2.rectangle(
            game, (x + 2, 426), (x + 31, 475), (235, 233, 225) if i % 2 else (88, 85, 77), -1
        )
    cv2.line(game, (10, 422), (294, 422), (80, 90, 223), 4)
    cv2.putText(game, "TEST PATTERN", (340, 150), 0, 1, (228, 220, 190), 2)
    hand = np.zeros((360, 640, 3), dtype=np.uint8)
    hand[:] = (54, 41, 32)
    for i in range(7):
        x = 70 + i * 72
        y = 78 if i % 2 else 182
        cv2.rectangle(
            hand, (x, y), (x + 64, y + 90), (100, 86, 79) if i % 2 else (218, 215, 209), -1
        )
        cv2.putText(hand, str(i + 1), (x + 18, y + 57), 0, 1, (38, 35, 32), 2)

    def screen():
        a = game.copy()
        for i in range(7):
            y = (int(time.monotonic() * 260) + i * 65) % 418
            cv2.rectangle(a, (50 + i * 35, y), (78 + i * 35, y + 5), (244, 198, 98), -1)
        return a

    def audio(n, rate):
        a = (5000 * np.sin(np.arange(n, n + 480) * np.pi * 880 / rate)).astype("<i2")
        return np.repeat(a, 2).tobytes()

    return dict(game=screen, camera=lambda: cv2.rotate(hand, cv2.ROTATE_180), audio=audio)


def fake_config(folder):
    return dict(
        folder=str(folder),
        fps=60,
        region=FULL,
        lane=DEFAULT_LANE,
        keys=[0, 0.75, 0.32, 0.16],
        hand=FULL,
        rotate=True,
        monitor=[0, 0, 960, 540],
        camera=[0, "TEST"],
        audio=[0, "TEST"],
        usb=True,
        cpu=False,
    )


def fake_device():
    cap = Capture()
    cap.devices = {"sim": "SIMULATION"}
    cap.select("sim", {"B" + k: k for k in "1234567"}, False)
    return cap


def play_inputs(r):
    if not r.go.wait(15) or not r.start_ns:
        return
    for k in "4321":
        time.sleep(0.14)
        r.cap("input", (clock(), "sim", "B" + k, 1))
        time.sleep(0.045)
        r.cap("input", (clock(), "sim", "B" + k, 0))
    time.sleep(0.35)
    r.stop()


class TestRecording(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_camera_queue_and_stop(self):
        feed = CameraFeed({}, lambda: np.zeros((32, 64, 3), np.uint8))
        try:
            time.sleep(0.42)
            self.assertGreater(feed.count, 6)
            self.assertLessEqual(len(feed.buffer), 6)
            self.assertGreater(feed.fps(), 15)
            self.assertEqual(feed.snapshot()[2].shape, (32, 64, 3))
        finally:
            feed.close()
        self.assertFalse(feed.thread.is_alive())

    def test_camera_negotiation(self):
        from unittest.mock import MagicMock

        from sevenreview.recording.camera_feed import directshow

        mock = MagicMock()
        mock.streams.video[0].cctx.name = "mjpeg"
        mock.decode.return_value = [MagicMock()]
        with (
            patch("sevenreview.recording.camera_feed.cameras", return_value=[(0, "fake")]),
            patch("sevenreview.recording.camera_feed.av.open", return_value=mock) as op,
        ):
            stream = directshow({"camera": [0, "fake"]}, threading.Event())
            self.assertIn("MJPEG", next(stream)[1])
            stream.close()
            opt = op.call_args.kwargs["options"]
            self.assertEqual((opt["video_size"], opt["framerate"]), ("1280x720", "30"))
        self.assertEqual(camera_size({"cam_height": 1080}), (1920, 1080))

    def test_mjpg_set_last(self):
        from unittest.mock import MagicMock

        from sevenreview.recording import camera_feed

        cap = MagicMock()
        cap.read.return_value = (True, np.zeros((12, 12, 3), np.uint8))
        cap.get.return_value = cv2.VideoWriter_fourcc(*"MJPG")
        with patch("sevenreview.recording.camera_feed.cv2.VideoCapture", return_value=cap):
            g = camera_feed.compatible({"camera": [0, "fake"]}, threading.Event(), ValueError())
            self.assertIn("MJPG", next(g)[1])
            g.close()
        self.assertEqual(cap.set.call_args.args[0], cv2.CAP_PROP_FOURCC)
        cap.release.assert_called_once()

    def test_all(self):
        events = []
        cfg = fake_config(self.folder)
        cap = fake_device()
        r = Recording(cfg, cap, lambda *a: events.append(a), test_source())
        r.begin()
        play_inputs(r)
        self.assertTrue(r.finished.wait(30))
        self.assertIsNotNone(r.result, events[-1])
        meta = json.loads((r.session / "session.json").read_text("utf8"))
        self.assertEqual(meta["origin_ns"], cap.start_ns)
        self.assertEqual("".join(e["key"] for e in input_events(r.session, meta)), "4321")
        self.assertEqual(
            len(json.loads(r.result.with_suffix(".json").read_text("utf8"))["crops"]), 3
        )
        with av.open(str(r.result)) as out:
            video = out.streams.video[0]
            self.assertEqual((video.cctx.width, video.cctx.height), (1920, 1080))
            self.assertEqual(video.average_rate, 60)
            frames = list(f.pts for f in out.decode(video=0))
            self.assertEqual(len(frames), meta["stats"]["game"]["frames"])
            self.assertLess(abs(len(frames) / 60 - meta["duration_ns"] / NS), 0.04)
        with av.open(str(r.result)) as out:
            self.assertEqual(out.streams.audio[0].cctx.name, "aac")
            self.assertGreater(max(abs(f.to_ndarray()).max() for f in out.decode(audio=0)), 0.04)
        self.assertIn("4321", r.result.with_suffix(".txt").read_text("utf-8-sig"))
        self.assertFalse(cap.file)

    def test_exclusive_fallback(self):
        from unittest.mock import MagicMock

        import pyaudiowpatch as pa

        sources = test_source()
        sources.pop("audio")
        cfg = fake_config(self.folder)
        audio = cfg["audio"]
        capture = fake_device()
        device = MagicMock()
        device.__enter__.return_value = device
        device.get_loopback_device_info_generator.return_value = [
            dict(
                name="TEST",
                index=0,
                isLoopbackDevice=True,
                defaultSampleRate=44100,
                maxInputChannels=2,
            )
        ]
        device.open.side_effect = OSError(-9996, "Invalid device")
        with patch.object(pa, "PyAudio", return_value=device):
            r = Recording(cfg, capture, sources=sources)
            r.begin()
            play_inputs(r)
            self.assertTrue(r.finished.wait(30))
        self.assertTrue(r.result)
        self.assertIsNone(r.cfg["audio"])
        self.assertEqual(audio, cfg["audio"])
        self.assertTrue(r.stats["audio"]["unavailable"])
        self.assertIn("-9996", r.stats["audio"]["reason"])
        self.assertFalse((r.session / "sound.wav").exists())
        self.assertTrue((r.session / "camera.mp4").exists())
        self.assertEqual("".join(e["key"] for e in read_log(r.log)), "4321")
        with av.open(str(r.result)) as out:
            self.assertEqual(len(out.streams.audio), 0)
            self.assertGreater(len(list(f.pts for f in out.decode(video=0))), 0)

    def test_audio_required(self):
        src = test_source()
        src.pop("audio")
        cfg = fake_config(self.folder)
        cfg["allow_silent"] = False
        events = []
        r = Recording(cfg, fake_device(), lambda *a: events.append(a), src)
        with patch(
            "sevenreview.recording.audio_devices.open_audio_input",
            side_effect=AudioUnavailable("排他使用中"),
        ):
            r.begin()
            self.assertTrue(r.finished.wait(12))
        self.assertFalse(r.start_ns)
        self.assertIsNone(r.result)
        self.assertEqual(events[-1][0], "error")
        self.assertIn("排他使用中", events[-1][1])

    def test_audio_check_renumber(self):
        from unittest.mock import MagicMock

        import pyaudiowpatch as pa

        d = MagicMock()
        d.__enter__.return_value = d
        d.get_loopback_device_info_generator.return_value = [
            dict(
                name="TEST",
                index=44,
                isLoopbackDevice=True,
                defaultSampleRate=44100,
                maxInputChannels=2,
            )
        ]
        with patch.object(pa, "PyAudio", return_value=d):
            self.assertEqual(check_audio([39, "TEST"]), (44100, 2))
            self.assertFalse(d.open.call_args.kwargs["start"])
            self.assertEqual(d.open.call_args.kwargs["input_device_index"], 44)
            with self.assertRaises(AudioUnavailable):
                check_audio([44, "other output"])

    def test_mic_never_used_as_loopback(self):
        from unittest.mock import MagicMock

        import pyaudiowpatch as pa

        p = MagicMock()
        p.__enter__.return_value = p
        p.get_host_api_info_by_type.return_value = {"index": 2}
        p.get_device_count.return_value = 1
        p.get_device_info_by_index.return_value = dict(
            name="Mic",
            hostApi=2,
            index=31,
            maxInputChannels=1,
            defaultSampleRate=44100,
            isLoopbackDevice=False,
        )
        p.get_loopback_device_info_generator.return_value = []
        with patch.object(pa, "PyAudio", return_value=p):
            self.assertEqual(microphones(), [(31, "Mic", "mic")])
            with self.assertRaises(AudioUnavailable):
                check_audio([31, "Mic"])
            self.assertEqual(check_audio([31, "Mic", "mic"]), (44100, 1))
            with self.assertRaises(AudioUnavailable):
                check_audio([31, "wrong", "mic"])
            self.assertEqual(p.open.call_count, 1)

    def test_mic_peak(self):
        def signal(stack, selected, callback):
            callback(np.array([-16384, 0, 123], dtype="<i2").tobytes(), 3, None, 0)
            return 48000, 1

        with patch("sevenreview.recording.audio_devices.open_audio_input", side_effect=signal):
            self.assertAlmostEqual(mic_level([1, "fake", "mic"], 0), -6.02, places=2)
            with self.assertRaises(AudioUnavailable):
                mic_level([1, "fake"], 0)

    def test_mono_microphone_to_mp4(self):
        cfg = fake_config(self.folder)
        cfg.update(audio=[31, "test", "mic"], camera=None, usb=False, fps=30)
        sources = test_source()
        sources.pop("audio")
        r = Recording(cfg, Capture(), sources=sources)

        def signal(stack, selected, callback):
            self.assertTrue(is_mic(selected))

            def pump():
                r.go.wait(5)
                while not r.stop_event.is_set():
                    callback(
                        np.tile(np.array([5000, -5000, 3000, -3000], dtype="<i2"), 120).tobytes(),
                        480,
                        None,
                        0,
                    )
                    time.sleep(0.01)

            threading.Thread(target=pump, daemon=True).start()
            return 48000, 1

        with patch("sevenreview.recording.audio_devices.open_audio_input", side_effect=signal):
            r.begin()
            self.assertTrue(r.go.wait(10))
            time.sleep(0.4)
            r.stop()
            self.assertTrue(r.finished.wait(20))
        self.assertIsNotNone(r.result)
        with wave.open(str(r.session / "sound.wav")) as f:
            a = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").reshape(-1, 2)
            self.assertTrue(np.array_equal(a[:, 0], a[:, 1]))
            self.assertGreater(a.max(), 0)
        with av.open(str(r.result)) as v:
            self.assertEqual(len(v.streams.audio), 1)

    def test_cpu_game_only(self):
        cfg = fake_config(self.folder)
        cfg.update(fps=30, audio=None, camera=None, usb=False, cpu=True)
        r = Recording(cfg, Capture(), sources=test_source())
        r.begin()
        self.assertTrue(r.go.wait(10))
        time.sleep(0.35)
        r.stop()
        self.assertTrue(r.finished.wait(20))
        self.assertIsNotNone(r.result)
        with av.open(str(r.result)) as out:
            self.assertEqual(len(out.streams.audio), 0)
            self.assertEqual(out.streams.video[0].average_rate, 30)
        meta = json.loads((r.session / "session.json").read_text("utf8"))
        new = compose(r.session, meta)
        self.assertNotEqual(new, r.result)
        self.assertTrue(r.result.exists())

    def test_device_failure(self):
        s = test_source()

        def fail():
            raise IOError("camera unavailable")

        s["camera"] = fail
        cap = fake_device()
        events = []
        r = Recording(fake_config(self.folder), cap, lambda *a: events.append(a), s)
        r.begin()
        self.assertTrue(r.finished.wait(10))
        self.assertFalse(cap.file)
        self.assertEqual(events[-1][0], "error")
        self.assertIsNone(r.result)

    def test_rect(self):
        self.assertEqual(rect([0.1, 0.2, 0.8, 0.7], 1000, 1000), (100, 200, 900, 900))
        self.assertEqual(size_for(2560, 1440), (1920, 1080))
        with self.assertRaises(ValueError):
            rect([0, 0, 0, 0], 1920, 1080)

    def test_cancel(self):
        cfg = fake_config(self.folder)
        r = Recording(cfg, fake_device(), sources=test_source())
        r.stop()
        r.begin()
        self.assertTrue(r.finished.wait(8))
        self.assertIsNone(r.result)

    def test_audio_player(self):
        import pyaudiowpatch as pa

        from sevenreview.playback.listen_audio import Player

        data = []
        errors = []

        class Sink:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def get_default_output_device_info(self):
                return {"defaultSampleRate": 48000}

            def open(self, **args):
                return self

            def write(self, buf, **kwargs):
                data.append(buf)

            def close(self):
                pass

        wav = self.folder / "sample.wav"
        with wave.open(str(wav), "wb") as f:
            f.setparams((2, 2, 48000, 0, "NONE", "none"))
            for i in range(35):
                f.writeframesraw(test_source()["audio"](i * 480, 48000))
        with patch.object(pa, "PyAudio", Sink):
            t = Player(errors.append)
            t._worker(threading.Event(), str(wav), 100000, 0.5, clock(), 0)
        self.assertFalse(errors)
        self.assertGreater(len(b"".join(data)), 65000)

    def test_overlapping_start(self):
        cap = fake_device()
        cap.start(self.folder)
        try:
            with self.assertRaises(RuntimeError):
                Recording(fake_config(self.folder), cap).begin()
        finally:
            cap.stop()

    def test_preexisting_bounds(self):
        from sevenreview.recording.mixdown import Layout

        cfg = fake_config(self.folder)
        im = np.zeros((40, 100, 3), np.uint8)
        im[:20] = (222, 25, 25)
        im[20:] = (50, 80, 90)
        p = Layout(cfg, [])
        a = p.frame(im, im, 0)
        x, y, w, h = p.crops[1]
        self.assertEqual(a[y + 2, x + 2].tolist(), [50, 80, 90])
        self.assertEqual(a[y + h - 2, x + w - 2].tolist(), [222, 25, 25])


if __name__ == "__main__":
    unittest.main(verbosity=2)
