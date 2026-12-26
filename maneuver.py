"""Getting unstuck: back up the right way and drive round, or make a three-point turn. No game or wheel access.

  escape(x, y, yaw, base, near, walls, things, spec) -> [(direction, tyre, length), ...] or []
  clear(x, y, yaw, leg, done, walls, things, spec)   -> metres that can still be driven along this leg

direction +1 forward / -1 reverse, tyre in degrees (right positive), length in metres; y grows to the right.
The motion is that of the rear axle: yaw += ds * tan(tyre) / wheelbase with ds negative in reverse, so backing
with the wheels to the right takes the tail to the right and swings the nose to the left.

escape is a hybrid A* over (x, y, yaw). It stops at the first pose from which the car can follow the route
(or a line beside it) 12 m forward without coming too close to anything.
"""
import heapq
import math
import time

WALL, CAR, PERSON = 0.25, 0.4, 0.8      # never closer than this
# (spare room, search step, grid metres, grid radians): comfortably first, then squeezing
TIERS = ((0.27, 0.8, 0.35, 0.17), (0.04, 0.5, 0.15, 0.06), (0.04, 0.25, 0.08, 0.03))
SNUG = (-0.10, 0.8, 0.35, 0.17)         # forwards only, slowly: closer by standing things, never by people
SPARE = 0.03            # spare room clear() keeps
LATE = 0.2              # the car stops up to this far late, so clear() says stop this much early
BUDGET = 0.6           # s
LEGS = 6
CELL, COARSE = 2.0, 4.0
_again = [None, 1.0]     # where escape() was asked last, and how much longer than usual it may think
LAZY = 1.08             # the car turns this much less than its tyres ask for, see driver.slip()
SPEED, PAUSE = 1.4, 1.5             # to guess when the car gets somewhere: m/s, and s to change the wheel


class Snug(tuple):
    """A leg that may go closer than usual to standing things."""


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def point_gap(px, py, cx, cy, c, s, half, wide):
    """Signed distance from a point to a rectangle (negative inside)."""
    dx, dy = px - cx, py - cy
    a, b = abs(dx * c + dy * s) - half, abs(dy * c - dx * s) - wide
    if a > 0 or b > 0:
        return math.hypot(a if a > 0 else 0.0, b if b > 0 else 0.0)
    return a if a > b else b


def rect_gap(a, b):
    """Signed distance between rectangles (x, y, cos, sin, half, wide)."""
    deep = 1e9
    dx, dy = b[0] - a[0], b[1] - a[1]
    for ux, uy in ((a[2], a[3]), (-a[3], a[2]), (b[2], b[3]), (-b[3], b[2])):
        ra = a[4] * abs(a[2] * ux + a[3] * uy) + a[5] * abs(a[2] * uy - a[3] * ux)
        rb = b[4] * abs(b[2] * ux + b[3] * uy) + b[5] * abs(b[2] * uy - b[3] * ux)
        o = ra + rb - abs(dx * ux + dy * uy)
        if o <= 0:
            break
        deep = min(deep, o)
    else:
        return -deep
    best = 1e9
    for p, q in ((a, b), (b, a)):
        for i in (-1, 1):
            for j in (-1, 1):
                px = p[0] + i * p[4] * p[2] - j * p[5] * p[3]
                py = p[1] + i * p[4] * p[3] + j * p[5] * p[2]
                best = min(best, point_gap(px, py, *q))
    return best


