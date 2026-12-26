"""Everything around the car, read live from the game: other cars and people.

  python world.py          what is nearby right now
  python world.py --test   checks the stopping rules without the game
"""
import collections
import math
import sys
import threading
import time

from game import Game, GameLost

NOSE = 2.35          # car origin to front bumper, m
HALF_WIDTH = 0.95
GAP = 2.5            # space to leave in front of the bumper
SIGHT = 200.0        # how far ahead traffic is watched, m
PASSING = (19.5, 10.0)      # past slower traffic beside us: up to 19.5 m/s, or 10 m/s faster than it. It may cut in.
WILD = (38.0, 30.0)         # the same for ULTIMATE on its own, as the player drives: over 100 km/h faster if it must be
SOFT = 1.8           # comfortable braking, m/s^2
EASY = 2.8           # the most that is planned on for cars and people ahead: brake early, not hard
SIDE = {"car": 0.35, "person": 0.7}      # spare room to the side


class Thing:
    __slots__ = ("kind", "x", "y", "yaw", "vx", "vy", "half", "wide", "turn")

    def __init__(self, kind, x, y, yaw=0.0, vx=0.0, vy=0.0, half=None, wide=None, turn=0.0):
        self.kind, self.x, self.y, self.yaw, self.vx, self.vy = kind, x, y, yaw, vx, vy
        self.half = half if half is not None else (2.4 if kind == "car" else 0.3)
        self.wide = wide if wide is not None else (1.0 if kind == "car" else 0.3)
        self.turn = turn            # how fast it turns, radians a second

    def body(self):
        """Points along its length."""
        if self.kind == "person":
            return [(0.0, 0.0)]
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        r = max(0.0, self.half - self.wide)
        return [(c * r * q, s * r * q) for q in (-1, -0.5, 0, 0.5, 1)]


def required(speed, thing, gap, yaw=None):
    """Braking needed now not to run into `thing`, m/s^2. Someone on foot counts double."""
    if thing is None or gap is None:
        return 0.0
    lead = 0.0 if yaw is None else max(0.0, thing.vx * math.cos(yaw) + thing.vy * math.sin(yaw))
    closing = max(0.0, speed * speed - lead * lead)
    need = closing / (2 * max(0.5, gap - (2.5 if thing.kind == "person" else 1.5)))
    return need * 1.4 if thing.kind == "person" and need > 1.5 else need


def _keeps_lane(path, near, end, t, reach):
    """A car beside the way, driving along it and not moving over: it stays in its own lane, also where
    the road bends and a straight guess would put it into ours."""
    i = min(range(max(0, near - 10), end, 2), key=lambda k: (path[k][0] - t.x) ** 2 + (path[k][1] - t.y) ** 2)
    a, b = path[max(0, i - 2)], path[min(len(path) - 1, i + 2)]
    d = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    ux, uy = (b[0] - a[0]) / d, (b[1] - a[1]) / d
    side = -(t.x - path[i][0]) * uy + (t.y - path[i][1]) * ux
    along, across = t.vx * ux + t.vy * uy, -t.vx * uy + t.vy * ux
    return reach + 0.15 < abs(side) < 9.0 and abs(across) < 0.7 and abs(across) < 0.2 * abs(along)


