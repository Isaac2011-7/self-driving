"""Fares and passengers, checked without the game.   python test_fares.py   (about a minute)

A fake game drives the real Autopilot.session() and the real Fares through: to the pick-up, a click
away while waiting, boarding, the ride, drop-off, next fare. No wheel, keys or game are touched."""
import contextlib
import io
import math
import os
import struct
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import autopilot as a
import fares as F
import live
import modes
import world
from game import GameLost

bad = []


def check(name, ok, more=""):
    print("PASS" if ok else "FAIL", name, more)
    if not ok:
        bad.append(name)


# ---------------------------------------------------------------- patience and counters from fake memory
class Mem:
    def __init__(self):
        self.m, self.addr = {}, [0x100000, 0, 0x900000, 0]

    def poke(self, at, fmt, *v):
        for i, b in enumerate(struct.pack("<" + fmt, *v)):
            self.m[at + i] = b

    def get(self, at, fmt):
        n = struct.calcsize("<" + fmt)
        if any(at + i not in self.m for i in range(n)):
            raise GameLost("bad address")
        v = struct.unpack("<" + fmt, bytes(self.m[at + i] for i in range(n)))
        return v[0] if len(v) == 1 else v


g = Mem()
g.poke(0x100980, "Qii", 0x200000, 2, 3)
g.poke(0x200010, "Q", 0x999000)                  # first seat: unreadable, must not hide the passenger
g.poke(0x200030, "Q", 0x300000)
g.poke(0x3002C8, "Q", 0x400000)
g.poke(0x4000D0, "Q", 1)
g.poke(0x400214, "i", 93)
g.poke(0x4000C8, "i", 100)
check("patience read past a bad seat", F.client(g) == (93, 0x400000), F.client(g))
check("no player controller: says so", F.blame(None, F.broken(g)) == "cause not readable")


class finder:                                    # game instance -> player -> controller -> law component -> two lists
    world = 0x700000

    @staticmethod
    def pointers(at, most):
        return (0x720000,)


g.finder = finder
g.raw = lambda at, n: bytes(g.get(at + i, "B") for i in range(n))
g.poke(0x700180, "Q", 0x710000)
g.poke(0x720030, "Q", 0x730000)
g.poke(0x7305D0, "Q", 0x740000)
g.poke(0x740118, "2Q", 0x750000, 0x760000)       # free driving, this ride
g.poke(0x750078, "Qii", 0x770000, 0, 0)
g.poke(0x760078, "Qii", 0x780000, 2, 4)
g.poke(0x780000, "4B", 6, 14, 14, 17)
was = F.broken(g)
g.poke(0x760080, "i", 3)
now = F.broken(g)
check("the game's list of broken laws", was == ((6, 14), ()) and now == ((6, 14, 14), ()), (was, now))
check("a knock is named, also the second time", F.blame(was, now) == "knock with a car", F.blame(was, now))
check("nothing new: too slow", "too slow" in F.blame(now, now))
check("a list started anew", F.blame(now, ((17,), ())) == "crash with a car")
g.poke(0x780000, "B", 200)
check("nonsense is not believed", F.broken(g) is None)

# ---------------------------------------------------------------- the diary and visible failures
os.chdir(tempfile.mkdtemp())
level = [93]
F.mission = lambda g_, t: dict(id="x", stage="to_destination")
F.boarding = lambda g_: False
F.needs = lambda g_: ""
F.client = lambda g_: (level[0], 1)
counts = [((), ())]
F.broken = lambda g_: counts[0]
g.tasks, g.route = 1, lambda: [(0.0, 0.0), (1.0, 0.0)]
g.raw = lambda at, n: bytes(n)
out = io.StringIO()
with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
    f = F.Fares(g)
    f.stop = True
    level[0], counts[0] = 86, ((12,), ())
    f.safely()
    note = f.note
    leg = f.leg, f.over
    F.mission = lambda g_, t: dict(id="x", stage=None)           # dropped off, the summary is open
    f.safely()
    F.needs = lambda g_: 1 / 0
    f.safely()
    f.safely()
check("a drop says why", note == " (-7: knock)", repr(note))
check("a finished ride is not a running one", leg == (("x", "to_destination"), False) and (f.active, f.leg, f.over) == (True, None, True),
      (leg, f.active, f.leg, f.over))
check("a failure is printed, once", out.getvalue().count("fare reading failed") == 1)

# ---------------------------------------------------------------- the whole session
modes.Lanes.FILE, a.HERE, a.ENGAGED = "lanes_test.json", os.getcwd(), "engaged_test.flag"


class Sim:
    x = y = yaw = v = ang = 0.0
    gas = brake = 0.0
    hb, focus, t = 1, True, time.perf_counter()

    def step(s):
        n = time.perf_counter()
        dt, s.t = min(.05, n - s.t), n
        s.v = max(0, s.v + (5.7 * s.gas - min(15.5, 20 * s.brake) - .25 - (6 if s.hb else 0)) * dt)
        s.yaw += s.v / 2.95 * math.tan(math.radians(s.ang / 11.84)) * dt
        s.x += s.v * math.cos(s.yaw) * dt
        s.y += s.v * math.sin(s.yaw) * dt


S = Sim()
STOPS = [60, 170, 260]                          # pick-up, drop-off, next pick-up
ST = dict(stage="to_pickup", stop=0, free=True, waits={}, log=[])


