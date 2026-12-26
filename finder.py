"""Finds the car, route, traffic, people and lights in the running game. No mod needed; reads only.

Starting points are the game's own global variables (from its debug symbols, v1.18.30464).
  python finder.py      what it finds, and how long it takes
"""
import ctypes as C
import math
import struct
import time
from ctypes import wintypes as W

GWORLD, GENGINE, GOBJECTS, GNAMES = 0x5FC4780, 0x5FC0E78, 0x5E7FBF0, 0x5E43880
SIZE_NAME = "TaxiLife-Win64-Shipping.exe"
k = C.WinDLL("kernel32", use_last_error=True)
k.CreateToolhelp32Snapshot.restype = C.c_void_p


class _Module(C.Structure):
    _fields_ = [("size", W.DWORD), ("id", W.DWORD), ("pid", W.DWORD), ("a", W.DWORD), ("b", W.DWORD),
                ("base", C.c_void_p), ("bytes", W.DWORD), ("h", C.c_void_p), ("name", W.WCHAR * 256),
                ("path", W.WCHAR * 260)]


def module_base(pid):
    for _ in range(20):
        snap = k.CreateToolhelp32Snapshot(0x18, pid)
        if snap not in (None, C.c_void_p(-1).value):
            break
        time.sleep(0.02)
    else:
        return 0
    m = _Module()
    m.size = C.sizeof(m)
    ok = k.Module32FirstW(C.c_void_p(snap), C.byref(m))
    base = 0
    while ok:
        if m.name.lower() == SIZE_NAME.lower():
            base = m.base
            break
        ok = k.Module32NextW(C.c_void_p(snap), C.byref(m))
    k.CloseHandle(C.c_void_p(snap))
    return base


