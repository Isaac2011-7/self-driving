"""Which car the player is in, and its size, read from the game. Reads only.

Cars differ most in how they brake and pull: the Halcyon does both with less than half the strength of the
Parallax. Learner measures it while driving and keeps it in cars.json.

  python vehicle.py     the car right now
"""
import collections
import json
import math
import os
import struct

import live
import modes
import style
import ultimate
import unstick
import world
from game import Game, GameLost


FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cars.json")
# (hardest braking m/s^2, braking per pedal, m/s^2 at full gas), measured in the drive logs of 22 December
KNOWN = {"Parallax": (15.5, 20.0, 5.7), "Halcyon": (6.4, 6.6, 2.6)}
CAREFUL = (5.5, 7.5, 2.6)           # a car not driven before: count on little, until it is measured


def power(name):
    """(hardest braking, braking per pedal, pull) of this car."""
    try:
        with open(FILE) as fh:
            most, bite, pull = json.load(fh)[name]
        if 3 < most < 17 and 3 < bite < 25 and 1 < pull < 9:
            return most, bite, pull
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return KNOWN.get(name, CAREFUL)


def strength(most, bite, pull):
    """Plan with what this car can do. For a strong car these are the numbers everything was tuned with."""
    modes.BITE = bite
    style.BRAKE, style.HARD, style.SOFT = min(9.0, 0.8 * most), min(7.0, 0.8 * most), min(6.0, 0.8 * most)
    style.ACC = min(4.5, 0.8 * pull)
    style.VTOP = min(47.0, math.sqrt(2 * style.BRAKE * 125))       # it can stop within what it plans ahead
    ultimate.BRAKE, ultimate.ACC = min(4.5, 0.7 * most), min(4.0, 0.7 * pull)
    unstick.EASE, unstick.PULL = min(6.0, 0.8 * most), min(4.5, 0.8 * pull)
    live.EARLY = min(6.0, 0.7 * most)


class Learner:
    """Measures braking and pull from the drive itself. Hills and bumps cancel out in the middle of many samples."""

    def __init__(self, spec):
        self.spec, self.window = spec, collections.deque()
        self.seen = {k: collections.deque(maxlen=120) for k in ("brake", "bite", "pull")}
        self.new = False

    def step(self, now, speed, gas, brake):
        """Call some 20 times a second. True when the car turned out to be different: spec has the new numbers."""
        q = self.window
        if q and now - q[-1][0] > 0.2:
            q.clear()
        q.append((now, speed, gas, brake))
        while now - q[0][0] > 0.6:
            q.popleft()
        if len(q) < 8 or now - q[0][0] < 0.45 or speed < 4.0:
            return False
        late = [p for p in q if now - p[0] < 0.35]              # the pedal takes a moment to work
        slow = (late[0][1] - speed) / max(0.05, now - late[0][0])
        brakes, gases = [p[3] for p in q], [p[2] for p in q]
        if min(brakes) > 0.93 and 2.0 < slow < 18.0:
            kind, value = "brake", slow
        elif 0.12 < min(brakes) and max(brakes) < min(0.5, 1.15 * min(brakes) + 0.02) and 0.5 < slow < 11.0:
            kind, value = "bite", slow / (sum(brakes) / len(brakes))
        elif min(gases) > 0.97 and max(brakes) == 0.0 and speed < 20.0 and 0.5 < -slow < 9.0:
            kind, value = "pull", -slow
        else:
            return False
        seen = self.seen[kind]
        seen.append(value)
        mid, have = sorted(seen)[len(seen) // 2], self.spec[kind]
        if len(seen) >= (12 if mid < have else 50) and abs(mid - have) > 0.12 * have:       # weaker is believed sooner
            low, high = dict(brake=(3.5, 15.5), bite=(3.5, 20.0), pull=(1.2, 8.0))[kind]
            self.spec[kind], self.new = max(low, min(high, mid)), True
            return True
        return False

    def save(self):
        if not self.new or self.spec["name"] == "unknown car":
            return
        try:
            with open(FILE) as fh:
                cars = json.load(fh)
        except (OSError, ValueError):
            cars = {}
        cars[self.spec["name"]] = [round(self.spec[k], 2) for k in ("brake", "bite", "pull")]
        with open(FILE + ".tmp", "w") as fh:
            json.dump(cars, fh)
        os.replace(FILE + ".tmp", FILE)


def _text(g, addr):
    p, n, cap = g.get(addr, "Qii")
    return g.raw(p, 2 * (n - 1)).decode("utf-16-le") if p and 1 < n <= min(cap, 200) else ""


def describe(g):
    """name, wheelbase, rear (axle behind the origin), tyre (largest angle, degrees), half, width: metres;
    brake, bite, pull: see power()."""
    car = g.addr[0]
    out = dict(name="unknown car", wheelbase=2.95, rear=1.39, tyre=38.0, half=2.35, width=0.95)
    try:
        data = g.get(car + 0x658, "Q")
        name = _text(g, data + 0xC0) or _text(g, data + 0xB0)
        axles = g.get(car + 0x390, "Q")
        front, back = g.get(axles, "Q"), g.get(axles + 8, "Q")
        hub = lambda axle: g.get(g.get(axle + 0x210, "Q") + 0x360, "3f")
        f, r = hub(front), hub(back)
        base, tyre = (f[0] - r[0]) / 100, g.get(front + 0x228, "f")
        if 2.0 < base < 4.5 and 20 < tyre < 60 and 0.5 < -r[0] / 100 < 3:
            out.update(name=name or out["name"], wheelbase=base, rear=-r[0] / 100, tyre=tyre,
                       half=base / 2 + 0.95, width=max(0.95, abs(f[1]) / 100 + 0.22))
    except (GameLost, struct.error, UnicodeError):
        pass
    out["brake"], out["bite"], out["pull"] = power(out["name"])
    return out


def fit(brain, spec):
    """Use this car's size for steering and for keeping clear of others."""
    brain.wheelbase, brain.rear, brain.ratio = spec["wheelbase"], spec["rear"], 450 / spec["tyre"]
    world.HALF_WIDTH = spec["width"]
    ultimate.WHEELBASE, ultimate.REAR = spec["wheelbase"], spec["rear"]
    for m in (world, modes, live):
        m.NOSE = spec["half"]
    if "brake" in spec:
        strength(spec["brake"], spec["bite"], spec["pull"])


if __name__ == "__main__":
    g = Game()
    g.feed()
    print({k: round(v, 2) if isinstance(v, float) else v for k, v in describe(g).items()})
    g.close()