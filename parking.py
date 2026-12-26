"""Parking the way Taxi Life judges it, and driving there. Reads the game, never writes to it.

The rule (from UParkingCollider::GetPlayerVehicleBox and BuildingAABBForCarCollision, v1.18):
in the frame of the box, the marker's footprint is 6.05 m (along) x 2.54 m (across). The game takes that
same footprint, puts it on the car's origin, turns it by the car's angle to the box (180 degrees is the
same as 0), takes the upright rectangle round it and shrinks that to 0.75. At least 85 % of that rectangle
must lie inside the box, at 0.15 km/h or less. The car's own size does not come into it.

  correct(car, box, spec) -> (ok, along, across, angle error, percent)
  plan(car, box, walls, things, spec) -> (legs, "") or (None, why not)
  Park(box, spec, now).step(...)        like unstick.Escape
  python parking.py                     what the game says about the markers right now
"""
import heapq
import math
import struct
import time

import maneuver
from maneuver import wrap

ALONG, ACROSS = 3.024, 1.272          # half of the marker's mesh, metres
SHRINK, NEED = 0.75, 85.0             # UParkingCollider.BoundingBoxScaling, CarpoolSettings.PercentSatisfyValue
WALL, CAR, PERSON = 0.18, 0.18, 0.7   # closest while parking; closer is only allowed if we already are
GAIN = 0.7                             # how firmly it steers back to the planned path; more makes it saw
BUDGET = 0.36                         # s of planning
TIGHT_ALONG, TIGHT_ACROSS, TIGHT_ERR = 0.35, 0.22, math.radians(4)     # worse than this: move again


def correct(car, box, spec=None):
    """car = (x, y, yaw) as telemetry gives it, box = (x, y, heading of its long axis), either way round."""
    x, y, yaw = car[:3]
    bx, by, psi = box[:3]
    e = wrap(yaw - psi)
    if abs(e) > math.pi / 2:
        psi, e = wrap(psi + math.pi), wrap(e - math.copysign(math.pi, e))
    c, s = math.cos(psi), math.sin(psi)
    u, v = (x - bx) * c + (y - by) * s, -(x - bx) * s + (y - by) * c
    a = SHRINK * (ALONG * abs(math.cos(e)) + ACROSS * abs(math.sin(e)))
    b = SHRINK * (ALONG * abs(math.sin(e)) + ACROSS * abs(math.cos(e)))
    over = max(0.0, min(ALONG, u + a) - max(-ALONG, u - a)) * max(0.0, min(ACROSS, v + b) - max(-ACROSS, v - b))
    percent = 100 * over / (4 * a * b)
    return percent >= NEED, u, v, e, percent


def box_of(markers, spot):
    """(x, y, heading, marker actor) for the place fares.Fares.spot() gave; markers = fares.ours."""
    near = [m for m in markers if "cx" in m and math.dist((m["cx"], m["cy"]), spot[:2]) < 6]
    if not near:
        return spot[0], spot[1], math.atan2(spot[3], spot[2]), 0
    m = min(near, key=lambda q: math.dist((q["cx"], q["cy"]), spot[:2]))
    psi = wrap(m["yaw"] + math.pi / 2)                     # the box is longest across its own heading
    if math.cos(psi) * spot[2] + math.sin(psi) * spot[3] < 0:
        psi = wrap(psi + math.pi)
    return m["cx"], m["cy"], psi, m["id"]


def into(g, markers, spot, spec, now):
    """The Park for the place fares.Fares.spot() gave, watching what the game says about that marker."""
    box = box_of(markers, spot)
    return Park(box, spec, now, (lambda: live(g, box[3])) if box[3] else None)


def live(g, actor):
    """What the game itself thinks: "accepted", "not correct" (overlapping, warning armed) or ""."""
    try:
        mesh = g.get(actor + 0x250, "Q")
        if not mesh or not g.get(mesh + 0x5D8, "Q"):
            return ""
        if g.get(mesh + 0x520, "Q"):            # InvalidParkingNotificationTimerHandle is running
            return "not correct"
        return "accepted" if g.get(mesh + 0x528, "B") else ""      # bWasBlendColorPlayed: the box turned green
    except (OSError, struct.error, RuntimeError):
        return ""
    except Exception as e:
        if type(e).__name__ == "GameLost":
            return ""
        raise


