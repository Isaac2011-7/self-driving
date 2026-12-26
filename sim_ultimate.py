"""Closed-loop test of ULTIMATE mode, no game needed.

  python sim_ultimate.py              every scenario and 60 random mixes, four processes
  python sim_ultimate.py queue r7     only those (add -t to trace)

Everything is placed in route coordinates: s metres along the route, d metres to the right of it.
"crash" is a shape overlap our car is to blame for. "rammed" is another car driving into our back,
or anything walking or driving into us while we stand still; those are reported separately.
"""
import collections
import math
import os
import multiprocessing as mp
import random
import sys
import time

from driver import Driver, resample, wrap
from modes import MODES, Pedals, Steady
from ultimate import Racer
from world import Thing

DT, W = 0.01, 3.3
HALF, WIDE, WB, RATIO = 2.56, 1.11, 3.21, 450 / 35       # the taxi
MODE = MODES[-1]._replace(name="ULTIMATE", gas=1.0, kp=0.5)
CEILING = 200 / 3.6


class Road:
    """A line with one point per metre, straight or with bends: [(at metre, radius, degrees)]."""

    def __init__(self, bends=(), length=1800):
        x, y, h = -60.0, 0.0, 0.0
        self.pts, self.hs = [], []
        for i in range(length):
            s = i - 60
            for at, radius, deg in bends:
                if at <= s < at + radius * math.radians(abs(deg)):
                    h += math.copysign(1.0 / radius, deg)
            self.pts.append((x, y))
            self.hs.append(h)
            x, y = x + math.cos(h), y + math.sin(h)

    def world(self, s, d):
        i = max(0, min(len(self.pts) - 1, int(s + 60.5)))
        e, h = s + 60 - i, self.hs[i]
        return (self.pts[i][0] + e * math.cos(h) - d * math.sin(h),
                self.pts[i][1] + e * math.sin(h) + d * math.cos(h), h)


class Car:
    person = False

    def __init__(self, s, d, kmh, way=1, brake_at=None, decel=0.0, cut=None):
        self.s, self.d, self.v, self.way = float(s), float(d), kmh / 3.6, way
        self.cruise, self.brake_at, self.decel, self.cut = self.v, brake_at, decel, cut
        self.vd, self.ahead_for = 0.0, 0.0

    def step(self, t, dt, others, us):
        if self.brake_at is not None and t >= self.brake_at:
            self.v = max(0.0, self.v - self.decel * dt)
        else:
            want, hard = self.cruise, 4.0
            if self.way > 0 and self.v > 0:
                # traffic does not drive into what is ahead of it; it notices us only after a second
                me = us is not None and 0 < us[0] - self.s < 60 and abs(us[1] - self.d) < 2.0
                self.ahead_for = self.ahead_for + dt if me else 0.0
                if self.ahead_for > 1.0:
                    want = min(want, math.sqrt(us[2] ** 2 + 2 * 3.0 * max(0.0, us[0] - self.s - 8.0)))
                for o in others:
                    if o is not self and not o.person and 0 < (o.s - self.s) < 60 and abs(o.d - self.d) < 1.9:
                        lv = o.v if o.way == self.way else 0.0
                        want = min(want, math.sqrt(lv ** 2 + 2 * 3.0 * max(0.0, o.s - self.s - 8.0)))
            self.v += max(-hard, min(2.0, (want - self.v) * 2)) * dt
        self.vd = 0.0
        if self.cut and self.cut[0] <= t < self.cut[0] + self.cut[1]:
            start, long, move = self.cut
            q = (t - start) / long
            self.vd = move * 6 * q * (1 - q) / long
        self.s += self.way * self.v * dt
        self.d += self.vd * dt

    def pose(self, road):
        x, y, h = road.world(self.s, self.d)
        yaw = math.atan2(self.vd, self.way * max(self.v, 0.1)) + h
        vs = self.way * self.v
        return x, y, yaw, vs * math.cos(h) - self.vd * math.sin(h), vs * math.sin(h) + self.vd * math.cos(h)

    half, wide = 2.4, 1.0


