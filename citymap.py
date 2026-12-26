"""The whole city, known ahead of time. Read-only; metres, y to the right, yaw in radians.

  m = citymap.load()                         from citymap.json, under 1.5 s (builds it first if missing)
  m.lane_at(x, y, yaw) -> dict or None       the lane we are in and what is beside it
  m.lanes_beside(line, near, ahead=120)      parallel lanes beside a route line (points 1 m apart)
  m.ahead(line, near, reach=250)             junctions, bends, lights, crossings, bumps, limits, ...
  m.flow(x, y, heading) -> 1, -1 or 0        same way / oncoming or crossing / no road
  m.places(kind)                             gas, charging, car_wash, garage, station, speed_bump

  citymap.lane_at(...) etc. do the same on one shared map.

  python citymap.py build      make citymap.json from the game's files (about half a minute)

Sources, all read from the game's pak / IoStore files: TrafficAIData/Barcelona.json (lanes, roads,
junctions, signs, signals, crossings), the level files (speed bumps, car washes, petrol station
map actors) and two data assets (garages, fuel dispensers).
"""
import gc
import io
import json
import math
import os
import re
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "citymap.json")
VERSION = 1
CELL = 8.0
TYPES = ["Driving", "Parking", "NonDriving", "Bike"]
TI = math.pi * 2


def _wrap(a):
    return (a + math.pi) % TI - math.pi


# ====================================================================== building the cache