class Space(maneuver.Space):
    """maneuver's obstacle map with the smaller margins that parking needs."""
    wall, car = WALL, CAR

    def limit(self, need, d0):
        if need != maneuver.PERSON:
            need = self.wall if need == maneuver.WALL else self.car
        else:
            need = PERSON
        if d0 >= need + self.extra:
            return need + self.extra
        if d0 >= need:
            return need
        return d0 - 0.004


class Near(Space):
    """While driving the planned path: it may be a few centimetres off it."""
    wall, car = 0.11, 0.11


def _space(x, y, yaw, walls, things, spec, extra, moving=False, reach=60.0, kind=Space):
    if not moving:
        things = [t for t in things if t.vx * t.vx + t.vy * t.vy < 0.25]
    return kind(x, y, yaw, walls, things, spec, extra, reach)


def _ok(space, rear, rx, ry, yaw, t=0.0):
    c, s = math.cos(yaw), math.sin(yaw)
    return space.free(rx + rear * c, ry + rear * s, c, s, t)


# --- planning: poses of the rear axle, (x, y, yaw, curvature) --------------------------------------------

STEP = 0.25
LD, KH = 2.0, 1.25          # how a line is joined: look-ahead in metres, gain per metre
TURN = 0.15                 # how fast the curvature can change, per metre rolled


def _join(space, spec, state, k0, way, goal, station, most=60.0, ld=LD):
    """Drive `way` along the line through goal = (rx, ry, heading) until `station` metres past it.
    Returns (samples, curvature at the end, state, |offset|, |angle|) or None if something is in the way."""
    x, y, yaw = state
    gx, gy, gh = goal
    c, s = math.cos(gh), math.sin(gh)
    L, rear = spec["wheelbase"], spec["rear"]
    kmax = math.tan(math.radians(spec["tyre"] * 0.93)) / L
    left = (station - ((x - gx) * c + (y - gy) * s)) * way
    if left < 0.05 or left > most:
        return None
    k, gone, out, n = k0, 0.0, [], 0
    while True:
        along = (x - gx) * c + (y - gy) * s
        e = -(x - gx) * s + (y - gy) * c
        th = wrap(yaw - gh)
        if (station - along) * way <= 0.02:
            return out, k, (x, y, yaw), abs(e), abs(th)
        want = -way * max(-0.75, min(0.75, math.atan(e / ld)))
        w = max(-kmax, min(kmax, way * KH * (want - th)))
        k += max(-TURN * STEP, min(TURN * STEP, w - k))
        d = way * min(STEP, max(0.03, (station - along) * way))
        mid = yaw + d * k / 2
        x, y, yaw = x + d * math.cos(mid), y + d * math.sin(mid), yaw + d * k
        gone += abs(d)
        n += 1
        if gone > most or abs(th) > 2.7 or abs(e) > 14:
            return None
        if n % 2 == 0 and not _ok(space, rear, x, y, yaw):
            return None
        out.append((x, y, yaw, k))


def _arc(space, spec, state, way, tyre, length, k0=None):
    x, y, yaw = state
    want = math.tan(math.radians(tyre)) / spec["wheelbase"]
    k = want if k0 is None else k0
    out, n = [], max(1, int(round(length / STEP)))
    for i in range(n):
        k += max(-TURN * STEP, min(TURN * STEP, want - k))         # the wheel takes a while
        mid = yaw + way * STEP * k / 2
        x, y, yaw = x + way * STEP * math.cos(mid), y + way * STEP * math.sin(mid), yaw + way * STEP * k
        if space is not None and (i % 2 == 1 or i == n - 1) and not _ok(space, spec["rear"], x, y, yaw):
            return None
        out.append((x, y, yaw, k))
    return out, k, (x, y, yaw)


def _swings(space, spec, state, k0, way, tyre, first, h0=None):
    """Turn one way for `first` metres, the other way until nearly straight again, straighten. Heading back
    to where it started. None if something is in the way."""
    a = _arc(space, spec, state, way, tyre, first, k0)
    if not a:
        return None
    out, k, st = a
    h0 = state[2] if h0 is None else h0
    for target, done in ((-tyre, lambda st, k: abs(wrap(st[2] - h0)) <= k * k / (2 * TURN) + 0.01 and k * math.copysign(1, tyre) <= 0),
                         (0.0, lambda st, k: abs(k) < 1e-3)):
        for _ in range(60):
            if done(st, k):
                break
            a = _arc(space, spec, st, way, target, STEP, k)
            if not a:
                return None
            out, k, st = out + a[0], a[1], a[2]
    return out, k, st