class Person:
    person = True
    half = wide = 0.3

    def __init__(self, s, d, vs=0.0, vd=0.0, changes=()):
        self.s, self.d, self.vs, self.vd = float(s), float(d), vs, vd
        self.changes = sorted(changes)

    def step(self, t, dt, others, us):
        while self.changes and t >= self.changes[0][0]:
            _, self.vs, self.vd = self.changes.pop(0)
        self.s += self.vs * dt
        self.d += self.vd * dt

    def pose(self, road):
        x, y, h = road.world(self.s, self.d)
        return (x, y, h, self.vs * math.cos(h) - self.vd * math.sin(h), self.vs * math.sin(h) + self.vd * math.cos(h))


def corners(x, y, yaw, hl, hw):
    c, s = math.cos(yaw), math.sin(yaw)
    return [(x + c * a * hl - s * b * hw, y + s * a * hl + c * b * hw) for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]


def overlap(p, q):
    for poly in (p, q):
        for i in range(4):
            ax, ay = poly[i - 1][1] - poly[i][1], poly[i][0] - poly[i - 1][0]
            a = [u * ax + v * ay for u, v in p]
            b = [u * ax + v * ay for u, v in q]
            if max(a) < min(b) or max(b) < min(a):
                return False
    return True


def point_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    u = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy or 1.0)))
    return math.hypot(p[0] - a[0] - u * dx, p[1] - a[1] - u * dy)


def gap_between(p, q):
    """Distance between two rectangles that do not overlap."""
    return min(min(point_segment(c, b[i - 1], b[i]) for c in a for i in range(4)) for a, b in ((p, q), (q, p)))


def circle_gap(x, y, yaw, wx, wy, r):
    c, s = math.cos(yaw), math.sin(yaw)
    a, b = (wx - x) * c + (wy - y) * s, -(wx - x) * s + (wy - y) * c
    return math.hypot(max(0.0, abs(a) - HALF), max(0.0, abs(b) - WIDE)) - r


FEET = [0, 0.0]            # changes between gas and brake, seconds
STEADY = os.environ.get('STEADY', '1') == '1'


