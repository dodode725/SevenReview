from pathlib import Path

from PySide6.QtWidgets import QFileDialog

from sevenreview.analysis.stairs import transform
from sevenreview.input.capture import read_log


class SyncActions:
    """Sync actions for the SevenReview window."""

    def loadLog(self):
        if not self.movie:
            return
        self.pause()
        p = QFileDialog.getOpenFileName(self, "Raw Input ログ", str(self.root), "CSV (*.csv)")[0]
        if p:
            self.usb = read_log(p)
            self.data.update(usb=self.usb, logname=Path(p).name, points=[])
            self.marksList()
            self.refresh()

    def marksList(self):
        self.marks.clear()
        self.logname.setText(self.data.get("logname", "ログなし") + f"   /   {len(self.usb)} 打")
        for i, e in enumerate(self.usb):
            tag = "  ★ 1→3→7" if [v["key"] for v in self.usb[i : i + 3]] == list("137") else ""
            self.marks.addItem(f"#{e['seq']}    {e['t'] / 1e6:.6f} s    {e['key']}{tag}")

    def setPoint(self, i):
        if not self.usb:
            return
        self.pause()
        p = self.data["points"][:i]
        if len(p) != i:
            raise ValueError("開始点を先に指定してください")
        p.append([self.usb[self.marks.currentIndex()]["t"], self.t])
        transform(p)
        self.data["points"] = p
        self.refresh()

    def resetSync(self):
        if self.movie:
            self.data["points"] = []
            self.refresh()

    def unload(self):
        if self.movie:
            self.usb = []
            self.data.update(usb=[], logname="ログなし", points=[])
            self.marksList()
            self.refresh()

    def delays(self):
        if self.movie:
            self.data.update(cam=self.cam.value(), game=self.game.value())
            self.showFrame(self.i)
            self.refresh()
