"""Logitech G920 access that a game can share.

Reads the wheel's raw reports and drives the motor through the firmware's own
HID++ force feature. Neither takes the wheel away from the game. Forces expire
by themselves after FORCE_MS. Positive force turns left (see SIGN).
"""
import ctypes as C
import threading
import time
import uuid
from ctypes import wintypes as W

HALF_RANGE_DEG = 450.0   # G920: 900 degrees lock to lock
FORCE_MS = 150
GIVE_UP = 1.5            # seconds
SIGN = -1                # multiply a right-positive force by this
SWID = 0x0A              # tags our own requests

k32 = C.WinDLL("kernel32", use_last_error=True)
hid = C.WinDLL("hid")
sa = C.WinDLL("setupapi")
P = C.c_void_p
INVALID = P(-1).value
k32.CreateFileW.restype = P
k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, P, W.DWORD, W.DWORD, P]
k32.CreateEventW.restype = P
k32.CreateEventW.argtypes = [P, W.BOOL, W.BOOL, W.LPCWSTR]
k32.ReadFile.argtypes = k32.WriteFile.argtypes = [P, P, W.DWORD, P, P]
k32.WaitForSingleObject.argtypes = [P, W.DWORD]
k32.GetOverlappedResult.argtypes = [P, P, P, W.BOOL]
k32.CancelIoEx.argtypes = [P, P]
k32.CloseHandle.argtypes = [P]
sa.SetupDiGetClassDevsW.restype = P
sa.SetupDiGetClassDevsW.argtypes = [P, W.LPCWSTR, W.HWND, W.DWORD]
sa.SetupDiEnumDeviceInterfaces.argtypes = [P, P, P, W.DWORD, P]
sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [P, P, P, W.DWORD, P, P]
sa.SetupDiDestroyDeviceInfoList.argtypes = [P]
hid.HidD_GetPreparsedData.argtypes = [P, P]
hid.HidD_FreePreparsedData.argtypes = [P]
hid.HidP_GetCaps.argtypes = [P, P]
hid.HidD_GetInputReport.argtypes = [P, P, W.ULONG]