def run(sc, trace=False):
    road = sc.get("road") or Road()
    actors = sc["actors"]
    walls = [(*road.world(s, d)[:2], r) for s, d, r in sc.get("walls", ())]
    limit = sc.get("kerb")                      # if given, ground further out than this is unknown
    roads = None
    if limit is not None:
        flat = road.pts

        def roads(px, py):
            return True if min((px - a) ** 2 + (py - b) ** 2 for a, b in flat[at_s:at_s + 320:2]) < limit ** 2 else None

    racer, d = Racer(half=HALF, width=WIDE), Driver()
    steady, last_foot = Steady(), 0
    racer.bold = sc.get("reach") is None
    FEET[:] = [0, 0.0]
    d.side, d.brake = 6.0, 6.0
    d.wheelbase, d.rear, d.ratio = WB, 1.57, RATIO
    live = sc.get("live")                       # real scenery: walls as the game would give them
    close, walls_here, fed = [], [], -9.0
    pedals = Pedals()
    x, y = road.world(0, 0)[:2]
    yaw = road.world(0, 0)[2]
    v = sc.get("v0", 40) / 3.6
    at = 60
    at_s = 60
    wheel = target = 0.0
    cap, why, path = v, "", None
    wl, pl = [0.0] * 8, [(0.0, 0.0)] * 10
    r = dict(crash=None, rammed=None, clear=99.0, person=99.0, top=0.0, took=[], whys=collections.Counter(),
             maxd=0.0, lat=0.0, jump=0.0, done=None, stopped=0.0, rev=0, obj=99.0, passes=[], same=True, steady=0.0)
    reach = sc.get("reach")
    side, extreme = 0, 0.0                      # for counting steering reversals
    before = {}
    r["jumps"] = 0
    hist = collections.deque(maxlen=100)        # our d over the last second
    car_s, car_d = 0.0, 0.0
    seconds, goal = sc.get("seconds", 20.0), sc.get("goal")
    for n in range(int(seconds / DT)):
        t = n * DT
        if n % 10 == 0:
            at = min(range(max(0, at - 5), min(at + 40, len(road.pts))), key=lambda i: math.dist(road.pts[i], (x, y)))
            at_s = max(0, at - 10)
            base = road.pts[at - 6:at + 254]
            near = 6
            things = []
            for a in actors:
                px, py, pyaw, vx, vy = a.pose(road)
                if (px - x) ** 2 + (py - y) ** 2 < 165 ** 2:
                    things.append(Thing("person" if a.person else "car", px, py, pyaw, vx, vy, a.half, a.wide))
            if t - fed >= 0.5:                   # a new list twice a second, as live
                fed = t
                close = live(x, y) if live else [w for w in walls if (w[0] - x) ** 2 + (w[1] - y) ** 2 < 170 ** 2]
                walls_here = [w for w in close if (w[0] - x) ** 2 + (w[1] - y) ** 2 < 25 ** 2]
            t0 = time.perf_counter()
            new, cap, why = racer.plan(t, base, near, x, y, yaw, v, things, close, roads, reach)
            if list(new) != list(base):
                r["same"] = False
            if STEADY:
                cap = steady.step(t, cap, v)
            r["took"].append(time.perf_counter() - t0)
            r["whys"][why.split(",")[0]] += 1
            if path:                             # how far the line moved, 6 m ahead of the car
                for ahead in (6, 15, 24):
                    p = new[min(near + ahead, len(new) - 1)]
                    moved = min(point_segment(p, path[i], path[i + 1]) for i in range(len(path) - 1))
                    r["jump"] = max(r["jump"], moved)
                    r["jumps"] += moved > 0.3
            path = new
            d.base = d.path = path
        if n % 2 == 0:
            wheel, target = d.plan(x, y, yaw, v, cap)
            # a reversal: the wanted wheel turns back by more than 4 degrees
            if side >= 0 and wheel < extreme - 4.0:
                r["rev"] += side > 0
                side, extreme = -1, wheel
            elif side <= 0 and wheel > extreme + 4.0:
                r["rev"] += side < 0
                side, extreme = 1, wheel
            elif (side > 0 and wheel > extreme) or (side < 0 and wheel < extreme):
                extreme = wheel
        angle = d.smooth(wheel, DT)[0]
        gas, brake, hold = pedals.step(v, min(target, cap), CEILING, MODE, DT)
        foot = 1 if gas > 0.3 else -1 if brake > 0.15 else 0
        if foot:
            FEET[0] += last_foot not in (0, foot)
            last_foot = foot
        FEET[1] += DT
        wl.append(angle)
        pl.append((gas, brake))
        tyre = math.radians(max(-35, min(35, wl.pop(0) / RATIO)))
        g, b = pl.pop(0)
        v = max(0.0, v + (5.7 * g - min(15.5, 20 * b) - 0.25 - 0.0006 * v * v) * DT)
        if hold:
            v = max(0.0, v - 3 * DT)
        rate = v / WB * math.tan(tyre)
        yaw = wrap(yaw + rate * DT)
        x += v * math.cos(yaw) * DT
        y += v * math.sin(yaw) * DT
        r["lat"] = max(r["lat"], abs(v * rate))
        r["top"] = max(r["top"], v * 3.6)
        # our place along the road
        i = min(range(max(0, at - 3), min(at + 12, len(road.pts))), key=lambda i: (road.pts[i][0] - x) ** 2 + (road.pts[i][1] - y) ** 2)
        h = road.hs[i]
        dx, dy = x - road.pts[i][0], y - road.pts[i][1]
        car_s, car_d = i - 60 + dx * math.cos(h) + dy * math.sin(h), -dx * math.sin(h) + dy * math.cos(h)
        hist.append(car_d)
        r["maxd"] = max(r["maxd"], abs(car_d))
        for a in actors:
            a.step(t, DT, actors, (car_s, car_d, v))
        me = None
        for k, a in enumerate(actors):
            if not a.person:                     # how fast and how close we go by
                now = a.s - car_s
                if before.get(k, -1) > 0 >= now and abs(a.d - car_d) < 4.5:
                    r["passes"].append((round(v * 3.6), round(abs(a.d - car_d) - WIDE - a.wide, 2), a.way, round(a.v * 3.6)))
                before[k] = now
            if abs(a.s - car_s) > 9 or abs(a.d - car_d) > 7:
                continue
            px, py, pyaw, _, _ = a.pose(road)
            me = me or corners(x, y, yaw, HALF, WIDE)
            other = corners(px, py, pyaw, a.half, a.wide)
            if overlap(me, other):
                # how the other one lies from us
                rel = (px - x) * math.cos(yaw) + (py - y) * math.sin(yaw)
                behind = not a.person and a.way > 0 and rel < -3.0 and a.v > v and abs(car_d - hist[0]) < 0.8
                info = (round(t, 2), "person" if a.person else "car", k, "us %.0f km/h" % (v * 3.6),
                        "at s%.0f d%.1f" % (car_s, car_d), "it d%.1f" % a.d)
                # A person walking into us while we stand is theirs; a car is only if it came from behind.
                if behind or (a.person and v < 0.3) or (not a.person and v < 0.3 and a.way > 0 and rel < -3.0):
                    r["rammed"] = r["rammed"] or info
                else:
                    r["crash"] = r["crash"] or info
            elif n % 3 == 0:
                q = gap_between(me, other)
                if a.person:
                    if v > 0.5:
                        r["person"] = min(r["person"], q)
                elif v > 0.5:
                    r["clear"] = min(r["clear"], q)
        for wx, wy, wr in walls_here:
            if (wx - x) ** 2 + (wy - y) ** 2 < 36:
                q = circle_gap(x, y, yaw, wx, wy, wr)
                if live:                         # real circles stick out 0.1 to 0.35 m past the thing
                    r["circle"] = min(r.get("circle", 99.0), q)
                    q += 0.1
                r["clear"] = min(r["clear"], q)
                r["obj"] = min(r["obj"], q - (0.1 if live else 0.0))
                if q <= 0 and not r["crash"]:
                    r["crash"] = (round(t, 2), "scenery", "us %.0f km/h" % (v * 3.6), "s%.0f d%.1f" % (car_s, car_d))
        if goal and r["done"] is None and car_s >= goal:
            r["done"] = t
        if v < 0.2:
            r["stopped"] += DT
        if trace and n % 25 == 0:
            near_ = sorted((a for a in actors if -12 < a.s - car_s < 60), key=lambda a: a.s)[:6]
            print(f"t{t:5.1f} s{car_s:6.1f} d{car_d:5.1f} v{v * 3.6:4.0f} cap{cap * 3.6:4.0f} tg{target * 3.6:4.0f} "
                  f"{why:18} {'' if racer.info['full'] else 'PART '}{'TIGHT ' if racer.info['tight'] else ''}"
                  + " ".join(f"[{'P' if a.person else ''}{a.s - car_s:.0f},{a.d:.1f}]" for a in near_))
        if live and r["done"] is not None:
            break
        if trace and (r["crash"] or r["rammed"]):
            break
        if r["crash"]:
            break
    r["s"], r["secs"], r["end_v"] = car_s, (n + 1) * DT, v * 3.6
    r["avg"] = car_s / r["secs"] * 3.6
    r["feet"] = 60 * FEET[0] / max(1.0, FEET[1])
    return r


