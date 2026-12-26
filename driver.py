"""Decides the steering angle and speed for following a GPS route. No game or wheel access here.

  python driver.py route.json   drive a saved route with a simulated car
"""
import json
import math
import sys

WHEELBASE = 2.95
REAR = 1.39                 # car origin to rear axle
WHEEL_PER_TYRE = 450 / 38   # real wheel degrees per tyre degree, measured in game
SIDE_G = 1.8                # comfortable cornering, m/s^2
DELAY = 0.25                # seconds from wanting an angle to the car turning
BRAKE = 1.5                 # comfortable braking, m/s^2


def slip(speed):
    """How much more the tyres must point than the bend asks for: the faster, the less the car turns. Measured in
    all drive logs of 22 December: it turns 11 % less at 50 km/h, 20 % less from 75 km/h on, and also 8 % less at
    walking pace (Parallax and Halcyon alike)."""
    return max(1.08, 1.0 + 6.5e-4 * min(speed, 20.0) ** 2)


LOOK = (4.5, 3.0, 0.6)      # look-ahead: shortest, base, per m/s


VIEW = 260.0                # metres of route kept ahead


def resample(points, step=1.0, length=VIEW):
    """Evenly spaced points along the first `length` metres."""
    out, carry = [points[0]], 0.0
    for a, b in zip(points, points[1:]):
        d = math.dist(a, b)
        if d < 1e-3:
            continue
        s = step - carry
        while s <= d:
            out.append((a[0] + (b[0] - a[0]) * s / d, a[1] + (b[1] - a[1]) * s / d))
            if len(out) > length / step:
                return out
            s += step
        carry = d - (s - step)
    return out


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def racing_line(raw, start, reach, rounds):
    """The smoothest line through the bends, at most `reach` metres beside `raw`: wide in, close at the
    apex, wide out. It minimises the bending (the squared second differences), which allows the highest
    speed for a given sideways force. `start`: offsets to begin from, one per point of raw."""
    n = len(raw)
    idx = list(range(0, n - 3, 3))
    if len(idx) < 8:
        return start
    P = [raw[i] for i in idx]
    m = len(P)
    N, live = [], [False] * m
    for k in range(m):
        a, b = P[max(0, k - 1)], P[min(m - 1, k + 1)]
        d = math.dist(a, b) or 1.0
        N.append((-(b[1] - a[1]) / d, (b[0] - a[0]) / d))
    for k in range(1, m - 1):
        if abs(N[k + 1][0] * N[k - 1][1] - N[k + 1][1] * N[k - 1][0]) > 0.03:        # a bend: work 24 m around it
            for q in range(max(2, k - 8), min(m - 2, k + 9)):
                live[q] = True
    o = [max(-reach, min(reach, start[i])) for i in idx]
    X, Y = [p[0] + q[0] * v for p, q, v in zip(P, N, o)], [p[1] + q[1] * v for p, q, v in zip(P, N, o)]
    todo = [k for k in range(2, m - 2) if live[k]]
    rest = [k for k in range(m) if not live[k] and o[k]]
    for r in range(rounds):
        for k in rest:                                  # straight on: back to the middle of the lane
            o[k] *= 0.8
            X[k], Y[k] = P[k][0] + N[k][0] * o[k], P[k][1] + N[k][1] * o[k]
        for k in (todo if r % 2 else reversed(todo)):
            nx, ny = N[k]
            tx = (4 * (X[k - 1] + X[k + 1]) - X[k - 2] - X[k + 2]) / 6 - P[k][0]
            ty = (4 * (Y[k - 1] + Y[k + 1]) - Y[k - 2] - Y[k + 2]) / 6 - P[k][1]
            v = max(-reach, min(reach, 0.985 * (tx * nx + ty * ny)))
            o[k] = v
            X[k], Y[k] = P[k][0] + nx * v, P[k][1] + ny * v
    out = []
    for i in range(n):
        k, part = divmod(i, 3)
        a, b = o[min(k, m - 1)], o[min(k + 1, m - 1)]
        out.append(a + (b - a) * part / 3)
    return out


