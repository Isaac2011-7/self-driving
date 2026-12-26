"""Drives the legs that maneuver.py finds: back up, turn, go on. No game or wheel access here.

In this game the brake pedal drives backwards once the car stands still and the pedal is let go and
pressed again; the gas pedal then brakes. (Seen in the player's own driving.)
"""
import math

import maneuver
from driver import slip

SLOW = 2.6               # m/s
CELL = 4.0               # ultimate.CELL
TICK, EASE, PULL = 0.08, 6.0, 4.5   # foresee(): seconds a step, braking and gas counted on (vehicle.strength)


def touches(x, y, yaw, now_tyre, tyre, speed, walls, things, spec, spare=0.06):
    """Last safety net at low speed: metres the car can still go before its body touches something,
    99 if nothing is in reach. Follows it along the steering it has now, turning towards the one it wants."""
    reach = speed * speed / 7 + 0.4 * speed + 1.0
    half, wide, base, rear = spec["half"], spec["width"], spec["wheelbase"], spec["rear"]
    solid = [(wx, wy, r) for wx, wy, r in walls if (wx - x) ** 2 + (wy - y) ** 2 < 144]
    for t in things:
        if (t.kind == "person" or t.vx * t.vx + t.vy * t.vy < 0.25) and (t.x - x) ** 2 + (t.y - y) ** 2 < 200:
            solid += [(t.x + bx, t.y + by, t.wide) for bx, by in t.body()]

    def gap(px, py, h):
        c, s, best = math.cos(h), math.sin(h), 9.0
        for wx, wy, r in solid:
            dx, dy = wx - px, wy - py
            a, b = abs(dx * c + dy * s) - half, abs(dy * c - dx * s) - wide
            best = min(best, (math.hypot(max(a, 0.0), max(b, 0.0)) if a > 0 or b > 0 else max(a, b)) - r)
        return best
    if not solid:
        return 99.0
    first = gap(x, y, yaw)

    def run(tyre):
        return _reach(x, y, yaw, now_tyre, tyre, reach, speed, base, rear, gap, first, spare)
    out = run(tyre)
    if out < 99.0 and speed > 3.5:                  # rolling: a wheel on its way somewhere is not a course
        out = max(out, run(now_tyre))
    return out


def _reach(x, y, yaw, now_tyre, tyre, reach, speed, base, rear, gap, first, spare):
    rx, ry, h, gone, angle = x - rear * math.cos(yaw), y - rear * math.sin(yaw), yaw, 0.0, now_tyre
    while gone < reach:
        angle += max(-1.0, min(1.0, tyre - angle)) * 0.4 * max(1.0, 12.0 / max(speed, 1.0)) * 1.0
        h += 0.4 / base * math.tan(math.radians(angle))
        rx, ry, gone = rx + 0.4 * math.cos(h), ry + 0.4 * math.sin(h), gone + 0.4
        g = gap(rx + rear * math.cos(h), ry + rear * math.sin(h), h)
        if g < spare and g < first - 0.02:              # closer than we are now: do not go there
            return gone - 0.4
    return 99.0


