"""Build the Qt widget hierarchy and connect its signals."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sevenreview.ui.window import Main
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from sevenreview.analysis.stairs import CHOICE
from sevenreview.input.capture import KEYS
from sevenreview.ui.timing_ui import TimingPanel
from sevenreview.ui.widgets import (
    Overview,
    Picture,
    Timeline,
    button,
    col,
    combo,
    label,
    row,
    spin,
)


def icon():
    p = QPixmap(64, 64)
    p.fill(Qt.transparent)
    a = QPainter(p)
    a.setRenderHint(QPainter.Antialiasing)
    a.setBrush(QColor("#68e1c3"))
    a.setPen(Qt.NoPen)
    a.drawRoundedRect(0, 0, 64, 64, 15, 15)
    a.setFont(QFont("Segoe UI", 33, QFont.Bold))
    a.setPen(QColor("#09271e"))
    a.drawText(p.rect(), Qt.AlignCenter, "7")
    a.end()
    return QIcon(p)


def build_ui(window: Main) -> None:
    base = QWidget()
    base.setObjectName("base")
    window.setCentralWidget(base)
    layout = col(base, 13)
    _header(window, layout)
    middle = _views(window, layout)
    _review_tabs(window, middle)
    _transport(window, layout)
    _timeline(window, layout)
    QApplication.instance().installEventFilter(window)


def _header(window: Main, layout: QVBoxLayout) -> None:
    logo = QLabel()
    logo.setPixmap(icon().pixmap(34, 34))
    window.name = label("映像未選択")
    window.name.setMinimumWidth(100)
    window.name.setMaximumWidth(360)
    window.device = button("専コン", window.deviceDialog)
    window.recordButton = button("●  録画", lambda: window.recorder.openDialog(), "primary")
    window.debugButton = button("遅延デバッグ", lambda: window.recorder.debug())
    window.remix = button("再合成", lambda: window.recorder.remix())
    window.recStatus = label("", "note")
    window.recStatus.setMaximumWidth(250)
    window.recStatus.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
    window.recStatus.setMinimumWidth(140)
    window.name.setMaximumWidth(245)
    layout.addLayout(
        row(
            logo,
            label("SevenReview  2.6.1 PlayLow preview", "title"),
            window.name,
            window.recStatus,
            None,
            window.device,
            button("切り抜き", window.crop),
            button("動画を開く", window.choose),
            window.remix,
            window.debugButton,
            window.recordButton,
        )
    )
    window.books = row()
    layout.addLayout(window.books)


def _views(window: Main, layout: QVBoxLayout) -> QHBoxLayout:
    mid = QHBoxLayout()
    mid.setSpacing(9)
    layout.addLayout(mid, 9)

    def panel(title, extra=None):
        f = QFrame()
        f.setObjectName("card")
        v = col(f, 7)
        v.addLayout(row(label(title, "section"), None, *(extra or [])))
        pic = Picture()
        v.addWidget(pic, 1)
        return f, pic

    f, window.lane = panel("01   譜面レーン")
    mid.addWidget(f, 29)
    center = QVBoxLayout()
    mid.addLayout(center, 56)
    window.rot = button("180° 回転", window.rotate)
    window.rot.setCheckable(True)
    window.track = button("指先追跡", window.trackToggle)
    window.track.setCheckable(True)
    f, window.hand = panel("02   手元", [button("鍵領域", window.boxes), window.track, window.rot])
    center.addWidget(f, 7)
    window.handText = label("")
    window.handText.setMaximumWidth(600)
    window.handText.setMinimumWidth(1)
    window.handText.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    center.addWidget(window.handText)
    f, window.keys = panel("03   ゲーム内の鍵盤", [label("ゲーム映像基準")])
    center.addWidget(f, 4)
    return mid


def _review_tabs(window: Main, mid: QHBoxLayout) -> None:
    window.tabs = QTabWidget()
    mid.addWidget(window.tabs, 39)
    window.tabs.setMinimumWidth(365)
    window.tabs.setMaximumWidth(465)

    def tab(name):
        x = QWidget()
        window.tabs.addTab(x, name)
        return col(x, 9)

    r = tab("打鍵記録")
    window.mode = combo(["手動", "映像推定", "期待"])
    window.finger = combo(CHOICE)
    r.addLayout(row(label("出所"), window.mode, None, label("実際の指"), window.finger))
    r.addLayout(row(*[button(k, lambda k=k: window.add(k), "key") for k in KEYS[:7]]))
    r.addLayout(
        row(
            *[button(k, lambda k=k: window.add(k)) for k in KEYS[7:]],
            button("担当指の設定", window.fingers),
        )
    )
    window.hint = label("")
    window.hint.setWordWrap(True)
    r.addWidget(window.hint)
    window.table = QTreeWidget()
    window.table.setHeaderLabels(["映像時刻", "鍵", "出所", "実際の指"])
    window.table.setRootIsDecorated(False)
    window.table.setAlternatingRowColors(False)
    for i, n in enumerate([102, 48, 75, 73]):
        window.table.setColumnWidth(i, n)
    window.table.itemClicked.connect(window.gotoRow)
    r.addWidget(window.table, 1)
    r.addLayout(
        row(
            button("指を反映", window.applyFinger),
            button("削除", window.delete),
            None,
            button("期待CSV", window.expected),
            button("書出", window.export),
        )
    )
    window.note = label("未同期  ・  BAD 表示から原因や早遅は断定できません", "note")
    window.note.setWordWrap(True)
    r.addWidget(window.note)
    r = tab("階段分析")
    window.tol = spin(50, 1, 500)
    window.chord = spin(12, 0, 80)
    r.addLayout(row(label("許容 ±ms"), window.tol, label("同時 ms"), window.chord))
    window.scope = combo(["A–B 区間", "映像全体"])
    window.src = combo(["全出所", "手動", "映像推定", "USB"])
    r.addLayout(row(window.scope, window.src))
    window.report = QPlainTextEdit()
    window.report.setReadOnly(True)
    r.addWidget(window.report, 1)
    r.addWidget(label("練習用の独自判定です。ゲーム公式の判定とは異なります。", "note"))
    for w in [window.scope, window.src]:
        w.currentIndexChanged.connect(window.analyze)
    for w in [window.tol, window.chord]:
        w.valueChanged.connect(window.analyze)
    r = tab("USB 同期")
    r.addLayout(
        row(
            button("USBログを開く", window.loadLog),
            button("同期解除", window.resetSync),
            button("ログを外す", window.unload),
        )
    )
    window.logname = label("ログなし")
    window.logname.setWordWrap(True)
    r.addWidget(window.logname)
    helptext = label(
        "録画前後の 1→3→7 からログの打鍵を選択し、対応する映像フレームで開始点・終了点を設定します。"
    )
    helptext.setWordWrap(True)
    r.addWidget(helptext)
    window.marks = combo([])
    r.addWidget(window.marks)
    r.addLayout(
        row(
            button("① 開始点を設定", lambda: window.setPoint(0)),
            button("② 終了点を設定", lambda: window.setPoint(1)),
        )
    )
    window.syncstate = label("未同期", "note")
    window.syncstate.setWordWrap(True)
    r.addWidget(window.syncstate)
    window.cam = spin(0, -5000, 5000)
    window.game = spin(0, -5000, 5000)
    r.addLayout(row(label("手元の参照位置  ms"), None, window.cam))
    r.addLayout(row(label("USBをゲーム映像上で移動  ms"), None, window.game))
    window.cam.valueChanged.connect(window.delays)
    window.game.valueChanged.connect(window.delays)
    r.addWidget(label("＋値は後の時刻。未同期のUSBは照合対象外です。"))
    r.addStretch()
    window.timing = TimingPanel(window)
    window.tabs.addTab(window.timing, "差分")
    window.tabs.currentChanged.connect(window.analyze)


def _transport(window: Main, layout: QVBoxLayout) -> None:
    window.slider = QSlider(Qt.Horizontal)
    window.slider.setTracking(False)
    window.slider.sliderPressed.connect(window.pause)
    window.slider.valueChanged.connect(window.seekIndex)
    window.total = label("00:00.000")
    layout.addLayout(row(window.slider, window.total))
    window.play = button("▶  再生", window.toggle, "primary")
    window.play.setMinimumWidth(82)
    window.speed = combo(["0.25 ×", "0.5 ×", "1.0 ×"])
    window.speed.currentIndexChanged.connect(window.anchor)
    window.clock = label("00:00.000", "clock")
    window.frame = label("F 0")
    window.jump = QLineEdit()
    window.jump.setPlaceholderText("1:53.2")
    window.jump.setMaximumWidth(95)
    window.jump.returnPressed.connect(window.jumpTo)
    window.jump.setFocusPolicy(Qt.ClickFocus)
    window.aa = button("A 設定", lambda: window.bound("a"))
    window.bb = button("B 設定", lambda: window.bound("b"))
    window.loop = button("↻  ループ", window.save)
    window.loop.setCheckable(True)
    window.sound = button("音声", window.soundChange)
    window.sound.setCheckable(True)
    window.sound.setEnabled(False)
    layout.addLayout(
        row(
            button("◀ 1", lambda: window.step(-1)),
            window.play,
            button("1 ▶", lambda: window.step(1)),
            window.speed,
            window.sound,
            window.clock,
            window.frame,
            None,
            window.aa,
            window.bb,
            window.loop,
            None,
            window.jump,
            button("移動", window.jumpTo),
        )
    )


def _timeline(window: Main, layout: QVBoxLayout) -> None:
    window.zoom = combo(["1 秒", "3 秒", "5 秒", "10 秒", "30 秒"])
    window.zoom.setCurrentIndex(1)
    window.zoom.currentIndexChanged.connect(window.zoomChange)
    window.overlay = button("重ね表示")
    window.overlay.setCheckable(True)
    window.showNotes = QCheckBox("ノーツ")
    window.showNotes.setChecked(True)
    window.overlay.toggled.connect(window.change_view)
    window.showNotes.toggled.connect(window.change_view)
    window.legend = QLabel()
    window.notesBtn = button("ノーツ比較", window.timing.compare)
    layout.addLayout(
        row(
            label("タイムライン", "section"),
            window.showNotes,
            window.overlay,
            window.legend,
            None,
            window.notesBtn,
            label("表示幅"),
            window.zoom,
        )
    )
    window.overview = Overview()
    layout.addWidget(window.overview)
    window.overview.inspect.connect(window.timing.from_timeline)
    window.line = Timeline()
    window.line.seek.connect(window.goto)
    layout.addWidget(window.line, 3)
    window.line.inspect.connect(window.timing.from_timeline)
    window.change_view()