class _Store:
    """The game's IoStore container (.utoc/.ucas, UE 4.27, zlib, not encrypted). Read-only."""

    def __init__(self):
        import scenery
        base = scenery.PAK[:-4]
        t = self.t = open(base + ".utoc", "rb").read()
        hs, n, nb, _, mc, ml, self.block, dis, _ = struct.unpack_from("<9I", t, 20)
        o = hs + 12 * n
        self.spans = o
        o += 10 * n
        self.blocks = o
        o += 12 * nb + mc * ml
        if t[80] & 4:
            o += 4 + 2 * struct.unpack_from("<i", t, o)[0] + 20 * nb
        d = io.BytesIO(t[o:o + dis])

        def u():
            return struct.unpack("<I", d.read(4))[0]

        def s():
            k = struct.unpack("<i", d.read(4))[0]
            return d.read(k)[:-1].decode("latin1") if k >= 0 else d.read(-2 * k)[:-2].decode("utf-16-le")

        s()
        dirs = [struct.unpack("<4I", d.read(16)) for _ in range(u())]
        files = [struct.unpack("<3I", d.read(12)) for _ in range(u())]
        names = [s() for _ in range(u())]
        self.paths = {}
        none, stack = 0xFFFFFFFF, [(0, "")]
        while stack:
            i, pre = stack.pop()
            name, child, _, f = dirs[i]
            here = pre + (names[name] + "/" if name != none else "")
            while f != none:
                fn, f2, entry = files[f]
                self.paths[here + names[fn]] = entry
                f = f2
            while child != none:
                stack.append((child, here))
                child = dirs[child][2]
        self.ucas = open(base + ".ucas", "rb")

    def read(self, path):
        e = self.spans + 10 * self.paths[path]
        off, length = int.from_bytes(self.t[e:e + 5], "big"), int.from_bytes(self.t[e + 5:e + 10], "big")
        out = []
        for b in range(off // self.block, (off + length - 1) // self.block + 1):
            q = self.t[self.blocks + 12 * b:self.blocks + 12 * b + 12]
            self.ucas.seek(int.from_bytes(q[:5], "little"))
            raw = self.ucas.read(int.from_bytes(q[5:8], "little"))
            out.append(zlib.decompress(raw) if q[11] else raw[:int.from_bytes(q[8:11], "little")])
        start = off % self.block
        return b"".join(out)[start:start + length]


class _Package:
    """A cooked package: names, exports and their tagged properties."""

    def __init__(self, b):
        self.b = b
        h = struct.unpack_from("<16i", b, 0)
        names, i = [], h[6]
        while i < h[6] + h[7]:
            n = ((b[i] & 0x7F) << 8) | b[i + 1]
            wide = b[i] & 0x80
            i += 2
            if wide:
                i += i & 1
                names.append(b[i:i + 2 * n].decode("utf-16-le"))
                i += 2 * n
            else:
                names.append(b[i:i + n].decode("latin1"))
                i += n
        self.names = names
        export_map, bundles, graph, graph_size = h[11], h[12], h[13], h[14]
        count = (bundles - export_map) // 72
        self.exports = []                       # [name, outer index or -1, offset, size]
        for k in range(count):
            _, size, name, outer = struct.unpack_from("<QQQQ", b, export_map + 72 * k)
            nidx = (name & 0xFFFFFFFF) & 0x3FFFFFFF
            num = name >> 32
            text = names[nidx] + (f"_{num - 1}" if num else "")
            self.exports.append([text, outer & 0x3FFFFFFF if outer >> 62 == 0 else -1, 0, size])
        headers = (graph - bundles - 16 * count) // 8
        at = graph + graph_size
        for k in range(2 * count):
            index, command = struct.unpack_from("<II", b, bundles + 8 * headers + 8 * k)
            if command == 1:                    # serialize
                self.exports[index][2] = at
                at += self.exports[index][3]

    def name(self, at):
        i, num = struct.unpack_from("<II", self.b, at)
        return self.names[i & 0x3FFFFFFF]

    def props(self, at):
        """Tagged properties from `at`: (dict, position after the closing None)."""
        b, out = self.b, {}
        while True:
            key = self.name(at)
            at += 8
            if key == "None":
                return out, at
            kind = self.name(at)
            size = struct.unpack_from("<i", b, at + 8)[0]
            at += 16
            extra = None
            if kind == "StructProperty":
                extra = self.name(at)
                at += 24
            elif kind == "BoolProperty":
                extra = b[at]
                at += 1
            elif kind in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
                extra = self.name(at)
                at += 8
            elif kind == "MapProperty":
                at += 16
            has = b[at]
            at += 1 + 16 * has
            if kind == "BoolProperty":
                out[key] = bool(extra)
            elif kind == "StructProperty":
                out[key] = self.struct(extra, at, size)
            elif kind in ("ObjectProperty", "IntProperty"):
                out[key] = struct.unpack_from("<i", b, at)[0]
            elif kind == "EnumProperty":
                out[key] = self.name(at)
            elif kind == "ArrayProperty" and extra == "StructProperty":
                n = struct.unpack_from("<i", b, at)[0]
                sname = self.name(at + 4 + 24)
                p = at + 4 + 24 + 24 + 1        # inner tag: name, type, size, index, struct name, guid, flag
                items = []
                for _ in range(n):
                    item, p = self.props(p)
                    items.append(item)
                out[key] = items
            at += size

    def struct(self, kind, at, size):
        if kind in ("Vector", "Rotator"):
            return struct.unpack_from("<3f", self.b, at)
        if kind == "Quat":
            return struct.unpack_from("<4f", self.b, at)
        return self.props(at)[0]


def _quat_yaw(q):
    x, y, z, w = q
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


ACTORS = [("speed_bump", re.compile(r"(BP_SpeedBump|S_Traffic_Speedbump)\d*(_\d+)?$", re.I)),
          ("car_wash", re.compile(r"BP_CarWashTrigger\d*(_\d+)?$")),
          ("station", re.compile(r"BP_GasStationPOI\d*(_\d+)?$"))]


def _game_places(say):
    """{kind: [[x, y, yaw, note]]} from the level files and data assets."""
    store = _Store()
    out = {k: [] for k in ("gas", "charging", "car_wash", "garage", "station", "speed_bump")}
    data = "TaxiLife/Content/Carpool/Data/"

    def asset(name):
        p = _Package(store.read(data + name))
        for e in p.exports:
            props = p.props(e[2])[0]
            if props:
                return props
        return {}

    for t in asset("GaragesPositionsAsset_Barcelona.uasset").get("GaragesTransforms", []):
        x, y, _ = t.get("Translation", (0, 0, 0))
        out["garage"].append([x / 100, y / 100, _quat_yaw(t.get("Rotation", (0, 0, 0, 1))), ""])
    for d in asset("GasDispenserLocationBarcelona.uasset").get("GasDispenserTransform", []):
        t = d.get("Location", {})
        x, y, _ = t.get("Translation", (0, 0, 0))
        electric = str(d.get("FuelType", "")).endswith("Electricity")
        out["charging" if electric else "gas"].append(
            [x / 100, y / 100, _quat_yaw(t.get("Rotation", (0, 0, 0, 1))), str(d.get("FuelType", "")).split("::")[-1]])
    maps = [p for p in store.paths if p.endswith(".umap") and "/Maps/Barcelona/" in p
            and "Tutorial" not in p]
    for path in sorted(maps):
        b = store.read(path)
        if not re.search(rb"SpeedBump|Speedbump|CarWashTrigger|GasStationPOI", b[:200000]):
            continue
        p = _Package(b)
        for k, (name, outer, at, size) in enumerate(p.exports):
            kind = next((kd for kd, pat in ACTORS if pat.match(name)), None)
            if not kind or not size:
                continue
            props = p.props(at)[0]
            root = props.get("RootComponent", 0) or props.get("StaticMeshComponent", 0)
            where = None
            kids = [root - 1] if root > 0 else []
            kids += [j for j, e in enumerate(p.exports) if e[1] == k]
            for j in kids:
                c = p.props(p.exports[j][2])[0]
                if "RelativeLocation" in c:
                    where = c
                    break
            if where:
                x, y, _ = where["RelativeLocation"]
                yaw = math.radians(where.get("RelativeRotation", (0, 0, 0))[1])
                out[kind].append([x / 100, y / 100, yaw, name])
    for kind, rows in out.items():          # the same actor saved in two level files
        kept = []
        for r in rows:
            if all(math.dist(r[:2], q[:2]) > 1.0 for q in kept):
                kept.append(r)
        out[kind] = [[round(r[0], 2), round(r[1], 2), round(r[2], 3), r[3]] for r in kept]
        say(f"  {kind}: {len(out[kind])}")
    return out


def build(quiet=False):
    """Read the game's files and write citymap.json."""
    import scenery
    say = (lambda *a: None) if quiet else print
    t0 = time.time()
    d = json.loads(scenery._pak_file("TrafficAIData/Barcelona.json"))
    say("road file read")
    curves = {c["id"]["id"]: c for c in d["geometry"]["curves"]}
    roads = {r["id"]["id"]: r for r in d["roads"]}
    junctions = {j["id"]["id"]: j for j in d["junctions"]}
    jindex = {k: i for i, k in enumerate(junctions)}
    rindex = {k: i for i, k in enumerate(roads)}
    limits = d["properties"]["speed_limits"]
    lanes, by_road, raw_s = [], {}, []
    for kind, rows in ((0, d["lanes"]), (1, d["lanes_connectors"])):
        for row in rows:
            p = scenery._sample_curve(curves[row["curve"]["id"]])
            if len(p) < 2:
                continue
            lane = dict(i=row["id"]["id"][:13], k=kind, t=TYPES.index(row["lane_type"]),
                        w=round(sum(q[3] for q in p) / len(p), 2),
                        x=[q[0] for q in p], y=[q[1] for q in p], e=[])
            if kind == 0:
                rid = row["road"]["id"]
                road = roads[rid]
                c = road["category"]
                lane.update(r=rindex[rid], j=-1, l=int(limits[c]) if 0 <= c < len(limits) else None,
                            o=int(bool(road["is_part_of_roundabout"])), n=road["name"] or "",
                            to=1 if row["to"] else 0)
                along = row["orientation"] == "Along"
                by_road.setdefault(rid, []).append((len(lanes), along))
            else:
                jid = row["junction"]["id"]
                lane.update(r=-1, j=jindex[jid], l=None, o=0, n="", to=0,
                            f=row["from"]["id"][:13], g=row["to"]["id"][:13], d=row["direction"],
                            a=len(junctions[jid]["roads"]))
            lanes.append(lane)
    say(f"{len(lanes)} lanes sampled ({time.time() - t0:.0f} s)")

    road_pts = {}

    def road_point(rid, s):
        if rid not in road_pts:
            road_pts[rid] = scenery._sample_curve(curves[roads[rid]["curve"]["id"]])
        p = road_pts[rid]
        for a, b in zip(p, p[1:]):
            if s <= b[4]:
                q = max(0.0, min(1.0, (s - a[4]) / ((b[4] - a[4]) or 1.0)))
                return a[0] + (b[0] - a[0]) * q, a[1] + (b[1] - a[1]) * q
        return p[-1][0], p[-1][1]

    def nearest_index(lane, x, y):
        return min(range(len(lane["x"])), key=lambda i: (lane["x"][i] - x) ** 2 + (lane["y"][i] - y) ** 2)

    def along_lane(lane):
        s = [0.0]
        for i in range(1, len(lane["x"])):
            s.append(s[-1] + math.hypot(lane["x"][i] - lane["x"][i - 1], lane["y"][i] - lane["y"][i - 1]))
        return s

    lengths = [along_lane(q) for q in lanes]

    def put(rid, s, kind, value, orient=None, reach=30.0):
        x, y = road_point(rid, s)
        for k, along in by_road.get(rid, ()):
            if lanes[k]["t"] != 0 or (orient is not None and along != (orient == "Along")):
                continue
            i = nearest_index(lanes[k], x, y)
            if math.hypot(lanes[k]["x"][i] - x, lanes[k]["y"][i] - y) < reach:
                lanes[k]["e"].append([round(lengths[k][i], 1), kind, value])

    # MaxSpeed signs: from the sign onwards, in the direction it faces
    signs = {}
    for s in d["signs"]:
        if s["sign_type"] == "MaxSpeed" and s["road"]:
            signs.setdefault((s["road"]["id"], s["orientation"]), []).append((s["road_s"], int(s["sign_value"])))
    for (rid, orient), found in signs.items():
        for s, v in found:
            put(rid, s, "limit", v, orient)
    for c in d["crossings"]:
        put(c["road"]["id"], c["road_s"], "crossing", 1 if c["signals"] else 0)
    for s in d["signals"]:
        if s["signal_type"] == "Vehicles" and s["road"]:
            put(s["road"]["id"], s["road_s"], "light", 0, s["orientation"])
    for s in d["signs"]:
        if s["sign_type"] == "Yield" and s["road"]:
            put(s["road"]["id"], s["road_s"], "yield", 0, s["orientation"])

    say("reading the level files")
    places = _game_places(say)

    grid = {}                   # 8 m cells for building only
    for k, lane in enumerate(lanes):
        x, y = lane["x"], lane["y"]
        for i in range(len(x) - 1):
            grid.setdefault((int((x[i] + x[i + 1]) // 16), int((y[i] + y[i + 1]) // 16)), []).append((k, i))
    for bx, by, byaw, _ in places["speed_bump"]:
        best = {}
        cx, cy = int(bx // CELL), int(by // CELL)
        for i in (cx - 1, cx, cx + 1):
            for j in (cy - 1, cy, cy + 1):
                for k, s in grid.get((i, j), ()):
                    q = lanes[k]
                    if q["t"] != 0:
                        continue
                    ax, ay = q["x"][s], q["y"][s]
                    dx, dy = q["x"][s + 1] - ax, q["y"][s + 1] - ay
                    u = max(0.0, min(1.0, ((bx - ax) * dx + (by - ay) * dy) / ((dx * dx + dy * dy) or 1.0)))
                    dist = math.hypot(bx - ax - dx * u, by - ay - dy * u)
                    if dist < 2.5 and (k not in best or dist < best[k][0]):
                        best[k] = dist, lengths[k][s] + u * math.hypot(dx, dy)
        for k, (_, at) in best.items():
            lanes[k]["e"].append([round(at, 1), "speed_bump", 0])
    for lane in lanes:
        lane["e"].sort()
        kept = []
        for ev in lane["e"]:        # double poles, bumps made of pieces
            if not any(ev[1] == q[1] and ev[2] == q[2] and ev[0] - q[0] < 6 for q in kept):
                kept.append(ev)
        lane["e"] = kept

    # road width around each lane, every 5th point: [drivable metres both ways, driving lanes our way]
    say("measuring road widths")
    m = CityMap(dict(v=VERSION, lanes=[dict(q, rw=None) for q in lanes], places=places))
    for lane in lanes:
        if lane["k"] or lane["t"] != 0:
            continue
        x, y, rw = lane["x"], lane["y"], []
        for i in range(0, len(x), 5):
            a, b = max(0, i - 1), min(len(x) - 1, i + 1)
            h = math.atan2(y[b] - y[a], x[b] - x[a])
            cross = [c for c in m._cross(x[i], y[i], h, 25.0) if c[2] == 0]
            lo, hi = -lane["w"] / 2, lane["w"] / 2
            used = [c for c in cross if abs(c[0]) < 0.5]
            ours = 1
            for side in (1, -1):
                edge = hi if side > 0 else -lo
                for off, same, _, w, k in sorted(cross, key=lambda c: c[0] * side):
                    o = off * side
                    if o > 1.0 and o - w / 2 - edge < 1.2:
                        edge = max(edge, o + w / 2)
                        ours += same > 0
                if side > 0:
                    hi = edge
                else:
                    lo = -edge
            rw.append([round(hi - lo, 1), ours])
        lane["rw"] = rw

    for lane in lanes:
        lane["x"] = [round(v, 2) for v in lane["x"]]
        lane["y"] = [round(v, 2) for v in lane["y"]]
    with open(CACHE + ".tmp", "w") as f:
        json.dump(dict(v=VERSION, lanes=lanes, places=places), f, separators=(",", ":"))
    os.replace(CACHE + ".tmp", CACHE)
    say(f"citymap.json written, {os.path.getsize(CACHE) / 1e6:.1f} MB, {time.time() - t0:.0f} s")


# ====================================================================== queries

class CityMap:
    def __init__(self, data):
        self.lanes = data["lanes"]
        self._places = data["places"]
        self._raw = grid = {}           # cell -> [lane, segment, lane, segment, ...]
        self._ready = {}                # cell -> [(ax, ay, dx, dy, length, lane, segment)]
        inv = 1.0 / CELL
        for k, lane in enumerate(self.lanes):
            x, y = lane["x"], lane["y"]
            ax, ay = x[0], y[0]
            cx, cy = int(ax * inv // 1), int(ay * inv // 1)
            for i in range(1, len(x)):
                bx, by = x[i], y[i]
                dx, dy = int(bx * inv // 1), int(by * inv // 1)
                if dx == cx and dy == cy:
                    c = grid.get((cx, cy))
                    if c is None:
                        grid[(cx, cy)] = c = []
                    c.append(k)
                    c.append(i - 1)
                else:
                    for u in range(min(cx, dx), max(cx, dx) + 1):
                        for v in range(min(cy, dy), max(cy, dy) + 1):
                            c = grid.get((u, v))
                            if c is None:
                                grid[(u, v)] = c = []
                            c.append(k)
                            c.append(i - 1)
                cx, cy = dx, dy
        self._s = {}

    # ------------------------------------------------------------ basics

    def _cell(self, key):
        c = self._ready.get(key)
        if c is None:
            c = []
            raw = self._raw.get(key, ())
            for n in range(0, len(raw), 2):
                k, i = raw[n], raw[n + 1]
                lane = self.lanes[k]
                ax, ay = lane["x"][i], lane["y"][i]
                dx, dy = lane["x"][i + 1] - ax, lane["y"][i + 1] - ay
                n2 = math.hypot(dx, dy)
                if n2 > 1e-6:
                    c.append((ax, ay, dx / n2, dy / n2, n2, k, i))
            self._ready[key] = c
        return c

    def _along(self, k):
        s = self._s.get(k)
        if s is None:
            x, y = self.lanes[k]["x"], self.lanes[k]["y"]
            s = [0.0]
            for i in range(1, len(x)):
                s.append(s[-1] + math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]))
            self._s[k] = s
        return s

    def _near(self, x, y, reach=8.0):
        """{lane: (distance, right offset of the point, cos of lane heading, sin, segment, metres in segment)}
        with the car's offset from the lane centre: positive = we are right of it."""
        best = {}
        for i in range(int((x - reach) // CELL), int((x + reach) // CELL) + 1):
            for j in range(int((y - reach) // CELL), int((y + reach) // CELL) + 1):
                for ax, ay, ux, uy, n, k, s in self._cell((i, j)):
                    px, py = x - ax, y - ay
                    q = px * ux + py * uy
                    q = 0.0 if q < 0 else n if q > n else q
                    ex, ey = px - ux * q, py - uy * q
                    d = ex * ex + ey * ey
                    old = best.get(k)
                    if old is None or d < old[0]:
                        best[k] = (d, -px * uy + py * ux, ux, uy, s, q)
        return best

    def _cross(self, x, y, h, reach=16.0):
        """Lanes crossing the line through (x, y) square to heading h, running parallel to it:
        [(offset right in metres, 1 same way / -1 oncoming, type, width, lane)]."""
        hx, hy = math.cos(h), math.sin(h)
        rx, ry = -hy, hx
        keys = set()
        steps = int(reach / 4) + 1
        for n in range(-steps, steps + 1):
            px, py = x + rx * n * reach / steps, y + ry * n * reach / steps
            for u in (-1.2, 1.2):
                for v in (-1.2, 1.2):
                    keys.add((int((px + u) // CELL), int((py + v) // CELL)))
        found = {}
        for key in keys:
            for ax, ay, ux, uy, n, k, s in self._cell(key):
                c = ux * hx + uy * hy
                if -0.93 < c < 0.93:
                    continue
                t = (ax - x) * hx + (ay - y) * hy          # along our heading
                t2 = t + n * c
                if (t > 0.01 and t2 > 0.01) or (t < -0.01 and t2 < -0.01):
                    continue
                q = -t / (n * c)
                off = (ax - x + ux * n * q) * rx + (ay - y + uy * n * q) * ry
                if -reach <= off <= reach:
                    lane = self.lanes[k]
                    found[k] = (off, 1 if c > 0 else -1, lane["t"], lane["w"], k)
        out = []
        for c in sorted(found.values()):            # connectors on top of one another count once
            if out and c[0] - out[-1][0] < 0.6 and c[1] == out[-1][1]:
                if c[2] < out[-1][2]:
                    out[-1] = c
                continue
            out.append(c)
        return out

    def _match(self, x, y, h):
        """The lane this point and heading belong to: (lane, distance, offset, heading, segment, q) or None."""
        hx, hy = math.cos(h), math.sin(h)
        best, found = 1e9, None
        for k, (d2, off, ux, uy, s, q) in self._near(x, y, 4.0).items():
            c = ux * hx + uy * hy
            if c < 0.6 or d2 > 16:
                continue
            lane = self.lanes[k]
            cost = math.sqrt(d2) + 5 * (1 - c) + (0.8 if lane["t"] else 0.0)
            if cost < best:
                best, found = cost, (k, math.sqrt(d2), off, math.atan2(uy, ux), s, q)
        return found

    # ------------------------------------------------------------ public

    def lane_at(self, x, y, yaw):
        hx, hy = math.cos(yaw), math.sin(yaw)
        best = [None, None]
        cost = [1e9, 1e9]
        for k, (d2, off, ux, uy, s, q) in self._near(x, y, 8.0).items():
            if d2 > 64:
                continue
            lane = self.lanes[k]
            c = ux * hx + uy * hy
            d = math.sqrt(d2)
            inside = d <= lane["w"] / 2 + 0.3
            # 0: a lane going our way; 1: we are inside one that does not (wrong way / across)
            g = 0 if c > 0.5 else 1
            if g and not inside:
                continue
            v = d + 4 * (1 - abs(c)) + (1.0 if lane["t"] else 0.0) + (0.4 if lane["k"] else 0.0)
            if v < cost[g]:
                cost[g], best[g] = v, (k, d, off, ux, uy, s, q, c, inside)
        pick = best[0]
        if pick is None or (not pick[8] and best[1] is not None):
            pick = best[1] or pick
        if pick is None:
            return None
        k, d, off, ux, uy, s, q, c, inside = pick
        lane = self.lanes[k]
        along = self._along(k)
        at = along[s] + q
        heading = math.atan2(uy, ux)
        wrong = c < 0
        flip = -1 if wrong else 1           # sides as the driver sees them
        cross = self._cross(x - (-uy) * off, y - ux * off, heading)
        beside = []
        for o, same, t, w, j in cross:
            if j == k or abs(o) < 1.0:
                continue
            beside.append(dict(offset=round(o * flip, 2), oncoming=same * flip < 0, type=TYPES[t], width=w))
        out = dict(id=lane["i"], kind="connector" if lane["k"] else "lane", type=TYPES[lane["t"]],
                   on_lane=inside, oncoming=wrong, offset=round(off * flip, 2), width=lane["w"],
                   heading=heading, limit=self._limit(k, at), name=lane["n"],
                   roundabout=bool(lane["o"]), junction=lane["j"] if lane["k"] else None,
                   to_end=round(along[-1] - at, 1), to_junction=0.0 if lane["k"] else
                   (round(along[-1] - at, 1) if lane["to"] else None))
        for side, sign in (("right", 1), ("left", -1)):
            near = sorted((b for b in beside if b["offset"] * sign > 0), key=lambda b: abs(b["offset"]))
            edge, same = lane["w"] / 2, []
            first = None
            for b in near:
                o = abs(b["offset"])
                if o - b["width"] / 2 - edge > 1.2:
                    break                   # a gap: kerb, island or nothing
                edge = max(edge, o + b["width"] / 2)
                first = first or b
                if b["type"] == "Driving" and not b["oncoming"]:
                    same.append(b["offset"])
            out[side] = ("pavement" if first is None else "oncoming" if first["type"] == "Driving" and first["oncoming"]
                         else "same" if first["type"] == "Driving" else
                         {"Parking": "parking", "Bike": "bike", "NonDriving": "nondriving"}[first["type"]])
            out["lanes_" + side] = len(same)
            out["offsets_" + side] = same
            out["edge_" + side] = round(edge, 1)        # metres from the lane centre to the kerb / gap
        out["beside"] = beside
        return out

    def _limit(self, k, at):
        lane = self.lanes[k]
        if lane["k"]:
            return None
        v = lane["l"]
        for s, kind, value in lane["e"]:
            if s > at:
                break
            if kind == "limit":
                v = value
        return v

    def limit(self, x, y, yaw):
        """Speed limit here in km/h, or None. In a junction: that of the lane we came from."""
        f = self._match(x, y, yaw)
        if not f:
            return None
        k = f[0]
        lane = self.lanes[k]
        if lane["k"]:
            if not hasattr(self, "_by_id"):
                self._by_id = {q["i"]: n for n, q in enumerate(self.lanes) if not q["k"]}
            j = self._by_id.get(lane["f"])
            return None if j is None else self._limit(j, 1e9)
        return self._limit(k, self._along(k)[f[4]] + f[5])

    def flow(self, x, y, heading):
        """Like modes.Lanes.flow: 1 traffic goes our way here, -1 it comes towards us or crosses, 0 no road."""
        hx, hy = math.cos(heading), math.sin(heading)
        road = [0, 0]           # from lanes, from junction connectors
        for k, (d2, _, ux, uy, s, q) in self._near(x, y, 3.0).items():
            lane = self.lanes[k]
            if lane["t"] or d2 > (lane["w"] / 2) ** 2:
                continue
            c = ux * hx + uy * hy
            bit = 1 if c > 0.9 else 2 if c < 0.3 else 0
            road[lane["k"]] |= bit
        if road[0]:
            return -1 if road[0] & 2 else 1
        if road[1]:             # inside a junction crossing paths are normal
            return 1 if road[1] & 1 else -1
        return 0

    def lanes_beside(self, line, near, ahead=120, reach=12.0, step=8):
        """Lanes parallel to the route from line[near] on: [dict(offset, direction, type, metres, whole, width)],
        offset in metres right of the line, direction "same" / "oncoming"; sorted left to right.
        `whole`: it lasts the whole stretch."""
        n = len(line)
        end = min(n - 1, near + int(ahead))
        if end - near < 2:
            return []
        samples = list(range(near, end, step)) + [end]
        tracks = []             # [last offset, direction, type, offsets, last sample, misses, width, alive]
        for count, i in enumerate(samples):
            a, b = max(0, i - 3), min(n - 1, i + 3)
            h = math.atan2(line[b][1] - line[a][1], line[b][0] - line[a][0])
            cross = self._cross(line[i][0], line[i][1], h, reach)
            for t in tracks:
                if not t[7]:
                    continue
                hit = None
                for c in cross:
                    if c[1] == t[1] and c[2] == t[2] and abs(c[0] - t[0]) < 0.9:
                        if hit is None or abs(c[0] - t[0]) < abs(hit[0] - t[0]):
                            hit = c
                if hit:
                    t[0], t[4], t[5] = hit[0], i, 0
                    t[3].append(hit[0])
                else:
                    t[5] += 1
                    t[7] = t[5] < 2          # one miss is a seam in the road
            if count < 2:
                for c in cross:
                    if not any(t[7] and t[1] == c[1] and t[2] == c[2] and abs(t[0] - c[0]) < 0.9 for t in tracks):
                        tracks.append([c[0], c[1], c[2], [c[0]], i, 0, c[3], True])
        out = []
        for last, direction, t, offs, at, misses, w, alive in tracks:
            metres = at - near
            if metres < min(8, end - near):
                continue
            offs = sorted(offs)
            out.append(dict(offset=round(offs[len(offs) // 2], 2), direction="same" if direction > 0 else "oncoming",
                            type=TYPES[t], metres=metres, whole=at >= end - 1, width=w))
        return sorted(out, key=lambda q: q["offset"])

    def ahead(self, line, near, reach=250):
        """What comes on the route, sorted by distance: dicts with kind and dist (metres from line[near]).
        junction (turn, angle, length, roads, light), bend (radius, angle, side, length), roundabout (length),
        light, crossing (signals), yield, speed_bump, limit (kmh), narrowing (width, lanes, was_lanes)."""
        n = len(line)
        end = min(n - 1, near + int(reach))
        out = []
        if end - near < 3:
            return out

        def heading(i, span=4):
            a, b = max(0, i - span), min(n - 1, i + span)
            return math.atan2(line[b][1] - line[a][1], line[b][0] - line[a][0])

        lane_k, seg, spans = None, 0, []            # spans: [lane, first at, last at, first i, last i]
        for i in range(near, end + 1, 3):
            x, y = line[i]
            j = min(n - 1, i + 2)
            a = max(0, i - 2)
            h = math.atan2(line[j][1] - line[a][1], line[j][0] - line[a][0])
            at = None
            if lane_k is not None:                  # still on the same lane: cheap
                lane = self.lanes[lane_k]
                lx, ly = lane["x"], lane["y"]
                for s in range(seg, min(seg + 6, len(lx) - 1)):
                    dx, dy = lx[s + 1] - lx[s], ly[s + 1] - ly[s]
                    l2 = dx * dx + dy * dy
                    if not l2:
                        continue
                    u = ((x - lx[s]) * dx + (y - ly[s]) * dy) / l2
                    if -0.05 <= u <= 1.0:
                        if ((x - lx[s] - dx * u) ** 2 + (y - ly[s] - dy * u) ** 2 < 1.0
                                and abs(_wrap(math.atan2(dy, dx) - h)) < 0.35):
                            seg = s
                            at = self._along(lane_k)[s] + max(0.0, u) * math.sqrt(l2)
                        break
            if at is None:
                f = self._match(x, y, h)
                if not f:
                    lane_k = None
                    continue
                lane_k, seg = f[0], f[4]
                at = self._along(lane_k)[seg] + f[5]
            if spans and spans[-1][0] == lane_k and i - spans[-1][4] <= 6:
                spans[-1][2], spans[-1][4] = at, i
            else:
                spans.append([lane_k, at, at, i, i])

        junction, last_limit, was, round_at = None, None, None, None
        for count, (k, a0, a1, i0, i1) in enumerate(spans):
            lane = self.lanes[k]
            if lane["k"]:                                   # junction
                if lane["a"] < 3:
                    continue
                if junction and junction["id"] == lane["j"]:
                    junction["_end"] = i1
                else:
                    junction = dict(kind="junction", id=lane["j"], roads=lane["a"], _start=i0, _end=i1)
                    out.append(junction)
                continue
            # what is on this lane, from where we join it to where we leave it
            lo = a0 - (3.0 if count == 0 else 12.0)
            hi = a1 + (3.0 if i1 >= end - 3 else 12.0)
            for s, kind, value in lane["e"]:
                if lo <= s <= hi:
                    dist = i0 - near + (s - a0)
                    if -2 <= dist <= reach:
                        ev = dict(kind=kind, dist=max(0.0, round(dist, 1)))
                        if kind == "limit":
                            ev["kmh"] = value
                        if kind == "crossing":
                            ev["signals"] = bool(value)
                        out.append(ev)
            v = self._limit(k, a0)
            if v and v != last_limit:
                if last_limit is not None:
                    out.append(dict(kind="limit", dist=float(i0 - near), kmh=v))
                last_limit = v
            if lane["o"]:
                if round_at is None:
                    round_at = dict(kind="roundabout", dist=float(i0 - near), length=float(i1 - i0))
                    out.append(round_at)
                else:
                    round_at["length"] = i1 - near - round_at["dist"]
            rw = lane.get("rw")
            if rw and lane["t"] == 0:
                along = self._along(k)
                for p in range(len(rw)):
                    s = along[p * 5]
                    if a0 <= s <= a1 or (p == 0 and a0 < 6):
                        width, ours = rw[p]
                        # away from the ends of the lane, where the cross-section is cut off by the junction
                        if s < 8 or s > along[-1] - 8:
                            continue
                        dist = i0 - near + (s - a0)
                        if was and (ours < was[1] or width < was[0] - 2.5):
                            out.append(dict(kind="narrowing", dist=max(0.0, round(dist, 1)), width=width,
                                            lanes=ours, was_width=was[0], was_lanes=was[1]))
                        was = (width, ours)

        for q in out:
            if q["kind"] == "junction":
                i0, i1 = q.pop("_start"), q.pop("_end")
                a = _wrap(heading(min(n - 1, i1 + 7)) - heading(max(0, i0 - 7)))
                q["dist"] = float(max(0, i0 - near))
                q["length"] = float(i1 - i0)
                q["angle"] = round(math.degrees(a))
                q["turn"] = "straight" if abs(a) < 0.55 else "right" if a > 0 else "left"
                q["light"] = any(p["kind"] == "light" and abs(p["dist"] - q["dist"]) < 15 for p in out)

        # bends, from the line itself: heading change every 3 m, over 6 m each side
        group = None
        heads = [(i, heading(i)) for i in range(near, end + 1, 3)]
        for c in range(1, len(heads) - 1):
            i = heads[c][0]
            turn = _wrap(heads[c + 1][1] - heads[c - 1][1]) / 6.0       # rad per metre
            if abs(turn) > 1 / 90:
                if group and (turn > 0) == (group[3] > 0) and i - group[1] <= 6:
                    group[1] = i
                    group[2] = max(group[2], abs(turn))
                else:
                    if group:
                        self._bend(out, group, near, heading)
                    group = [i, i, abs(turn), turn]
        if group:
            self._bend(out, group, near, heading)
        out.sort(key=lambda q: q["dist"])
        return out

    @staticmethod
    def _bend(out, group, near, heading):
        i0, i1, curve, _ = group
        a = _wrap(heading(i1 + 3) - heading(i0 - 3))
        if abs(a) > 0.4:
            out.append(dict(kind="bend", dist=float(max(0, i0 - near)), length=float(i1 - i0 + 3),
                            radius=round(1 / curve, 1), angle=round(math.degrees(a)),
                            side="right" if a > 0 else "left"))

    def places(self, kind, near=None, most=None):
        """[(x, y)] of "gas", "charging", "car_wash", "garage", "station" (petrol station map points),
        "speed_bump"; sorted by distance from `near` if given."""
        out = [(r[0], r[1]) for r in self._places.get(kind, ())]
        if near:
            out.sort(key=lambda p: math.dist(p, near))
        return out[:most] if most else out


_map = None


def load():
    """The shared map; read from citymap.json, built first if that is missing or old."""
    global _map
    if _map is None:
        on = gc.isenabled()
        gc.disable()
        try:
            data = None
            try:
                with open(CACHE) as f:
                    data = json.load(f)
            except (OSError, ValueError):
                pass
            if not data or data.get("v") != VERSION:
                build(quiet=True)
                with open(CACHE) as f:
                    data = json.load(f)
            _map = CityMap(data)
        finally:
            if on:
                gc.enable()
                gc.freeze()         # the map never changes: keep later garbage collections from walking it
    return _map


def lane_at(x, y, yaw):
    return load().lane_at(x, y, yaw)


def lanes_beside(line, near, ahead=120):
    return load().lanes_beside(line, near, ahead)


def ahead(line, near, reach=250):
    return load().ahead(line, near, reach)


def flow(x, y, heading):
    return load().flow(x, y, heading)


def places(kind, near=None, most=None):
    return load().places(kind, near, most)


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        build()
    else:
        print(__doc__)
