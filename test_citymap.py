"""Checks citymap against what was really seen on the road: lanes.json (traffic directions and speed
limits), route.json (a GPS line) and drives/*.csv. Offline, reads only.  python test_citymap.py"""
import collections
import csv
import glob
import json
import math
import os
import random
import sys
import time

sys.dont_write_bytecode = True
import citymap

HERE = os.path.dirname(os.path.abspath(__file__))
TIMES = collections.defaultdict(list)


def timed(name, fn, *a):
    t = time.perf_counter()
    out = fn(*a)
    TIMES[name].append((time.perf_counter() - t) * 1000)
    return out


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else float("nan")


def resample(pts, step=1.0):
    out, left = [tuple(pts[0])], step
    for a, b in zip(pts, pts[1:]):
        d, at = math.dist(a, b), 0.0
        while d - at >= left:
            at += left
            left = step
            out.append((a[0] + (b[0] - a[0]) * at / d, a[1] + (b[1] - a[1]) * at / d))
        left -= d - at
    return out


def share(n, of):
    return f"{100.0 * n / of:.1f} %" if of else "-"


def main():
    t = time.perf_counter()
    m = citymap.load()
    load = time.perf_counter() - t
    print(f"load {load:.2f} s, {len(m.lanes)} lanes")
    bad = [] if load < 1.5 else ["load over 1.5 s"]

    def check(name, ok, text):
        print("PASS" if ok else "FAIL", f"{name}: {text}")
        if not ok:
            bad.append(name)

    with open(os.path.join(HERE, "lanes.json")) as f:
        seen = json.load(f)

    # ---- traffic directions and positions
    n = collections.Counter()
    errors = []
    for key, (dx, dy, count) in seen["cells"].items():
        if count < 3 or math.hypot(dx, dy) < 0.3:
            continue
        x, y = map(int, key.split(","))
        h = math.atan2(dy, dx)
        f = timed("flow", m.flow, x, y, h)
        n[f] += 1
        hit = m._match(x, y, h)
        if hit:
            errors.append(abs(hit[2]))
    total = sum(n.values())
    print(f"\ntraffic cells (seen 3+ times): {total}")
    print(f"  flow: same way {share(n[1], total)}, oncoming {share(n[-1], total)}, no road {share(n[0], total)}")
    check("direction agreement where the map has a road", n[1] > 0.97 * (n[1] + n[-1]), share(n[1], n[1] + n[-1]))
    check("traffic on a lane within 4 m", len(errors) > 0.95 * total, share(len(errors), total))
    print(f"  distance of traffic from the lane centre: median {pct(errors, .5):.2f} m, 90 % {pct(errors, .9):.2f} m,"
          f" 99 % {pct(errors, .99):.2f} m  (cells are whole metres)")

    # ---- speed limits
    right = wrong = none = plain = 0
    table = collections.Counter()
    for key, v in seen["limits"].items():
        a, b, q = map(int, key.split(","))
        x, y, h = a * 8, b * 8, q * math.pi / 2
        best = None
        for k, (d2, _, ux, uy, s, u) in m._near(x, y, 7.0).items():
            lane = m.lanes[k]
            if not lane["k"] and not lane["t"] and ux * math.cos(h) + uy * math.sin(h) > 0.7 and d2 < 49:
                if best is None or d2 < best[0]:
                    best = d2, k, m._along(k)[s] + u
        got = best and m._limit(best[1], best[2])
        if not got:
            none += 1
            continue
        right += got == v
        wrong += got != v
        plain += m.lanes[best[1]]["l"] == v
        if got != v:
            table[(v, got)] += 1
    print(f"\nspeed limits learned while driving: {len(seen['limits'])} spots ({none} with no lane to compare)")
    print(f"  road category alone {share(plain, right + wrong)}, with MaxSpeed signs {share(right, right + wrong)}")
    print(f"  disagreements (seen, map): {table.most_common(5)}")
    check("speed limit agreement", right > 0.95 * (right + wrong), share(right, right + wrong))

    # ---- real drives
    n = collections.Counter()
    offs, lim = [], collections.Counter()
    for path in sorted(glob.glob(os.path.join(HERE, "drives", "*.csv"))):
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f))
        for row in rows[::5]:
            try:
                x, y, yaw, speed = (float(row[k]) for k in ("x", "y", "yaw", "speed"))
            except (TypeError, ValueError, KeyError):
                continue
            if speed < 2:
                continue
            q = timed("lane_at", m.lane_at, x, y, yaw)
            n["all"] += 1
            if not q:
                n["none"] += 1
                continue
            n["on"] += q["on_lane"]
            n["wrong"] += q["on_lane"] and q["oncoming"]
            if q["on_lane"] and not q["oncoming"]:
                offs.append(abs(q["offset"]))
            try:
                seen_limit = float(row["limit"])
            except (TypeError, ValueError, KeyError):
                continue
            if seen_limit > 0 and q["on_lane"] and not q["oncoming"]:
                got = m.limit(x, y, yaw)
                if got:
                    lim[got == seen_limit] += 1
    print(f"\ndrive logs, moving samples: {n['all']}")
    print(f"  on a lane {share(n['on'], n['all'])}, in a lane against its direction {share(n['wrong'], n['all'])},"
          f" no lane within 8 m {share(n['none'], n['all'])}")
    print(f"  offset from the lane centre when going its way: median {pct(offs, .5):.2f} m, 90 % {pct(offs, .9):.2f} m")
    print(f"  speed limit column agrees {share(lim[True], lim[True] + lim[False])} of {lim[True] + lim[False]} samples")

    # ---- route.json: the game's own GPS line
    with open(os.path.join(HERE, "route.json")) as f:
        line = resample(json.load(f))
    offs, on, against, count = [], 0, 0, 0
    for i in range(2, len(line) - 2, 3):
        h = math.atan2(line[i + 2][1] - line[i - 2][1], line[i + 2][0] - line[i - 2][0])
        q = timed("lane_at", m.lane_at, line[i][0], line[i][1], h)
        count += 1
        if q and q["on_lane"]:
            on += 1
            against += q["oncoming"]
            offs.append(abs(q["offset"]))
    print(f"\nroute.json: {len(line)} m")
    check("GPS line is on a lane going its way", on - against > 0.9 * count,
          f"on a lane {share(on, count)}, against it {share(against, count)},"
          f" median offset {pct(offs, .5):.2f} m, 90 % {pct(offs, .9):.2f} m")
    kinds = collections.Counter()
    beside = 0
    for i in range(0, len(line) - 10, 10):
        found = timed("lanes_beside", m.lanes_beside, line, i)
        beside += any(2.2 < abs(q["offset"]) < 4.6 and q["metres"] >= 45 for q in found)
        for q in timed("ahead", m.ahead, line, i):
            kinds[q["kind"]] += 1
    print(f"  from every 10 m: a lane 2.2 to 4.6 m aside for 45 m+ in {beside} of {len(range(0, len(line) - 10, 10))}")
    print("  first 250 m ahead:")
    for q in m.ahead(line, 0):
        print("   ", q)

    # ---- made-up routes through junctions: does "turn" match the game's own connector direction?
    random.seed(1)
    ids = {q["i"]: k for k, q in enumerate(m.lanes) if not q["k"]}
    cons = [q for q in m.lanes if q["k"] and not q["t"] and q["a"] >= 3 and q["f"] in ids and q["g"] in ids]
    want = {"Left": "left", "Right": "right", "Forward": "straight"}
    n, total, found = collections.Counter(), collections.Counter(), 0
    sample = random.sample(cons, 600)
    for c in sample:
        a, b = m.lanes[ids[c["f"]]], m.lanes[ids[c["g"]]]
        pa = resample(list(zip(a["x"], a["y"])))[-60:]
        pc = list(zip(c["x"], c["y"]))
        pb = resample(list(zip(b["x"], b["y"])))[:60]
        if math.dist(pa[-1], pc[0]) > 3 or math.dist(pc[-1], pb[0]) > 3:
            continue
        line = resample(pa + pc + pb)
        got = [q for q in timed("ahead", m.ahead, line, 0, 130) if q["kind"] == "junction"
               and abs(q["dist"] - (len(pa) - 1)) < 15]
        total[c["d"]] += 1
        if got:
            found += 1
            n[c["d"]] += got[0]["turn"] == want[c["d"]]
    print(f"\nmade routes through junctions: {sum(total.values())}")
    check("junction found", found > 0.9 * sum(total.values()), share(found, sum(total.values())))
    for d in ("Left", "Right", "Forward"):
        print(f"  {d}: called {want[d]} {share(n[d], total[d])} of {total[d]}")

    # ---- own consistency: points placed on and beside lane centres
    ok = sides = n_sides = tried = 0
    plain = [k for k, q in enumerate(m.lanes) if not q["k"] and not q["t"] and len(q["x"]) > 20]
    for k in random.sample(plain, 1500):
        q = m.lanes[k]
        i = len(q["x"]) // 2
        h = math.atan2(q["y"][i + 1] - q["y"][i - 1], q["x"][i + 1] - q["x"][i - 1])
        x, y = q["x"][i] - math.sin(h) * 0.8, q["y"][i] + math.cos(h) * 0.8       # 0.8 m right of centre
        a = timed("lane_at", m.lane_at, x, y, h)
        tried += 1
        ok += bool(a and a["id"] == q["i"] and abs(a["offset"] - 0.8) < 0.15)
        if a and a["offsets_left"]:
            o = a["offsets_left"][0]        # a lane our way on the left must see us on its right
            b = m.lane_at(q["x"][i] - math.sin(h) * o, q["y"][i] + math.cos(h) * o, h)
            n_sides += 1
            sides += bool(b and any(abs(v + o) < 0.6 for v in b["offsets_right"]))
    check("lane_at finds the lane and the offset sign", ok > 0.97 * tried, share(ok, tried))
    check("left neighbour sees us on its right", sides > 0.95 * n_sides, share(sides, n_sides))

    lights = [(m._along(k)[-1] - s) for k, q in enumerate(m.lanes) if not q["k"] for s, kind, _ in q["e"]
              if kind == "light"]
    print(f"\nlights on lanes: {len(lights)}, metres before the lane's end: median {pct(lights, .5):.1f},"
          f" 90 % {pct(lights, .9):.1f}")
    events = collections.Counter(kind for q in m.lanes for _, kind, _ in q["e"])
    print("on lanes:", dict(events))
    print("places:", {k: len(m.places(k)) for k in ("gas", "charging", "car_wash", "garage", "station",
                                                      "speed_bump")})

    print("\nquery times, ms (median / 99 % / max)")
    for name, limit in (("lane_at", 1), ("flow", 1), ("lanes_beside", 5), ("ahead", 5)):
        v = TIMES[name]
        check(name, pct(v, .99) < limit,
              f"{pct(v, .5):.3f} / {pct(v, .99):.3f} / {max(v):.3f} over {len(v)} calls (target under {limit})")
    print("\n" + ("all passed" if not bad else "FAILED: " + ", ".join(bad)))
    return len(bad)


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
