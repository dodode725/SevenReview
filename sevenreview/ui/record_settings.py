"""Recording configuration, explicit hotkey arming, and asynchronous session rendering."""

import copy
import json
import time

import av
import cv2
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QLineEdit,
    QMessageBox,
)

from sevenreview.recording import audio_devices
from sevenreview.recording import screen as display_capture
from sevenreview.recording.camera_feed import CameraFeed, cameras
from sevenreview.ui.shortcuts import selector
from sevenreview.ui.widgets import Picture, Region, button, col, combo, label, row, spin


def image_of(a):
    if not a.flags.c_contiguous:
        a = a.copy()
    return QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format_BGR888).copy()


def first_image(path):
    with av.open(str(path)) as src:
        return next(src.decode(video=0)).to_ndarray(format="bgr24")


class LivePreview(QDialog):
    """A bounded, asynchronous camera view. No file is written by this dialog."""

    def __init__(self, parent, cfg, grab=None):
        super().__init__(parent)
        self.setWindowTitle("手元カメラ  /  ライブ確認")
        self.resize(950, 640)
        self.seq = 0
        self.frozen = False
        self.rect_norm = list(cfg.get("hand", display_capture.FULL))
        self.rotate = bool(cfg.get("rotate"))
        self.feed = CameraFeed(cfg, grab)
        self.status = label("接続中…", "section")
        self.rate = label("計測中", "clock")
        self.pic = Picture()
        self.pic.selected.connect(self.set_box)
        self.freeze = button("静止", self.toggle)
        self.freeze.setEnabled(False)
        self.apply = button("適用", self.accept, "primary")
        self.apply.setEnabled(False)
        layout = col(self, 14)
        layout.addLayout(row(label("手元カメラ", "title"), self.status, None, self.rate))
        layout.addWidget(self.pic, 1)
        self.help = label(
            "映像をドラッグして保存範囲を指定  ・  "
            + ("180°回転表示" if self.rotate else "回転なし")
            + "  ・  プレビュー中は録画しません"
        )
        layout.addLayout(
            row(
                self.help,
                None,
                self.freeze,
                button("全範囲", lambda: self.set_box(display_capture.FULL)),
                button("戻る", self.reject),
                self.apply,
            )
        )
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.update_frame)
        self.timer.start()
        self.finished.connect(self.shutdown)

    def transform(self, b):
        x, y, w, h = b
        return [1 - x - w, 1 - y - h, w, h] if self.rotate else list(b)

    def set_box(self, b):
        self.rect_norm = self.transform(b)
        self.pic.boxes = {"枠": b}
        self.pic.update()

    def toggle(self):
        self.frozen = not self.frozen
        self.freeze.setText("再開" if self.frozen else "静止")

    def update_frame(self):
        try:
            item = self.feed.snapshot()
        except Exception as ex:
            self.timer.stop()
            self.status.setText("カメラを開けません。別の解像度を試してください。")
            self.status.setToolTip(str(ex))
            self.rate.clear()
            self.freeze.setEnabled(False)
            return
        if item is None:
            return
        seq, ts, a = item
        rate = self.feed.fps()
        self.rate.setText(f"{rate:.1f} fps" if seq > 10 else "計測中")
        if self.frozen or self.seq == seq:
            return
        self.seq = seq
        self.status.setText(f"{a.shape[1]} × {a.shape[0]}   {self.feed.mode}")
        if self.rotate:
            a = cv2.rotate(a, cv2.ROTATE_180)
        self.pic.showImage(image_of(a), {"枠": self.transform(self.rect_norm)})
        self.freeze.setEnabled(True)
        self.apply.setEnabled(True)

    def shutdown(self, *_):
        self.timer.stop()
        self.feed.close(False)
        self.pic.im = None


