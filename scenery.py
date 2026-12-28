"""Where the solid things are, and where one can drive. Read-only; world coordinates in metres.

  build(x=None, y=None, game=None, force=False, budget=None)   read what has streamed in; call it often
  walls_near(x, y, reach=170, z=None) -> [(x, y, radius)]
  props_near(x, y, reach=80, z=None, game=None) -> [(x, y, radius)]   movable things, read live
  what_at(x, y, reach=3) -> [(mesh name, metres away)]
  last_hit(game, car) -> dict about the car's latest collision
  roads() -> [dict(points, width, one_way, type, kind, road)]     points are in driving order
  on_road(x, y) -> True or None
  fastest(start_xy, goal_xy, heading=None) -> [(x, y), ...]       heading: radians, as Game().state()["yaw"]

  python scenery.py build     read what is loaded now (--force starts over)
  python scenery.py check     sanity check against the GPS route and lanes.json
  python scenery.py roads     take the road network out of the game's pak into scenery_roads.json

Scenery comes from the running game's memory (streamed-in levels only), one scenery_w_<level>.json each.
Roads come from TrafficAIData/Barcelona.json inside the game's pak: the whole city.
"""
import heapq
import io
import json
import math
import os
import re
import struct
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROADS = os.path.join(HERE, "scenery_roads.json")
def game_dir():
    """Where Taxi Life is installed: TAXILIFE_DIR if set, else what the Epic launcher says, else the usual place."""
    if os.environ.get("TAXILIFE_DIR"):
        return os.environ["TAXILIFE_DIR"]
    manifests = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Epic", "EpicGamesLauncher", "Data", "Manifests")
    try:
        for name in os.listdir(manifests):
            if name.endswith(".item"):
                with open(os.path.join(manifests, name), encoding="utf8") as fh:
                    d = json.load(fh)
                if "Taxi Life" in d.get("DisplayName", ""):
                    return d["InstallLocation"]
    except (OSError, ValueError, KeyError):
        pass
    return steam_dir() or r"C:\Program Files\Epic Games\TaxiLifeACityDrivingSimulator"


STEAM_APP = "1351240"           # Taxi Life: A City Driving Simulator on Steam


def steam_dir():
    """Taxi Life's folder in a Steam library, or None. Only the folder is looked up; see finder.py for the build."""
    roots = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            roots.append(winreg.QueryValueEx(key, "SteamPath")[0])
    except (OSError, ImportError):
        pass
    roots.append(os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "Steam"))
    libraries = []
    for root in roots:
        libraries.append(root)
        try:
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), encoding="utf8", errors="replace") as fh:
                libraries += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', fh.read())]
        except OSError:
            pass
    for lib in libraries:
        try:
            with open(os.path.join(lib, "steamapps", f"appmanifest_{STEAM_APP}.acf"), encoding="utf8", errors="replace") as fh:
                found = re.search(r'"installdir"\s+"([^"]+)"', fh.read())
        except OSError:
            continue
        if found:
            folder = os.path.join(lib, "steamapps", "common", found.group(1))
            if os.path.isdir(folder):
                return os.path.normpath(folder)
    return None


PAK = os.path.join(game_dir(), "TaxiLife", "Content", "Paks", "pakchunk0-WindowsNoEditor.pak")

CAR_CHANNEL = 15                    # the player car's collision object type
LOW, HIGH = 0.12, 1.8               # m above local ground
CELL = 10.0
PARKED = ("s_hatchback", "s_suv", "s_sedan", "sm_car_")        # parked cars: solid, and not in the traffic list
_driven = None


def driven():
    """Spots (whole metres) where traffic has really been seen driving, from lanes.json."""
    global _driven
    if _driven is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "lanes.json")) as fh:
                _driven = {tuple(map(int, k.split(","))) for k, v in json.load(fh)["cells"].items() if v[2] >= 3}
        except (OSError, ValueError, KeyError):
            _driven = set()
    return _driven
_lock = threading.Lock()


def _save(path, data):
    with open(path + ".tmp", "w") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------- road network (from the pak)

def _pak_file(wanted):
    """One file out of an unencrypted UE 4.27 pak (version 11)."""
    with open(PAK, "rb") as f:
        f.seek(-300, 2)
        tail = f.read()
        i = tail.rfind(struct.pack("<I", 0x5A6F12E1))
        _, off, size = struct.unpack_from("<IQQ", tail, i + 4)
        f.seek(off)
        ix = io.BytesIO(f.read(size))

        def rd(b, fmt):
            v = struct.unpack("<" + fmt, b.read(struct.calcsize("<" + fmt)))
            return v[0] if len(v) == 1 else v

        def text(b):
            n = rd(b, "i")
            return b.read(n)[:-1].decode("latin1") if n >= 0 else b.read(-2 * n)[:-2].decode("utf-16-le")

        text(ix)
        ix.read(12)
        if rd(ix, "i"):
            ix.read(36)
        if not rd(ix, "i"):
            raise OSError("pak has no directory index")
        dir_off, dir_size = rd(ix, "QQ")
        ix.read(20)
        entries = ix.read(rd(ix, "i"))
        f.seek(dir_off)
        d = io.BytesIO(f.read(dir_size))
        at = None
        for _ in range(rd(d, "i")):
            folder = text(d)
            for _ in range(rd(d, "i")):
                name, where = text(d), rd(d, "i")
                if (folder + name).endswith(wanted):
                    at = where
        if at is None:
            raise OSError(wanted + " is not in the pak")
        e = io.BytesIO(entries[at:])
        v = rd(e, "I")
        method, block = (v >> 23) & 0x3F, v & 0x3F
        if block == 0x3F:
            rd(e, "I")
        start = rd(e, "I" if v >> 31 & 1 else "Q")
        size = rd(e, "I" if v >> 30 & 1 else "Q")
        f.seek(start + 48)
        if not method:
            f.read(5)
            return f.read(size)
        blocks = [struct.unpack("<QQ", f.read(16)) for _ in range(struct.unpack("<i", f.read(4))[0])]
        out = []
        for a, b in blocks:
            f.seek(start + a)
            out.append(zlib.decompress(f.read(b - a)))
        return b"".join(out)


def _unit(ax, ay):
    d = math.hypot(ax, ay) or 1.0
    return ax / d, ay / d


def _sample_curve(c, step=2.0):
    """A curve of the road file as [(x, y, z, width, s)] in world coordinates."""
    nodes = [(n["position"][0], -n["position"][1]) for n in c["nodes"]]
    cuts = [k["segment_reduction_length"] for k in c["cache"]]
    pts = [nodes[0]]

    def line(to):
        x, y = pts[-1]
        d = math.hypot(to[0] - x, to[1] - y)
        for j in range(1, int(d / step) + 1):
            q = j * step / d
            if d - j * step > 0.3:
                pts.append((x + (to[0] - x) * q, y + (to[1] - y) * q))
        if d > 0.01:
            pts.append(to)

    for i in range(1, len(nodes) - 1):
        px, py = nodes[i]
        a = _unit(px - nodes[i - 1][0], py - nodes[i - 1][1])
        b = _unit(nodes[i + 1][0] - px, nodes[i + 1][1] - py)
        turn = math.acos(max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1])))
        cut = cuts[i]
        if cut < 0.05 or turn < 1e-4 or turn > 3.0:
            line(nodes[i])
            continue
        p0, p3 = (px - a[0] * cut, py - a[1] * cut), (px + b[0] * cut, py + b[1] * cut)
        h = 4 / 3 * math.tan(turn / 4) * cut / math.tan(turn / 2)
        p1, p2 = (p0[0] + a[0] * h, p0[1] + a[1] * h), (p3[0] - b[0] * h, p3[1] - b[1] * h)
        line(p0)
        n = max(2, int(2 * cut / step) + 1)
        for j in range(1, n + 1):
            t = j / n
            u = 1 - t
            pts.append(tuple(u * u * u * p0[k] + 3 * u * u * t * p1[k] + 3 * u * t * t * p2[k] + t * t * t * p3[k]
                             for k in (0, 1)))
    line(nodes[-1])
    along = [0.0]
    for p, q in zip(pts, pts[1:]):
        along.append(along[-1] + math.dist(p, q))
    s0, s1 = c["range"]
    nodes_end = c["cache"][-1]["distance_from_curve_start"] or along[-1]
    scale = nodes_end / (along[-1] or 1.0)

    def lookup(rows, s, default):
        if not rows:
            return default
        if s <= rows[0]["s"]:
            return rows[0]["value"]
        for p, q in zip(rows, rows[1:]):
            if s <= q["s"]:
                return p["value"] + (q["value"] - p["value"]) * (s - p["s"]) / ((q["s"] - p["s"]) or 1.0)
        return rows[-1]["value"]

    def at(s):
        t = s / scale
        j = 1
        while j < len(along) - 1 and along[j] < t:
            j += 1
        q = max(0.0, min(1.0, (t - along[j - 1]) / ((along[j] - along[j - 1]) or 1.0)))
        return tuple(pts[j - 1][k] + (pts[j][k] - pts[j - 1][k]) * q for k in (0, 1))

    ss = [s0] + [v * scale for v in along if s0 + 0.3 < v * scale < s1 - 0.3] + [s1]
    out = []
    for s in ss:
        x, y = at(s)
        out.append((round(x, 2), round(y, 2), round(lookup(c["heights"], s, 0.0), 2),
                    round(lookup(c["widths"], s, 3.0), 2), s))
    if c["offsets"]:                        # the lane runs beside the road's line, not on it
        moved = []
        for i, (x, y, z, w, s) in enumerate(out):
            a, b = out[max(0, i - 1)], out[min(len(out) - 1, i + 1)]
            ux, uy = _unit(b[0] - a[0], b[1] - a[1])
            v = -lookup(c["offsets"], s, 0.0)
            moved.append((round(x + uy * v, 2), round(y - ux * v, 2), z, w, s))
        out = moved
    return out


