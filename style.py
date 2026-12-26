"""ULTIMATE with nobody aboard, driving as the player does (frames/playbook.md). No game or wheel access here.

Not lane by lane: one line through the next cars. A line is "over to some sideways position, hold it" and,
if one side does not clear them all, "then over to another". Any position, also on a lane line, and the
oncoming side while it stays free long enough. A line once chosen is kept until it stops being clear.

Offsets are metres right of the lane line `base`, one per metre ahead. Geometry comes from ultimate.Racer.
"""
import math

from driver import wrap
from ultimate import DBITS, DOFF, DRES, Racer, clamp
from world import safe_speed

STEP = 2                    # metres between the places a line is checked at
GRID = 0.35                 # sideways spacing of the positions tried
# what the car can do: set by vehicle.strength(); these are for a strong car
BRAKE = 9.0                 # m/s^2 counted on when a line closes (the pedals reach 15)
HARD, SOFT = 7.0, 6.0       # the same for slower cars and people beside the way, and for walls
ACC = 4.5
VTOP = 47.0
FAR = 10 ** 6
# room between the bodies, metres: (planned, accepted)
ROOM = dict(same=(0.85, 0.38), coming=(1.5, 0.75), still=(0.7, 0.4), person=(1.5, 1.2))


def ran(t, slow, speed):
    """Seconds at its present speed that get a car as far as `t` seconds while it brakes by `slow` m/s^2."""
    if slow <= 0.0 or speed <= 0.0:
        return t
    t = min(max(t, 0.0), speed / slow)
    return t - slow * t * t / (2 * speed)