class G:
    addr = [1000, 2000, 3000, 4000]
    settings, tasks, pid = 9000, 1, 1

    class finder:
        @staticmethod
        def markers():
            return []

    def state(s):
        S.step()
        return dict(x=S.x, y=S.y, z=0, yaw=S.yaw, steer=(S.ang / 11.84, 0))

    def get(s, at, fmt):
        return 2 if at == 0x240 else (1., 1., 1., 1.) if fmt == "4f" else 0

    def put(s, at, fmt, *v):
        if at == 3000 + a.TARGET_PEDALS:
            S.gas, S.brake = v[2], v[3]
        if at == 1000 + a.HANDBRAKE:
            S.hb = v[0]

    def raw(s, at, n):
        return bytes(n)

    def route(s):
        if ST["stop"] >= len(STOPS):
            return []
        x = STOPS[ST["stop"]]
        return [(S.x, S.y)] + [(float(q), 0.) for q in range(int(S.x) + 5, x, 5)] + [(float(x), 0.)]

    def focused(s):
        return S.focus

    def refresh(s):
        pass
    feed = close = refresh


class Wheel:
    running, last, broken = True, b"x", False

    def read(s):
        return S.ang, 0., 0.

    def force(s, p):
        if Wheel.broken:
            raise OSError("wheel did not accept a command")
        S.ang += -p * 0.06

    def wake(s):
        pass
    close = renew = wake


class Nothing:
    def __init__(s, *k):
        pass

    def step(s, *k):
        pass
    off = close = quiet = hand_over = step

    def look(s, *k, **kw):
        return False


class Scout(Nothing):
    ready, walls, legs, bumps, police = True, [], None, [], []

    def escape(s, *k):
        s.legs = []


a.Game, a.Wheel, a.Blinkers, a.BlackBox, a.GameFeel, a.Scout = G, Wheel, Nothing, Nothing, Nothing, Scout
a.find_pid = lambda: 1
a.describe = lambda g_: dict(name="test car", wheelbase=2.95, rear=1.39, tyre=38.0, half=2.35, width=0.95)


def update(w, now, x, y, reach=165):
    w.things, w.signals, w.limits, w.stamp = [], [], [1], now
    return w.things


world.World.update = update
world.World.refresh = lambda w, n: setattr(w, "stamp", n)
live.speed_limit = lambda g_, q: 50
F.mission = lambda g_, t: dict(id=str(ST["stop"] // 2), stage=ST["stage"]) if ST["stage"] else None
F.boarding = lambda g_: not ST["free"]
F.needs = lambda g_: ""
F.client = lambda g_: (90, 1)
F.broken = lambda g_: ((), ())
g_made = []
a.Fares = lambda g_: g_made.append(F.Fares(g_)) or g_made[-1]


def wait(cond, most=25):
    t = time.perf_counter()
    while not cond():
        if time.perf_counter() - t > most or not p.want:
            return False
        time.sleep(.02)
    return True


def stopped(i):
    return abs(S.v) < .05 and abs(S.x - STOPS[i]) < 1.5


def script():
    ok = wait(lambda: stopped(0))
    check("stops at the pick-up", ok, f"x {S.x:.1f}")
    time.sleep(1.0)
    S.focus = False                              # the player clicks away while we wait
    time.sleep(1.5)
    check("a click away while waiting does not switch off", p.want and p.on, p.status)
    S.focus = True
    ST["free"] = False                           # doors open: the game takes the controls,
    time.sleep(.8)                               # (fares looks every 0.4 s)
    x = S.x
    ST.update(stage="to_destination", stop=1)    # then the route points to the destination
    time.sleep(3.0)
    check("does not move while the game has the controls", abs(S.x - x) < .3, f"moved {S.x - x:.2f} m")
    ST["free"] = True
    t = time.perf_counter()
    ok = wait(lambda: S.v > .5, 6)
    check("sets off by itself after boarding", ok, f"after {time.perf_counter() - t:.1f} s")
    ok = wait(lambda: stopped(1))
    check("stops at the drop-off", ok, f"x {S.x:.1f}")
    time.sleep(.5)
    ST.update(stage=None, stop=len(STOPS), free=False)           # getting out, then the summary
    time.sleep(2.0)
    ST["free"] = True
    time.sleep(2.0)
    check("waits for a fare without ending", p.on and S.v < .1, p.info)
    ST.update(stage="to_pickup", stop=2)
    t = time.perf_counter()
    ok = wait(lambda: S.v > .5, 6)
    check("starts for the next fare", ok, f"after {time.perf_counter() - t:.1f} s")
    time.sleep(.5)
    Wheel.broken = True                          # the wheel fails in mid-drive
    wait(lambda: not p.want, 3)


p = a.Autopilot()
p.mode, p.want = modes.ULTIMATE, True
threading.Timer(90, lambda: setattr(p, "want", False)).start()
threading.Thread(target=script, daemon=True).start()
try:
    end = p.session()
except OSError as e:
    end = str(e)
p.want = False
time.sleep(.2)
check("a dead wheel mid-drive leaves the handbrake on", end.startswith("wheel did not") and S.hb == 1, f"{end!r} hb {S.hb}")

print("\n" + ("all passed" if not bad else f"{len(bad)} FAILED"))
sys.exit(1 if bad else 0)
