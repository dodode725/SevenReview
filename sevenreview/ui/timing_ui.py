from collections import Counter
from threading import Event, Thread

from PySide6.QtCore import QEventLoop, QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QProgressDialog,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from sevenreview.analysis.lane_notes import scan
from sevenreview.analysis.stairs import PATTERNS
from sevenreview.analysis.timing import COLORS, make_rows, write_rows
from sevenreview.playback.movie import stamp
from sevenreview.ui.widgets import button, col, combo, label, row, spin


class Signals(QObject):
    progress = Signal(int)
    done = Signal()


class TimingPanel(QWidget):
    scan_progress = Signal(object, int)
    scan_done = Signal(object, object)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.rows = []
        self.visible = []
        self.selected = None
        self.working = False
        self.pending = None
        self.scan_progress.connect(self.auto_progress)
        self.scan_done.connect(self.auto_complete)
        layout = col(self, 8)
        self.detect = button("映像からノーツ読取", self.read, "primary")
        layout.addLayout(
            row(self.detect, button("推定を消す", self.clear), button("差分CSV", self.export))
        )
        self.range = combo(["映像全体", "A–B 区間"])
        self.input = combo(["自動選択", "USB", "手動", "映像推定", "全出所"])
        self.limit = spin(50, 1, 500)
        layout.addLayout(row(self.range, self.input, None, label("±ms"), self.limit))
        self.summary = label("", "section")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.filter = combo(
            ["すべて", "要確認のみ", "抜け", "余分", "順序違い", "同時化", "早い", "遅い"]
            + PATTERNS
        )
        self.key = combo(["全鍵"] + [str(i) + "鍵" for i in range(1, 8)] + ["皿"])
        layout.addLayout(
            row(
                self.filter,
                self.key,
                None,
                button("◀ 前", lambda: self.move(-1)),
                button("次 ▶", lambda: self.move(1)),
            )
        )
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setHeaderLabels(["期待時刻", "鍵", "差 ms", "独自判定", "階段"])
        self.table.setUniformRowHeights(True)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        for i, w in enumerate([89, 36, 56, 68, 84]):
            self.table.setColumnWidth(i, w)
        self.table.itemClicked.connect(self.jump)
        layout.addWidget(self.table, 1)
        self.detail = label("", "section")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        layout.addLayout(
            row(
                button("期待へ", lambda: self.goto("expected")),
                button("実入力へ", lambda: self.goto("actual")),
                button("前後をループ", self.loop),
            )
        )
        self.judge = combo(
            ["未記録", "PGREAT", "GREAT", "GOOD", "BAD", "POOR", "FAST", "SLOW", "不明"]
        )
        layout.addLayout(
            row(label("ゲーム表示（手動）"), self.judge, None, button("記録", self.set_judge))
        )
        self.warning = label("差は実入力 − 期待。負は早め、正は遅め。", "note")
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)
        for w in (self.range, self.input):
            w.currentIndexChanged.connect(self.update_rows)
        self.filter.currentIndexChanged.connect(self.populate)
        self.key.currentIndexChanged.connect(self.populate)
        self.limit.valueChanged.connect(main.tol.setValue)
        main.tol.valueChanged.connect(self.limit.setValue)
        main.tol.valueChanged.connect(self.update_rows)
        main.chord.valueChanged.connect(self.update_rows)

    def scan_target(self):
        w = self.main
        path = w.movie.path
        crop = w.data["crops"][0]
        if hasattr(w.movie, "game"):
            # Map the visible lane on the review canvas back to game.mp4 pixels.
            x, y, width, height = w.movie.boxes[0]
            a0, b0, c0, d0 = crop
            src = w.movie.lane
            left = max(a0, x)
            t = max(b0, y)
            r = min(a0 + c0, x + width)
            u = min(b0 + d0, y + height)
            if r <= left or u <= t:
                raise ValueError("左のレーンを含めてください。")
            crop = [
                src.x() + round((left - x) * src.width() / width),
                src.y() + round((t - y) * src.height() / height),
                round((r - left) * src.width() / width),
                round((u - t) * src.height() / height),
            ]
        return path, crop

    def compare(self):
        w = self.main
        w.tabs.setCurrentWidget(self)
        if not w.movie:
            return
        expected = [e for e in w.filtered if e["source"] == "期待"]
        if expected:
            w.showNotes.setChecked(True)
            if not w.playing and not any(abs(e["t"] - w.t) < 500000 for e in expected):
                w.goto(next((e["t"] for e in expected if e["t"] > w.t), expected[0]["t"]))
        elif self.pending is None:
            self.read()

    def cancel_auto(self):
        if self.pending is None:
            return
        self.pending.set()
        self.pending = None
        self.main.notesBtn.setText("ノーツ比較")
        self.detect.setEnabled(True)
        self.detect.setText("映像からノーツ読取")

    def begin_auto(self):
        w = self.main
        if (
            self.pending is not None
            or w.recorder.stage != "idle"
            or "auto_notes" in w.data
            or any(e["source"] == "期待" for e in w.data["events"])
        ):
            return
        try:
            path, crop = self.scan_target()
        except ValueError as ex:
            self.summary.setText(str(ex))
            return
        end = w.movie.end
        token = self.pending = Event()
        self.detect.setEnabled(False)
        self.auto_progress(token, 0)

        def worker():
            from sevenreview.recording.playlow import background

            background()

            def progress(n):
                if not token.is_set():
                    self.scan_progress.emit(token, n)

            try:
                result = scan(path, crop, 0, end, progress=progress, cancel=token.is_set)
            except Exception as ex:
                result = ex
            if not token.is_set():
                self.scan_done.emit(token, result)

        Thread(target=worker, daemon=True).start()

    def auto_progress(self, token, n):
        if token is not self.pending:
            return
        self.main.notesBtn.setText(f"期待読取 {n}%")
        self.detect.setText(f"ノーツ読取中 {n}%")
        self.summary.setText("録画から期待ノーツを推定中。再生しながら待てます。")

    def auto_complete(self, token, result):
        if token is not self.pending:
            return
        self.cancel_auto()
        w = self.main
        if w.recorder.stage != "idle" or any(e["source"] == "期待" for e in w.data["events"]):
            return
        if isinstance(result, Exception) or not result or not result[0]:
            w.notesBtn.setText("期待を再読取")
            self.summary.setText(
                "判定ラインとレーン全体を「切り抜き」で確認して再読取してください。"
                if not isinstance(result, Exception)
                else "読取エラー  " + str(result)
            )
            return
        w.data["auto_notes"] = result[0]
        w.store_estimates()
        w.refresh()

    def reset(self):
        self.cancel_auto()
        self.main.notesBtn.setText("ノーツ比較")
        self.selected = None
        for w in (self.input, self.range, self.key, self.filter):
            w.blockSignals(True)
            w.setCurrentIndex(0)
            w.blockSignals(False)

    def events(self):
        w = self.main
        exp = [e for e in w.filtered if e["source"] == "期待"]
        act = [e for e in w.filtered if e["source"] != "期待"]
        source = self.input.currentText()
        if source == "自動選択":
            source = next(
                (s for s in ["USB", "手動", "映像推定"] if any(a["source"] == s for a in act)),
                "なし",
            )
        if source != "全出所":
            act = [e for e in act if e["source"] == source]
        return exp, act, source

    def update_rows(self, *_):
        w = self.main
        if not w.movie:
            return
        E, A, src = self.events()
        if E and self.pending is not None:
            self.cancel_auto()
        if self.pending is None:
            w.notesBtn.setText(f"期待 {len(E)}打・比較" if E else "ノーツ比較")
        self.rows = make_rows(
            E, A, w.tol.value() * 1000, w.chord.value() * 1000, w.data.get("game_marks")
        )
        w.line.results = self.rows
        w.line.compare_events = E + A
        w.line.update()
        self.active = [
            r
            for r in self.rows
            if not self.range.currentIndex() or w.data["a"] <= r["t"] < w.data["b"]
        ]
        counts = Counter(r["state"] for r in self.active)
        total = len(self.active) - counts["余分"]
        origin = "映像推定" if any(e.get("auto") for e in E) else "期待譜面"
        if not E:
            self.summary.setText(
                "「映像からノーツ読取」で1Pの7鍵を推定します。手入力・期待CSVにも対応。"
            )
        elif not A or counts["未照合"]:
            self.summary.setText(f"{origin} {total} 打   ｜   実入力なし・未照合")
        else:
            self.summary.setText(
                f"{origin} {total} 打  ×  {src}    許容内・順序一致 {counts['正常']}/{total} 打\n抜け {counts['抜け']}   余分 {counts['余分']}   順序 {counts['順序違い']}   同時化 {counts['同時化']}   早 {counts['早い']}   遅 {counts['遅い']}"
            )
        note = "実 − 期待。− は早め、＋ は遅め。ゲーム公式判定とは別です。"
        if origin == "映像推定":
            note = f"推定値・1コマ約{1000 / w.movie.rate:.1f} ms。− 早め / ＋ 遅め。公式判定ではありません。"
        if src == "USB" and not w.data["points"]:
            note = "USB 未同期。対応点を設定してください。"
        if src == "全出所":
            note = "複数の入力元を合算中です。二重計上に注意。"
        self.warning.setText(note)
        self.populate()

    def populate(self, *_):
        if not hasattr(self, "active"):
            return
        ft = self.filter.currentText()
        key = self.key.currentText()
        self.visible = []
        self.table.setUpdatesEnabled(False)
        self.table.clear()
        for r in self.active:
            if key != "全鍵" and not r["key"].startswith(key[0]):
                continue
            if ft == "要確認のみ" and r["state"] in ("正常", "未照合"):
                continue
            if ft in COLORS and ft != r["state"]:
                continue
            if ft in PATTERNS and not any(p[0] == ft for p in r["pattern"]):
                continue
            e, a = r["expected"], r["actual"]
            dt = r["delta"]
            pat = next((p for p in r["pattern"] if p[0] == ft), None) or (r["pattern"] or [None])[0]
            pattern = (pat[0] + "·" + str(pat[1]) + ("後" if not e else "")) if pat else ""
            item = QTreeWidgetItem(
                [
                    stamp(e["t"]) if e else "—",
                    r["key"],
                    f"{dt:+.1f}" if dt is not None else "—",
                    r["state"],
                    pattern,
                ]
            )
            item.setForeground(3, QColor(COLORS[r["state"]]))
            if dt is not None:
                item.setForeground(2, QColor(COLORS[r["state"]]))
            for i in (1, 2, 3):
                item.setTextAlignment(i, Qt.AlignCenter)
            item.setToolTip(0, "実入力  " + (stamp(a["t"]) if a else "なし"))
            self.table.addTopLevelItem(item)
            self.visible.append(r)
        self.table.setUpdatesEnabled(True)
        keep = next((i for i, r in enumerate(self.visible) if r["uid"] == self.selected), None)
        if keep is None and self.visible:
            keep = min(
                range(len(self.visible)), key=lambda i: abs(self.visible[i]["t"] - self.main.t)
            )
        self.select(keep, False)
        self.main.overview.set_rows(self.visible, self.main.movie.end)
        self.main.overview.setVisible(self.main.line.overlay and bool(self.main.overview.rows))

    def select(self, i, seek=True):
        if i is None or not 0 <= i < len(self.visible):
            self.selected = None
            self.detail.setText("該当する打鍵はありません。")
            self.main.line.focus_id = None
            self.main.line.update()
            return
        r = self.visible[i]
        self.selected = r["uid"]
        self.main.line.focus_id = r["uid"]
        self.main.line.update()
        item = self.table.topLevelItem(i)
        self.table.setCurrentItem(item)
        self.table.scrollToItem(item, QAbstractItemView.PositionAtCenter)
        self.judge.setCurrentText(r["judge"] or "未記録")
        e, a = r["expected"], r["actual"]
        pat = (
            next((p for p in r["pattern"] if p[0] == self.filter.currentText()), None)
            or (r["pattern"] or [None])[0]
        )
        title = (
            (f"{pat[0]} の {pat[1]}打目" + ("の後" if not e else "") + "  ・  " if pat else "")
            + r["key"]
            + ("鍵" if r["key"].isdigit() else "")
        )
        self.detail.setText(
            f"{title}   {r['state']}  "
            + (f"{r['delta']:+.1f} ms" if r["delta"] is not None else "")
            + f"\n期待 {stamp(e['t']) if e else '—'}   実 {stamp(a['t']) if a else '—'}"
        )
        if seek:
            self.main.goto(r["t"])

    def from_timeline(self, uid):
        self.main.tabs.setCurrentWidget(self)
        if not any(r["uid"] == uid for r in self.visible):
            for w in (self.key, self.filter, self.range):
                w.setCurrentIndex(0)
        self.select(next((i for i, r in enumerate(self.visible) if r["uid"] == uid), None))

    def jump(self, item, *_):
        self.select(self.table.indexOfTopLevelItem(item))

    def move(self, inc):
        if self.visible:
            self.select(
                (self.table.indexOfTopLevelItem(self.table.currentItem()) + inc) % len(self.visible)
            )

    def current(self):
        return next((r for r in self.visible if r["uid"] == self.selected), None)

    def goto(self, kind):
        r = self.current()
        if r and r[kind]:
            self.main.goto(r[kind]["t"])

    def loop(self):
        r = self.current()
        if not r:
            return
        w = self.main
        start, end = r["pattern"][0][2:] if r["pattern"] else (r["t"], r["t"])
        a = max(0, start - 650000)
        b = min(w.movie.end, end + 650000)
        w.data.update(a=a, b=b)
        w.loop.setChecked(True)
        w.goto(a)
        w.refresh()
        w.toggle()

    def set_judge(self):
        if self.selected:
            d = self.main.data.setdefault("game_marks", {})
            if self.judge.currentIndex():
                d[self.selected] = self.judge.currentText()
            else:
                d.pop(self.selected, None)
            self.main.save()
            self.update_rows()

    def export(self):
        if not self.visible:
            raise ValueError("書き出す比較行がありません")
        p = QFileDialog.getSaveFileName(
            self, "表示中の比較を書き出す", "timing.csv", "CSV (*.csv)"
        )[0]
        if p:
            write_rows(
                p, self.visible, self.limit.value(), self.main.chord.value(), self.main.game.value()
            )

    def clear(self):
        w = self.main
        if w.movie and (self.pending is not None or w.data.get("auto_notes")):
            self.cancel_auto()
            w.data["auto_notes"] = []
            w.store_estimates()
            w.refresh()

    def read(self):
        w = self.main
        if not w.movie or self.working:
            return
        if w.recorder.stage != "idle":
            raise ValueError("録画・合成の終了後に読み取れます。")
        if any(e["source"] == "期待" for e in w.data["events"]):
            raise ValueError(
                "手入力・CSVの期待譜面を優先中です。重複を防ぐため自動読取を保留しました。"
            )
        a, b = (w.data["a"], w.data["b"]) if self.range.currentIndex() else (0, w.movie.end)
        path, crop = self.scan_target()
        self.cancel_auto()
        w.pause()
        self.working = True
        progress = QProgressDialog("レーンの白・青ノーツを追跡中…", "中止", 0, 100, w)
        progress.setWindowTitle("ノーツ読取")
        progress.setWindowModality(Qt.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        stop = Event()
        progress.canceled.connect(stop.set)
        sig = Signals()
        out = []
        loop = QEventLoop()
        sig.progress.connect(progress.setValue)
        sig.done.connect(loop.quit)

        def worker():
            try:
                out.append(scan(path, crop, a, b, progress=sig.progress.emit, cancel=stop.is_set))
            except Exception as ex:
                out.append(ex)
            finally:
                sig.done.emit()

        th = Thread(target=worker, daemon=True)
        th.start()
        loop.exec()
        th.join()
        progress.close()
        self.working = False
        if not out or out[0] is None or path != w.movie.path:
            return
        if isinstance(out[0], Exception):
            raise out[0]
        notes, bar = out[0]
        if not notes:
            raise ValueError(
                "ノーツを読めませんでした。「切り抜き」で皿から7鍵までの赤い判定ライン全体と、その上のレーンを含めてください。"
            )
        w.data["auto_notes"] = sorted(
            [e for e in w.data.get("auto_notes", []) if not a <= e["t"] < b] + notes,
            key=lambda e: e["t"],
        )
        w.store_estimates()
        w.overlay.setChecked(True)
        w.showNotes.setChecked(True)
        w.refresh()
        w.goto(notes[0]["t"])
        self.populate()
