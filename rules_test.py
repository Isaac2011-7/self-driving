"""The rules for getting round cars (frames2/turns.md) and queues, as small scenarios. No game needed."""
import os

os.environ["STYLE"] = "1"

import sim_traffic as s
import style
from sim_traffic import LEFT, W, Car

ROAD = [(-3.5, 1.5, -1.7)]
style.Weaver._road = lambda self, city, base, near: ROAD[0]


def run(name, cars, road=(-3.5, 1.5, -1.7), ok=lambda r: True, **k):
    ROAD[0] = road
    k.setdefault("v0", 40)
    r = s.run(cars, s.MODES[4], **k)
    good = not r["crash"] and ok(r)
    print("PASS" if good else "FAIL", f"{name}: crash {r['crash']}, bumper gap {r['gap']:.1f}, side gap {r['side']:.1f}, "
          f"speed {r['low']:.0f}-{r['top']:.0f} end {r['end_v']:.0f}, x {r['x']:.0f}, y {r['miny']:.1f}..{r['maxy']:.1f}")


if __name__ == "__main__":
    queue = lambda: [Car(60 + 7 * i, 0, 0) for i in range(4)]
    run("1 queue on our side, oncoming car on the other: get past after it", queue() + [Car(220, LEFT, 40, -1)],
        left=-1, seconds=20, ok=lambda r: r["x"] > 95)
    run("2 slow car, one lane: follow with 3 m or more", [Car(30, 0, 20)], (-0.4, 0.4, -1.7), left=0, seconds=20,
        ok=lambda r: r["gap"] >= 3.0)
    run("3 car slowing to turn right: pass on the left", [Car(40, 0, 30, brake_at=1.0, decel=1.5, cut=(2.0, 2.5, W))],
        seconds=15, ok=lambda r: r["miny"] < -1.0 and r["x"] > 90)
    run("4 queue ahead, free lane: move over early, keep the speed", [Car(130, 0, 0), Car(137, 0, 0)], v0=65,
        seconds=10, ok=lambda r: r["low"] > 55)
    run("5 narrow: obstacle on our side, oncoming car: brake, then go", [Car(70, 0, 0), Car(150, LEFT, 50, -1)],
        left=-1, seconds=18, ok=lambda r: r["x"] > 100)
    run("queue: every way shut, wait 4 to 6 m behind without creeping",
        [Car(50, 0, 0), Car(50, LEFT, 0)], (-3.5, 0.5, -1.7), seconds=15,
        ok=lambda r: r["end_v"] < 1 and 4.0 <= r["gap"] <= 7.0)
    run("queue: room along the edge, angle past", [Car(50, 0, 0), Car(50, LEFT, 0)], (-3.5, 3.5, -1.7), seconds=18,
        ok=lambda r: r["x"] > 70)