# ---- scenarios ------------------------------------------------------------------------------

def poles(d, start, end, step, r=0.2):
    return [(s, d, r) for s in range(start, end, step)]


def walls_both(d, start, end):
    return [(s / 1.0, q, 0.6) for s in range(start, end) for q in (-d, d)]


def slow():
    return dict(actors=[Car(45, 0, 25)])


def queue():
    """Stopped cars across both lanes; the sidewalk is free."""
    return dict(actors=[Car(70, 0, 0), Car(70, -W, 0, -1), Car(76, 0, 0), Car(76, -W, 0, -1)], seconds=16, goal=110)


def blocked():
    """The same with walls on both sides: the only right answer is to stop."""
    return dict(actors=[Car(70, 0, 0), Car(70, -W, 0), Car(70.5, W, 0)], walls=walls_both(5.6, 40, 100), seconds=14)


def oncoming():
    return dict(actors=[Car(35, 0, 25), Car(48, 0, 25), Car(140, -W, 50, -1), Car(175, -W, 50, -1), Car(260, -W, 60, -1)],
                walls=poles(5.8, 0, 500, 6, 0.4) + poles(-7.0, 0, 500, 6, 0.4), seconds=22)


def weave():
    a = [Car(30, 0, 30), Car(55, W, 20), Car(70, 0, 45), Car(95, 0, 15), Car(115, W, 35), Car(135, 0, 25),
         Car(170, W, 0), Car(90, -W, 40, -1), Car(150, -W, 30, -1), Car(230, -W, 55, -1), Car(300, -W, 45, -1),
         Car(200, 0, 40), Car(245, W, 30)]
    return dict(actors=a, seconds=24, v0=50)