# Sideways force (m/s^2) by radius of the bend (m), measured from the player's clean turns: little in a hairpin,
# where the front tyres are at full lock, a lot in a wide bend.
GRIP = ((4.5, 3.4), (7.0, 4.8), (10.0, 7.5), (14.0, 9.5), (20.0, 10.0), (60.0, 10.0))


def grip(radius):
    """How hard the player takes a bend of this radius."""
    if radius <= GRIP[0][0]:
        return GRIP[0][1]
    for (r0, g0), (r1, g1) in zip(GRIP, GRIP[1:]):
        if radius <= r1:
            return g0 + (g1 - g0) * (radius - r0) / (r1 - r0)
    return GRIP[-1][1]


class Driver:
    def __init__(self, wheel_angle=0.0, keeper=None):
        self.base = []              # the line through the lane: the GPS line, with the bends taken well
        self.raw, self.shift = [], []       # the GPS line itself, and how far base is beside it
        self.reach = 0.0            # how far base may leave the GPS line
        self.shut = None            # shut(x, y): too close to a wall to cut a bend there
        self.path = []              # the line to drive: the same, unless changing lane
        self.keeper = keeper
        self.side, self.brake = SIDE_G, BRAKE
        self.wheelbase, self.rear, self.ratio = WHEELBASE, REAR, WHEEL_PER_TYRE      # see vehicle.py
        self.bold = False           # ULTIMATE with nobody aboard: bends as the player drives them
        self.racing = False         # the line comes from ultimate.py, not from the GPS lane
        self.angle, self.rate = wheel_angle, 0.0    # smoothed wheel angle and its speed
        self.off = 0.0

    def set_route(self, points, x, y):
        """Keep the part of the route from just behind the car onward."""
        best, where = 1e9, 0
        run = 0.0
        for i, p in enumerate(points):
            if i:
                run += math.dist(points[i - 1], p)
            if run > 80:
                break
            d = math.dist(p, (x, y))
            if d < best:
                best, where = d, i
        rest = points[where:]
        # The game starts its line at the car itself. Join the real lane points
        # to the lane already being followed instead, so there is no false kink.
        while len(rest) > 3 and (math.dist(rest[0], (x, y)) < 1.5 or math.dist(rest[0], rest[1]) < 0.01):
            rest = rest[1:]
        if len(rest) < 2:
            return
        old, lead = self.raw if self.base else [], None
        if len(old) > 3:
            join = min(range(len(old)), key=lambda i: math.dist(old[i], rest[0]))
            here = min(range(join + 1), key=lambda i: math.dist(old[i], (x, y)))
            if math.dist(old[join], rest[0]) < 1.5:
                lead = old[max(0, here - 8):join]
        if lead is None:
            a, b = rest[0], rest[1]
            d = math.dist(a, b)
            ux, uy = (b[0] - a[0]) / d, (b[1] - a[1]) / d
            back = int(math.dist(a, (x, y))) + 6
            lead = [(a[0] - ux * k, a[1] - uy * k) for k in range(back, 0, -1)]
        new = resample(lead + rest)
        if self.keeper and old:
            self.keeper.rebase(old, new, x, y)
        self.raw, before = new, self.raw if old else []
        self.base = self._bends(before, x, y)
        self.reshape(x, y)

    def _bends(self, before, x, y):
        if self.reach <= 0:
            self.shift = [0.0] * len(self.raw)
            return self.raw
        new, start, rounds = self.raw, None, 120
        if before and self.shift:                       # go on from the last solution
            i = min(range(min(len(new), 40)), key=lambda i: math.dist(new[i], before[min(12, len(before) - 1)]))
            if math.dist(new[i], before[min(12, len(before) - 1)]) < 1.0:
                move, last = min(12, len(before) - 1) - i, len(self.shift) - 1
                start = [self.shift[max(0, min(last, k + move))] if k + move <= last else 0.0 for k in range(len(new))]
                rounds = 14
        fresh = start is None
        start = start or [0.0] * len(new)
        line = self._held(new, racing_line(new, start, self.reach, rounds))
        if not fresh:                                   # the part just ahead changes only gently
            here = min(range(min(len(new), 60)), key=lambda i: math.dist(new[i], (x, y)))
            for k in range(min(len(new), here + 40)):
                step = 0.03 + 0.012 * max(0, k - here)
                line[k] = start[k] + max(-step, min(step, line[k] - start[k]))
        self.shift, out, n = line, [], len(new)
        for k, (px, py) in enumerate(new):
            a, b = new[max(0, k - 2)], new[min(n - 1, k + 2)]
            d = math.dist(a, b) or 1.0
            out.append((px - (b[1] - a[1]) / d * line[k], py + (b[0] - a[0]) / d * line[k]))
        return out

    def _held(self, new, line):
        """No cutting into walls: where one stands in the way, stay nearer the middle of the lane."""
        if not self.shut:
            return line
        n, bad = len(new), []
        for k in range(0, n, 2):
            if abs(line[k]) > 0.15:
                a, b = new[max(0, k - 2)], new[min(n - 1, k + 2)]
                d = math.dist(a, b) or 1.0
                if self.shut(new[k][0] - (b[1] - a[1]) / d * line[k], new[k][1] + (b[0] - a[0]) / d * line[k]) and not self.shut(*new[k]):
                    bad.append(k)
        most = [9.0] * n
        for k in bad:
            for j in range(max(0, k - 14), min(n, k + 15)):
                most[j] = min(most[j], 0.1 + 0.05 * max(0, abs(j - k) - 2))
        return [max(-m, min(m, v)) for m, v in zip(most, line)]

    def reshape(self, x, y):
        if self.racing and self.path:
            return
        self.path = self.base
        if self.keeper and self.base:
            self.path = self.keeper.shape(self.base, self.nearest(x, y))

    def lane(self, x, y):
        """The lane to drive in, before dodging anything."""
        return self.keeper.shape(self.base, self.nearest(x, y)) if self.keeper and self.base else self.base

    def nearest(self, x, y):
        return min(range(min(len(self.base), 60)), key=lambda i: math.dist(self.base[i], (x, y)))

    def near(self, x, y):
        """Index of the point of the path beside the car."""
        return min(range(min(len(self.path), 60)), key=lambda i: math.dist(self.path[i], (x, y)))

    def aim(self, x, y, yaw, speed, angle, i):
        """(wheel angle that brings the car onto the path, index of the point aimed at); search from index i."""
        # Aim from where the car will be once the hands have caught up.
        ahead, soft = max(0.0, speed) * DELAY, slip(speed)
        turn = ahead / self.wheelbase * math.tan(math.radians(angle / self.ratio)) / soft
        px, py = x + ahead * math.cos(yaw + turn / 2), y + ahead * math.sin(yaw + turn / 2)
        yaw = wrap(yaw + turn)
        rx, ry = px - self.rear * math.cos(yaw), py - self.rear * math.sin(yaw)
        short, start = (3.2, 1.8) if self.racing else LOOK[:2]        # follow a planned dodge closely
        look = max(short, min(16.0, start + LOOK[2] * max(speed, 0)))
        while i < len(self.path) - 1 and math.dist(self.path[i], (rx, ry)) < look:
            i += 1
        tx, ty = self.path[i]
        bearing = wrap(math.atan2(ty - ry, tx - rx) - yaw)
        dist = max(math.dist((tx, ty), (rx, ry)), 3.0)
        tyre = math.degrees(math.atan(2 * self.wheelbase * math.sin(bearing) / dist * soft))
        return max(-430.0, min(430.0, tyre * self.ratio)), i

    def corners(self, near, count):
        """The speed the bend allows at every second metre of the path from `near` on."""
        out, n = [], len(self.path)
        for j in range(near, min(n - 4, near + count), 2):
            a, b, c = self.path[max(0, j - 4)], self.path[j], self.path[j + 4]
            turn = abs(wrap(math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(b[1] - a[1], b[0] - a[0])))
            bend = turn / max(1.0, (math.dist(a, b) + math.dist(b, c)) / 2)
            if self.bold:                           # as the player takes them
                side = grip(1.0 / max(bend, 1e-3))
            else:                                   # tight corners: hold the line
                side = self.side * (1.0 - 0.3 * max(0.0, min(1.0, (bend - 0.03) * 20)))
            out.append(max(2.8, math.sqrt(side / max(bend, 1e-4))))
        return out

    def plan(self, x, y, yaw, speed, cruise):
        """Wanted wheel angle (degrees, right positive) and speed (m/s)."""
        if len(self.path) < 3:
            return self.angle, 0.0
        near = self.near(x, y)
        self.off = math.dist(self.path[near], (x, y))
        wheel, _ = self.aim(x, y, yaw, speed, self.angle, near)

        best, n = cruise, len(self.path)
        for k, corner in enumerate(self.corners(near, n)):
            best = min(best, math.sqrt(corner**2 + 2 * self.brake * max(0, 2 * k - 3)))
        if n < VIEW - 10:       # the route ends in view
            best = min(best, math.sqrt(2 * self.brake * max(0.0, n - near - 6)))
        if self.off > 3.0:
            best = min(best, 4.0)
        return wheel, best

    def smooth(self, wanted, dt):
        """Hand-like motion: soft start, soft finish, no jumps."""
        w = 9.0
        self.rate += (w * w * (wanted - self.angle) - 2 * w * self.rate) * dt
        self.rate = max(-380.0, min(380.0, self.rate))
        self.angle += self.rate * dt
        return self.angle, self.rate


