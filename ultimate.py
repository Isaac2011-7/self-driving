"""ULTIMATE mode: the shortest time along the route, touching nothing. No game or wheel access here.

No speed limits, lights or lane rules. A lattice over (metres ahead, metres right of the GPS line)
is searched with every moving thing predicted to where it will be when we get there; then a separate
braking check over the chosen line gives the speed cap. Pure Python (numpy is not installed).

Lane discipline comes first: the path is the base line until something on it blocks or slows us. A decision
(an offset to hold, or the way back) is kept until it stops being clear; the lattice search is only for
when no single shift gets through.

Call Racer.plan at 10 Hz and give the Driver side = 6, brake = 6, so it does not slow the weaving.
"""
import math
import time
from bisect import bisect_left

from driver import wrap

VMAX = 40.0             # m/s. Stopping from this stays within the 165 m that traffic is watched.
LAT = 6.0               # sideways acceleration, m/s^2
ACC = 4.0
BRAKE = 4.5             # what the cap counts on: the pedals only reach about this without overshoot
REACT = 0.35            # s
STEP = 0.6              # lattice spacing sideways, m
WIDEST = 7.0            # never further than this from the GPS line
UNKNOWN = 5.5           # beyond this only on ground known to be drivable
NEAR, FAR = 14, 7       # stations at ds, then at 2 ds
INF = 1e18
WHEELBASE, REAR = 3.21, 1.57    # the taxi
CELL = 4.0                      # walls are indexed in squares this big
DRES, DOFF, DBITS = 0.25, 10.0, 80      # sideways resolution of the wall picture, and how far it reaches
AROUND = [(u, v, u * u + v * v) for u in range(-3, 4) for v in range(-3, 4)]


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def span(p, v, r):
    """Times t at which |p + v t| < r, or None."""
    if abs(v) < 0.15:
        return (-INF, INF) if abs(p) < r else None
    a, b = (-r - p) / v, (r - p) / v
    return (a, b) if a < b else (b, a)


class Obstacle:
    __slots__ = ("person", "s", "d", "vs", "vd", "hs", "hd", "cutting")

    def __init__(self, person, s, d, vs, vd, hs, hd, cutting=False):
        self.person, self.s, self.d, self.vs, self.vd, self.hs, self.hd, self.cutting = person, s, d, vs, vd, hs, hd, cutting