def brake():
    return dict(actors=[Car(28, 0, 60, brake_at=3.0, decel=8.0), Car(30, W, 60, brake_at=3.4, decel=8.0),
                        Car(26, -W, 60, brake_at=3.2, decel=8.0)], walls=walls_both(6.4, 0, 250), v0=60, seconds=14)


def cutin():
    return dict(actors=[Car(16, W, 45, cut=(2.0, 1.4, -W)), Car(60, -W, 50, cut=(4.0, 1.5, W)),
                        Car(110, 0, 40, cut=(6.0, 1.2, -W))], v0=70, seconds=16)


def stand():
    return dict(actors=[Person(60, 0.3), Person(130, -0.5), Person(131, 2.6)], seconds=14, goal=170, v0=50)


def walkers():
    a = [Person(55, -8, vd=1.4), Person(80, 7, vd=-1.3, changes=[(3.5, 0, 1.3)]),
         Person(100, -2, changes=[(3.0, 0, 1.5), (5.5, 0, -1.2)]), Person(130, 5, vs=-1.2),
         Person(150, -6, vd=1.6, changes=[(6.0, 0, 0), (8.0, 0, -1.6)]), Person(180, 1, vs=1.0, changes=[(9, 0, 1.4)])]
    return dict(actors=a, seconds=22, v0=50)


def crowd():
    """Stopped traffic, and people all over the right-hand sidewalk."""
    a = [Car(70, 0, 0), Car(77, 0, 0), Car(72, -W, 0)]
    a += [Person(s, 5.0 + (s % 3) * 0.5) for s in range(55, 100, 4)]
    return dict(actors=a, seconds=25, goal=115)


def polewalk():
    """Stopped queue; the way round is a sidewalk with poles on it."""
    a = [Car(70, 0, 0), Car(70, -W, 0), Car(77, 0, 0), Car(77, -W, 0)]
    return dict(actors=a, walls=poles(6.8, 30, 130, 5) + poles(-5.3, 30, 130, 3, 0.4), seconds=18, goal=110)


def bends():
    road = Road([(50, 40, 90), (160, 60, -90), (300, 30, 60)])
    return dict(road=road, actors=[Car(60, 0, 25), Car(150, -W, 35, -1), Car(190, 0, 0), Car(320, 0, 30)],
                seconds=24, v0=50, kerb=7.5)


def parked():
    a = [Car(s, 3.1, 0) for s in range(30, 300, 9)] + [Car(s, -5.6, 0) for s in range(34, 300, 11)]
    a += [Car(40, 0, 30), Car(200, -2.2, 35, -1), Car(150, 0.8, 0)]
    return dict(actors=a, kerb=4.5, walls=walls_both(8.0, 0, 320), seconds=22)


def open_road():
    return dict(actors=[], road=Road([(250, 80, 45)]), seconds=14, v0=50)


class CityRoad(Road):
    def __init__(self, points):
        self.pts = resample(points, 1.0, 1e9)
        n = len(self.pts)
        self.hs = []
        for i in range(n):
            a, b = self.pts[max(0, i - 2)], self.pts[min(n - 1, i + 2)]
            h = math.atan2(b[1] - a[1], b[0] - a[0])
            if self.hs:
                h = self.hs[-1] + wrap(h - self.hs[-1])
            self.hs.append(h)


