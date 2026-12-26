"""Traffic scenarios for the driving helper, no game needed.

  python sim_traffic.py              all scenarios, modes 0..3, four processes at once
  python sim_traffic.py a b2 [-m 3]  only those
"""
import math
import multiprocessing as mp
import os
import sys

from driver import Driver, WHEEL_PER_TYRE, WHEELBASE, resample, wrap
from modes import MODES, Lanes, LaneKeeper, Pedals, UNDER
from world import Thing, required, safe_speed

KMH = float(os.environ.get("KMH", 70))          # KMH=120: Mad Max with no speed limit
LIMIT, DT, W = KMH / 3.6, 0.01, 3.3
LEFT = -W                      # y grows to the right


def straight_route():
    return [(float(i), 0.0) for i in range(-60, 3000)]


def bend_route(at, radius=60.0):
    pts = [(float(i), 0.0) for i in range(-60, int(at))]
    n = int(radius * math.pi / 2)
    for k in range(n):
        a = k / radius
        pts.append((at + radius * math.sin(a), radius * (1 - math.cos(a))))
    x, y = pts[-1]
    pts += [(x, y + i) for i in range(1, 600)]
    return pts


class Walker:
    """Someone on foot, walking across the road or standing in it. Only seen from `seen` metres."""
    half, wide = 0.3, 0.3

    def __init__(self, x, y, vy, go=0.0):
        self.x, self.y, self.v, self.vy, self.go, self.yaw, self.way = x, y, 0.0, vy, go, 1.57, 1
        self.now = 0.0

    def step(self, t, dt):
        self.now = self.vy if t >= self.go else 0.0
        self.y += self.now * dt

    def thing(self):
        return Thing("person", self.x, self.y, self.yaw, 0.0, self.now, 0.3, 0.3)


class Crosser(Walker):
    """A car crossing our road at a junction, as when we run a red light."""
    half, wide = 2.4, 1.0

    def __init__(self, x, y, kmh, go=0.0):
        super().__init__(x, y, kmh / 3.6, go)
        self.yaw = math.copysign(math.pi / 2, kmh)

    def thing(self):
        return Thing("car", self.x, self.y, self.yaw, 0.0, self.now, 2.4, 1.0)


class Car:
    def __init__(self, x, y, v, way=1, brake_at=None, decel=0.0, cut=None):
        self.x, self.y, self.v, self.way = x, y, v / 3.6, way
        self.brake_at, self.decel, self.cut = brake_at, decel, cut
        self.vy, self.yaw = 0.0, 0.0 if way > 0 else math.pi

    def step(self, t, dt):
        if self.brake_at is not None and t >= self.brake_at:
            self.v = max(0.0, self.v - self.decel * dt)
        self.vy = 0.0
        if self.cut and self.cut[0] <= t < self.cut[0] + self.cut[1]:
            start, long, move = self.cut
            q = (t - start) / long
            self.vy = move * 6 * q * (1 - q) / long
        self.x += self.way * self.v * dt
        self.y += self.vy * dt
        self.yaw = math.atan2(self.vy, self.way * max(self.v, 0.1))

    def thing(self):
        return Thing("car", self.x, self.y, self.yaw, self.way * self.v, self.vy, 2.4, 1.0)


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


def prefill(lanes, y, way, x0=-60, x1=1500):
    for x in range(x0, x1):
        for _ in range(3):
            lanes.watch([Thing("car", x, y, 0.0 if way > 0 else math.pi, way * 10.0, 0.0)])


