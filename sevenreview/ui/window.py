import os
from pathlib import Path
from queue import Empty

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QWidget,
)

from sevenreview.input.capture import Capture
from sevenreview.input.rawinput import Listener
from sevenreview.playback.listen_audio import Player
from sevenreview.ui.annotations import AnnotationActions
from sevenreview.ui.controller_dialog import Controller
from sevenreview.ui.layout import build_ui, icon
from sevenreview.ui.playback import PlaybackActions
from sevenreview.ui.record_manager import Manager
from sevenreview.ui.session import SessionActions
from sevenreview.ui.sync import SyncActions


class Main(SessionActions, PlaybackActions, AnnotationActions, SyncActions, QMainWindow):
    def __init__(self, root: Path | None = None, listen: bool = True) -> None:
        super().__init__()
        self.root = Path(root or Path(os.environ["LOCALAPPDATA"]) / "SevenReviewPreview")
        self.root.mkdir(parents=True, exist_ok=True)
        self.setWindowTitle("SevenReview 2.6.1 PlayLow preview  |  録画・分析  1P 7鍵 + 皿")
        self.setWindowIcon(icon())
        self.movie = None
        self.i = 0
        self.t = 0
        self.data = {}
        self.filtered = []
        self.usb = []
        self.playing = False
        self.cap = Capture()
        self.tracker = None
        self.dots = []
        self.last_hand = None
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(5)
        self.timer.timeout.connect(self.tick)
        self.audio = Player(lambda msg: self.cap.q.put(("audio_error", msg)))
        build_ui(self)
        self.control = Controller(self)
        self.recorder = Manager(self)
        self.listener = Listener(self.cap)
        if listen:
            self.listener.start()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.drain)
        self.poll.start(40)
        self.resize(1420, 940)
        self.setAcceptDrops(True)

    def change_view(self):
        self.line.show_notes = self.showNotes.isChecked()
        self.line.overlay = self.line.show_notes and self.overlay.isChecked()
        self.overlay.setEnabled(self.line.show_notes)
        self.legend.setText(
            (
                '<font color="#b2b7ff">□ 期待</font>　● 実入力　<font color="#ff737d">× 抜け</font>　<font color="#ffac67">＋ 余分</font>　<font color="#f793e1">↔ 順序</font>　− 早 / ＋ 遅'
                if self.line.overlay
                else ('<font color="#9dacf9">上 期待</font>　下 ' if self.line.show_notes else "")
                + '<font color="#65e1c2">■ 手動</font>　<font color="#ffbf6d">■ 映像推定</font>　<font color="#64bafe">■ USB</font>'
            )
        )
        self.line.update()
        self.overview.setVisible(self.line.overlay and bool(self.overview.rows))
        if self.movie:
            self.save()

    def eventFilter(self, obj, e):
        if (
            e.type() == QEvent.KeyPress
            and isinstance(obj, QWidget)
            and obj.window() is self
            and not isinstance(obj, (QLineEdit, QAbstractSpinBox))
            and not e.modifiers()
        ):
            k = e.key()
            if k in (Qt.Key_Left, Qt.Key_Right):
                self.step(1 if k == Qt.Key_Right else -1)
                return True
            if k == Qt.Key_Space:
                if not e.isAutoRepeat():
                    self.toggle()
                return True
            if Qt.Key_1 <= k <= Qt.Key_7:
                if not e.isAutoRepeat():
                    self.add(chr(k))
                return True
        return super().eventFilter(obj, e)

    def zoomChange(self):
        self.line.span = [1, 3, 5, 10, 30][self.zoom.currentIndex()] * 1000000
        self.line.update()

    def drain(self):
        for _ in range(500):
            try:
                kind, data = self.cap.q.get_nowait()
            except Empty:
                break
            if kind == "devices":
                self.control.refresh()
            elif kind == "edge" and self.control.isVisible():
                self.control.edge(*data)
            elif kind == "audio_error":
                self.sound.setChecked(False)
                self.sound.setToolTip(data)
                self.recStatus.setText("再生音声エラー")
            elif kind == "error":
                self.cap.stop()
                self.control.paintState()
                QMessageBox.warning(self, "Raw Input", data)

    def deviceDialog(self):
        self.pause()
        self.control.show()
        self.control.raise_()

    def closeEvent(self, e):
        if self.recorder.stage in ("starting", "recording", "stopping", "mixing"):
            e.ignore()
            if self.recorder.stage in ("starting", "recording"):
                self.recorder.cancel()
            self.recorder.restore()
            return
        self.timing.cancel_auto()
        self.recorder.hide_monitor()
        self.recorder.unregister()
        self.recorder.tray.hide()
        self.pause()
        self.save()
        self.poll.stop()
        self.cap.stop()
        self.listener.stop()
        if self.listener.is_alive():
            self.listener.join(1)
        if self.tracker:
            self.tracker.close()
        if self.movie:
            self.movie.close()
            self.movie = None
        super().closeEvent(e)
