import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from sevenreview.ui.widgets import STYLE
from sevenreview.ui.window import Main


def run() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    win = Main()

    def err(typ, val, tb):
        win.pause()
        with (win.root / "error.log").open("a", encoding="utf8") as f:
            traceback.print_exception(typ, val, tb, file=f)
        QMessageBox.warning(win, "SevenReview", str(val))

    sys.excepthook = err
    win.showMaximized()
    win.recStatus.setText("録画 または 動画を開く")
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        if path.is_file():
            QTimer.singleShot(30, lambda: win.open(path))
    return app.exec()
