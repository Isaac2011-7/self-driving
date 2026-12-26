"""The rules for other cars, one by one, from the real hits of 22 December. No game needed; seconds."""
import math
import os
import sys

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import style
import unstick
import world
from modes import Steady
from world import Thing

SPEC = dict(half=2.42, width=1.04, wheelbase=2.94, rear=1.39, tyre=38.0)
ROAD = [(float(i), 0.0) for i in range(-20, 200)]
BEND = [(float(i), 0.0) for i in range(-20, 4)] + [(4 + 12 * math.sin(k / 12), 12 * (1 - math.cos(k / 12))) for k in range(20)]
bad = 0


def check(name, good, note=""):
    global bad
    bad += not good
    print("PASS" if good else "FAIL", name, note)


def need(speed, things, path=ROAD, y=0.0, yaw=0.0, tyre=0.0):
    return unstick.clash(0.0, y, yaw, tyre, path, 20, speed, things, SPEC)[0] if hasattr(unstick, "clash") else 0.0


car = lambda x, y, yaw=0.0, v=0.0, **k: Thing("car", x, y, yaw, v * math.cos(yaw), v * math.sin(yaw), **k)
# (name, braking needed, from, to)
for name, got, lo, hi in (
        ("nobody near", need(20, []), 0, 0),
        ("17:26:28 standing car half in our way, 48 km/h: brake", need(13.4, [car(16, 1.7)]), 4, 14),
        ("the same car far off: not yet", need(13.4, [car(60, 1.7)]), 0, 2),
        ("standing car well beside us: go", need(13.4, [car(16, 2.6)]), 0, 0),
        ("17:27:54 behind the line in a swerve, into the car beside", need(20, [car(6, -1.7, v=11)], y=0.0, yaw=-0.05), 4, 14),
        ("next lane, slower, straight on: go", need(20, [car(8, -3.0, v=11)]), 0, 0),
        ("17:06:43 slow car on the outside of our bend, its tail in our way", need(7, [car(7.2, -0.9, 0.35, 2.0)], BEND), 2, 14),
        ("car in front at our speed: go", need(12, [car(8, 0, v=12)]), 0, 0),
        ("car behind us, faster: braking would not help", need(8, [car(-7, 0, v=14)]), 0, 0),
        ("17:06:46 against its corner, it moves because we push: stop", need(0.5, [car(4.6, -1.5, 0.3, 0.6)]), 2, 14),
        ("oncoming in its own lane: go", need(14, [car(30, -3.2, math.pi, 12)]), 0, 0)):
    check(name, lo <= got <= hi, f"({got:.0f} m/s2)")

try:
    s = Steady()
    s.step(0.0, 20.0, 9.0, 0.0)
    out = s.step(0.1, 4.0, 9.0, 8.0)
except TypeError:
    out = 99.0
check("14:55:37 one low reading that is a real danger is believed", out < 5.0, f"({out:.1f} m/s)")

g = style.Weaver(SPEC)
g.plan(0.0, ROAD, 20, 0.0, 0.0, 0.0, 20.0, [], [])
g.geo.prev = [(x, 1.6) for x, _ in ROAD]                        # the line has long gone over, the car has not
line = g.plan(0.1, ROAD, 20, 0.0, 0.0, 0.0, 20.0, [car(35, -1.0, v=15)], [])[0]
check("17:27:54 the plan starts from where the car is", abs(line[20][1]) < 0.7, f"({line[20][1]:.1f} m beside it)")

print("all passed" if not bad else f"{bad} failed")
sys.exit(bad > 0)