def run(cars, mode, v0=None, seconds=30.0, left=1, route=None, move_line=False, trace=False, swing=None):
    full = route or straight_route()
    lanes = Lanes(load=False)
    keeper = LaneKeeper(lanes)
    d = Driver(keeper=keeper)
    d.side, d.brake = mode.side, mode.brake
    if left:                                  # left: 1 same way, -1 oncoming, 0 never seen
        prefill(lanes, LEFT, left)
    prefill(lanes, 0.0, 1)
    pedals = Pedals()
    x = y = yaw = 0.0
    v = (LIMIT - UNDER) * mode.share if v0 is None else v0 / 3.6
    wheel = target = cap = 0.0
    want = (LIMIT - UNDER) * mode.share
    wl, pl = [0.0] * 8, [(0.0, 0.0)] * 10        # steering and pedal lag
    cap = want
    at, need = 0, 0.0
    r = dict(crash=None, gap=99.0, side=99.0, top=0.0, low=99.0, lat=0.0, rate=0.0, miny=0.0, maxy=0.0,
             x=0.0, changes=[], notes=[], back_at=None, back_x=None, out=False, jump=None, bend_y=None, end_v=0.0)
    moved = None
    weaver = None
    if os.environ.get("STYLE") and mode.name == "ULTIMATE":       # STYLE=1: as autopilot.py drives it with nobody aboard
        import style
        weaver = style.Weaver(dict(half=2.35, width=0.95))
        d.racing = True
    for n in range(int(seconds / DT)):
        t = n * DT
        things = [c.thing() for c in cars]
        if n % 10 == 0:
            at = min(range(at, min(at + 40, len(full))), key=lambda i: math.dist(full[i], (x, y)))
            line = full[at + 4:at + 300:5]
            if move_line and moved is None and y < -0.45 * W:
                moved = t
            if moved is not None:
                line = [(a, b - W) for a, b in line]      # the game's line is now the left lane
            before = keeper.offset()
            d.set_route([(x, y)] + line, x, y)
            near = d.nearest(x, y)
            lanes.watch(things)

            def safe(p):
                return safe_speed(p, near, v, things, mode.brake * 0.9, mode.gap, mode.headway, mode.name == "ULTIMATE")[0]

            cap, lead, gap = safe_speed(d.path, near, v, things, mode.brake * 0.9, mode.gap, mode.headway, mode.name == "ULTIMATE")
            need = required(v, lead, gap, yaw) if cap < v + 0.5 else 0.0
            old = keeper.b, keeper.p, keeper.length
            if weaver:
                d.path, cap, why, lead, gap = weaver.plan(t, d.base, near, x, y, yaw, v, things, [], None, want + 8.0)
                cap, why, lead, gap = weaver.guard(d.path, near, v, things, d.base, mode, cap, why, lead, gap, t)
                people = [q for q in things if q.kind == "person"]
                if people:
                    cap = min(cap, safe_speed(d.path, near, v, people, mode.brake * 0.9, mode.gap, mode.headway, True)[0])
                need = None
                keeper.note = weaver.why
                if weaver.why == "weaving" and abs(weaver.prev_end - weaver.told) > 1.5:
                    weaver.told = weaver.prev_end
                    r["changes"].append((round(t, 1), "overtaking" if abs(weaver.prev_end) > 1.5 else "back to the GPS lane",
                                         round(weaver.prev_end, 1)))
            else:
                keeper.decide(d.base, near, x, y, v, things, min(cap, want), lead if cap < want else None, want, None,
                              mode, safe)
            if keeper.note in ("overtaking", "back to the GPS lane"):
                r["changes"].append((round(t, 1), keeper.note, keeper.b))
            d.reshape(x, y)
        if n % 2 == 0:
            wheel, target = d.plan(x, y, yaw, v, min(want, cap, keeper.cap))
        angle = d.smooth(wheel, DT)[0]
        gas, brake, hold = pedals.step(v, target, LIMIT, mode, DT, need)
        keeper.p += v * DT
        wl.append(angle)
        pl.append((gas, brake))
        tyre = math.radians(max(-38, min(38, wl.pop(0) / WHEEL_PER_TYRE)))
        g, b = pl.pop(0)
        v = max(0.0, v + (5.7 * g - min(15.5, 20 * b) - 0.25 - 0.0006 * v * v) * DT)
        if hold:
            v = max(0.0, v - 3 * DT)
        rate = v / WHEELBASE * math.tan(tyre)
        yaw = wrap(yaw + rate * DT)
        x += v * math.cos(yaw) * DT
        y += v * math.sin(yaw) * DT
        if swing and y < -swing[0]:              # the car in front reacts once we have begun to move over
            if swing[1] == "brake" and cars[0].brake_at is None:
                cars[0].brake_at, cars[0].decel = t, 6.0
            elif swing[1] == "left" and cars[0].cut is None:
                cars[0].cut = (t, 1.8, -W)
        for c in cars:
            c.step(t, DT)
        me = corners(x, y, yaw, 2.35, 0.95)
        for k, c in enumerate(cars):
            dx, dy = abs(c.x - x), abs(c.y - y)
            long, broad = 2.35 + getattr(c, "half", 2.4), 0.95 + getattr(c, "wide", 1.0)
            if dy < broad - 0.05:
                r["gap"] = min(r["gap"], dx - long)
            if dx < long:
                r["side"] = min(r["side"], dy - broad)
            if r["crash"] is None and dx < 8 and overlap(me, corners(c.x, c.y, c.yaw, getattr(c, "half", 2.4), getattr(c, "wide", 1.0))):
                r["crash"] = (round(t, 2), k, round(v * 3.6), round(c.v * 3.6), round(x - c.x, 1), round(y - c.y, 1))
        r["top"], r["low"] = max(r["top"], v * 3.6), min(r["low"], v * 3.6)
        r["lat"] = max(r["lat"], abs(v * rate))
        r["miny"], r["maxy"] = min(r["miny"], y), max(r["maxy"], y)
        if not route:
            if y < -1.6:
                r["out"] = True
                r["back_at"] = None
            elif r["out"] and r["back_at"] is None and abs(y) < 0.4 and not move_line:
                r["back_at"], r["back_x"] = round(t, 1), round(x)
        elif r["bend_y"] is None and x >= route.bend:
            r["bend_y"] = round(y, 2)
        if moved is not None and t - moved < 3.0:
            r["rate"] = max(r["rate"], abs(v * rate))
        if trace and n % 50 == 0:
            print(f"  t{t:5.1f} x{x:6.1f} y{y:5.2f} v{v * 3.6:4.0f} tg{target * 3.6:4.0f} cap{cap * 3.6:5.0f} "
                  f"{keeper.note:20} " + " ".join(f"[{c.x - x:.0f},{c.y:.1f},{c.v * 3.6:.0f}]" for c in cars))
    r["x"], r["end_v"], r["end_y"] = x, v * 3.6, y
    r["moved"] = moved
    return r