class Weaver:
    def __init__(self, spec):
        self.half, self.width = spec["half"], spec["width"]
        self.geo = Racer(spec["half"], spec["width"])
        self.prev_end = 0.0
        self.road, self.road_at = (-1.0, 1.0, -1.7), None
        self.cap = VTOP
        self.stamp = -99.0
        self.why = ""
        self.told = 0.0             # (sim_traffic.py's note of the last position reported)
        self.turned, self.side = -99.0, 0         # when the line last went over to another side, and which
        self.held = []              # [(x, y, when)] crossing cars we are giving way to
        self.known, self.slow = [], {}            # [(x, y, vx, vy, [(when, speed)])], id -> how hard it brakes

    # ---- what may be driven on ------------------------------------------------------------

    def _road(self, city, base, near):
        """(leftmost, rightmost offset of the car's middle, left of this is the oncoming side)"""
        found = city.lanes_beside(base, near, 60) if city else []
        lanes = sorted((q for q in found if q["type"] in ("Driving", "Bike", "Parking")
                        and (q["whole"] or q["metres"] >= 16)), key=lambda q: q["offset"])
        if not lanes:
            return -3.5, 1.5, -1.7              # unknown: right of us may well be the pavement
        lo, hi = -0.6, 0.6
        for q in reversed(lanes):                       # outwards as far as there is no gap
            if q["offset"] < 0 and q["offset"] + q["width"] / 2 > lo - 2.5:
                lo = min(lo, q["offset"] - 0.5)
        for q in lanes:
            if q["offset"] > 0 and q["offset"] - q["width"] / 2 < hi + 2.5:
                hi = max(hi, q["offset"] + 0.5)
        coming = [q["offset"] + q["width"] / 2 for q in lanes if q["direction"] == "oncoming" and q["offset"] < 0]
        return max(-9.0, lo), min(9.0, hi), max(coming, default=-1.7)

    # ---- where things will be -------------------------------------------------------------

    def _watch(self, now, things, x, y):
        """Who is slowing down: a car that crosses our road may well stop in the middle of it."""
        known, self.slow = [], {}
        for t in things:
            v = math.hypot(t.vx, t.vy)
            if t.kind != "car" or v < 0.5 or (t.x - x) ** 2 + (t.y - y) ** 2 > 6400:
                continue
            past, best = [], 2.0
            for a, b, vx, vy, seen in self.known:
                dt = now - seen[-1][0]
                off = math.hypot(a + vx * dt - t.x, b + vy * dt - t.y)
                if dt < 0.5 and off < best:
                    past, best = seen, off
            past = [q for q in past if now - q[0] < 0.6] + [(now, v)]
            known.append((t.x, t.y, t.vx, t.vy, past))
            span = now - past[0][0]
            if span > 0.18:
                a = (past[0][1] - v) / span
                if a > 1.5:
                    self.slow[id(t)] = min(a, 8.0)
        self.known = known

    def _times(self, speed, top, count):
        """When we are at each station."""
        out, v, t = [], max(speed, 4.0), 0.0
        top = max(top, 4.0)
        for k in range(count):
            out.append(t)
            new = min(top, math.sqrt(v * v + 2 * ACC * STEP)) if v < top else max(top, math.sqrt(max(16.0, v * v - 2 * HARD * STEP)))
            t += 2 * STEP / (v + new)
            v = new
        return out

    def _spots(self, o, times, comfy, car, slow=0.0):
        """[(station, left, right)] this thing takes away from the car's middle."""
        half, width = self.half, self.width
        if o.person:
            gap = ROOM["person"][0 if comfy else 1]
        elif o.vs < -0.5:
            gap = ROOM["coming"][0 if comfy else 1]
        elif o.vs > 0.5:
            gap = ROOM["same"][0 if comfy else 1]
            if comfy:                   # very much faster than it: more room, if there is room
                gap += clamp(0.12 * (self.speed - o.vs - 30.0), 0.0, 0.65)
        else:
            gap = ROOM["still"][0 if comfy else 1]
        need = half + o.hs + (1.5 if comfy else 0.5)
        r = width + o.hd + gap
        pace = math.hypot(o.vs, o.vd)
        out = []
        for k, t in enumerate(times):
            q = k * STEP
            late = 0.25 + 0.08 * t                      # we may be later than planned
            if o.vs >= 0:
                a, b = o.s + o.vs * t, o.s + o.vs * (t + late)
                if o.vs > 0.5:
                    a -= min(3.0, 0.1 * o.vs * t)       # it may slow down
            else:
                a, b = o.s + o.vs * (t + late), o.s + o.vs * max(0.0, t - late)
            if slow:                                    # braking: it may not get that far
                c = o.s + o.vs * ran(t, slow, pace)
                a, b = min(a, c), max(b, c)
            if q < a - need or q > b + need:
                continue
            left = right = o.d
            wide = r
            if o.vd:
                if False:      # driving across: gone again once it is over
                    u = o.d + o.vd * ran(max(0.0, min(t - 0.8, 5.0)), slow, pace)
                    v = o.d + o.vd * min(t + 0.8, 6.0)
                else:
                    u = o.d + o.vd * max(0.0, min(t - 0.4, 2.6))
                    v = o.d + o.vd * min(t + 0.5, 3.0)
                left, right = min(u, v, o.d if o.person else v), max(u, v, o.d if o.person else v)
            if o.person:
                wide += min(0.6, 0.3 * t) if comfy else min(0.3, 0.15 * t)
            elif o.s < need + 2.0 and q < 8 and abs(o.vd) < 0.6:
                wide = min(wide, max(width + o.hd + 0.12, abs(car - o.d) - 0.05))     # beside us: hold our distance
            out.append((k, left - wide, right + wide))
        return out

    @staticmethod
    def _mask(left, right):
        a = max(0, int((left + DOFF) / DRES + 1.0))
        b = min(DBITS, int((right + DOFF) / DRES) + 1)
        return ((1 << (b - a)) - 1) << a if b > a else 0

    # ---- lines ----------------------------------------------------------------------------

    @staticmethod
    def _move(d0, m0, d1, run, count):
        """Offsets at `count` stations: from (d0, slope m0) over to d1 within `run` metres, then held."""
        out = []
        a, c = run * m0, d1 - d0
        u2, u3 = 3 * c - 2 * a, a - 2 * c
        for k in range(count):
            u = k * STEP / run
            out.append(d1 if u >= 1.0 else d0 + u * (a + u * (u2 + u * u3)))
        return out

    @staticmethod
    def _clear(occ, line, start=0):
        """Station at which this line first meets something."""
        for k in range(start, len(line)):
            m = occ[k]
            if m:
                b = int((line[k] + DOFF) / DRES + 0.5)
                if 0 <= b < DBITS and m >> b & 1:
                    return k
        return FAR

    @staticmethod
    def _run(speed, move, hard):
        # never a sharper turn than the car has at walking pace (radius 7 m)
        return clamp(max(speed, 5.0) * math.sqrt(6.0 * move / hard), max(9.0 if hard > 6 else 14.0, math.sqrt(42.0 * move)), 90.0)

    def _swell(self, strip, s0):
        """In a bend the nose swings out: walls on the outside count as closer than they are."""
        h, last, out = self.geo.h, self.geo.n - 1, []
        for s, d, r in strip:
            i = int(clamp(s0 + s, 3, last - 3))
            bend = wrap(h[i + 3] - h[i - 3]) / 6.0
            out.append((s, d, r + min(0.7, 5.0 * abs(bend))) if d * bend < 0 and abs(bend) > 0.01 else (s, d, r))
        return out

    # ---- one decision ---------------------------------------------------------------------

    def plan(self, now, base, near, x, y, yaw, speed, things, walls, city=None, top=47.0):
        """(line to drive, speed in m/s, reason, thing in the way or None, metres to it)"""
        g = self.geo
        self.speed = speed
        if len(base) < 12:
            return list(base), 0.0, "no route", None, None
        if now - self.stamp > 0.6:                      # taking over: nothing is decided yet
            g.prev, self.road_at = None, None
        self.stamp = now
        g._frame(base)
        near = int(clamp(near, 0, g.n - 1))
        s0, car, d0, slope, at = g._start(x, y, yaw, speed, near)
        if self.road_at is None or now - self.road_at > 0.4:
            self.road, self.road_at = self._road(city, base, near), now
        if at is not None and abs(car - d0) > 0.3:      # the car did not follow the last line: plan from where it
            real = math.tan(clamp(wrap(yaw - g.h[near]), -1.0, 1.0))        # is and how it points, not from there
            _, d_, _ = g._project(*g.prev[at])
            if abs(car - d_) > 1.0:
                d0, slope, at = car, clamp(real, -0.35, 0.35), None
        lo, hi, onc = self.road
        for t in things:                                # where others are driving, one may drive
            if t.kind == "car" and t.vx * t.vx + t.vy * t.vy > 9 and (t.x - x) ** 2 + (t.y - y) ** 2 < 3600:
                s_, d, i = g._project(t.x, t.y)
                if (0 < s_ - s0 < 70 and abs(d) < 7.5
                        and abs(t.vx * g.cs[i] + t.vy * g.sn[i]) > 0.9 * math.hypot(t.vx, t.vy)):
                    lo, hi = min(lo, d), max(hi, d)
        lo, hi = min(lo, car, d0), max(hi, car, d0)
        length = clamp(speed * 3.8 + 30.0, 45.0, 170.0)
        length = int(max(12.0, min(length, g.n - s0 - 3)))
        count = length // STEP + 1

        keep = g._kept(at, s0, float(length)) if at is not None else None
        if keep is None:
            keep = self._move(car, clamp(slope, -0.1, 0.1), car, 10.0, count)
            self.prev_end = car
        else:
            keep = [keep[min(k * STEP, len(keep) - 1)] for k in range(count)]
        end = keep[-1]

        pairs = [(o, t) for t in things if (t.x - x) ** 2 + (t.y - y) ** 2 < 4e4
                 for o in g._obstacles([t], s0, car, x, y) if abs(o.d) < 16.0 and o.s < length + 90.0]
        obs = [o for o, _ in pairs]
        real = {id(o): t for o, t in pairs}
        self._watch(now, things, x, y)
        times = self._times(speed, min(top, max(self.cap, speed - 6.0)), count)
        g._index(walls)
        strip = g._strip(s0, length)
        roomy = self._swell(strip, s0)
        road = (1 << DBITS) - 1 & ~self._mask(lo - DRES, hi + DRES)
        pictures, spots = [], []
        for comfy in (True, False):
            occ = [road] * count
            if strip:
                wall = (g._picture(roomy, float(length), car, 0.6, 1.0) if comfy
                        else g._picture(strip, float(length), car, 0.12))
                for k in range(count):
                    a = k * STEP + 4
                    occ[k] |= wall[a] | (wall[a + 1] if a + 1 < len(wall) else 0)
                for k in range(min(3, count)):         # where we are, we are: the way out starts here
                    occ[k] &= ~self._mask(car - 0.4, car + 0.4)
            each = []
            for o in obs:
                s = self._spots(o, times, comfy, car, self.slow.get(id(real[id(o)]), 0.0))
                each.append(s)
                for k, left, right in s:
                    occ[k] |= self._mask(left, right)
            pictures.append(occ)
            spots.append(each)
        comf, tight = pictures

        coming = [0] * count                        # where cars coming at us will be
        for o, sp in zip(obs, spots[1]):
            if o.vs < -0.5 and not o.person:
                for k, left, right in sp:
                    coming[k] |= self._mask(left, right)
        path_of_coming = 0
        for m in coming:
            path_of_coming |= m

        parked = [sp for o, sp in zip(obs, spots[1]) if o.vs < 1.0 and abs(o.vd) < 1.0]      # standing, or head-on

        def judge(line, extra, d1):
            """(value, clear stations comfortably, clear stations at all)"""
            b = self._clear(tight, line)
            a = self._clear(comf, line) if b >= count else 0
            e = line[-1]
            cost = extra + (0.0 if a >= count else 1.5) + 0.3 * abs(d1 - self.prev_end) + 0.08 * abs(e)
            if (b < count and path_of_coming >> max(0, int((line[b] + DOFF) / DRES + 0.5)) & 1
                    and any(k == b and left < line[b] < right for sp in parked for k, left, right in sp)):
                cost += 14.0                # it would stand in front of a car coming at us: wait behind, not there
            if e < onc + 0.6:
                cost += 0.8 + 0.2 * (onc + 0.6 - e)
            return 40.0 * min(b, count) / count - cost, a, b

        positions = [lo + GRID * i for i in range(int((hi - lo) / GRID) + 1)]
        positions += [d for d in (0.0, end, car) if lo <= d <= hi]
        kept = judge(keep, 0.0, end)
        best, line, got = None, None, None
        firsts = []
        for d1 in positions:
            move = abs(d1 - d0) + abs(slope) * 5.0
            for hard, extra in ((4.0, 0.0), (8.0, 1.2)):
                run = self._run(speed, move, hard)
                cand = self._move(d0, slope, d1, run, count)
                q = judge(cand, extra, d1)
                if best is None or q[0] > best:
                    best, line, got = q[0], cand, q
                if q[2] < count:
                    firsts.append((min(q[2], count) * STEP - 2.0 * abs(d1 - d0), d1, run, cand, q[2], extra))
                if q[2] >= count:
                    break
        # one side does not do: cross over between two cars
        if got[2] < count or got[1] < count:
            ahead = sorted(o.s / max(0.15, 1.0 - o.vs / max(speed, 8.0)) for o in obs
                           if 0 < o.s and o.vs > -0.5 and o.vs < speed - 1.0 and abs(o.d - d0) < 7.0)
            firsts.sort(key=lambda q: -q[0])
            used = []
            for _, d1, run, cand, block, extra in firsts:
                if any(abs(d1 - u) < 0.8 for u in used):
                    continue
                used.append(d1)
                at_ = {int(min(run * 0.8, block * STEP - 8) // STEP), block // 2}
                at_ |= {int((s + self.half + 1.0) // STEP) for s in ahead[:2]}
                for k in sorted(at_):
                    if not 3 <= k < min(block, count - 4):
                        continue
                    m = (cand[k + 1] - cand[k]) / STEP
                    for d2 in positions[::2]:
                        if abs(d2 - cand[k]) < 0.6:
                            continue
                        run2 = self._run(speed, abs(d2 - cand[k]) + abs(m) * 5.0, 5.0)
                        two = cand[:k] + self._move(cand[k], m, d2, run2, count - k)
                        q = judge(two, extra + 0.7 + 0.1 * abs(d2 - d1), d1)
                        if q[0] > best:
                            best, line, got = q[0], two, q
                if len(used) >= 6:
                    break

        # keep what was decided unless it is really better to change
        value, a, b = kept
        if a >= count:
            line, got, note = keep, kept, "keep"
            if abs(end) > 0.6 and not any(o.s > -8.0 and o.s + o.vs * 3.0 < length + 40 for o in obs):
                back = self._move(d0, slope, 0.0, self._run(speed, abs(d0), 1.8), count)
                if self._clear(comf, back) >= count:
                    line, note = back, "back to the lane"
        elif not (got[1] >= count and best > value + 1.0) if b >= count else best < value + 1.5:
            line, got, note = keep, kept, "keep"
        elif b < count and got[2] < count and value > -5.0 and b * STEP > 2.5 * speed + 15.0:
            line, got, note = keep, kept, "keep"            # still far off, and nothing better is clear yet
        elif False and (line[-1] - end) * self.side < -0.8 and b * STEP > speed + 8.0:
            line, got, note = keep, kept, "keep"            # only just went the other way: no sawing
        else:
            note = "weaving"
            if abs(line[-1] - end) > 0.8:
                self.turned, self.side = now, 1 if line[-1] > end else -1
        # someone moving over onto us, too close to brake: out of the way sideways, at once
        cut = next((o for o in obs if o.vs > 0.5 and o.cutting * (car - o.d) > 0 and abs(o.cutting) > 1.0
                    and -1.0 < o.s < 14.0 and speed > o.vs + 5.0 and abs(o.d - car) < self.width + o.hd + 0.6), None)
        if cut is not None:
            away = car - math.copysign(2.2, cut.d - car)
            line, note = self._move(d0, slope, clamp(away, lo - 1.0, hi + 1.0), self._run(speed, abs(away - d0), 7.0), count), "out of its way"
            got = judge(line, 0.0, line[-1])
        self.prev_end = line[-1]

        # someone driving or pulling out across who braking alone cannot avoid: brake, and pass behind it
        for o in obs:
            if cut is not None or o.person or abs(o.vd) < max(3.0, 1.5 * abs(o.vs)):
                continue
            room = o.s - self.half - o.hs
            when = max(0.0, room) / max(speed, 1.0)
            if not (-1.0 < room and speed * speed > 2 * BRAKE * max(0.0, room - 0.15 * speed) and when < 2.0
                    and abs(o.d + o.vd * when - car) < self.width + o.hd + 0.3):
                continue
            behind = clamp(car - math.copysign(2.2, o.vd), lo - 1.0, hi + 1.0)
            dodge = self._move(d0, slope, behind, self._run(speed, abs(behind - d0), 12.0), count)
            others = [0] * count                    # never into something else to get round it
            for p, sp in zip(obs, spots[1]):
                if p is not o:
                    for k, left, right in sp:
                        others[k] |= self._mask(left, right)
            if strip:
                pic = g._picture(strip, float(length), car, 0.12)
                for k in range(3, count):
                    others[k] |= pic[k * STEP + 4]
            if self._clear(others, dodge) * STEP > min(length, speed * 1.5 + 8.0):
                line, note, got = dodge, "passing behind it", judge(dodge, 0.0, behind)
                break

        # the speed this line allows
        cap, why, thing, gap = VTOP, "", None, None
        if got[2] < count:
            # (passing behind someone may take us to the edge of the road; only walls count then)
            wall = FAR if note == "passing behind it" else self._clear([road] * count, line)
            if strip:
                pic = g._picture(strip, float(length), car, 0.12)
                pic = [pic[k * STEP + 4] for k in range(count)]
                for k in range(min(3, count)):
                    pic[k] &= ~self._mask(car - 0.4, car + 0.4)
                wall = min(wall, self._clear(pic, line))
            if wall < count:
                cap, why = math.sqrt(2 * SOFT * max(0.0, wall * STEP - 3.0)), "blocked"
                if wall * STEP < 8:                     # already that close: walk by, the last net is watching
                    cap = max(cap, 3.0)
        for o, sp in zip(obs, spots[1]):
            k = next((k for k, left, right in sp if left < line[k] < right), None)
            beside = o.s < self.half + o.hs and abs(o.d - car) > self.width + o.hd + 0.05      # braking would not help
            far = o.vs < -0.5 and o.s > (speed - o.vs) * 2.8             # time enough to get round: no lifting yet
            if k is not None and o.s > -1.0 and not beside and not far:
                if o.vs >= -0.5:
                    lead = max(0.0, o.vs)
                    # the pedals take a moment, and someone slow in front may stop at any time
                    room = (o.s - self.half - o.hs - (3.0 if o.person else 2.5) - 0.2 * max(0.0, speed - lead)
                            - 0.25 * min(lead, 12.0))
                    if lead < 1.0 and not o.person:          # standing: stop a car's gap short, to get out again
                        # further back if someone is coming: room to swing out once they are by
                        room -= 8.0 if path_of_coming else 2.0
                    value = math.sqrt(lead * lead + 2 * BRAKE * room) if room > 0 else lead * 0.7
                    if speed < 1.0 and lead < 0.5 and room < 1.5:
                        value = 0.0                         # waiting: no creeping up
                else:
                    u = -o.vs
                    room = max(0.0, o.s - self.half - o.hs - 4.0 - u * 0.3)
                    value = max(0.0, -u + math.sqrt(u * u + 2 * BRAKE * room))
                if value < cap:
                    cap, why = value, "%s ahead, %.0f m" % ("person" if o.person else "car", max(0.0, o.s - self.half))
                    thing, gap = real[id(o)], max(0.0, o.s - self.half - o.hs)
            if o.person and o.s > -1.0:                 # past people: well clear, or slowly
                k = int(clamp(o.s / STEP, 0, count - 1))
                clear = abs(line[k] - o.d) - self.width - o.hd
                if clear < 2.0:
                    slow = 8.0 + 12.0 * max(0.0, clear - 1.2)
                    value = math.sqrt(slow * slow + 2 * HARD * max(0.0, o.s - 6.0))
                    if value < cap:
                        cap, why, thing, gap = value, "person beside the way", real[id(o)], max(0.0, o.s - self.half)
        self.cap = cap

        # the line, one point per metre of base
        cs, sn, out = g.cs, g.sn, []
        last = len(line) - 1
        for i, (bx, by) in enumerate(base):
            s = (i - s0) / STEP
            if s <= 0:
                d = line[0] + slope * max(i - s0, -4.0)
            elif s >= last:
                d = line[last]
            else:
                k = int(s)
                d = line[k] + (line[k + 1] - line[k]) * (s - k)
            out.append((bx - d * sn[i], by + d * cs[i]))
        g.prev = out
        self.why = note
        return out, cap, why or note, thing, gap

    @staticmethod
    def _crossing(base, near, things):
        """Cars that drive across our road: at a junction, when we run a red light. They are longer across
        our way than along it, so they are drawn out to where they will be in the next moment."""
        out = []
        for t in things:
            v = math.hypot(t.vx, t.vy)
            if t.kind != "car" or v < 1.0:
                continue
            i = min(range(near, min(len(base) - 2, near + 200), 4), key=lambda k: (base[k][0] - t.x) ** 2 + (base[k][1] - t.y) ** 2,
                    default=None)
            if i is None:
                continue
            h = math.atan2(base[i + 1][1] - base[i][1], base[i + 1][0] - base[i][0])
            along, across = t.vx * math.cos(h) + t.vy * math.sin(h), -t.vx * math.sin(h) + t.vy * math.cos(h)
            if abs(across) > 1.5 and abs(across) > 0.7 * abs(along):
                out.append(t)
        return out

    def guard(self, path, near, speed, things, base, mode, cap, why, thing, gap, now=0.0):
        """The last check, for people and for cars that cross our road: brake in time, always."""
        people = [t for t in things if t.kind == "person"]
        if people:
            v, who, far = safe_speed(path, near, speed, people, mode.brake * 0.9, mode.gap, mode.headway, True)
            if v < cap:
                cap, why, thing, gap = v, "person ahead, %.0f m" % far, who, far
        held = []
        for t in self._crossing(base, near, things):
            was = any(math.hypot(t.x - a, t.y - b) < 2.0 + math.hypot(t.vx, t.vy) * (now - w) for a, b, w in self.held)
            meet = self._meets(path, near, speed, t, 1.2 if was else 0.8)
            if meet is None:
                continue                    # gone, or not there yet, when we pass
            v, who, far = safe_speed(path, near, speed, [t], mode.brake * 0.9, mode.gap + 2.0, mode.headway, True)
            if who is None and was:         # we have slowed, so it now looks clear: it is not yet
                j = int(clamp(near + meet + self.half, 0, len(path) - 2))
                dx, dy = path[j + 1][0] - path[j][0], path[j + 1][1] - path[j][1]
                lead = max(0.0, (t.vx * dx + t.vy * dy) / (math.hypot(dx, dy) or 1.0))
                v, who, far = math.sqrt(lead * lead + 2 * HARD * max(0.0, meet - 3.0)), t, meet
            if who is not None:
                held.append((t.x, t.y, now))
                if v < cap:
                    cap, why, thing, gap = v, "car crossing ahead, %.0f m" % far, who, far
        self.held = held + [q for q in self.held if now - q[2] < 0.25]
        return cap, why, thing, gap

    def _meets(self, path, near, speed, t, margin):
        """Metres from our bumper to where this crossing car and we would be at the same time, or None."""
        reach = self.width + t.wide + 0.25
        body = t.body()
        slow, pace = self.slow.get(id(t), 0.0), math.hypot(t.vx, t.vy)
        for j in range(near, min(len(path), near + 90), 2):
            x, y = path[j]
            s = j - near - self.half
            run = max(0.0, s)
            # soonest we can be there (on the gas), and latest (going on as now)
            soon = (math.sqrt(speed * speed + 2 * ACC * run) - speed) / ACC
            late = (run + 2 * self.half) / max(speed, 4.0)
            q, end = max(0.0, soon - margin), late + margin
            px, py, vv = t.x - x, t.y - y, t.vx * t.vx + t.vy * t.vy       # quick look first: ever close enough?
            near_q = clamp(-(px * t.vx + py * t.vy) / vv, q, end) if vv else q
            if not slow and (px + t.vx * near_q) ** 2 + (py + t.vy * near_q) ** 2 > (reach + t.half) ** 2:
                continue
            while q <= end:
                go = ran(q, slow, pace)
                cx, cy = t.x + t.vx * go - x, t.y + t.vy * go - y
                if any((cx + bx) ** 2 + (cy + by) ** 2 < reach * reach for bx, by in body):
                    if s < 1.0 and speed > 3.0 and q > 0.3:
                        return None         # we are there already: stopping would leave us in its way
                    return max(0.0, s)
                q += 0.25
        return None

    def decide(self, now, senses, brain, near, x, y, yaw, speed, walls, mode):
        """What autopilot.py calls for ULTIMATE with nobody aboard. Sets brain.path, senses.thing and
        senses.gap; returns (speed in m/s, reason)."""
        senses.own_traffic = True           # cars and people are dealt with here
        try:
            road_cap, road_why = senses.update(now, x, y, speed, brain.base, near, mode, brain.base, yaw, None, True)
        finally:
            senses.own_traffic = False
        things = senses.world.things
        path, cap, why, thing, gap = self.plan(now, brain.base, near, x, y, yaw, speed, things, walls,
                                               senses.city, min(VTOP, road_cap))
        brain.path = path
        cap, why, thing, gap = self.guard(path, near, speed, things, brain.base, mode, cap, why, thing, gap, now)
        senses.thing, senses.gap = thing, gap
        if road_cap < cap:
            cap, why = road_cap, road_why
        keeper = brain.keeper
        if keeper:                          # whoever takes over goes on from where we are
            q = brain.nearest(x, y)
            a, b = brain.base[max(0, q - 2)], brain.base[min(len(brain.base) - 1, q + 2)]
            h = math.atan2(b[1] - a[1], b[0] - a[0])
            keeper.a = keeper.b = (y - brain.base[q][1]) * math.cos(h) - (x - brain.base[q][0]) * math.sin(h)
            keeper.p = keeper.length = 1.0
            keeper.cap, keeper.note = 99.0, ""
        return cap, why