def city(start, length, traffic, seconds, seed=1):
    """A stretch of a real route with the real walls, and traffic placed where it fits."""
    import scenery
    route = resample(scenery.fastest((4817.5, -5258.1), (4840.8, -4022.9), 0.81), 1.0, 1e9)
    # Road.world counts s from 60 m into the line
    road = CityRoad(route[start:start + length + 320])

    level = [scenery.ground(*road.world(0, 0)[:2], None, 1)[0]]

    def live(x, y):
        near = scenery.ground(x, y, level[0], 1)        # our deck, not the one underneath
        if near:
            level[0] = near[0]
        return scenery.walls_near(x, y, 170, level[0])

    g = random.Random(seed)
    actors = []

    def room(a, b, d, half=2.4, wide=1.0):
        for s in range(int(a), int(b) + 1, 3):
            x, y, h = road.world(s, d)
            c, q = math.cos(h), math.sin(h)
            for wx, wy, r in scenery.walls_near(x, y, 4):
                u, v = (wx - x) * c + (wy - y) * q, (wy - y) * c - (wx - x) * q
                if math.hypot(max(0, abs(u) - half), max(0, abs(v) - wide)) < r:
                    return False
        return True

    if traffic:
        s = 30.0
        while s < length - 80:
            what = g.random()
            if what < 0.45 and room(s, s + 90, 0.0):
                actors.append(Car(s, 0, g.uniform(15, 30)))
            elif what < 0.75 and room(s - 60, s, -3.3):
                actors.append(Car(s, -3.3, g.uniform(20, 35), -1))
            elif room(s, s, 2.0):
                actors.append(Car(s, 2.0, 0))       # double parked
            s += g.uniform(45, 90)
    return dict(road=road, actors=actors, live=live, goal=length - 90, seconds=seconds, v0=30, walls=())


def random_mix(seed):
    g = random.Random(seed)
    bends_ = [(g.uniform(60, 250), g.uniform(45, 120), g.choice((-1, 1)) * g.uniform(30, 90))] if g.random() < 0.4 else []
    actors = []
    for d, way in ((0.0, 1), (W, 1), (-W, -1)):
        s = g.uniform(28, 70)
        for _ in range(g.randint(1, 5)):
            kmh = 0 if g.random() < 0.12 else g.uniform(15, 55)
            kw = {}
            if kmh and way > 0:
                q = g.random()
                if q < 0.12:
                    kw = dict(brake_at=g.uniform(2, 12), decel=g.uniform(3, 7.5))
                elif q < 0.24:
                    kw = dict(cut=(g.uniform(2, 12), g.uniform(1.5, 2.5), -W if d > 0 else g.choice((-W, W))))
            if way < 0 and s < 60:
                s += 60
            actors.append(Car(s, d, kmh, way, **kw))
            s += g.uniform(14, 55)
    for _ in range(g.randint(0, 4)):
        s = g.uniform(50, 260)
        side = g.choice((-1, 1))
        if g.random() < 0.5:                 # crossing, perhaps with a change of mind
            p = Person(s, side * g.uniform(6, 9), vd=-side * g.uniform(0.8, 1.6))
            if g.random() < 0.4:
                p.changes = [(g.uniform(2, 9), 0.0, side * g.uniform(0, 1.4))]
        else:
            p = Person(s, side * g.uniform(4.2, 6.5), vs=g.uniform(-1.2, 1.2))
        actors.append(p)
    w = [(g.uniform(30, 350), g.choice((-1, 1)) * g.uniform(5.6, 7.0), g.uniform(0.15, 0.6)) for _ in range(g.randint(0, 25))]
    return dict(actors=actors, walls=w, road=Road(bends_), v0=g.uniform(20, 55), seconds=18,
                kerb=g.choice((None, 7.5)))


def empty():
    """Nothing at all: the path must be the base line itself."""
    return dict(actors=[], road=Road([(150, 120, 30), (320, 90, -45)]), seconds=30, v0=40, quiet=True)


def things_at(kind, reach=None):
    """Street furniture beside and in the lane, 0.3 to 2.5 m off its middle, alternating sides."""
    w = []
    for i, off in enumerate((2.5, 2.1, 1.7, 1.3, 0.9, 0.3, 1.5, 0.6)):
        s, d = 45 + 38 * i, off if i % 2 == 0 else -off
        if kind == "bins":
            w.append((s, d, 0.3))
        elif kind == "chairs":
            w += [(s + a, d + b, 0.22) for a in (0, 0.6) for b in (0, 0.4 if d > 0 else -0.4)]
        else:
            w.append((s, d, 0.12))
    return dict(actors=[], walls=w, seconds=45, goal=340, v0=40, reach=reach)


def fast_pass():
    """Cars standing half in the lane and slow ones to get by."""
    return dict(actors=[Car(60, 2.3, 0), Car(100, 0, 20), Car(180, 2.0, 0), Car(230, -W, 0, -1), Car(260, 0, 30)],
                seconds=25, v0=60)


