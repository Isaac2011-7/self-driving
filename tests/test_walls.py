"""Drives real stretches of the city, with the real walls beside them, where the car hit something it knew about.

  python tests/test_walls.py [names] [-t] [--code FOLDER]     -t: trace; FOLDER: another version of the program

and the smaller rules around it: levels that share a name, spline walls, walls learned by touch, no pushing.

The car is the one measured in the drive logs of 22 December: with speed it turns less than its tyres point.
No game, no wheel."""
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.abspath(sys.argv[sys.argv.index("--code") + 1]) if "--code" in sys.argv else os.path.dirname(HERE)
sys.path.insert(0, CODE)
os.chdir(CODE)

import citymap
from autopilot import Fence
from driver import Driver, resample, wrap
from live import Senses
from modes import MODES, ULTIMATE, LaneKeeper, Lanes, Pedals, Steady
from style import Weaver
from ultimate import Racer
from unstick import thread, touches
from vehicle import fit

try:
    from unstick import foresee
    from unstick import tight as tight_way
except ImportError:             # an older version
    foresee = tight_way = None

SPEC = dict(name="Parallax", wheelbase=2.94, rear=1.39, tyre=38.0, half=2.42, width=1.04)
DT = 0.01


class FakeWorld:
    signals, limits, tasks, things, fresh = [], [], 0, [], True

    def update(self, *a):
        return self.things

    def refresh(self, now):
        pass


class Body:
    """The car. Turning and slip fitted to the logs: from 75 km/h on it turns 20 % less than the tyres say."""

    def __init__(self, x, y, yaw, v, angle, ratio):
        self.x, self.y, self.yaw, self.v, self.ratio = x, y, yaw, v, ratio
        self.late, self.feet = [angle] * 8, [(0.0, 0.0)] * 10

    def step(self, angle, gas, brake):
        self.late.append(angle)
        self.feet.append((gas, brake))
        tyre = math.radians(max(-38.0, min(38.0, self.late.pop(0) / self.ratio)))
        g, b = self.feet.pop(0)
        v = self.v = max(0.0, self.v + (5.7 * g - min(15.5, 20 * b) - 0.25 - 0.0006 * self.v ** 2) * DT)
        bend = math.tan(tyre) / SPEC["wheelbase"] / (1 + 6.5e-4 * min(v, 20.0) ** 2)
        self.yaw = wrap(self.yaw + v * bend * DT)
        way = self.yaw + (SPEC["rear"] - 0.0035 * min(v, 22.0) ** 2) * bend
        self.x, self.y = self.x + v * math.cos(way) * DT, self.y + v * math.sin(way) * DT


def room(x, y, yaw, walls):
    """Metres between the body and the nearest wall, negative inside one."""
    c, s, best = math.cos(yaw), math.sin(yaw), 9.0
    for wx, wy, r in walls:
        dx, dy = wx - x, wy - y
        if dx * dx + dy * dy < 36:
            a, b = abs(dx * c + dy * s) - SPEC["half"], abs(dy * c - dx * s) - SPEC["width"]
            best = min(best, (math.hypot(max(a, 0.0), max(b, 0.0)) if a > 0 or b > 0 else max(a, b)) - r)
    return best