def extract_roads():
    d = json.loads(_pak_file("TrafficAIData/Barcelona.json"))
    curves = {c["id"]["id"]: c for c in d["geometry"]["curves"]}
    out = []
    for kind, rows in (("lane", d["lanes"]), ("connector", d["lanes_connectors"])):
        for lane in rows:
            p = _sample_curve(curves[lane["curve"]["id"]])
            out.append(dict(k=kind, t=lane["lane_type"], r=lane["road" if kind == "lane" else "junction"]["id"][:8],
                            w=round(sum(q[3] for q in p) / len(p), 2), p=[q[:3] for q in p], id=lane["id"]["id"][:13],
                            ends=[(lane.get(k) or {}).get("id", "")[:13] for k in ("from", "to")] if kind == "connector" else []))
    _save(ROADS, out)
    return out


_road_cache = None


def _roads():
    """(rows, ground grid {cell16: [(x, y, z)]}, surface grid {cell8: [(x, y, halfwidth, x2, y2)]})"""
    global _road_cache
    if _road_cache is None:
        with _lock:
            if _road_cache is None:
                if os.path.exists(ROADS):
                    with open(ROADS) as f:
                        rows = json.load(f)
                else:
                    rows = extract_roads()
                ground, surface = {}, {}
                for r in rows:
                    p = r["p"]
                    for x, y, z in p:
                        ground.setdefault((int(x // 16), int(y // 16)), []).append((x, y, z))
                    half = r["w"] / 2
                    for a, b in zip(p, p[1:]):
                        seg = (a[0], a[1], b[0], b[1], half)
                        for cx in range(int((min(a[0], b[0]) - half) // 8), int((max(a[0], b[0]) + half) // 8) + 1):
                            for cy in range(int((min(a[1], b[1]) - half) // 8), int((max(a[1], b[1]) + half) // 8) + 1):
                                surface.setdefault((cx, cy), []).append(seg)
                _road_cache = rows, ground, surface
    return _road_cache


def roads():
    return [dict(points=[(x, y) for x, y, _ in r["p"]], width=r["w"], one_way=True, type=r["t"], kind=r["k"],
                 road=r["r"]) for r in _roads()[0]]


def on_road(x, y):
    """True on a lane or junction connector (parking and bike lanes too), otherwise None."""
    for ax, ay, bx, by, half in _roads()[2].get((int(x // 8), int(y // 8)), ()):
        dx, dy = bx - ax, by - ay
        q = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / ((dx * dx + dy * dy) or 1.0)))
        if (x - ax - dx * q) ** 2 + (y - ay - dy * q) ** 2 <= half * half:
            return True
    return None


def ground(x, y, level=None, rings=3):
    """(road height, distance) near a point, preferring the deck closest to `level`; None if no road near."""
    grid = _roads()[1]
    cx, cy = int(x // 16), int(y // 16)
    best, found = 1e9, None
    for r in range(rings + 1):
        for i in range(cx - r, cx + r + 1):
            for j in (range(cy - r, cy + r + 1) if abs(i - cx) == r else (cy - r, cy + r)):
                for px, py, pz in grid.get((i, j), ()):
                    d = math.hypot(px - x, py - y)
                    cost = d if level is None else d + 3 * abs(pz - level)
                    if cost < best:
                        best, found = cost, (pz, d)
        if found and best < r * 16:
            break
    return found


# ---------------------------------------------------------------- fastest path

_graph_cache = None
SPEED = 22.0        # m/s assumed between turns


def _angle(a, b):
    return abs((b - a + math.pi) % (2 * math.pi) - math.pi)


def _turn_cost(a):
    """Seconds lost on a change of direction."""
    return 0.0 if a < 0.3 else 8.0 if a > 2.6 else 4.0 * a / 1.57


def _headings(p):
    return [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(p, p[1:]) if a[:2] != b[:2]] or [0.0]


def _graph():
    """Undirected graph of driving lanes and connectors: nodes are merged lane ends."""
    global _graph_cache
    if _graph_cache:
        return _graph_cache
    rows = [r for r in _roads()[0] if r["t"] == "Driving" and len(r["p"]) > 1]
    nodes, grid = [], {}

    def node(p):
        cx, cy = int(p[0] // 4), int(p[1] // 4)
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for n in grid.get((i, j), ()):
                    q = nodes[n]
                    if abs(q[0] - p[0]) < 1.2 and abs(q[1] - p[1]) < 1.2 and abs(q[2] - p[2]) < 2:
                        return n
        nodes.append(p)
        grid.setdefault((cx, cy), []).append(len(nodes) - 1)
        return len(nodes) - 1

    edges, out, same = [], {}, {}       # edge: (from, to, points, seconds, first heading, last heading)

    def add(a, b, pts):
        h = _headings(pts)
        length = sum(math.dist(p[:2], q[:2]) for p, q in zip(pts, pts[1:]))
        inside = _turn_cost(min(2.6, _angle(h[0], h[-1])))
        for u, v, p, hh in ((a, b, pts, h), (b, a, pts[::-1], [(q + math.pi) % (2 * math.pi) for q in h[::-1]])):
            out.setdefault(u, []).append(len(edges))
            edges.append((u, v, p, length / SPEED + inside, hh[0] if length > 4 else None, hh[-1] if length > 4 else None))

    lanes = {r["id"]: r for r in rows if r["k"] == "lane"}
    for r in rows:
        a, b = node(r["p"][0]), node(r["p"][-1])
        # a junction names the lanes it joins; join them even where the curves stop a few metres apart
        for end, other, mine in zip(r["ends"], (-1, 0), (0, -1)):
            lane = lanes.get(end)
            if lane and math.dist(lane["p"][other][:2], r["p"][mine][:2]) < 8:
                u, v = node(lane["p"][other]), (a if mine == 0 else b)
                if u != v:
                    add(u, v, [lane["p"][other], r["p"][mine]])
        add(a, b, r["p"])
        if r["k"] == "lane":
            same.setdefault(r["r"], set()).update((a, b))
    for ends in same.values():          # changing lanes at either end of a road
        ends = sorted(ends)
        for i, a in enumerate(ends):
            for b in ends[i + 1:]:
                d = math.dist(nodes[a][:2], nodes[b][:2])
                if d < 14 and abs(nodes[a][2] - nodes[b][2]) < 2:
                    for u, v in ((a, b), (b, a)):
                        out.setdefault(u, []).append(len(edges))
                        edges.append((u, v, [nodes[u], nodes[v]], d / SPEED + 0.5, None, None))
    group = list(range(len(nodes)))     # which nodes are connected already

    def top(n):
        while group[n] != n:
            group[n] = group[group[n]]
            n = group[n]
        return n

    for u, v, *_ in edges:
        group[top(u)] = top(v)
    close = {}
    for n, p in enumerate(nodes):
        close.setdefault((int(p[0] // 10), int(p[1] // 10)), []).append(n)
    for n, p in enumerate(nodes):       # separate pieces that all but touch
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for m in close.get((int(p[0] // 10) + i, int(p[1] // 10) + j), ()):
                    q = nodes[m]
                    d = math.dist(p[:2], q[:2])
                    if d < 10 and abs(p[2] - q[2]) < 1.5 and top(n) != top(m):
                        group[top(n)] = top(m)
                        for u, v in ((n, m), (m, n)):
                            out.setdefault(u, []).append(len(edges))
                            edges.append((u, v, [nodes[u], nodes[v]], d / SPEED + 1.0, None, None))
    spots = {}
    for i, e in enumerate(edges):
        if e[4] is not None and i % 2 == 0:
            for j, (x, y, _) in enumerate(e[2]):
                spots.setdefault((int(x // 32), int(y // 32)), []).append((x, y, i, j))
    _graph_cache = nodes, edges, out, spots
    return _graph_cache


def _near_edges(x, y, spots, most=4):
    """Closest point of the closest few driving edges: [(distance, edge, index)]."""
    best = {}
    for r in (1, 3, 8):
        for i in range(int(x // 32) - r, int(x // 32) + r + 1):
            for j in range(int(y // 32) - r, int(y // 32) + r + 1):
                for px, py, e, k in spots.get((i, j), ()):
                    d = math.hypot(px - x, py - y)
                    if e not in best or d < best[e][0]:
                        best[e] = (d, e, k)
        if best:
            break
    found = sorted(best.values())
    return [c for c in found if c[0] < found[0][0] + 8][:most]


def fastest(start_xy, goal_xy, heading=None):
    """Quickest way over the lane graph, one-way rules ignored, turns penalised. [] if unreachable."""
    nodes, edges, out, spots = _graph()
    starts, goals = _near_edges(*start_xy, spots), _near_edges(*goal_xy, spots)
    if not starts or not goals:
        return []
    ends = {}           # node -> [(seconds left, points)]
    for d, e, k in goals:
        a, b, p = edges[e][:3]
        for n, part in ((a, p[:k + 1]), (b, p[k:][::-1])):
            length = sum(math.dist(u[:2], v[:2]) for u, v in zip(part, part[1:]))
            ends.setdefault(n, []).append((length / SPEED + d / 8, part))
    queue, cost, came, head = [], {}, {}, {}
    count = 0
    for d, e, k in starts:
        for i in (e, e ^ 1):                        # both directions along the edge we are on
            a, b, p = edges[i][:3]
            at = k if i == e else len(p) - 1 - k
            part = p[at:]
            h = _headings(part if len(part) > 1 else p)
            length = sum(math.dist(u[:2], v[:2]) for u, v in zip(part, part[1:]))
            c = length / SPEED + d / 8 + (0.0 if heading is None else _turn_cost(_angle(heading, h[0])))
            if c < cost.get(i, 1e18):
                cost[i], came[i], head[i] = c, (None, part), h[-1]
                count += 1
                heapq.heappush(queue, (c, count, i))
    best, finish = 1e18, None
    while queue:
        c, _, i = heapq.heappop(queue)
        if c >= best:
            break
        if c > cost[i]:
            continue
        n = edges[i][1]
        for left, part in ends.get(n, ()):
            turn = _turn_cost(_angle(head[i], _headings(part)[0])) if len(part) > 1 else 0.0
            if c + left + turn < best:
                best, finish = c + left + turn, (i, part)
        for j in out.get(n, ()):
            if j == i ^ 1:
                continue
            _, _, _, sec, first, last = edges[j]
            new = c + sec + (0.0 if first is None else _turn_cost(_angle(head[i], first)))
            if new < cost.get(j, 1e18):
                cost[j], came[j], head[j] = new, (i, None), head[i] if last is None else last
                count += 1
                heapq.heappush(queue, (new, count, j))
    if not finish:
        return []
    i, tail = finish
    parts = [tail]
    while i is not None:
        prev, part = came[i]
        parts.append(edges[i][2] if part is None else part)
        i = prev
    path = []
    for part in parts[::-1]:
        for x, y, _ in part:
            if not path or math.dist(path[-1], (x, y)) > 0.3:
                path.append((x, y))
    return path


# ---------------------------------------------------------------- walls: geometry

def _hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts
    half = []
    for seq in (pts, pts[::-1]):
        h = []
        for p in seq:
            while len(h) > 1 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1]) -
                                  (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) <= 0:
                h.pop()
            h.append(p)
        half += h[:-1]
    return half


def _cover(hull):
    """Circles (x, y, r) over a convex footprint: a row for narrow shapes, the rim for wide ones."""
    if len(hull) < 2:
        return [(hull[0][0], hull[0][1], 0.1)] if hull else []
    best = None
    for (ax, ay), (bx, by) in zip(hull, hull[1:] + hull[:1]):
        ux, uy = _unit(bx - ax, by - ay)
        u = [x * ux + y * uy for x, y in hull]
        v = [y * ux - x * uy for x, y in hull]
        du, dv = max(u) - min(u), max(v) - min(v)
        area = du * max(dv, 0.01)
        if best is None or area < best[0]:
            best = (area, ux, uy, min(u), max(u), min(v), max(v))
    _, ux, uy, u0, u1, v0, v1 = best
    if u1 - u0 < v1 - v0:                       # make u the long side
        ux, uy, u0, u1, v0, v1 = -uy, ux, v0, v1, -u1, -u0
    long, wide = u1 - u0, v1 - v0
    out = []
    if wide <= 2.4:
        step = min(max(wide, 0.6), 0.7)
        n = max(1, math.ceil(long / step - 0.05))
        d = long / n
        r = max(0.08, math.hypot(d / 2, wide / 2))
        if n == 1:
            r = max(0.08, min(r, 0.6 * max(long, wide)))
        v = (v0 + v1) / 2
        for i in range(n):
            u = u0 + d * (i + 0.5)
            out.append((u * ux - v * uy, u * uy + v * ux, r))
        return out
    cx = sum(p[0] for p in hull) / len(hull)
    cy = sum(p[1] for p in hull) / len(hull)
    for (ax, ay), (bx, by) in zip(hull, hull[1:] + hull[:1]):
        length = math.hypot(bx - ax, by - ay)
        ux, uy = _unit(bx - ax, by - ay)
        nx, ny = -uy, ux
        if (cx - ax) * nx + (cy - ay) * ny < 0:
            nx, ny = -nx, -ny
        n = max(1, math.ceil(length / 0.9))
        for i in range(n):
            q = (i + 0.5) / n
            out.append((ax + (bx - ax) * q + nx * 0.35, ay + (by - ay) * q + ny * 0.35, 0.6))
    return out


def _clip_z(pts, lo, hi):
    """xy of the part of a convex point set between two heights."""
    keep = [(p[0], p[1]) for p in pts if lo <= p[2] <= hi]
    for level in (lo, hi):
        under = [p for p in pts if p[2] < level]
        over = [p for p in pts if p[2] > level]
        for a in under:
            for b in over:
                q = (level - a[2]) / (b[2] - a[2])
                keep.append((a[0] + (b[0] - a[0]) * q, a[1] + (b[1] - a[1]) * q))
    return keep


def _matrix(qx, qy, qz, qw):
    return ((1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)),
            (2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)),
            (2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)))


def _place(pts, m, scale, move):
    (a, b, c), (d, e, f), (g, h, i) = m
    sx, sy, sz = scale
    tx, ty, tz = move
    out = []
    for x, y, z in pts:
        x, y, z = x * sx, y * sy, z * sz
        out.append((a * x + b * y + c * z + tx, d * x + e * y + f * z + ty, g * x + h * y + i * z + tz))
    return out


def _rotator(pitch, yaw, roll):
    sp, cp = math.sin(math.radians(pitch)), math.cos(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    sr, cr = math.sin(math.radians(roll)), math.cos(math.radians(roll))
    return ((cp * cy, sr * sp * cy - cr * sy, -(cr * sp * cy + sr * sy)),
            (cp * sy, sr * sp * sy + cr * cy, cy * sr - cr * sp * sy),
            (sp, -sr * cp, cr * cp))


def _extremes(pts):
    """The farthest points of a set in eight directions."""
    if len(pts) <= 8:
        return pts
    return list({max(pts, key=lambda q: q[0] * c + q[1] * s) for c, s in
                 ((1, 0), (.7, .7), (0, 1), (-.7, .7), (-1, 0), (-.7, -.7), (0, -1), (.7, -.7))})


# ---------------------------------------------------------------- walls: reading the game

# Meshes a car can be nowhere near hurting, by name (lower case): ground, road, wires, grass, litter, scenery
# on the horizon, people and parts of them.
NOT_WALLS = ("sidewalk", "speedbump", "glassshards", "catenary_wires", "tunnel_lamp", "decorative_water",
             "s_road_", "generated_roads", "crubs", "curb", "kerb", "decal", "roadmesh", "pavement", "grass",
             "leaves", "dactylis", "aperaspica", "carex", "vicia", "lobelia", "gazania", "fragaria", "hair_s_",
             "s_vat_", "seamesh", "seashore", "generated_horizon", "hlod", "mockup", "cliff", "sky_", "s_bottle", "s_can_",
             "s_cup", "foodbox")
# Looks only: not guessed from their outline when they have nothing solid (walls behind them do that job).
BUILDING = re.compile(r"facade|_f\d|_fa_|floor\d|roof|window|balcon|corner|stretch|building|hospital|museu|"
                      r"parlament|institut|sagrada|chimney|door|antenna|wall_filler|^plane$|^cube$|^sphere$")
NOT_THINGS = ("Marker", "Task", "Trigger", "Penalty", "Sky", "Volume", "Audio", "LODActor", "PlaceOfInterest",
              "Collider", "CarWash")
MESHES = ("StaticMeshComponent", "InstancedStaticMeshComponent", "HierarchicalInstancedStaticMeshComponent",
          "FoliageInstancedStaticMeshComponent", "SplineMeshComponent")
PARKED_ROW, MOVABLE_ROW = 1, 2


class _Reader:
    def __init__(self, game):
        from finder import Finder
        from game import GameLost
        self.g, self.lost = game, GameLost
        self.f = Finder(game, GameLost)
        self.setups, self.floors = {}, {}
        self.mine, self.channel, self.car_resp = 0, CAR_CHANNEL, bytes([2] * 32)
        self.look()

    def look(self):
        found = self.f.player()                     # none while the map is open: the defaults stand
        self.world = self.f.world
        if found:
            b = self.g.raw(found[0][1], 0x360)
            self.mine, self.channel, self.car_resp = found[0][0], b[0x2E6], b[0x340:0x360]

    def array(self, addr, size, most=2000000):
        p, n, cap = self.g.get(addr, "Qii")
        if not p or not 0 < n <= cap or n > most:
            return b"", 0
        return self.g.raw(p, size * n), n

    def simple(self, setup, solid):
        """The simple collision shapes of a BodySetup as point sets (local cm). `solid`: only the ones that collide."""
        g, agg, out = self.g, setup + 0x48, []
        ring = [(math.cos(k * math.pi / 4), math.sin(k * math.pi / 4)) for k in range(8)]

        def elements(at, size):
            data, n = self.array(at, size, 512)
            for i in range(n):
                e = data[size * i:size * (i + 1)]
                if not solid or e[0x19] in (2, 3):
                    yield e

        for e in elements(agg + 0x30, 176):                 # convex hulls
            p, num = struct.unpack_from("<Qi", e, 0x30)
            if p and 0 < num <= 4000:
                q = struct.unpack_from("<4f3f f3f", e, 0x70)
                out.append(_place(struct.iter_unpack("<3f", g.raw(p, 12 * num)), _matrix(*q[:4]), q[8:11], q[4:7]))
        for e in elements(agg + 0x10, 88):                  # boxes
            cx, cy, cz, pitch, yaw, roll, x, y, z = struct.unpack_from("<9f", e, 0x30)
            v = [(i * x / 2, j * y / 2, k * z / 2) for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)]
            out.append(_place(v, _rotator(pitch, yaw, roll), (1, 1, 1), (cx, cy, cz)))
        for e in elements(agg + 0x20, 80):                  # capsules
            cx, cy, cz, pitch, yaw, roll, r, length = struct.unpack_from("<8f", e, 0x30)
            h = length / 2
            v = [(c * r, s * r, z) for c, s in ring for z in (-h, h)] + [(0, 0, -h - r), (0, 0, h + r)]
            out.append(_place(v, _rotator(pitch, yaw, roll), (1, 1, 1), (cx, cy, cz)))
        for e in elements(agg, 64):                         # spheres
            cx, cy, cz, r = struct.unpack_from("<4f", e, 0x30)
            out.append([(cx + c * r, cy + s * r, cz) for c, s in ring] + [(cx, cy, cz - r), (cx, cy, cz + r)])
        return out

    def triangles(self, setup):
        data, n = self.array(setup + 0x38, 8, 64)
        verts, tris = [], []
        for (tm,) in struct.iter_unpack("<Q", data):
            nv, nt, vp, tp = self.g.get(tm + 0x20, "IIQQ")
            if not (0 < nv < 400000 and 0 < nt < 600000):
                continue
            base = len(verts)
            verts += struct.iter_unpack("<3f", self.g.raw(vp, 12 * nv))
            fmt, size = ("<3H", 6) if nv <= 0xFFFF else ("<3I", 12)
            tris += [(a + base, b + base, c + base) for a, b, c in struct.iter_unpack(fmt, self.g.raw(tp, size * nt))
                     if a < nv and b < nv and c < nv]
        return (verts, tris) if tris else None

    def geometry(self, sm, setup, solid, name, spline):
        """dict(hulls, mesh, low, high) for one mesh, or None. A car's body hits the simple shapes, or the
        triangles when the mesh says so. A thing with neither, or with collision off, is still a thing
        one sees: its simple shapes, else its triangles' outline, else its box."""
        key = None if spline else (sm, self.g.get(sm + 0x18, "Q"), solid)
        if key in self.setups:
            return self.setups[key]
        hulls, mesh = [], None
        complex_ = setup and self.g.get(setup + 0x31, "B") == 3
        if solid and complex_:
            mesh = self.triangles(setup)
        elif setup:
            hulls = self.simple(setup, solid)
        ext = self.g.get(sm + 0x110, "6f")
        if not hulls and not mesh and not spline and not BUILDING.search(name) and max(ext[3:5]) <= 900:
            tri = self.triangles(setup) if setup else None
            if tri:
                hulls = [tri[0]]
            else:
                hulls = [[(ext[0] + i * ext[3], ext[1] + j * ext[4], ext[2] + k * ext[5])
                          for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)]]
        got = None
        if hulls or mesh:
            zs = [p[2] for p in (mesh[0] if mesh else [q for h in hulls for q in h])]
            got = dict(hulls=hulls, mesh=mesh, low=min(zs), high=max(zs), cache={}, solid=solid,
                       shell="building_outline" in name)
        if key:
            self.setups[key] = got
        return got

    def components(self, actor):
        data, n = self.array(actor + 0x1A0, 16, 20000)
        for i in range(n):
            c = struct.unpack_from("<Q", data, 16 * i)[0]
            if c > 0x10000:
                yield c

    def things(self, a):
        """The solid or visible things of one actor: dicts of component, name, geometry, placement."""
        g, f = self.g, self.f
        if a == self.mine:
            return
        cls = f.class_name(a)
        if "FGear" in cls or f.kind(a) in ("car", "person") or "Human" in cls or "WalkingPeople" in cls \
                or "Pedestrian_" in cls and "Signal" not in cls:
            return
        flags = g.raw(a + 0x58, 5)
        hidden, collides = flags[0] >> 5 & 1, flags[4] >> 3 & 1
        if hidden and not collides:                             # hidden but solid still stops a car
            return
        for c in self.components(a):
            kind = f.class_name(c)
            if kind == "SkeletalMeshComponent" and cls.startswith("BP_Accident"):
                yield self.standing(a, c, cls, g.raw(c, 0x1F0))
                continue
            if kind not in MESHES:
                continue
            b = g.raw(c, 0x4F0)
            seen = not hidden and b[0x14C] >> 5 & 1 and not b[0x14D] >> 2 & 1
            sm = struct.unpack_from("<Q", b, 0x488)[0]
            if not sm:
                continue
            name = f.name(sm).lower()
            if any(w in name for w in NOT_WALLS):
                continue
            ot = b[0x2E6]
            solid = bool(collides and b[0x2E8] in (2, 3) and b[0x340 + self.channel] == 2
                         and (ot >= 32 or self.car_resp[ot] == 2))
            if not seen and (not solid or any(w in cls for w in NOT_THINGS)):
                continue        # unseen things count only when solid: building outlines, play-area walls
            if not seen and "facade" in name:                    # leftover house fronts; traffic drives through them
                continue
            if not solid and (any(w in cls for w in NOT_THINGS) or any(w in kind for w in NOT_THINGS)):
                continue
            spline = "SplineMesh" in kind
            setup = g.get(c + 0x560, "Q") if spline else g.get(sm + 0xA8, "Q")
            if solid and setup:                                 # solid to the car, but no shape to hit
                if g.get(setup + 0x31, "B") != 3 and not any(g.get(setup + 0x48 + 16 * j + 8, "i") for j in range(4)):
                    solid = False
            geom = self.geometry(sm, setup, solid, name, spline)
            if not geom:
                continue
            yield dict(comp=c, actor=a, cls=cls, name=name, geom=geom, head=b[0x10:0x28], instanced="Instanced" in kind,
                       move="Instanced" not in kind and not spline and (b[0x14F] == 2 or b[0x2D8] & 1),
                       parked=name.startswith(PARKED), xform=b[0x1C0:0x1F0], solid=solid, seen=bool(seen))

    def standing(self, a, c, cls, b):
        """Someone standing at an accident: part of the scene, not one of the walking people."""
        box = [(i, j, k) for i in (-35, 35) for j in (-35, 35) for k in (0, 180)]
        return dict(comp=c, actor=a, cls=cls, name="accident_person", instanced=False, move=True, parked=False, solid=True,
                    geom=dict(hulls=[box], mesh=None, low=0, high=180, cache={}, solid=True), head=b[0x10:0x28],
                    xform=b[0x1C0:0x1F0], seen=bool(b[0x14C] >> 5 & 1))

    def places(self, thing):
        """(3x3, translation) from mesh cm to world cm: one, or one for each instance."""
        t = struct.unpack("<12f", thing["xform"])
        m, move, (sx, sy, sz) = _matrix(*t[:4]), t[4:7], t[8:11]
        base = [(r[0] * sx, r[1] * sy, r[2] * sz) for r in m]
        if not thing["instanced"]:
            yield base, move
            return
        data, n = self.array(thing["comp"] + 0x4E0, 64, 200000)
        for i in range(n):
            q = struct.unpack_from("<16f", data, 64 * i)
            yield ([(u * q[0] + v * q[1] + w * q[2], u * q[4] + v * q[5] + w * q[6], u * q[8] + v * q[9] + w * q[10])
                    for u, v, w in base],
                   tuple(u * q[12] + v * q[13] + w * q[14] + o for (u, v, w), o in zip(base, move)))

    def floor(self, x, y, z0, half):
        """Ground level under a thing whose base is at z0 (m)."""
        key = int(x // 6), int(y // 6), int(z0 // 1)
        near = self.floors.get(key, 0)
        if near == 0:
            near = self.floors[key] = ground(x, y, z0)
        if not near or near[1] >= 15 + half:
            return z0
        return z0 if near[1] > 3 and near[0] - 1.2 <= z0 < near[0] else near[0]   # lower ground beside the road

    def circles(self, geom, place):
        """[(x, y, r, floor)] of one placed thing."""
        a, (tx, ty, tz) = place
        big = max(abs(v) for r in a for v in r) or 1.0
        if not abs(tx) < 1e7 or not abs(ty) < 1e7:
            return []
        upright = max(abs(a[0][2]), abs(a[1][2]), abs(a[2][0]), abs(a[2][1])) < 0.05 * big and a[2][2] > 0
        sx = math.hypot(a[0][0], a[1][0])
        if upright and sx > 1e-6:
            sy = (a[0][0] * a[1][1] - a[0][1] * a[1][0]) / sx
            sz = a[2][2]
            cy, syaw = a[0][0] / sx, a[1][0] / sx
            z0 = (tz + sz * geom["low"]) / 100
            floor = self.floor(tx / 100, ty / 100, z0, 0)
            rel = round((floor - tz / 100) * 10)
            key = round(sx, 2), round(sy, 2), round(sz, 2), rel
            local = geom["cache"].get(key)
            if local is None:
                local = geom["cache"][key] = self.footprint(
                    geom, lambda pts: [(x * sx / 100, y * sy / 100, z * sz / 100) for x, y, z in pts], rel / 10)
                if len(geom["cache"]) > 4000:
                    geom["cache"].clear()
                    geom["cache"][key] = local
            x0, y0 = tx / 100, ty / 100
            return self.follow([(x0 + x * cy - y * syaw, y0 + x * syaw + y * cy, r, floor) for x, y, r in local],
                               (geom["high"] - geom["low"]) * sz / 100)

        def world(pts):
            return [((r0 * x + r1 * y + r2 * z + tx) / 100, (s0 * x + s1 * y + s2 * z + ty) / 100,
                     (t0 * x + t1 * y + t2 * z + tz) / 100)
                    for (r0, r1, r2), (s0, s1, s2), (t0, t1, t2) in (a,) for x, y, z in pts]

        low = min(p[2] for p in world(geom["mesh"][0] if geom["mesh"] else [q for h in geom["hulls"] for q in h]))
        floor = self.floor(tx / 100, ty / 100, low, 10)
        return [(x, y, r, floor) for x, y, r in self.footprint(geom, world, floor)]

    def follow(self, out, tall):
        """A long, high wall crosses hills: each circle gets the road height beside it, or walls_near()
        would take its far end for another deck."""
        if tall < 8 or len(out) < 20:
            return out
        for i, (x, y, r, floor) in enumerate(out):
            near = ground(x, y, floor, 1)
            if near and near[1] < 20 and abs(near[0] - floor) < tall / 2:
                out[i] = x, y, r, near[0]
        return out

    def footprint(self, geom, place, floor):
        """Circles of what rises between the ground and the car's roof. `place` maps mesh points to metres."""
        out = []
        if (geom["high"] - geom["low"]) <= 0:
            return out
        lo, hi = floor + 0.05, floor + HIGH
        for shape in geom["hulls"]:
            p = place(shape)
            xs, ys, zs = [q[0] for q in p], [q[1] for q in p], [q[2] for q in p]
            z0, z1 = min(zs), max(zs)
            wide, flat = max(max(xs) - min(xs), max(ys) - min(ys)), min(max(xs) - min(xs), max(ys) - min(ys))
            if z1 <= floor + LOW or z0 >= hi or z1 - z0 < 0.08 or wide > (1500 if geom["solid"] else 30):
                continue
            if z1 - z0 < 0.35 and flat > 1.2 and z1 < floor + 0.2:     # flush with the ground
                continue
            if wide < 0.25 and z1 - z0 < 0.2:
                continue
            if lo <= z0 and z1 <= hi:
                xy = [(q[0], q[1]) for q in p]
            elif len(p) > 40:       # many points: those at our height, and where the outline crosses it
                ends = _extremes([q for q in p if q[2] < lo]) + _extremes([q for q in p if q[2] > hi])
                xy = [(q[0], q[1]) for q in p if lo <= q[2] <= hi] + _clip_z(ends, lo, hi)
            else:
                xy = _clip_z(p, lo, hi)
            if xy:
                out += _cover(_hull(xy))
        if geom["mesh"]:
            verts, tris = geom["mesh"]
            p = place(verts)
            dots = {}
            # building outlines are long closed shells, thousands of them: coarser circles keep the list short
            gap, fat = (1.0, 0.55) if geom.get("shell") else (0.5, 0.35)
            for i, j, k in tris:
                a, b, c = p[i], p[j], p[k]
                if max(a[2], b[2], c[2]) <= floor + LOW or min(a[2], b[2], c[2]) >= hi:
                    continue
                ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                size = math.sqrt(nx * nx + ny * ny + nz * nz)
                if size < 1e-4 or abs(nz) > 0.7 * size:                 # ground, ramps, roofs
                    continue
                xy = _clip_z((a, b, c), floor + LOW, hi)
                if len(xy) < 2:
                    continue
                s, e = max(((s, e) for s in xy for e in xy), key=lambda q: math.dist(*q))
                n = max(1, math.ceil(math.dist(s, e) / gap))
                for t in range(n + 1):
                    x, y = s[0] + (e[0] - s[0]) * t / n, s[1] + (e[1] - s[1]) * t / n
                    dots[(round(x / gap), round(y / gap))] = (x, y, fat)
            out += dots.values()
        return out

    def levels(self):
        """[(name, address, is the persistent one)] of the levels that are loaded and shown."""
        home = self.g.get(self.world + 0x30, "Q")
        out = []
        for lv in self.f.pointers(self.world + 0x138, 4000):
            if lv and (lv == home or self.g.get(lv + 0x1F4, "B") >> 5 & 1):
                outer = self.g.get(lv + 0x20, "Q")
                top = self.g.get(outer + 0x20, "Q") or outer
                num = self.g.get(top + 0x1C, "I")       # "Barcelona_35Assets_2" is "Barcelona_35Assets" and number 2 + 1
                name = self.f.name(top) + (f"_{num - 1}" if num else "")
                out.append((re.sub(r"\W+", "-", name.replace("/Game/Carpool/Maps/", "")), lv, lv == home))
        return out


# ---------------------------------------------------------------- walls: the store and the grid

_grid = {}              # cell: [circles (x, y, r), rows (x, y, r, floor, name), lowest floor, highest floor]
_in_grid = set()        # levels whose rows are in the grid
_fine = {}              # 1 m squares, to leave out circles that lie inside another
_parked = True
_session = None         # filled by build(): what this process has read from the running game
_props_used = False     # once props_near() is called, walls_near() leaves the movable things to it
_READ = (UnicodeError, struct.error, ValueError, OverflowError)


def _file(level):
    return os.path.join(HERE, f"scenery_w_{level}.json")


def _files():
    return [n[10:-5] for n in os.listdir(HERE) if n.startswith("scenery_w_") and n.endswith(".json")]


# things that may really stand in a lane: they always count
PROPS = ("car", "sedan", "suv", "hatchback", "truck", "van", "accident", "person", "barric", "barrier", "forklift", "pallet",
         "rubble", "concrete", "cone", "scooter", "bike", "trash", "bin", "box", "bag", "chair", "table", "container", "sign")
# parts of the street and of buildings: never a wall in or right beside a lane
STREET = ("overpass", "tunnel", "viaduct", "bridge", "ronda", "asphalt", "road", "roundabout", "rails", "spline", "cube", "ramp",
          "playarea", "facade", "floor", "building", "front", "arch", "passage", "platform", "_base", "escolaport", "institut")
WALLS = ("wall", "fence", "stair", "pillar", "railing")
_lanes = None


def lane_spots():
    """Whole metres on the centre lines of all car lanes, kept in a file."""
    global _lanes
    if _lanes is None:
        import marshal
        path = os.path.join(HERE, "lane_spots.bin")
        try:
            with open(path, "rb") as fh:
                _lanes = set(marshal.load(fh))
        except (OSError, ValueError, EOFError, TypeError):
            _lanes = set()
            for road in roads():
                if road["type"] == "Driving":
                    p = [q[:2] for q in road["points"]]
                    for (ax, ay), (bx, by) in zip(p, p[1:]):
                        n = max(1, int(math.dist((ax, ay), (bx, by))))
                        _lanes.update((round(ax + (bx - ax) * k / n), round(ay + (by - ay) * k / n)) for k in range(n))
            with open(path, "wb") as fh:
                marshal.dump(list(_lanes), fh)
    return _lanes


_BESIDE = [(a, b) for a in range(-2, 3) for b in range(-2, 3) if a * a + b * b <= 5]


def _clear_streets(rows):
    """What traffic drives through or over is no wall, whatever its shape says: road decks, tunnels, arches,
    and walls of a street below or above. With a wrong piece goes what is left of it 8 m around."""
    busy, lanes, out, wrong = driven(), lane_spots(), [], {}
    for row in rows:
        x, y, r, _, name = row
        if not any(w in name for w in PROPS) or "spline" in name or "wall" in name:
            i, j, m = round(x), round(y), (r + 0.45) ** 2
            # a street piece within 1.9 m of a lane centre, a wall or fence within 1.2 m
            near = 1.5 if any(w in name for w in WALLS) and "splinetool" in name or "pillar" in name else 3.6 if any(
                w in name for w in STREET) else 1.5 if any(w in name for w in WALLS) else 0.0
            if any((i + a, j + b) in busy and (i + a - x) ** 2 + (j + b - y) ** 2 < m for a, b in _BESIDE) or near and any(
                    (i + a, j + b) in lanes and (i + a - x) ** 2 + (j + b - y) ** 2 < near for a, b in _BESIDE):
                if near:
                    wrong.setdefault(name, {}).setdefault((int(x // 8), int(y // 8)), []).append((x, y))
                continue
        out.append(row)
    if not wrong:
        return out

    def beside(row):
        spots = wrong.get(row[4])
        if not spots:
            return False
        a, b = int(row[0] // 8), int(row[1] // 8)
        return any((x - row[0]) ** 2 + (y - row[1]) ** 2 < 64
                   for u in (a - 1, a, a + 1) for v in (b - 1, b, b + 1) for x, y in spots.get((u, v), ()))
    return [q for q in out if not beside(q)]

def _add(rows):
    """rows of (x, y, r, floor, name)"""
    rows = _clear_streets([tuple(q) for q in rows])
    for row in sorted(rows, key=lambda q: -q[2]):
        x, y, r, floor, _ = row
        i, j = int(x // 1), int(y // 1)
        if any(math.hypot(x - a, y - b) + r <= c + 0.12 and abs(floor - d) < 1.5
               for u in (i - 1, i, i + 1) for v in (j - 1, j, j + 1) for a, b, c, d in _fine.get((u, v), ())):
            continue
        _fine.setdefault((i, j), []).append((x, y, r, floor))
        key = int(x // CELL), int(y // CELL)
        cell = _grid.get(key)
        if cell is None:
            cell = _grid[key] = [[], [], floor, floor]
        cell[0].append((x, y, r))
        cell[1].append(row)
        cell[2], cell[3] = min(cell[2], floor), max(cell[3], floor)


def _add_file(level, movable):
    try:
        with open(_file(level)) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False
    names = d["names"]
    _add((x, y, r, g, names[n]) for x, y, r, g, n, flag in d["rows"]
         if (_parked or not flag & PARKED_ROW) and (movable or not flag & MOVABLE_ROW))
    _in_grid.add(level)
    return True


def load(parked=True):
    """Put every stored level in the grid. walls_near() does it itself in a process that never calls build()."""
    global _parked
    _parked = parked
    _grid.clear()
    _fine.clear()
    _in_grid.clear()
    for level in _files():
        _add_file(level, _session is None)
    _add_old(set(_files()))


def _add_old(have):
    """Levels seen only by the first version of this file: better than nothing where there is no new one."""
    try:
        with open(os.path.join(HERE, "scenery_walls.json")) as f:
            old = json.load(f)
    except (OSError, ValueError):
        return
    for level, rows in old.items():
        if re.sub(r"\W+", "-", level.replace("/Game/Carpool/Maps/", "")) not in have:
            _add((x, y, r, g, "?") for x, y, r, g, *car in rows if _parked or not car)


def _rows(r, thing, places=None):
    """The circles of one thing (or of some of its instances), ready for the grid."""
    out = []
    for place in r.places(thing) if places is None else places:
        for x, y, rad, floor in r.circles(thing["geom"], place):
            out.append((round(x, 2), round(y, 2), round(rad, 2), round(floor, 1), thing["name"]))
        if len(out) > 60000:
            break
    return out


class _Session:
    def __init__(self, reader):
        self.r = reader
        self.seen = {}              # level address: (name, actors already looked at)
        self.queue = []             # levels being read: dict(name, at, actors, rows or None, home)
        self.live = {}              # component: movable thing with its circles
        self.late = []              # (level address, actor) that appeared after their level was read
        self.turn = 0
        self.refreshed = 0.0
        self.verified = set()       # level names read by this process
        self.watched = set()        # levels whose actors are spawned, hidden and moved while we drive
        self.ring, self.sigs = [], {}

    def keep(self, thing):
        thing["rows"] = _rows(self.r, thing)
        if thing["rows"]:
            x, y = thing["rows"][0][:2]
        else:
            t = struct.unpack("<12f", thing["xform"])
            x, y = t[4] / 100, t[5] / 100
        thing["at"] = x, y
        self.live[thing["comp"]] = thing

    def start(self, x, y):
        """Note new levels and new actors."""
        r = self.r
        levels = r.levels()
        here = {lv: name for name, lv, _ in levels}
        for lv in [lv for lv in self.seen if here.get(lv) != self.seen[lv][0]]:     # gone, or another at its address
            del self.seen[lv]
            self.watched.discard(lv)
            self.queue = [q for q in self.queue if q["at"] != lv]
            self.live = {c: t for c, t in self.live.items() if t.get("level") != lv}
        for name, lv, home in levels:
            actors = [a for a in r.f.pointers(lv + 0x98) if a > 0x10000]
            known = self.seen.get(lv)
            if known is None:
                self.seen[lv] = name, set(actors)
                changing = home or "Restrict" in name
                if changing:
                    self.watched.add(lv)
                stored = not changing and (name in _in_grid or os.path.exists(_file(name)))
                if stored and name not in _in_grid:
                    _add_file(name, False)
                # a stored file may be old or half read: use it at once, and read the level again afterwards
                again = stored and name not in self.verified
                nearest = 1e18
                if x is not None:                       # nearest first: what we are about to reach
                    def far(a):
                        try:
                            root = r.g.get(a + 0x130, "Q")
                            px, py = r.g.get(root + 0x1D0, "2f") if root else (0.0, 0.0)
                        except r.lost:
                            return 1e18
                        return 0.0 if abs(px) + abs(py) < 1 else (px / 100 - x) ** 2 + (py / 100 - y) ** 2
                    spots = {a: far(a) for a in actors}
                    actors.sort(key=spots.get)
                    nearest = min((d for d in spots.values() if d > 0), default=1e18)
                self.queue.append(dict(name=name, at=lv, actors=actors, next=0, order=(bool(again), not home, nearest),
                                       rows=None if stored and not again else [], home=home, errors=0))
                self.queue.sort(key=lambda q: ("work" not in q, q["order"]))
            else:
                new = [a for a in actors if a not in known[1]]
                if new:
                    known[1].update(new)
                    self.late += [(lv, a) for a in new]
                    if lv in self.watched:
                        self.sigs.update(dict.fromkeys(new))     # None: look again once it has settled

    def signature(self, a):
        """What changes when a pooled or half-built actor becomes a real thing."""
        r = self.r
        b = r.g.raw(a + 0x58, 5)
        root = r.g.get(a + 0x130, "Q")
        return (b[0] >> 5 & 1, b[4] >> 3 & 1, r.g.get(a + 0x18, "Q"), r.g.get(a + 0x1A8, "i"),
                r.g.raw(root + 0x1D0, 12) if root else b"")

    def watch(self, most=350):
        """A few actors of the watched levels: whoever changed or left is taken out and read again."""
        r, changed = self.r, set()
        if not self.ring:
            for lv in self.watched:
                known = self.seen.get(lv)
                if known:
                    gone = known[1] - set(r.f.pointers(lv + 0x98))
                    known[1].difference_update(gone)
                    changed |= gone
                    self.ring += [(lv, a) for a in known[1]]
        again = []
        for _ in range(min(most, len(self.ring))):
            lv, a = self.ring.pop()
            try:
                if r.f.kind(a) in ("car", "person") or "FGear" in r.f.class_name(a):
                    continue                    # they drive and walk: finder.py has them
                new = self.signature(a)
            except (r.lost, *_READ):
                changed.add(a)
                continue
            old = self.sigs.get(a, 0)
            self.sigs[a] = new
            if old != 0 and old != new:
                changed.add(a)
                again.append((lv, a))
        if changed:
            self.live = {c: t for c, t in self.live.items() if t["actor"] not in changed}
            self.late += again

    def read_late(self, until):
        while self.late and time.perf_counter() < until:
            lv, a = self.late.pop()
            try:
                for thing in self.r.things(a):
                    thing["level"] = lv
                    if thing["instanced"]:
                        _add(_rows(self.r, thing))
                    else:
                        self.keep(thing)
            except (self.r.lost, *_READ):
                pass

    def work(self, job):
        """Read one level, pausing after each thing or few hundred instances. Yields circles added."""
        r = self.r
        for a in job["actors"]:
            job["next"] += 1
            try:
                for thing in r.things(a):
                    thing["level"] = job["at"]
                    if thing["move"] or job["at"] in self.watched and not thing["instanced"]:
                        self.keep(thing)
                        if job["rows"] is not None:
                            flag = MOVABLE_ROW | (PARKED_ROW if thing["parked"] else 0)
                            job["rows"] += [(row, flag) for row in thing["rows"]]
                        yield 0
                    elif job["rows"] is not None:
                        flag = PARKED_ROW if thing["parked"] else 0
                        places = list(r.places(thing))
                        for i in range(0, len(places), 400):
                            rows = _rows(r, thing, places[i:i + 400])
                            job["rows"] += [(row, flag) for row in rows]
                            if _parked or not flag:
                                _add(rows)
                            yield len(rows)
            except (r.lost, *_READ):
                job["errors"] += 1
            yield 0

    def read(self, until, quiet=True):
        """Carry on with the levels waiting. Returns circles added."""
        added = 0
        while self.queue and time.perf_counter() < until:
            job = self.queue[0]
            if "work" not in job:
                job["work"] = self.work(job)
            for n in job["work"]:
                added += n
                if time.perf_counter() >= until:
                    return added
            self.queue.pop(0)
            if job["rows"] is not None:
                names, seen = {}, {}
                for (x, y, rad, floor, name), flag in job["rows"]:
                    seen[(round(x * 4), round(y * 4), round(floor / 3), round(rad * 4), flag)] = [
                        x, y, rad, floor, names.setdefault(name, len(names)), flag]
                _save(_file(job["name"]), dict(names=list(names), rows=list(seen.values())))
                _in_grid.add(job["name"])
                self.verified.add(job["name"])
                if not quiet:
                    print(f"  {job['name']}: {len(seen)} circles, {job['errors']} actors unreadable")
        return added


def _open(game):
    global _session
    if _session is None or _session.r.g.pid != game.pid:
        _session = _Session(_Reader(game))
        _grid.clear()
        _fine.clear()
        _in_grid.clear()
    _session.r.g = _session.r.f.g = game
    return _session


_game = None


def _own_game():
    global _game
    from game import Game
    if _game is None:
        _game = Game()
    return _game


def build(x=None, y=None, game=None, force=False, quiet=True, budget=None):
    """Read what has streamed in since last time, nearest to (x, y) first. Returns circles added.

    `budget`: stop after about that many seconds and carry on at the next call (None: finish).
    The persistent level is read afresh by every process; other levels once, then from their file."""
    global _session, _game
    from game import GameLost
    until = time.perf_counter() + (1e9 if budget is None else budget)
    if force:
        for level in _files():
            os.remove(_file(level))
        _session = None
        _grid.clear()
        _fine.clear()
        _in_grid.clear()
    try:
        s = _open(game or _own_game())
        s.r.look()
        s.floors = None
        if len(s.r.floors) > 200000:
            s.r.floors.clear()
        s.start(x, y)
        added = s.read(until, quiet)
        s.read_late(until)
        if not _props_used:
            _refresh(s, x, y, 1e9 if x is None else 200)
        return added
    except GameLost:
        _session = _game = None
        _grid.clear()
        _fine.clear()
        _in_grid.clear()
        raise


def pending():
    """Actors still waiting to be read by build(); 0 when up to date."""
    return 0 if _session is None else sum(len(q["actors"]) - q["next"] for q in _session.queue) + len(_session.late)


# ---------------------------------------------------------------- movable things, live

def _refresh(s, x, y, reach):
    """Read again where the movable things near (x, y) are now."""
    r = s.r
    gone = []
    for comp, t in s.live.items():
        if reach < 1e9 and not t["move"] and t.get("level") in s.watched:
            continue                            # does not move by itself: watch() notices if its actor changes
        if x is not None and reach < 1e9 and (t["at"][0] - x) ** 2 + (t["at"][1] - y) ** 2 > reach * reach:
            continue
        try:
            b = r.g.raw(comp, 0x1F0)
        except r.lost:
            gone.append(comp)
            continue
        if b[0x10:0x28] != t["head"] or t["seen"] and (not b[0x14C] >> 5 & 1 or b[0x14D] >> 2 & 1):  # freed or hidden
            gone.append(comp)
        elif b[0x1C0:0x1F0] != t["xform"]:
            t["xform"] = b[0x1C0:0x1F0]
            try:
                s.keep(t)
            except (r.lost, *_READ):
                gone.append(comp)
    for comp in gone:
        s.live.pop(comp, None)


def _live_circles(x, y, reach, z):
    out = []
    for t in _session.live.values():
        ax, ay = t["at"]
        if (ax - x) ** 2 + (ay - y) ** 2 > (reach + 8) ** 2:
            continue
        for a, b, r, floor, _ in t["rows"]:
            if (a - x) ** 2 + (b - y) ** 2 <= reach * reach and (z is None or abs(floor - z) <= 4) \
                    and (_parked or not t["parked"]):
                out.append((a, b, r))
    return out


def props_near(x, y, reach=80, z=None, game=None, budget=0.006):
    """Movable and newly appeared things within `reach` m, where they are now: [(x, y, radius)].

    build() must have run in this process (it finds them); after the first call walls_near() leaves
    them to this function."""
    global _props_used
    from game import GameLost
    _props_used = True
    s = _session
    if s is None:
        return []
    until = time.perf_counter() + budget
    try:
        if game is not None:
            s.r.g = s.r.f.g = game
        levels = list(s.seen)
        if levels:                              # anything spawned? a few levels at a time, the persistent one always
            s.turn = (s.turn + 4) % len(levels)
            home = s.r.g.get(s.r.world + 0x30, "Q")
            for lv in {home, *levels[s.turn:s.turn + 4]}:
                known = s.seen.get(lv)
                if known and not any(q["at"] == lv for q in s.queue):
                    new = set(s.r.f.pointers(lv + 0x98)) - known[1]
                    new = [a for a in new if a > 0x10000]
                    known[1].update(new)
                    s.late += [(lv, a) for a in new]
                    if lv in s.watched:
                        s.sigs.update(dict.fromkeys(new))
        s.watch()
        s.read_late(max(until, time.perf_counter() + 0.003))
        _refresh(s, x, y, reach + 30)
    except GameLost:
        return []
    if z is None:
        near = ground(x, y, None, 1)
        z = near[0] if near else None
    return _live_circles(x, y, reach, z)


# ---------------------------------------------------------------- walls: lookup

def walls_near(x, y, reach=170, z=None):
    """Circles within `reach` m. `z` (road height, m) drops what is on another deck; found from the road."""
    if _session is None and not _grid:
        load(_parked)
    if z is None:
        near = ground(x, y, None, 1)
        z = near[0] if near else None
    out = []
    half = CELL * 0.7072
    for i in range(int((x - reach) // CELL), int((x + reach) // CELL) + 1):
        for j in range(int((y - reach) // CELL), int((y + reach) // CELL) + 1):
            cell = _grid.get((i, j))
            if cell is None:
                continue
            d = math.hypot((i + 0.5) * CELL - x, (j + 0.5) * CELL - y)
            if d - half > reach:
                continue
            circles, rows, lo, hi = cell
            tol = 2.5 + 0.09 * max(0.0, d - half)       # hills: more slack further away
            flat = z is None or (z - tol <= lo and hi <= z + tol)
            if flat and d + half <= reach:
                out += circles
            else:
                out += [(a, b, r) for a, b, r, g, _ in rows
                        if (a - x) ** 2 + (b - y) ** 2 <= reach * reach and (z is None or abs(g - z) <= tol)]
    if _session is not None and not _props_used:
        out += _live_circles(x, y, reach, z)
    return out


# ---------------------------------------------------------------- what is there, what was hit

def what_at(x, y, reach=3):
    """[(mesh name, metres from (x, y) to its circle's edge)], nearest first, one entry a name."""
    if _session is None and not _grid:
        load(_parked)
    near = ground(x, y, None, 1)
    z = near[0] if near else None
    rows = []
    for i in range(int((x - reach - 5) // CELL), int((x + reach + 5) // CELL) + 1):
        for j in range(int((y - reach - 5) // CELL), int((y + reach + 5) // CELL) + 1):
            rows += _grid.get((i, j), (0, ()))[1]
    if _session is not None:
        for t in _session.live.values():
            rows += t["rows"]
    best = {}
    for a, b, r, floor, name in rows:
        d = math.hypot(a - x, b - y) - r
        if d <= reach and (z is None or abs(floor - z) <= 4) and d < best.get(name, 1e9):
            best[name] = d
    return sorted(((n, round(max(0.0, d), 2)) for n, d in best.items()), key=lambda q: q[1])


def last_hit(game, car):
    """The car's own record of its latest collision (FHitCollisionCache at car+0x528), or None.

    dict(actor, actor_class, component, mesh, x, y, z, when): `when` changes with every new hit."""
    from finder import Finder
    from game import GameLost
    try:
        f = _session.r.f if _session is not None and _session.r.g.pid == game.pid else Finder(game, GameLost)
        b = game.raw(car + 0x528, 0x38)
        when = struct.unpack_from("<q", b, 0x08)[0]
        actor, comp = struct.unpack_from("<QQ", b, 0x18)
        x, y, z = struct.unpack_from("<3f", b, 0x2C)
        if not actor and not comp:
            return None
        cls = f.class_name(actor) if actor else ""
        kind = f.class_name(comp) if comp else ""
        mesh = ""
        if kind in MESHES or "Skeletal" in kind:
            sm = game.get(comp + (0x480 if "Skeletal" in kind else 0x488), "Q")
            mesh = f.name(sm) if sm else ""
        return dict(actor=f.name(actor) if actor else "", actor_class=cls, component=kind, mesh=mesh,
                    x=x / 100, y=y / 100, z=z / 100, when=when)
    except (GameLost, *_READ):
        return None


# ---------------------------------------------------------------- checks

def covered(x, y, grow=0.95):
    return any((a - x) ** 2 + (b - y) ** 2 < (r + grow) ** 2 for a, b, r in walls_near(x, y, 12))


def check():
    from game import Game
    from finder import Finder
    from game import GameLost
    sets = {}
    try:
        g = Game()
        found = Finder(g, GameLost).player()
        if found:
            g.addr = found[0]
            sets["GPS route (live)"] = g.route()
        g.close()
    except GameLost as e:
        print("live route not read:", e)
    for name, path in (("route.json", "route.json"), ("lanes.json cells", "lanes.json")):
        try:
            with open(os.path.join(HERE, path)) as f:
                d = json.load(f)
            sets[name] = ([tuple(map(float, k.split(","))) for k in d["cells"]] if "cells" in d
                          else [tuple(p[:2]) for p in d])
        except (OSError, ValueError, TypeError, KeyError) as e:
            print(path, "not read:", e)
    load(True)
    result = {}
    for name, pts in sets.items():
        built = [p for p in pts if walls_near(*p, 25)]
        result[name] = built, [p for p in built if covered(*p)]
    load(False)
    for name, (built, hit) in result.items():
        fixed = sum(covered(*p) for p in built)
        n = max(1, len(built))
        print(f"{name}: {len(sets[name])} points, {len(built)} where scenery is built, {len(hit)} covered "
              f"= {100 * len(hit) / n:.3f} % ({fixed} = {100 * fixed / n:.3f} % without parked cars)")
    load(True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "check"
    t = time.perf_counter()
    if what == "build":
        print("added", build(force="--force" in sys.argv, quiet=False), "circles")
    elif what == "roads":
        print(len(extract_roads()), "lanes and connectors")
    else:
        check()
    print(f"{time.perf_counter() - t:.1f} s")
