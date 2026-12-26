"""Reads the car and GPS route from a running Taxi Life, from outside the game.

finder.py locates the objects; offsets come from the
game's own debug symbols (v1.18.30464). Distances are metres, angles radians.
"""
import ctypes as C
import math
import os
import struct
import time
from ctypes import wintypes as W

from finder import Finder

EXE = "TaxiLife-Win64-Shipping.exe"
k = C.WinDLL("kernel32", use_last_error=True)
u = C.WinDLL("user32")
k.OpenProcess.restype = C.c_void_p
k.ReadProcessMemory.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_size_t, C.c_void_p]
k.WriteProcessMemory.argtypes = k.ReadProcessMemory.argtypes
k.CloseHandle.argtypes = [C.c_void_p]
k.CreateToolhelp32Snapshot.restype = C.c_void_p
u.GetForegroundWindow.restype = W.HWND
u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]


class _Proc(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("use", W.DWORD), ("pid", W.DWORD), ("heap", C.c_void_p), ("mod", W.DWORD),
                ("threads", W.DWORD), ("ppid", W.DWORD), ("pri", C.c_long), ("flags", W.DWORD), ("name", W.WCHAR * 260)]


def find_pid():
    snap = C.c_void_p(k.CreateToolhelp32Snapshot(2, 0))
    e = _Proc()
    e.dwSize = C.sizeof(e)
    ok = k.Process32FirstW(snap, C.byref(e))
    pid = 0
    while ok:
        if e.name == EXE:
            pid = e.pid
            break
        ok = k.Process32NextW(snap, C.byref(e))
    k.CloseHandle(snap)
    return pid


class GameLost(Exception):
    pass


class Game:
    def __init__(self):
        self.pid = find_pid()
        if not self.pid:
            raise GameLost("Taxi Life is not running.")
        self.h = k.OpenProcess(0x0438, False, self.pid)    # query, read, write, vm operation
        if not self.h:
            raise GameLost("Could not connect to Taxi Life.")
        self.addr, self.checked = None, 0.0
        self.settings, self.tasks, self.limits, self.finder = 0, 0, [], None

    def feed(self):
        """Find everything once. Until this is called nothing in the game is looked at."""
        self.finder = Finder(self, GameLost)
        self.checked = 0.0
        self.refresh()
        if not self.addr:
            raise GameLost("Close the map first." if self.finder.on_map else "No car yet. Load your career and get in the taxi.")
        self.limits = self.finder.objects(["WBP_SpeedLimitPreview_C"])["WBP_SpeedLimitPreview_C"]

    def close(self):
        if self.h:
            k.CloseHandle(self.h)
            self.h = None

    def raw(self, addr, size):
        b = C.create_string_buffer(size)
        if not k.ReadProcessMemory(self.h, addr, b, size, None):
            raise GameLost("Lost the car (loading, or changed car).")
        return b.raw

    def get(self, addr, fmt):
        v = struct.unpack("<" + fmt, self.raw(addr, struct.calcsize("<" + fmt)))
        return v[0] if len(v) == 1 else v

    def put(self, addr, fmt, *v):
        b = struct.pack("<" + fmt, *v)
        if not k.WriteProcessMemory(self.h, addr, b, len(b), None):
            raise GameLost("Lost the car (loading, or changed car).")

    def focused(self):
        p = W.DWORD()
        u.GetWindowThreadProcessId(u.GetForegroundWindow(), C.byref(p))
        return p.value == self.pid

    def refresh(self):
        """Notice when the player changes car or leaves it."""
        now = time.monotonic()
        if now - self.checked < 0.5:
            return
        self.checked = now
        found = self.finder.player()
        if not found and self.finder.on_map and self.addr:
            return                              # the car is still there behind the map
        self.addr = None
        if found:
            self.addr, self.settings, self.tasks = found

    def state(self):
        self.refresh()
        if not self.addr:
            raise GameLost("No car yet. Load your career and get in the taxi.")
        car, root, inp, nav = self.addr
        qx, qy, qz, qw, x, y, z = self.get(root + 0x1C0, "7f")
        vx, vy, vz = self.get(root + 0x140, "3f")
        yaw = math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz))
        self.z = z / 100
        axle = self.get(car + 0x2C0, "Q")
        return dict(x=x / 100, y=y / 100, z=z / 100, yaw=yaw,
                    speed=(vx * math.cos(yaw) + vy * math.sin(yaw)) / 100,
                    max_steer=self.get(axle + 0x228, "f"), steer=self.get(axle + 0x26C, "2f"),
                    throttle=self.get(inp + 0x304, "f"), brake=self.get(inp + 0x308, "f"),
                    cruise=self.get(inp + 0x344, "B"), cruise_speed=self.get(inp + 0x348, "3f"),
                    wheel_axis=self.get(inp + 0x110, "f"))

    def _points(self, ptr, num, cap):
        if not ptr or not 1 < num <= min(cap, 20000):
            return []
        f = struct.unpack(f"<{num * 3}f", self.raw(ptr, num * 12))
        return [(f[i] / 100, f[i + 1] / 100) for i in range(0, len(f), 3)]

    def route(self):
        """GPS route as [(x, y), ...] in metres, or [] when no destination is set.

        A fare's route comes first, then one the player marked on the map."""
        nav = self.addr[3]
        if self.get(nav + 0x78, "B"):
            r = self._points(*self.get(nav + 0x60, "Qii"))
            if r:
                return r
        ptr, num, cap = self.get(nav + 0xD0, "Qii")
        for i in range(num if ptr and 0 < num <= min(cap, 16) else 0):
            r = self._points(*self.get(ptr + 56 * i, "Qii"))
            if r:
                return r
        return []

if __name__ == "__main__":
    g = Game()
    g.feed()
    for i in range(6):
        s = g.state()
        r = g.route()
        print({a: (tuple(round(q, 3) for q in b) if isinstance(b, tuple) else round(b, 3)) for a, b in s.items()})
        if i == 0:
            print("focused", g.focused())
            print("route points", len(r), [(round(a - s["x"], 1), round(b - s["y"], 1)) for a, b in r[:12]])
        time.sleep(0.4)
    g.close()
