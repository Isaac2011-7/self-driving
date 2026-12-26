"""Every car the player got past in a recording: approach, swing out, passing, back in.  python passes.py rec_style.jsonl"""
import collections
import json
import math
import sys

import citymap


def read(fn):
    R = []
    for l in open(fn):
        try:
            R.append(json.loads(l))
        except ValueError:
            pass
    n = len(R)
    for i, r in enumerate(R):
        a, b = R[max(0, i - 5)], R[min(n - 1, i + 5)]
        dt = b["t"] - a["t"]
        ok = 0 < dt < 1 and math.dist((a["x"], a["y"]), (b["x"], b["y"])) < 40
        r["v"] = ((b["x"] - a["x"]) * math.cos(r["yaw"]) + (b["y"] - a["y"]) * math.sin(r["yaw"])) / dt if ok else 0.0
        r["w"] = ((b["yaw"] - a["yaw"] + math.pi) % (2 * math.pi) - math.pi) / dt if ok else 0.0
    return R


def tracks(R):
    """id -> [(sample, ahead, right, speed along us, x, y)]"""
    out, live, nid = collections.defaultdict(list), {}, 0
    for i, r in enumerate(R):
        if "near" not in r:
            continue
        c, s, new = math.cos(r["yaw"]), math.sin(r["yaw"]), {}
        for k, x, y, yw, vx, vy, h in r["near"]:
            if k != "c":
                continue
            d, j = min(((math.dist((x, y), p), q) for q, p in live.items() if q not in new), default=(9, 0))
            if d > 4:
                nid += 1
                j = nid
            new[j] = (x, y)
            dx, dy = x - r["x"], y - r["y"]
            out[j].append((i, dx * c + dy * s, -dx * s + dy * c, vx * c + vy * s, x, y, h))
        live = new
    return out


def main(fn):
    R, m = read(fn), citymap.load()
    t0, P = R[0]["t"], []
    for j, L in tracks(R).items():
        for a, b in zip(L, L[1:]):
            if not (a[1] > 0 >= b[1] and abs(b[2]) < 6 and R[b[0]]["v"] > 4):
                continue
            i = b[0]
            v, tv = R[i]["v"], b[3]
            if tv < -3:
                continue                                    # oncoming
            # when were we behind it in its path, and when did we leave it?
            back = [q for q in L if q[0] <= i and R[i]["t"] - R[q[0]]["t"] < 8]
            behind = [q for q in back if abs(q[2]) < 1.6 and q[1] > 0]
            out = behind[-1] if behind else None
            q = m.lane_at(R[i]["x"], R[i]["y"], R[i]["yaw"]) or {}
            w = [R[k] for k in range(max(0, i - 75), min(len(R), i + 45))]
            P.append(dict(t=round(R[i]["t"] - t0, 1), side="left" if b[2] > 0 else "right", gap=round(abs(b[2]) - 1.11 - 1.0, 2),
                          v=round(v * 3.6), their=round(tv * 3.6), vmin=round(min(k["v"] for k in w) * 3.6), vmax=round(max(k["v"] for k in w) * 3.6),
                          left_at=round(out[1] - out[6] - 2.56, 1) if out else None,
                          lead_time=round(R[i]["t"] - R[out[0]]["t"], 1) if out else None,
                          v_out=round(R[out[0]]["v"] * 3.6) if out else None,
                          brake=round(max(k["brake"] for k in w), 2), gas=round(sum(k["gas"] for k in w) / len(w), 2),
                          side_g=round(max(abs(k["v"] * k["w"]) for k in w), 1),
                          lane=("none" if not q.get("on_lane") else "oncoming" if q.get("oncoming") else q.get("type")),
                          x=round(R[i]["x"]), y=round(R[i]["y"])))
            break
    P.sort(key=lambda p: p["t"])
    return R, P


if __name__ == "__main__":
    R, P = main(sys.argv[1])
    mv = [r for r in R if r["v"] > 3]
    q = lambda L, p: sorted(L)[min(len(L) - 1, int(p * len(L)))] if L else 0
    print("driving %.0f s, median %.0f, 90%% %.0f, top %.0f km/h; full gas %.0f%%, brake %.0f%%" % (
        len(mv) / 30, 3.6 * q([r["v"] for r in mv], .5), 3.6 * q([r["v"] for r in mv], .9), 3.6 * q([r["v"] for r in mv], .999),
        100 * sum(r["gas"] > .9 for r in mv) / len(mv), 100 * sum(r["brake"] > .05 for r in mv) / len(mv)))
    print("passes", len(P))
    for p in P:
        print(" ".join(f"{k}={v}" for k, v in p.items()))
    m = citymap.load()
    c = collections.Counter()
    for r in mv[::3]:
        l = m.lane_at(r["x"], r["y"], r["yaw"])
        c["off road" if not l or not l["on_lane"] else "oncoming" if l["oncoming"] else l["type"]] += 1
    print("where:", {k: f"{100 * v / sum(c.values()):.0f}%" for k, v in c.most_common()})
    json.dump(P, open("passes.json", "w"))