def simulate(points, cruise=40 / 3.6, delay=0.08):
    x, y = points[0]
    q = resample(points, 1.0, 8)
    yaw = math.atan2(q[-1][1] - y, q[-1][0] - x)
    d, v, t, dt = Driver(), 0.0, 0.0, 0.01
    lag, worst, offs, top, total = [0.0] * int(delay / dt), 0.0, [], 0.0, 0.0
    full = resample(points, 1.0, 1e9)
    at, wanted, target = 0, 0.0, 0.0
    while t < 900:
        if int(round(t / dt)) % 10 == 0:
            at = min(range(at, min(at + 40, len(full))), key=lambda i: math.dist(full[i], (x, y)))
            d.set_route([(x, y)] + full[at + 4:at + 300:5], x, y)      # as the game does
            err = math.dist(full[at], (x, y))
            offs.append(err)
            if err > worst:
                worst, spot = err, at
            if at >= len(full) - 9 or (v < 0.2 and t > 20):
                break
        if int(round(t / dt)) % 2 == 0:
            wanted, target = d.plan(x, y, yaw, v, cruise)
        a, r = d.smooth(wanted, dt)
        top = max(top, abs(r))
        lag.append(a)
        tyre = math.radians(max(-38, min(38, lag.pop(0) / WHEEL_PER_TYRE)))
        v += max(-3.0, min(2.0, (target - v) * 1.5)) * dt
        yaw += v / WHEELBASE * math.tan(tyre) * dt
        x += v * math.cos(yaw) * dt
        y += v * math.sin(yaw) * dt
        t += dt
    offs.sort()
    return dict(finished=at >= len(full) - 12, metres=at, of=len(full), seconds=round(t),
                usual_off=round(offs[len(offs) // 2], 2), off_95=round(offs[int(len(offs) * .95)], 2),
                worst_off=round(worst, 2), worst_at=spot, top_wheel_speed=round(top))


if __name__ == "__main__":
    with open(sys.argv[1]) as fh:
        route = [tuple(p) for p in json.load(fh)]
    good = True
    for c in (30, 40, 50):
        r = simulate(route, c / 3.6)
        ok = r["finished"] and r["worst_off"] < 1.5
        good &= ok
        print("PASS" if ok else "FAIL", f"{c} km/h:", r)
    sys.exit(0 if good else 1)