def _sshot(space, spec, state, k0, way, goal):
    """The classic two swings into line, then straight: from nearly parallel and beside the goal line."""
    x, y, yaw = state
    gx, gy, gh = goal
    c, s = math.cos(gh), math.sin(gh)
    e = -(x - gx) * s + (y - gy) * c
    left = -((x - gx) * c + (y - gy) * s) * way
    if abs(wrap(yaw - gh)) > 0.12 or not 0.25 < abs(e) < 5.0 or left < 2.0:
        return None
    for share in (0.93, 0.7):
        side = -math.copysign(share * spec["tyre"], e)             # first swing: towards the line
        lo, hi = 0.25, 9.0
        for _ in range(6):                  # how long a first swing moves us just that far sideways
            mid = (lo + hi) / 2
            st = _swings(None, spec, state, k0, way, side, mid)[2]
            moved = e - (-(st[0] - gx) * s + (st[1] - gy) * c)
            lo, hi = (mid, hi) if moved * math.copysign(1, e) < abs(e) else (lo, mid)
        first = (lo + hi) / 2
        dry = _swings(None, spec, state, k0, way, side, first)
        need = -((dry[2][0] - gx) * c + (dry[2][1] - gy) * s) * way
        need = left - need
        before = left - need - 0.7
        if before < -2.2 or before > 25:           # a little too deep is put right by a move back
            continue
        before = max(0.0, before)
        out, k, st = [], k0, state
        if before > 0.12:
            a = _arc(space, spec, st, way, 0.0, before, k)
            if not a:
                continue
            out, k, st = a
        a = _swings(space, spec, st, k, way, side, first)
        if not a:
            continue
        out, k, st = out + a[0], a[1], a[2]
        a = _arc(space, spec, st, way, 0.0, 0.7 if before > 0 else 0.25, k)
        if not a:
            continue
        out, k, st = out + a[0], a[1], a[2]
        x2, y2, h2 = st
        return out, k, st, abs(-(x2 - gx) * s + (y2 - gy) * c), abs(wrap(h2 - gh))
    return None


def _most(space, spec, st, k, way, tyre, most=4.0):
    """As far as the car can go like this (samples, curvature, state)."""
    out = []
    while len(out) * STEP < most:
        a = _arc(space, spec, st, way, tyre, STEP, k)
        if not a:
            break
        out, k, st = out + a[0], a[1], a[2]
    return out, k, st


