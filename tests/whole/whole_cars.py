"""The whole autopilot.py among cars, as in the real drives of 22 December, with a clock of its own (so the
result does not depend on how busy the PC is). No game or wheel.

  python whole_cars.py CODE OUT CASE [mad|ult|chill] [-t]          CAR=halcyon: the big, heavy car

CASE  beside   posts on the left push our line over; a car stands half a lane to the right     (17:26:28, 17:29:57)
      turn     a slow car turns right in the lane beside us and drifts over our way            (17:06:43, 14:55:37)
      stop     an oncoming car stops in front of us                                             (17:10:37)
      merge    a car crosses from the left, turns our way in front of us and stops             (17:27:03)
      push     a car stands against our front corner and then creeps off                       (17:06:46)
      round    a car stands ahead for good, a queue stands across; free on the left            (17:29:57 to 17:37:58)
      narrow   narrow street: we stand askew behind a car, oncoming cars stand beside it       (17:13 to 17:15:30)
      fast     at speed up to a car that stands across the whole street                        (22:43:28, 22:46:08)
      slows    no room to pass, the car in front stops when we come near                       (22:46:08)
      parked   behind a parked car beside our lane, more of them on the far side              (22:43:40 to 22:45)
      wedged   held by an oncoming car in front and one beside our tail: only much pedal gets it free (22:49:20)
      queue    cars at a red light, posts on both sides: wait, do not go round, no backing
"""
import math
import os
import sys
import threading

sys.path.insert(0, sys.argv[1])
os.chdir(sys.argv[2])
import autopilot as a
import live
import maneuver
import modes
import world
from driver import resample
from world import Thing

CASE, MODE, TRACE = sys.argv[3], (sys.argv[4] if len(sys.argv) > 4 and sys.argv[4][0] != "-" else "mad"), "-t" in sys.argv
SPEC = dict(name="test car", wheelbase=2.94, rear=1.39, tyre=38.0, half=2.42, width=1.04)      # the player's
MOST, BITE, PULL = 15.5, 20.0, 5.7                   # what the simulated car really does
if os.environ.get("CAR") == "halcyon":
    SPEC = dict(name="Halcyon", wheelbase=3.213, rear=1.572, tyre=35.0, half=2.556, width=1.112)
    MOST, BITE, PULL = 6.4, 6.6, 2.6
import vehicle
known = (MOST, BITE, PULL) if os.environ.get("KNOWS") != "no" else getattr(vehicle, "CAREFUL", (15.5, 20.0, 5.7))
SPEC.update(brake=known[0], bite=known[1], pull=known[2])             # KNOWS=no: a car whose strength it has never measured
RATIO = 450 / SPEC["tyre"]
BASE, REAR, HALF, WIDE = SPEC["wheelbase"], SPEC["rear"], SPEC["half"], SPEC["width"]


class Clock:
    """time, for autopilot.py only: sleeping moves it on."""
    t = 1000.0
    perf_counter = staticmethod(lambda: Clock.t)
    time = staticmethod(lambda: Clock.t)
    strftime = staticmethod(lambda f: "test")

    @staticmethod
    def sleep(s):
        S.step(max(s, 1e-4))


class Sim:
    ang = v = gas = brake = 0.0
    hold, arm, rev = 1, False, False
    x = y = yaw = 0.0

    def step(self, dt):
        while dt > 1e-9:
            d = min(dt, 0.01)
            dt -= d
            Clock.t += d
            self._step(d)

    def _step(self, dt):
        g, b = self.gas, self.brake
        if abs(self.v) < 0.05:                       # backwards: stand, pedals up, press the brake again
            if b < 0.02 and g < 0.02:
                self.arm = True
            if b > 0.05 and self.arm:
                self.rev = True
            if g > 0.05 and self.arm:
                self.rev = False
        if self.v > 0.1:
            self.arm = self.rev = False
        if self.rev:
            self.v = min(0.0, self.v - 3.0 * PULL / 5.7 * b * dt + 0.25 * dt)
        else:
            self.v = max(0.0, self.v + (PULL * g - min(MOST, BITE * b) - 0.25) * dt)
        if CASE == "wedged" and not getattr(self, "loose", False):      # jammed: gives way only to a strong push backwards
            if self.v < 0 and 3.0 * PULL / 5.7 * b < 1.3 or self.v > 0:
                self.v = 0.0
            self.loose = self.x < -0.25
        if self.hold:
            self.v = 0.0 if abs(self.v) < 0.1 else self.v - math.copysign(min(abs(self.v), 5 * dt), self.v)
        rx, ry = self.x - REAR * math.cos(self.yaw), self.y - REAR * math.sin(self.yaw)
        self.yaw += self.v / BASE * math.tan(math.radians(self.ang / RATIO)) / max(1.08, 1 + 6.5e-4 * min(abs(self.v), 20.0) ** 2) * dt
        rx, ry = rx + self.v * math.cos(self.yaw) * dt, ry + self.v * math.sin(self.yaw) * dt
        self.x, self.y = rx + REAR * math.cos(self.yaw), ry + REAR * math.sin(self.yaw)
        self.turned = getattr(self, "turned", 0) + 1
        for c in CARS:
            c.step(Clock.t - 1000.0, dt)
        check()