def safe_speed(path, near, speed, things, soft=SOFT, keep=GAP, headway=0.0, wild=False, side=None):
    """(speed limit, thing in the way or None, gap in metres). `path` has a point every metre.
    `side`: spare room beside cars, if not the usual."""
    best, why, gap_out = 99.0, None, None
    end = min(len(path) - 1, near + int(SIGHT) - 5)
    v = max(speed, 1.5)
    hard, soft = soft, min(soft, EASY)
    if wild:                        # brakes late and hard, like the player; for people a little earlier
        soft = hard
    passing = WILD if wild else PASSING
    for t in things:
        reach = HALF_WIDTH + t.wide + (SIDE[t.kind] if side is None or t.kind != "car" else side)
        body = t.body()
        tv = math.hypot(t.vx, t.vy)
        wide = (reach + t.half + 3.0 + min(4.6, 95 / v) * tv) ** 2
        first = next((j for j in range(near + 1, end, 5)
                      if (path[j][0] - t.x) ** 2 + (path[j][1] - t.y) ** 2 < wide), None)
        if first is None:
            continue
        if t.kind == "car" and tv > 1.5 and _keeps_lane(path, near, end, t, reach):
            tv = 0.0                # it stays where it is sideways: only its present place counts
            stays = True
        else:
            stays = False
        for j in range(max(near + 1, first - 5), end):
            s = j - near - NOSE
            when = max(0.0, s) / v
            # Where it is now, and where it will be when we get there.
            spots = [0.0]
            if tv > 0.3 and when < 4.0:
                spots += [max(0.0, when - 0.6), when, when + 0.6]
            px, py = path[j]
            if not any(math.hypot(t.x + t.vx * q + bx - px, t.y + t.vy * q + by - py) < reach
                       for q in spots for bx, by in body):
                continue
            nx, ny = path[min(j + 1, len(path) - 1)]
            d = math.hypot(nx - px, ny - py) or 1.0
            along = (t.vx * (nx - px) + t.vy * (ny - py)) / d      # it moves away: follow it
            if s < -1.0 and along >= 0 and t.kind == "car" and abs(t.vx) + abs(t.vy) > 0.5:
                break                                              # alongside and moving off
            lead = max(0.0, along)
            spare = s - keep - headway * lead
            room = max(0.0, spare)
            if room > 0:
                cap = math.sqrt(lead * lead + 2 * (min(soft, 4.5) if t.kind == "person" else soft) * room)
            elif t.kind == "car":       # closer than we like: drop back gently, no stab at the brake
                cap = max(0.0, lead + 0.45 * spare) if s > 1.0 else lead * 0.6
            else:
                cap = lead * 0.7
            if t.kind == "car" and along < 0.5:
                cap = min(cap, 0.9 * room)      # the last metres: roll up to it, no stab at the end
            if room < 0.3 and along < 0.5:
                cap = 0.0
            if cap < best:
                best, why, gap_out = cap, t, max(0.0, s)
            break
        else:
            if stays:
                tv = math.hypot(t.vx, t.vy)
            if t.kind != "car" or tv < 2.0 or v < passing[0] - 2:
                continue
            j = min(range(max(near, first - 5), end), key=lambda i: (path[i][0] - t.x) ** 2 + (path[i][1] - t.y) ** 2)
            i = min(j, len(path) - 2)
            nx, ny = path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1]
            along = (t.vx * nx + t.vy * ny) / (math.hypot(nx, ny) or 1.0)
            s = j - near - NOSE
            if along < 2.0 or s < -2.0 or math.hypot(path[j][0] - t.x, path[j][1] - t.y) > 4.6:
                continue
            cap = math.sqrt(max(passing[0], along + passing[1]) ** 2 + 2 * soft * max(0.0, s - 14))
            if cap < best:
                best, why, gap_out = cap, t, max(0.0, s)
    return best, why, gap_out


