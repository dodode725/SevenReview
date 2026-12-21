import json

from PySide6.QtWidgets import QCheckBox, QDialog, QFileDialog, QGridLayout

from sevenreview.input.capture import KEYS
from sevenreview.ui.widgets import button, col, combo, label, row


class Controller(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.owner = main
        self.cap = main.cap
        self.setWindowTitle("専コン  ｜  7鍵の割り当てと記録")
        self.setMinimumWidth(540)
        layout = col(self, 18)
        self.dev = combo([])
        self.dev.activated.connect(self.change)
        self.rot = QCheckBox("回転軸の差分で皿を検出（停止 55 ms で解放推定）")
        self.rot.clicked.connect(self.mode)
        layout.addLayout(row(label("Raw Input", "section"), self.dev))
        layout.addWidget(self.rot)
        self.live = label("入力待ち", "clock")
        layout.addWidget(self.live)
        layout.addWidget(
            label("順に操作するか、変更する鍵を選んでください。B は HID ボタン番号です。")
        )
        self.btns = {}
        g = QGridLayout()
        for i, k in enumerate(KEYS):
            b = button("", lambda k=k: self.arm(k))
            self.btns[k] = b
            b.setCheckable(True)
            g.addWidget(b, i // 3, i % 3)
        layout.addLayout(g)
        self.startMap = button("1鍵から順に登録", lambda: self.arm("1"))
        self.saveMap = button("割り当てを保存", self.saveMapFile)
        self.cancel = button("登録を中断", lambda: self.arm(None))
        layout.addLayout(row(self.startMap, self.cancel, self.saveMap))
        self.info = label("", "note")
        layout.addWidget(self.info)
        self.rec = button("●  CSV 記録開始", self.toggle, "primary")
        layout.addLayout(row(self.rec, button("閉じる", self.close)))
        self.state = label("")
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        layout.addWidget(
            label(
                f"保存単位 1 ns  ｜  時計の最小正差 {self.cap.minimum} ns（起動時の連続読取）\nUSB のポーリング周期・入力遅延は未測定です。"
            )
        )
        self.target = None
        self.lastpath = ""
        self.refresh()

    @property
    def path(self):
        return self.owner.root / ("map7_" + self.cap.uid + ".json")

    def refresh(self):
        c = self.cap
        self.dev.clear()
        for uid, n in c.devices.items():
            self.dev.addItem(n + "   ·   " + uid[-6:], uid)
        if c.uid and c.uid not in c.devices:
            self.dev.addItem("切断  ·  " + c.uid[-6:], c.uid)
        if not self.dev.count():
            self.dev.addItem("機器なし", "")
        self.dev.setCurrentIndex(max(0, self.dev.findData(c.uid)))
        if self.dev.currentData() != c.uid:
            self.change()
        self.paintState()

    def change(self):
        c = self.cap
        if c.file:
            return
        c.select(self.dev.currentData() or "", {}, False)
        if c.uid and self.path.exists():
            f = json.loads(self.path.read_text("utf-8"))
            if f.get("schema") == "seven-1p-v1" and f.get("uid") == c.uid:
                c.select(c.uid, f["map"], f.get("rotary", False))
        self.rot.setChecked(c.rotary)
        self.arm(None)

    def mode(self):
        c = self.cap
        c.select(
            c.uid,
            {p: k for p, k in c.mapping.items() if not p.startswith("A")},
            self.rot.isChecked(),
        )
        self.arm(None)

    def arm(self, k):
        self.target = k
        self.paintState()

    def paintState(self):
        c = self.cap
        for k, b in self.btns.items():
            p = next((p for p, v in c.mapping.items() if v == k), "—")
            b.setText(f"{k}   /   {p}")
            b.setChecked(self.target == k)
        for b in [
            self.rot,
            self.dev,
            self.startMap,
            self.cancel,
            self.saveMap,
            *self.btns.values(),
        ]:
            b.setEnabled(not c.file and (bool(c.uid) or b == self.dev))
        self.info.setText(
            f"次に「{self.target}」を操作"
            if self.target
            else f"割り当て済み  {len(c.mapping)} / 9   ・   7鍵専用"
        )
        self.rec.setText("■  記録停止" if c.file else "●  CSV 記録開始")
        self.rec.setEnabled(bool(c.file or c.uid in c.devices))
        self.state.setText(self.lastpath)
        self.owner.device.setText(
            ("● 記録中  " if c.file else "専コン  ") + ("接続" if c.uid in c.devices else "未接続")
        )

    def edge(self, p, down, key):
        self.live.setText(f"{p}  " + ("押下" if down else "解放") + "   " + key)
        if not down or not self.target or not self.isVisible():
            return
        if p.startswith("A") and self.target not in KEYS[-2:]:
            return
        if p in self.cap.mapping and self.cap.mapping[p] != self.target:
            self.info.setText(p + " は " + self.cap.mapping[p] + " に登録済み")
            return
        with self.cap.lock:
            self.cap.mapping = {a: k for a, k in self.cap.mapping.items() if k != self.target}
            self.cap.mapping[p] = self.target
        i = KEYS.index(self.target) + 1
        self.arm(KEYS[i] if i < len(KEYS) else None)
        if not self.target:
            self.saveMapFile()

    def saveMapFile(self):
        c = self.cap
        self.path.write_text(
            json.dumps(
                dict(schema="seven-1p-v1", uid=c.uid, map=c.mapping, rotary=c.rotary),
                ensure_ascii=False,
            ),
            "utf-8",
        )
        self.arm(None)
        self.info.setText("この機器の7鍵設定を保存しました")

    def toggle(self):
        c = self.cap
        if c.file:
            c.stop()
            self.lastpath = "保存済み  " + str(c.path)
        else:
            folder = QFileDialog.getExistingDirectory(
                self, "CSV の保存フォルダー", str(self.owner.root)
            )
            if not folder:
                return
            self.arm(None)
            self.lastpath = str(c.start(folder))
        self.paintState()

    def hideEvent(self, e):
        self.arm(None)
        super().hideEvent(e)