class Car:
    """script(t, car) -> (speed wanted, how fast it turns)"""

    def __init__(self, x, y, yaw=0.0, v=0.0, script=None, half=2.2, wide=0.9):
        self.x, self.y, self.yaw, self.v, self.script, self.half, self.wide = x, y, yaw, v, script, half, wide
        self.w = 0.0

    def step(self, t, dt):
        want, w = self.script(t, self) if self.script else (0.0, 0.0)
        self.v += max(-7.0 * dt, min(2.5 * dt, want - self.v))
        self.w = w if self.v > 0.2 else 0.0
        self.yaw += self.w * dt
        self.x += self.v * math.cos(self.yaw) * dt
        self.y += self.v * math.sin(self.yaw) * dt

    def thing(self):                                 # as world.py makes it: length from the game, width a guess
        return Thing("car", self.x, self.y, self.yaw, self.v * math.cos(self.yaw), self.v * math.sin(self.yaw), max(2.2, self.half + 0.1), None)


class Rail(Car):
    """Drives along our line, off(s) metres to the right of it, at speed(t, s); lean: turned out from it, radians."""

    def __init__(self, s, off, speed, lean=lambda s: 0.0):
        super().__init__(0.0, 0.0)
        self.s, self.off, self.speed, self.lean = s, off, speed, lean
        self.v = speed(0.0, s)
        self.place()

    def place(self):
        i = max(1, min(len(LINE) - 3, int(self.s) + 30))
        (x, y), (p, q) = LINE[i], LINE[i + 1]
        h, e, d = math.atan2(q - y, p - x), self.s + 30 - i, self.off(self.s)
        self.x, self.y, self.yaw = x + e * math.cos(h) - d * math.sin(h), y + e * math.sin(h) + d * math.cos(h), h + self.lean(self.s)

    def step(self, t, dt):
        old = self.x, self.y, self.yaw
        self.v += max(-7.0 * dt, min(3.0 * dt, self.speed(t, self.s) - self.v))
        self.s += self.v * dt
        self.place()
        if self.v > 0.2:
            self.w = max(-1.0, min(1.0, 0.95 * self.w + 0.05 * (self.yaw - old[2]) / dt))


ease = lambda a, b, s: (lambda u: u * u * (3 - 2 * u))(max(0.0, min(1.0, (s - a) / (b - a))))

S = Sim()
LINE = [(float(q), 0.0) for q in range(-30, 500)]
WALLS, CARS, LIGHT, AT = [], [], None, 60.0          # AT: far enough
row = lambda y, x0=-30, x1=300, r=0.35, step=1: [(float(q), y, r) for q in range(x0, x1, step)]
WAIT = 45.0
if CASE == "beside":
    WALLS = row(-1.6, 30, 80, 0.2, 3) + row(7.0)
    CARS = [Car(62.0, 2.55, 0.05), Car(68.5, 2.7)]
    AT = 95.0