def drive(case, city, mode=ULTIMATE, seconds=20.0, trace=False, until=None):
    full = resample([tuple(p) for p in case["route"]], 1.0, 1e9)
    walls = [tuple(w) for w in case["walls"]]
    x, y, yaw, v, angle = case["start"]
    lanes = Lanes(load=False)
    keeper = LaneKeeper(lanes)
    brain = Driver(keeper=keeper)
    fit(brain, SPEC)
    brain.side, brain.brake, brain.angle = mode.side, mode.brake, angle
    free = mode is ULTIMATE
    brain.racing, brain.bold, brain.reach = True, free, 0.8 if free else 0.45
    senses = Senses(None, lanes, city)
    senses.world = FakeWorld()
    pedals, weaver, racer, steady = Pedals(), Weaver(SPEC), Racer(SPEC["half"], SPEC["width"]), Steady()
    car = Body(x, y, yaw, v, angle, brain.ratio)
    at = min(range(min(160, len(full))), key=lambda i: math.dist(full[i], (x, y)))
    first = at
    wanted, target, cap, why, may, guard, begun = angle, v, v, "", 99.0, False, False
    took, narrow, tight, slim = [0.0], Fence(SPEC["width"] + 0.35), 0.0, [(a, b, max(0.05, r - 0.18)) for a, b, r in walls]
    least, hits, squeeze, standing = (9.0, 0.0, 0.0), 0, False, 0.0
    thin = False
    for n in range(int(seconds / DT)):
        now, here = 100.0 + n * DT, (car.x, car.y)
        if n % 10 == 0:
            if hasattr(brain, 'shut'):
                brain.shut = lambda a, b: narrow.hits(walls, ((a, b),), 0, 0.0, 0, 1.0)
            at = min(range(at, min(at + 40, len(full))), key=lambda i: math.dist(full[i], here))
            brain.set_route([here] + full[at + 4:at + 300:5], *here)
            if not begun:                   # already on a line of our own, not in the middle of the lane
                begun = True
                keeper.a = keeper.b = 0.0
                brain.path = brain.base
            if at > (until or len(full) - 60):
                break
        elif n % 10 == 5:
            near = brain.nearest(*here)
            if car.v > 4 or not narrow.hits(walls, brain.base, near, 0.0, -4, 14.0):
                tight = n * DT
            squeeze = n * DT - tight > (1.0 if free else 2.5)
            if squeeze:
                why = "squeezing through"
                if tight_way:
                    brain.path, cap, _, thin = tight_way(brain.base, near, *here, walls, slim, [], SPEC)
                else:
                    brain.path, cap, _ = thread(brain.base, near, *here, slim, [], SPEC)
                    thin = True
            elif free:
                cap, why = weaver.decide(now, senses, brain, near, *here, car.yaw, car.v, walls, mode)
            else:
                cap, why = senses.update(now, *here, car.v, brain.lane(*here), near, mode, brain.base, car.yaw, 19.0, False)
                brain.path, c, w = racer.plan(now, brain.lane(*here), near, *here, car.yaw, car.v, [], walls, reach=1.6)
                if c < cap:
                    cap, why = c, w
                cap = steady.step(now, cap, car.v)
            if foresee and not squeeze:
                t0 = time.perf_counter()
                cap, why = foresee(brain, (weaver.geo if free else racer).cells, *here, car.yaw, car.v, cap, why, SPEC)
                took.append(time.perf_counter() - t0)
        if n % 2 == 0:
            wanted, target = brain.plan(*here, car.yaw, car.v, senses.want)
            target, reason = (cap, why) if cap <= target else (target, "bend")
            if n % 4 == 0:
                gap = 99.0
                if car.v < 9:
                    gap = touches(*here, car.yaw, car.late[-1] / brain.ratio, wanted / brain.ratio, max(0.5, car.v), slim if squeeze and thin else walls, [], SPEC,
                                  -0.02 if squeeze else -0.06 if free else 0.18 if car.v < 2.8 else 0.06)
                may = 99.0 if gap > 90 else math.sqrt(8.0 * max(0.0, gap - 0.15 - 0.12 * car.v))
                guard = gap < 0.3 or car.v > may + 1.6
            if may < target:
                target, reason = may, "obstacle close"
            if guard:
                target = 0.0
        gas, brake, _ = pedals.step(car.v, target, senses.ceiling or 47.0, mode, DT, None if free else senses.need)
        if guard and car.v > 0.3:
            gas, brake = 0.0, 0.55
        car.step(brain.smooth(wanted, DT)[0], gas, brake)
        standing += car.v < 0.5 and n > 200 and DT or 0.0
        if n % 5 == 4:
            q = room(car.x, car.y, car.yaw, walls)
            if q < least[0]:
                least = q, round(n * DT, 1), round(car.v * 3.6)
            hits += q < -0.03 and car.v > 0.5
            if trace and n % 25 == 24:
                print(f"  {n * DT:5.2f} ({car.x:.1f},{car.y:.1f}) {car.v * 3.6:3.0f}/{target * 3.6:3.0f} off {brain.off:.2f} room {q:.2f} "
                      f"base side {keeper.offset():.2f}  {reason}")
    return dict(metres=at - first, secs=round(n * DT, 1), room=round(least[0], 2), when=least[1], kmh=least[2], hits=hits, stood=round(standing, 1), ms=round(1000 * max(took), 1))