class Route(list):
    bend = None


SLOW = lambda: Car(40, 0, 30)
SCEN = {
    "a": dict(cars=lambda: [SLOW()]),
    "b1": dict(cars=lambda: [SLOW(), Car(-15, LEFT, 65)]),
    "b2": dict(cars=lambda: [SLOW(), Car(-30, LEFT, 65)]),
    "b3": dict(cars=lambda: [SLOW(), Car(-50, LEFT, 65)]),
    "b4": dict(cars=lambda: [SLOW(), Car(-80, LEFT, 65)]),
    "c": dict(cars=lambda: [SLOW(), Car(500, LEFT, 40, -1)], left=-1),
    "d": dict(cars=lambda: [SLOW()], left=0),
    "e": dict(cars=lambda: [Car(30, 0, 65, brake_at=8.0, decel=6.0)], v0=65, left=0, seconds=20),
    "e2": dict(cars=lambda: [Car(30, 0, 65, brake_at=8.0, decel=6.0)], v0=65, seconds=20),
    "e3": dict(cars=lambda: [Car(22, 0, 65, brake_at=8.0, decel=6.0)], v0=65, seconds=20),
    "e4": dict(cars=lambda: [Car(45, 0, 65, brake_at=8.0, decel=6.0)], v0=65, seconds=20),
    "m1": dict(cars=lambda: [Car(30, 0, 45)], swing=(0.3, "brake"), seconds=20),
    "m2": dict(cars=lambda: [Car(30, 0, 45)], swing=(1.0, "brake"), seconds=20),
    "m3": dict(cars=lambda: [Car(18, 0, 55)], v0=65, swing=(0.3, "brake"), seconds=20),
    "m4": dict(cars=lambda: [Car(30, 0, 45)], swing=(0.4, "left"), seconds=20),
    "p": dict(cars=lambda: [Car(90, 0, 0)]),
    "f": dict(cars=lambda: [Car(13.75 - 8.0, LEFT, 40, cut=(3.0, 1.2, W))], left=0, seconds=15, cut=True),
    "g": dict(cars=lambda: [SLOW()], bend=180),
    "g2": dict(cars=lambda: [Car(30, 0, 30)], bend=260),
    "g3": dict(cars=lambda: [Car(30, 0, 30)], bend=340),
    "h": dict(cars=lambda: [SLOW()], move_line=True),
    # people: crossing from the right and left, stepping out, dawdling, standing, two at once
    "w1": dict(cars=lambda: [Walker(70, 6.0, -1.4)], seconds=15),
    "w2": dict(cars=lambda: [Walker(90, -7.0, 1.4)], seconds=15),
    "w3": dict(cars=lambda: [Walker(80, 4.0, -1.0, go=1.5)], seconds=18),
    "w4": dict(cars=lambda: [Walker(110, 0.5, 0.0)], left=0, seconds=12),
    "w5": dict(cars=lambda: [Walker(95, 5.0, -0.7), Walker(97, -5.0, 1.5)], seconds=20),
    "w6": dict(cars=lambda: [Walker(120, 7.0, -1.8), Walker(120, 9.0, -1.8)], seconds=18),
    "w7": dict(cars=lambda: [Walker(45, 5.0, -1.4)], v0=45, seconds=14),
    # cars crossing at a junction: one that would hit us, from the left, a stream, one that starts late
    "x1": dict(cars=lambda: [Crosser(120, 62.0, -40)], seconds=15),
    "x2": dict(cars=lambda: [Crosser(140, -80.0, 45)], seconds=15),
    "x3": dict(cars=lambda: [Crosser(130, 40.0 + 18 * k, -40) for k in range(6)], seconds=22),
    "x4": dict(cars=lambda: [Crosser(110, 9.0, -30, go=3.0)], seconds=16),
    "x5": dict(cars=lambda: [Crosser(150, 70.0 + 25 * k, -45) for k in range(3)] + [Crosser(154, -75.0 - 25 * k, 45) for k in range(3)], seconds=22),
    # oncoming traffic while there is a slow car to pass
    "o1": dict(cars=lambda: [SLOW(), Car(150, LEFT, 50, -1)], left=-1),
    "o2": dict(cars=lambda: [SLOW(), Car(260, LEFT, 50, -1)], left=-1),
    "o3": dict(cars=lambda: [SLOW(), Car(340, LEFT, 60, -1), Car(420, LEFT, 60, -1)], left=-1),
    "o4": dict(cars=lambda: [Car(30, 0, 45), Car(45, 0, 45), Car(420, LEFT, 60, -1)], left=-1),
    # oncoming cars that turn up while we are out there, and a gap to use between them
    "o5": dict(cars=lambda: [SLOW(), Car(200, LEFT, 50, -1), Car(330, LEFT, 50, -1), Car(460, LEFT, 50, -1)], left=-1),
    "o6": dict(cars=lambda: [Car(35, 0, 40), Car(52, 0, 40), Car(69, 0, 40), Car(500, LEFT, 70, -1)], left=-1),
    "o7": dict(cars=lambda: [Car(60, 0, 0), Car(300, LEFT, 50, -1), Car(340, LEFT, 50, -1)], left=-1),
    # three slow cars to weave through
    "v1": dict(cars=lambda: [SLOW(), Car(75, LEFT, 35), Car(110, 0, 32), Car(140, LEFT, 30)]),
    # met at full speed, first seen at the edge of sight
    "q1": dict(cars=lambda: [Car(175, 0, 0)], left=0),
    "q2": dict(cars=lambda: [Car(175, 0, 30)], left=0),
    "q3": dict(cars=lambda: [Car(175, 0, 0), Car(172, LEFT, 0)]),
    "q4": dict(cars=lambda: [Car(175, 0, 40), Car(190, LEFT, 45)]),
    "q5": dict(cars=lambda: [Car(175, 0, 50, brake_at=3.0, decel=6.0)]),
    "q6": dict(cars=lambda: [Car(175, 0, 30)]),
}