elif CASE == "turn":                                 # it goes round on the outside, its tail still in our way, and brakes
    LINE = resample([(float(q), 0.0) for q in range(-30, 40)]
                    + [(40 + 14 * math.sin(k / 14), 14 * (1 - math.cos(k / 14))) for k in range(23)] + [(54.0, 14.0 + q) for q in range(1, 300)], 1.0, 1e9)
    CARS = [Rail(8.0, lambda s: -2.45 * ease(38, 56, s), lambda t, s: 9.0 if s < 36 else 7.0 if s < 52 else 0.0 if t < 16 else 0.5 if t < 19 else 9.0,
                 lambda s: -0.6 * ease(40, 54, s) * (1 - ease(58, 70, s)))]
    AT = 90.0
elif CASE == "stop":
    go = lambda t, c: (0.0 if t < 14 else 9.0, 0.0)
    CARS = [Car(110.0, -0.6, math.pi, 8.0, lambda t, c: (8.0 if c.x - S.x > 24 else 0.0, 0.0))] + [Car(48.0 + 6 * k, 2.3, 0.0, 0.0, go) for k in range(3)]
    WALLS = row(-2.6) + row(4.2)
    AT, WAIT = 90.0, 80.0
elif CASE == "merge":
    CARS = [Rail(-9.0, lambda s: -3.6 * (1 - ease(26, 40, s)), lambda t, s: 14.0 if s < 25 else 9.0 if s < 33 else 0.0 if t < 12 else 9.0,
                 lambda s: 0.45 * ease(24, 30, s) * (1 - ease(34, 42, s)))]
    WALLS = row(3.2)
    AT = 90.0
elif CASE == "push":
    CARS = [Car(4.55, -1.45, 0.35, 0.0, lambda t, c: (0.0 if t < 7 else 0.6 if t < 11 else 8.0, -0.12 if c.yaw > 0 else 0.0))]
elif CASE == "round":
    LINE = [(float(i), -0.1) for i in range(-30, 12)] + [(12 + 8.5 * math.sin(k / 8.5), -0.1 - 8.5 * (1 - math.cos(k / 8.5))) for k in range(1, 14)] \
        + [(20.5, -8.7 - q) for q in range(1, 300)]
    WALLS = row(7.0, -30, 5) + [(-5.8, -3.6, 0.18), (0.5, -3.6, 0.08), (10.9, -4.9, 0.35), (11.9, -6.8, 0.26), (12.6, -7.6, 0.26), (14.2, -10.2, 0.2)]
    CARS = [Car(8.2, 1.85), Car(14.2, 0.3, -1.57), Car(14.5, -9.0, -1.57), Car(14.3, 8.0, -1.57), Car(-6.6, 0.3)]
    AT, WAIT = 26.0, 60.0
elif CASE == "narrow":
    WALLS = row(-4.6) + row(2.0) + [(-6.0, -3.6, 0.4), (-4.5, -3.6, 0.4)]
    S.yaw, S.x, S.y = 0.62, 0.3, -0.6
    clear = lambda c: not (0 < c.x - S.x < 7.5 and abs(c.y - S.y) < 2.1)
    CARS = [Car(7.3, 0.6, -0.1, 0.0, lambda t, c: (0.0 if t < 38 else 6.0, 0.35 if c.x > 14 and c.yaw < 1.5 else 0.0)),
            Car(8.0, -2.9, math.pi, 0.0, lambda t, c: (5.0 if t > 46 and clear(c) else 0.0, 0.0)), Car(14.0, -2.9, math.pi, 0.0, lambda t, c: (5.0 if t > 46.5 and clear(c) else 0.0, 0.0))]
    AT, WAIT = 40.0, 70.0
elif CASE == "fast":
    CARS = [Car(230.0, y, 1.57 if y else 0.1) for y in (-4.4, 0.0, 4.4)]
    WALLS = row(-6.5) + row(6.5)
    AT, WAIT = 999.0, 28.0                           # never past it: only not into it
elif CASE == "slows":                                # the one in front drives slowly and stops when we are near
    CARS = [Car(170.0, 0.0, 0.0, 7.0, lambda t, c: (0.0 if c.x - S.x < 48 else 7.0, 0.0))]
    WALLS = row(-3.0) + row(3.0) + row(-3.0, 300, 480) + row(3.0, 300, 480)
    AT, WAIT = 999.0, 32.0
