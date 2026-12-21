"""Recording and diagnostics share one explicit Windows hotkey."""

from PySide6.QtWidgets import QComboBox

KEYS = ["R"] + [k for k in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" if k != "R"] + ["F9", ""]


def key_of(cfg):
    key = (cfg or {}).get("toggle_key", "R")
    return key if key in KEYS else "R"


def vk(key):
    if key not in KEYS or not key:
        return None
    return 0x78 if key == "F9" else ord(key)


def caption(key):
    return "Ctrl + Shift + " + key if key else "ボタンのみ"


def selector(cfg):
    box = QComboBox()
    for k in KEYS:
        box.addItem(caption(k), k)
    box.setCurrentIndex(KEYS.index(key_of(cfg)))
    box.setMaxVisibleItems(12)
    box.setToolTip(
        "録画と遅延計測の開始・停止に共通で使います。ボタンのみを選ぶとキーを登録しません。"
    )
    return box
