"""The player's own passes as tests: ULTIMATE drives the same stretches, the cars move as recorded.

  python replay_style.py            all passes, four processes: table and totals
  python replay_style.py 5 17 -t    only these passes, traced
  -old                              without style.py (the lane-at-a-time code)

Recorded cars and people do not react to us.
"""
import json
import math
import os
import multiprocessing as mp
import sys
import time

import citymap
import passes
from driver import Driver, resample, wrap
from live import Senses
from modes import ULTIMATE, LaneKeeper, Lanes, Pedals, Steady
from ultimate import Racer
from unstick import clash, foresee, touches
from world import Thing

try:
    import style
except ImportError:
    style = None

REC = os.environ.get("REC", "rec_style.jsonl")          # REC=rec_turns.jsonl: the second drive, another car
DT, WB, RATIO = 0.01, 3.21, 450 / 38
HALF, WIDE = 2.35, 0.95
SPEC = dict(name="taxi", wheelbase=WB, rear=1.57, tyre=38.0, half=HALF, width=WIDE)


def use_car():
    """The car the recording was made in (its first rows say which)."""
    global WB, RATIO, HALF, WIDE, SPEC
    with open(REC) as fh:
        car = json.loads(fh.readline()).get("car")
    if car:
        SPEC = car
        WB, HALF, WIDE, RATIO = car["wheelbase"], car["half"], car["width"], 450 / car["tyre"]
    import vehicle
    brain = Driver()
    vehicle.fit(brain, SPEC)
BEFORE, LONG = 4.5, 9.0


class Data:
    def __init__(self):
        self.R = passes.read(REC)
        self.t0 = self.R[0]["t"]
        for r in self.R:
            r["t"] -= self.t0
        self.tracks = self._tracks()

    def _tracks(self):
        """[(kind, [(t, x, y, yaw, vx, vy, half)])]"""
        done, live = [], []
        for r in self.R:
            if "near" not in r:
                continue
            t, used, new = r["t"], set(), []
            for k, x, y, yw, vx, vy, h in r["near"]:
                best, pick = 4.5, None
                for j, (kind, q) in enumerate(live):
                    if j in used or kind != k:
                        continue
                    a = q[-1]
                    d = math.hypot(a[1] + a[4] * (t - a[0]) - x, a[2] + a[5] * (t - a[0]) - y)
                    if d < best:
                        best, pick = d, j
                if pick is None:
                    tr = (k, [])
                    done.append(tr)
                else:
                    used.add(pick)
                    tr = live[pick]
                tr[1].append((t, x, y, yw, vx, vy, h))
                new.append(tr)
            live = new
        for k, q in done:
            if k != "c" or len(q) < 4:
                continue
            # the game only gives speeds from the second look on, and the recording only has cars within
            # 60 m: in the game they are seen from 200 m, so before that they came along at the same speed
            a, b = q[0], q[min(len(q) - 1, 10)]
            vx, vy = (b[1] - a[1]) / (b[0] - a[0]), (b[2] - a[2]) / (b[0] - a[0])
            for i in range(min(3, len(q))):
                q[i] = q[i][:4] + (vx, vy) + q[i][6:]
            h = self.at(a[0])
            if a[0] > 1.0 and math.dist((a[1], a[2]), (h["x"], h["y"])) > 3:
                q[:0] = [(a[0] - 0.5 * n, a[1] - vx * 0.5 * n, a[2] - vy * 0.5 * n, a[3], vx, vy, a[6])
                         for n in range(8, 0, -1) if a[0] >= 0.5 * n]
        return done

    def window(self, a, b):
        """The tracks that matter between times a and b."""
        return [(k, q) for k, q in self.tracks if q[0][0] <= b and q[-1][0] >= a - 6]

    def at(self, t):
        """His state at time t."""
        R = self.R
        lo, hi = 0, len(R) - 1
        while hi - lo > 1:
            m = (lo + hi) // 2
            lo, hi = (m, hi) if R[m]["t"] <= t else (lo, m)
        return R[lo]