def _parallel(space, spec, state, k0, goal, deadline):
    """Parallel parking, worked out backwards: drive out of the place (on paper) to a lane beside it, with
    two swings, shuffling first if the car in front is too near; then take it all in reverse."""
    gx, gy, gh = goal
    c, s = math.cos(gh), math.sin(gh)
    e0 = -(state[0] - gx) * s + (state[1] - gy) * c
    if abs(e0) < 1.0:
        return
    side = math.copysign(1.0, e0)
    off = lambda q: (-(q[0] - gx) * s + (q[1] - gy) * c) * side
    for shift in (0.0, -0.6, 0.6, -1.0, 1.0):
        for share in (0.93, 0.75):
            start = (gx + shift * c, gy + shift * s, gh)
            tyre = side * share * spec["tyre"]
            st, k, moves = start, 0.0, []       # moves: (way driven on paper, samples starting where it starts)
            for shuffle in range(4):
                for lead in ((0.0, 0.6, 1.3) if not shuffle else (0.0, 0.5)):
                    if time.perf_counter() > deadline:
                        return
                    s1, k1, head = st, k, []
                    if lead:
                        a = _arc(space, spec, st, 1, tyre if shuffle else 0.0, lead, k)
                        if not a:
                            continue
                        head, k1, s1 = a
                    for lat in (max(2.5, min(3.5, abs(e0))), 3.0, 2.7):
                        lo, hi = 0.12, 9.0
                        for _ in range(6):
                            mid = (lo + hi) / 2
                            q = _swings(None, spec, s1, k1, 1, tyre, mid, gh)[2]
                            lo, hi = (mid, hi) if off(q) < lat else (lo, mid)
                        a = _swings(space, spec, s1, k1, 1, tyre, hi, gh)
                        if not a or off(a[2]) < 2.2 or abs(wrap(a[2][2] - gh)) > 0.08:
                            continue
                        lx, ly, _ = a[2]
                        way_in = _join(space, spec, state, k0, 1, (lx, ly, gh), 0.0, 70.0)
                        if not way_in or way_in[3] > 0.25 or way_in[4] > 0.08:
                            continue
                        legs = [(1, way_in[0])]
                        paper = moves + [(1, [(*st, k)] + head + a[0])]
                        legs += [(-w, p[::-1]) for w, p in paper[::-1]]
                        if abs(shift) > 0.35:           # then to the middle
                            fix = _join(space, spec, start, 0.0, 1 if shift < 0 else -1, goal, 0.0)
                            if not fix:
                                continue
                            legs.append((1 if shift < 0 else -1, fix[0]))
                        merged = [list(legs[0])]
                        for w, p in legs[1:]:
                            if merged[-1][0] == w:
                                merged[-1][1] = merged[-1][1] + p
                            else:
                                merged.append([w, p])
                        cost = sum(len(p) * STEP * (0.65 if w > 0 else 0.85) for w, p in merged) + 2.5 * (len(merged) - 1)
                        yield cost, merged
                        return
                if shuffle == 3:
                    break
                # not out yet: forward as far as it goes turning out, then back turning the other way
                for way, turn in ((1, tyre), (-1, -tyre)):
                    p, k2, s2 = _most(space, spec, st, k, way, turn, 4.0 if way < 0 else 2.0)
                    if len(p) > 1:
                        moves.append((way, [(*st, k)] + p))
                        st, k = s2, k2
                if not moves or abs(wrap(st[2] - gh)) > 0.8 or off(st) > 2.0:
                    break


def _done(legs, e, th):
    if e > 0.14 or th > math.radians(3.0):
        return None
    cost = sum(len(p) * STEP * (0.65 if w > 0 else 0.85) for w, p in legs) + 2.5 * (len(legs) - 1)
    return cost + 6 * e + 8 * th, legs


def _finish(space, spec, state, k, goal, wide=False):
    """The quick ways in from here: straight in; first to a point before or past the box and then in; and
    (wide) along the lane beside it and then two swings in. Yields (cost, [(way, samples), ...])."""
    for way in (1, -1):
        a = _join(space, spec, state, k, way, goal, 0.0) or _join(space, spec, state, k, way, goal, 0.0, ld=3.6)
        if a:
            r = _done([(way, a[0])], a[3], a[4])
            if r:
                yield r
        a = _sshot(space, spec, state, k, way, goal)
        if a:
            r = _done([(way, a[0])], a[3], a[4])
            if r:
                yield r
    for way, d in ((-1, 3.0), (-1, 5.0), (-1, 7.0), (-1, 9.5), (1, 3.0), (1, 5.0), (1, 7.0)):
        a = _join(space, spec, state, k, way, goal, way * d, 30.0)
        if not a or a[3] > 2.0 or a[4] > 0.8:
            continue
        b = _join(space, spec, a[2], a[1], -way, goal, 0.0)
        if b:
            r = _done([(way, a[0]), (-way, b[0])], b[3], b[4])
            if r:
                yield r
    if not wide:
        return
    gx, gy, gh = goal
    e0 = -(state[0] - gx) * math.sin(gh) + (state[1] - gy) * math.cos(gh)
    side = math.copysign(1.0, e0)
    for lat in (side * max(2.4, min(3.6, abs(e0))), side * 2.7, side * 3.3, -side * 2.7):
        lane = (gx - lat * math.sin(gh), gy + lat * math.cos(gh), gh)
        for first, d in ((1, 9.0), (1, 10.5), (1, 7.5), (1, 6.0), (-1, -9.0), (-1, -7.0)):
            # first = the way driven along the lane, then the other way in
            a = _join(space, spec, state, k, first, lane, d, 70.0)
            if not a or a[4] > 0.1 or a[3] > 0.6:
                continue
            b = _sshot(space, spec, a[2], a[1], -first, goal)
            if not b:
                continue
            legs, end = [(first, a[0]), (-first, b[0])], b
            along = (b[2][0] - gx) * math.cos(gh) + (b[2][1] - gy) * math.sin(gh)
            if abs(along) > 0.35:           # deeper than wanted: straighten up going the other way
                end = _join(space, spec, b[2], b[1], first, goal, 0.0)
                if not end:
                    continue
                legs.append((first, end[0]))
            r = _done(legs, end[3], end[4])
            if r:
                yield r


