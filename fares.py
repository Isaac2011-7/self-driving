"""What the current taxi fare is doing, read from the game. Reads only.

  python fares.py           the fare right now
"""
import json
import math
import struct
import threading
import time
import traceback

from game import Game, GameLost
from mission import mission

START, DRIVING, END = 1, 2, 3


def marker(g, a):
    root = g.get(a + 0x130, "Q")
    qx, qy, qz, qw, x, y, z = g.get(root + 0x1C0, "7f")
    mesh = g.get(a + 0x250, "Q")
    out = dict(id=a, cls=g.finder.class_name(a), type=g.get(a + 0x298, "B"), task=g.raw(a + 0x270, 16).hex(),
               x=round(x / 100, 2), y=round(y / 100, 2), z=round(z / 100, 1),
               yaw=round(math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz)), 3))
    if mesh:
        mx, my, _, ex, ey, _ = g.get(mesh + 0x100, "6f")        # world bounds: centre, half size
        out.update(cx=round(mx / 100, 2), cy=round(my / 100, 2), ex=round(ex / 100, 2), ey=round(ey / 100, 2))
    return out


def fare(g, markers):
    """Current fare: active, and the markers that belong to it."""
    m = mission(g, g.tasks) if g.tasks else None
    mine = []
    for a in markers:
        try:
            q = marker(g, a)
        except (GameLost, struct.error, UnicodeError):
            continue
        q["ours"] = bool(m) and q["task"] == m["id"]
        mine.append(q)
    return dict(active=bool(m), task=m["id"] if m else "", mission=m, markers=mine, boarding=boarding(g))


def boarding(g):
    """The game has taken the controls: people are getting in or out. (Engine start, blinkers and camera locked.)"""
    inp = g.addr[2]
    return bool(g.get(inp + 0xE8, "B") and g.get(inp + 0xFA, "B") and g.get(inp + 0xFC, "B"))

# the game's ETrafficLaw, in order, in words for the status line
LAWS = ("stop before a crossing", "no turn signal", "overtaking where forbidden", "red light", "against the traffic",
        "wrong car lights", "speeding 20+ over", "speeding 40+ over", "speeding 60+ over", "on the pavement",
        "on the grass", "on a bike lane", "knock", "knock with a parked car", "knock with a car", "crash",
        "crash with a parked car", "crash with a car", "hit a person", "hit a person", "hit a person",
        "hit a person at a crossing")