def things_at(tracks, t):
    """[(track number, Thing)]: interpolated; a car that left the list goes on as it was going."""
    out = []
    for n, (k, q) in enumerate(tracks):
        if t < q[0][0]:
            continue
        lo, hi = 0, len(q) - 1
        if t >= q[hi][0]:
            gone = t - q[hi][0]
            if gone > (8.0 if k == "c" else 2.0):
                continue
            _, x, y, yw, vx, vy, h = q[hi]
            x, y = x + vx * gone, y + vy * gone
        else:
            while hi - lo > 1:
                m = (lo + hi) // 2
                lo, hi = (m, hi) if q[m][0] <= t else (lo, m)
            a, b = q[lo], q[hi]
            u = (t - a[0]) / (b[0] - a[0] or 1.0)
            x, y = a[1] + u * (b[1] - a[1]), a[2] + u * (b[2] - a[2])
            yw, vx, vy, h = a[3], a[4], a[5], a[6]
        if k == "c":
            half = max(2.2, min(6.5, h))
            out.append((n, Thing("car", x, y, yw, vx, vy, half, 1.25 if half > 3.4 else None)))
        else:
            out.append((n, Thing("person", x, y, yw, vx, vy)))
    return out


def base_line(data, city, t0, metres=420.0):
    """The centre of the lane he was in at t0, followed along the roads he drove."""
    pts = []
    for r in data.R:
        if r["t"] < t0 - 0.3:
            continue
        p = (r["x"], r["y"])
        if not pts or math.dist(p, pts[-1]) > 0.3 and (p[0] - pts[-1][0]) * math.cos(r["yaw"]) + (p[1] - pts[-1][1]) * math.sin(r["yaw"]) > 0:
            pts.append(p)
        if r["t"] > t0 + LONG + 7:
            break
    r0 = data.at(t0)
    if len(pts) < 2:
        pts = [(r0["x"], r0["y"]), (r0["x"] + 3 * math.cos(r0["yaw"]), r0["y"] + 3 * math.sin(r0["yaw"]))]
    # 40 m behind and a good way on beyond where he got
    path = resample(pts, 2.0, 1e9)
    a, b = path[0], path[min(5, len(path) - 1)]
    h = math.atan2(b[1] - a[1], b[0] - a[0])
    path = [(a[0] - math.cos(h) * k, a[1] - math.sin(h) * k) for k in range(40, 0, -2)] + path
    a, b = path[max(0, len(path) - 10)], path[-1]
    h = math.atan2(b[1] - a[1], b[0] - a[0])
    path += [(b[0] + math.cos(h) * k, b[1] + math.sin(h) * k) for k in range(2, 200, 2)]
    offs, prev, n = [], None, len(path)
    for i, (x, y) in enumerate(path):
        a, b = path[max(0, i - 3)], path[min(n - 1, i + 3)]
        h = math.atan2(b[1] - a[1], b[0] - a[0])
        rx, ry = -math.sin(h), math.cos(h)
        cross = city._cross(x, y, h, 12.0)
        if prev is None:
            own = [c for c in cross if c[1] > 0 and c[2] == 0 and abs(c[0]) < 5] or [c for c in cross if abs(c[0]) < 3]
            off = min(own, key=lambda c: abs(c[0]))[0] if own else 0.0
        else:
            guess = (prev[0] - x) * rx + (prev[1] - y) * ry
            own = [c for c in cross if c[1] > 0 and abs(c[0] - guess) < 1.3]
            off = min(own, key=lambda c: abs(c[0] - guess) + 0.15 * abs(c[0]) + c[2])[0] if own else guess
            if abs(off) > 6.5:
                off *= 0.8
        offs.append(off)
        prev = (x + rx * off, y + ry * off)
    out = []
    for i, (x, y) in enumerate(path):
        a, b = path[max(0, i - 3)], path[min(n - 1, i + 3)]
        h = math.atan2(b[1] - a[1], b[0] - a[0])
        w = offs[max(0, i - 6):i + 7]
        d = sum(w) / len(w)
        out.append((x - d * math.sin(h), y + d * math.cos(h)))
    return resample(out, 1.0, metres + 200)