def _bump(cells, px, py, h, half, wide, spare):
    """(room, the circle) of the wall closest to a car standing there, when closer than `spare`; else None."""
    c, s, best = math.cos(h), math.sin(h), None
    a, b = int(px // CELL), int(py // CELL)
    for i in (a - 1, a, a + 1):
        for j in (b - 1, b, b + 1):
            for w in cells.get((i, j), ()):
                dx, dy = w[0] - px, w[1] - py
                u, v = abs(dx * c + dy * s) - half, abs(dy * c - dx * s) - wide
                if u > 1.6 or v > 1.6:
                    continue
                g = (math.hypot(max(u, 0.0), max(v, 0.0)) if u > 0 or v > 0 else max(u, v)) - w[2]
                if g < spare and (best is None or g < best[0]):
                    best = g, w
    return best


def foresee(brain, cells, x, y, yaw, speed, cap, why, spec):
    """(speed, reason): `cap`, or the speed at which the car really gets by the walls beside its line.

    The line may be clear and the car still not: it swings wide out of a bend, the wheel takes time to turn.
    So its own track is worked out, body and all, the way Driver steers it. The faster, the more room is wanted.
    `cells`: the walls in squares of CELL metres, as ultimate.Racer keeps them."""
    path, half, wide = brain.path, spec["half"], spec["width"]
    if not cells or len(path) < 12 or speed < 1.5:
        return cap, why
    begin = brain.near(x, y)
    reach = speed * speed / 14 + 0.8 * speed + 8.0
    corner = [v for v in brain.corners(begin, int(reach + 1.5 * speed) + 12) for _ in (0, 1)] or [cap]
    for k in range(len(corner) - 4, -1, -1):                    # Driver.plan brakes in time for them
        corner[k] = min(corner[k], math.sqrt(corner[k + 3] ** 2 + 6 * brain.brake))
    first = _bump(cells, x, y, yaw, half, wide, 1.0)
    top = max(3.0, min(cap, speed + 0.45 * reach))

    def run(slow, there):
        """(metres to the first wall, speed there) when held to `slow` around `there`, or None."""
        px, py, h, v, angle, rate = x, y, yaw, speed, brain.angle, brain.rate
        i = at = begin
        gone, wait = 0.0, 0
        while gone < reach:
            want = min(top, corner[min(len(corner) - 1, max(0, at - begin))])
            if slow is not None:
                want = min(want, math.sqrt(slow * slow + 2 * EASE * max(0.0, there - gone - 3.0)))
            v = max(want, v - EASE * TICK) if v > want else min(want, v + PULL * TICK)
            v = max(v, 1.0)
            wheel, i = brain.aim(px, py, h, v, angle, i)
            for _ in (0, 1):
                rate = max(-380.0, min(380.0, rate + (81.0 * (wheel - angle) - 18.0 * rate) * TICK / 2))
                angle += rate * TICK / 2
            bend = math.tan(math.radians(angle / brain.ratio)) / brain.wheelbase / slip(v)
            h += v * bend * TICK
            way = h + (brain.rear - 0.0035 * min(v, 22.0) ** 2) * bend
            px, py, gone = px + v * math.cos(way) * TICK, py + v * math.sin(way) * TICK, gone + v * TICK
            while at < len(path) - 1 and math.dist(path[at + 1], (px, py)) < math.dist(path[at], (px, py)):
                at += 1
            hit = _bump(cells, px, py, h, half, wide, min(0.3, 0.05 + 0.012 * v))
            if hit and (first is None or hit[0] < first[0] - 0.03):       # closer than we are now
                return gone, v
        return None

    hit = run(None, 0.0)
    if hit is None:
        return cap, why
    where, pace = hit
    for part in (0.75, 0.55, 0.4, 0.25):
        slow = max(2.2, pace * part)
        again = run(slow, where)
        if again is None or again[0] > where + 8.0:
            break
        where = min(where, again[0])
        if slow <= 2.2:
            break
    v = math.sqrt(slow * slow + 2 * EASE * max(0.0, where - 3.0 - 0.15 * speed))
    return (v, "close to something") if v < cap else (cap, why)


def clash(x, y, yaw, tyre, path, near, speed, things, spec):
    """The last check for cars, moving ones too and at any speed: (braking needed not to drive into one, m/s^2,
    that car or None). It drives both bodies on: ours along the line as the steering can follow it, which on a
    bend or late in a swerve is not the line itself, theirs as they move and turn now."""
    half, wide, base, rear = spec["half"], spec["width"], spec["wheelbase"], spec["rear"]
    speed = max(speed, 1.2)
    slow = speed < 9.0
    me = (x, y, math.cos(yaw), math.sin(yaw), half, wide)
    near_by = []
    for t in things:
        v = math.hypot(t.vx, t.vy)
        if t.kind != "car" or (slow and v < 0.5) or math.hypot(t.x - x, t.y - y) > 8.0 + 2.2 * (speed + v):
            continue                                    # (standing ones at low speed: touches())
        gap = maneuver.rect_gap(me, (t.x, t.y, math.cos(t.yaw), math.sin(t.yaw), t.half, t.wide))
        if gap < 0.06:
            v = 0.0                                     # against us already: it moves because we push it
        near_by.append((t, v, math.atan2(t.vy, t.vx) if v else 0.0, t.turn if v > 1.0 else 0.0, min(-0.05, gap - 0.03)))        # (their width is a guess, on the large side)
    if not near_by:
        return 0.0, None
    # our way, a pose every half metre: the same aiming as Driver.plan, the wheel as fast as it can turn
    rx, ry, h, poses = x - rear * me[2], y - rear * me[3], yaw, [me[:4]]
    look, most = max(3.2, min(16.0, 1.8 + 0.6 * speed)), spec["tyre"]
    i, last, room = near, len(path) - 1, speed * 2.2 + 1.0
    while len(poses) * 0.5 < room:
        while i < last and (path[i][0] - rx) ** 2 + (path[i][1] - ry) ** 2 < look * look:
            i += 1
        dx, dy = path[i][0] - rx, path[i][1] - ry
        bearing = maneuver.wrap(math.atan2(dy, dx) - h)
        want = math.degrees(math.atan(2 * base * math.sin(bearing) / max(3.0, math.hypot(dx, dy))))
        step = 26.0 * 0.5 / speed
        tyre += max(-step, min(step, max(-most, min(most, want)) - tyre))
        h += 0.5 / base * math.tan(math.radians(tyre))
        c, s = math.cos(h), math.sin(h)
        rx, ry = rx + 0.5 * c, ry + 0.5 * s
        poses.append((rx + rear * c, ry + rear * s, c, s))

    def meets(brake):
        s, v, n = 0.0, speed, 0
        while v > 0.1 and n < 22:
            n += 1
            if n > 1:                                   # the pedal takes a moment
                v = max(0.0, v - brake * 0.1)
            s += v * 0.1
            p = poses[min(len(poses) - 1, int(s * 2 + 0.5))]
            for t, tv, way, turn, least in near_by:
                w = way + turn * n * 0.05               # on its own bend
                ox, oy = t.x + tv * n * 0.1 * math.cos(w), t.y + tv * n * 0.1 * math.sin(w)
                if (ox - p[0]) ** 2 + (oy - p[1]) ** 2 > (half + t.half + 1.5) ** 2:
                    continue
                q = t.yaw + turn * n * 0.1
                if maneuver.rect_gap((*p, half, wide), (ox, oy, math.cos(q), math.sin(q), t.half, t.wide)) < least:
                    return t, (ox - p[0]) * p[2] + (oy - p[1]) * p[3]
        return None
    first = hit = meets(0.0)
    if hit is None or hit[1] < 0.3:                     # nobody, or beside and behind: braking would not help
        return 0.0, None
    for brake in (2.0, 4.0, 6.0, 8.0, 11.0):
        hit = meets(brake)
        if hit is None or hit[1] < 0.3:
            return brake, first[0]
    return 14.0, first[0]


def thread(base, near, x, y, walls, things, spec, ahead=24, reach=2.8):
    """Through a tight place: (path, speed, narrowest room each side in metres). For every metre ahead it
    knows how much room the car would have at each sideways position, and takes the roomiest way through
    that the steering can follow. Speed 0 at a place that does not fit."""
    half, wide, step = spec["half"], spec["width"], 0.1
    n = min(ahead, len(base) - near - 2)
    if n < 6:
        return base, 0.0, 0.0
    m = int(reach / step)
    ds = [k * step for k in range(-m, m + 1)]
    solid = [(wx, wy, r) for wx, wy, r in walls if (wx - x) ** 2 + (wy - y) ** 2 < 900]
    for t in things:
        if t.vx * t.vx + t.vy * t.vy < 0.25 and (t.x - x) ** 2 + (t.y - y) ** 2 < 900:
            solid += [(t.x + bx, t.y + by, t.wide + (0.4 if t.kind == "person" else 0.0)) for bx, by in t.body()]
    frames, rooms = [], []
    for j in range(n):
        a, b = base[max(0, near + j - 2)], base[near + j + 2]
        h = math.atan2(b[1] - a[1], b[0] - a[0])
        c, s = math.cos(h), math.sin(h)
        px, py = base[near + j]
        frames.append((px, py, c, s))
        room = [1.0] * len(ds)
        for wx, wy, r in solid:
            along = abs((wx - px) * c + (wy - py) * s) - half
            if along > 1.0 + r:
                continue
            side = -(wx - px) * s + (wy - py) * c
            if abs(side) > reach + wide + r + 1.0:
                continue
            for k, d in enumerate(ds):
                q = abs(side - d) - wide
                g = (math.hypot(max(along, 0.0), max(q, 0.0)) if along > 0 or q > 0 else max(along, q)) - r
                if g < room[k]:
                    room[k] = g
        rooms.append(room)
    px, py, c, s = frames[0]
    now = max(0, min(len(ds) - 1, int(round((-(x - px) * s + (y - py) * c + reach) / step))))
    big = 1e6
    best, back = [big] * len(ds), []
    best[now] = 0.0
    for j in range(1, n):
        new, prev = [big] * len(ds), [0] * len(ds)
        for k in range(len(ds)):
            g = rooms[j][k]
            cost = 400.0 if g < 0.0 else 3.0 * max(0.0, 0.6 - g) ** 2 * 10 + 0.02 * abs(ds[k])
            for q in range(max(0, k - 3), min(len(ds), k + 4)):          # at most 0.3 m sideways per metre
                v = best[q] + cost + 0.6 * abs(k - q) * step
                if v < new[k]:
                    new[k], prev[k] = v, q
        best = new
        back.append(prev)
    k = min(range(len(ds)), key=lambda i: best[i])
    way = [k]
    for prev in reversed(back):
        k = prev[k]
        way.append(k)
    way.reverse()
    off = [ds[k] for k in way]
    for _ in range(3):
        off = off[:1] + [(off[i - 1] + 2 * off[i] + off[i + 1]) / 4 for i in range(1, n - 1)] + off[-1:]
    least, stop = 1.0, None
    for j in range(n):
        g = rooms[j][max(0, min(len(ds) - 1, int(round((off[j] + reach) / step))))]
        if g < -0.01 and stop is None and j > 1:
            stop = j
        if j < 14:
            least = min(least, g)
    path = list(base)
    for i in range(len(base)):
        j = i - near
        d = off[0] if j < 0 else off[j] if j < n else off[-1] * max(0.0, 1 - (j - n) / 12)
        fx, fy, c, s = frames[max(0, min(n - 1, j))]
        path[i] = (base[i][0] - d * s, base[i][1] + d * c)
    if stop is not None:
        return path, math.sqrt(2 * 1.5 * max(0.0, stop - 1.0)) if stop > 1 else 0.0, least
    return path, 1.7 if least < 0.15 else max(2.6, min(5.0, 2.6 + 8.0 * (least - 0.3))), least



def tight(base, near, x, y, walls, slim, things, spec):
    """thread(), and whether it takes the thinner walls `slim`: (path, speed, room, thin). As drawn first. Where
    that leaves no room the map may draw things too fat; but with clearly too little room even so: speed 0."""
    path, speed, room = thread(base, near, x, y, walls, things, spec)
    if speed >= 0.5 and room >= 0.0:
        return path, speed, room, False
    path, speed, room = thread(base, near, x, y, slim, things, spec)
    return path, 0.0 if room < -0.05 else min(speed, 1.4), room, True


class Patience:
    """Ways out of a jam: one, then wait for a gap; longer each time they get us nowhere."""

    def __init__(self):
        self.spots, self.until, self.last = [], 0.0, 0.0

    def ended(self, now, x, y):
        """A way out has been driven. Until self.until: stand, look, and drive on as soon as there is room.
        True if it got us nowhere."""
        self.last, same = now, any(math.dist(q, (x, y)) < 1.5 for q in self.spots)
        self.spots = [q for q in self.spots if math.dist(q, (x, y)) < 5.0] + [(x, y)]
        self.until = now + min(16.0, 4.0 * 2 ** max(0, len(self.spots) - 2)) if len(self.spots) > 1 else now + 2.0
        return same


class Escape:
    def __init__(self, legs, spec, now):
        self.legs, self.spec, self.i = list(legs), spec, 0
        self.phase, self.since, self.done, self.at = "stand", now, 0.0, None
        self.result, self.room, self.look = "", 9.0, 0.0
        self.pushed = now

    def text(self):
        back = self.i < len(self.legs) and self.legs[self.i][0] < 0
        return "backing up" if back else "steering round it"

    def step(self, now, x, y, yaw, speed, angle, walls, things):
        """(wheel angle wanted, gas, brake, handbrake). self.result: "" busy, "ok" finished, else why it stopped.

        Legs in the same direction flow into each other. Between backwards and forwards the car stops with
        the handbrake and all pedals up, because the game changes direction only on a fresh press."""
        if self.i >= len(self.legs):
            self.result = "ok"
            return angle, 0.0, 0.0, speed < -0.3
        way, tyre, length = self.legs[self.i]
        want = max(-440.0, min(440.0, tyre * 450 / self.spec["tyre"]))
        if self.phase == "stand":                    # stop, pedals up, and turn the wheel most of the way
            if abs(speed) > 0.3:
                self.since = now
                return want, 0.0, 0.0, True
            if (abs(angle - want) > 45 and now - self.since < 2.4) or now - self.since < 0.15:
                return want, 0.0, 0.0, False
            self.phase, self.at, self.done, self.pushed = "go", (x, y), 0.0, now
        gone = math.dist(self.at, (x, y))            # along the way driven: a tight turn ends near its start
        if gone > 0.05:
            self.done, self.at = self.done + gone, (x, y)
        if now - self.look > 0.08:
            self.look = now
            near = [w for w in walls if abs(w[0] - x) < 25 and abs(w[1] - y) < 25]
            self.room = maneuver.clear(x, y, yaw, self.legs[self.i], self.done, near, things, self.spec)
        rest = length - self.done
        after = self.legs[self.i + 1] if self.i + 1 < len(self.legs) else None
        flows = after is not None and after[0] == way and abs(after[1] - tyre) < 25      # else turn the wheel standing
        if rest < (0.3 if flows else 0.15) or self.room < 0.1:
            if self.room < rest - 0.3 or (self.done < 0.05 and self.room < 0.05):
                self.result = "something moved in"
            self.i += 1
            if flows and not self.result:
                self.at, self.done, self.room = (x, y), 0.0, 9.0
            else:
                self.phase, self.since = "stand", now
            return want, 0.0, 0.0, not flows
        if abs(speed) > 0.25:
            self.pushed = now
        elif now - self.pushed > 3.5:
            self.result = "did not move"
            return want, 0.0, 0.0, False
        left = min(rest + (after[2] if flows else 0.0), self.room)
        aim = min(SLOW, math.sqrt(2 * 1.5 * left) + 0.15)
        if abs(angle - want) > 60:                   # the wheel is still turning: roll slowly meanwhile
            aim = min(aim, 0.7)
        over = abs(speed) - aim if speed * way > 0 else -aim
        # a weak, heavy car needs more pedal for the same; wedged between others everything there is, little by little
        heavy, held = max(1.0, 5.7 / self.spec.get("pull", 5.7)), now - self.pushed
        push = max(0.0, min(0.6 * heavy + 0.2 * max(0.0, held - 1.0), (0.24 - 0.30 * over + 0.15 * held) * heavy, 1.0)) if over < 0.3 else 0.0
        hold = over > 0.9
        return (want, push, 0.0, hold) if way > 0 else (want, 0.0, push, hold)