def small():
    """[(name, passed)]: the rules that need no driving."""
    import types

    import blackbox
    import scenery
    import unstick
    out = []

    # three levels at 100, 200 and 300; the package of each at ten times that. Names as finder.name() gives them
    names = {1: "Barcelona_35Assets", 2: "Barcelona_35Assets", 3: "Barcelona_P"}
    numbers = {1: 0, 2: 3, 3: 0}                            # the second is "Barcelona_35Assets_2"

    def get(a, fmt):
        if a == 0x30:
            return 300
        if a - 0x1F4 in (100, 200, 300):
            return 32
        if a - 0x20 in (100, 200, 300):
            return (a - 0x20) * 10
        return numbers[a // 1000] if a % 1000 == 0x1C else 0
    reader = types.SimpleNamespace(g=types.SimpleNamespace(get=get), world=0, f=types.SimpleNamespace(
        pointers=lambda *a: (100, 200, 300), name=lambda o: "/Game/Carpool/Maps/" + names[o // 1000]))
    got = [q[0] for q in scenery._Reader.levels(reader)]
    out.append(("levels with a number keep their own name", got == ["Barcelona_35Assets", "Barcelona_35Assets_2", "Barcelona_P"]))

    scenery._lanes, scenery._driven = {(1000, y) for y in range(100)}, set()           # a lane along y
    out.append(("a wall 1.8 m beside a lane is a wall",
                bool(scenery._clear_streets([(1001.8, 50.0, 0.3, 0.0, "s_walls_set_03_splinetool")]))))
    out.append(("a road deck there is not", not scenery._clear_streets([(1001.8, 50.0, 0.3, 0.0, "s_overpass_flat_spline")])))
    scenery._lanes = scenery._driven = None

    base = [(float(i), 0.0) for i in range(60)]

    def through(room_):
        """The lowest speed on the way up to two posts that leave `room_` metres on each side of the car."""
        fat = [(20.0, side * (SPEC["width"] + room_ + 0.3), 0.3) for side in (-1, 1)]
        less, low = [(a, b, r - 0.18) for a, b, r in fat], 9.0
        for x in range(4, 17):
            if tight_way:
                v = tight_way(base, x, float(x), 0.0, fat, less, [], SPEC)[1]
            else:
                v = unstick.thread(base, x, float(x), 0.0, less, [], SPEC)[1]
            low = min(low, v)
        return low
    out.append(("39 cm too narrow each side: stand", through(-0.39) == 0.0))
    out.append(("drawn 10 cm too fat each side: slowly through", 0.5 < through(-0.10) < 1.5 or not tight_way))
    out.append(("half a metre each side: through", through(0.5) > 2.0))

    try:
        box = blackbox.Touch()
        s = dict(x=0.0, y=0.0, yaw=0.0)
        box.add(1.0, 2.4, 1.0, s, 14.0)
        once = len(box.solid)
        box.add(1.1, 2.4, 1.05, s, 14.0)
        w = box.solid
        out.append(("touched twice: a wall, outside the car", once == 0 and len(w) == 1 and room(0.0, 0.0, 0.0, w) > -0.12))
        box.add(1.2, 2.4, 1.0, s, 0.0)
        out.append(("three touches in a second: stop pushing", box.pressing(1.3) and not box.pressing(2.5) and len(box.solid) == 1))
        for t in (5.0, 5.1, 5.2):
            box.add(t, -2.4, 0.0, s, 9.0, False)
        out.append(("a car running into us from behind is not that", not box.pressing(5.3) and len(box.solid) == 1))
    except AttributeError:
        out.append(("learns walls by touch, stops pushing", False))
    return out


def job(args):
    name, k, trace = args
    with open(os.path.join(HERE, "data", "walls.json")) as fh:
        case = json.load(fh)[name]
    case["start"] = case["starts"][k]
    return name, k, drive(case, citymap.load(), seconds=16.0, trace=trace, until=case["until"])


def main():
    from concurrent.futures import ProcessPoolExecutor
    with open(os.path.join(HERE, "data", "walls.json")) as fh:
        data = json.load(fh)
    pick = [a for a in sys.argv[1:] if a in data]
    trace = "-t" in sys.argv
    good = True
    if not pick:
        for name, ok in small():
            good &= ok
            print("PASS" if ok else "FAIL", name)
    jobs = [(n, k, trace) for n in pick or data for k in range(len(data[n]["starts"]))]
    metres = secs = 0
    with ProcessPoolExecutor(4) as pool:
        for name, k, q in (map if trace else pool.map)(job, jobs):
            ok = not q["hits"] and q["stood"] < 3
            good &= ok
            metres, secs = metres + q["metres"], secs + q["secs"]
            print("PASS" if ok else "FAIL", f"{name} {k}: closest {q['room']:.2f} m at {q['kmh']} km/h, {q['metres']} m in "
                                             f"{q['secs']} s, stood {q['stood']} s")
    print(f"mean speed {3.6 * metres / max(secs, 1):.1f} km/h")
    print("all passed" if good else "FAILED")
    return not good


if __name__ == "__main__":
    sys.exit(main())