elif CASE == "parked":
    LINE = [(float(q), 2.35) for q in range(-30, 500)]
    WALLS = [(4.8 + 0.6 * k, -0.6, 1.11) for k in range(8)] + [(2.7 + 0.6 * k, 5.0, 0.92) for k in range(7)] + [(8.1 + 0.7 * k, 4.9, 1.03) for k in range(6)] \
        + [(21.5 + 0.7 * k, 5.0, 1.18) for k in range(7)] + [(-4.9, -4.4, 0.64), (-4.3, -4.4, 0.64), (0.9, -3.6, 0.24), (1.6, -3.8, 0.29), (10.0, -4.3, 0.64), (0.8, 6.3, 0.24)]
    AT, WAIT = 30.0, 90.0
elif CASE == "wedged":
    LINE = [(float(q), 1.6) for q in range(-30, 500)]
    WALLS = row(-4.4) + row(4.3)
    CARS = [Car(5.05, -2.06, math.pi), Car(13.7, -3.0, math.pi), Car(22.0, -3.0, math.pi), Car(-3.9, 2.5, -0.2), Car(-11.3, 2.9, -0.1)]
    AT, WAIT = 25.0, 100.0
elif CASE == "queue":
    WALLS = row(-2.1, r=0.3, step=3) + row(2.1, r=0.3, step=3)
    go = lambda d: lambda t, c: (0.0 if t < 40 + d else 9.0, 0.0)
    CARS = [Car(7.5, 0.1, 0.0, 0.0, go(1.5)), Car(14.5, -0.1, 0.0, 0.0, go(0.6))]
    LIGHT = lambda t: dict(state="red" if t < 40 else "green", distance=max(-3.0, 19.0 - S.x), address=1, raw=0)
    AT, WAIT = 60.0, 65.0
TOP = [0.0]
TOUCH, NEAR, PRESS, HARD, LEGS, BACK = [], [9.0], [0.0], [0.0], [], [0.0, 0.0, 0]


def check():
    TOP[0] = max(TOP[0], S.v * 3.6)
    c, s = math.cos(S.yaw), math.sin(S.yaw)
    me = (S.x, S.y, c, s, HALF, WIDE)
    for q in CARS:
        if abs(q.x - S.x) + abs(q.y - S.y) < 14:
            g = maneuver.rect_gap(me, (q.x, q.y, math.cos(q.yaw), math.sin(q.yaw), q.half, q.wide))
            NEAR[0] = min(NEAR[0], g)
            if g < 0:
                if q.v < 0.3 or S.v > 0.5 or S.gas > 0.1:
                    along = (q.x - S.x) * c + (q.y - S.y) * s
                    if (along > 0 or S.v < 0) and (S.v > 0.3 or S.v < -0.3 or S.gas > 0.1):
                        TOUCH.append((round(Clock.t - 1000, 1), round(S.v * 3.6), round(S.x, 1), round(S.y, 1)))
                if S.gas > 0.1:
                    PRESS[0] += 0.01
    for wx, wy, r in WALLS:
        if abs(wx - S.x) < 4 and abs(wy - S.y) < 4 and maneuver.point_gap(wx, wy, S.x, S.y, c, s, HALF, WIDE) < r - 0.2 and abs(S.v) > 0.3:
            HARD[0] = max(HARD[0], abs(S.v * 3.6))
    if S.v < -0.2:
        BACK[1] += abs(S.v) * 0.01
        if not BACK[0]:
            BACK[2] += 1
    BACK[0] = S.v < -0.2


class G:
    addr = [1000, 2000, 3000, 4000]
    pid = 1

    def state(self):
        return dict(x=S.x, y=S.y, z=0, yaw=S.yaw, steer=(S.ang / RATIO, 0))

    def get(self, ad, f):
        return 2 if ad == 0x240 else (1., 1., 1., 1.) if f == "4f" else 0

    def put(self, ad, f, *v):
        if ad == 3000 + a.TARGET_PEDALS:
            S.gas, S.brake = v[0], v[1]
        if ad == 1000 + a.HANDBRAKE:
            S.hold = v[0]

    def route(self):
        i = min(range(len(LINE)), key=lambda k: math.dist(LINE[k], (S.x, S.y)))
        return [(S.x, S.y)] + LINE[i + 4:i + 400:5]

    focused = lambda self: True
    refresh = feed = close = lambda self: None