class Settings(QDialog):
    def __init__(self, manager, session=None):
        super().__init__(manager.main)
        self.manager = manager
        self.main = manager.main
        self.session = session
        self.setWindowTitle("SevenReview   /   " + ("再合成" if session else "新規録画"))
        self.setMinimumWidth(706)
        self.resize(755, 575)
        self.meta = json.loads((session / "session.json").read_text("utf8")) if session else None
        if self.meta and self.meta.get("schema") != "SevenReview2":
            raise ValueError("SevenReview の session.json を選択してください")
        self.cfg = copy.deepcopy(self.meta["settings"] if session else manager.defaults())
        self.monitor = combo([])
        self.camera = combo([])
        self.audio = combo([])
        self.kind = combo(["再生音", "マイク・ライン", "使用しない"])
        self.audio.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.audio.setMinimumContentsLength(24)
        self.fps = combo(["60 fps", "30 fps"])
        self.fps.setCurrentIndex(0 if self.cfg.get("fps", 60) == 60 else 1)
        self.cpu = QCheckBox("CPU 固定")
        self.cpu.setChecked(self.cfg.get("cpu", False))
        self.rotate = QCheckBox("手元を180°回転")
        self.rotate.setChecked(self.cfg.get("rotate", True))
        self.delay = spin(self.cfg.get("cam_ms", 0), -3000, 3000)
        self.usb = QCheckBox("専コンを同時記録")
        c = self.main.cap
        self.usb.setChecked(bool(c.uid in c.devices) and self.cfg.get("usb", True))
        self.usb.setEnabled(c.uid in c.devices)
        self.folder = QLineEdit(self.cfg["folder"])
        lay = col(self, 18)
        lay.addLayout(
            row(
                label("素材を再合成" if session else "プレイを録画", "title"),
                None,
                label("SevenReview   /   LOCAL"),
            )
        )
        if session:
            lay.addWidget(label("元のMP4を残して、新しい合成動画を書き出します。"))
            lay.addWidget(label(str(session), "section"))
        else:
            self.profile = combo(
                [
                    "PlayLow  •  レーンと鍵盤の幅だけ",
                    "PlayLow  •  指定範囲全体",
                    "通常  •  停止後に自動合成",
                ]
            )
            self.profile.setCurrentIndex(
                (0 if self.cfg.get("lane_only", True) else 1) if self.cfg.get("play_low") else 2
            )
            lay.addLayout(row(label("録画方式"), self.profile, None))
            self.fillDevices()
            self.monitor.currentIndexChanged.connect(self.reset_screen)
            self.camera.currentIndexChanged.connect(self.reset_hand)
        source = QFrame()
        source.setObjectName("card")
        layout = col(source, 14)
        lay.addWidget(source)
        layout.addWidget(label("01    ゲーム画面", "section"))
        if not session:
            layout.addLayout(row(self.monitor, self.fps, self.cpu))
        self.boxstatus = label("")
        layout.addLayout(
            row(
                *([] if session else [button("録画範囲を指定", self.screen)]),
                button("レーン・鍵盤を指定", self.lane),
                self.boxstatus,
                None,
            )
        )
        if not session:
            self.hint = label("")
            layout.addWidget(self.hint)
        layout.addSpacing(4)
        layout.addWidget(label("02    手元カメラ", "section"))
        self.handbutton = button("切り抜き" if session else "ライブ確認・切り抜き", self.hand)
        self.camSize = combo(["720p  /  30 fps", "1080p  /  30 fps", "480p  /  30 fps"])
        self.camSize.setCurrentIndex([720, 1080, 480].index(self.cfg.get("cam_height", 720)))
        self.camSize.currentIndexChanged.connect(self.reset_hand)
        if not session:
            layout.addLayout(row(self.camera, self.camSize, self.handbutton))
        else:
            layout.addLayout(row(self.handbutton, None))
        layout.addLayout(
            row(self.rotate, label("参照位置  ms  （＋は後の映像）"), self.delay, None)
        )
        if not session:
            layout.addSpacing(4)
            layout.addWidget(label("03    音声と入力ログ", "section"))
            self.allowSilent = QCheckBox("音声を開けないときも映像と入力の記録を続ける")
            self.allowSilent.setChecked(self.cfg.get("allow_silent", True))
            self.soundTest = button("音声チェック", self.checkAudio)
            self.audioInfo = label("", "note")
            layout.addLayout(row(self.kind, self.audio, self.soundTest))
            layout.addWidget(self.allowSilent)
            layout.addWidget(self.audioInfo)
            self.kind.currentIndexChanged.connect(self.changeKind)
            self.audio.currentIndexChanged.connect(self.audioChanged)
            self.audioChanged()
            msg = c.devices.get(c.uid, "未接続") + f"   /   {len(c.mapping)} 鍵割当済み"
            layout.addLayout(row(self.usb, label(msg, "section"), None))
            if c.uid in c.devices and len(c.mapping) < 7:
                layout.addWidget(
                    label(
                        "未割り当ての入力もCSVに残ります。分析には先に「専コン」で鍵を登録してください。",
                        "note",
                    )
                )
            lay.addLayout(row(label("保存先"), self.folder, button("変更", self.pick)))
            self.showMonitor = QCheckBox("録画モニターを表示（別画面を優先）")
            self.showMonitor.setChecked(self.cfg.get("show_monitor", True))
            self.profile.currentIndexChanged.connect(self.update_status)
            self.toggleKey = selector(self.cfg)
            lay.addLayout(row(self.showMonitor, None, label("開始・停止"), self.toggleKey))
        self.update_status()
        if session:
            lay.addLayout(
                row(
                    button("戻る", self.reject),
                    None,
                    button("再合成する", lambda: self.submit("mix"), "primary"),
                )
            )
        else:
            lay.addLayout(
                row(
                    button("戻る", self.reject),
                    button("保存だけ", lambda: self.submit("save")),
                    None,
                    button("開始待機", lambda: self.submit("arm")),
                    button("●  録画開始", lambda: self.submit("start"), "primary"),
                )
            )
        self.mode = None

    def fillDevices(self):
        def fill(box, key, devices):
            if key != "monitor":
                box.addItem("使用しない", None)
            for d in devices:
                if key == "monitor":
                    title = f"画面 {d[1] + 1}    {d[2]} × {d[3]}   /   GPU {d[0]}"
                else:
                    title = d[1]
                box.addItem(title, list(d))
            previous = self.cfg.get(key, "new")
            if previous == "new":
                box.setCurrentIndex(0)
            else:
                for i in range(box.count()):
                    if box.itemData(i) == previous:
                        box.setCurrentIndex(i)
                        break
                else:
                    if key == "monitor":
                        self.reset_screen()
                    elif (
                        key == "audio"
                        and previous
                        and sum(d[1] == previous[1] for d in devices) == 1
                    ):
                        box.setCurrentIndex(
                            next(i + 1 for i, d in enumerate(devices) if d[1] == previous[1])
                        )
                    else:
                        box.setCurrentIndex(0)

        fill(self.monitor, "monitor", display_capture.monitors())
        for box, key, get in [(self.camera, "camera", cameras)]:
            try:
                devices = get()
            except Exception:
                devices = []
            fill(box, key, devices)
        self.choices = []
        for get in (audio_devices.outputs, audio_devices.microphones):
            try:
                self.choices.append([list(d) for d in get()])
            except Exception:
                self.choices.append([])
        previous = self.cfg.get("audio")
        self.kind.setCurrentIndex(
            2 if previous is None else 1 if audio_devices.is_mic(previous) else 0
        )
        self.changeKind(previous=previous)

    def changeKind(self, *args, previous="new"):
        self.audio.blockSignals(True)
        self.audio.clear()
        i = self.kind.currentIndex()
        if i < 2:
            choices = self.choices[i]
            for d in choices:
                self.audio.addItem(d[1], d)
            if not choices:
                self.audio.addItem("利用可能な機器なし", None)
            elif previous != "new" and previous:
                matches = [j for j, d in enumerate(choices) if d[1] == previous[1]]
                if previous in choices:
                    self.audio.setCurrentIndex(choices.index(previous))
                elif len(matches) == 1:
                    self.audio.setCurrentIndex(matches[0])
                else:
                    self.audio.insertItem(0, "前回の機器なし・選択してください", None)
                    self.audio.setCurrentIndex(0)
        self.audio.setEnabled(i < 2)
        self.audio.blockSignals(False)
        if hasattr(self, "soundTest"):
            self.audioChanged()

    def audioChanged(self):
        active = bool(self.audio.currentData())
        mic = self.kind.currentIndex() == 1
        self.soundTest.setText("1秒入力テスト" if mic else "音声チェック")
        self.soundTest.setEnabled(active)
        self.allowSilent.setEnabled(active)
        self.audioInfo.setToolTip("")
        if active and mic:
            msg = "選択したマイクで周囲の声や打鍵音も録音します。1秒テストは保存しません。"
        elif active:
            msg = "選択した出力先の全再生音を収録します。排他時はマイクまたは音声なしを選べます。"
        elif self.kind.currentIndex() == 2:
            msg = "音声なしで録画します。ゲームの排他モードはそのまま使えます。"
        else:
            msg = "使用する音声機器を選択するか「使用しない」を選んでください。"
        self.audioInfo.setText(msg)

    def checkAudio(self):
        mic = audio_devices.is_mic(self.audio.currentData())
        try:
            if mic:
                self.audioInfo.setText("マイク入力を1秒間確認中…")
                self.audioInfo.repaint()
                peak = audio_devices.mic_level(self.audio.currentData())
                note = (
                    "入力が小さいか無音です"
                    if peak < -60
                    else "音割れに注意"
                    if peak > -1
                    else "音声を検出しました"
                )
                self.audioInfo.setText(f"ピーク {peak:.1f} dBFS　{note}　／　保存なし")
                return
            hz, ch = audio_devices.check_audio(self.audio.currentData())
            self.audioInfo.setText(
                f"音声の初期化に成功  {hz} Hz  /  {ch} ch  ・  録音は開始していません。"
            )
        except audio_devices.AudioUnavailable as ex:
            self.audioInfo.setText(
                "マイクを開けません。接続とWindowsのマイク権限を確認してください。"
                if mic
                else "再生音声を開けません。排他時は「マイク・ライン」または「使用しない」を選択してください。"
            )
            self.audioInfo.setToolTip(str(ex))

    def reset_screen(self):
        self.cfg.update(
            region=display_capture.FULL,
            lane=display_capture.DEFAULT_LANE,
            keys=display_capture.DEFAULT_KEYS,
        )
        if hasattr(self, "boxstatus"):
            self.update_status()

    def reset_hand(self):
        self.cfg.update(hand=display_capture.FULL)
        self.update_status()

    def update_status(self, *_):
        b = self.cfg["region"]
        mon = self.cfg.get("monitor") if self.session else self.monitor.currentData()
        if not self.session:
            from sevenreview.recording.playlow import resolve

            low = self.profile.currentIndex() != 2
            self.showMonitor.setEnabled(not low)
            if low:
                self.showMonitor.setChecked(False)
            narrow = self.profile.currentIndex() == 0
            self.hint.setText(
                ("左右を自動で切り抜きます。" if narrow else "")
                + "PlayLow はモニターを停止。保存後は素材を開き、必要な時に「再合成」。"
                if low
                else "指定範囲を録画して、停止時に合成動画を書き出します。"
            )
            if mon:
                b = resolve(dict(self.cfg, monitor=mon, play_low=low, lane_only=narrow))["region"]
        self.boxstatus.setText(
            f"範囲 {round(b[2] * mon[2])} × {round(b[3] * mon[3])}" if mon else "画面なし"
        )
        has_cam = bool(self.cfg.get("camera") if self.session else self.camera.currentData())
        for w in (self.rotate, self.delay, self.handbutton, self.camSize):
            w.setEnabled(has_cam)

    def pick(self):
        path = QFileDialog.getExistingDirectory(self, "保存先", self.folder.text())
        if path:
            self.folder.setText(path)

    def values(self):
        if not self.session:
            if not self.monitor.currentData():
                raise ValueError("利用できる画面がありません")
            if not self.folder.text().strip():
                raise ValueError("保存先を指定してください")
            self.cfg.update(
                play_low=self.profile.currentIndex() != 2,
                lane_only=self.profile.currentIndex() == 0,
                monitor=self.monitor.currentData(),
                camera=self.camera.currentData(),
                audio=self.audio.currentData(),
                folder=self.folder.text().strip(),
                fps=[60, 30][self.fps.currentIndex()],
                cpu=self.cpu.isChecked(),
                usb=self.usb.isChecked(),
                allow_silent=self.allowSilent.isChecked(),
                show_monitor=self.showMonitor.isChecked(),
                toggle_key=self.toggleKey.currentData(),
                cam_height=[720, 1080, 480][self.camSize.currentIndex()],
            )
        self.cfg.update(rotate=self.rotate.isChecked(), cam_ms=self.delay.value())
        return self.cfg

    def preview(self, kind):
        cfg = self.values().copy()
        if self.session:
            return first_image(self.session / ("camera.mp4" if kind == "hand" else "game.mp4"))
        if kind == "region":
            cfg["region"] = display_capture.FULL
        # hide() would terminate QDialog.exec() and discard the user's edits.
        self.setWindowOpacity(0)
        self.main.setWindowOpacity(0)
        try:
            QApplication.processEvents()
            time.sleep(0.55)
            return display_capture.still(cfg)
        finally:
            self.main.setWindowOpacity(1)
            self.setWindowOpacity(1)
            self.raise_()
            self.activateWindow()

    def edit(self, kind, names, keys):
        a = self.preview(kind)
        boxes = {label: self.cfg[k] for label, k in zip(names, keys)}
        d = Region(self, image_of(a), boxes, names)
        if d.exec():
            if len(d.boxes) != len(names):
                raise ValueError("すべての枠を指定してください")
            for name, key in zip(names, keys):
                b = d.boxes[name]
                display_capture.rect(b, a.shape[1], a.shape[0])
                if kind == "region" and b != self.cfg["region"]:
                    self.cfg.update(
                        lane=display_capture.DEFAULT_LANE, keys=display_capture.DEFAULT_KEYS
                    )
                self.cfg[key] = b
            self.update_status()

    def screen(self):
        previous = self.cfg["region"]
        self.edit("region", ["録画範囲"], ["region"])
        if self.cfg["region"] != previous and self.profile.currentIndex() == 0:
            self.profile.setCurrentIndex(1)

    def lane(self):
        self.edit("lane", ["レーン", "鍵盤表示"], ["lane", "keys"])

    def hand(self):
        if self.session:
            return self.edit("hand", ["手元（回転前）"], ["hand"])
        dlg = LivePreview(self, self.values())
        if dlg.exec():
            self.cfg["hand"] = dlg.rect_norm
        dlg.deleteLater()

    def submit(self, mode):
        if not self.session and self.kind.currentIndex() != 2 and not self.audio.currentData():
            raise ValueError("機器を選び直すか「使用しない」を選んでください")
        self.values()
        if mode in ("arm", "start") and self.cfg["usb"] and not self.main.cap.mapping:
            text = "専コンの鍵が未登録です。物理番号はCSVに残りますが、自動分析には割り当てが必要です。"
            choice = QMessageBox(self)
            choice.setWindowTitle("専コンの設定")
            choice.setText(text)
            setkeys = choice.addButton("先に割り当てる", QMessageBox.AcceptRole)
            record = choice.addButton("このまま録画", QMessageBox.ActionRole)
            choice.addButton("戻る", QMessageBox.RejectRole)
            choice.exec()
            if choice.clickedButton() == setkeys:
                mode = "map"
            elif choice.clickedButton() != record:
                return
        self.mode = mode
        self.accept()
