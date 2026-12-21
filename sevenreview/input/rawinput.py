"""Read-only Windows HID joystick/gamepad Raw Input on a dedicated message thread."""

import ctypes as C
import hashlib
import struct
import time
import traceback
from ctypes import wintypes as W
from threading import Thread

U, H, P, INT, S = W.UINT, W.HANDLE, C.c_void_p, C.c_int, C.c_ushort
user, kernel, hid = C.WinDLL("user32", use_last_error=True), C.WinDLL("kernel32"), C.WinDLL("hid")


def api(lib, name, result, *args):
    f = getattr(lib, name)
    f.argtypes = args
    f.restype = result
    return f


create = api(user, "CreateWindowExW", H, U, W.LPCWSTR, W.LPCWSTR, U, INT, INT, INT, INT, H, H, H, P)
getlist = api(user, "GetRawInputDeviceList", U, P, P, U)
info = api(user, "GetRawInputDeviceInfoW", U, H, U, P, P)
getraw = api(user, "GetRawInputData", U, H, U, P, P, U)
register = api(user, "RegisterRawInputDevices", INT, P, U, U)
openfile = api(kernel, "CreateFileW", H, W.LPCWSTR, U, U, P, U, U, H)
close = api(kernel, "CloseHandle", INT, H)
product = api(hid, "HidD_GetProductString", C.c_ubyte, H, P, U)
caps = api(hid, "HidP_GetCaps", INT, P, P)
vcaps = api(hid, "HidP_GetValueCaps", INT, INT, P, P, P)
usages = api(hid, "HidP_GetUsages", INT, INT, S, S, P, P, P, P, U)
value = api(hid, "HidP_GetUsageValue", INT, INT, S, S, S, P, P, P, U)
post = api(user, "PostMessageW", INT, H, U, W.WPARAM, W.LPARAM)


class ListDev(C.Structure):
    _fields_ = [("dev", H), ("kind", U)]


class Reg(C.Structure):
    _fields_ = [("page", S), ("usage", S), ("flags", U), ("target", H)]


class Header(C.Structure):
    _fields_ = [("kind", U), ("size", U), ("dev", H), ("param", W.WPARAM)]


def field(dev, kind):
    size = U()
    info(dev, kind, None, C.byref(size))
    if not size.value:
        raise OSError("機器情報を取得できません")
    buf = (C.create_unicode_buffer if kind == 0x20000007 else C.create_string_buffer)(
        size.value + 1
    )
    if info(dev, kind, buf, C.byref(size)) == 0xFFFFFFFF:
        raise C.WinError(C.get_last_error())
    return buf


class Device:
    def __init__(self, dev):
        self.pp = field(dev, 0x20000005)
        meta = (S * 32)()
        if caps(self.pp, meta) < 0 or meta[1] != 1 or meta[0] not in (4, 5, 8):
            raise LookupError
        path = field(dev, 0x20000007).value
        self.uid = hashlib.sha256(path.upper().encode()).hexdigest()[:16]
        f = openfile(path, 0, 3, None, 3, 0, None)
        self.name = path.split("#")[1]
        if f not in (None, -1, H(-1).value):
            buf = C.create_unicode_buffer(256)
            if product(f, buf, C.sizeof(buf)) and buf.value:
                self.name = buf.value
            close(f)
        self.axes = []
        count = S(meta[24])
        v = C.create_string_buffer(72 * count.value)
        if count.value and vcaps(0, v, C.byref(count), self.pp) >= 0:
            for i in range(count.value):
                b = v.raw[i * 72 : i * 72 + 72]
                page, rid = struct.unpack_from("<HB", b)
                link = struct.unpack_from("<H", b, 6)[0]
                bits = struct.unpack_from("<H", b, 18)[0]
                low, high = struct.unpack_from("<ii", b, 40)
                first, last = struct.unpack_from("<HH", b, 56)
                if page != 1 or high <= low:
                    continue
                for u in range(first, (last if b[12] else first) + 1):
                    if 48 <= u <= 56:
                        self.axes.append((rid, link, u, bits, low, high))
        self.buttons = {}
        self.values = {}

    def read(self, report):
        states = (S * 512)()
        n = U(512)
        size = len(report)
        if usages(0, 9, 0, states, C.byref(n), self.pp, report, size) >= 0:
            rid = report[0]
            new = set(states[: n.value])
            old = self.buttons.get(rid, set())
            self.buttons[rid] = new
            for k in sorted(old ^ new):
                yield f"B{k}", int(k in new)
        for rid, link, u, bits, lo, hi in self.axes:
            if rid and report[0] != rid:
                continue
            x = U()
            if value(0, 1, link, u, C.byref(x), self.pp, report, size) < 0:
                continue
            v = x.value
            if lo < 0 and v >= 1 << (bits - 1):
                v -= 1 << bits
            name = "A" + str(u - 47)
            val = (v - lo) * 2 / (hi - lo) - 1
            if self.values.get(name) != val:
                self.values[name] = val
                yield name, val


def devices():
    n = U()
    getlist(None, C.byref(n), C.sizeof(ListDev))
    arr = (ListDev * n.value)()
    if getlist(arr, C.byref(n), C.sizeof(ListDev)) == 0xFFFFFFFF:
        return {}
    found = {}
    for d in arr:
        if d.kind == 2:
            try:
                found[d.dev] = Device(d.dev)
            except (OSError, LookupError):
                pass
    return found


class Listener(Thread):
    def __init__(self, callback):
        super().__init__(daemon=True)
        self.callback = callback
        self.hwnd = None

    def stop(self):
        if self.hwnd:
            post(self.hwnd, 0x10, 0, 0)

    def run(self):
        try:
            self.listen()
        except Exception:
            self.callback("error", traceback.format_exc())

    def listen(self):
        hwnd = self.hwnd = create(
            0, "STATIC", "SevenReview HID", 0, 0, 0, 0, 0, -3, None, None, None
        )
        if not hwnd:
            raise C.WinError(C.get_last_error())
        # INPUTSINK + DEVNOTIFY. No suppression, hooks, injection or exclusive handles.
        regs = (Reg * 3)(*[Reg(1, u, 0x2100, hwnd) for u in (4, 5, 8)])
        if not register(regs, 3, C.sizeof(Reg)):
            raise C.WinError(C.get_last_error())
        api(user, "SetTimer", W.WPARAM, H, W.WPARAM, U, P)(hwnd, 1, 16, None)
        active = devices()
        self.callback("devices", active)
        msg = W.MSG()
        length = C.sizeof(Header)
        while user.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            now = time.perf_counter_ns()
            if msg.message == 0x10:
                break
            if msg.message == 0x113:
                self.callback("timer", now)
            if msg.message == 0xFE:
                current = devices()
                active = {k: active.get(k, v) if k != msg.lParam else v for k, v in current.items()}
                self.callback("devices", active)
            if msg.message == 0xFF:
                n = U()
                getraw(msg.lParam, 0x10000003, None, C.byref(n), length)
                b = C.create_string_buffer(n.value)
                if getraw(msg.lParam, 0x10000003, b, C.byref(n), length) != 0xFFFFFFFF:
                    d = active.get(Header.from_buffer(b).dev)
                    if d:
                        size, count = struct.unpack_from("<II", b, length)
                        start = length + 8
                        for j in range(count):
                            buf = b[start + j * size : start + (j + 1) * size]
                            for physical, val in d.read(buf):
                                self.callback("input", (now, d.uid, physical, val))
            user.DispatchMessageW(C.byref(msg))
        api(user, "DestroyWindow", INT, H)(hwnd)
