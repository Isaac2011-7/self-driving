"""Replays a recorded drive (rec_*.jsonl) through the decision code, no game needed.

  python replay.py [codedir]            closed loop: our own pedals, the recorded road, cars, people, lights
  python replay.py [codedir] -o         open loop: the recorded car; print what each rule says around the jolts
"""
import bisect
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
args = [a for a in sys.argv[1:] if not a.startswith("-")]
CODE = os.path.abspath(args[0]) if args else HERE
import importlib.util                        # noqa: E402

# the saved city is beside this file, whichever code is being replayed
_spec = importlib.util.spec_from_file_location("scenery", os.path.join(HERE, "scenery.py"))
scenery = importlib.util.module_from_spec(_spec)
sys.modules["scenery"] = scenery
_spec.loader.exec_module(scenery)
sys.path.insert(0, CODE)

import live                                      # noqa: E402
import modes                                     # noqa: E402
from driver import Driver, resample, wrap        # noqa: E402
from ultimate import Racer                       # noqa: E402
from unstick import touches                      # noqa: E402
from world import Thing, safe_speed              # noqa: E402

SPEC = dict(half=2.35, width=0.95, wheelbase=3.21, rear=1.57, tyre=38)
DT = 0.01
REC = os.path.join(HERE, "rec_passenger.jsonl")


class Recording:
    def __init__(self, name=REC):
        with open(name) as fh:
            self.rows = [json.loads(q) for q in fh]
        self.t = [r["t"] for r in self.rows]
        self.seen = [r for r in self.rows if "near" in r]
        self.seen_t = [r["t"] for r in self.seen]
        # the way driven, a point every metre; the arc length at every row
        pts = [(self.rows[0]["x"], self.rows[0]["y"])]
        yaw = self.rows[0]["yaw"]
        self.s = []
        run = 0.0
        for r in self.rows:
            dx, dy = r["x"] - pts[-1][0], r["y"] - pts[-1][1]
            d = math.hypot(dx, dy)
            if d > 0.5 and dx * math.cos(r["yaw"]) + dy * math.sin(r["yaw"]) > 0:
                pts.append((r["x"], r["y"]))
                run += d
                yaw = r["yaw"]
            self.s.append(run)
        x, y = pts[-1]
        pts += [(x + i * math.cos(yaw), y + i * math.sin(yaw)) for i in range(1, 200)]
        self.path = resample(pts, 1.0, 1e9)

    def at(self, t):
        return self.rows[max(0, bisect.bisect_right(self.t, t) - 1)]

    def near(self, t):
        return self.seen[max(0, bisect.bisect_right(self.seen_t, t) - 1)]

    def arc(self, t):
        return self.s[max(0, bisect.bisect_right(self.t, t) - 1)]

    def things(self, t):
        r = self.near(t)
        age = max(0.0, min(0.3, t - r["t"]))
        out = []
        for k, x, y, yaw, vx, vy, half in r["near"]:
            car = k == "c"
            out.append(Thing("car" if car else "person", x + vx * age, y + vy * age, yaw, vx, vy,
                             half if car else None, 1.25 if car and half > 3.4 else None))
        return out


class FakeWorld:
    def __init__(self):
        self.things, self.signals, self.limits, self.fresh = [], [], [1], True

    def update(self, *a):
        return self.things