class FakeWorld:
    signals, limits, tasks, things = [], [], 0, []
    fresh = True

    def update(self, *a):
        return self.things

    def refresh(self, now):
        pass


def corners(x, y, yaw, hl, hw):
    c, s = math.cos(yaw), math.sin(yaw)
    return [(x + c * a * hl - s * b * hw, y + s * a * hl + c * b * hw) for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]


def clear_of(x, y, yaw, t):
    """Metres between our body and theirs, negative if they overlap (roughly)."""
    if t.kind == "person":
        dx, dy = t.x - x, t.y - y
        a = abs(dx * math.cos(yaw) + dy * math.sin(yaw)) - HALF
        b = abs(dy * math.cos(yaw) - dx * math.sin(yaw)) - WIDE
        return math.hypot(max(a, 0.0), max(b, 0.0)) - 0.3 if a > 0 or b > 0 else max(a, b) - 0.3
    p, q = corners(x, y, yaw, HALF, WIDE), corners(t.x, t.y, t.yaw, t.half, t.wide)
    best = -99.0
    for poly in (p, q):
        for i in (0, 1):
            ax, ay = poly[i - 1][1] - poly[i][1], poly[i][0] - poly[i - 1][0]
            n = math.hypot(ax, ay)
            a = [(u * ax + v * ay) / n for u, v in p]
            b = [(u * ax + v * ay) / n for u, v in q]
            best = max(best, min(b) - max(a), min(a) - max(b))
    return best


class Judge:
    """The same measures for him and for us, fed every 0.05 s."""

    def __init__(self):
        self.dist = 0.0
        self.low = 999.0
        self.lat = 0.0
        self.side, self.done, self.gaps, self.hit, self.person = {}, set(), [], {}, 99.0
        self.seen = {}
        self.last = None
        self.turn, self.mark, self.way, self.reversals = 0.0, None, 0, 0

    def step(self, t, x, y, yaw, v, w, tyre, things):
        if self.last:
            self.dist += math.dist(self.last, (x, y))
        self.last = (x, y)
        self.low = min(self.low, v * 3.6)
        self.lat = max(self.lat, abs(v * w))
        if self.mark is None:                       # steering reversals, 1 degree of tyre hysteresis
            self.mark = tyre
        elif (tyre - self.mark) * self.way > 0:
            self.mark = tyre
        elif abs(tyre - self.mark) > 1.0:
            new = 1 if tyre > self.mark else -1
            self.reversals += self.way == -new
            self.way, self.mark = new, tyre
        c, s = math.cos(yaw), math.sin(yaw)
        for n, q in things:
            dx, dy = q.x - x, q.y - y
            if dx * dx + dy * dy > 900:
                continue
            self.seen.setdefault(n, t)
            along, side = dx * c + dy * s, -dx * s + dy * c
            gap = clear_of(x, y, yaw, q)
            if q.kind == "person":
                if v > 1.0:
                    self.person = min(self.person, gap)
                if gap < 0 and n not in self.hit and v > 0.5:
                    self.hit[n] = (round(t, 1), "person", "ours")
                continue
            old = self.side.get(n)
            if old is not None and old > 0 >= along and abs(side) < 7 and v > 3 and n not in self.done \
                    and q.vx * c + q.vy * s > -3:
                self.done.add(n)
                self.gaps.append(abs(side) - WIDE - q.wide)
            self.side[n] = along
            if gap < -0.05 and n not in self.hit:
                # theirs: it ran into us from behind, or appeared on top of us
                fault = "theirs" if v < 0.6 or along < -2.0 or q.vx * c + q.vy * s > v + 1.0 or t - self.seen[n] < 0.3 else "ours"
                self.hit[n] = (round(t, 1), "car", fault, round(v * 3.6), round(math.hypot(q.vx, q.vy) * 3.6),
                               round(along, 1), round(side, 1))

    def result(self):
        return dict(ids=self.done, dist=self.dist, low=self.low, lat=self.lat, n=len(self.done), gaps=self.gaps,
                    hit=list(self.hit.values()), person=self.person, rev=self.reversals)


