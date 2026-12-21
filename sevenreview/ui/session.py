import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from sevenreview.core.storage import write_json
from sevenreview.playback.movie import stamp
from sevenreview.playback.session import load_review
from sevenreview.ui.widgets import button, label


class SessionActions:
    """Session actions for the SevenReview window."""

    def choose(self):
        self.pause()
        p = QFileDialog.getOpenFileName(
            self,
            "動画を開く",
            str(Path.home() / "Videos"),
            "動画 (*.mp4 *.mkv *.mov *.avi *.webm);;すべて (*)",
        )[0]
        if p:
            self.open(p)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.open(e.mimeData().urls()[0].toLocalFile())

    def open(self, path: str | Path, direct: dict | None = None) -> None:
        self.pause()
        self.save()
        review = load_review(self.root, path, direct)
        m = review.movie
        session, d, fp = review.metadata, review.data, review.settings_path
        if self.movie:
            self.movie.close()
        self.movie = m
        self.data = d
        self.fp = fp
        self.usb = d["usb"]
        self.track.setChecked(False)
        self.timing.reset()
        for b, k in [(self.overlay, "overlay"), (self.showNotes, "show_notes")]:
            b.blockSignals(True)
            b.setChecked(d.get(k, True))
            b.blockSignals(False)
        self.name.setText((m.path.parent.name + " / " + m.path.name) if session else m.path.name)
        self.name.setToolTip(str(m.path))
        has_audio = bool(m.audio_path) if review.direct else bool(m.c.streams.audio)
        self.sound.setEnabled(has_audio)
        self.sound.setChecked(has_audio and not self.testAttribute(Qt.WA_DontShowOnScreen))
        if session:
            st = session["stats"]["game"]
            info = f"補完 {st['duplicates']}/{st['frames']} F"
            if "queue_drops" in st:
                info = f"画面 {st['width']}×{st['height']}  欠落 {st['duplicates']} F"
            if session.get("simulation"):
                info = "模擬入力  " + info
            if session["stats"].get("audio", {}).get("packets", 1) == 0:
                info = "音声受信なし  " + info
            reason = session["stats"].get("audio", {}).get("reason", "")
            if reason:
                info = "音声なし（機器使用不可）"
            self.recStatus.setText(info)
            self.recStatus.setToolTip(info + "  /  " + str(m.path.parent) + "\n" + reason)
        elif self.recorder.stage == "idle":
            self.recStatus.clear()
        self.speed.setCurrentIndex(2)
        self.mode.setCurrentIndex(0)
        self.finger.setCurrentIndex(0)
        self.rot.setChecked(d["rotate"])
        self.loop.setChecked(d["loop"])
        self.slider.blockSignals(True)
        self.slider.setRange(0, m.last)
        self.slider.blockSignals(False)
        self.total.setText(stamp(m.end))
        for w, k in [(self.cam, "cam"), (self.game, "game")]:
            w.blockSignals(True)
            w.setValue(d[k])
            w.blockSignals(False)
        while self.books.count():
            x = self.books.takeAt(0).widget()
            if x:
                x.deleteLater()
        self.books.addWidget(label(f"{m.w} × {m.h}   /   {m.rate:g} fps     "))
        if session:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            self.books.addWidget(
                button(
                    "保存先を開く",
                    lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(m.path.parent))),
                )
            )
            self.books.addWidget(
                label("共通時計  /  USB " + str(len(d["usb"])) + " 打  ・  機器遅延は別途調整")
            )
            cam = session["stats"].get("camera")
            if cam:
                hz = cam.get("source_fps", cam["reads"] * cam["fps"] / max(1, cam["frames"]))
                info = label(
                    f"手元  {hz:.1f} fps   補完 {cam['duplicates']}/{cam['frames']}",
                    "note" if hz < 20 else "section",
                )
                info.setToolTip(cam.get("capture_format", "旧版の取得数から概算"))
                if "source_width" in cam:
                    info.setText(f"手元 {cam['source_width']}×{cam['source_height']}  {hz:.1f} fps")
                    info.setToolTip(info.toolTip() + f"  /  欠落相当 {cam['duplicates']} F")
                self.books.addWidget(info)
        self.books.addStretch()
        self.books.addWidget(button("最新の録画", self.latest))
        self.books.addWidget(label("← → コマ送り    Space 再生    1–7 記録"))
        self.marksList()
        self.showFrame(d["i"])
        self.refresh()
        self.change_view()
        if d.get("auto_notes"):
            self.tabs.setCurrentWidget(self.timing)
        if review.direct and session["settings"].get("play_low"):
            self.timing.begin_auto()

    def latest(self) -> None:
        if self.recorder.quick and self.recorder.stage == "mixing":
            path = self.recorder.quick
            self.open(path, json.loads((path / "session.json").read_text("utf8")))
            return
        folder = Path(self.recorder.defaults()["folder"])
        paths = [
            p
            for p in folder.glob("SR_*/review*.mp4")
            if p.with_suffix(".json").exists() and ".partial." not in p.name
        ]
        paths.extend(
            p for p in folder.glob("SR_*/session.json") if (p.parent / "game.mp4").exists()
        )
        if not paths:
            return self.choose()
        latest = max(paths, key=lambda p: p.stat().st_mtime_ns)
        if latest.name == "session.json":
            self.open(latest.parent, json.loads(latest.read_text("utf8")))
            return
        self.open(latest)
        self.tabs.setCurrentWidget(self.timing)

    def store_estimates(self):
        write_json(self.fp.with_suffix(".lane.json"), self.data.get("auto_notes", []))

    def save(self) -> None:
        if not self.movie:
            return
        self.data.update(
            i=self.i,
            loop=self.loop.isChecked(),
            overlay=self.overlay.isChecked(),
            show_notes=self.showNotes.isChecked(),
        )
        write_json(self.fp, self.data)
