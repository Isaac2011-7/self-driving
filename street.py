"""Speed bumps, police and turn signals. Only the signals act on the game: they press Q or E like a player.

  python street.py        what is around right now
"""
import ctypes as C
import math
import struct
import time

from driver import wrap
from game import GameLost

BUMP = 38 / 3.6             # the game damages the car from 45 km/h
LIGHTS, STATE = 0x490, 0xB3        # car -> lights component -> 0 off, 1 left, 2 right, 3 hazard
SCAN = {1: 0x10, 2: 0x12}          # Q, E


class Marks:
    """Finds speed bumps and police. Used in scout.py's own process."""

    def __init__(self):
        self.at, self.bumps, self.cops = -99.0, [], []

    def look(self, g, finder, x, y):
        now = time.time()
        if now - self.at > 5:                       # the list; more of the city loads as we drive
            self.at = now
            bumps, cops = [], []
            finder.player()
            for level in finder.pointers(finder.world + 0x138, 2000):
                for a in finder.pointers(level + 0x98) if level else ():
                    if a < 0x10000:
                        continue
                    try:
                        n = finder.class_name(a)
                        if n == "BP_SpeedBump_C":
                            bumps.append(tuple(v / 100 for v in g.get(g.get(a + 0x130, "Q") + 0x1D0, "2f")))
                        elif n == "BP_StationaryPolice_C":
                            cops.append((a, g.get(a + 0x230, "Q")))
                        elif n == "BP_AICar_NPC_PoliceCar_C":
                            cops.append((a, g.get(a + 0x5F0, "Q")))
                    except (GameLost, struct.error, UnicodeError):
                        continue
            self.bumps, self.cops = bumps, cops
        near = [b for b in self.bumps if abs(b[0] - x) < 200 and abs(b[1] - y) < 200]
        police = []
        for a, box in self.cops:                    # the box in which they can fine you: (x, y, half x, half y)
            try:
                px, py, _, ex, ey, _ = (v / 100 for v in g.get(box + 0x100, "6f"))
                if not (0.5 < ex < 200 and 0.5 < ey < 200):
                    px, py = (v / 100 for v in g.get(g.get(a + 0x130, "Q") + 0x1D0, "2f"))
                    ex = ey = 30.0
                if abs(px - x) < 260 and abs(py - y) < 260:
                    police.append((px, py, ex, ey))
            except (GameLost, struct.error):
                continue
        return near, police


def police_ahead(police, x, y, yaw):
    """Metres to the nearest box where police can fine you, 0 inside it; 999 without one or behind us."""
    best = 999.0
    for px, py, ex, ey in police:
        dx, dy = px - x, py - y
        d = math.hypot(max(0.0, abs(dx) - ex), max(0.0, abs(dy) - ey))
        if d < 8 or dx * math.cos(yaw) + dy * math.sin(yaw) > 0:
            best = min(best, d)
    return best


def bump_speed(bumps, path, near, soft, over=BUMP):
    """Speed allowed by the bumps on our line."""
    best = 99.0
    end = min(len(path), near + 140)
    for bx, by in bumps:
        j = min(range(max(0, near - 3), end, 3), key=lambda i: (path[i][0] - bx) ** 2 + (path[i][1] - by) ** 2, default=None)
        if j is not None and math.dist(path[j], (bx, by)) < 2.9:
            best = min(best, math.sqrt(over ** 2 + 2 * soft * 0.7 * max(0.0, j - near - 6)))
    return best


def signal(path, base, near, speed):
    """1 left, 2 right, 0 none: for the next junction, or for a lane change now."""
    n = min(len(path), len(base))
    if n < near + 12:
        return 0
    reach = int(max(22.0, min(60.0, speed * 3.0)))
    head = lambda q, i: math.atan2(q[min(i + 4, n - 1)][1] - q[i][1], q[min(i + 4, n - 1)][0] - q[i][0])
    h0 = head(base, near)
    for j in range(near + 4, min(n - 5, near + reach), 4):
        turn = wrap(head(base, j) - h0)
        if abs(turn) > 0.6:
            return 2 if turn > 0 else 1

    def aside(i):
        h = head(base, min(i, n - 6))
        return -(path[i][0] - base[i][0]) * math.sin(h) + (path[i][1] - base[i][1]) * math.cos(h)
    move = aside(min(n - 6, near + int(max(12.0, speed * 1.3)))) - aside(near)
    return 0 if abs(move) < 1.3 else 2 if move > 0 else 1


class Blinkers:
    def __init__(self, g):
        self.g, self.pressed, self.held, self.since = g, -9.0, 0, 0.0
        self.want, self.keep, self.misses, self.mine = 0, 0.0, 0, False
        u = C.WinDLL("user32")
        self.key = lambda scan, up: u.keybd_event(0, scan, 0x8 | (0x2 if up else 0), 0)

    def state(self):
        return self.g.get(self.g.get(self.g.addr[0] + LIGHTS, "Q") + STATE, "B")

    def step(self, now, want):
        """Call some 20 times a second while the game is in front."""
        if self.held:                               # let the key go again
            if now - self.pressed > 0.07:
                self.key(self.held, True)
                self.held = 0
            return
        if want:
            self.want, self.keep = want, now + 0.8  # no flicker
        elif now > self.keep:
            self.want = 0
        if now - self.pressed < 0.5 or self.misses > 6:
            return
        have = self.state()
        if have == 3 or have == self.want or (have and not self.want and not self.mine):
            self.misses = 0
            return
        side = self.want or have                    # the same key again switches it off
        self.held, self.pressed, self.mine = SCAN[side], now, bool(self.want)
        self.misses += 1
        self.key(self.held, False)

    def off(self):
        if self.held:
            self.key(self.held, True)
            self.held = 0
        try:
            have = self.state()
            if self.mine and have in SCAN:
                self.key(SCAN[have], False)
                time.sleep(0.05)
                self.key(SCAN[have], True)
        except (GameLost, struct.error):
            pass


if __name__ == "__main__":
    from finder import Finder
    from game import Game
    g = Game()
    f = Finder(g, GameLost)
    p = f.player()
    if p:
        g.addr = p[0]
        s = g.get(p[0][1] + 0x1D0, "2f")
        m, t = Marks(), time.perf_counter()
        bumps, police = m.look(g, f, s[0] / 100, s[1] / 100)
        print(f"{1000 * (time.perf_counter() - t):.0f} ms; bumps near {len(bumps)} of {len(m.bumps)}, police near",
              [[round(v, 1) for v in q] for q in police], "of", len(m.cops), "| signal state", Blinkers(g).state())
        m.look(g, f, 0, 0)
    g.close()