class Walls:
    def __init__(self):
        self.at, self.walls = None, []

    def look(self, x, y, line):
        if self.at is None or math.hypot(x - self.at[0], y - self.at[1]) > 15:
            self.at = (x, y)
            walls = scenery.walls_near(x, y, 170)
            cells = {(int(px // 12) + a, int(py // 12) + b) for px, py in line[::8] for a in (-1, 0, 1) for b in (-1, 0, 1)}
            self.walls = [w for w in walls if (int(w[0] // 12), int(w[1] // 12)) in cells
                          or abs(w[0] - x) < 30 and abs(w[1] - y) < 30]
        return self.walls


NOW = dict(light=None, limit=50)
live.signals = lambda g, rows: []
live.speed_limit = lambda g, a: NOW["limit"]
live.next_light = lambda path, sigs: dict(NOW["light"]) if NOW["light"] else None


class Brain:
    """The deciding part of autopilot.session(), with a passenger aboard (MAD MAX, limit + 20)."""

    def __init__(self, rec):
        self.rec = rec
        city = None
        if "-c" in sys.argv:                       # with the city map, as in the game
            import citymap
            city = citymap.load()
        self.senses = live.Senses(None, modes.Lanes(load=False), **({"city": city} if city else {}))
        self.senses.world = FakeWorld()
        self.senses.timer.remaining = lambda a: None
        self.mode, self.over = modes.MAD_MAX, 20.0
        self.keeper = modes.LaneKeeper(self.senses.lanes)
        self.racer = Racer(SPEC["half"], SPEC["width"])
        self.steady = modes.Steady()
        self.walls = Walls()
        self.cap, self.why, self.guard, self.may, self.n = 0.0, "", False, 99.0, 0
        self.stuck = 0.0
        self.sudden = False
        self.parts = {}

    def step(self, now, t, x, y, yaw, speed, arc, tyre):
        rec, mode, senses = self.rec, self.mode, self.senses
        i = max(0, int(arc) - 10)
        base = rec.path[i:i + 270]
        near = min(range(min(len(base), 60)), key=lambda k: math.dist(base[k], (x, y)))
        r = rec.near(t)
        senses.world.things = things = rec.things(t)
        NOW["limit"] = r.get("limit") or 50
        light = r.get("light")
        NOW["light"] = None
        if light:
            d = light[1] - (arc - rec.arc(r["t"]))
            senses.since[0] = (light[0], now - 2)
            NOW["light"] = dict(state=light[0], distance=d, address=0, raw=None)
            live.signals = lambda g, rows, s=light[0]: [dict(address=0, state=s, raw=None)]
        else:
            live.signals = lambda g, rows: []
        walls = self.walls.look(x, y, base)
        if self.n % 10 == 0:
            cap, why = senses.update(now, x, y, speed, base, near, mode, base, yaw, self.over, False)
            thing = senses.thing
            self.parts = dict(senses=(cap, why), thing=thing, gap=senses.gap)
            cap, why = self.hold_back(now, cap, why, thing, x, y, speed, base, near)
            people = [q for q in things if q.kind == "person" and math.hypot(q.vx, q.vy) < 0.5]
            _, c, w = self.racer.plan(now, base, near, x, y, yaw, speed, people, walls, reach=1.6)
            self.parts["racer"] = (c, w)
            self.sudden = c < cap and (w == "blocked" or w.startswith("person"))
            if c < cap:
                cap, why = c, w
            self.cap = self.steady.step(now, cap, speed)
            self.why = why
        if self.n % 2 == 0:
            d = Driver()
            d.base = d.path = base
            d.side, d.brake = mode.side, mode.brake
            target = d.plan(x, y, yaw, speed, senses.want)[1]
            target, reason = (self.cap, self.why) if self.cap <= target else (target, "bend")
            if self.n % 4 == 0:
                near_by = 99.0
                if 0 <= speed < 9:
                    near_by = touches(x, y, yaw, tyre, tyre, max(0.5, speed), walls, things, SPEC,
                                      0.18 if speed < 2.8 else 0.06)
                self.may = 99.0 if near_by > 90 else math.sqrt(2 * 4.0 * max(0.0, near_by - 0.15 - 0.12 * speed))
                self.guard = near_by < 0.3 or speed > self.may + 1.6
            if self.may < target:
                target, reason = self.may, "obstacle close"
            if self.guard:
                target, reason = 0.0, "obstacle close"
            self.target, self.reason = target, reason
        self.n += 1
        return self.target, self.reason

    def hold_back(self, now, cap, why, thing, x, y, speed, base, near):
        """The part of session() between Senses and the lane keeper."""
        senses = self.senses
        red = senses.light and senses.light["state"] != "green"
        if thing and "ahead" in why and math.hypot(thing.vx, thing.vy) < 0.5 and not red:
            if hasattr(senses, "hold_back"):
                return senses.hold_back(cap, speed), why
            cap = min(cap, math.sqrt(6 * max(0.0, senses.gap - 7.5)))
        return cap, why


def relative(rec, t, x, y, yaw, thing):
    c, s = math.cos(yaw), math.sin(yaw)
    dx, dy = thing.x - x, thing.y - y
    return (f"{thing.kind} ahead {dx * c + dy * s:5.1f} right {-dx * s + dy * c:5.1f} "
            f"v {math.hypot(thing.vx, thing.vy):4.1f} turned {math.degrees(wrap(thing.yaw - yaw)):4.0f}")


def speed_of(rec, t):
    a, b = rec.at(t - 0.15), rec.at(t + 0.05)
    c, s = math.cos(b["yaw"]), math.sin(b["yaw"])
    return ((b["x"] - a["x"]) * c + (b["y"] - a["y"]) * s) / max(0.05, b["t"] - a["t"])


CSV_T0 = 17000.555          # the drive log's first row: all times printed are from there
WINDOW = 20.0


def open_loop(windows):
    rec = Recording()
    brain = Brain(rec)
    t = rec.t[0] - CSV_T0
    n = 0
    while CSV_T0 + t < rec.t[-1]:
        r = rec.at(CSV_T0 + t)
        v = speed_of(rec, CSV_T0 + t)
        target, reason = brain.step(t + 100, CSV_T0 + t, r["x"], r["y"], r["yaw"], v, rec.arc(CSV_T0 + t), r["tyre"])
        if n % 20 == 0 and any(a <= t <= b for a, b in windows):
            p = brain.parts
            th = p.get("thing")
            print(f"{t:5.1f} v{v * 3.6:3.0f} tg{target * 3.6:4.0f} {reason:22} senses {p['senses'][0] * 3.6:4.0f} {p['senses'][1]:20}"
                  f" racer {p['racer'][0] * 3.6:4.0f} {p['racer'][1]:16}"
                  + (" | " + relative(rec, t, r["x"], r["y"], r["yaw"], th) if th else ""))
        t += DT
        n += 1


def simulate(rec, start, length, out, show=False):
    """From the recorded car's place and speed at `start`, drive on by ourselves for `length` seconds."""
    brain, pedals, path = Brain(rec), modes.Pedals(), rec.path
    t, arc, v = start, rec.arc(start), max(0.0, speed_of(rec, start))
    lag = [(0.0, 0.0, False)] * 8
    hist, last, n = [v], 0, 0
    while t < start + length and t < rec.t[-1]:
        i = min(int(arc), len(path) - 3)
        e = arc - i
        x = path[i][0] + e * (path[i + 1][0] - path[i][0])
        y = path[i][1] + e * (path[i + 1][1] - path[i][1])
        a, b = path[max(0, i - 2)], path[i + 2]
        yaw = math.atan2(b[1] - a[1], b[0] - a[0])
        k = min(len(rec.s) - 1, bisect.bisect_left(rec.s, arc))     # the tyre angle the recorded car had here
        target, reason = brain.step(t, t, x, y, yaw, v, arc, rec.rows[k]["tyre"])
        if brain.guard and v > 0.3:
            gas, brake, hold = 0.0, 1.0, False
        else:
            gas, brake, hold = pedals.step(v, target, brain.senses.ceiling, brain.mode, DT, *([None if brain.sudden else brain.senses.need] if hasattr(brain.senses, "need") else []))
        now = 1 if gas > 0.02 else -1 if brake > 0.02 else 0
        if now:
            out["flips"] += last != 0 and now != last
            last = now
        lag.append((gas, brake, hold))
        g, br, h = lag.pop(0)
        v = 0.0 if h and v < 0.4 else max(0.0, v + (5.7 * g - min(15.5, 20 * br) - 0.25 - 0.0006 * v * v) * DT)
        arc += v * DT
        out["metres"] += v * DT
        out["seconds"] += DT
        out["over"] = max(out["over"], v - brain.senses.ceiling)
        hist.append(v)
        # is anything really in the way? a car or person in our lane, within 30 m
        c, s = math.cos(yaw), math.sin(yaw)
        real = None
        for q in rec.things(t):
            ahead = (q.x - x) * c + (q.y - y) * s
            side = abs(-(q.x - x) * s + (q.y - y) * c)
            if 0 < ahead < 30 and side < 2.4:
                gap = ahead - 2.35 - q.half
                real = gap if real is None else min(real, gap)
        if real is not None and v > 0.5:
            out["closest"] = min(out["closest"], real)
        light = rec.near(t).get("light")
        red = light and light[0] != "green" and light[1] < 60
        if v < 15 / 3.6 and real is None and not red:
            out["slow"] += DT
            out["slow_at"].add((int(t - CSV_T0), reason))
        if show and n % 50 == 0:
            print(f"{t - CSV_T0:5.1f} v{v * 3.6:3.0f} tg{target * 3.6:4.0f} g{gas:.2f} b{brake:.2f} {reason:24} real {real}")
        t += DT
        n += 1
    acc = [(hist[i] - hist[i - 30]) / 0.3 for i in range(30, len(hist))]     # over 0.3 s, one count per event
    for limit in (4.0, 7.0):
        quiet = 0
        for i, a in enumerate(acc):
            if abs(a) > limit and i > 50:
                if quiet <= 0:
                    out[limit].append((round(start + i * DT - CSV_T0, 1), round(a, 1)))
                quiet = 100
            quiet -= 1
    out["jerk"] += [abs(acc[i] - acc[i - 20]) / 0.2 for i in range(50, len(acc))]


def closed_loop(show=False, name=REC):
    rec = Recording(name)
    out = {"flips": 0, "metres": 0.0, "seconds": 0.0, "over": -9.0, "closest": 99.0, "slow": 0.0, "slow_at": set(),
           4.0: [], 7.0: [], "jerk": []}
    start, stop = rec.t[0], rec.t[-1]
    if name == REC:                       # the passenger drive of the log: later it only manoeuvres and parks
        stop = CSV_T0 + 100
    while start < stop - 3:
        simulate(rec, start, min(WINDOW, stop - start), out, show)
        start += WINDOW
    jerk = sorted(out["jerk"])
    return dict(seconds=round(out["seconds"]), metres=round(out["metres"]), avg_kmh=round(out["metres"] / out["seconds"] * 3.6, 1),
                over4=(len(out[4.0]), out[4.0]), over7=(len(out[7.0]), out[7.0]),
                changes_min=round(out["flips"] / out["seconds"] * 60, 1), slow_needless_s=round(out["slow"], 1),
                slow_at=sorted(out["slow_at"]), closest_m=round(out["closest"], 1), over_limit=round(out["over"] * 3.6, 1),
                jerk95=round(jerk[int(len(jerk) * .95)], 1))


if __name__ == "__main__":
    if "-o" in sys.argv:
        times = (5.6, 12.6, 27.9, 33.4, 38.2, 70.5, 72.0, 79.5, 83.8, 87.3)
        open_loop([(t - 1.2, t + 0.2) for t in times] + [(46, 48), (74, 76)])
    else:
        print(closed_loop("-v" in sys.argv, args[1] if len(args) > 1 else REC))