def _guid(s):
    return (C.c_ubyte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


class _Iface(C.Structure):
    _fields_ = [("cb", W.DWORD), ("g", C.c_ubyte * 16), ("f", W.DWORD), ("r", P)]


class _Caps(C.Structure):
    _fields_ = [("usage", W.USHORT), ("page", W.USHORT), ("inp", W.USHORT), ("out", W.USHORT),
                ("rest", W.USHORT * 28)]


class _Overlapped(C.Structure):
    _fields_ = [("i", P), ("ih", P), ("o", W.DWORD), ("oh", W.DWORD), ("ev", P)]


class Wheel:
    """Angle, pedals and constant force (HID++ feature 0x8123)."""

    def __init__(self):
        self.handles, self.replies, self.running = {}, [], True
        self.pad, self.last, self.known = None, None, False
        self.silent, self.skipped = None, 0
        self.cond = threading.Condition()
        self._open()
        if 20 not in self.handles or 64 not in self.handles or not self.pad:
            self.close()
            raise OSError("The G920's motor channel was not found. Is the wheel plugged in and G HUB running?")
        self.threads = [threading.Thread(target=self._listen, args=v, daemon=True) for v in self.handles.values()]
        self.threads.append(threading.Thread(target=self._read_pad, daemon=True))
        for t in self.threads:
            t.start()
        self.slot = 0
        self.feature = 0
        r = None
        for _ in range(4):                   # it now and then misses the first question
            r = r or self._ask(0, 0, 0x81, 0x23)
        if not r or not r[4]:
            self.close()
            raise OSError("The wheel did not answer. Check its power adapter.")
        self.feature = r[4]
        r = self._ask(self.feature, 2, *self._effect(0))
        if not r or not r[4]:
            self.close()
            raise OSError("The wheel has no free motor slot. Unplug it and plug it back in.")
        self.slot = r[4]

    def renew(self):
        """Get a new motor slot. A game that starts up wipes the slots of everyone else.

        The old number is not freed: it may belong to the game by now."""
        self.slot = 0
        r = self._ask(self.feature, 2, *self._effect(0))
        if not r or not r[4]:
            raise OSError("The wheel has no free motor slot. Unplug it and plug it back in.")
        self.slot = r[4]

    def _open(self):
        g = (C.c_ubyte * 16)()
        hid.HidD_GetHidGuid(g)
        devs = sa.SetupDiGetClassDevsW(g, None, None, 0x12)
        n = 0
        while True:
            d = _Iface()
            d.cb = C.sizeof(d)
            if not sa.SetupDiEnumDeviceInterfaces(devs, None, g, n, C.byref(d)):
                break
            n += 1
            b = C.create_string_buffer(2048)
            C.cast(b, C.POINTER(W.DWORD))[0] = 8
            if not sa.SetupDiGetDeviceInterfaceDetailW(devs, C.byref(d), b, 2048, None, None):
                continue
            path = C.wstring_at(C.addressof(b) + 4)
            if "vid_046d&pid_c262" not in path.lower():
                continue
            h = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)
            if h in (None, INVALID):
                continue
            pp, caps = P(), _Caps()
            hid.HidD_GetPreparsedData(h, C.byref(pp))
            hid.HidP_GetCaps(pp, C.byref(caps))
            hid.HidD_FreePreparsedData(pp)
            if caps.page == 0xFF43 and caps.out not in self.handles:
                self.handles[caps.out] = (h, caps.inp)
            elif caps.page == 1 and not self.pad:
                self.pad = (h, caps.inp)
            else:
                k32.CloseHandle(h)
        sa.SetupDiDestroyDeviceInfoList(devs)

    @staticmethod
    def _io(fn, h, buf, size, ms):
        o, got = _Overlapped(), W.DWORD()
        o.ev = k32.CreateEventW(None, True, False, None)
        try:
            if not fn(h, buf, size, None, C.byref(o)) and C.get_last_error() != 997:
                raise OSError(f"wheel connection lost ({C.get_last_error()})")
            if k32.WaitForSingleObject(o.ev, ms):
                k32.CancelIoEx(h, C.byref(o))
            ok = k32.GetOverlappedResult(h, C.byref(o), C.byref(got), True)
            return got.value if ok else 0
        finally:
            k32.CloseHandle(o.ev)

    def _read_pad(self):
        h, size = self.pad
        buf = (C.c_ubyte * size)(1)
        if hid.HidD_GetInputReport(h, buf, size):
            self.last = bytes(buf)
        while self.running:
            try:
                if self._io(k32.ReadFile, h, buf, size, 200):
                    self.last = bytes(buf)
            except OSError:
                self.last = None
                self.running = False

    def wake(self):
        """A still wheel sends nothing. Nudge it softly until its first report."""
        t0 = time.perf_counter()
        while self.last is None and time.perf_counter() - t0 < 2.4:
            t = time.perf_counter() - t0
            self.force((8 + 11 * t) * (1 if int(t / 0.4) % 2 else -1))     # both ways: it may rest against an end
            time.sleep(0.01)
        self.force(0)
        if self.last is None:
            raise OSError("Turn the wheel a little, let go, then press F8 again.")

    def read(self):
        """(angle in degrees right positive, gas 0..1, brake 0..1), or None before the first report"""
        if not self.running:
            raise OSError("wheel connection lost")
        r = self.last
        if r is None:
            if self.known:
                raise OSError("The wheel went quiet. Turn it a little, then press F8 again.")
            return None
        self.known = True
        return ((r[4] | r[5] << 8) - 32768) / 32768 * HALF_RANGE_DEG, (255 - r[6]) / 255, (255 - r[7]) / 255

    def _listen(self, h, size):
        buf = (C.c_ubyte * size)()
        while self.running:
            try:
                n = self._io(k32.ReadFile, h, buf, size, 200)
            except OSError:
                return
            if n and buf[2] in (0, 0xFF, getattr(self, "feature", 0)):
                with self.cond:
                    self.replies.append(bytes(buf[:n]))
                    del self.replies[:-32]
                    self.cond.notify_all()

    def _send(self, feature, fn, *args, ms=200):
        b = (C.c_ubyte * 20)(0x11, 0xFF, feature, fn << 4 | SWID, *args)
        if self._io(k32.WriteFile, self.handles[20][0], b, 20, ms) <= 0:
            raise OSError("wheel did not accept a command")

    def _ask(self, feature, fn, *args, wait=0.6):
        with self.cond:
            self.replies.clear()
        self._send(feature, fn, *args)
        end = time.perf_counter() + wait
        with self.cond:
            while True:
                for r in self.replies:
                    if r[2] == feature and r[3] == (fn << 4 | SWID):
                        return r
                left = end - time.perf_counter()
                if left <= 0:
                    return None
                self.cond.wait(left)

    def _effect(self, force):
        f = int(max(-1.0, min(1.0, force)) * 32767) & 0xFFFF
        return (self.slot, 0, FORCE_MS >> 8, FORCE_MS & 255, 0, 0, f >> 8, f & 255)

    def force(self, percent):
        """Signed motor force in percent. Call at least every FORCE_MS.
        A command the wheel is too busy for is skipped: the next one follows at once. Only a wheel
        that takes nothing for GIVE_UP seconds counts as lost."""
        now = time.perf_counter()
        try:
            self._send(self.feature, 2, *self._effect(percent / 100.0), ms=25)
            self._send(self.feature, 3, self.slot, 2, ms=25)            # play; restarts the expiry timer
            self.silent = None
        except OSError:
            self.silent = self.silent or now
            self.skipped += 1
            if not self.running or now - self.silent > GIVE_UP:
                raise

    def close(self):
        if getattr(self, "slot", 0):
            try:
                self._ask(self.feature, 3, self.slot, 1, wait=0.2)   # stop
                self._ask(self.feature, 4, self.slot, wait=0.2)      # free the slot
            except OSError:
                pass
            self.slot = 0
        self.running = False
        for t in getattr(self, "threads", ()):
            t.join(0.5)
        for h, _ in [*self.handles.values(), *([self.pad] if self.pad else [])]:
            k32.CloseHandle(h)
        self.handles, self.pad = {}, None
