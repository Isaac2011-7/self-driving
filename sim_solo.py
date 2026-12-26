"""A car alone on route.json, driven by Driver + Pedals. No game or wheel access.

  python sim_solo.py <mode index> <limit km/h | drop>     (drop: 70, then 50 from halfway)
"""
import json
import math
import os
import random
import sys

from driver import Driver, resample, WHEELBASE, WHEEL_PER_TYRE
from modes import MODES, Pedals, Lanes, LaneKeeper, UNDER

DT = 0.01


def off_line(full, at, x, y):
    best = 1e9
    for i in range(max(0, at - 3), min(len(full) - 1, at + 3)):
        (ax, ay), (bx, by) = full[i], full[i + 1]
        dx, dy = bx - ax, by - ay
        q = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy or 1.0)))
        best = min(best, math.hypot(x - ax - q * dx, y - ay - q * dy))
    return best


def run(index, limit_arg):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "route.json")) as fh:
        points = [tuple(p) for p in json.load(fh)]
    full = resample(points, 1.0, 1e9)
    mode = MODES[index]
    drop = limit_arg.startswith("drop")
    limit = 70.0 if drop else float(limit_arg)

    d = Driver(keeper=LaneKeeper(Lanes(load=False)))
    d.side, d.brake = mode.side, mode.brake
    d.reach = float(os.environ.get("REACH", "0"))
    pedals, rng = Pedals(), random.Random(1)

    x, y = points[0]
    q = resample(points, 1.0, 8)
    yaw = math.atan2(q[-1][1] - y, q[-1][0] - x)
    v = t = 0.0
    speeds, pedal_q, steer_q = [0.0] * 10, [(0.0, 0.0, False)] * 10, [0.0] * 8
    at, step, wanted, target = 0, 0, 0.0, 0.0
    worst, spot, top, lat, over, over_at, dropped, settled = 0.0, (0, 0, 0), 0.0, 0.0, 0.0, None, None, None
    drop_from, noise = None, float(os.environ.get("NOISE", "0.25"))
    last, flips = 0, 0
    while t < 900:
        if drop and dropped is None and at >= len(full) // 2 and (
                limit_arg == "drop" or v * 3.6 > 70 * mode.share - 4):     # dropfast: wait until at speed
            dropped, limit, drop_from = t, 50.0, round(v * 3.6, 1)
        if step % 10 == 0:
            at = min(range(at, min(at + 40, len(full))), key=lambda i: math.dist(full[i], (x, y)))
            d.set_route([(x, y)] + full[at + 4:at + 300:5], x, y)
            if at >= len(full) - 9 or (v < 0.2 and t > 20):
                break
        speeds.append(v)
        measured = max(0.0, speeds.pop(0) + rng.uniform(-noise, noise))
        if step % 2 == 0:
            wanted, target = d.plan(x, y, yaw, measured, (limit / 3.6 - UNDER) * mode.share)
        angle, _ = d.smooth(wanted, DT)
        gas, brake, hold = pedals.step(measured, target, limit / 3.6, mode, DT)

        now = 1 if gas > 0 else -1 if brake > 0 else 0
        if now:
            flips += last != 0 and now != last
            last = now

        pedal_q.append((gas, brake, hold))
        g, b, h = pedal_q.pop(0)
        steer_q.append(angle)
        tyre = math.radians(max(-38, min(38, steer_q.pop(0) / WHEEL_PER_TYRE)))
        accel = 5.7 * g - min(15.5, 20 * b) - 0.25 - 0.0006 * v * v
        v = 0.0 if h and v < 0.4 else max(0.0, v + accel * DT)
        turn = v / WHEELBASE * math.tan(tyre)
        yaw += turn * DT
        x += v * math.cos(yaw) * DT
        y += v * math.sin(yaw) * DT
        t += DT
        step += 1

        err = off_line(full, at, x, y)
        if err > worst:
            worst, spot = err, (at, round(x), round(y))
        top, lat = max(top, v), max(lat, abs(v * turn))
        if dropped is not None and settled is None and v <= limit / 3.6:
            settled = t - dropped
        if dropped is None or t - dropped > 2.5:
            if v - limit / 3.6 > over:
                over, over_at = v - limit / 3.6, at
    finished = at >= len(full) - 12
    ok = finished and over <= 0 and worst < 1.6
    return dict(mode=mode.name, limit=limit_arg, ok=ok, finished=finished, metres=at, of=len(full),
                seconds=round(t, 1), top_kmh=round(top * 3.6, 2), avg_kmh=round(at / t * 3.6, 1),
                over_kmh=round(over * 3.6, 2), over_at_m=over_at, worst_off=round(worst, 2),
                worst_at_m_x_y=spot, peak_side=round(lat, 2), flips_min=round(flips / t * 60, 1),
                drop_from=drop_from, settle_s=None if settled is None else round(settled, 2))


if __name__ == "__main__":
    print(json.dumps(run(int(sys.argv[1]), sys.argv[2])))
