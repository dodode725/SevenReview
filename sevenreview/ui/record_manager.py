"""Recording configuration, explicit hotkey arming, and asynchronous session rendering."""

import copy
import ctypes
import json
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox, QSystemTrayIcon

from sevenreview.core.clock import NS, clock
from sevenreview.core.storage import metadata, save
from sevenreview.recording import audio_devices
from sevenreview.recording import recorder as rec
from sevenreview.recording import screen as display_capture
from sevenreview.recording.mixdown import compose
from sevenreview.ui.record_settings import Settings
from sevenreview.ui.shortcuts import caption, key_of, vk


class Manager(QObject):
    message = Signal(str, object)
    hotkey = Signal()

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.stage = "idle"
        self.job = None
        self.shortcut = None
        self.cfgfile = main.root / "recorder-playlow.json"
        self.config = None
        self.wasmax = True
        self.message.connect(self.handle)
        self.hotkey.connect(self.toggle)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(250)
        self.tray = QSystemTrayIcon(main.windowIcon(), main)
        self.tray.activated.connect(
            lambda why: self.restore() if why == QSystemTrayIcon.Trigger else None
        )
        self.tray.setToolTip("SevenReview")
        self.monitor = None
        self.quick = None
        self.trial = ""
        self.measure_error = ""
        self.menu = QMenu(main)
        self.trayStart = self.menu.addAction("開始", self.toggle)
        self.trayMonitor = self.menu.addAction("録画モニターを表示", self.show_monitor)
        self.menu.addAction("SevenReview を表示", self.restore)
        self.trayStop = self.menu.addAction("停止・待機解除", self.cancel)
        self.tray.setContextMenu(self.menu)
        self.tick = 0

    def show_monitor(self):
        if self.stage not in ("armed", "count", "starting", "recording"):
            return
        if self.config.get("diagnostic") == "A":
            return
        if self.monitor is None:
            from sevenreview.ui.record_monitor import RecordMonitor

            self.monitor = RecordMonitor(self)
        if not self.monitor.present(self.config):
            self.tray.showMessage(
                "録画モニター", "映り込みを防ぐため表示できません。通知領域から停止できます。"
            )

    def hide_monitor(self):
        if self.monitor:
            self.monitor.hide()

    def defaults(self):
        cfg = dict(
            folder=str(
                Path(QStandardPaths.writableLocation(QStandardPaths.MoviesLocation))
                / "SevenReviewPreview"
            ),
            camera=None,
            audio=None,
            show_monitor=False,
            cam_height=480,
            region=display_capture.FULL,
            lane=display_capture.DEFAULT_LANE,
            keys=display_capture.DEFAULT_KEYS,
            hand=display_capture.FULL,
        )
        if self.cfgfile.is_file():
            cfg.update(json.loads(self.cfgfile.read_text("utf8")))
        else:
            previous = self.main.root / "recorder.json"
            if previous.is_file():
                cfg.update(json.loads(previous.read_text("utf8")))
            if cfg.get("cam_height", 720) != 480:
                cfg["hand"] = display_capture.FULL
            cfg.update(
                play_low=True, lane_only=True, cam_height=480, fps=60, show_monitor=False, cpu=False
            )
        return cfg

    @property
    def shortcut_name(self):
        return caption(key_of(self.config))

    def register(self):
        if self.shortcut:
            return True
        code = vk(key_of(self.config))
        if code is None:
            return False
        ready = threading.Event()
        res = []

        def loop():
            u = ctypes.WinDLL("user32")
            msg = W.MSG()
            u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            ok = u.RegisterHotKey(None, 0x7321, 0x4006, code)
            if ok:
                res.append(ctypes.windll.kernel32.GetCurrentThreadId())
            ready.set()
            if not ok:
                return
            try:
                while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == 0x312 and msg.wParam == 0x7321:
                        self.hotkey.emit()
            finally:
                u.UnregisterHotKey(None, 0x7321)

        self.keythread = threading.Thread(target=loop, daemon=True)
        self.keythread.start()
        ready.wait(2)
        self.shortcut = res[0] if res else None
        return bool(self.shortcut)

    def unregister(self):
        if self.shortcut:
            ctypes.windll.user32.PostThreadMessageW(self.shortcut, 0x12, 0, 0)
            self.keythread.join(0.5)
        self.shortcut = None

    def restore(self):
        if self.wasmax:
            self.main.showMaximized()
        else:
            self.main.showNormal()
        self.main.raise_()
        self.main.activateWindow()

    def debug(self):
        from sevenreview.ui.latency_ui import Debug

        if self.stage not in ("idle", "mixing"):
            return
        self.main.pause()
        if self.main.cap.file:
            raise ValueError("先に専コンの記録を停止してください")
        self.main.control.hide()
        dlg = Debug(self)
        if not dlg.exec() or self.stage != "idle":
            return
        if dlg.choice == "settings":
            self.openDialog()
            if self.stage == "idle":
                QTimer.singleShot(0, self.debug)
            return
        mode, armed = dlg.choice
        if key_of(dlg.cfg) != key_of(self.defaults()):
            save(self.cfgfile, dlg.cfg)
        self.config = copy.deepcopy(dlg.cfg)
        self.config.update(diagnostic=mode, trial=self.trial, usb=True)
        if mode == "A":
            self.config.update(camera=None, audio=None, show_monitor=False)
        self.start_config("arm" if armed else "start")

    def openDialog(self):
        if self.stage != "idle":
            self.cancel()
            return
        self.main.pause()
        if self.main.cap.file:
            raise ValueError("先に「専コン」で記録を停止してください")
        self.main.control.hide()
        dlg = Settings(self)
        if not dlg.exec():
            return
        self.config = dlg.cfg
        save(self.cfgfile, self.config)
        if dlg.mode == "save":
            return
        if dlg.mode == "map":
            self.main.deviceDialog()
            return
        self.start_config(dlg.mode)

    def start_config(self, mode):
        self.main.timing.cancel_auto()
        self.measure_error = ""
        if self.config.get("play_low"):
            self.config["show_monitor"] = False
        registered = self.register()
        if not registered and key_of(self.config):
            QMessageBox.information(
                self.main,
                "キーを登録できません",
                self.shortcut_name
                + " は利用できません。今回は通知領域のSevenReviewを右クリックして操作できます。",
            )
        self.wasmax = self.main.isMaximized()
        self.stage = "armed"
        self.tray.show()
        self.main.showMinimized()
        if self.config.get("show_monitor", True):
            self.show_monitor()
        if mode == "start":
            self.toggle()
        else:
            msg = (
                "待機中   "
                + (self.shortcut_name if registered else "通知領域の右クリック")
                + " で開始"
            )
            self.status(msg)
            if not registered:
                self.tray.showMessage("SevenReview", msg)

    def status(self, text):
        mode = (self.config or {}).get("diagnostic") if self.stage != "idle" else None
        action = "計測" if mode == "A" else "録画"
        self.trayStart.setVisible(self.stage == "armed")
        self.trayStart.setText(action + "開始")
        self.trayMonitor.setVisible(
            not (self.config or {}).get("play_low")
            and mode != "A"
            and self.stage in ("armed", "count", "starting", "recording")
        )
        self.trayStop.setText(
            {
                "armed": "待機解除",
                "count": "開始取り消し",
                "starting": "準備中止",
                "mixing": "合成中止",
            }.get(self.stage, action + "停止")
        )
        self.trayStop.setEnabled(self.stage not in ("idle", "stopping"))
        if mode == "A":
            text = "A  " + text.replace("録画", "計測").replace("素材", "数値")
        elif mode == "B":
            text = "B  " + text
        self.main.recStatus.setText(text)
        self.main.recStatus.setToolTip(text)
        self.tray.setToolTip("SevenReview  " + text)
        self.main.device.setEnabled(self.stage == "idle")
        self.main.remix.setEnabled(self.stage == "idle")
        self.main.debugButton.setEnabled(self.stage in ("idle", "mixing"))
        self.main.recordButton.setText(
            dict(
                idle="●  録画",
                armed="待機解除",
                count="取消",
                starting="準備中止",
                recording="■  録画停止",
                stopping="保存中",
                mixing="合成中止",
            )[self.stage]
        )
        self.main.recordButton.setEnabled(self.stage != "stopping")
        if mode == "A" and self.stage == "recording":
            self.main.recordButton.setText("■  計測停止")

    def toggle(self):
        if self.stage == "armed":
            self.main.pause()
            self.main.showMinimized()
            self.stage = "count"
            self.tick = time.monotonic() + 3
            self.status("録画まで 3 秒")
        elif self.stage in ("count", "starting", "recording"):
            self.cancel()

    def cancel(self):
        if self.stage in ("armed", "count"):
            self.finish("録画を取り消しました")
        elif self.stage in ("starting", "recording"):
            self.stage = "stopping"
            self.status("素材を保存中")
            self.job.stop()
        elif self.stage == "mixing" and self.abort:
            self.abort.set()

    def update(self):
        if self.stage == "count":
            seconds = self.tick - time.monotonic()
            if seconds > 0:
                self.status(f"録画まで {int(seconds) + 1} 秒")
            else:
                self.stage = "starting"
                self.status("録画準備中")
                try:
                    self.job = rec.Recording(self.config, self.main.cap, self.message.emit)
                    self.abort = self.job.abort_mix
                    self.job.begin()
                except Exception as e:
                    self.handle("error", str(e))
        if self.stage == "recording":
            t = int((clock() - self.job.start_ns) / NS)
            mode = (
                "マイク入力"
                if audio_devices.is_mic(self.job.cfg.get("audio"))
                else self.job.codec
                if self.job.cfg.get("audio")
                else "音声なし"
            )
            feed = getattr(self.job, "camera_feed", None)
            camera = f"手元 {feed.fps():.1f} fps" if feed else ""
            if self.job.probe:
                ok = self.job.probe.samples and self.job.probe.samples[-1][1] is not None
                mode = "鍵盤検出" if ok else "鍵盤を探索中"
            self.status(f"● {t // 60:02}:{t % 60:02}  {mode}  " + camera)

    def finish(self, msg):
        quiet = self.quick is not None
        self.quick = None
        self.hide_monitor()
        self.stage = "idle"
        self.unregister()
        self.tray.hide()
        if not quiet:
            self.restore()
        self.status(msg)
        self.main.control.paintState()

    def handle(self, kind, value):
        if kind == "state":
            self.status(value)
        if kind == "recording" and self.stage == "starting":
            self.stage = "recording"
            self.update()
            msg = (
                "録画を開始しました。"
                if self.job.cfg.get("audio")
                else "音声なしで録画を開始しました。"
            )
            if audio_devices.is_mic(self.job.cfg.get("audio")):
                msg = "マイク音声付きで録画を開始しました。"
            if self.job.dry:
                msg = "A 計測中。映像・音声は保存しません。"
            elif self.job.probe:
                msg = "B 遅延計測中。" + msg
            self.tray.showMessage(
                "SevenReview",
                msg
                + (
                    " " + self.shortcut_name + " で停止"
                    if self.shortcut
                    else " 通知領域の右クリックで停止"
                ),
                QSystemTrayIcon.Information,
                1800,
            )
        if kind == "measured":
            if self.job.dry:
                self.finish("A 計測完了  /  映像保存なし")
                if not self.main.testAttribute(Qt.WA_DontShowOnScreen):
                    QTimer.singleShot(0, self.debug)
            else:
                self.main.debugButton.setText("遅延結果")
        if kind == "measure_failed":
            self.measure_error = value
            self.tray.showMessage(
                "遅延デバッグ", "計測の保存に失敗しました。録画の合成は継続します。"
            )
        if kind == "materials":
            self.finish("素材保存完了")
            folder = Path(value)
            try:
                self.main.open(folder, json.loads((folder / "session.json").read_text("utf8")))
                self.main.tabs.setCurrentWidget(self.main.timing)
            except Exception as ex:
                self.status("素材保存済み  /  " + str(folder))
                if self.main.testAttribute(Qt.WA_DontShowOnScreen):
                    raise
                QMessageBox.warning(self.main, "素材を開けません", str(ex) + "\n" + str(folder))
            return
        if kind == "mixing":
            self.hide_monitor()
            self.unregister()
            self.stage = "mixing"
            self.restore()
            folder = Path(value).resolve()
            try:
                meta = json.loads((folder / "session.json").read_text("utf8"))
                self.main.open(folder, meta)
                self.main.tabs.setCurrentIndex(1)
                self.quick = folder
            except Exception as ex:
                self.quick = None
                (self.main.root / "direct-error.log").write_text(str(ex), encoding="utf8")
            self.status("素材再生可  /  合成中  0%" if self.quick else "合成中  0%")
            if self.job and self.job.probe:
                self.main.debugButton.setText("遅延結果" if not self.measure_error else "計測失敗")
        if kind == "progress":
            self.status(("素材再生可  /  " if self.quick else "") + f"合成中  {value}%")
        if kind == "done":
            w = self.main
            quick = self.quick
            self.main.debugButton.setText("遅延デバッグ")
            self.finish("合成完了")
            if (
                quick
                and w.movie
                and getattr(w.movie, "game", None)
                and w.movie.path.parent == quick
            ):
                from sevenreview.playback.movie import Movie

                old = w.movie
                merged = Movie(value)
                if merged.times == old.times:
                    w.movie = merged
                    old.close()
                    w.name.setText(merged.path.parent.name + " / " + merged.path.name)
                    w.name.setToolTip(str(merged.path))
                    notes = (metadata(merged.path) or {}).get("auto_notes", [])
                    if notes and "auto_notes" not in w.data:
                        w.data["auto_notes"] = notes
                        if not w.playing and w.tabs.currentIndex() == 1:
                            w.tabs.setCurrentWidget(w.timing)
                    w.refresh()
                    self.status(
                        "合成完了  /  "
                        + (merged.path.name if merged.c.streams.audio else "音声なし")
                    )
                else:
                    merged.close()
                    w.open(value)
            elif not quick:
                w.open(value)
                w.tabs.setCurrentIndex(3 if w.data.get("auto_notes") else 1)
        if kind == "cancel":
            self.finish(value)
        if kind == "error":
            self.main.debugButton.setText("遅延デバッグ")
            self.finish("録画・合成を終了")
            if self.main.testAttribute(Qt.WA_DontShowOnScreen):
                raise RuntimeError(value)
            QMessageBox.warning(self.main, "録画・合成", value)

    def remix(self):
        self.main.pause()
        m = self.main.movie
        start = (
            m.path.parent
            if m and (m.path.parent / "session.json").exists()
            else self.defaults()["folder"]
        )
        file = QFileDialog.getOpenFileName(
            self.main, "録画素材の session.json を選択", str(start), "録画素材 (session.json)"
        )[0]
        if not file:
            return
        session = Path(file).parent
        dlg = Settings(self, session)
        if not dlg.exec():
            return
        self.main.timing.cancel_auto()
        self.wasmax = self.main.isMaximized()
        self.abort = threading.Event()
        self.stage = "mixing"
        self.status("再合成中")
        dlg.meta["settings"] = dlg.cfg
        dlg.meta.pop("review_id", None)

        def worker():
            try:
                result = compose(session, dlg.meta, self.message.emit, self.abort)
                self.message.emit("done", str(result))
            except Exception as e:
                self.message.emit("error", str(e))

        threading.Thread(target=worker, daemon=True).start()
