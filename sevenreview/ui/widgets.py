from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sevenreview.analysis.timing import COLORS as RESULT_COLORS
from sevenreview.playback.movie import stamp

STYLE = """
* { color:#e6ecf4; font-family:"Yu Gothic UI","Meiryo UI"; font-size:13px; }
QMainWindow,QDialog,QWidget#base {background:#0c1016}
QFrame#card,QTabWidget::pane {background:#141b25;border:1px solid #273342;border-radius:9px}
QLabel#dim,QCheckBox {color:#a4b3c6}
QLabel#title {font-size:20px;font-weight:700}
QLabel#clock {font: bold 19px "Consolas";color:#71e8cd}
QLabel#section {font-weight:700;color:#c5d3e6}
QLabel#note {color:#ffcc7a}
QPushButton,QComboBox,QLineEdit,QSpinBox,QDoubleSpinBox {background:#1b2532;border:1px solid #324153;border-radius:6px;padding:5px 9px;min-height:19px}
QPushButton:hover {background:#29384b;border-color:#536881}
QPushButton:checked,QPushButton#primary {background:#68e1c3;color:#09251f;font-weight:700;border:1px solid #68e1c3}
QPushButton#primary:hover {background:#92f5d9}
QPushButton:disabled {color:#66778d}
QPushButton#key {font: bold 16px "Segoe UI";padding:4px 2px;min-height:24px}
QTabBar::tab {background:#101721;padding:8px 11px;color:#93a7be;border-bottom:2px solid #273242}
QTabBar::tab:selected {color:#75e9ca;border-bottom:2px solid #75e9ca}
QTreeWidget,QPlainTextEdit,QListWidget,QAbstractItemView {background:#101721;border:1px solid #283547;border-radius:5px;selection-background-color:#234539;outline:0px}
QHeaderView::section {background:#1d2836;border:none;color:#9eafc5;padding:4px}
QTreeWidget::item {height:24px}
QSlider::groove:horizontal {background:#283446;height:5px;border-radius:2px}
QSlider::sub-page:horizontal {background:#65d9c3;border-radius:2px}
QSlider::handle:horizontal {background:#93ffe2;width:12px;margin:-4px 0;border-radius:6px}
QToolTip {background:#253246;color:white}
QScrollBar:vertical {background:#101721;width:10px}
QScrollBar::handle:vertical {background:#405069;min-height:18px;border-radius:4px}
"""


def label(t, style="dim"):
    x = QLabel(t)
    x.setObjectName(style)
    return x


def button(t, fn=None, style=""):
    x = QPushButton(t)
    x.setObjectName(style)
    x.setCursor(Qt.PointingHandCursor)
    if fn:
        x.clicked.connect(lambda checked=False: fn())
    x.setFocusPolicy(Qt.NoFocus)
    return x


def row(*items):
    layout = QHBoxLayout()
    layout.setSpacing(6)
    for w in items:
        if w is None:
            layout.addStretch()
        elif isinstance(w, QWidget):
            layout.addWidget(w)
        else:
            layout.addLayout(w)
    return layout


def col(parent, margin=10):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(7)
    return layout


def combo(items):
    c = QComboBox()
    c.addItems(items)
    return c


def spin(v, a, b):
    c = QSpinBox()
    c.setRange(a, b)
    c.setValue(v)
    return c


def okcancel(d):
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setText("適用")
    bb.button(QDialogButtonBox.Cancel).setText("キャンセル")
    bb.accepted.connect(d.accept)
    bb.rejected.connect(d.reject)
    return bb


class Picture(QWidget):
    selected = Signal(list)

    def __init__(self):
        super().__init__()
        self.im = None
        self.boxes = {}
        self.dots = []
        self.start = None
        self.drag = None
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setMinimumSize(40, 40)

    def showImage(self, im, boxes=None, dots=None):
        self.im = im
        self.boxes = boxes or {}
        self.dots = dots or []
        self.update()

    def rectImage(self):
        r = self.im.rect().size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRect(
            (self.width() - r.width()) // 2,
            (self.height() - r.height()) // 2,
            r.width(),
            r.height(),
        )

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#080d13"))
        if not self.im:
            p.setPen(QColor("#8190a4"))
            p.drawText(self.rect(), Qt.AlignCenter, "映像を開いてください")
            return
        r = self.rectImage()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(r, self.im)

        def point(x, y):
            return QPointF(r.left() + x * r.width(), r.top() + y * r.height())

        for k, (x, y, w, h) in self.boxes.items():
            rect = QRectF(point(x, y), point(x + w, y + h))
            p.setPen(QPen(QColor("#65f1c8"), 1.4))
            p.drawRect(rect)
            p.fillRect(QRectF(rect.left(), rect.top(), 21, 19), QColor("#143934"))
            p.drawText(rect.topLeft() + QPointF(6, 14), k)
        p.setRenderHint(QPainter.Antialiasing)
        for x, y, name in self.dots:
            a = point(x, y)
            p.setPen(QPen(QColor("#0d1622"), 2))
            p.setBrush(QColor("#ffc76e"))
            p.drawEllipse(a, 5, 5)
            p.setPen(QColor("#fff4cb"))
            p.fillRect(QRectF(a.x() + 5, a.y() - 17, 34, 18), QColor("#13212e"))
            p.drawText(a + QPointF(8, -3), name)
        if self.drag:
            p.setPen(QPen(QColor("#ffcc66"), 2))
            p.drawRect(self.drag)

    def mousePressEvent(self, e):
        if self.im and self.rectImage().contains(e.pos()):
            self.start = e.pos()

    def mouseMoveEvent(self, e):
        if self.start is not None:
            self.drag = QRect(self.start, e.pos()).normalized().intersected(self.rectImage())
            self.update()

    def mouseReleaseEvent(self, e):
        if self.drag and self.drag.width() > 4 and self.drag.height() > 4:
            r = self.rectImage()
            b = self.drag
            self.selected.emit(
                [
                    (b.x() - r.x()) / r.width(),
                    (b.y() - r.y()) / r.height(),
                    b.width() / r.width(),
                    b.height() / r.height(),
                ]
            )
        self.start = self.drag = None
        self.update()


