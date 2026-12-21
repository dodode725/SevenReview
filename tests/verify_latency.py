"""Packaged two-condition verification. Only synthetic sources, temporary test profile."""

import json
import threading
import time

import numpy as np
from PySide6.QtCore import Qt

from sevenreview.analysis.latency import comparison, export
from sevenreview.core.clock import clock
from sevenreview.core.storage import save
from sevenreview.recording.recorder import Recording
from sevenreview.ui.latency_ui import Debug
from tests.test_recording import fake_config, fake_device, test_source


def game(t, lag):
    a = np.zeros((540, 960, 3), np.uint8)
    a[357:363, 10:442] = (0, 0, 244)
    a[20:335, 12 + int(t / 5) % 390 : 25 + int(t / 5) % 390] = (160, 100, 60)
    for i in range(7):
        x = 128 + i * 48
        y = 360 + (41 if i % 2 else 47)
        c = 90 if i % 2 else 202
        a[y - 25 : y + 25, x - 15 : x + 15] = c
    for n in range(35):
        if 0 <= t - (350 + n * 120 + lag) < 55:
            i = n % 7
            x = 128 + i * 48
            y = 360 + (41 if i % 2 else 47)
            a[y - 24 : y + 24, x - 14 : x + 14] = (90, 120, 240)
    return a


def run_check(w, app):
    m = w.recorder
    cfg = fake_config(w.root)
    cfg.update(
        lane=[0, 0, 0.5, 1],
        keys=[0.095, 0.69, 0.37, 0.14],
        trial="階段練習  /  模擬",
        show_monitor=False,
    )
    save(m.cfgfile, cfg)
    reports = []
    for mode, lag in [("A", 50), ("B", 100)]:
        m.config = dict(cfg, diagnostic=mode)
        src = test_source()
        cap = fake_device()

        def grab():
            if not r.start_ns:
                return game(0, lag)
            return game((clock() - r.start_ns) / 1e6, lag)

        src["game"] = grab
        m.job = r = Recording(m.config, cap, m.message.emit, src)
        m.abort = r.abort_mix
        m.stage = "starting"

        def play():
            r.go.wait(10)
            for i in range(35):
                for down, off in [(1, 0), (0, 60)]:
                    target = r.start_ns + (350 + 120 * i + off) * 1000000
                    time.sleep(max(0, (target - clock()) / 1e9))
                    cap("input", (clock(), "sim", "B" + str(i % 7 + 1), down))
            time.sleep(0.48)
            r.stop()

        r.begin()
        th = threading.Thread(target=play, daemon=True)
        th.start()
        limit = time.monotonic() + 45
        while not r.finished.is_set() and time.monotonic() < limit:
            app.processEvents()
            time.sleep(0.01)
        th.join(2)
        app.processEvents()
        assert r.finished.is_set() and m.stage == "idle"
        if mode == "A":
            assert (
                not list(r.session.glob("*.mp4"))
                and not list(r.session.glob("*.wav"))
                and not r.result
            )
        else:
            assert r.result and r.result.is_file() and (r.session / "camera.mp4").exists()
        reports.append(json.loads((r.session / "latency.json").read_text("utf8")))
    delta, msg = comparison(*reports)
    result = dict(
        simulated=True,
        delta=delta,
        rows=[
            {
                k: r[k]
                for k in (
                    "mode",
                    "p50",
                    "p95",
                    "valid",
                    "total",
                    "visible",
                    "samples",
                    "camera",
                    "cpu",
                    "gpu",
                )
            }
            for r in reports
        ],
    )
    save(w.root / "latency-check.json", result)
    assert delta is not None and 28 < delta < 72, result
    dlg = Debug(m)
    dlg.setAttribute(Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert comparison(*dlg.pair)[0] == delta
    dlg.grab().save(str(w.root / "16-debug.png"))
    dlg.tab.setCurrentIndex(2)
    dlg.view.setCurrentIndex(1)
    app.processEvents()
    assert dlg.table.rowCount() == 35
    dlg.grab().save(str(w.root / "17-debug-detail.png"))
    for i in (0, 3, 4, 2):
        dlg.tab.setCurrentIndex(i)
        app.processEvents()
    dlg.jump(3, 0)
    assert abs(w.t / 1000 - reports[1]["rows"][3][0]) < 10
    export(w.root / "latency_AB.csv", reports)
    result["state"] = "PASS"
    save(w.root / "latency-check.json", result)
    w.resize(1536, 960)
    w.name.setText("模擬データ  /  7鍵の階段")
    w.data["events"] = [
        dict(t=(350 + n * 120 + (35 if n == 3 else 0)) * 1000, key=str(n % 7 + 1), source="期待")
        for n in range(35)
        if n != 6
    ]
    w.data["events"].append(dict(t=900000, key="2", source="期待"))
    w.tabs.setCurrentWidget(w.timing)
    w.refresh()
    assert any(r["state"] == "抜け" for r in w.timing.rows)
    assert any(r["state"] == "余分" for r in w.timing.rows)
    app.processEvents()
    w.grab().save(str(w.root / "review-demo.png"))
    w.close()
    assert w.movie is None
    app.quit()
