"""Side-by-side local A/B measurement history."""

import json
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from sevenreview.analysis.latency import VERSION, comparison, export
from sevenreview.playback.movie import stamp
from sevenreview.ui.shortcuts import selector
from sevenreview.ui.widgets import button, col, combo, label, row

COLORS = ["#69ddc0", "#85baff"]


def fmt(n, unit=""):
    return "—" if n is None else f"{n:.1f}" + unit


class Plot(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(134)
        self.pair = []
        self.chart_type = 0

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0a1019"))
        w = self.width() - 74
        h = self.height() - 35
        length = max([r["duration"] for r in self.pair if r] + [1000])
        high = 300 if not self.chart_type else 100
        p.setRenderHint(QPainter.Antialiasing)

        def X(t):
            return 51 + w * t / length

        def Y(v):
            return 13 + (1 - v / high) * h

        for i in range(5):
            x = X(length * i / 4)
            p.setPen(QColor("#253548"))
            p.drawLine(QPointF(x, 13), QPointF(x, h + 13))
            p.setPen(QColor("#8598b0"))
            p.drawText(
                int(x) - 17,
                h + 30,
                f"{length * i / 4000:.1f}s" if length < 15000 else f"{length * i / 4000:.0f}s",
            )
        for y in [0, high / 2, high]:
            p.setPen(QColor("#29394b"))
            p.drawLine(QPointF(51, Y(y)), QPointF(X(length), Y(y)))
            p.setPen(QColor("#91a4bd"))
            p.drawText(5, int(Y(y)) + 4, str(int(y)) + (" %" if self.chart_type else " ms"))
        for i, r in enumerate(self.pair):
            if not r:
                continue
            for a, b, _ in r["stops"]:
                p.fillRect(QRectF(X(a), 13, max(2, X(b) - X(a)), h), QColor(252, 131, 99, 80))
            p.setPen(QPen(QColor(COLORS[i]), 1.5))
            p.setBrush(QColor(COLORS[i]))
            if self.chart_type:
                last = None
                for a in r["load"]:
                    if a[self.chart_type] is None:
                        continue
                    pos = QPointF(X(a[0]), Y(a[self.chart_type]))
                    if last:
                        p.drawLine(last, pos)
                    last = pos
            else:
                for t, _, _, dt, _ in r["rows"]:
                    if dt is not None:
                        p.drawEllipse(QPointF(X(t), Y(dt)), 2, 2)
                if r["p50"] is not None:
                    p.setPen(QPen(QColor(COLORS[i]), 1.2, Qt.DashLine))
                    p.drawLine(QPointF(51, Y(r["p50"])), QPointF(X(r["duration"]), Y(r["p50"])))
        if not any(self.pair):
            p.setPen(QColor("#bdcadc"))
            p.drawText(
                self.rect(),
                Qt.AlignCenter,
                "同じ曲で A と B を計測すると、ここに結果を表示します。",
            )


class Debug(QDialog):
    def __init__(self, m):
        super().__init__(m.main)
        self.m = m
        self.choice = None
        self.setWindowTitle("SevenReview  2.5.1   /   遅延デバッグ")
        self.resize(1000, 780)
        self.setMinimumWidth(820)
        layout = col(self, 16)
        self.trial = QLineEdit(getattr(m, "trial", ""))
        self.trial.setPlaceholderText("曲・譜面・設定のメモ（任意）")
        self.trial.setMaxLength(55)
        self.cfg = m.defaults()
        self.toggleKey = selector(self.cfg)
        self.arm = QCheckBox("開始待機")
        self.arm.setChecked(bool(self.toggleKey.currentData()))
        self.toggleKey.currentIndexChanged.connect(
            lambda *_: self.arm.setChecked(bool(self.toggleKey.currentData()))
        )
        self.arm.setToolTip(
            "オンならゲームに戻ってから開始。オフならA・Bボタンでカウントダウンを開始。"
        )
        self.config = button("録画設定", self.settings)
        layout.addLayout(
            row(
                label("遅延デバッグ", "title"),
                self.trial,
                self.arm,
                label("開始・停止"),
                self.toggleKey,
                self.config,
            )
        )
        self.description = label("")
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.choices = []
        self.starts = []
        for i, mode in enumerate("AB"):
            box = combo([])
            box.setMinimumWidth(280)
            start = button(
                ("A   録画なしで計測" if i == 0 else "B   録画しながら計測"),
                lambda j=i: self.begin(j),
                "primary" if not i else "",
            )
            start.setMinimumWidth(188)
            self.starts.append(start)
            box.currentIndexChanged.connect(self.refresh)
            self.choices.append(box)
            tag = label("●  " + mode, "section")
            tag.setStyleSheet("color:" + COLORS[i])
            layout.addLayout(
                row(tag, box, button("フォルダー", lambda j=i: self.folder(j)), None, start)
            )
        self.banner = QFrame()
        self.banner.setObjectName("card")
        banner = col(self.banner, 10)
        self.head = label("", "title")
        self.note = label("", "note")
        self.note.setWordWrap(True)
        banner.addWidget(self.head)
        banner.addWidget(self.note)
        layout.addWidget(self.banner)
        self.view = combo(["USB → 鍵盤点灯", "CPU 使用率", "GPU 0 使用率", "NVENC 使用率"])
        self.view.currentIndexChanged.connect(self.refresh)
        self.legend = label("点は打鍵、破線は中央値、赤帯は取得停止・映像静止の候補")
        layout.addLayout(row(self.view, self.legend, None, label("経過秒")))
        self.plot = Plot()
        layout.addWidget(self.plot, 3)
        self.tab = combo(["比較結果", "A の打鍵", "B の打鍵", "停止区間", "鍵ごとの中央値"])
        self.tab.currentIndexChanged.connect(self.refresh)
        self.hint = label("")
        layout.addLayout(row(self.tab, self.hint, None, button("比較CSV", self.write)))
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setMinimumHeight(158)
        self.table.cellDoubleClicked.connect(self.jump)
        layout.addWidget(self.table, 4)
        explain = label(
            "A も画面を取得し、USBログと数値を保存します。物理的な表示遅延は測れません。"
        )
        layout.addLayout(row(explain, None, button("閉じる", self.reject)))
        self.reload()

    def reload(self):
        c = self.cfg
        folder = Path(c["folder"])
        can = self.m.stage == "idle"
        self.config.setEnabled(can)
        self.arm.setEnabled(can)
        self.toggleKey.setEnabled(can)
        for start in self.starts:
            start.setEnabled(can)

        def name(k):
            x = c.get(k)
            return x[1] if x else "なし"

        mon = c.get("monitor")
        self.description.setText(
            (
                "同じ曲・同じ区間で各20打以上。A は録音・カメラなし。B は保存済み設定を使用。\n"
                + (
                    f"画面 {mon[1] + 1}   {c.get('fps', 60)} fps"
                    if mon
                    else "先に録画設定を保存してください"
                )
                + f"   /   B のカメラ  {name('camera')}   /   音声  {name('audio')}   /   モニター "
                + ("オン" if c.get("show_monitor", True) else "オフ")
            )
        )
        self.reports = {}
        for box in self.choices:
            box.blockSignals(True)
            box.clear()
        for f in sorted(folder.glob("SR_*/latency.json"), reverse=True):
            try:
                r = json.loads(f.read_text("utf8"))
                if r.get("version") != VERSION or r.get("mode") not in ("A", "B"):
                    continue
                box = self.choices[int(r["mode"] == "B")]
                desc = (
                    ("模擬  " if r["simulation"] else "")
                    + r["date"]
                    + "   "
                    + str(r["valid"])
                    + "打   "
                    + r["trial"]
                )
                box.addItem(desc, str(f.parent))
                self.reports[str(f.parent)] = r
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass
        for box in self.choices:
            if not box.count():
                box.addItem("未計測", None)
            box.blockSignals(False)
        if not self.trial.text() and self.reports:
            self.trial.setText(next(iter(self.reports.values()))["trial"])
        self.refresh()

    def settings(self):
        self.choice = "settings"
        self.accept()

    def begin(self, i):
        c = self.m.main.cap
        if not self.cfg.get("monitor"):
            QMessageBox.information(
                self, "計測", "「録画設定」で画面を選び「保存だけ」を押してください。"
            )
            return
        if c.uid not in c.devices or not set("1234567") <= set(c.mapping.values()):
            QMessageBox.information(
                self, "計測", "「専コン」で接続と1〜7鍵の割り当てを確認してください。"
            )
            return
        self.m.trial = self.trial.text().strip()
        self.cfg["toggle_key"] = self.toggleKey.currentData()
        self.choice = ("AB"[i], self.arm.isChecked())
        self.accept()

    def folder(self, i):
        p = self.choices[i].currentData()
        if p:
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def write(self):
        if not any(self.pair):
            return
        p = QFileDialog.getSaveFileName(
            self, "遅延比較を書き出す", "latency_AB.csv", "CSV (*.csv)"
        )[0]
        if p:
            export(p, [r for r in self.pair if r])

    def refresh(self, *_):
        self.pair = [self.reports.get(box.currentData()) for box in self.choices]
        a, b = self.pair
        delta, msg = comparison(a, b)
        self.head.setText(
            "録画の影響  ｜  比較待ち"
            if delta is None
            else f"中央値の差   {delta:+.1f} ms     ｜     A  {a['p50']:.1f} ms    →    B  {b['p50']:.1f} ms"
        )
        self.note.setText(
            ("模擬データ   " if any(r and r["simulation"] for r in self.pair) else "")
            + (
                ("B − A。プラスは録画中の点灯が遅いことを示します。  " if delta is not None else "")
                + msg
            )
        )
        self.plot.pair = self.pair
        self.plot.chart_type = self.view.currentIndex()
        self.plot.update()
        self.legend.setText(
            "赤帯は取得停止・映像静止の候補。負荷はPC全体の値です。"
            if self.plot.chart_type
            else "点は打鍵、破線は中央値、赤帯は取得停止・映像静止の候補"
        )
        desc = ""
        if b:
            desc = (
                "B   "
                + b["codec"]
                + "  /  音声 "
                + ("あり" if b["audio"] else "なし")
                + "  /  モニター設定 "
                + ("オン" if b["preview"] else "オフ")
            )
        self.hint.setText(
            "B の行をダブルクリックで映像へ" if self.tab.currentIndex() in (2, 3) else desc
        )
        idx = self.tab.currentIndex()
        table = self.table
        self.targets = []
        values = []
        if idx == 0:
            headers = ["測定項目", "A    録画なし", "B    録画あり", "差    B − A"]

            def count(r):
                return f"{r['valid']} / {r['total']} 打" if r else "—"

            values.append(["照合数 / 7鍵押下", count(a), count(b), "—"])
            for key, title, unit in [
                ("p50", "中央値", " ms"),
                ("p95", "遅い側の境目（P95）", " ms"),
                ("longest", "全計測の最長停止候補", " ms"),
                ("interval", "画面取得間隔 P95", " ms"),
                ("cpu", "CPU 中央値", " %"),
                ("gpu", "GPU 0 中央値", " %"),
                ("nvenc", "NVENC 中央値", " %"),
                ("encode", "映像の符号化処理 P95", " ms"),
                ("camera", "カメラ受信", " fps"),
                ("camera_ms", "手元フレーム間隔 P95", " ms"),
                ("mic_peak", "マイク音の山（推定）", " ms"),
            ]:
                x, y = [r.get(key) if r else None for r in self.pair]
                suffix = " pt" if unit == " %" else unit
                values.append(
                    [
                        title,
                        fmt(x, unit),
                        fmt(y, unit),
                        (
                            f"{y - x:+.1f}" + suffix
                            if delta is not None and None not in (x, y)
                            else "—"
                        ),
                    ]
                )
            for title, key in [
                ("停止候補数", "stops"),
                ("画面取得数", "samples"),
                ("鍵盤検出数", "visible"),
                ("補完相当フレーム数", "duplicates"),
            ]:
                values.append(
                    [
                        title,
                        *[
                            str(len(r[key]) if key == "stops" else r[key]) if r else "—"
                            for r in self.pair
                        ],
                        "—",
                    ]
                )
        elif idx in (1, 2):
            headers = ["USB受信", "鍵", "点灯候補", "差 ms", "状態"]
            r = self.pair[idx - 1]
            for t, k, c, x, state in r["rows"] if r else []:
                values.append(
                    [
                        stamp(t * 1000),
                        str(k),
                        stamp(c * 1000) if c is not None else "—",
                        fmt(x),
                        state,
                    ]
                )
                self.targets.append((idx - 1, t))
        elif idx == 3:
            headers = ["条件", "開始", "終了", "長さ", "種類"]
            for i, r in enumerate(self.pair):
                for lo, hi, kind in r["stops"] if r else []:
                    values.append(
                        ["AB"[i], stamp(lo * 1000), stamp(hi * 1000), fmt(hi - lo, " ms"), kind]
                    )
                    self.targets.append((i, lo))
        else:
            from sevenreview.analysis.latency import pct

            headers = ["鍵", "A   中央値 / 打数", "B   中央値 / 打数", "差 B − A"]
            for k in range(1, 8):
                hits = [
                    [z[3] for z in r["rows"] if z[1] == k and z[3] is not None] if r else []
                    for r in self.pair
                ]
                x, y = map(pct, hits)
                values.append(
                    [
                        str(k) + "鍵",
                        *[fmt(pct(h), " ms") + " / " + str(len(h)) for h in hits],
                        f"{y - x:+.1f} ms"
                        if delta is not None and min(map(len, hits)) >= 3
                        else "—",
                    ]
                )
        table.setUpdatesEnabled(False)
        table.clear()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(len(values))
        for i, line in enumerate(values):
            for j, text in enumerate(line):
                item = QTableWidgetItem(text)
                if idx in (0, 4) and j in (1, 2):
                    item.setForeground(QColor(COLORS[j - 1]))
                if j:
                    item.setTextAlignment(Qt.AlignCenter)
                table.setItem(i, j, item)
        table.setUpdatesEnabled(True)
        table.scrollToTop()

    def jump(self, rowno, colno):
        if rowno >= len(self.targets):
            return
        i, t = self.targets[rowno]
        if not i:
            return
        path = Path(self.choices[1].currentData())
        w = self.m.main
        if not w.movie or w.movie.path.parent != path:
            if (path / "review.mp4").is_file():
                w.open(path / "review.mp4")
            elif (path / "game.mp4").is_file() and (path / "session.json").is_file():
                w.open(path, json.loads((path / "session.json").read_text("utf8")))
            else:
                QMessageBox.information(self, "計測", "録画素材が見つかりません。")
                return
        w.goto(round(t * 1000))
        self.reject()