def client(g):
    """(patience 0 to 100, the passenger's UClientComponent), or (None, 0) when it cannot be read.

    Under 50 they are annoyed, under 25 angry. What costs it, from the game's own tables (rushed passenger /
    normal): 20+ km/h over the limit 15/10, red light 9/6, pavement, grass or against traffic 7/5 (again every
    5 s), a knock 7/5 (again every 2 s), a crash 14/10, a person 100; and staying under 25 km/h (rushed: after
    10 s, 2 every 10 s; normal: after 35 s, 1). Turn signals, crossings, overtaking and bike lanes are switched off."""
    p, n, cap = g.get(g.addr[0] + 0x980, "Qii")               # seats: name, side, who
    found = []
    for i in range(n if p and 0 < n <= min(cap, 16) else 0):
        try:                                                  # one odd seat must not hide the others
            who = g.get(p + 32 * i + 0x10, "Q")
            c = g.get(who + 0x2C8, "Q") if who > 0x10000 else 0
            if c > 0x10000 and g.get(c + 0xD0, "Q"):          # only real passengers have patience data
                level, most = g.get(c + 0x214, "i"), g.get(c + 0xC8, "i")
                if 0 < most <= 1000 and 0 <= level <= most:
                    found.append((100 * level // most, c))
        except (GameLost, struct.error):
            continue
    return min(found) if found else (None, 0)


def patience(g):
    """The passenger's patience, 0 to 100, or None when it cannot be read."""
    return client(g)[0]


def broken(g):
    """The game's own lists of the laws we broke, in order: (this ride, free driving), or None if not readable.

    The passenger's trackers (client + 0x150) cannot tell: ULawPatienceDropTracker::DropPatience puts the count back
    to 0 in the same call that takes the points, and cools down only for laws that must be broken several times.
    UBonusLawExperienceEvaluator::AddDisobeyed notes the law here first and then tells the passenger.
    From the machine code of v1.18; not yet seen in a running game."""
    try:
        f = g.finder
        who = f.pointers(g.get(f.world + 0x180, "Q") + 0x38, 4)
        comp = g.get(g.get(who[0] + 0x30, "Q") + 0x5D0, "Q")              # player controller: UTrafficLawComponent
        out = []
        for at in (0x120, 0x118):                                         # TaskBonusLawEvaluator, FreeRide...
            book = g.get(comp + at, "Q")
            p, n, cap = g.get(book + 0x78, "Qii") if book else (0, 0, 0)  # Disobeyed: TArray<ETrafficLaw>
            laws = tuple(g.raw(p, n)) if p and 0 < n <= cap and n <= 5000 else ()
            if any(k >= len(LAWS) for k in laws) or not 0 <= n <= cap:
                return None
            out.append(laws)
        return tuple(out)
    except (GameLost, struct.error, IndexError, AttributeError, OverflowError):
        return None


def blame(before, after):
    """Why patience dropped between two looks at broken(). Says so when it is not known."""
    if after is None or before is None:
        return "cause not readable"
    new = [k for old, now in zip(before, after) for k in (now[len(old):] if now[:len(old)] == old else now)]
    return ", ".join(dict.fromkeys(LAWS[k] for k in new)) or "no rule broken, so probably too slow for them"


def needs(g):
    """What is running low, as text; empty when the car is fine."""
    car, out = g.addr[0], []
    fuel, body = g.get(car + 0x620, "Q"), g.get(car + 0x618, "Q")
    have, full = g.get(fuel + 0xE4, "f"), g.get(fuel + 0x104, "f")
    if full > 1 and 0 <= have / full < 0.20:
        out.append(f"battery or fuel {100 * have / full:.0f}%")
    p, n, cap = g.get(body + 0x1C0, "Qii")
    if p and 0 < n <= min(cap, 32):
        worst = min(100 * now / top for now, top in (g.get(p + 20 * i, "2f") for i in range(n)) if top > 0)
        if worst < 30:
            out.append(f"repairs {worst:.0f}%")
    return ", ".join(out)


def length(route):
    return sum(math.dist(a, b) for a, b in zip(route, route[1:]))


class Fares:
    """Follows the current fare in the background, so the driving loop never waits for it."""
    leg = None                       # (ride, "to_pickup" or "to_destination") while the GPS leads somewhere
    over = False                     # the ride is done: the game lists it until its summary is closed

    def __init__(self, g):
        self.g, self.active, self.free, self.look = g, False, True, False
        self.low, self.ours, self.stop = "", [], False
        self.patience = None
        self.note, self.noted = "", 0.0      # why patience just dropped, for the status line
        self.laws, self.failed = None, set()
        self.aboard = False          # a passenger is in the car, or it cannot be ruled out
        self.safely()
        threading.Thread(target=self.run, daemon=True).start()

    def step(self):
        g = self.g
        m = mission(g, g.tasks) if g.tasks else None
        stage = m["stage"] if m else None
        self.free = not boarding(g)                      # before `leg`: a new leg must not start with the doors open
        self.active = bool(m)
        self.leg = (m["id"], stage) if stage else None
        self.over = self.active and not stage
        self.aboard = self.active and stage != "to_pickup"
        level, who = client(g) if self.aboard else (None, 0)
        laws = broken(g) if who else None
        if level is not None and self.patience is not None and level < self.patience:
            why = blame(self.laws, laws)
            self.note, self.noted = f" (-{self.patience - level}: {why})", time.time()
            print(f"passenger {level}%{self.note}", flush=True)
        elif level is None or time.time() - self.noted > 8:
            self.note = ""
        self.patience, self.laws = level, laws
        self.low = needs(g)
        self.ours = [m for m in fare(g, g.finder.markers())["markers"] if m["ours"]] if self.active and self.look else []
        key = (m["id"] if m else "", stage, self.patience, self.free, g.raw(g.addr[2] + 0xE8, 2).hex() + g.raw(g.addr[2] + 0xF8, 8).hex(), [(m["type"], m["cx"], m["cy"]) for m in self.ours if "cx" in m])
        if key != getattr(self, "key", None):                 # a short diary of the fare, for fixing problems
            self.key = key
            r = g.route()
            with open("fare_events.jsonl", "a") as fh:
                fh.write(json.dumps(dict(t=round(time.time(), 1), key=key, route_end=r[-1] if r else None, note=self.note,
                                         laws=[q[-6:] for q in laws or ()])) + "\n")

    def safely(self):
        """One look. A failure is shown once for each kind, never swallowed, and never ends the thread."""
        try:
            self.step()
        except Exception as e:
            kind = f"{type(e).__name__}: {e}"
            if kind not in self.failed:
                self.failed.add(kind)
                print("fare reading failed:", kind, flush=True)
                traceback.print_exc()

    def run(self):
        while not self.stop:
            time.sleep(0.4)
            self.safely()

    def spot(self, route):
        """Where to stop, (x, y) and direction: the marked box, or else the end of the route."""
        a, b = route[-2] if len(route) > 1 else route[-1], route[-1]
        i = len(route) - 2
        while i > 0 and math.dist(route[i], b) < 4:
            i -= 1
        a = route[max(0, i)]
        h = math.atan2(b[1] - a[1], b[0] - a[0])
        near = [m for m in self.ours if "cx" in m and math.dist((m["cx"], m["cy"]), b) < 25]
        if near:
            m = min(near, key=lambda q: math.dist((q["cx"], q["cy"]), b))
            along = m["yaw"] + math.pi / 2                    # the box is longest across its own heading
            if math.cos(along - h) < 0:
                along += math.pi
            if math.cos(along - h) > 0.7:
                h = along
            b = (m["cx"], m["cy"])
        return b[0], b[1], math.cos(h), math.sin(h)


def approach(route, spot):
    """The route with its last metres led into the stopping place, and 12 m beyond for steering. A place well
    beside the lane is led into over a longer stretch, or the car is still beside it when it gets there."""
    x, y, c, s = spot
    beside = [abs((p[1] - y) * c - (p[0] - x) * s) for p in route
              if math.dist(p, (x, y)) < 30 and -24 < (p[0] - x) * c + (p[1] - y) * s < -8]
    lead = 12 + min(10.0, 3.0 * min(beside, default=0.0))
    keep = [p for p in route if (p[0] - x) * c + (p[1] - y) * s < -lead or math.dist(p, (x, y)) > 30]
    return keep + [(x + c * k, y + s * k) for k in (-4, 0, 6, 12)]


if __name__ == "__main__":
    g = Game()
    g.feed()
    g.state()
    print("patience", patience(g))
    print(json.dumps(fare(g, g.finder.markers()), indent=1)[:3000])
    g.close()