class W:
    running, last = True, b"x"
    read = lambda self: (S.ang, 0.0, 0.0)
    wake = close = renew = lambda self: None

    def force(self, p):
        S.ang = max(-450.0, min(450.0, S.ang - p * 0.06))


class Off:
    def __init__(self, *k):
        self.want, self.low = False, ""
    step = look = watch = quiet = hand_over = off = close = lambda self, *k, **q: None


class Fare(Off):
    active = aboard = MODE != "ult"
    free, look, stop, patience, ours, low = True, False, False, 80, [], ""


class Sc(Off):
    ready, legs, bumps, police, walls = True, None, [], [], WALLS

    def escape(self, x, y, yaw, base, near, things, spec, sq=False):
        self.legs = maneuver.escape(x, y, yaw, base[:120], near, [(p, q, max(.05, r - .18) if sq else r) for p, q, r in WALLS], things, spec)
        LEGS.append((round(Clock.t - 1000), [(d, round(t), round(n, 1)) for d, t, n in self.legs]))


def upd(w, now, x, y, reach=165):
    w.things, w.limits, w.signals, w.stamp = [c.thing() for c in CARS], [1], [], now
    for c, q in zip(CARS, w.things):
        if hasattr(q, "turn"):
            q.turn = c.w
    return w.things


a.time, a.Game, a.Wheel, a.Blinkers, a.BlackBox, a.Scout, a.GameFeel, a.Fares, a.NextRide = Clock, G, W, Off, Off, Sc, Off, Fare, Off
a.HERE, a.ENGAGED = os.getcwd(), "engaged_test.flag"
a.describe, a.find_pid = lambda g: dict(SPEC), lambda: 1
a.Autopilot.watch = a.Autopilot.keep_log = lambda *k: None      # threads: they would move the clock on
modes.Lanes.FILE = "lanes_test.json"
world.World.update, world.World.refresh = upd, lambda w, n: setattr(w, "stamp", n)
world.World.fresh = property(lambda w: True)
live.speed_limit = lambda g, q: 50
if LIGHT:
    live.next_light = lambda path, sigs: LIGHT(Clock.t - 1000)
    live.signals = lambda g, rows: [dict(address=1, state=LIGHT(Clock.t - 1000)["state"], raw=0)]
import citymap
citymap.load = lambda: None
maneuver.BUDGET *= float(os.environ.get("SLOW", 1))          # SLOW=0.3: as on a busy PC
p = a.Autopilot()
p.mode, p.want = dict(chill=modes.SHOWN[0], mad=modes.MAD_MAX, ult=modes.ULTIMATE)[MODE], True
real, done = p.lanes, [None]
sleep = Clock.sleep


def gone():
    i = min(range(len(LINE)), key=lambda k: math.dist(LINE[k], (S.x, S.y)))
    return i - 30


def tick(s):
    sleep(s)
    if done[0] is None and gone() >= AT:
        done[0] = round(Clock.t - 1000, 1)
    if done[0] or Clock.t - 1000 > WAIT:
        p.want = False


Clock.sleep = staticmethod(tick)
r = p.session()
if TRACE:
    for q in p.log[::4]:
        c = CARS[0] if CARS else Car(0.0, 0.0)
        print("%5.1f x%6.1f y%5.2f h%5.2f v%5.1f t%5.1f off%4.1f w%5.0f/%5.0f g%.1f b%.1f %-36s | car %.1f %.1f %.1f v%.1f" % (
            q[0] - 1000, q[1], q[2], q[3], q[4], q[5], q[6], q[7], q[8], q[10], q[11], q[12][:36], c.x, c.y, c.yaw, c.v))
print(CASE, MODE, "|", "there after %s s" % done[0] if done[0] else "NOT THERE (%s, %.0f m)" % (r, gone()),
      "| contacts", sorted({(t, v) for t, v, _, _ in TOUCH})[:3], "| pressed %.1f s" % PRESS[0], "| closest %.2f" % NEAR[0],
      "| wall %.0f" % HARD[0], "| top %.0f km/h" % TOP[0], "| backed %d times, %.1f m" % (BACK[2], BACK[1]), "| legs", LEGS[:4])