class World:
    def __init__(self, game):
        self.g = game
        self.rows, self.signals, self.limits, self.tasks = [], [], [], 0
        self.stamp = self.checked = -99.0
        self.scanner, self.used = None, time.perf_counter()
        self.past = {}
        self.things = []

    def refresh(self, now):
        """Who exists: read here once, then in the background twice a second, so that nobody who
        has just appeared is missed and the steering never waits for it."""
        if self.scanner is None:
            self._scan()
            self.scanner = threading.Thread(target=self._watch, daemon=True)
            self.scanner.start()
        self.used = time.perf_counter()
        if now - self.checked > 2.0:
            self.checked = now
            live = {q[1] for q in self.rows}
            self.past = {a: h for a, h in self.past.items() if a in live}

    def _scan(self):
        self.rows = self.g.finder.around(self.g.addr[0], time.perf_counter())
        self.signals, self.limits, self.tasks = self.g.finder.signals, self.g.limits, self.g.tasks
        self.stamp = time.perf_counter()

    def _watch(self):
        while time.perf_counter() - self.used < 5:           # ends by itself when the drive is over
            time.sleep(0.4)
            try:
                self._scan()
            except (GameLost, TypeError, OSError):
                if not getattr(self.g, "h", True):
                    return

    @property
    def fresh(self):
        return time.perf_counter() - self.stamp < 8

    def update(self, now, x, y, reach=SIGHT):
        """Positions and speeds of everything within `reach` metres."""
        self.refresh(now)
        out = []
        for kind, actor, root in self.rows:
            h = self.past.get(actor)
            if h and h[-1][3] and now - h[-1][0] < 1.0:
                continue                                 # far away: look again in a second
            try:
                if self.g.get(actor + 0x130, "Q") != root:
                    continue                             # gone since the list was made
                qx, qy, qz, qw, px, py, pz = self.g.get(root + 0x1C0, "7f")
                radius = self.g.get(root + 0x118, "f") / 100
            except GameLost:
                continue
            px, py = px / 100, py / 100
            if not (abs(px) < 1e5 and abs(py) < 1e5):
                continue
            far = math.hypot(px - x, py - y) > reach or abs(pz / 100 - self.g.z) > 5      # bridges, tunnels
            if h is None or far or h[-1][3] or math.dist(h[-1][1:3], (px, py)) > 6:
                h = self.past[actor] = collections.deque(maxlen=12)
            yaw = math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz))
            h.append((now, px, py, far, yaw))
            if far:
                continue
            while now - h[0][0] > 0.45 and len(h) > 2:
                h.popleft()
            dt = now - h[0][0]
            vx, vy = ((px - h[0][1]) / dt, (py - h[0][2]) / dt) if dt > 0.12 else (0.0, 0.0)
            turn = (yaw - h[0][4] + math.pi) % (2 * math.pi) - math.pi if dt > 0.12 else 0.0
            half = max(2.2, min(6.5, radius)) if kind == "car" else None
            out.append(Thing(kind, px, py, yaw, vx, vy, half, 1.25 if half and half > 3.4 else None,
                             max(-1.2, min(1.2, turn / dt)) if turn else 0.0))
        self.things = out
        return out


