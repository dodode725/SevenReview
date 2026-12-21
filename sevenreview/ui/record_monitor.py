"""Independent status window. Only samples frames already acquired by the recorder."""

import ctypes
import math
import time
from ctypes import wintypes

import cv2
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGridLayout,
    QProgressBar,
    QWidget,
)

from sevenreview.core.clock import NS, clock
from sevenreview.recording import audio_devices
from sevenreview.recording import screen as display_capture
from sevenreview.ui.widgets import Picture, button, col, label, row


def target_screen(cfg):
    try:
        import dxcam

        dev, idx = cfg["monitor"][:2]
        r = getattr(dxcam, "__factory").outputs[dev][idx].desc.DesktopCoordinates
        return next(
            s
            for s in QApplication.screens()
            if (s.geometry().x(), s.geometry().y()) == (r.left, r.top)
        )
    except (AttributeError, IndexError, KeyError, StopIteration, TypeError, RuntimeError):
        return None


def thumbnail(frame, width, rotate=False):
    h, w = frame.shape[:2]
    if w > width:
        frame = cv2.resize(frame, (width, max(1, round(h * width / w))))
    if rotate:
        frame = cv2.rotate(frame, cv2.ROTATE_180)
    if not frame.flags.c_contiguous:
        frame = frame.copy()
    return QImage(
        frame.data, frame.shape[1], frame.shape[0], frame.strides[0], QImage.Format_BGR888
    ).copy()


