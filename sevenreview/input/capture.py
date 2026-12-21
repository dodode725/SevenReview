import csv
import threading
import time
import uuid
from pathlib import Path
from queue import Empty, SimpleQueue

KEYS = list("1234567") + ["皿左", "皿右"]
FIELDS = ["session_id", "elapsed_ns", "physical", "key", "action", "seq", "device_id"]


def resolution() -> int:
    a = [time.perf_counter_ns() for _ in range(20000)]
    return min((y - x for x, y in zip(a, a[1:]) if y > x), default=0)


class Capture:
    def __init__(self):
        self.lock = threading.RLock()
        self.q = SimpleQueue()
        self.devices = {}
        self.uid = ""
        self.mapping = {}
        self.active = set()
        self.prev = {}
        self.motion = {}
        self.rotary = False
        self.file = None
        self.seq = 0
        self.minimum = resolution()

    def select(self, uid, mapping, rotary):
        with self.lock:
            if self.file:
                raise ValueError("記録を停止してください")
            self.uid, self.mapping, self.rotary = uid, mapping.copy(), rotary
            self.active.clear()
            self.motion.clear()
            self.prev.clear()

    def _write_log(self):
        try:
            pending = False
            deadline = time.monotonic() + 0.2
            while True:
                try:
                    row = self.rows.get(timeout=max(0, deadline - time.monotonic()))
                except Empty:
                    row = ()
                if row is None:
                    break
                if row:
                    self.writer.writerow(row)
                    pending = True
                if time.monotonic() >= deadline:
                    if pending:
                        self.file.flush()
                        pending = False
                    deadline = time.monotonic() + 0.2
            self.file.flush()
        except Exception as e:
            self.write_error = e

    def start(self, folder: str | Path, *, async_write: bool = False) -> Path:
        with self.lock:
            if self.uid not in self.devices:
                raise ValueError("接続を確認してください")
            self.sid = uuid.uuid4().hex
            self.path = Path(folder) / (time.strftime("%Y%m%d_%H%M%S_") + self.sid[:6] + ".csv")
            self.file = self.path.open("x", encoding="utf-8-sig", newline="")
            self.writer = csv.writer(self.file)
            self.writer.writerow(FIELDS)
            self.write_error = None
            self.rows = None
            if async_write:
                self.rows = SimpleQueue()
                self.sink = threading.Thread(target=self._write_log, daemon=True)
                self.sink.start()
            self.seq = 0
            self.start_ns = time.perf_counter_ns()
            self.log(self.start_ns, "", "", "START")
            for p in sorted(self.active):
                self.log(self.start_ns, p, self.mapping.get(p, ""), "HELD")
            return self.path

    def stop(self) -> None:
        with self.lock:
            if self.file:
                self.log(time.perf_counter_ns(), "", "", "STOP")
                if self.rows is not None:
                    self.rows.put(None)
                    self.sink.join()
                try:
                    self.file.close()
                finally:
                    self.file = None
                if self.write_error:
                    raise self.write_error

    def log(self, t, p, k, action):
        if self.file:
            self.seq += 1
            dt = max(0, t - self.start_ns)
            if self.seq > 1:
                dt = max(dt, self.last)
            self.last = dt
            row = [self.sid, dt, p, k, action, self.seq, self.uid]
            if self.rows is not None:
                self.rows.put(row)
            else:
                self.writer.writerow(row)
                self.file.flush()

    def edge(self, t, p, down, release="UP"):
        if down == (p in self.active):
            return
        if down:
            self.active.add(p)
        else:
            self.active.discard(p)
        key = self.mapping.get(p, "")
        self.log(t, p, key, "DOWN" if down else release)
        self.q.put(("edge", (p, down, key)))

    def timeout(self, now):
        for p, t in list(self.motion.items()):
            if now - t >= 55000000:
                self.edge(now, p, False, "AXIS_UP")
                del self.motion[p]

    def __call__(self, kind, data):
        with self.lock:
            if kind == "devices":
                devs = {d.uid: d.name for d in data.values()}
                if self.uid in self.devices and self.uid not in devs:
                    self.log(time.perf_counter_ns(), "", "", "DISCONNECT")
                    self.prev.clear()
                    self.active.clear()
                    self.motion.clear()
                if self.uid and self.uid not in self.devices and self.uid in devs:
                    self.log(time.perf_counter_ns(), "", "", "RECONNECT")
                self.devices = devs
                self.q.put(("devices", devs))
            elif kind == "input":
                t, uid, p, v = data
                if uid != self.uid:
                    return
                if p.startswith("B"):
                    self.edge(t, p, bool(v))
                else:
                    old = self.prev.get(p, v)
                    self.prev[p] = v
                    if self.rotary:
                        delta = (v - old + 1) % 2 - 1
                        if abs(delta) < 0.00002:
                            return
                        for sign, d in [("+", 1), ("-", -1)]:
                            name = p + sign
                            if delta * d > 0:
                                self.motion[name] = t
                            else:
                                self.motion.pop(name, None)
                            self.edge(t, name, delta * d > 0, "AXIS_UP")
                    else:
                        for sign, d in [("+", 1), ("-", -1)]:
                            name = p + sign
                            self.edge(t, name, v * d > (0.25 if name in self.active else 0.55))
            elif kind == "timer":
                self.timeout(data)
            else:
                self.q.put((kind, data))


def read_log(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    result = []
    held = {}
    last = -1
    seq = 0
    session = None
    for r in rows:
        t = int(r["elapsed_ns"])
        if t < 0 or t < last or int(r["seq"]) <= seq or (session and session != r["session_id"]):
            raise ValueError("ログのセッション・時刻・順序を確認してください")
        session = r["session_id"]
        last, seq = t, int(r["seq"])
        k, p, a = r["key"], r["physical"], r["action"]
        if a in ("DISCONNECT", "STOP"):
            held.clear()
        if a == "DOWN" and k in KEYS and p not in held:
            e = dict(t=round(t / 1000), key=k, source="USB", finger="不明", seq=seq)
            result.append(e)
            held[p] = e
        elif a in ("UP", "AXIS_UP") and p in held:
            held.pop(p)["end"] = round(t / 1000)
    if not result:
        raise ValueError("割り当て済みの DOWN がありません")
    return result