class Racer:
    def __init__(self, half=2.35, width=0.95):
        self.half, self.width = half, width
        self.prev = None            # last path, world points
        self.last = None            # last pose
        self.walls, self.cells = None, {}
        self.info = {}
        self.widest = WIDEST

    # ---- geometry ---------------------------------------------------------------------------

    dodging = False         # only small dodges inside the lane (reach given): the lane is the way, not a squeeze
    bold = False            # ULTIMATE on its own: squeeze closer past things, and faster

    def _frame(self, base):
        n = len(base)
        h = []
        for i in range(n):
            a, b = base[i - 2 if i > 1 else 0], base[i + 2 if i < n - 2 else n - 1]
            h.append(math.atan2(b[1] - a[1], b[0] - a[0]))
        self.base, self.h, self.n = base, h, n
        self.cs, self.sn = [math.cos(q) for q in h], [math.sin(q) for q in h]

    def _project(self, x, y):
        """(metres along base, metres to the right, index)"""
        base, n = self.base, self.n
        best, at = INF, 0
        for i in range(0, n, 6):
            q = (base[i][0] - x) ** 2 + (base[i][1] - y) ** 2
            if q < best:
                best, at = q, i
        for i in range(max(0, at - 5), min(n, at + 6)):
            q = (base[i][0] - x) ** 2 + (base[i][1] - y) ** 2
            if q < best:
                best, at = q, i
        dx, dy = x - base[at][0], y - base[at][1]
        return at + dx * self.cs[at] + dy * self.sn[at], -dx * self.sn[at] + dy * self.cs[at], at

    def _at(self, s, d):
        i = int(clamp(s + 0.5, 0, self.n - 1))
        e = s - i
        return (self.base[i][0] + e * self.cs[i] - d * self.sn[i], self.base[i][1] + e * self.sn[i] + d * self.cs[i])

    def _start(self, x, y, yaw, speed, near):
        """Where the new line begins: on the previous line if the car is still on it."""
        s0 = near + (x - self.base[near][0]) * self.cs[near] + (y - self.base[near][1]) * self.sn[near]
        car = -(x - self.base[near][0]) * self.sn[near] + (y - self.base[near][1]) * self.cs[near]
        slope = clamp(math.tan(clamp(wrap(yaw - self.h[near]), -1.0, 1.0)), -0.35, 0.35)
        d0, at = car, None
        p = self.prev
        if p:
            at = min(range(len(p)), key=lambda i: (p[i][0] - x) ** 2 + (p[i][1] - y) ** 2)
            i = min(max(at, 0), len(p) - 2)
            ax, ay = p[i]
            bx, by = p[i + 1]
            L = math.hypot(bx - ax, by - ay) or 1.0
            u = ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / L
            qx, qy = ax + (bx - ax) / L * u, ay + (by - ay) / L * u
            pd = self._project(qx, qy)[1]
            if abs(car - pd) < 2.5:
                d0 = car - clamp(car - pd, -0.35, 0.35)
                j = min(i + 4, len(p) - 1)
                s2, d2, _ = self._project(*p[j])
                s1, d1, _ = self._project(ax, ay)
                s3, d3, _ = self._project(*p[min(i + 14, len(p) - 1)])
                if abs(d3 - pd) > 4.0:             # the old line goes somewhere else: a new route
                    d0, at = car, None
                elif s2 - s1 > 1.0 and speed > 2.0:
                    slope = clamp((d2 - d1) / (s2 - s1), -0.35, 0.35)
            else:
                at = None
        return s0, car, clamp(d0, -12.0, 12.0), slope, at      # hopelessly far off: aim back, do not stall

    def _obstacles(self, things, s0, car, x, y):
        out = []
        for t in things:
            if (t.x - x) ** 2 + (t.y - y) ** 2 > 200.0 ** 2:
                continue
            s, d, i = self._project(t.x, t.y)
            c, q = self.cs[i], self.sn[i]
            vs, vd = t.vx * c + t.vy * q, -t.vx * q + t.vy * c
            person = t.kind == "person"
            if person:
                hs = hd = t.wide
            else:
                rel = t.yaw - self.h[i]
                a, b = abs(math.cos(rel)), abs(math.sin(rel))
                hs, hd = a * t.half + b * t.wide, b * t.half + a * t.wide
                if abs(vd) < 0.25:
                    vd = 0.0
            s -= s0
            if abs(d) > 30 or s < -25:
                continue
            if s < -1.0:
                if vs < 0.5 and s < -(self.half + hs):
                    continue                     # behind and not coming
                if s < -2.0 and abs(d - car) < self.width + hd + 0.3 and not person:
                    continue                     # following us: not ours to dodge
            cutting = 0.0
            if not person and 0.0 < abs(vd) <= abs(vs):
                # changing lane, not crossing: it will take about one lane, so treat that as full
                cutting = shift = clamp(vd * 5.0, -3.3, 3.3)
                d, hd, vd = d + shift / 2, hd + abs(shift) / 2, 0.0
            out.append(Obstacle(person, s, d, vs, vd, hs, hd, cutting))
        return out

    def _index(self, walls):
        """Sort a new list of walls into squares. Once per list: there are thousands of them."""
        if walls is self.walls:
            return
        cells = {}
        for w in walls:
            key = (int(w[0] // CELL), int(w[1] // CELL))
            c = cells.get(key)
            if c is None:
                cells[key] = [w]
            else:
                c.append(w)
        self.walls, self.cells = walls, cells

    def _strip(self, s0, ahead):
        """The walls beside the next `ahead` metres of route, as (metres ahead, metres right, radius)."""
        cells, base = self.cells, self.base
        if not cells:
            return []
        seen = {}
        for i in range(max(0, int(s0) - 4), min(self.n, int(s0 + ahead) + 6), 4):
            a, b = int(base[i][0] // CELL), int(base[i][1] // CELL)
            for du, dv, q in AROUND:
                key = (a + du, b + dv)
                if key in cells:
                    old = seen.get(key)
                    if old is None or q < old[0]:
                        seen[key] = (q, i)          # the route point nearest to this square
        out, cs, sn, last = [], self.cs, self.sn, self.n - 1
        for key, (_, i) in seen.items():
            bx, by = base[i]
            c, q = cs[i], sn[i]
            for wx, wy, r in cells[key]:
                j = i + int((wx - bx) * c + (wy - by) * q + 0.5)
                j = 0 if j < 0 else last if j > last else j
                j += int((wx - base[j][0]) * cs[j] + (wy - base[j][1]) * sn[j] + 0.5)    # again, for bends
                j = 0 if j < 0 else last if j > last else j
                dx, dy = wx - base[j][0], wy - base[j][1]
                d = dy * cs[j] - dx * sn[j]
                if -9.5 < d < 9.5:
                    s = j + dx * cs[j] + dy * sn[j] - s0
                    if -4.0 < s < ahead + 4.0:
                        out.append((s, d, r))
        return out

    def _picture(self, strip, length, d0, spare, beside=6.0):
        """For every metre ahead, a bit for every sideways position the car cannot be at. Up to `beside` metres
        in front of the bumper it only asks to hold the distance we have."""
        occ = [0] * (int(length) + 8)
        half, width, size = self.half, self.width, len(occ)
        for s, d, r in strip:
            reach = width + r + spare
            if s < half + r + beside:   # right beside us now: hold our distance, do not freeze or veer
                have = abs(d - d0) - 0.03
                if have < reach:
                    reach = max(width + r - 0.1, have)
            lo = int((d - reach + DOFF) / DRES + 1.0)
            hi = int((d + reach + DOFF) / DRES) + 1
            if lo < 0:
                lo = 0
            if hi > DBITS:
                hi = DBITS
            if hi <= lo:
                continue
            bits = ((1 << (hi - lo)) - 1) << lo
            a, b = int(s - half - r + 4.5), int(s + half + r + 4.5) + 1
            for q in range(a if a > 0 else 0, b if b < size else size):
                occ[q] |= bits
        return occ

    # ---- the search -------------------------------------------------------------------------

    def _search(self, obs, strip, roads, s0, d0, slope, speed, prevd, tight):
        ds = clamp(0.32 * speed, 3.5, 8.0)
        S = [0.0]
        for k in range(NEAR + FAR):
            S.append(S[-1] + (ds if k < NEAR else 2 * ds))
        while len(S) > 6 and s0 + S[-1] > self.n + 2 * ds:
            S.pop()
        K = len(S)
        jlo = min(0, int(math.ceil((-self.widest - d0) / STEP)))
        jhi = max(0, int(math.floor((self.widest - d0) / STEP)))
        D = [d0 + j * STEP for j in range(jlo, jhi + 1)]
        J = len(D)

        # per node: ground penalty (None = must not go there), blocked times, speed beside people
        ground = [[0.0] * J for _ in range(K)]
        blocked = [[None] * J for _ in range(K)]
        slow = [[VMAX] * J for _ in range(K)]
        shy = [[None] * J for _ in range(K)]        # beside a moving car: it may move over
        kb = [0.0] * K
        for k in range(1, K):
            i = int(clamp(s0 + S[k], 3, self.n - 4))
            kb[k] = clamp(wrap(self.h[i + 3] - self.h[i - 3]) / 6.0, -0.12, 0.12)
            row = ground[k]
            for j in range(J):
                d = D[j]
                a = abs(d)
                if a < 3.5:
                    row[j] = 0.0008 * a
                    continue
                known = roads is not None and roads(*self._at(s0 + S[k], d)) is True
                if known:
                    row[j] = 0.0012 * a
                elif a > UNKNOWN and roads is not None and a > abs(d0) - 0.1 * S[k]:
                    row[j] = None
                else:
                    row[j] = 0.004 * a if a < 5.0 else 0.012 * a

        # walls: what each half of each station's stretch cannot be driven at
        first, second = [0] * K, [0] * K
        if strip:
            occ = self._picture(strip, S[-1], d0, 0.22 if tight else 0.45)
            for k in range(1, K):
                a, b = int(S[k - 1] + 4.5), int(S[k] + 4.5)
                m = (a + b) // 2
                u = v = 0
                for q in range(a, m + 1):
                    u |= occ[q]
                for q in range(m, b + 1):
                    v |= occ[q]
                first[k], second[k] = u, v
        bit = [int(clamp((d + DOFF) / DRES + 0.5, 0, DBITS - 1)) for d in D]

        for o in obs:
            if o.person:
                margin = 0.55 if tight else 1.25
                pad = 0.8
            else:
                margin = (0.22 if tight else 0.5) + (0.0 if tight else 0.008 * min(30.0, abs(speed - o.vs)))
                pad = 0.5 if tight else 1.0
            # already in the way of something coming: getting out counts for more than spare room
            caught = tight and not o.person and o.vs < -0.5 and abs(o.d - d0) < self.width + o.hd + 0.2
            if caught:
                margin, pad = 0.15, 0.0
            moving = abs(o.vs) > 0.5 or abs(o.vd) > 0.3
            od, ohd = o.d, o.hd
            if tight and o.cutting:     # no room for the whole lane change: dodge where it is heading first
                od, ohd = od - o.cutting * 0.25, ohd - abs(o.cutting) * 0.25
            for k in range(1, K):
                gap = S[k] - S[k - 1]
                reach_s = self.half + o.hs + pad + max(0.0, gap / 2 - 4.0)
                ts = span(o.s - S[k], o.vs, reach_s)
                if ts is None or ts[1] < 0:
                    continue
                a, b = ts
                if moving:
                    ta = max(0.0, a)
                    slack = 0.15 + 0.07 * min(ta, 8.0)
                    a, b = a - slack, b + slack
                    if o.vs < -0.5 and not o.person:    # never be caught half way across its lane
                        a, b = a - (0.0 if caught else 0.3 if tight else 0.8), b + 0.3
                else:
                    ta = 0.0
                R = self.width + ohd + margin
                if o.person and not tight:
                    R += min(0.9, (0.45 if moving else 0.15) * S[k] / max(speed, 6.0))
                dlo = od + min(o.vd * max(a, 0.0), o.vd * min(b, 12.0)) if o.vd else od
                dhi = od + max(o.vd * max(a, 0.0), o.vd * min(b, 12.0)) if o.vd else od
                wide = R + (3.5 if o.person else 0.35)
                if not o.person and o.vs > 1.0 and not tight:
                    wide = R + 1.6
                    for j in range(max(0, int((od - wide - D[0]) / STEP)), min(J, int((od + wide - D[0]) / STEP) + 2)):
                        near = wide - abs(D[j] - od)
                        if near > 0:
                            if shy[k][j] is None:
                                shy[k][j] = []
                            shy[k][j].append((a, b, 0.12 * min(near, 1.6)))
                for j in range(max(0, int((dlo - wide - D[0]) / STEP)), min(J, int((dhi + wide - D[0]) / STEP) + 2)):
                    d = D[j]
                    if d < dlo - wide or d > dhi + wide:
                        continue
                    if o.person:
                        clear = max(dlo - d, d - dhi, 0.0) - self.width - ohd
                        if clear < 3.5:
                            v = 3.0 + 5.0 * max(0.0, clear - 1.2)
                            if v < slow[k][j] and ta < 6.0:
                                slow[k][j] = v
                    core = span(od - d, o.vd, R)
                    wider = span(od - d, o.vd, R + 0.3)
                    if wider is None:
                        continue
                    A, B = max(a, wider[0]), min(b, wider[1])
                    if A >= B or B < 0:
                        continue
                    if core is None:
                        c, e = INF, -INF
                    else:
                        c, e = max(a, core[0]), min(b, core[1])
                        if c >= e or e < 0:
                            c, e = INF, -INF
                    if blocked[k][j] is None:
                        blocked[k][j] = []
                    blocked[k][j].append((c, e, A, B, o.vs, o.s))

        NM = 5
        size = J * NM
        cost = [INF] * size
        time = [0.0] * size
        vel = [0.0] * size
        m0 = int(clamp(round(slope * ds / STEP), -2, 2))
        start = -jlo * NM + m0 + 2
        cost[start], vel[start] = 0.0, max(speed, 0.0)
        layers = [(cost, time, vel, None)]
        unit = STEP / ds
        sqrt, hypot = math.sqrt, math.hypot
        for k in range(K - 1):
            gap = S[k + 1] - S[k]
            mul = 1 if k < NEAR else 2
            ncost, ntime, nvel, back = [INF] * size, [0.0] * size, [0.0] * size, [-1] * size
            gr, bl, sl = ground[k + 1], blocked[k + 1], slow[k + 1]
            bend = kb[k + 1]
            want = prevd[k + 1] if prevd and k + 1 < len(prevd) and k < 9 else None
            any_ = False
            wa, wb = first[k + 1], second[k + 1]
            for idx in range(size):
                c0 = cost[idx]
                if c0 >= INF:
                    continue
                j, m = divmod(idx, NM)
                m -= 2
                t0, v0 = time[idx], vel[idx]
                for m1 in (m - 1, m, m + 1):
                    if m1 < -2 or m1 > 2:
                        continue
                    j1 = j + m1 * mul
                    if j1 < 0 or j1 >= J:
                        continue
                    g = gr[j1]
                    if g is None:
                        continue
                    if wa or wb:
                        p, q = bit[j], bit[j1]
                        mid = (p + q) >> 1
                        if (wa & (((2 << abs(mid - p)) - 1) << (p if p < mid else mid))
                                or wb & (((2 << abs(q - mid)) - 1) << (q if q < mid else mid))):
                            continue
                    d = D[j1]
                    inside = 1.0 - d * bend
                    if inside < 0.4:
                        inside = 0.4
                    length = hypot(gap * inside, (d - D[j]))
                    turn = abs(bend / inside + (m1 - m) * unit / gap)
                    if turn > 0.21:
                        continue
                    top = sqrt(LAT / turn) if turn > LAT / (VMAX * VMAX) else VMAX
                    if sl[j1] < top:
                        top = sl[j1]
                    v1 = sqrt(v0 * v0 + 2 * ACC * length)
                    extra = 0.0
                    if top < v1:
                        v1 = top
                        low = v0 * v0 - 2 * 1.55 * BRAKE * length
                        if low > v1 * v1:
                            v1 = sqrt(low)
                            extra = 0.6 * (v1 - top) / 5.0
                    t1 = t0 + 2 * length / max(v0 + v1, 3.0)
                    hit = bl[j1]
                    if hit:
                        dead = False
                        for lo, hi, LO, HI, vs, os_ in hit:
                            if m1:
                                lo, hi = LO, HI
                            if t1 < lo or t0 > hi:
                                if vs < -0.5 and t1 < lo < t1 + 2.0:
                                    extra += 0.5 * (t1 + 2.0 - lo)      # cutting it fine
                                continue
                            # Something will be there. Moving our way: we can sit behind it.
                            room = os_ + vs * t0 - S[k] - 5.5
                            if (vs > 0.5 and hi < 40.0 and room > -4.5
                                    and max(0.0, v0 - vs) ** 2 < 12.0 * max(0.0, room) + 9.0):
                                t1 = max(t1, hi + gap / max(vs, 1.0) * 0.5)
                                v1 = min(v1, vs)
                            elif (-0.5 <= vs <= 0.5 and hi < t1 + 8.0 and v0 * v0 < 12.0 * max(0.0, S[k] - 2.0) + 4.0):
                                extra += 0.4            # it is crossing: ease off and let it
                                t1, v1 = max(t1, hi), min(v1, 3.0)
                            else:
                                dead = True
                                break
                        if dead:
                            continue
                    if shy[k + 1][j1]:
                        for lo, hi, w in shy[k + 1][j1]:
                            if lo < t1 and t0 < hi:
                                extra += w
                    c = c0 + (t1 - t0) + extra + g * gap + 0.012 * abs(m1 - m) + 0.002 * abs(m1)
                    if want is not None:
                        c += 0.012 * abs(d - want)
                    n = j1 * NM + m1 + 2
                    if c < ncost[n]:
                        ncost[n], ntime[n], nvel[n], back[n] = c, t1, v1, idx
                        any_ = True
            if not any_:
                break
            cost, time, vel = ncost, ntime, nvel
            layers.append((cost, time, vel, back))

        last = len(layers) - 1
        full = last == K - 1
        best, pick = INF, None
        coming = [o for o in obs if o.vs < -0.5 and not o.person]
        first = last if full else 1
        for k in range(first, last + 1) if last else ():
            cost, time, vel, _ = layers[k]
            for idx in range(size):
                c = cost[idx]
                if c >= INF:
                    continue
                d = D[idx // NM]
                if full:
                    lost = max(0.0, 28.0 - vel[idx])
                    c += lost * lost / (2 * ACC * 28.0) + 0.04 * abs(d) + 0.05 * abs(idx % NM - 2)
                else:               # nowhere to go: get as far as is sensible, without flailing about
                    c = 0.05 * c - (S[k] - 1.2 * abs(d - d0) - 0.5 * abs(d)) + 2.0 * abs(idx % NM - 2)
                    # we may have to stand here: not where something is still going to come through
                    t = layers[k][1][idx]
                    for lo, hi, LO, HI, vs, _ in blocked[k][idx // NM] or ():
                        if vs < -0.5 and hi > t and lo < t + 12.0:
                            c += 60.0 if lo < INF else 25.0
                            break
                    for o in coming:            # and if we must, as little into its way as can be
                        depth = self.width + o.hd + 0.4 - abs(D[idx // NM] - o.d)
                        if depth > 0 and o.s > S[k] - 3.0:
                            c += 40.0 * depth
                if c < best:
                    best, pick = c, (k, idx)
        if pick is None:
            return [(0.0, d0, slope)], False, 0.0
        k, idx = pick
        nodes = []
        reach_t = layers[k][1][idx]
        while k > 0:
            j, m = divmod(idx, NM)
            nodes.append((S[k], D[j], (m - 2) * unit))
            idx = layers[k][3][idx]
            k -= 1
        nodes.append((0.0, d0, slope))
        nodes.reverse()
        return nodes, full, reach_t

    def _line(self, nodes, s0, near):
        """The lattice nodes as a smooth line with one point per metre of base."""
        slopes = [nodes[0][2]]
        for i in range(1, len(nodes)):
            a = (nodes[i][1] - nodes[i - 1][1]) / (nodes[i][0] - nodes[i - 1][0])
            if i + 1 < len(nodes):
                b = (nodes[i + 1][1] - nodes[i][1]) / (nodes[i + 1][0] - nodes[i][0])
                slopes.append(0.0 if a * b <= 0 else (a + b) / 2)
            else:
                slopes.append(a * 0.5)
        ds_, k, offs = nodes[0][2], 0, []
        for i in range(self.n):
            s = i - s0
            if s <= 0:
                d = nodes[0][1] + ds_ * max(s, -4.0)
            elif s >= nodes[-1][0]:
                d = nodes[-1][1]
            else:
                while nodes[k + 1][0] < s:
                    k += 1
                (a, p, _), (b, q, _) = nodes[k], nodes[k + 1]
                L = b - a
                u = (s - a) / L
                u2, u3 = u * u, u * u * u
                d = ((2 * u3 - 3 * u2 + 1) * p + (u3 - 2 * u2 + u) * L * slopes[k]
                     + (-2 * u3 + 3 * u2) * q + (u3 - u2) * L * slopes[k + 1])
            offs.append(d)
        return offs

    # ---- the speed that still allows stopping ----------------------------------------------

    def _rollout(self, path, s0, x, y, yaw, speed, bend):
        """Where the car will really go: the driver aims ahead on the line and the wheel takes time."""
        out = []
        c, q = math.cos(yaw), math.sin(yaw)
        rx, ry = x - REAR * c, y - REAR * q
        look = max(4.5, min(16.0, 3.0 + 0.6 * speed))
        lag = min(1.0, 1.0 / max(1.5, speed * 0.5))
        i = min(max(0, int(s0)), len(path) - 1)
        n = len(path)
        for step in range(32):
            while i < n - 1 and (path[i][0] - rx) ** 2 + (path[i][1] - ry) ** 2 < look * look:
                i += 1
            dx, dy = path[i][0] - rx, path[i][1] - ry
            dist = max(math.hypot(dx, dy), 3.0)
            want = clamp(2 * math.sin(math.atan2(dy, dx) - yaw) / dist, -0.24, 0.24)
            bend += (want - bend) * lag
            yaw += bend
            c, q = math.cos(yaw), math.sin(yaw)
            rx, ry = rx + c, ry + q
            px, py = rx + REAR * c, ry + REAR * q
            j = int(clamp(s0 + step + 1.5, 0, self.n - 1))
            ex, ey = px - self.base[j][0], py - self.base[j][1]
            s = j + ex * self.cs[j] + ey * self.sn[j] - s0
            d = -ex * self.sn[j] + ey * self.cs[j]
            out.append((s if s > 0 else 0.0, d, abs(math.sin(wrap(yaw - self.h[j]))), px, py, yaw))
        return out

    def _scrape(self, path, s0, pose, roll, reach, speed, limit):
        """Walk the car's outline along its own track and then the line, against the real circles."""
        cells, half, width = self.cells, self.half, self.width
        poses = [(p[0], p[3], p[4], p[5]) for p in roll if p[0] <= reach]
        s = poses[-1][0] + 1.5 if poses else 1.0
        while s <= reach and s0 + s < self.n - 2:
            i = max(1, int(s0 + s + 0.5))
            a, b = path[i - 1], path[i + 1]
            poses.append((s, path[i][0], path[i][1], math.atan2(b[1] - a[1], b[0] - a[0])))
            s += 1.5
        x, y, yaw = pose
        c0, q0 = math.cos(yaw), math.sin(yaw)
        for s, px, py, h in poses:
            c, q = math.cos(h), math.sin(h)
            a, b = int(px // CELL), int(py // CELL)
            for u in (a - 1, a, a + 1):
                for v in (b - 1, b, b + 1):
                    for wx, wy, r in cells.get((u, v), ()):
                        dx, dy = wx - px, wy - py
                        along, side = abs(dx * c + dy * q) - half, abs(dy * c - dx * q) - width
                        if along > 1.6 or side > 1.6:
                            continue
                        gap = math.hypot(along if along > 0 else 0.0, side if side > 0 else 0.0) - r
                        if gap >= 0.8:
                            continue
                        least, easy = (0.08, 0.20) if self.bold else (0.22, 0.35)
                        if gap < least:
                            dx, dy = wx - x, wy - y
                            now = math.hypot(max(0.0, abs(dx * c0 + dy * q0) - half),
                                             max(0.0, abs(dy * c0 - dx * q0) - width)) - r
                            if now < 0.25 and gap > now - 0.04:
                                limit(math.sqrt(9.0 + 2 * BRAKE * s), "squeezing past")    # already this close
                            else:                                   # stop well short of it
                                room = max(0.0, s - (2.0 if self.bold else 3.0) - speed * 0.3)
                                limit(math.sqrt(2 * BRAKE * room), "blocked")
                            continue
                        if not self.dodging:
                            slow = (7.0 if self.bold else 4.0) if gap < easy else (9.0 if self.bold else 6.0) + 70.0 * (gap - easy)
                        elif self.bold:
                            slow = 7.0 if gap < easy else 9.0 + 70.0 * (gap - easy)
                        else:           # a kerb, a post beside the lane: clear of the body is clear
                            slow = 6.0 + 45.0 * (gap - least) if gap < easy else 14.0 + 80.0 * (gap - easy)
                        limit(math.sqrt(slow * slow + 2 * BRAKE * s), "squeezing past")

    def _cap(self, offs, obs, s0, car, speed, end, roll, path, pose):
        best, why = VMAX, ""
        reach = min(int(speed * speed / (2 * BRAKE) + speed * 1.5 + 45), 210)
        v = max(speed, 3.0)
        # (metres ahead, metres right, how far we are turned): the car's own track, then the line
        pts = [(0.0, car, 0.0)] + [p[:3] for p in roll if p[0] <= reach]
        s = pts[-1][0] + 1.0
        while s <= reach and s0 + s < self.n - 1:
            i = int(s0 + s)
            e = s0 + s - i
            d = offs[i] + (offs[i + 1] - offs[i]) * e
            lean = offs[i + 1] - offs[i]
            pts.append((s, d, abs(lean)))
            s += 2.0

        def limit(value, text):
            nonlocal best, why
            if value < best:
                best, why = value, text

        for p in roll[:int(speed * 1.5) + 8]:       # a kink it would swing wide of: take it slower
            if abs(p[1] - offs[int(clamp(s0 + p[0] + 0.5, 0, self.n - 1))]) > 1.0:
                limit(math.sqrt(16.0 + 2 * BRAKE * p[0]), "bend")
                break

        sharp = any(abs(wrap(self.h[min(i + 4, self.n - 1)] - self.h[max(i - 4, 0)])) > 0.9
                    for i in range(int(clamp(s0, 0, self.n - 1)), int(clamp(s0 + 30, 0, self.n - 1)), 2))
        front = self.half
        for o in obs:
            side = self.width + o.hd + (1.2 if sharp and o.vs < -0.5 else 0.0)     # we cut corners there
            if o.person:
                name = "person ahead"
                for s, d, lean in pts:
                    ahead = o.s + clamp(o.vs, -3, 3) * s / v - s
                    if abs(ahead) > front + o.hs + 1.0:
                        continue
                    t = s / v
                    a, b = o.d + o.vd * max(0.0, t - 0.6), o.d + o.vd * (t + 0.8)
                    clear = max(min(a, b) - d, d - max(a, b), 0.0) - side - 0.3 * lean
                    dist = max(0.0, s - REACT * speed)
                    if clear >= 1.0 and self.dodging and o.vd == 0:
                        continue                    # standing well clear of the car: on the pavement
                    if clear < 0.35:
                        room = max(0.0, o.s - front - o.hs - 2.0 - REACT * speed * 0.5) if o.vd == 0 else max(0.0, s - 2.0)
                        limit(math.sqrt(2 * BRAKE * min(room, dist)), name)
                    else:
                        slow = 2.5 + 6.0 * max(0.0, clear - 0.7) if not self.dodging or o.vd else 4.0 + 20.0 * (clear - 0.35)
                        limit(math.sqrt(slow * slow + 2 * BRAKE * dist), name)
                continue
            lead = max(0.0, o.vs)
            for s, d, lean in pts:
                t = s / v
                need = front + o.hs + 0.25
                lo, hi = o.s - need, o.s + need
                if o.vs > 0.5:
                    hi += o.vs * (t + 0.8)      # it may be anywhere from here on by then
                elif o.vs < -0.5:
                    lo += o.vs * (t + 0.8)
                    hi += o.vs * max(0.0, t - 0.8)
                if not lo <= s <= hi:
                    continue
                if o.vd:
                    a, b = o.d + o.vd * max(0.0, t - 0.7), o.d + o.vd * (t + 0.7)
                    off = max(min(a, b) - d, d - max(a, b), 0.0)
                else:
                    off = abs(o.d - d)
                clear = off - side - min(0.15, 0.5 * lean)
                if clear >= 0.25:
                    if abs(o.s + o.vs * t - s) < need + 3:       # abreast there: how much faster may we be
                        if abs(o.vs) <= 0.5:
                            most = 99.0 if clear >= 0.58 else 3.0 + 42.0 * (clear - 0.25)
                        elif o.vs > 0:
                            most = 99.0 if clear >= 0.75 else o.vs + (11.0 + 80.0 * (clear - 0.48) if clear >= 0.48
                                                                      else 2.0 + 39.0 * (clear - 0.25))
                        else:
                            most = 99.0 if clear >= 0.75 else 6.0 + 30.0 * (clear - 0.25)
                        if most < 99.0:
                            limit(math.sqrt(most * most + 2 * BRAKE * s), "squeezing past")
                    continue
                if o.s < -1.0:
                    continue                    # beside or behind: braking would not help
                if (o.cutting and o.s < 9.0 and speed > lead + 3.0
                        and (speed - lead) ** 2 > 13.0 * max(0.0, o.s - need)):
                    continue                    # cutting in beside us, too late to brake: get past it
                if o.vs >= -0.5:
                    room = o.s - need - (4.0 if o.vs <= 0.5 else 1.6) - REACT * max(0.0, speed - lead)
                    value = math.sqrt(0.65 * lead * lead + 2 * BRAKE * room) if room > 0 else lead * 0.6
                else:                           # coming at us: stop well before we would meet
                    u = -o.vs
                    room = o.s - need - 3.0 - u * REACT
                    value = max(0.0, -(REACT * BRAKE + u) + math.sqrt((REACT * BRAKE + u) ** 2 + 2 * BRAKE * max(0.0, room)))
                    if value < 6.0 and abs(o.d - car) < side + 0.2:
                        out = next((q for q, p, _ in pts if abs(o.d - p) > side + 0.25), None)
                        if out is not None and out / 4.0 + 0.3 < (o.s - front - o.hs - out) / u:
                            limit(6.0, "getting out of its way")
                            break           # stopping here would be standing in front of it
                limit(value, "car ahead, %.0f m" % max(0.0, o.s - front - o.hs))
                break

        if self.cells:
            self._scrape(path, s0, pose, roll, min(reach, int(speed * speed / (2 * BRAKE) + speed * 0.8 + 14)),
                         speed, limit)

        for i in range(1, len(pts) - 1):
            (s1, d1, _), (s2, d2, _), (s3, d3, _) = pts[max(0, i - 3)], pts[i], pts[min(len(pts) - 1, i + 3)]
            if s2 <= s1 or s3 <= s2:
                continue
            j = int(clamp(s0 + s2, 3, self.n - 4))
            turn = abs(wrap(self.h[min(j + 4, self.n - 1)] - self.h[max(j - 4, 0)]) / 8.0 + ((d3 - d2) / (s3 - s2) - (d2 - d1) / (s2 - s1)) * 2 / (s3 - s1))
            if turn > 0.004:
                limit(math.sqrt(LAT * 1.1 / turn + 2 * BRAKE * s2), "bend")

        if end is not None:                  # the search could not get past something
            limit(math.sqrt(2 * BRAKE * max(0.0, end - 3.0 - REACT * speed)), "blocked")
        if s0 > self.n - 60 and self.n < 250:
            limit(math.sqrt(2 * BRAKE * max(0.0, self.n - s0 - 6)), "end of route")
        return best, why

    # ---- lane discipline: one shift, decided once and kept ------------------------------------

    def _kept(self, at, s0, length):
        """The last path as offsets from this base, one per metre ahead."""
        p, base = self.prev, self.base
        j = int(clamp(s0, 0, self.n - 1))
        pts = []
        for i in range(max(0, at - 3), len(p)):
            x, y = p[i]
            while j < self.n - 1 and (base[j + 1][0] - x) ** 2 + (base[j + 1][1] - y) ** 2 <= (base[j][0] - x) ** 2 + (base[j][1] - y) ** 2:
                j += 1
            while j > 0 and (base[j - 1][0] - x) ** 2 + (base[j - 1][1] - y) ** 2 < (base[j][0] - x) ** 2 + (base[j][1] - y) ** 2:
                j -= 1
            dx, dy = x - base[j][0], y - base[j][1]
            s = j + dx * self.cs[j] + dy * self.sn[j] - s0
            d = -dx * self.sn[j] + dy * self.cs[j]
            if not pts or s > pts[-1][0] + 0.05:
                pts.append((s, d))
            if s > length or j >= self.n - 1:
                break
        if len(pts) < 2:
            return None
        out, k = [], 0
        for q in range(int(length) + 1):
            while k < len(pts) - 2 and pts[k + 1][0] < q:
                k += 1
            (a, u), (b, v) = pts[k], pts[k + 1]
            out.append(u + (v - u) * clamp((q - a) / (b - a), 0.0, 1.0))
        if max(map(abs, out)) < 0.06:
            return [0.0] * len(out)
        return out

    @staticmethod
    def _shift(d0, m0, d1, run, length):
        """Offsets from (d0, slope m0) over to d1 within `run` metres, then held."""
        out = []
        for q in range(int(length) + 1):
            if q >= run:
                out.append(d1)
                continue
            u = q / run
            u2, u3 = u * u, u * u * u
            out.append((2 * u3 - 3 * u2 + 1) * d0 + (u3 - 2 * u2 + u) * run * m0 + (-2 * u3 + 3 * u2) * d1)
        return out

    @staticmethod
    def _reaches(occ, d0, m0, d1, run, length):
        """_clear of the line _shift would make, without making it."""
        a, c = run * m0, d1 - d0
        u2 = 3 * c - 2 * a          # d0 + a u + u2 u^2 + u3 u^3
        u3 = a - 2 * c
        turn = min(length + 1, int(math.ceil(run)))
        step = 1.0 / run
        for q in range(turn):
            m = occ[q + 4]
            if m:
                u = q * step
                b = int((d0 + u * (a + u * (u2 + u * u3)) + DOFF) / DRES + 0.5)
                if 0 <= b < DBITS and m >> b & 1:
                    return q
        b = int((d1 + DOFF) / DRES + 0.5)
        if 0 <= b < DBITS:
            bit = 1 << b
            for q in range(turn, length + 1):
                if occ[q + 4] & bit:
                    return q
        return 10 ** 6

    @staticmethod
    def _back(keep, start, run):
        """The kept line, easing back to the base line from `start` metres ahead."""
        out = []
        for q, d in enumerate(keep):
            u = clamp((q - start) / run, 0.0, 1.0)
            out.append(d * (1 - u * u * (3 - 2 * u)))
        return out

    def _things(self, obs, speed, car, length, comfy):
        """Like the walls picture, for what moves or stands: where it will be when we get that far."""
        occ = [0] * (int(length) + 8)
        fast, slow = max(speed + 3.0, 14.0), max(speed, 7.0)
        late = max(0.55 * speed, 4.0)       # swerving costs speed: something coming may find us still there
        half, width = self.half, self.width
        for o in obs:
            if o.person:
                gap = 1.25 if comfy else 1.2
            elif o.vs < -0.5:
                gap = 0.9 if comfy else 0.55
            else:
                gap = 0.85 if comfy else 0.55
            R = width + o.hd + gap
            need = half + o.hs + (1.5 if comfy else 0.6)
            for q in range(int(length) + 1):
                a, b = q / fast, q / (late if o.vs < -0.5 else slow) + (0.4 if o.vs else 0.0)
                if o.vs >= 0:
                    lo, hi = o.s + o.vs * a, o.s + o.vs * b
                else:
                    lo, hi = o.s + o.vs * (b + 0.5), o.s + o.vs * a
                if q < lo - need or q > hi + need:
                    continue
                r, left, right = R, o.d, o.d
                if o.vd:
                    u, v = o.d + o.vd * max(0.0, a - 0.4), o.d + o.vd * min(b + 0.4, 8.0)
                    left, right = min(u, v), max(u, v)
                if o.person:
                    r += min(0.8, 0.3 * a)
                if q < 3:
                    r = min(r, max(width + o.hd + 0.1, abs(car - o.d) - 0.03))
                x = int((left - r + DOFF) / DRES + 1.0)
                y = int((right + r + DOFF) / DRES) + 1
                x, y = max(x, 0), min(y, DBITS)
                if y > x:
                    occ[q + 4] |= ((1 << (y - x)) - 1) << x
        return occ

    @staticmethod
    def _clear(occ, offs):
        """Metres this line runs before it meets something."""
        for q, d in enumerate(offs):
            if occ[q + 4]:
                b = int((d + DOFF) / DRES + 0.5)
                if 0 <= b < DBITS and occ[q + 4] >> b & 1:
                    return q
        return 10 ** 6

    def _allowed(self, d1, s0, length, roads):
        """Ground one may put the car on at this offset."""
        if abs(d1) <= UNKNOWN or roads is None:
            return True
        return all(roads(*self._at(s0 + q, d1)) is True for q in (8, length * 0.5, length))

    def _choose(self, obs, strip, roads, s0, car, d0, m0, at, speed, length):
        """(offsets per metre ahead, clear to the end, note)"""
        widest = self.widest
        keep = self._kept(at, s0, length) if at is not None else None
        if keep is None:
            keep = [0.0] * (int(length) + 1) if abs(car) < 0.35 and abs(m0) < 0.08 else self._shift(
                car, clamp(m0, -0.12, 0.12), 0.0, clamp(speed * 1.6, 12.0, 40.0), length)
        keep = [clamp(d, -widest, widest) if abs(d) > widest and q > 10 else d for q, d in enumerate(keep)]

        pictures = {}

        def picture(comfy):
            if comfy not in pictures:
                walls = self._picture(strip, length, car, (0.6 if comfy else 0.28) if self.bold else 0.8 if comfy else 0.4) if strip else None
                things = self._things(obs, speed, car, length, comfy)
                if walls:
                    for q in range(len(things)):
                        if q < len(walls):
                            things[q] |= walls[q]
                pictures[comfy] = things
            return pictures[comfy]

        end = keep[-1]
        keep_comfy = self._clear(picture(True), keep) > length
        keep_tight = keep_comfy or self._clear(picture(False), keep) > length

        # come back to the line as soon as that is comfortably clear
        if keep_tight and abs(end) > 0.05:
            run = clamp(max(speed * 1.8, 9.0 * math.sqrt(abs(end)) * max(1.0, speed / 10.0)), 14.0, 60.0)
            for start in (0.0, 8.0, 18.0, 32.0):
                if start + run > length:
                    break
                line = self._back(keep, start, run)
                if self._clear(picture(True), line) > length:
                    return line, True, "back"
        if keep_comfy:
            return keep, True, "keep"

        # one shift that gets through
        def shifts(comfy):
            occ = picture(comfy)
            best, pick, far, along = INF, None, -1, None
            targets = [0.0, end, -widest, widest] + [s * 0.35 * k for k in range(1, 21) for s in (-1, 1)]
            for d1 in targets:
                if abs(d1) > widest + 1e-6 or not self._allowed(d1, s0, length, roads):
                    continue
                move = abs(d1 - d0) + abs(m0) * 4.0
                for urgent in (False, True):
                    run = clamp(max(speed, 4.0) * math.sqrt(5.8 * move / (5.5 if urgent else 2.2)), 7.0 if urgent else 12.0, 60.0)
                    cost = 0.25 * abs(d1 - end) + 0.2 * abs(d1) + (0.6 if urgent else 0.0) + 0.9 * max(0.0, abs(d1) - 4.0)
                    if cost >= best:
                        continue
                    q = self._reaches(occ, d0, m0, d1, run, int(length))
                    if q > length:
                        best, pick = cost, (d1, run)
                        break
                    if q - cost * 3 > far and abs(d1) <= 4.5:     # part of the way is no reason to roam
                        far, along = q - cost * 3, (d1, run)
            return (None if pick is None else self._shift(d0, m0, pick[0], pick[1], length),
                    None if along is None else self._shift(d0, m0, along[0], along[1], length))

        pick, _ = shifts(True)
        if pick is not None:
            return pick, True, "shift"
        if keep_tight:
            return keep, True, "keep"
        pick, along = shifts(False)
        if pick is not None:
            return pick, True, "shift"
        if strip:               # the last resort: close by objects, at a crawl (the cap sees to that)
            occ = self._picture(strip, length, car, 0.12 if self.bold else 0.24)
            things = picture(False)
            both = [a | b for a, b in zip(self._things(obs, speed, car, length, False), occ)]
            pictures[False] = both
            pick = shifts(False)[0]
            pictures[False] = things
            if pick is not None:
                return pick, True, "shift"
        along = shifts(False)[1]
        q = self._clear(picture(False), along) if along else 0
        return (keep, along, q, self._clear(picture(False), keep)), False, "none"

    # ---- one call ---------------------------------------------------------------------------

    def plan(self, now, base, near, x, y, yaw, speed, things, walls=(), roads=None, reach=None):
        if len(base) < 8:
            return list(base), 0.0, "no route"
        started = time.perf_counter()
        self._frame(base)
        near = int(clamp(near, 0, self.n - 1))
        self.dodging = reach is not None and reach <= 2.0
        self.widest = WIDEST if reach is None else max(0.0, min(WIDEST, reach))
        s0, car, d0, slope, at = self._start(x, y, yaw, speed, near)
        obs = self._obstacles(things, s0, car, x, y)
        self._index(walls)
        strip = self._strip(s0, min(self.n - s0, clamp(0.32 * speed, 3.5, 8.0) * (NEAR + 2 * FAR)))

        length = float(int(clamp(min(speed * 4.0 + 25.0, self.n - s0 - 2), 8.0, 130.0)))
        line, full, note = self._choose(obs, strip, roads, s0, car, d0, slope, at, speed, length)
        end, tight, nodes, keep = None, False, None, None
        if note == "none":          # no single shift does it: search for a way through, else follow
            keep, along, reaches, stay = line
            enough = max(stay + 6.0, speed * speed / 9.0 + speed * 0.4 + 8.0)
            easy = reaches > max(enough, 0.65 * length)      # one move does for now: no need to search
            nodes, ok = [(0.0, d0, slope)], False
            if not easy:
                nodes, ok, _ = self._search(obs, strip, roads, s0, d0, slope, speed, None, False)
            if not easy and not ok and time.perf_counter() - started < 0.011 and nodes[-1][0] < speed * speed / 12 + 30:
                other = self._search(obs, strip, roads, s0, d0, slope, speed, None, True)
                if other[1] or other[0][-1][0] > nodes[-1][0] + 3:
                    nodes, ok, tight = other[0], other[1], True
            cut_in = next((o for o in obs if o.cutting and -1.0 < o.s < 10.0 and speed > o.vs + 5.0), None)
            caught = any(o.vs < -0.5 and not o.person and 0.0 < o.s < 60.0 and abs(o.d - car) < self.width + o.hd + 0.6
                         for o in obs) and abs(car) > 0.8
            away = 0.0
            if cut_in is not None:  # moving over onto us, too close to brake: get out sideways
                away = clamp(car + math.copysign(2.6, cut_in.cutting), -self.widest, self.widest)
                if any(o.vs < -0.5 and -3.0 < o.s < 50.0 and abs(o.d - away) < self.width + o.hd + 0.3 for o in obs):
                    cut_in = None
            if cut_in is not None:
                nodes, end, full = None, None, False
                line = self._shift(car, slope, away, max(8.0, 0.7 * speed), length)
            elif ok:
                full = True
            elif caught:            # stopping here is standing in front of it: back into our lane
                nodes, end, full = None, None, False
                line = self._shift(car, 0.0, 0.0, max(7.0, speed), length)
            elif easy or reaches > enough:
                nodes, end, full = None, None, False
                line = along            # as far as one move gets us, then decide again
            elif stay > speed * speed / 9.0 + speed * 0.4 + 4.0 or max(abs(q[1]) for q in nodes) > max(5.0, abs(car) + 0.5):
                nodes = None            # nothing gets through: wait in our lane, not across someone's
                line, end, full = keep, None, False
            else:
                last = nodes[-1][0]
                if s0 + last < self.n - 8 and last < length:
                    end = last + 3.0
        if nodes is not None:
            offs = self._line(nodes, s0, near)
        else:
            offs, top = [], len(line) - 1
            for i in range(self.n):
                s = i - s0
                if s <= 0:
                    offs.append(line[0] + (d0 - line[0]) * 0.0)
                elif s >= top:
                    offs.append(line[top])
                else:
                    k = int(s)
                    offs.append(line[k] + (line[k + 1] - line[k]) * (s - k))
        cs, sn = self.cs, self.sn
        if max(map(abs, offs)) < 0.06:
            path = list(base)       # nothing to do: the lane itself, untouched
        else:
            path = [(b[0] - offs[i] * sn[i], b[1] + offs[i] * cs[i]) for i, b in enumerate(base)]
        bend = 0.0                  # how sharply the car is turning now, from the last call
        if self.last is not None:
            moved = math.hypot(x - self.last[0], y - self.last[1])
            if 0.15 < moved < 8.0:
                bend = clamp(wrap(yaw - self.last[2]) / moved, -0.22, 0.22)
        self.last = (x, y, yaw)
        roll = self._rollout(path, s0, x, y, yaw, speed, bend)
        cap, why = self._cap(offs, obs, s0, car, speed, end, roll, path, (x, y, yaw))
        if tight:
            cap = min(cap, 7.0 + (0.0 if end is None else -2.0))
        if not why or cap >= VMAX - 1:
            why = "open road"
        if max(offs[near:near + 40] or [car]) - min(offs[near:near + 40] or [car]) > 1.0 and cap > 3.0:
            why = "weaving" if why in ("open road", "bend", "squeezing past") else why
        elif cap < 0.5 and why in ("open road", "bend"):
            why = "blocked"

        self.prev = path
        self.info = dict(full=full, tight=tight, nodes=nodes)
        return path, max(0.0, cap), why
