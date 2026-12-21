import csv

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QDialog, QFileDialog, QFormLayout, QTreeWidgetItem

from sevenreview.analysis.stairs import (
    CHOICE,
    import_expected,
    project,
    report,
    transform,
)
from sevenreview.analysis.timing import relevant
from sevenreview.playback.movie import stamp
from sevenreview.ui.widgets import COLORS, combo, okcancel


class AnnotationActions:
    """Annotations actions for the SevenReview window."""

    def fingers(self):
        if not self.movie:
            return
        d = QDialog(self)
        d.setWindowTitle("練習用の担当指")
        layout = QFormLayout(d)
        cs = []
        for i, k in enumerate(self.data["fingers"]):
            c = combo(CHOICE)
            c.setCurrentText(k)
            cs.append(c)
            layout.addRow(str(i + 1) + " 鍵", c)
        layout.addRow(okcancel(d))
        if d.exec():
            self.data["fingers"] = [c.currentText() for c in cs]
            self.refresh()

    def add(self, k):
        if not self.movie:
            return
        self.pause()
        src = self.mode.currentText()
        self.data["events"].append(
            dict(
                t=self.t,
                key=k,
                source=src,
                finger=self.finger.currentText() if src != "期待" else "—",
            )
        )
        self.refresh()
        for j, e in enumerate(self.filtered):
            if e is self.data["events"][-1]:
                self.table.setCurrentItem(self.table.topLevelItem(j))
                break
        self.finger.setCurrentIndex(0)

    def selected(self):
        item = self.table.currentItem()
        if item is None:
            raise ValueError("記録の行を選択してください")
        return self.filtered[self.table.indexOfTopLevelItem(item)]

    def gotoRow(self, *args):
        e = self.selected()
        self.goto(e["t"])
        self.finger.setCurrentText(e.get("finger", "不明") if e["source"] != "期待" else "不明")

    def applyFinger(self):
        e = self.selected()
        if e["source"] == "期待":
            return
        if e["source"] == "USB":
            e = next(v for v in self.usb if v["seq"] == e["seq"])
        e["finger"] = self.finger.currentText()
        self.refresh()

    def delete(self):
        e = self.selected()
        if e["source"] == "USB":
            raise ValueError("USB は元ログを保護しています。同期タブからログを外せます。")
        self.data["auto_notes" if e.get("auto") else "events"].remove(e)
        if e.get("auto"):
            self.store_estimates()
        self.refresh()

    def expected(self):
        if not self.movie:
            return
        self.pause()
        p = QFileDialog.getOpenFileName(self, "期待譜面を追加  time_ms,key", "", "CSV (*.csv)")[0]
        if not p:
            return
        es = import_expected(p)
        if es[-1]["t"] >= self.movie.end:
            raise ValueError("映像範囲外の時刻があります")
        self.data["events"] += es
        self.refresh()

    def export(self):
        if not self.movie:
            return
        p = QFileDialog.getSaveFileName(
            self, "映像基準の記録を書き出す", "review.csv", "CSV (*.csv)"
        )[0]
        if p:
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["time_ms", "key", "source", "finger", "end_ms"])
                for e in self.filtered:
                    w.writerow(
                        [
                            e["t"] / 1000,
                            e["key"],
                            e["source"],
                            e.get("finger", ""),
                            e["end"] / 1000 if "end" in e else "",
                        ]
                    )

    def refresh(self):
        if not self.movie:
            return
        d = self.data
        self.hint.setText(
            "仮の担当   " + "   ".join(f"{i + 1} {k}" for i, k in enumerate(d["fingers"]))
        )
        self.aa.setText("A  " + stamp(d["a"]))
        self.bb.setText("B  " + stamp(d["b"]))
        self.line.a = d["a"]
        self.line.b = d["b"]
        auto = [] if any(e["source"] == "期待" for e in d["events"]) else d.get("auto_notes", [])
        self.filtered = sorted(
            d["events"] + auto + project(self.usb, d["points"], d["game"]), key=lambda e: e["t"]
        )
        self.line.events = self.filtered
        self.line.update()
        self.table.setUpdatesEnabled(False)
        self.table.clear()
        for e in self.filtered:
            item = QTreeWidgetItem(
                [
                    stamp(e["t"]),
                    e["key"],
                    "期待(推定)" if e.get("auto") else e["source"],
                    e.get("finger", "—"),
                ]
            )
            item.setForeground(2, QColor(COLORS[e["source"]]))
            self.table.addTopLevelItem(item)
        self.table.setUpdatesEnabled(True)
        self.note.setText(
            ("USB 同期済み" if d["points"] else "USB 未同期")
            + "  ・  BAD 表示だけで原因や早遅は断定できません"
        )
        tr = transform(d["points"])
        if tr:
            self.syncstate.setText(
                "  /  ".join(f"{x / 1e6:.3f} → {y / 1e6:.3f} 秒" for x, y in d["points"])
                + f"\n倍率 {tr[0]:.7f}   オフセット {tr[1] / 1000:+.2f} ms"
            )
        else:
            self.syncstate.setText("未同期  ・  対応点を指定してください")
        self.save()
        self.analyze()
        self.timing.update_rows()

    def analyze(self, *args):
        if not self.movie or self.tabs.currentIndex() != 1:
            return
        d = self.data
        a, b = (d["a"], d["b"]) if not self.scope.currentIndex() else (0, self.movie.end)
        es = [e for e in self.filtered if a <= e["t"] < b]
        E = [e for e in es if e["source"] == "期待"]
        A = [
            e
            for e in es
            if e["source"] != "期待"
            and (not self.src.currentIndex() or e["source"] == self.src.currentText())
        ]
        A = relevant(E, A)
        txt = report(E, A, self.tol.value() * 1000, self.chord.value() * 1000)
        if not A and self.usb and not d["points"]:
            txt = "USB 未同期のためログとの比較は保留中です。"
        elif self.src.currentText() == "USB" and not d["points"]:
            txt = "USB 未同期のためログとの比較は保留中です。"
        elif not A and E:
            txt = "この区間には期待譜面だけがあります。\n実入力を追加するか出所を確認してください。"
        elif len({e["source"] for e in A}) > 1:
            txt = "複数の出所を合算中。重複にご注意ください。\n" + txt
        self.report.setPlainText(stamp(a) + " – " + stamp(b) + "\n" + txt)
