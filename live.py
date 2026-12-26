"""Live feed of the whole drive, read from the game: no screenshots needed.

  python live.py          where the car is, route, mission, lights, speed limit, traffic (JSON)
  python live.py --test   checks the traffic light rules without the game
"""
import json
import math
import struct
import sys
import time

from driver import grip, resample
from game import Game, GameLost
from lights import Timer, next_light, signals
from modes import MODES, UNDER, Lanes
from mission import mission, speed_limit
from street import BUMP
from world import NOSE, SOFT, World, required, safe_speed

FREE = 99.0
RACE = 170.0         # km/h, the same for ULTIMATE, which brakes harder
FAST = 120.0         # km/h, the most when no speed limit applies: it can still stop within what it sees
EASE = 9.0           # km/h a second: how quickly a smaller allowance over the limit (police) takes hold
EARLY = 6.0          # m/s^2, what ULTIMATE plans on for bends seen ahead; less in a weak car (vehicle.strength)
GENTLE = 2.2         # m/s^2, the braking planned on for lights, limits, bends and turns seen well ahead


def light_speed(light, speed, left, held, soft=SOFT, ease=None):
    """Speed allowed by the next light, m/s. `left`: seconds until it changes, if known.
    `held`: seconds it has shown this state while we watched."""
    if not light:
        return FREE
    state = light["state"]
    nose = light["distance"] - NOSE             # bumper to stop line
    if nose < -1.0:
        return FREE                             # already over the line: clear the junction
    room = max(0.0, nose - 2.6)
    stop = 0.0 if room < 0.3 else math.sqrt(2 * min(soft, ease or soft) * room)
    can_stop = room > speed * speed / (2 * soft * 1.3)
    if state == "red":
        return stop
    if state == "yellow" and held > 6:          # flashing, not changing: go with care
        return 15 / 3.6
    if state == "yellow" or light.get("raw") == 5:
        return stop if can_stop else FREE
    if state == "green":
        if left is not None and can_stop and nose / max(speed, 3.0) > left + 0.5:
            return max(stop, 3.0)               # will change before we arrive: ease off
        return FREE
    return 20 / 3.6                             # switched off or unknown