def human(data, tracks, a, b):
    j, t = Judge(), a
    while t < b:
        r = data.at(t)
        j.step(t, r["x"], r["y"], r["yaw"], r["v"], r["w"], math.atan(r["w"] * WB / max(r["v"], 3.0)) * 57.3,
               things_at(tracks, t))
        t += 0.05
    return j.result()


def _through(w, driven):
    wx, wy, r = w
    for x, y, yaw in driven[::2]:
        dx, dy = wx - x, wy - y
        if dx * dx + dy * dy < (r + 3.5) ** 2:
            c, s = math.cos(yaw), math.sin(yaw)
            u, v = abs(dx * c + dy * s) - HALF, abs(dy * c - dx * s) - WIDE - 0.55
            if math.hypot(max(u, 0.0), max(v, 0.0)) < r:
                return True
    return False


def ours(data, city, tracks, a, b, old=False, trace=False):
    import scenery
    r0 = data.at(a)
    x, y, yaw, v = r0["x"], r0["y"], r0["yaw"], max(0.0, r0["v"])
    full = base_line(data, city, a)
    lanes = Lanes(load=False)
    keeper = LaneKeeper(lanes)
    brain = Driver(keeper=keeper)
    brain.side, brain.brake = ULTIMATE.side, ULTIMATE.brake
    brain.wheelbase, brain.rear, brain.ratio = WB, SPEC["rear"], RATIO
    brain.reach, brain.racing, brain.bold = 0.45, True, True
    tyre0 = math.atan(r0["w"] * WB / max(v, 3.0))
    brain.wheelbase, brain.rear, brain.ratio = WB, SPEC["rear"], RATIO
    brain.angle = wheel = angle = math.degrees(tyre0) * RATIO
    senses = Senses(None, lanes, city)
    senses.world = FakeWorld()
    racer, pedals, steady = Racer(SPEC["half"], SPEC["width"]), Pedals(), Steady()
    pedals.gas = r0["gas"]
    weaver = None if old or not style else style.Weaver(SPEC)
    stuck_free = 0.0
    at = min(range(80), key=lambda i: math.dist(full[i], (x, y)))
    brain.set_route([(x, y)] + full[at + 4:at + 300:5], x, y)
    near = brain.nearest(x, y)
    n0 = min(range(max(0, near - 2), near + 3), key=lambda i: math.dist(brain.base[i], (x, y)))
    p, q = brain.base[max(0, n0 - 2)], brain.base[n0 + 2]
    h = math.atan2(q[1] - p[1], q[0] - p[0])
    keeper.a = keeper.b = (y - brain.base[n0][1]) * math.cos(h) - (x - brain.base[n0][0]) * math.sin(h)
    brain.reshape(x, y)
    wl, pl = [angle] * 8, [(r0["gas"], 0.0)] * 10
    cap, target, walls, walls_at, solid = 99.0, v, [], None, []
    scraped = 0
    judge, guard, may, things, took = Judge(), False, 99.0, [], []
    why, hard, hard_until, braked = "", 0.0, 0, 0
    for n in range(int((b - a) / DT)):
        t = a + n * DT
        if n % 5 == 0:
            things = things_at(tracks, t)
            senses.world.things = [q for _, q in things]
        if walls_at is None or math.dist(walls_at, (x, y)) > 40:
            walls_at = (x, y)
            # circles he drove through are not solid (the map draws things fat, some break)
            driven = [(q["x"], q["y"], q["yaw"]) for q in data.R if a - 2 <= q["t"] <= b + 8]
            walls = [w for w in scenery.walls_near(x, y) if not _through(w, driven)]
        keeper.p += v * DT
        now = 100.0 + n * DT
        if n % 10 == 0:
            at = min(range(at, min(at + 40, len(full))), key=lambda i: math.dist(full[i], (x, y)))
            brain.set_route([(x, y)] + full[at + 4:at + 300:5], x, y)
        elif n % 10 == 5:
            near = brain.nearest(x, y)
            seen = senses.world.things
            t0 = time.perf_counter()
            if weaver:
                cap, why = weaver.decide(now, senses, brain, near, x, y, yaw, v, walls, ULTIMATE)
                thing = senses.thing
                if thing and "ahead" in why and math.hypot(thing.vx, thing.vy) < 0.5:
                    cap = senses.hold_back(cap, v)
                cap, why = foresee(brain, weaver.geo.cells, x, y, yaw, v, cap, why, SPEC)
            else:
                lane = brain.lane(x, y)
                cap, why = senses.update(now, x, y, v, lane, near, ULTIMATE, brain.base, yaw, None, True)
                thing = senses.thing
                if thing and "ahead" in why and math.hypot(thing.vx, thing.vy) < 0.5:
                    senses.gap -= 3.0
                    cap = senses.hold_back(cap, v)
                keeper.decide(brain.base, near, x, y, v, senses.world.things, cap, thing if "ahead" in why else None,
                              senses.want, None, ULTIMATE, lambda p: senses.traffic(p, near, v, ULTIMATE)[0])
                if keeper.cap < cap:
                    cap = keeper.cap
                if keeper.note:
                    why = keeper.note + f" ({why})"
                racer.bold = True
                people = [q for q in seen if q.kind == "person" and math.hypot(q.vx, q.vy) < 0.5]
                brain.path, c, w = racer.plan(now, lane, near, x, y, yaw, v, people, walls, reach=1.6)
                if c < cap:
                    cap, why = c, w
                cap = steady.step(now, cap, v)
            took.append(time.perf_counter() - t0)
        if n % 2 == 0:
            wheel, target = brain.plan(x, y, yaw, v, senses.want)
            reason = why
            if cap <= target:
                target = cap
            else:
                reason = "bend"
            if n % 4 == 0:
                near_by = 99.0
                if 0 <= v < 9:
                    steer = wl[-1] / RATIO
                    near_by = touches(x, y, yaw, steer, wheel / RATIO, max(0.5, v), walls, senses.world.things, SPEC, -0.06)
                may = 99.0 if near_by > 90 else math.sqrt(8.0 * max(0.0, near_by - 0.15 - 0.12 * v))
                guard = near_by < 0.3 or v > may + 1.6
                need = clash(x, y, yaw, wl[-1] / RATIO, brain.path, brain.nearest(x, y), v, senses.world.things, SPEC)[0]
                if need >= (2.0 if v < 3 else 8.0) and n > 10:     # (no plan yet before that)
                    hard, hard_until = need, n + 12
                    braked += v > 3
                elif n > hard_until:
                    hard = 0.0
            if may < target:
                target, reason = may, "obstacle close"
            if len(brain.path) > 12 and v < 6:          # as autopilot.py: turning carefully
                k = min(range(min(len(brain.path) - 9, 60)), key=lambda i: math.dist(brain.path[i], (x, y)), default=0)
                p, q = brain.path[k], brain.path[k + 8]
                askew = abs(wrap(math.atan2(q[1] - p[1], q[0] - p[0]) - yaw))
                if askew > 1.1 or abs(wheel - angle) > 220:
                    if max(2.3, v - 0.5) < target:
                        target, reason = max(2.3, v - 0.5), "turning carefully"
            if guard or hard:
                target = 0.0
        angle = brain.smooth(wheel, DT)[0]
        gas, brake, hold = pedals.step(v, target, senses.ceiling or 47.0, ULTIMATE, DT, None)
        if guard and v > 0.3:
            gas, brake = 0.0, 0.55
        if hard and v > 0.3:
            gas, brake = 0.0, max(brake, min(0.75, hard / 18))
        wl.append(angle)
        pl.append((gas, brake))
        tyre = math.radians(max(-38, min(38, wl.pop(0) / RATIO)))
        g, br = pl.pop(0)
        v = max(0.0, v + (5.7 * g - min(15.5, 20 * br) - 0.25 - 0.0006 * v * v) * DT)
        rate = v / WB * math.tan(tyre) / (1 + 6.5e-4 * min(v, 20.0) ** 2)      # as measured in the game
        yaw = wrap(yaw + rate * DT)
        x += v * math.cos(yaw) * DT
        y += v * math.sin(yaw) * DT
        if n % 5 == 4:
            cy, sy = math.cos(yaw), math.sin(yaw)
            for wx, wy, r in walls:
                dx, dy = wx - x, wy - y
                if dx * dx + dy * dy < 40 and math.hypot(max(abs(dx * cy + dy * sy) - HALF, 0.0), max(abs(dy * cy - dx * sy) - WIDE, 0.0)) < r - 0.05 and v > 1:
                    scraped = 1
            judge.step(t, x, y, yaw, v, rate, math.degrees(tyre), things)
        if trace and n % 25 == 0 and weaver and senses.thing:
            q_ = senses.thing
            c, s_ = math.cos(yaw), math.sin(yaw)
            print("      blocker", q_.kind, round((q_.x-x)*c+(q_.y-y)*s_,1), round(-(q_.x-x)*s_+(q_.y-y)*c,1), "v", round(q_.vx,1), round(q_.vy,1), "half", q_.half)
        if trace and n % 25 == 0 and (guard or may < target + 1):
            print("      guard", guard, round(may, 1))
        if trace and n % 25 == 0:
            r = data.at(t)
            d = brain.base
            q = min(range(len(d)), key=lambda i: math.dist(d[i], (x, y)))
            h = math.atan2(d[min(q + 2, len(d) - 1)][1] - d[max(0, q - 2)][1], d[min(q + 2, len(d) - 1)][0] - d[max(0, q - 2)][0])
            side = -(x - d[q][0]) * math.sin(h) + (y - d[q][1]) * math.cos(h)
            c, s = math.cos(yaw), math.sin(yaw)
            close = sorted(((q_.x - x) * c + (q_.y - y) * s, -(q_.x - x) * s + (q_.y - y) * c, math.hypot(q_.vx, q_.vy) * 3.6, q_.kind)
                           for _, q_ in things if -3 < (q_.x - x) * c + (q_.y - y) * s < 70
                           and abs(-(q_.x - x) * s + (q_.y - y) * c) < 8)
            print(f" t{t - a:4.1f} d{judge.dist:4.0f} v{v * 3.6:4.0f}/{r['v'] * 3.6:4.0f} tg{target * 3.6:4.0f} side{side:5.1f} {why[:28]:28} "
                  + " ".join(f"[{p:.0f},{q_:.1f},{k:.0f}{'P' if kd == 'person' else ''}]" for p, q_, k, kd in close[:5]))
    out = judge.result()
    out['wall'], out['braked'] = scraped, braked
    out["ms"] = sorted(took)
    return out