def _search(space, spec, state, k0, goal, deadline):
    """Hybrid A*: short pieces forward and back until one of the quick ways works. None if time runs out."""
    T = spec["tyre"]
    gx, gy, gh = goal
    PIECE = 1.25

    def guess(st):
        d = math.hypot(st[0] - gx, st[1] - gy)
        return 0.65 * d + 2.0 * abs(wrap(st[2] - gh))

    def key(st, way):
        return int(st[0] // 0.45), int(st[1] // 0.45), int(wrap(st[2]) // 0.17), way

    heap, count, seen, best, looked = [(guess(state), 0, 0.0, state, k0, 0, [])], 0, set(), None, 0
    while heap and time.perf_counter() < deadline:
        _, _, cost, st, k, way, legs = heapq.heappop(heap)
        if key(st, way) in seen:
            continue
        seen.add(key(st, way))
        looked += 1
        if math.hypot(st[0] - gx, st[1] - gy) < 16 and (looked < 30 or looked % 4 == 0):
            for c2, tail in _finish(space, spec, st, k, goal, looked % 24 == 4):
                full = [list(q) for q in legs]
                for w, p in tail:
                    if full and full[-1][0] == w:
                        full[-1][1] = full[-1][1] + p
                    elif p:
                        full.append([w, p])
                total = cost + c2 + (2.5 if way and tail[0][0] != way else 0.0)
                if best is None or total < best[0]:
                    best = (total, full)
            if best:
                return best
        if len(legs) > 4:
            continue
        for w in (1, -1):
            for tyre in (-0.93 * T, -0.45 * T, 0.0, 0.45 * T, 0.93 * T):
                a = _arc(space, spec, st, w, tyre, PIECE, k if w == way else None)
                if not a or key(a[2], w) in seen:
                    continue
                if legs and legs[-1][0] == w:
                    merged = legs[:-1] + [[w, legs[-1][1] + a[0]]]
                else:
                    merged = legs + [[w, a[0]]]
                c = (cost + PIECE * (0.65 if w > 0 else 0.85) + (2.5 if way and w != way else 0.0)
                     + 0.15 * (abs(a[1] - k) > 0.05))
                count += 1
                heapq.heappush(heap, (c + 1.5 * guess(a[2]), count, c, a[2], a[1], w, merged))
    return best


def goals(car, box, walls, things, spec, heading=None):
    """Places in the box to aim for: (penalty, rear axle pose). Empty when something stands in the box."""
    x, y, yaw = car[:3]
    bx, by, psi = box[:3]
    ways = [psi, wrap(psi + math.pi)]
    ref = yaw if heading is None else heading
    ways.sort(key=lambda h: -math.cos(h - ref))
    out = []
    for extra in (0.1, 0.0):
        space = _space(x, y, yaw, walls, things, spec, extra)
        for i, h in enumerate(ways):
            c, s = math.cos(h), math.sin(h)
            for du0, rank in ((0.0, 0.0), (-0.7, 2.5), (0.7, 2.6)):      # centred, or a little short or deep
                for du, dv in ((0, 0), (0, 0.2), (0, -0.2), (0.3, 0), (-0.3, 0), (0, 0.4), (0, -0.4)):
                    du += du0
                    cx, cy = bx + du * c - dv * s, by + du * s + dv * c
                    if correct((cx, cy, h), box)[4] >= 92 and space.free(cx, cy, c, s):
                        out.append((8.0 * i + rank + 10.0 * abs(dv) + 4.0 * abs(du - du0),
                                    (cx - spec["rear"] * c, cy - spec["rear"] * s, h)))
                        break
        if out:
            break
    return sorted(out)


def blocker(car, box, walls, things, spec):
    """What keeps the car out of the box, in words."""
    bx, by, psi = box[:3]
    for t in things:
        if correct((t.x, t.y, psi), box)[4] > 0:
            return f"a {'person' if t.kind == 'person' else 'car'} is in the box"
    if any(correct((wx, wy, psi), box)[4] > 0 for wx, wy, _ in walls):
        return "a wall or post is in the box"
    return "something is too close to the box"


def plan(car, box, walls, things, spec, heading=None, tyre=0.0, budget=BUDGET, turn=0):
    """car = (x, y, yaw), box = (x, y, heading), tyre = the tyres now, degrees. heading = the way traffic goes.
    Returns (legs, "") with legs = [(way, [(rear x, rear y, yaw, curvature), ...]), ...] or (None, why)."""
    start = time.perf_counter()
    x, y, yaw = car[:3]
    rear = spec["rear"]
    want = goals(car, box, walls, things, spec, heading)
    if not want:
        return None, blocker(car, box, walls, things, spec)
    state = (x - rear * math.cos(yaw), y - rear * math.sin(yaw), yaw)
    k0 = math.tan(math.radians(tyre)) / spec["wheelbase"]
    spaces = [_space(x, y, yaw, walls, things, spec, extra) for extra in (0.12, 0.0)]
    best = None
    stages = (((False, 0.25, spaces), (None, 0.55, spaces[::-1]), (True, 0.85, spaces)),
              ((True, 0.9, spaces[::-1]),), ())[turn % 3]     # asked again: spend the time on something else
    for wide, share, roomy in stages:
        for space in roomy:                     # first the quick ways, then parallel parking, then via a lane
            for penalty, goal in (want[:2] if wide is None else want[:6]):
                if time.perf_counter() - start > budget * share:
                    break
                found = (_parallel(space, spec, state, k0, goal, start + budget * share) if wide is None
                         else _finish(space, spec, state, k0, goal, wide))
                for c2, tail in found:
                    if best is None or c2 + penalty < best[0]:
                        best = (c2 + penalty, tail)
                if best and time.perf_counter() - start > budget * 0.1:
                    break
            if best:
                break
        if best:
            break
    if not best:
        for n, (penalty, goal) in enumerate(want[:2]):
            now = time.perf_counter()
            left = start + budget - now
            found = _search(spaces[1], spec, state, k0, goal, now + (left * 0.65 if n == 0 and len(want) > 1 else left))
            if found:
                best = found
                break
    if not best:
        return None, "no way into the box from here"
    return [(w, p) for w, p in best[1] if p], ""


# --- driving it ------------------------------------------------------------------------------------------

class Park:
    """Drive into the box. step() -> (wheel angle wanted, gas, brake, handbrake), like unstick.Escape.

    self.result: "" busy, "ok" parked, else why not (nothing more will be tried by this object).
    As in unstick: in this game the brake pedal drives backwards after a stop and a fresh press, and then
    the gas pedal brakes. Between the two directions all pedals are up."""

    def __init__(self, box, spec, now, check=None):
        self.box, self.spec, self.check = box, spec, check      # check() -> live(g, actor)
        self.legs, self.i, self.at = None, 0, 0
        self.phase, self.since, self.result = "plan", now, ""
        self.tries, self.moves, self.wheel = 0, 0, 0.0
        self.pushed = self.seen = now
        self.blocked, self.limit, self.look = 0.0, 99.0, 0.0
        self.heading, self.note = None, "parking"
        self.trail, self.way, self.asked = [], 1, 0

    def text(self):
        return self.note

    def step(self, now, x, y, yaw, speed, angle, walls, things):
        if self.result:
            return angle, 0.0, 0.0, True
        if self.heading is None:
            psi = self.box[2]
            self.heading = psi if math.cos(psi - yaw) >= 0 else wrap(psi + math.pi)
        if self.check and self.check() == "accepted" and abs(speed) < 0.6:
            if abs(speed) < 0.04:
                self.result = "ok"
            return angle, 0.0, 0.0, True
        if self.phase == "plan":
            return self._plan(now, x, y, yaw, speed, angle, walls, things)
        if self.phase == "settle":
            return self._settle(now, x, y, yaw, speed, angle, walls, things)
        way, path = self.legs[self.i]
        L, rear = self.spec["wheelbase"], self.spec["rear"]
        rx, ry = x - rear * math.cos(yaw), y - rear * math.sin(yaw)
        if way != self.way:
            self.trail, self.way = [], way
        if self.phase == "go" and (not self.trail or math.dist(self.trail[-1][:2], (rx, ry)) >= STEP):
            self.trail.append((rx, ry, yaw, math.tan(math.radians(angle * self.spec["tyre"] / 450)) / L))
        best, d2 = self.at, 1e9
        for j in range(self.at, min(len(path), self.at + 12)):
            q = (path[j][0] - rx) ** 2 + (path[j][1] - ry) ** 2
            if q < d2:
                best, d2 = j, q
        self.at = best
        px, py, h, k = path[best]
        e = -(rx - px) * math.sin(h) + (ry - py) * math.cos(h)
        th = wrap(yaw - h)
        ex, ey, eh, _ = path[-1]
        ahead = ((ex - rx) * math.cos(eh) + (ey - ry) * math.sin(eh)) * way
        rest = (len(path) - 1 - best) * STEP
        if rest < 1.0:
            rest = ahead
        ff = path[min(len(path) - 1, best + 2)][3]
        k = ff + way * GAIN * (max(-0.4, min(0.4, -way * math.atan(e / 2.2))) - th)
        most = math.radians(self.spec["tyre"])
        want = max(-440.0, min(440.0, max(-most, min(most, math.atan(k * L))) * 450 / most))
        v = speed * way

        if self.phase == "stand":                      # pedals up, wheel most of the way over
            if abs(speed) > 0.2:
                self.since = now
                return want, 0.0, 0.0, True
            if (abs(angle - want) > 50 and now - self.since < 1.5) or now - self.since < 0.25:
                return want, 0.0, 0.0, False
            self.phase, self.pushed = "go", now
        if now - self.look > 0.1:
            self.look = now
            self.limit = self._room(now, x, y, yaw, way, path, best, abs(speed), walls, things)
        room = self.limit
        stop_at = 0.03 + 0.16 * max(0.0, v) + max(0.0, v) ** 2 / 7
        if self.phase == "stop" or rest <= stop_at or room <= stop_at + 0.1:
            if self.phase != "stop":
                self.phase, self.short = "stop", rest > stop_at + 0.4
            if abs(speed) < 0.04:
                return self._stopped(now, angle, want)
            brake = min(0.3, 0.07 + 0.06 * v) if v > 0.35 else 0.0
            return want, (brake if way < 0 else 0.0), (brake if way > 0 else 0.0), v <= 0.35

        cruise = (5.5 if rest > 14 else 3.0 if rest > 7 else 2.0) if way > 0 else 1.6
        aim = min(cruise, math.sqrt(2 * 0.6 * max(0.0, min(rest, room - 0.2))) + 0.12)
        behind = abs(angle - want)                   # let the wheel catch up: hardly roll while it still turns
        if behind > 60 or abs(e) > 0.4:
            aim = min(aim, 0.8 if behind < 140 else 0.4)
        if abs(path[min(len(path) - 1, best + 7)][3] - path[best][3]) > 0.03:        # the wheel needs time
            aim = min(aim, 1.15)
        if abs(speed) > 0.12:
            self.pushed = now
        elif now - self.pushed > 4.0:
            return self._again(now, angle, "did not move")
        over = v - aim
        push = 0.2 - 0.25 * over if way > 0 else 0.07 - 0.18 * over      # backwards the pedal is twice as strong
        push = max(0.0, min(0.55, push + 0.12 * (now - self.pushed))) if over < 0.25 else 0.0
        brake = min(0.2, 0.08 * over) if over > 0.45 else 0.0
        gas, rev = (push, brake) if way > 0 else (brake, push)
        return want, gas, rev, False

    def _room(self, now, x, y, yaw, way, path, i, speed, walls, things):
        """Metres along the path before something is too close (99: nothing in sight)."""
        near = [w for w in walls if abs(w[0] - x) < 15 and abs(w[1] - y) < 15]
        space = _space(x, y, yaw, near, things, self.spec, 0.0, moving=True, reach=18.0, kind=Near)
        far = int((1.2 + speed * speed / 5 + 0.6 * speed) / STEP) + 2
        for j in range(i + 1, min(len(path), i + far), 2):
            px, py, h, _ = path[j]
            if not _ok(space, self.spec["rear"], px, py, h, (j - i) * STEP / 1.5):
                return max(0.0, (j - i - 2) * STEP)
        return 99.0

    def _stopped(self, now, angle, want):
        if getattr(self, "short", False) and self.limit < 1.0:        # something in the way: wait, then think again
            if not self.blocked:
                self.blocked = now
            self.note = "parking: waiting, something is in the way"
            if self.limit > 0.6:
                self.phase, self.blocked = "stand", 0.0
                self.since = now
            elif now - self.blocked > 6.0:
                self.blocked = 0.0
                return self._again(now, angle, "something is in the way")


            return want, 0.0, 0.0, True
        self.moves += 1
        self.i, self.at = self.i + 1, 0
        if self.i >= len(self.legs):
            self.phase, self.since = "settle", now
        else:
            self.phase, self.since, self.limit = "stand", now, 99.0
        return want, 0.0, 0.0, True

    def _again(self, now, angle, why):
        self.tries += 1
        if self.tries > 4:
            self.result = why
        self.phase, self.since = "plan", now
        return angle, 0.0, 0.0, True

    def _settle(self, now, x, y, yaw, speed, angle, walls, things):
        if now - self.since < 0.5:                      # let the game look (it is judged while standing)
            return angle, 0.0, 0.0, True
        ok, u, v, e, percent = correct((x, y, yaw), self.box)
        said = self.check() if self.check else ""
        fine = ok and abs(u) <= TIGHT_ALONG and abs(v) <= TIGHT_ACROSS and abs(e) <= TIGHT_ERR
        if said != "not correct" and (fine or ok and percent >= 92 and self.tries >= 2) or said == "accepted":
            self.result = "ok"
            return angle, 0.0, 0.0, True
        self.tries += 1
        if self.tries > 3:
            self.result = "ok" if ok and said != "not correct" else f"still not correct ({percent:.0f} %)"
            return angle, 0.0, 0.0, True
        self.note = f"parking: correcting ({u:+.1f} m along, {v:+.1f} m across)"
        self.phase = "plan"
        return angle, 0.0, 0.0, True

    def _plan(self, now, x, y, yaw, speed, angle, walls, things):
        if abs(speed) > 0.15:                          # stop first
            brake = 0.2 if abs(speed) > 0.6 else 0.0
            return angle, (brake if speed < 0 else 0.0), (brake if speed > 0 else 0.0), brake == 0.0
        if now - self.since < 0.15:
            return angle, 0.0, 0.0, True
        ok, u, v, e, _ = correct((x, y, yaw), self.box)
        if ok and abs(u) <= TIGHT_ALONG and abs(v) <= TIGHT_ACROSS and abs(e) <= TIGHT_ERR:
            self.result = "ok"                          # nothing to do
            return angle, 0.0, 0.0, True
        tyre = angle * self.spec["tyre"] / 450
        legs, why = plan((x, y, yaw), self.box, walls, things, self.spec, self.heading, tyre, turn=self.asked)
        self.asked = 0 if legs else self.asked + 1
        if legs is None and len(self.trail) > 3:       # no way from here: back the way we came and look again
            legs, self.trail = [(-self.way, self.trail[::-1][:14])], []
            self.tries += 1
        if legs is None:
            ok = correct((x, y, yaw), self.box)[0]
            if ok:
                self.result = "ok"
            else:
                if not self.blocked:
                    self.blocked = now
                self.note = "parking: " + why
                if now - self.blocked > (4.0 if why.startswith("no way") else 8.0):    # people and cars may move away: ask a few times
                    self.result = why
                self.since = now + 0.8
            return angle, 0.0, 0.0, True
        self.legs, self.i, self.at, self.blocked, self.note = legs, 0, 0, 0.0, "parking"
        self.phase, self.since, self.limit, self.look, self.short = "stand", now, 99.0, 0.0, False
        return angle, 0.0, 0.0, True


if __name__ == "__main__":
    from game import Game
    g = Game()
    g.feed()
    s = g.state()
    car = (s["x"], s["y"], s["yaw"])
    for a in g.finder.markers():
        root = g.get(a + 0x130, "Q")
        qx, qy, qz, qw, mx, my, _ = g.get(root + 0x1C0, "7f")
        psi = wrap(math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz)) + math.pi / 2)
        box = (mx / 100, my / 100, psi)
        if math.dist(box[:2], car[:2]) < 200:
            ok, u, v, e, percent = correct(car, box)
            print(g.finder.class_name(a), "along %.2f across %.2f angle %.1f percent %.0f" % (u, v, math.degrees(e), percent),
                  "correct" if ok else "not correct", "| game:", live(g, a) or "-")
    g.close()