class Senses:
    """Turns the live feed into one speed and the reason for it."""

    own_traffic = False             # style.py looks after cars and people itself

    def __init__(self, game, lanes=None, city=None):
        self.g = game
        self.lanes = lanes or Lanes(load=False)
        self.world = World(game)
        self.timer = Timer()
        self.since = {}
        self.light, self.left, self.limit = None, None, None
        self.thing, self.gap = None, None
        self.want, self.ceiling = 0.0, 0.0
        self.need = 0.0                     # m/s^2 of braking needed now, for the pedals
        self.over, self.stamp = None, -99.0
        self.coming, self.looked, self.driven = [], -99.0, 0.0
        if city is None and game is not None:
            try:
                import citymap
                city = citymap.load()
            except Exception as e:          # without the map: as before, from signs and traffic
                print("no city map:", e, flush=True)
        self.city = self.lanes.city = city

    def update(self, now, x, y, speed, path, near, mode=MODES[1], base=None, yaw=None, over=0.0, wild=False):
        """(speed in m/s, reason). `path` has a point every metre, the car is at path[near].
        over: km/h allowed above the speed limit, None = no limit. wild: faster still, and lights do not count."""
        w = self.world
        w.update(now, x, y)
        self.lanes.watch(w.things)
        close = [r for r in w.signals if abs(float(r[2]) - x) < 175 and abs(float(r[3]) - y) < 175]
        sigs = signals(self.g, close)
        for q in sigs:
            self.timer.feed(now, q["address"], q["state"])
            old = self.since.get(q["address"])
            if old is None or old[0] != q["state"]:
                self.since[q["address"]] = (q["state"], now)
        self.light = None if wild else next_light(path[near:near + 170], sigs)
        held, self.left = 0.0, None
        if self.light:
            a = self.light["address"]
            self.light["raw"] = next(q["raw"] for q in sigs if q["address"] == a)
            held, self.left = now - self.since[a][1], self.timer.remaining(a)
        known = [v for v in (speed_limit(self.g, a) for a in w.limits) if v]
        self.limit = min(known) if known else None
        known_here = self.city and yaw is not None and not self.limit and self.city.limit(x, y, yaw)
        limit = self.limit or known_here or 30             # no sign readable: be careful
        if over is not None and self.over is not None and now - self.stamp < 1.0:
            over = max(over, self.over - EASE * (now - self.stamp))        # ease down, no stab at the brake
        dt = min(0.5, max(0.0, now - self.stamp))
        self.over, self.stamp = over, now
        self.ceiling = ((RACE if wild else FAST) if over is None else min(FAST, limit + over)) / 3.6
        if yaw is not None and self.limit and speed > 1:
            self.lanes.learn_limit(x, y, yaw, limit)
        if over is None:
            best, why = self.ceiling - UNDER, "no speed limit"
        else:
            best = min(self.ceiling - UNDER, self.lanes.limit_speed(base or path, near, limit, mode.brake, over) * mode.share)
            why = f"limit {limit}" + (f" + {over:.0f}" if over else "")
        self.want = best
        if self.city:
            v, what = self.ahead(now, base or path, near, speed, dt, mode, over)
            if v < best:
                best, why = v, what
        v = light_speed(self.light, speed, self.left, held, mode.brake * 0.9, GENTLE)
        self.need = 0.0
        if self.light and v < speed:
            self.need = speed * speed / (2 * max(1.0, self.light["distance"] - NOSE - 1.0))
        if v < best:
            best, why = v, f"{self.light['state']} light" + (f", {self.left:.0f} s" if self.left is not None else "")
        v, self.thing, self.gap = self.traffic(path, near, speed, mode)
        if v < speed + 0.5:
            self.need = max(self.need, required(speed, self.thing, self.gap, yaw))
        if v < best:
            best, why = v, f"{self.thing.kind} ahead, {self.gap:.0f} m"
        return best, why

    def ahead(self, now, line, near, speed, dt, mode, over):
        """(speed, reason) from what the city map says is coming: one early, gentle curve."""
        self.driven += max(0.0, speed) * dt
        if now - self.looked > 0.25:
            self.coming, self.looked, self.driven = self.city.ahead(line, near), now, 0.0
        best, why = FREE, ""
        brake = EARLY if over is None and mode.name == "ULTIMATE" else min(GENTLE, mode.brake)
        for q in self.coming:
            dist = q["dist"] - self.driven
            if q["kind"] == "limit" and over is not None and q.get("kmh"):
                v, name = (q["kmh"] + over - 2) / 3.6, f"limit {q['kmh']} soon"
            elif q["kind"] == "bend":
                v, name = math.sqrt((grip(q["radius"]) if over is None and mode.name == "ULTIMATE" else mode.side) * max(8.0, q["radius"])), "bend coming"
            elif q["kind"] == "junction" and q["turn"] != "straight" and abs(q["angle"]) > 55:
                v, name = max(6.5, math.sqrt(mode.side * 12.0)), "turn coming"
            elif q["kind"] == "speed_bump" and over is not None:
                v, name = BUMP, "speed bump coming"
            else:
                continue
            v = math.sqrt(v * v + 2 * brake * max(0.0, dist - 6.0))
            if v < best:
                best, why = v, name
        return best, why

    def hold_back(self, cap, speed):
        """Behind something standing: keep room to steer round it, without braking hard for that."""
        gap = self.gap
        if gap > 7.5:
            return min(cap, math.sqrt(5.0 * (gap - 7.5) + (0.0 if speed < 1.5 else 9.0)))
        if speed < 1.5:
            return 0.0
        return min(cap, math.sqrt(5.0 * max(0.0, gap - 4.0)))

    def traffic(self, path, near, speed, mode, side=None):
        if self.own_traffic:
            return FREE, None, None
        return safe_speed(path, near, speed, self.world.things, mode.brake * 0.9, mode.gap, mode.headway, mode.name == "ULTIMATE", side)


def report(watch=1.0):
    g = Game()
    try:
        g.feed()
        return _report(g, watch)
    finally:
        g.close()