class Region(QDialog):
    def __init__(self, parent, im, boxes, names):
        super().__init__(parent)
        self.setWindowTitle("領域の指定")
        self.resize(960, 650)
        self.boxes = boxes.copy()
        self.names = names
        layout = col(self)
        self.pick = combo(names)
        layout.addLayout(
            row(
                self.pick,
                label("画像をドラッグして範囲を指定  ・  適用で保存"),
                None,
                button("この枠を消す", self.remove),
            )
        )
        self.pic = Picture()
        layout.addWidget(self.pic, 1)
        self.pic.showImage(im, self.boxes)
        self.pic.selected.connect(self.add)
        layout.addWidget(okcancel(self))

    def add(self, b):
        self.boxes[self.pick.currentText()] = b
        self.pic.update()
        self.pick.setCurrentIndex(min(len(self.names) - 1, self.pick.currentIndex() + 1))

    def remove(self):
        self.boxes.pop(self.pick.currentText(), None)
        self.pic.update()


COLORS = {"期待": "#9dacf9", "手動": "#65e1c2", "映像推定": "#ffbf6d", "USB": "#64bafe"}


class Timeline(QWidget):
    seek = Signal(int)
    inspect = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(153)
        self.setMaximumHeight(245)
        self.events = []
        self.t = 0
        self.span = 3000000
        self.a = self.b = None
        self.overlay = False
        self.show_notes = True
        self.results = []
        self.compare_events = []
        self.hits = []
        self.focus_id = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)

    def coord(self, t):
        return 62 + (t - self.t + self.span / 2) * (self.width() - 73) / self.span

    def mousePressEvent(self, e):
        for box, uid, t, tip in reversed(self.hits):
            if box.contains(e.position()):
                self.inspect.emit(uid)
                self.seek.emit(t)
                return
        t = self.t + ((e.position().x() - 62) / (self.width() - 73) - 0.5) * self.span
        self.seek.emit(round(t))

    def mouseMoveEvent(self, e):
        self.setToolTip(
            next(
                (tip for box, uid, t, tip in reversed(self.hits) if box.contains(e.position())),
                "クリックで移動",
            )
        )

    def draw_comparison(self, p, lh):
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(QFont("Yu Gothic UI", 9, QFont.Bold))
        used = {}
        w = self.width()
        for r in self.results:
            e, a = r["expected"], r["actual"]
            key = r["key"]
            j = int(key) if key.isdigit() else 0
            mid = 23 + (j + 0.5) * lh
            xe = self.coord(e["t"]) if e else None
            xa = self.coord(a["t"]) if a else None
            coords = [x for x in (xe, xa) if x is not None]
            if max(coords) < 48 or min(coords) > w:
                continue
            tag = r["state"]
            c = QColor(RESULT_COLORS[tag])
            if r["uid"] == self.focus_id:
                p.fillRect(
                    QRectF(min(coords) - 9, mid - lh / 2, max(coords) - min(coords) + 18, lh),
                    QColor(255, 255, 255, 39),
                )
            if a and e:
                p.setPen(QPen(c, 2.5))
                p.drawLine(QPointF(xe, mid), QPointF(xa, mid))
            tip = f"{key}  {tag}   期待 {stamp(e['t']) if e else '—'}   実入力 {stamp(a['t']) if a else '—'}"
            if r["delta"] is not None:
                tip += f"   {r['delta']:+.1f} ms"
            if e:
                p.setPen(QPen(QColor("#b2b7ff"), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(xe - 5, mid - 6, 10, 12))
                self.hits.append((QRectF(xe - 6, mid - 8, 12, 16), r["uid"], e["t"], tip))
            if a:
                p.setBrush(c)
                p.setPen(QPen(QColor("#101721"), 1))
                p.drawEllipse(QPointF(xa, mid), 4.7, 4.7)
                self.hits.append((QRectF(xa - 5, mid - 8, 10, 16), r["uid"], a["t"], tip))
            if tag == "未照合":
                continue
            if tag == "抜け":
                s = "× 抜け"
            elif tag == "余分":
                s = "＋余分"
            else:
                s = (
                    "↔ " if tag == "順序違い" else "同 " if tag == "同時化" else ""
                ) + f"{r['delta']:+.0f}"
            left = max(coords) + 9
            tw = p.fontMetrics().horizontalAdvance(s) + 6
            if self.span > 5000000 and tag != "正常":
                s = {
                    "順序違い": "↔",
                    "同時化": "同",
                    "早い": "−",
                    "遅い": "+",
                    "抜け": "×",
                    "余分": "+",
                }.get(tag, "")
                tw = 15
            if self.span > 5000000 and tag == "正常":
                continue
            if left < used.get(j, 0):
                continue
            used[j] = left + tw
            rect = QRectF(left, mid - 8, tw, 16)
            p.fillRect(rect, QColor("#111a24"))
            p.setPen(c)
            p.drawText(rect, Qt.AlignCenter, s)
            self.hits.append((rect, r["uid"], r["t"], tip))

    def paintEvent(self, ev):
        self.hits = []
        p = QPainter(self)
        w = self.width()
        h = self.height()
        p.fillRect(self.rect(), QColor("#101721"))
        p.setFont(QFont("Consolas", 9))
        lh = (h - 23) / 8
        for j, k in enumerate(["皿"] + list("1234567")):
            y = 23 + j * lh
            p.fillRect(QRectF(0, y, w, lh - 1), QColor("#1d2735" if j % 2 == 0 else "#17212d"))
            p.setPen(QColor("#aebed0"))
            p.drawText(QRectF(0, y, 58, lh), Qt.AlignCenter, k if j else "皿 ↔")
            p.setPen(QColor("#2a3645"))
            p.drawLine(QPointF(62, y + lh / 2), QPointF(w, y + lh / 2))
        step = self.span // 10
        for i in range(-6, 7):
            t = (self.t // step + i) * step
            x = int(self.coord(t))
            if not 62 <= x < w:
                continue
            p.setPen(QColor("#324052"))
            p.drawLine(x, 21, x, h)
            if t >= 0 and x < w - 35:
                p.setPen(QColor("#98abc0"))
                p.drawText(x - 30, 15, stamp(t))
        p.setClipRect(60, 0, w - 60, h)
        for t, k in [(self.a, "A"), (self.b, "B")]:
            if t is not None:
                x = int(self.coord(t))
                p.setPen(QColor("#e9b472"))
                p.drawLine(x, 20, x, h)
                p.drawText(x + 3, 33, k)
        compare = bool(self.overlay and self.results)
        for e in self.compare_events if compare else self.events:
            if e["source"] == "期待" and (compare or not self.show_notes):
                continue
            x = self.coord(e["t"])
            x2 = self.coord(e.get("end", e["t"]))
            if x2 < 54 or x > w:
                continue
            j = int(e["key"]) if e["key"].isdigit() else 0
            y = 23 + j * lh + (0 if e["source"] == "期待" else lh / 2)
            c = QColor(COLORS[e["source"]])
            if compare:
                c.setAlpha(84)
                p.fillRect(QRectF(x, 23 + (j + 0.5) * lh - 2, max(3, x2 - x), 4), c)
                continue
            p.fillRect(QRectF(x - 3, y + 1, max(7, x2 - x + 3), max(3, lh / 2 - 2)), c)
            if not j:
                p.setPen(c)
                p.drawText(QPointF(x + 6, y + lh / 2), e["key"][-1])
        if compare:
            self.draw_comparison(p, lh)
        x = int(self.coord(self.t))
        p.setPen(QPen(QColor("#f9fbff"), 1.5))
        p.drawLine(x, 20, x, h)
        p.fillRect(x - 4, 18, 9, 4, QColor("#ffffff"))


class Overview(QWidget):
    inspect = Signal(str)

    def __init__(self):
        super().__init__()
        self.rows = []
        self.end = 1
        self.t = 0
        self.setFixedHeight(16)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("全体の要確認箇所。クリックで一番近い箇所へ移動します。")
        self.hide()

    def set_rows(self, rows, end):
        self.end = max(1, end)
        self.rows = [r for r in rows if r["state"] not in ("正常", "未照合")]
        self.update()

    def mousePressEvent(self, e):
        if self.rows:
            t = e.position().x() * self.end / self.width()
            self.inspect.emit(min(self.rows, key=lambda r: abs(r["t"] - t))["uid"])

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#192331"))
        for r in self.rows:
            h = 8 if r["state"] in ("早い", "遅い") else 14
            x = int(r["t"] * self.width() / self.end)
            p.fillRect(x - 1, 15 - h, 3, h, QColor(RESULT_COLORS[r["state"]]))
        p.fillRect(int(self.t * self.width() / self.end) - 1, 0, 3, 16, QColor("#ffffff"))