class Space:
    """What the car may not come near, with the limit for each thing fixed from where it starts."""

    def __init__(self, x, y, yaw, walls, things, spec, extra, reach):
        self.half, self.wide, self.rear = spec["half"], spec["width"], spec["rear"]
        self.diag = math.hypot(self.half, self.wide)
        self.extra = extra
        here = (x, y, math.cos(yaw), math.sin(yaw), self.half, self.wide)
        self.here = here
        self.coarse, self.cells = {}, {}
        r2 = reach * reach
        for wx, wy, r in walls:
            dx, dy = wx - x, wy - y
            if dx * dx + dy * dy < r2:
                self.coarse.setdefault((int(wx // COARSE), int(wy // COARSE)), []).append((wx, wy, r))
        # beside a wall already: along it at the same distance is fine, or a narrow street has no way out
        now = min((point_gap(wx, wy, *here) - r for wx, wy, r in walls if abs(wx - x) < 5 and abs(wy - y) < 5), default=9.0)
        self.beside = min(WALL, max(0.10, now - 0.07))
        self.still, self.moving = [], []        # cars and people
        for t in things:
            v = math.hypot(t.vx, t.vy)
            if math.hypot(t.x - x, t.y - y) > reach + min(v, 20.0) * 6:
                continue
            person = t.kind == "person"
            need = PERSON if person else CAR
            c, s = math.cos(t.yaw), math.sin(t.yaw)
            if person:
                d0 = point_gap(t.x, t.y, *here) - t.wide
            else:
                d0 = rect_gap(here, (t.x, t.y, c, s, t.half, t.wide))
            lim = self.limit(need, d0)
            item = (person, t.x, t.y, c, s, t.half, t.wide, lim, t.vx, t.vy, v)
            (self.moving if v > 0.25 else self.still).append(item)

    def limit(self, need, d0):
        """Never under 
eed; what already is closer may not get any closer."""
        need = self.beside if need == WALL else need
        if self.extra < 0:
            return min(need if need == PERSON else need + self.extra, d0 - 0.004)
        if d0 >= need + self.extra:
            return need + self.extra
        if d0 >= need + SPARE:
            return need + SPARE
        return d0 - 0.004

    def cell(self, key):
        x, y = (key[0] + 0.5) * CELL, (key[1] + 0.5) * CELL
        far = self.diag + WALL + self.extra + CELL * 0.71
        i0, j0 = int(x // COARSE), int(y // COARSE)
        out = []
        for i in range(i0 - 2, i0 + 3):
            for j in range(j0 - 2, j0 + 3):
                for wx, wy, r in self.coarse.get((i, j), ()):
                    if (wx - x) ** 2 + (wy - y) ** 2 < (far + r) ** 2:
                        k = r + self.limit(WALL, point_gap(wx, wy, *self.here) - r)
                        q = self.diag + max(k, 0.0)
                        out.append((wx, wy, k, q * q))
        self.cells[key] = out
        return out

    def free(self, cx, cy, c, s, t=0.0):
        """May the car's middle be here, heading (c, s), t seconds from now?"""
        half, wide = self.half, self.wide
        key = (int(cx // CELL), int(cy // CELL))
        near = self.cells.get(key)
        if near is None:
            near = self.cell(key)
        for wx, wy, k, q in near:
            dx, dy = wx - cx, wy - cy
            if dx * dx + dy * dy >= q:
                continue
            a, b = abs(dx * c + dy * s) - half, abs(dy * c - dx * s) - wide
            if k > 0:
                if a < k and b < k:
                    if a <= 0 or b <= 0 or a * a + b * b < k * k:
                        return False
            elif a < k and b < k:
                return False
        for o in self.still:
            if not self.apart(o, o[1], o[2], cx, cy, c, s):
                return False
        for o in self.moving:
            vx, vy, v = o[8], o[9], o[10]
            q, end = max(0.0, t - 2.0), t + 1.5
            step = max(0.1, 0.7 / v)
            while True:
                if not self.apart(o, o[1] + vx * q, o[2] + vy * q, cx, cy, c, s):
                    return False
                if q >= end:
                    break
                q = min(end, q + step)
        return True

    def apart(self, o, ox, oy, cx, cy, c, s):
        person, half, wide, lim = o[0], o[5], o[6], o[7]
        far = self.diag + (wide if person else half + wide) + max(lim, 0.0)
        if (ox - cx) ** 2 + (oy - cy) ** 2 > far * far:
            return True
        if person:
            return point_gap(ox, oy, cx, cy, c, s, self.half, self.wide) - wide >= lim
        return rect_gap((cx, cy, c, s, self.half, self.wide), (ox, oy, o[3], o[4], half, wide)) >= lim


class Route:
    def __init__(self, base, near):
        self.base, self.n, self.near = base, len(base), near
        self.lo, self.hi = max(0, near - 25), min(len(base), near + 45)
        self.cache, self.heads = {}, {}

    def head(self, i):
        h = self.heads.get(i)
        if h is None:
            a, b = self.base[max(0, i - 2)], self.base[min(self.n - 1, i + 2)]
            h = self.heads[i] = math.atan2(b[1] - a[1], b[0] - a[0])
        return h

    def at(self, x, y):
        """(index, metres to the right of the line, heading of the line)"""
        key = (int(x * 2), int(y * 2))
        i = self.cache.get(key)
        if i is None:
            b = self.base
            i = self.cache[key] = min(range(self.lo, self.hi), key=lambda j: (b[j][0] - x) ** 2 + (b[j][1] - y) ** 2)
        h = self.head(i)
        return i, (y - self.base[i][1]) * math.cos(h) - (x - self.base[i][0]) * math.sin(h), h


def pursue(space, route, spec, rx, ry, yaw, offset, t):
    """Follow the line `offset` to the right of the route 12 m forward. None if not possible, else the tyre angles."""
    L, rear, most = spec["wheelbase"] * LAZY, spec["rear"], math.radians(spec["tyre"])
    i0 = route.at(rx, ry)[0]
    tyres, i = [], i0
    for n in range(20):
        i, lat, h = route.at(rx, ry)
        j = min(route.n - 1, i + 5)
        hj = route.head(j)
        tx, ty = route.base[j][0] - offset * math.sin(hj), route.base[j][1] + offset * math.cos(hj)
        if j - i < 3:       # the route ends here: carry straight on
            tx, ty = tx + 4 * math.cos(hj), ty + 4 * math.sin(hj)
        dist = max(math.hypot(tx - rx, ty - ry), 3.0)
        d = math.atan(2 * L * math.sin(wrap(math.atan2(ty - ry, tx - rx) - yaw)) / dist)
        d = max(-most, min(most, d))
        turn = 0.65 * math.tan(d) / L
        rx += 0.65 * math.cos(yaw + turn / 2)
        ry += 0.65 * math.sin(yaw + turn / 2)
        yaw += turn
        c, s = math.cos(yaw), math.sin(yaw)
        if not space.free(rx + rear * c, ry + rear * s, c, s, t + n * 0.3):
            return None
        tyres.append(math.degrees(d))
    i, lat, h = route.at(rx, ry)
    if abs(wrap(yaw - h)) > 0.45 or abs(lat - offset) > 1.0 or i < min(route.n - 3, i0 + 8):
        return None
    return tyres


OFFSETS = (0.0, 1.2, -1.2, 2.2, -2.2, 3.0, -3.0, 3.7, -3.7)


def arc(spec, way, tyre, length):
    """Pose change of the rear axle after `length` metres, seen from where it started."""
    k = math.tan(math.radians(tyre)) / (spec["wheelbase"] * LAZY)
    a = way * length * k
    if abs(k) < 1e-6:
        return way * length, 0.0, 0.0
    return math.sin(a) / k, (1 - math.cos(a)) / k, a


def escape(x, y, yaw, base, near, walls, things, spec):
    if len(base) < 3:
        return []
    _again[1] = min(4.0, _again[1] * 1.6) if _again[0] and math.dist(_again[0], (x, y)) < 1.5 else 1.0
    _again[0], budget, start = (x, y), BUDGET * _again[1], time.perf_counter()      # still here: think longer
    ahead = abs(wrap(yaw - Route(base, near).at(x, y)[2])) < 0.8
    for tier in TIERS[:2] if ahead else ():     # simply round it, forwards: quick to find, if there is room
        legs = _search(x, y, yaw, base, near, walls, things, spec, tier, time.perf_counter() + 0.45 * budget, ways=(1,))
        if legs:
            return legs
    start = time.perf_counter()
    for share, tier in zip((0.65, 0.85, 1.0), TIERS):
        legs = _search(x, y, yaw, base, near, walls, things, spec, tier, start + budget * share)
        if legs:
            return legs
    if ahead:
        legs = _search(x, y, yaw, base, near, walls, things, spec, SNUG, time.perf_counter() + 0.45 * budget, ways=(1,))
        if legs:
            return [Snug(leg) for leg in legs]
    # no way past from here: at least wholly onto our own side, straight, with room in front to swing out later
    return _search(x, y, yaw, base, near, walls, things, spec, TIERS[1], time.perf_counter() + 0.25, True)


def _search(x, y, yaw, base, near, walls, things, spec, tier, deadline, settle=False, ways=(1, -1)):
    extra, STEP, grid, turn_grid = tier
    space = Space(x, y, yaw, walls, things, spec, extra, 40.0)
    route = Route(base, near)
    rear, L = spec["rear"], spec["wheelbase"] * LAZY
    T = spec["tyre"]
    radius = L / math.tan(math.radians(T))
    moves = []
    for way in ways:
        for tyre in (-T, -T / 2, 0.0, T / 2, T):
            moves.append((way, tyre, arc(spec, way, tyre, STEP / 2), arc(spec, way, tyre, STEP)))

    open_at = []                        # sideways places where the road ahead is free: where to head for
    for n in range(-8, 9):
        d = n * 0.75
        for i in range(min(route.n - 1, near + 3), min(route.n, near + 16), 2):
            h = route.head(i)
            c, s = math.cos(h), math.sin(h)
            if not space.free(base[i][0] - d * s, base[i][1] + d * c, c, s):
                break
        else:
            open_at.append(d)

    def guess(rx, ry, a):
        i, lat, h = route.at(rx, ry)
        if settle:
            return abs(wrap(a - h)) * radius + 1.5 * abs(lat)
        turn = max(0.0, abs(wrap(a - h)) - 0.5) * radius
        side = max(0.0, min((abs(lat - d) for d in open_at), default=max(0.0, abs(lat) - 3.0)) - 0.8)
        return turn + side * 1.5

    def key(rx, ry, a, way):
        return (int(math.floor(rx / grid)), int(math.floor(ry / grid)), int(math.floor(wrap(a) / turn_grid)), way)

    rx0, ry0 = x - rear * math.cos(yaw), y - rear * math.sin(yaw)
    # beside the road may be a pavement (kerbs are not in the map): not far from the route
    widest = max(4.2 if len(ways) == 1 else 5.5, abs(route.at(rx0, ry0)[1]) + 1.0)
    # node: rx, ry, yaw, way, tyre, legs, metres, seconds, parent
    root = (rx0, ry0, yaw, 0, None, 0, 0.0, 0.0, None)
    heap = [(0.0, 0, 0.0, root)]
    best = {key(rx0, ry0, yaw, 0): 0.0}
    count = 0
    while heap:
        _, _, g, node = heapq.heappop(heap)
        rx, ry, a, way, tyre, legs, metres, t, parent = node
        if g > best.get(key(rx, ry, a, way), 1e9) + 1e-9:
            continue
        if time.perf_counter() > deadline:
            break
        i, lat, h = route.at(rx, ry)
        if settle:
            if abs(wrap(a - h)) < 0.12 and abs(lat) < 0.5:
                c, s = math.cos(a), math.sin(a)
                if all(space.free(rx + (rear + d) * c, ry + (rear + d) * s, c, s, t) for d in (1.5, 3.0)):
                    return _legs(node, STEP)            # (nothing if it stands like that already)
        elif abs(wrap(a - h)) < 0.7 and abs(lat) < 4.5:
            for off in OFFSETS:
                if abs(off - lat) > 1.4:
                    continue
                tyres = pursue(space, route, spec, rx, ry, a, off, t)
                if tyres is None:
                    continue
                if parent is None:          # nothing in the way after all: set off gently
                    first = sum(tyres[:4]) / 4
                    leg = (1, round(first, 1), 3.0)
                    if clear(x, y, yaw, leg, 0.0, walls, things, spec) < 2.9:
                        continue
                    return [leg]
                if len(ways) == 1:                  # going round something: until we are past it
                    return _legs(node, STEP) + _follow(tyres)
                return _legs(node, STEP)
        for way2, tyre2, half, full in moves:
            changed = way2 != way or tyre2 != tyre
            legs2 = legs + changed
            if legs2 > LEGS:
                continue
            cost = STEP * (1.0 if way2 > 0 else 1.4)
            if changed:
                cost += 0.7
                if way and way2 != way:
                    cost += 3.0
            t2 = t + STEP / SPEED + (PAUSE if changed else 0.0)
            c, s = math.cos(a), math.sin(a)
            nx, ny, na = rx + full[0] * c - full[1] * s, ry + full[0] * s + full[1] * c, a + full[2]
            g2 = g + cost
            if abs(route.at(nx, ny)[1]) > widest:
                continue
            k = key(nx, ny, na, way2)
            if g2 >= best.get(k, 1e9):
                continue
            hx, hy, ha = rx + half[0] * c - half[1] * s, ry + half[0] * s + half[1] * c, a + half[2]
            ch, sh = math.cos(ha), math.sin(ha)
            if not space.free(hx + rear * ch, hy + rear * sh, ch, sh, t2 - STEP / SPEED / 2):
                continue
            cn, sn = math.cos(na), math.sin(na)
            if not space.free(nx + rear * cn, ny + rear * sn, cn, sn, t2):
                continue
            best[k] = g2
            count += 1
            child = (nx, ny, na, way2, tyre2, legs2, metres + STEP, t2, node)
            heapq.heappush(heap, (g2 + 1.6 * guess(nx, ny, na), count, g2, child))
    return []


def _legs(node, STEP):
    out = []
    while node[8] is not None:
        way, tyre = node[3], node[4]
        if out and out[-1][0] == way and out[-1][1] == tyre:
            out[-1][2] += STEP
        else:
            out.append([way, tyre, STEP])
        node = node[8]
    return [(w, t, round(n, 2)) for w, t, n in reversed(out)]


def _follow(tyres):
    """What pursue() steers, as legs."""
    out = []
    for i in range(0, len(tyres), 2):
        t = sum(tyres[i:i + 2]) / len(tyres[i:i + 2])
        n = 0.65 * len(tyres[i:i + 2])
        if out and abs(out[-1][1] - t) < 3.0:
            _, old, long = out[-1]
            out[-1] = (1, (old * long + t * n) / (long + n), long + n)
        else:
            out.append((1, t, n))
    return [(1, round(t, 1), round(n, 2)) for _, t, n in out]


def clear(x, y, yaw, leg, done, walls, things, spec):
    """Metres that can still be driven safely along this leg from here (0 = stop now)."""
    way, tyre, length = leg
    left = min(length - done, 8.0)
    if left <= 0:
        return 0.0
    space = Space(x, y, yaw, walls, things, spec, SNUG[0] - 0.02 if isinstance(leg, Snug) else SPARE, left + 7.0)
    rear = spec["rear"]
    c, s = math.cos(yaw), math.sin(yaw)
    rx, ry = x - rear * c, y - rear * s
    went = 0.0
    while went < left + LATE - 1e-6:
        step = min(left + LATE, went + 0.1)
        dx, dy, da = arc(spec, way, tyre, step)
        a = yaw + da
        ca, sa = math.cos(a), math.sin(a)
        if not space.free(rx + dx * c - dy * s + rear * ca, ry + dx * s + dy * c + rear * sa, ca, sa, step / SPEED):
            return max(0.0, min(left, went - LATE))
        went = step
    return left