def test():
    road = [(float(i), 0.0) for i in range(120)]
    car, person = (lambda *a, **k: Thing("car", *a, **k)), (lambda *a, **k: Thing("person", *a, **k))
    v = 30 / 3.6
    cases = [
        ("empty road: go", [], v, lambda c: c > 50),
        ("parked car 40 m ahead: slowing allowed", [car(40, 0)], v, lambda c: 8 < c < 13),
        ("stopped car 8 m ahead: nearly stop", [car(8, 0)], v, lambda c: c < 2),
        ("queue touching: stop", [car(5, 0)], 0, lambda c: c == 0),
        ("car ahead at our speed, 12 m: follow", [car(12, 0, vx=8.3)], v, lambda c: 7 < c < 13),
        ("oncoming car in the next lane: go", [car(30, -3.1, math.pi, -8)], v, lambda c: c > 50),
        ("parked car at the kerb: go", [car(20, 2.6)], v, lambda c: c > 50),
        ("car behind: go", [car(-6, 0, vx=9)], v, lambda c: c > 50),
        ("person standing on the pavement: go", [person(15, 2.6)], v, lambda c: c > 50),
        ("person in our lane 12 m ahead: brake", [person(12, 0.5)], v, lambda c: c < 6),
        ("person walking into our path: brake", [person(15, 3.2, vy=-1.6)], v, lambda c: c < 7),
        ("person walking away from the road: go", [person(15, 2.6, vy=1.5)], v, lambda c: c > 50),
        ("car crossing in front: brake", [car(16, -12, math.pi / 2, 0, 7)], v, lambda c: c < 8),
        ("long truck sideways across: brake", [car(20, 5, math.pi / 2, half=6, wide=1.25)], v, lambda c: c < 9),
    ]
    bad = 0
    for name, things, speed, ok in cases:
        c, _, gap = safe_speed(road, 0, speed, things)
        good = ok(c)
        bad += not good
        print("PASS" if good else "FAIL", f"{name}  (limit {c * 3.6:.0f} km/h, gap {gap})")
    for name, first, lead in (("stops behind a parked car", 60.0, 0.0), ("follows a slower car", 25.0, 4.0)):
        x, s, o, least, t = 0.0, v, first, 99.0, 0.0
        while t < 30:
            c, _, _ = safe_speed([(x + i, 0.0) for i in range(100)], 0, s, [car(o, 0, vx=lead)])
            want = min(v, c)
            s = max(0.0, s + max(-4.0, min(1.5, (want - s) * 2)) * 0.05)
            x, o, t = x + s * 0.05, o + lead * 0.05, t + 0.05
            least = min(least, o - 2.4 - x - NOSE)
        good = least > 1.0
        bad += not good
        print("PASS" if good else "FAIL", f"{name}  (closest {least:.1f} m, ended at {s * 3.6:.0f} km/h)")
    # what made it jerky: traffic in the next lane on a bend, and a 30 % jump when a car ahead is a bit close
    bend = [(120 * math.sin(i / 120), 120 * (1 - math.cos(i / 120))) for i in range(130)]
    a = 40 / 120                                              # the next lane, outside of the bend
    other = car(123.3 * math.sin(a), 120 - 123.3 * math.cos(a), a + math.pi, -9 * math.cos(a), -9 * math.sin(a))
    c = safe_speed(bend, 0, v, [other])[0]
    bad += not c > 50
    print("PASS" if c > 50 else "FAIL", f"oncoming car in the next lane on a bend: go  (limit {c * 3.6:.0f} km/h)")
    steps = [safe_speed(road, 0, 12.0, [car(g, 0, vx=10.0)], 4.0, 3.0, 0.5)[0] for g in (12.6 + 0.1 * i for i in range(60))]
    jump = max(abs(q - p) for p, q in zip(steps, steps[1:]))
    bad += not jump < 0.6
    print("PASS" if jump < 0.6 else "FAIL", f"following: the speed changes smoothly with the gap  (biggest step {jump:.2f} m/s)")
    from modes import MAD_MAX, Pedals
    for name, need, ok in (("brake builds up gently when nothing is close", 0.0, lambda b: b < 0.65),
                           ("brakes hard at once when a collision needs it", 6.0, lambda b: b > 0.7),
                           ("without knowing, brakes as hard as the speed asks", None, lambda b: b > 0.7)):
        p = Pedals()
        for _ in range(15):                                   # 0.15 s
            b = p.step(15.0, 8.0, 25.0, MAD_MAX, 0.01, need)[1]
        bad += not ok(b)
        print("PASS" if ok(b) else "FAIL", f"{name}  (brake {b:.2f})")
    return bad


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.exit(1 if test() else 0)
    g = Game()
    g.feed()
    w = World(g)
    took = []
    for _ in range(25):
        s = g.state()
        t0 = time.perf_counter()
        w.update(t0, s["x"], s["y"])
        took.append(time.perf_counter() - t0)
        time.sleep(0.05)
    print(f"{len(w.things)} in sight, {1000 * max(took[1:]):.1f} ms per look at worst")
    c, q = math.cos(s["yaw"]), math.sin(s["yaw"])
    for t in sorted(w.things, key=lambda t: math.hypot(t.x - s["x"], t.y - s["y"]))[:12]:
        dx, dy = t.x - s["x"], t.y - s["y"]
        print(f"{t.kind:7} ahead {dx * c + dy * q:6.1f}  right {-dx * q + dy * c:6.1f}  "
              f"{math.hypot(t.vx, t.vy) * 3.6:4.0f} km/h  half length {t.half:.1f}")
    g.close()