class Finder:
    """`g` gives raw(addr, size) and get(addr, fmt)."""

    def __init__(self, g, lost):
        self.g, self.lost = g, lost
        self.base = module_base(g.pid)
        if not self.base or g.raw(self.base, 2) != b"MZ":
            raise lost("Could not read the game.")
        self.classes, self.kinds = {}, {}
        self.limits, self.signals = [], []
        self.signals_at = 0.0
        self.on_map = False         # the map is open: the game swaps the car for a map camera
        self.crowd = set()          # levels in which people walk: looked at every time, they come and go
        self.others = []            # cars and people outside the main level
        self.turn = 0               # which other levels are looked at this time

    def name(self, obj):
        """Name of an object, e.g. of a class."""
        i = self.g.get(obj + 0x18, "I")
        block = self.g.get(self.base + GNAMES + 0x10 + 8 * (i >> 16), "Q")
        at = block + 2 * (i & 0xFFFF)
        n = self.g.get(at, "H")
        size = n >> 6
        return self.g.raw(at + 2, size * (2 if n & 1 else 1)).decode("utf-16-le" if n & 1 else "latin1")

    def class_name(self, obj):
        c = self.g.get(obj + 0x10, "Q")
        n = self.classes.get(c)
        if n is None:
            n = self.classes[c] = self.name(c) if c else ""
        return n

    def pointers(self, addr, most=300000):
        p, n, cap = self.g.get(addr, "Qii")
        return struct.unpack(f"<{n}Q", self.g.raw(p, 8 * n)) if p and 0 < n <= cap and n <= most else ()

    def player(self):
        """[car, its root, its input, navigation], settings, task manager; None without a car."""
        g = self.g
        self.world = g.get(self.base + GWORLD, "Q")
        inst = g.get(self.world + 0x180, "Q") if self.world else 0
        who = self.pointers(inst + 0x38, 4) if inst else ()
        pc = g.get(who[0] + 0x30, "Q") if who else 0
        car = g.get(pc + 0x250, "Q") if pc else 0
        self.on_map = False
        if not car:
            return None
        n = self.class_name(car)
        self.on_map = "MapNavigator" in n
        if "Car" not in n and "Vehicle" not in n:
            return None
        nav = tasks = 0
        p, num, cap = g.get(who[0] + 0xD8 + 0x10, "Qii")
        for i in range(num if 0 < num <= min(cap, 200) else 0):
            sub = g.get(p + 24 * i + 8, "Q")
            if sub > 0x10000:
                try:
                    kind = self.class_name(sub)
                except (self.lost, UnicodeError):
                    continue
                if kind == "NavigationSubsystem":
                    nav = sub
                elif kind == "ActivitySubsystem":
                    tasks = g.get(sub + 0x30, "Q")
        root, inp = g.get(car + 0x130, "Q"), g.get(car + 0x4E0, "Q")
        settings = g.get(g.get(self.base + GENGINE, "Q") + 0x228, "Q")
        if not (root and inp and nav and settings):
            return None
        return [car, root, inp, nav], settings, tasks

    def objects(self, wanted):
        """Every live object of the named classes. Looks through the whole game once."""
        g, out = self.g, {n: [] for n in wanted}
        chunks, _, _, num = g.get(self.base + GOBJECTS + 0x10, "QQii")
        table = struct.unpack(f"<{(num + 65535) // 65536}Q", g.raw(chunks, 8 * ((num + 65535) // 65536)))
        for c, chunk in enumerate(table):
            n = min(65536, num - 65536 * c)
            data = g.raw(chunk, 24 * n)
            for (obj, _, _, _, _) in struct.iter_unpack("<Qiiii", data):
                if obj:
                    try:
                        name = self.class_name(obj)
                    except (self.lost, UnicodeError):
                        continue
                    if name in out:
                        out[name].append(obj)
        return out

    def kind(self, actor):
        n = self.class_name(actor)
        if n.startswith("BP_SimplePedestrian_"):      # not ...PedestrianCrossing or ...PedestrianController: those are invisible
            return "person"
        if n in ("BP_BaseAIVehicle_C",) or n.startswith("BP_AICar"):
            return "car"
        return "signal" if n in ("BP_TrafficSignal_C", "BP_TrafficSignal_Pedestrian_C") else ""

    def markers(self):
        """Pick-up and drop-off markers, and street hails."""
        out = []
        for a in self.pointers(self.g.get(self.world + 0x30, "Q") + 0x98):
            if a < 0x10000:
                continue
            try:
                n = self.class_name(a)
            except (self.lost, UnicodeError, struct.error):
                continue
            if "DestinationMarker" in n or "TakeTask" in n:
                out.append(a)
        return out

    def around(self, mine, now):
        """Cars and people as (kind, actor, root); refreshes self.signals now and then.

        Cars are in the main level. Walking people are in another one and appear and vanish all the
        time, so every level where people were found is read anew on each call."""
        g, rows = self.g, []
        home = g.get(self.world + 0x30, "Q")
        slow = now - self.signals_at > 8 or not self.signals
        lights, others = [], []
        every = self.pointers(self.world + 0x138, 2000)
        if slow:
            levels = every
        else:           # a few others each time, so that someone new in a quiet level is seen within a second
            self.turn = (self.turn + 17) % max(1, len(every))
            levels = {home, *self.crowd, *every[self.turn:self.turn + 17]}
        for level in levels:
            if not level:
                continue
            busy = level in self.crowd
            for a in self.pointers(level + 0x98):
                if a < 0x10000:
                    continue
                try:
                    q = self.kinds.get(a)
                    # in a busy level a new person may sit at the address of something gone
                    c = g.get(a + 0x10, "Q") if q is None or q[1] or busy or slow else 0
                    if q is None or (c and q[0] != c):
                        q = self.kinds[a] = (c, self.kind(a))
                    if not q[1] or a == mine:
                        continue
                    root = g.get(a + 0x130, "Q")
                    if q[1] == "person" and level != home and not busy:
                        self.crowd.add(level)
                        busy = True
                    if q[1] != "signal":
                        (rows if level == home or busy else others).append((q[1], a, root))
                    elif slow and root:
                        qx, qy, qz, qw, x, y, _ = g.get(root + 0x1C0, "7f")
                        yaw = math.degrees(math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz)))
                        lights.append((a, self.class_name(a), x / 100, y / 100, yaw, 0))
                except (self.lost, UnicodeError, struct.error):
                    continue
        if slow:
            self.signals, self.signals_at, self.others = lights, now, others
        else:
            known = {q[1] for q in self.others}
            self.others += [q for q in others if q[1] not in known]
        if len(self.kinds) > 400000:
            self.kinds.clear()
        if len(self.crowd) > 12:
            self.crowd.clear()
            self.signals_at = 0.0
        return rows + self.others

if __name__ == "__main__":
    import collections
    from game import Game, GameLost
    g = Game()
    t = time.perf_counter()
    f = Finder(g, GameLost)
    p = f.player()
    print(f"player {1000 * (time.perf_counter() - t):.0f} ms", p, f.class_name(p[0][0]) if p else "no car")
    if p:
        for _ in range(3):
            t = time.perf_counter()
            rows = f.around(p[0][0], t)
            print(f"around {1000 * (time.perf_counter() - t):.0f} ms", collections.Counter(r[0] for r in rows),
                  "signals", len(f.signals), "actors known", len(f.kinds))
        t = time.perf_counter()
        w = f.objects(["WBP_SpeedLimitPreview_C"])["WBP_SpeedLimitPreview_C"]
        print(f"objects {1000 * (time.perf_counter() - t):.0f} ms",
              [g.get(a + 0x274, "i") for a in w if g.get(a + 0x260, "Q")])
