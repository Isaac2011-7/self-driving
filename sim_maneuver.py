"""Closed loop test of maneuver.py with a bicycle model. No game, no wheel.

  python sim_maneuver.py            everything
  python sim_maneuver.py NAME       only scenarios whose name contains NAME, with their legs
"""
import math
import multiprocessing
import random
import sys
import time

import maneuver
from world import Thing

SPEC = dict(wheelbase=3.21, rear=1.57, tyre=35.0, half=2.56, width=1.11)
RATIO = 450 / 35
LAG, RATE = 0.25, 380.0
VMAX = 8 / 3.6
ERROR = 0.2
DT = 0.02
NEED = {"wall": 0.25, "car": 0.4, "person": 0.8}


# ---- the check: its own geometry, not the planner's ----------------------------------------------

def corners(x, y, yaw, half, wide):
    c, s = math.cos(yaw), math.sin(yaw)
    return [(x + a * half * c - b * wide * s, y + a * half * s + b * wide * c)
            for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]


def inside(p, poly):
    signs = [(b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) for a, b in zip(poly, poly[1:] + poly[:1])]
    return all(v >= 0 for v in signs) or all(v <= 0 for v in signs)


def to_edges(p, poly):
    best = 1e9
    for a, b in zip(poly, poly[1:] + poly[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        u = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(p[0] - a[0] - u * dx, p[1] - a[1] - u * dy))
    return best


def cross(a, b, c, d):
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def gaps(pose, walls, things, t):
    """(need, distance, key) for everything close. Distance <= 0 is a contact."""
    x, y, yaw = pose
    me = corners(x, y, yaw, SPEC["half"], SPEC["width"])
    out = []
    for k, (wx, wy, r) in enumerate(walls):
        if abs(wx - x) > 5 + r or abs(wy - y) > 5 + r:
            continue
        d = to_edges((wx, wy), me)
        out.append(("wall", (-d if inside((wx, wy), me) else d) - r, k))
    for k, o in enumerate(things):
        ox, oy = o.x + o.vx * t, o.y + o.vy * t
        if math.hypot(ox - x, oy - y) > 14:
            continue
        if o.kind == "person":
            d = to_edges((ox, oy), me)
            out.append(("person", (-d if inside((ox, oy), me) else d) - o.wide, "t%d" % k))
            continue
        him = corners(ox, oy, o.yaw, o.half, o.wide)
        d = min(min(to_edges(p, him) for p in me), min(to_edges(p, me) for p in him))
        hit = any(inside(p, him) for p in me) or any(inside(p, me) for p in him) or any(
            cross(me[i], me[i - 1], him[j], him[j - 1]) for i in range(4) for j in range(4))
        out.append(("car", -d - 0.01 if hit else d, "t%d" % k))
    return out


def is_free(pose, base, walls, things, t):
    """Can an ordinary follower now drive 10 m forward, along the route or a line beside it?"""
    def along(off):
        x, y, yaw = pose
        rx, ry = x - SPEC["rear"] * math.cos(yaw), y - SPEC["rear"] * math.sin(yaw)
        first = None
        for n in range(34):
            i = min(range(len(base)), key=lambda j: (base[j][0] - rx) ** 2 + (base[j][1] - ry) ** 2)
            first = i if first is None else first
            j = min(len(base) - 2, i + 5)
            h = math.atan2(base[j + 1][1] - base[j][1], base[j + 1][0] - base[j][0])
            tx, ty = base[j][0] - off * math.sin(h), base[j][1] + off * math.cos(h)
            b = math.atan2(ty - ry, tx - rx) - yaw
            d = math.atan(2 * SPEC["wheelbase"] * math.sin(b) / max(3.0, math.hypot(tx - rx, ty - ry)))
            d = max(-math.radians(35), min(math.radians(35), d))
            yaw += 0.3 * math.tan(d) / SPEC["wheelbase"]
            rx, ry = rx + 0.3 * math.cos(yaw), ry + 0.3 * math.sin(yaw)
            p = (rx + SPEC["rear"] * math.cos(yaw), ry + SPEC["rear"] * math.sin(yaw), yaw)
            if any(d_ < NEED[k] - 0.03 for k, d_, _ in gaps(p, walls, things, t)):
                return False
        i = min(range(len(base) - 1), key=lambda j: (base[j][0] - rx) ** 2 + (base[j][1] - ry) ** 2)
        h = math.atan2(base[i + 1][1] - base[i][1], base[i + 1][0] - base[i][0])
        return abs(maneuver.wrap(yaw - h)) < 0.7 and i >= first + 6
    return any(along(o) for o in (0, 1.2, -1.2, 2.2, -2.2, 3.0, -3.0, 3.7, -3.7, 0.6, -0.6, 1.7, -1.7, 2.6, -2.6))


# ---- the car ---------------------------------------------------------------------------------------

def run(job):
    name, pose, base, walls, things, expect = job
    rng = random.Random(name)
    x, y, yaw = pose
    rear, L = SPEC["rear"], SPEC["wheelbase"]
    rx, ry = x - rear * math.cos(yaw), y - rear * math.sin(yaw)
    wheel = lagged = v = t = 0.0
    res = dict(name=name, expect=expect, ok=False, contacts=0, close=0, legs=0, plans=[], clears=0.0,
               replans=0, seconds=0.0, note="", first=None, least=9.0, breach=None)
    start = {key: d for _, d, key in gaps(pose, walls, things, 0.0)}
    hit, near_hit = set(), set()

    def look():
        nonlocal x, y
        x, y = rx + rear * math.cos(yaw), ry + rear * math.sin(yaw)

    def moving():
        return [Thing(o.kind, o.x + o.vx * t, o.y + o.vy * t, o.yaw, o.vx, o.vy, o.half, o.wide) for o in things]

    for attempt in range(6):
        look()
        near = min(range(len(base)), key=lambda i: (base[i][0] - x) ** 2 + (base[i][1] - y) ** 2)
        t0 = time.perf_counter()
        legs = maneuver.escape(x, y, yaw, base, near, walls, moving(), SPEC)
        res["plans"].append(time.perf_counter() - t0)
        if res["first"] is None:
            res["first"] = legs
        if not legs:
            res["note"] = "no plan"
            break
        interrupted = False
        for leg in legs:
            way, tyre, length = leg
            want = max(-450.0, min(450.0, tyre * RATIO))
            done, v, since, waiting = 0.0, 0.0, 0.0, 0.0
            stop = length + rng.choice((-ERROR, ERROR))
            res["legs"] += 1
            while True:
                t += DT
                lagged += (want - lagged) * DT / LAG
                wheel += max(-RATE * DT, min(RATE * DT, lagged - wheel))
                waiting += DT
                if done == 0.0 and abs(wheel - want) > 5.0 and waiting < 4:
                    continue
                if since <= 0:
                    since = 0.1
                    look()
                    around = [w for w in walls if (w[0] - x) ** 2 + (w[1] - y) ** 2 < 625]
                    t0 = time.perf_counter()
                    room = maneuver.clear(x, y, yaw, leg, done, around, moving(), SPEC)
                    res["clears"] = max(res["clears"], time.perf_counter() - t0)
                    if room < min(length - done, 8.0) - 1e-3:
                        # a standing car told 0 stays; a moving one still runs on by the stopping error
                        stop = min(stop, done + room + (ERROR if room > 0 or v > 0 else 0.0))
                since -= DT
                aim = min(VMAX, math.sqrt(2 * 1.5 * max(0.0, stop - done)))
                v += max(-3.0 * DT, min(1.5 * DT, aim - v))
                ds = min(v * DT, max(0.0, stop - done))
                if ds < 1e-4 and (stop - done < 0.03 or done > 0):
                    break
                turn = way * ds * math.tan(math.radians(wheel / RATIO)) / L
                rx += way * ds * math.cos(yaw + turn / 2)
                ry += way * ds * math.sin(yaw + turn / 2)
                yaw += turn
                done += ds
                look()
                for kind, d, key in gaps((x, y, yaw), walls, things, t):
                    res["least"] = min(res["least"], d)
                    if d <= 0 and d < start.get(key, 1.0) - 0.005:
                        hit.add(key)
                    elif d < min(NEED[kind], start.get(key, 9.0)) - 0.03:
                        near_hit.add(key)
                        res["breach"] = res["breach"] or (kind, round(d, 3), round(start.get(key, 9.0), 3), leg, round(done, 2), round(stop, 2), round(wheel / RATIO, 1), res["legs"])
                if done < 1e-4 and stop <= 0.01:
                    break
            if done < length - 0.4:
                interrupted = True
                break
        if not interrupted:
            look()
            if is_free((x, y, yaw), base, walls, things, t):
                res["ok"] = True
                break
            res["note"] = "legs done but not free"
        else:
            res["note"] = "interrupted"
        res["replans"] += 1
    res["contacts"], res["close"], res["seconds"] = len(hit), len(near_hit - hit), t
    if expect == "none":
        res["ok"] = res["first"] == []
    return res


# ---- scenarios ---------------------------------------------------------------------------------------

BASE = [(float(i), 0.0) for i in range(-25, 90)]


def line(ax, ay, bx, by, r=0.15, gap=0.3):
    n = max(1, int(math.hypot(bx - ax, by - ay) / gap))
    return [(ax + (bx - ax) * i / n, ay + (by - ay) * i / n, r) for i in range(n + 1)]


def street(width, centre):
    return [w for side in (-1, 1) for w in line(-20, centre + side * width / 2, 30, centre + side * width / 2)]


def car(x, y, yaw=0.0):
    return Thing("car", x, y, yaw)


def scenarios():
    H, W = SPEC["half"], SPEC["width"]
    origin = (0.0, 0.0, 0.0)
    out = []

    def add(name, walls=(), things=(), pose=origin, expect="free"):
        out.append((name, pose, BASE, list(walls), list(things), expect))

    add("bin 0.4 m ahead", [(H + 0.4 + 0.35, 0.0, 0.35)])
    add("pole at left front corner", [(H + 0.45, -0.9, 0.15)])
    add("pole at right front corner", [(H + 0.45, 0.9, 0.15)])
    add("stopped car 1 m ahead", street(14, -1.75), [car(H + 1 + 2.4, 0.0)])
    add("person 2 m ahead", street(14, -1.75), [Thing("person", H + 2.3, 0.0)])
    for deg in (30, 60, 90):
        a = math.radians(deg)
        edge = H * math.sin(a) + W * math.cos(a) + 0.3 + 0.15
        add(f"nose to wall {deg} deg", line(-20, edge, 30, edge), pose=(0.0, 0.0, a))
        add(f"nose to wall -{deg} deg", line(-20, -edge, 30, -edge), pose=(0.0, 0.0, -a))
    for width in (7, 9, 12):
        add(f"wrong way, street {width} m", street(width, -width / 4), pose=(0.0, 0.0, math.pi))
    kerb = line(-20, 4.6, 30, 4.6)
    for gap in (0.7, 1.2, 2.0):
        add(f"parking bay, {gap} m each end", kerb, [car(H + gap + 2.4, 2.8), car(-H - gap - 2.4, 2.8)],
            pose=(0.0, 2.8, 0.0))
    add("car close behind", street(14, -1.75), [car(-H - 0.5 - 2.4, 0.0), car(H + 1.5 + 2.4, 0.0)])
    box = (line(-3.2, -1.75, 3.2, -1.75) + line(-3.2, 1.75, 3.2, 1.75)
           + line(-3.2, -1.75, -3.2, 1.75) + line(3.2, -1.75, 3.2, 1.75))
    add("closed in on all sides", box, expect="none")

    rng = random.Random(7)
    n = 0
    while n < 60:
        yaw = rng.uniform(-math.pi, math.pi) if n % 3 == 0 else rng.uniform(-1.2, 1.2)
        width = rng.choice((10, 12, 14, 40))
        walls, things = street(width, rng.uniform(-2, 0)), []
        for _ in range(rng.randint(3, 9)):
            px, py, q = rng.uniform(-9, 14), rng.uniform(-6, 5), rng.random()
            if q < 0.55:
                walls.append((px, py, rng.uniform(0.15, 0.6)))
            elif q < 0.8:
                things.append(car(px, py, rng.choice((0, math.pi, rng.uniform(-3, 3)))))
            elif q < 0.92:
                things.append(Thing("person", px, py))
            else:
                things.append(Thing("person", px, py, 0.0, 0.0, rng.choice((-1.3, 1.3))))
        if n % 2 == 0:          # something right in front of the nose
            walls.append((math.cos(yaw) * (H + 0.9), math.sin(yaw) * (H + 0.9), 0.3))
        pose = (0.0, 0.0, yaw)
        if any(d < max(0.3, NEED[k]) for k, d, _ in gaps(pose, walls, things, 0.0)):
            continue
        add(f"random {n:02d}", walls, things, pose)
        n += 1

    try:
        import scenery
        for k, (cx, cy) in enumerate(((4817.5, -5258.1), (4850.7, -4202.4))):
            walls = scenery.walls_near(cx, cy, 60)
            out += real(f"real {k}", cx, cy, walls, 8)
    except Exception as e:
        print("real walls not available:", repr(e))
    return out


def real(name, cx, cy, walls, count):
    """Starts among real walls: a straight open stretch as the route, the car awkwardly placed on it."""
    rng = random.Random(name)
    out, tries = [], 0
    while len(out) < count and tries < 4000:
        tries += 1
        x, y = cx + rng.uniform(-18, 18), cy + rng.uniform(-18, 18)
        h = rng.uniform(-math.pi, math.pi)
        c, s = math.cos(h), math.sin(h)
        local = [(wx - x, wy - y, r) for wx, wy, r in walls if (wx - x) ** 2 + (wy - y) ** 2 < 900]
        # the route: 30 m of open ground, up to 3 m beside the car
        off = rng.uniform(-3, 3)
        if any(-5 < a * c + b * s < 25 and abs(b * c - a * s - off) < 1.7 + r for a, b, r in local):
            continue
        yaw = h + rng.choice((-1, 1)) * rng.choice((0.0, 0.6, 1.2, 1.6, 2.6, 3.14))
        if any(d < 0.3 for _, d, _ in gaps((x, y, yaw), walls, [], 0.0)):
            continue
        if not any(d < 2.5 for _, d, _ in gaps((x, y, yaw), walls, [], 0.0)):
            continue                                        # nothing near: not a test
        base = [(x - off * s + c * i, y + off * c + s * i) for i in range(-25, 60)]
        out.append((f"{name}.{len(out)}", (x, y, yaw), base, walls, [], "free"))
    return out


def main():
    t0 = time.perf_counter()
    jobs = scenarios()
    only = sys.argv[1] if len(sys.argv) > 1 else None
    if only:
        jobs = [j for j in jobs if only in j[0]]
    with multiprocessing.Pool(4) as pool:
        results = pool.map(run, jobs, chunksize=1)
    print(f"{'scenario':34}{'result':8}contact close legs replans  time   plan")
    for r in results:
        if only or not r["name"].startswith(("random", "real")) or r["contacts"] or r["close"]:
            print(f"{r['name']:34}{'ok' if r['ok'] else 'FAIL':8}{r['contacts']:5} {r['close']:5} {r['legs']:5}"
                  f" {r['replans']:5} {r['seconds']:6.1f}s {max(r['plans']) * 1000:5.0f} ms  {'' if r['ok'] else r['note']}")
        if only:
            print("   first plan:", r["first"], " least gap %.2f" % r["least"], "breach:", r["breach"])
    for group in ("", "random", "real"):
        g = [r for r in results if (r["name"].startswith(group) if group else
                                    not r["name"].startswith(("random", "real")))]
        if not g:
            continue
        good = [r for r in g if r["ok"]]
        print(f"{group or 'named':7} {len(good)}/{len(g)} succeeded"
              f"; no plan at all: {sum(not r['first'] and r['expect'] == 'free' for r in g)}"
              f"; legs mean {sum(r['legs'] for r in good) / max(1, len(good)):.1f} max {max(r['legs'] for r in g)}"
              f"; time mean {sum(r['seconds'] for r in good) / max(1, len(good)):.1f} s")
        bad = [f"{r['name']} ({r['note']})" for r in g if not r["ok"]]
        if bad:
            print("        failed:", ", ".join(bad))
    plans = sorted(p for r in results for p in r["plans"])
    print(f"contacts {sum(r['contacts'] for r in results)}, margin breaches {sum(r['close'] for r in results)}")
    print(f"planning: median {plans[len(plans) // 2] * 1000:.0f} ms, max {plans[-1] * 1000:.0f} ms; "
          f"clear() max {max(r['clears'] for r in results) * 1000:.1f} ms; run {time.perf_counter() - t0:.0f} s")


if __name__ == "__main__":
    main()