class RecordMonitor(QWidget):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.setObjectName("base")
        self.setWindowTitle("SevenReview   /   録画モニター")
        self.setWindowIcon(manager.main.windowIcon())
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.resize(900, 580)
        self.setMinimumSize(650, 390)
        layout = col(self, 16)
        self.state = label("待機中", "title")
        self.state.setStyleSheet("color:#ff7883")
        self.clock = label("00:00:00", "clock")
        self.clock.setStyleSheet('font: bold 24px "Consolas";color:#ffffff')
        self.action = button("■  録画停止", manager.toggle, "primary")
        self.preview = QCheckBox("映像を表示")
        self.preview.setChecked(True)
        layout.addLayout(
            row(self.state, self.clock, None, self.preview, button("隠す", self.hide), self.action)
        )
        self.views = QWidget()
        grid = QGridLayout(self.views)
        grid.setContentsMargins(0, 4, 0, 0)
        self.game = Picture()
        self.hand = Picture()
        self.keys = Picture()
        grid.addWidget(label("01   ゲーム画面", "section"), 0, 0)
        grid.addWidget(label("02   手元カメラ", "section"), 0, 1)
        grid.addWidget(self.game, 1, 0)
        grid.addWidget(self.hand, 1, 1)
        grid.addWidget(label("03   レーン・鍵盤表示", "section"), 2, 0, 1, 2)
        grid.addWidget(self.keys, 3, 0, 1, 2)
        grid.setRowStretch(1, 4)
        grid.setRowStretch(3, 2)
        layout.addWidget(self.views, 1)
        self.preview.toggled.connect(self.views.setVisible)
        self.video = label("機器の準備を待っています", "section")
        self.usb = label("専コン  —", "section")
        layout.addLayout(row(self.video, None, self.usb))
        self.sound = label("音声")
        self.level = QProgressBar()
        self.level.setRange(0, 60)
        self.level.setTextVisible(False)
        self.level.setFixedHeight(10)
        self.level.setStyleSheet(
            "QProgressBar{background:#253448;border:0;border-radius:4px}QProgressBar::chunk{background:#68e1c3;border-radius:4px}"
        )
        self.db = label("— dBFS")
        layout.addLayout(row(self.sound, self.level, self.db))
        self.hint = label("")
        layout.addWidget(self.hint)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.last = None

    def present(self, cfg):
        target = target_screen(cfg)
        other = next((s for s in QApplication.screens() if target and s != target), None)
        screen = other or target or QApplication.primaryScreen()
        self.winId()
        self.windowHandle().setScreen(screen)
        self.move(screen.availableGeometry().center() - self.rect().center())
        ok = ctypes.windll.user32.SetWindowDisplayAffinity(wintypes.HWND(int(self.winId())), 0x11)
        if not other and not ok:
            return False
        self.hint.setText(
            ("別画面に表示中" if other else "録画除外を指定中  ・  映り込みに注意")
            + (
                "    /    " + self.manager.shortcut_name + " で開始・停止"
                if self.manager.shortcut
                else "    /    右上のボタンで操作"
            )
        )
        self.last = None
        for pic in (self.game, self.hand, self.keys):
            pic.showImage(None)
        self.clock.setText("00:00:00")
        self.level.setValue(0)
        self.db.setText("— dBFS")
        self.video.setText("録画を開始すると映像を表示します")
        self.usb.setText("専コン  —")
        self.showNormal()
        self.refresh()
        return True

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        m = self.manager
        stage = m.stage
        if stage not in ("armed", "count", "starting", "recording", "stopping"):
            self.hide()
            return
        self.state.setText(
            dict(
                armed="待機中",
                count="開始まで " + str(max(0, math.ceil(m.tick - time.monotonic()))) + " 秒",
                starting="機器を準備中",
                recording="●  録画中",
                stopping="保存中",
            )[stage]
        )
        self.action.setText(
            dict(
                armed="●  録画開始",
                count="取消",
                starting="準備中止",
                recording="■  録画停止",
                stopping="保存中",
            )[stage]
        )
        self.action.setEnabled(stage != "stopping")
        if stage != "recording" or self.isMinimized():
            return
        job = m.job
        elapsed = max(0.001, (clock() - job.start_ns) / NS)
        secs = int(elapsed)
        self.clock.setText(f"{secs // 3600:02}:{secs // 60 % 60:02}:{secs % 60:02}")
        total, reads, dups = job.game_counts
        hz = max(0, reads - 1) / elapsed
        if self.last and elapsed - self.last[0] >= 1:
            hz = (reads - self.last[1]) / (elapsed - self.last[0])
        if self.last and self.last[0] >= 0.4 and elapsed - self.last[0] < 1:
            return self.draw(job)
        self.last = (elapsed, reads)
        feed = getattr(job, "camera_feed", None)
        camera = f"{feed.fps():.1f} fps" if feed else "オフ"
        enc = "NVENC" if job.codec == "h264_nvenc" else "CPU"
        rate = f"{hz:.1f} fps" if elapsed >= 0.4 else "計測中"
        self.video.setText(f"{enc}   /   画面取得 {rate}   ・   補完 {dups} F   /   手元 {camera}")
        self.draw(job)

    def draw(self, job):
        cfg = job.cfg
        self.sound.setText(
            ("マイク" if audio_devices.is_mic(cfg.get("audio")) else "再生音")
            if cfg.get("audio")
            else "音声なし"
        )
        db = 20 * math.log10(max(0.0001, job.audio_peak))
        self.db.setText(f"{db:.0f} dBFS" if db > -60 else "— dBFS")
        self.level.setValue(max(0, int(60 + db)))
        cap = job.cap
        with cap.lock:
            keys = " ".join(sorted(cap.mapping.get(k, "") for k in cap.active))
            text = (
                ("接続" if cap.uid in cap.devices else "切断")
                + f"   {max(0, cap.seq - 1)} 件   "
                + keys
            )
        self.usb.setText("専コン   " + (text if job.log else "オフ"))
        if not self.preview.isChecked():
            return
        g, h = job.live_game, job.live_hand
        if g is not None:
            self.game.showImage(thumbnail(g, 640))
            self.keys.showImage(thumbnail(display_capture.crop(g, cfg["keys"]), 800))
        if h is not None:
            self.hand.showImage(
                thumbnail(
                    display_capture.crop(h, cfg.get("hand", display_capture.FULL)),
                    640,
                    cfg.get("rotate"),
                )
            )