def _report(g, watch):
    s = g.state()
    here = (s["x"], s["y"])
    route = g.route()
    out = dict(position=dict(x=round(here[0], 1), y=round(here[1], 1), heading=round(math.degrees(s["yaw"]))),
               game_in_front=g.focused())
    path = []
    if len(route) > 1:
        i = min(range(min(len(route), 60)), key=lambda j: math.dist(route[j], here))
        path = resample([here] + route[i + 1:], 1.0, 1e9)
    senses, why, cap, first = Senses(g), "", None, None
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < watch:
        now = time.perf_counter()
        s = g.state()
        first = first or (now, s["x"], s["y"])
        if len(path) > 2:
            cap, why = senses.update(now, s["x"], s["y"], 0.0, path, 0)
        else:
            senses.world.update(now, s["x"], s["y"])
        time.sleep(0.1)
    out["speed_kmh"] = round(3.6 * math.dist(first[1:], (s["x"], s["y"])) / max(0.1, now - first[0]), 1)
    out["speed_limit"] = senses.limit
    out["mission"] = mission(g, senses.world.tasks) if senses.world.tasks else None
    out["route"] = dict(metres_left=len(path), ends_at=[round(v) for v in route[-1]]) if path else None
    if path:
        lights, at = [], 0
        sigs = signals(g, senses.world.signals)
        while at < len(path) - 2 and len(lights) < 12:       # every light along the whole route
            q = next_light(path[at:at + 90], [z for z in sigs if z["address"] not in [k["id"] for k in lights]])
            if q:
                lights.append(dict(metres=round(at + q["distance"]), state=q["state"], id=q["address"]))
            else:
                at += 60
        out["lights_on_route"] = sorted(lights, key=lambda q: q["metres"])
        out["next_light"], out["seconds_to_change"] = senses.light, senses.left
        out["would_drive_at_kmh"], out["because"] = round(cap * 3.6), why
    c, q = math.cos(s["yaw"]), math.sin(s["yaw"])
    near = sorted(senses.world.things, key=lambda t: math.dist((t.x, t.y), here))
    out["around"] = dict(cars=sum(t.kind == "car" for t in near), people=sum(t.kind == "person" for t in near),
                         nearest=[dict(kind=t.kind, ahead=round((t.x - s["x"]) * c + (t.y - s["y"]) * q, 1),
                                       right=round(-(t.x - s["x"]) * q + (t.y - s["y"]) * c, 1),
                                       kmh=round(math.hypot(t.vx, t.vy) * 3.6)) for t in near[:8]])
    return out


def test():
    v = 30 / 3.6
    L = lambda state, d, raw=None: dict(state=state, distance=d, raw=raw)
    cases = [
        ("no light: go", None, v, None, 0, lambda c: c > 50),
        ("green: go", L("green", 30), v, None, 0, lambda c: c > 50),
        ("red 60 m away: no hurry to brake", L("red", 60), v, None, 0, lambda c: 11 < c < 17),
        ("red 15 m away: slowing", L("red", 15), v, None, 0, lambda c: 4 < c < 7.5),
        ("red at the line: stop", L("red", 3), 0, None, 0, lambda c: c == 0),
        ("red but already over the line: clear the junction", L("red", 1), 3, None, 0, lambda c: c > 50),
        ("yellow with room: stop", L("yellow", 35), v, None, 1, lambda c: c < 11.5),
        ("yellow too close to stop: go", L("yellow", 8), v, None, 1, lambda c: c > 50),
        ("green about to end, with room: stop", L("green", 35, 5), v, None, 1, lambda c: c < 11.5),
        ("green will end before we arrive: ease off", L("green", 60), v, 3.0, 0, lambda c: c < 17),
        ("green lasts long enough: go", L("green", 40), v, 9.0, 0, lambda c: c > 50),
        ("flashing yellow: go slowly", L("yellow", 20), v, None, 9, lambda c: 3 < c < 6),
        ("light switched off: go slowly", L("off", 20), v, None, 0, lambda c: 4 < c < 7),
    ]
    bad = 0
    for name, light, speed, left, held, ok in cases:
        c = light_speed(light, speed, left, held)
        bad += not ok(c)
        print("PASS" if ok(c) else "FAIL", f"{name}  ({c * 3.6:.0f} km/h)")
    x, s, t = 0.0, v, 0.0                                   # drive up to a red light at 70 m
    while t < 25:
        s = max(0.0, s + max(-4.0, min(1.5, (min(v, light_speed(L("red", 70 - x), s, None, t)) - s) * 2)) * 0.05)
        x, t = x + s * 0.05, t + 0.05
    good = 0.2 < 70 - x - NOSE < 3 and s < 0.1
    bad += not good
    print("PASS" if good else "FAIL", f"stops at a red light  (bumper {70 - x - NOSE:.1f} m before the line)")
    return bad


if __name__ == "__main__":
    if "--test" in sys.argv:
        sys.exit(1 if test() else 0)
    try:
        print(json.dumps(report(), indent=1))
    except (GameLost, struct.error) as e:
        sys.exit(f"No live data: {e}")
