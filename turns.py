"""How the player takes turns and gets out of tight spots.  python turns.py rec_turns.jsonl"""
import json
import math
import sys

from passes import read


def main(fn):
    R = read(fn)
    n, t0 = len(R), R[0]["t"]
    for i, r in enumerate(R):
        a, b = R[max(0, i - 5)], R[min(n - 1, i + 5)]
        dt = b["t"] - a["t"]
        r["a"] = (b["v"] - a["v"]) / dt if 0 < dt < 1 else 0.0
    car = next((r["car"] for r in R if "car" in r), None)
    T, i = [], 0
    while i < n:                                     # a turn: the heading changes by more than 40 degrees
        if R[i]["v"] > 1.5 and abs(R[i]["w"]) > 0.15:
            sg, j, total = (1 if R[i]["w"] > 0 else -1), i, 0.0
            while j < n - 1 and R[j]["w"] * sg > 0.06 and R[j]["v"] > 0.5:
                total += R[j]["w"] * max(0.0, min(0.1, R[j + 1]["t"] - R[j]["t"]))
                j += 1
            if abs(math.degrees(total)) > 40:
                S = R[i:j + 1]
                pre = [r for r in R[max(0, i - 120):i]]
                apex = min(S, key=lambda r: r["v"])
                rad = [r["v"] / abs(r["w"]) for r in S if abs(r["w"]) > 0.1]
                lb = next((r for r in pre if r["brake"] > 0.1), None)
                gas = next((r for r in S if r["gas"] > 0.6 and r["t"] >= apex["t"]), None)
                run = sum(r["v"] / 30 for r in S)
                T.append(dict(t=round(R[i]["t"] - t0, 1), angle=round(math.degrees(total)), secs=round(S[-1]["t"] - S[0]["t"], 1),
                              v_before=round(max((r["v"] for r in pre), default=0) * 3.6), v_in=round(S[0]["v"] * 3.6),
                              v_min=round(apex["v"] * 3.6), v_out=round(S[-1]["v"] * 3.6), r_min=round(min(rad), 1) if rad else None,
                              side=round(max(abs(r["v"] * r["w"]) for r in S), 1), brake=round(max((r["brake"] for r in pre + S)), 2),
                              brake_m=round(sum(r["v"] / 30 for r in pre[pre.index(lb):])) if lb else 0,
                              gas_at=round((gas["t"] - S[0]["t"]) / max(.1, S[-1]["t"] - S[0]["t"]), 2) if gas else None,
                              tyre=round(max(abs(r["tyre"]) for r in S)), hand=max(r["hand"] for r in S),
                              x=round(apex["x"]), y=round(apex["y"])))
            i = j + 1
        else:
            i += 1
    J, i = [], 0
    while i < n:                                     # reversing, or crawling with much steering: a tight spot
        if R[i]["v"] < -0.6:
            j = i
            while j < n - 1 and (R[j]["v"] < 0.3 or R[min(n - 1, j + 30)]["v"] < -0.6):
                j += 1
            back = sum(-r["v"] / 30 for r in R[i:j] if r["v"] < 0)
            still = 0
            k = i
            while k > 0 and R[k]["v"] < 0.5 and R[k]["v"] > -0.6:
                k -= 1
            J.append(dict(t=round(R[i]["t"] - t0, 1), stood=round(R[i]["t"] - R[k]["t"], 1), back_m=round(back, 1), secs=round(R[j]["t"] - R[i]["t"], 1),
                          v=round(min(r["v"] for r in R[i:j + 1]) * 3.6), tyre=round(max((r["tyre"] for r in R[i:j + 1]), key=abs)),
                          turned=round(math.degrees((R[j]["yaw"] - R[i]["yaw"] + math.pi) % (2 * math.pi) - math.pi)),
                          then_kmh=round(max(r["v"] for r in R[j:min(n, j + 60)]) * 3.6), x=round(R[i]["x"]), y=round(R[i]["y"])))
            i = j + 1
        else:
            i += 1
    hits = [(round(r["t"] - t0, 1), r["struck"], round(r["v"] * 3.6)) for r in R if "struck" in r][1:]
    return R, T, J, hits, car


if __name__ == "__main__":
    R, T, J, hits, car = main(sys.argv[1])
    mv = [r["v"] for r in R if abs(r["v"]) > 1]
    print("car", car, "| %.0f s recorded, moving %.0f s, top %.0f km/h" % (R[-1]["t"] - R[0]["t"], len(mv) / 30, 3.6 * max(mv)))
    print("turns", len(T))
    for q in T:
        print(" ".join(f"{k}={v}" for k, v in q.items()))
    print("reversing", len(J))
    for q in J:
        print(" ".join(f"{k}={v}" for k, v in q.items()))
    print("touches", len(hits), hits[:30])
    json.dump(dict(turns=T, tight=J, hits=hits, car=car), open("turns.json", "w"))