_D = _C = None


def job(args):
    global _D, _C
    i, t, old, trace = args
    if _D is None:
        use_car()
        _D, _C = Data(), citymap.load()
    a = max(0.0, t - BEFORE)
    b = min(a + LONG, _D.R[-1]["t"])
    tr = _D.window(a, b)
    return i, t, human(_D, tr, a, b), ours(_D, _C, tr, a, b, old, trace)


def windows():
    """Times of the passes to replay. For the second drive: only clean ones (no touch, nobody closer
    than 1.2 m to him, within 4 s)."""
    if REC == "rec_style.jsonl":
        return [p["t"] for p in json.load(open("passes.json"))]
    use_car()
    data = Data()
    P = passes.main(REC)[1]
    bad = [r["t"] for r in data.R if "struck" in r]
    out = []
    for p in P:
        t = p["t"]
        if any(abs(b - t) < 4 for b in bad) or human(data, data.window(t - 4, t + 4), max(0.0, t - 4), t + 4)["person"] < 1.2:
            continue
        out.append(t)
    print("passes %d, clean %d" % (len(P), len(out)))
    return out


def main():
    P = windows()
    args = sys.argv[1:]
    old, trace = "-old" in args, "-t" in args
    pick = [int(a) for a in args if a.isdigit()] or range(len(P))
    jobs = [(i, P[i], old, trace) for i in pick]
    if trace:
        out = [job(j) for j in jobs]
    else:
        with mp.Pool(int(os.environ.get("PROCS", 3))) as pool:
            out = pool.map(job, jobs, chunksize=1)
    if os.environ.get("DUMP"):
        json.dump([(i, t, h["dist"], u["dist"], u["hit"], h["n"], u["n"], u["rev"]) for i, t, h, u in out], open(os.environ["DUMP"], "w"))
    print(" #    t | dist him/us | low him/us | passed him/us | least gap him/us | side him/us | rev | hits")
    for i, t, h, u in out:
        print(f"{i:2} {t:5.1f} | {h['dist']:4.0f} {u['dist']:4.0f} | {h['low']:4.0f} {u['low']:4.0f} | {h['n']:2} {u['n']:2} | "
              f"{min(h['gaps'], default=9):4.1f} {min(u['gaps'], default=9):4.1f} | {h['lat']:4.1f} {u['lat']:4.1f} | "
              f"{h['rev']:2} {u['rev']:2} | {u['hit'] or ''}" + (f" (his record: {h['hit']})" if h["hit"] else ""))
    mean = lambda L: sum(L) / max(1, len(L))
    for k, name in ((2, "him"), (3, "us ")):
        r = [o[k] for o in out]
        gaps = sorted(g for q in r for g in q["gaps"])
        hits = [h for q in r for h in q["hit"]]
        print(f"{name}: windows {len(r)}, mean distance {mean([q['dist'] for q in r]):.0f} m, passed {sum(q['n'] for q in r)}, "
              f"mean lowest speed {mean([q['low'] for q in r]):.0f} km/h, median gap {gaps[len(gaps) // 2] if gaps else 0:.2f} m, "
              f"mean peak side {mean([q['lat'] for q in r]):.1f}, reversals/min {60 * sum(q['rev'] for q in r) / (LONG * len(r)):.0f}, "
              f"car hits ours {sum(h[1] == 'car' and h[2] == 'ours' for h in hits)} theirs {sum(h[2] == 'theirs' for h in hits)}, "
              f"people hit {sum(h[1] == 'person' for h in hits)}, windows with a person < 1.2 m {sum(q['person'] < 1.2 for q in r)}")
    for k, name in ((3, "us"),):
        print("of the %d cars he got past, %s got past %d" % (sum(o[2]["n"] for o in out), name, sum(len(o[2]["ids"] & o[k]["ids"]) for o in out)))
    print("windows with a last-moment brake for a car:", [(o[0], round(o[3]["braked"] * 0.04, 1)) for o in out if o[3]["braked"]])
    print("windows where we touched a wall or post:", [o[0] for o in out if o[3]["wall"]])
    print("distance, ours of his: %.0f%%" % (100 * sum(o[3]["dist"] for o in out) / sum(o[2]["dist"] for o in out)))
    ms = sorted(q for o in out for q in o[3]["ms"])
    print("decision: median %.1f ms, 99%% %.1f ms" % (1000 * ms[len(ms) // 2], 1000 * ms[int(len(ms) * .99)]))


if __name__ == "__main__":
    main()





