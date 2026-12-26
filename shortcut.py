"""Turns the road graph's quickest way into a line the car can really drive: no hooks, no kinks."""
import math

import scenery
from driver import resample, wrap

ROOMS = (1.75, 1.45)     # metres from the middle of the car to scenery: roomy first
LEAST, LONG = 1.25, 10   # more than LONG metres narrower than this, all told: an alley, no shortcut
RADIUS = 7.0             # tightest bend planned, m


class Ground:
    def __init__(self, line):
        self.cells, self.room = {}, ROOMS[0]
        for i in range(0, len(line), 90):
            for w in scenery.walls_near(*line[i], 110):
                self.cells.setdefault((int(w[0] // 3), int(w[1] // 3)), set()).add(w)

    def free(self, x, y):
        room = self.room
        a, b = int(x // 3), int(y // 3)
        for i in (a - 1, a, a + 1):
            for j in (b - 1, b, b + 1):
                for wx, wy, r in self.cells.get((i, j), ()):
                    if (wx - x) ** 2 + (wy - y) ** 2 < (room + r) ** 2:
                        return False
        return True

    def ok(self, x, y):
        return scenery.on_road(x, y) is True and self.free(x, y)

    def open(self, a, b):
        n = max(1, int(math.dist(a, b)))
        return all(self.ok(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n))


def sharpest(line, skip=0):
    """(largest change of direction within 8 m, where)."""
    best, at = 0.0, 0
    head = [math.atan2(line[i + 2][1] - line[i][1], line[i + 2][0] - line[i][0]) for i in range(len(line) - 2)]
    for i in range(skip, len(head) - 8):
        t = abs(sum(wrap(head[k + 1] - head[k]) for k in range(i, i + 8)))
        if t > best:
            best, at = t, i
    return best, at


def drivable(way, look=45):
    """A smooth 1 m line from `way`, or [] if it needs a turn the car cannot make."""
    if len(way) < 2:
        return []
    line = resample(way, 1.0, 1e9)
    if len(line) < 12:
        return line
    ground = Ground(line)
    for ground.room in ROOMS:
        best = _shape(line, ground, look)
        if sharpest(best, 12)[0] < 8 / RADIUS + 0.35:
            ground.room = LEAST
            return best if sum(not ground.free(*p) for p in best[12:-12]) <= LONG else []
    return []


def _shape(line, ground, look):
    out, i = [line[0]], 0                       # pull the line tight wherever the street is open
    while i < len(line) - 1:
        step = 1
        for j in range(min(len(line) - 1, i + look), i + 6, -3):
            if ground.open(line[i], line[j]):
                step = j - i
                break
        i += step
        out.append(line[i])
    line = resample(out, 1.0, 1e9)
    for r in range(90):                         # round the corners, as wide as the street allows
        new = line[:]
        for k in range(2, len(line) - 2):
            x = (line[k - 2][0] + line[k - 1][0] + line[k + 1][0] + line[k + 2][0]) / 4
            y = (line[k - 2][1] + line[k - 1][1] + line[k + 1][1] + line[k + 2][1]) / 4
            if (x - line[k][0]) ** 2 + (y - line[k][1]) ** 2 > 1e-6 and (ground.ok(x, y) or not ground.ok(*line[k])):
                new[k] = (x, y)
        line = new
    return resample(line, 1.0, 1e9)