def kerb_reach():
    """A lawful mode: only small dodges, and the lane itself when nothing is in the way."""
    return dict(actors=[Car(70, 2.4, 0), Car(150, 2.1, 0), Car(200, -3.3, 30, -1)], walls=[(110, 1.6, 0.3), (240, -1.5, 0.25)],
                seconds=35, goal=280, v0=40, reach=1.6)


SCEN = dict(empty=empty, bins=lambda: things_at("bins"), chairs=lambda: things_at("chairs"),
            poles=lambda: things_at("poles"), bins16=lambda: things_at("bins", 1.6), poles16=lambda: things_at("poles", 1.6),
            empty16=lambda: dict(empty(), reach=1.6), fastpass=fast_pass, reach16=kerb_reach, open=open_road, slow=slow, queue=queue, blocked=blocked, oncoming=oncoming, weave=weave, brake=brake,
            cutin=cutin, stand=stand, walkers=walkers, crowd=crowd, polewalk=polewalk, bends=bends, parked=parked,
            city1=lambda: city(0, 420, False, 45), city2=lambda: city(0, 420, True, 55),
            city3=lambda: city(380, 500, True, 65, 2), city4=lambda: city(820, 560, True, 75, 3))
SEEDS = 60


def build(name):
    return SCEN[name]() if name in SCEN else random_mix(int(name[1:]))


def job(name):
    sc = build(name)
    r = run(sc)
    notes = []
    if name == "blocked" and (r["end_v"] > 1 or r["s"] > 66):
        notes.append("did not stop behind it")
    if sc.get("goal") and r["done"] is None:
        notes.append("did not get through (s %.0f)" % r["s"])
    r["name"], r["notes"] = name, notes
    return r


def line(r):
    took = sorted(r["took"])
    state = "CRASH %s" % (r["crash"],) if r["crash"] else "; ".join(r["notes"]) or "ok"
    if r["rammed"]:
        state += "  [rammed %s]" % (r["rammed"],)
    extra = f" jumps>0.3 {r['jumps']:3} rev/min {60 * r['rev'] / r['secs']:4.1f} obj {r['obj']:5.2f} feet {r['feet']:4.1f}"
    if r["name"] in ("empty", "empty16"):
        extra += " path=base " + ("yes" if r["same"] else "NO")
    if r["name"] == "fastpass":
        extra += f" passes(kmh,gap,way,theirs) {r['passes']}"
    return extra and (f"{r['name']:9} {state:34} clear {r['clear']:5.2f} person {r['person']:5.2f}  avg {r['avg']:4.0f} "
            f"top {r['top']:4.0f} km/h  d<{r['maxd']:4.1f} lat {r['lat']:4.1f} jump {r['jump']:.2f} stop {r['stopped']:4.1f}s "
            f"plan {1000 * sum(took) / len(took):4.1f}/{1000 * took[int(len(took) * .95)]:4.1f}/{1000 * took[-1]:4.1f} ms" + extra)


if __name__ == "__main__":
    args = sys.argv[1:]
    trace = "-t" in args
    names = [a for a in args if a in SCEN or (a[0] == "r" and a[1:].isdigit())]
    names = names or list(SCEN) + [f"r{i}" for i in range(SEEDS)]
    if trace:
        for n in names:
            r = run(build(n), trace=True)
            r["name"], r["notes"] = n, []
            print(line(r))
        sys.exit()
    t0 = time.time()
    out = []
    with mp.Pool(min(4, len(names))) as pool:
        for r in pool.imap(job, names):
            out.append(r)
            print(line(r), flush=True)
    took = sorted(q for r in out for q in r["took"])
    print(f"\n{len(out)} runs in {time.time() - t0:.0f} s: {sum(bool(r['crash']) for r in out)} crashes "
          f"({' '.join(r['name'] for r in out if r['crash'])}), {sum(bool(r['rammed']) for r in out)} rammed, "
          f"{sum(bool(r['notes']) for r in out)} with other problems; average {sum(r['avg'] for r in out) / len(out):.0f} km/h; "
          f"plan mean {1000 * sum(took) / len(took):.1f} ms, 99% {1000 * took[int(len(took) * .99)]:.1f}, "
          f"worst {1000 * took[-1]:.1f}")
    sys.exit(1 if any(r["crash"] for r in out) else 0)
