"""Synthetic A/B recording and GUI check in a temporary directory."""

import tempfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sevenreview.ui.record_settings import Settings
from sevenreview.ui.widgets import STYLE
from sevenreview.ui.window import Main
from tests.verify_latency import run_check


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    with tempfile.TemporaryDirectory() as temp:
        w = Main(Path(temp), listen=False)
        for widget in (w, w.control):
            widget.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        app.processEvents()
        assert w.movie is None
        with (
            patch("sevenreview.recording.screen.monitors", return_value=[(0, 0, 1920, 1080)]),
            patch("sevenreview.ui.record_settings.cameras", return_value=[(0, "TEST")]),
            patch("sevenreview.recording.audio_devices.outputs", return_value=[(1, "TEST")]),
            patch(
                "sevenreview.recording.audio_devices.microphones", return_value=[(2, "TEST", "mic")]
            ),
        ):
            dialog = Settings(w.recorder)
            defaults = dialog.values()
            assert not any(defaults[k] for k in ("camera", "audio", "show_monitor"))
            assert defaults["cam_height"] == 480 and defaults["play_low"]
            assert Path(defaults["folder"]).name == "SevenReviewPreview"
            dialog.close()
        check_notes(w, app)
        run_check(w, app)
        app.processEvents()
        print((Path(temp) / "latency-check.json").read_text("utf8"))


def check_notes(w, app):
    import time

    import av

    from sevenreview.core.storage import save
    from sevenreview.recording.encoding import encode, video_track
    from sevenreview.recording.screen import FULL
    from tests.test_timing import generate

    folder = w.root / "notes-fixture"
    folder.mkdir(exist_ok=True)
    path = folder / "game.mp4"
    with av.open(str(path), "w") as out:
        s = video_track(out, "libx264", 540, 760, 30)
        for i in range(45):
            encode(out, s, generate(i * 1000 / 30), i)
        encode(out, s)
    cfg = dict(
        fps=30, lane=FULL, keys=[0, 0.7, 1, 0.3], cpu=True, camera=None, audio=None, play_low=True
    )
    meta = dict(
        schema="SevenReview2",
        settings=cfg,
        stats={"game": dict(frames=45, duplicates=0)},
        duration_ns=1500000000,
    )
    save(folder / "session.json", meta)
    w.open(path)
    token = w.timing.pending
    assert token is not None
    w.timing.cancel_auto()
    w.timing.auto_complete(token, ([{"key": "7"}], None))
    assert "auto_notes" not in w.data
    w.timing.begin_auto()
    w.goto(300000)
    deadline = time.monotonic() + 15
    while w.timing.pending is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert "".join(e["key"] for e in w.data["auto_notes"]) == "4321"
    assert w.t == 300000 and len(w.line.results) == 4
    w.open(path)
    assert w.timing.pending is None and len(w.data["auto_notes"]) == 4
    w.timing.clear()
    w.open(path)
    assert w.timing.pending is None and not w.data["auto_notes"]
    w.data.pop("auto_notes")
    w.data["events"] = [dict(key="5", source="期待", t=100000)]
    w.timing.begin_auto()
    assert w.timing.pending is None


if __name__ == "__main__":
    main()