def scenario(name, m, trace=False):
    s = dict(SCEN[name])
    mode = MODES[m]
    cars = s.pop("cars")()
    if KMH > 70 and name[0] != "q":
        s.setdefault("v0", 65)               # these start close behind other cars
    if "bend" in s:
        route = Route(bend_route(s["bend"]))
        route.bend = s.pop("bend")
        s.update(route=route, seconds=22)
    if s.pop("cut", False):
        # the bumper gap is 9 m at the moment it starts to move over, whatever our speed
        start = 3.0
        v = (LIMIT - UNDER) * mode.share
        cars[0].x = v * start + 9 + 4.75 - cars[0].v * start
        cars[0].y = LEFT
        s["v0"] = v * 3.6
    r = run(cars, mode, trace=trace, **s)
    r["name"], r["m"] = name, m
    # time gained over just following the 30 km/h car
    if name[0] in "abh":
        r["gained"] = (r["x"] - (cars[0].x - 4.75 - mode.gap - mode.headway * cars[0].v)) / LIMIT
    return r


def verdict(r):
    n, m = r["name"], r["m"]
    bad = []
    if r["crash"]:
        bad.append("CRASH %s" % (r["crash"],))
    if r["top"] > KMH:
        bad.append("over limit")
    over = any(c[1] == "overtaking" for c in r["changes"])
    passes = n[0] in "abgh" and m > 0
    if n in ("a", "h") or n[0] == "b":
        if m == 0 and r["out"]:
            bad.append("chill left its lane")
        if m == 3 and not r["out"]:
            bad.append("no overtake")
        if n != "h" and r["out"] and r["back_at"] is None:
            bad.append("did not come back")
    if r["gap"] < 0 and r["side"] < 0 and not r["crash"]:
        bad.append("touching")
    if n[0] == "w" and (r["gap"] < 1.2 and r["side"] < 0.8):
        bad.append("too close to a person")
    if n in ("c", "d") and m != 4 and (over or r["miny"] < -0.6):
        bad.append("entered the left lane")
    if n[0] == "g" and r["bend_y"] is not None and abs(r["bend_y"]) > 0.6:
        bad.append("off the GPS lane at the bend")
    if r["lat"] > (9.0 if m == 4 else 5.5 if m == 3 else 4.5) and n[0] != "g":
        bad.append("harsh swerve")
    return "; ".join(bad) or "pass"


def line(r):
    return (f"{r['name']:3} {MODES[r['m']].name:8} {verdict(r):40} gap {r['gap']:5.1f} side {r['side']:5.1f} "
            f"v {r['low']:3.0f}-{r['top']:4.1f} end {r['end_v']:3.0f}/y{r['end_y']:5.1f} lat {r['lat']:.1f} "
            f"miny {r['miny']:5.1f} back {r['back_at']} bendy {r['bend_y']} "
            f"gain {r.get('gained', 0):4.1f}s {[(c[0], c[1][:4], c[2]) for c in r['changes']]}"
            + (f" lat-after-move {r['rate']:.1f} moved {r['moved']}" if r["name"] == "h" else ""))


def job(a):
    return line(scenario(*a))


if __name__ == "__main__":
    args = sys.argv[1:]
    trace = "-t" in args
    ms = [int(args[args.index("-m") + 1])] if "-m" in args else [0, 1, 2, 3, 4]
    names = [a for a in args if a in SCEN] or list(SCEN)
    jobs = [(n, m) for n in names for m in ms]
    if trace:
        for j in jobs:
            scenario(*j, trace=True)
    else:
        with mp.Pool(4) as pool:
            for out in pool.imap(job, jobs):
                print(out, flush=True)
