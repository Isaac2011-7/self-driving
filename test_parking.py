"""Offline test of parking.py: a car with steering and pedal lag, true shapes for contacts. No game.

  python test_parking.py            all cases, both cars
  python test_parking.py NAME -v    cases whose name contains NAME, with a trace
"""
import math
import sys
import time

import parking
from maneuver import point_gap, rect_gap, wrap
from world import Thing

CARS = dict(Halcyon=dict(wheelbase=3.21, rear=1.57, tyre=35.0, half=2.56, width=1.11),
            Parallax=dict(wheelbase=2.94, rear=1.39, tyre=38.0, half=2.42, width=1.04))
BOX = (0.0, 0.0, 0.0)           # traffic goes +x, the kerb is to the right (+y)
DT = 1 / 60


def line(x0, y0, x1, y1, r=0.25, step=0.4):
    n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
    return [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n, r) for i in range(n + 1)]


def car(x, y=0.0, yaw=0.0):
    return Thing("car", x, y, yaw, half=2.4, wide=1.0)


KERB = line(-50, 2.5, 30, 2.5)
FAR = line(-50, -9.0, 30, -9.0)
STREET = KERB + FAR


def cases():
    out = []

    def add(name, start, walls=STREET, things=(), box=BOX, refuse=False):
        out.append((name, start, list(walls), list(things), box, refuse))

    for x, y, a in ((-45, -3.2, 0), (-30, -3.2, 0), (-20, 0, 0), (-14, -3.2, 0), (-9, -3.2, 0), (-25, -5.5, 8), (-18, -1, -10)):
        add(f"kerb from {-x} m, {y}", (x, y, math.radians(a)))
    for x, y, a in ((0, -2.6, 0), (0.5, -1.2, 0), (0, -0.8, 0), (1.6, 0.2, 0), (-1.8, -0.2, 0), (0, 0, 17), (0.6, 0.55, -6),
                    (3.5, -3.0, 10), (6, -3.2, 0)):
        add(f"bad stop {x},{y},{a}", (x, y, math.radians(a)))
    for gap, label in ((6.3, "between cars"), (5.9, "tight between cars")):
        cars = [car(-gap), car(gap)]
        for x, y in ((-30, -3.2), (-12, -3.2), (0, -2.8), (-9, -2.6), (7, -3.0)):
            add(f"{label} from {x},{y}", (x, y, 0), things=cars)
    add("car in front only", (-20, -3.2, 0), things=[car(5.6)])
    add("car behind only", (-20, -3.2, 0), things=[car(-5.6)])
    for deg in (20, 45, -30):
        add(f"angled box {deg}", (-22, -3.5, 0), walls=FAR + line(-50, 6.5, 30, 6.5), box=(0, 0, math.radians(deg)))
    add("bay at 90", (-18, -5.0, 0), walls=line(-50, -12, 30, -12) + line(-20, 5, 20, 5), box=(0, 0, math.pi / 2))
    add("facing the other way", (20, -3.2, math.pi))
    add("facing the other way, near", (6, -3.0, math.pi))
    add("box on the far side", (-25, 4.5, 0), walls=line(-50, -2.5, 30, -2.5) + line(-50, 9, 30, 9))
    add("narrow street, kerb close", (-20, -2.6, 0), walls=line(-50, 1.9, 30, 1.9) + line(-50, -5.0, 30, -5.0))
    add("post behind the box", (-20, -3.2, 0), walls=STREET + [(-3.3, 0.9, 0.2)])
    add("post past the box", (-20, -3.2, 0), walls=STREET + [(3.4, -0.4, 0.2)])
    add("person on the pavement", (-20, -3.2, 0), things=[Thing("person", 1.0, 2.1)])
    add("car standing in the box", (-20, -3.2, 0), things=[car(0.5)], refuse=True)
    add("wall across the box", (-12, -3.2, 0), walls=STREET + line(0, -1.3, 0, 2.5), refuse=True)
    return out


def contact(x, y, yaw, spec, walls, things):
    me = (x, y, math.cos(yaw), math.sin(yaw), spec["half"], spec["width"])
    for wx, wy, r in walls:
        if point_gap(wx, wy, *me) - r < 0:
            return "wall"
    for t in things:
        if t.kind == "person":
            if point_gap(t.x, t.y, *me) - t.wide < 0:
                return "person"
        elif rect_gap(me, (t.x, t.y, math.cos(t.yaw), math.sin(t.yaw), t.half, t.wide)) < 0:
            return "car"
    return ""


class Car:
    """Rear axle bicycle. Pedals arrive 0.1 s late, the wheel turns at 420/s with a lag, the game's gears:
    after a stop a fresh press of the brake drives back, and then the gas brakes."""

    def __init__(self, x, y, yaw, spec):
        self.spec, self.yaw, self.speed, self.angle, self.goal = spec, yaw, 0.0, 0.0, 0.0
        self.rx, self.ry = x - spec["rear"] * math.cos(yaw), y - spec["rear"] * math.sin(yaw)
        self.gear, self.queue, self.gas, self.brake, self.down = 1, [(0, 0, False)] * 6, 0.0, 0.0, (False, False)

    def pose(self):
        return (self.rx + self.spec["rear"] * math.cos(self.yaw), self.ry + self.spec["rear"] * math.sin(self.yaw), self.yaw)

    def step(self, wheel, gas, brake, hold):
        self.queue.append((gas, brake, hold))
        gas, brake, hold = self.queue.pop(0)
        self.gas += (gas - self.gas) * DT / 0.06
        self.brake += (brake - self.brake) * DT / 0.06
        down = (gas > 0.01, brake > 0.01)
        if abs(self.speed) < 0.05:
            if down[0] and not self.down[0]:
                self.gear = 1
            elif down[1] and not self.down[1]:
                self.gear = -1
        self.down = down
        push, slow = (self.gas, self.brake) if self.gear > 0 else (self.brake, self.gas)
        v = self.speed * self.gear
        if v < -0.05:                                   # rolling against the gear: the pedal only brakes
            slow, push = slow + push, 0.0
        back = self.gear < 0                            # measured on 22 Dec: 11 m/s^2 per brake pedal, the gas brakes 14
        a = max(0.0, (11 if back else 7) * push - 0.3)
        drag = min(15.5, (14 if back else 20) * slow) + (6.0 if hold else 0.0) + 0.15
        sign = math.copysign(1.0, self.speed) if self.speed else 0.0
        new = self.speed + self.gear * a * DT - sign * drag * DT
        if self.speed and new * self.speed < 0 or not self.speed and (hold or a < 0.15):
            new = 0.0
        self.speed = new
        self.goal += max(-420 * DT, min(420 * DT, wheel - self.goal))
        self.angle += (self.goal - self.angle) * DT / 0.08
        tyre = math.radians(self.angle * self.spec["tyre"] / 450)
        turn = self.speed * DT * math.tan(tyre) / self.spec["wheelbase"]
        self.rx += self.speed * DT * math.cos(self.yaw + turn / 2)
        self.ry += self.speed * DT * math.sin(self.yaw + turn / 2)
        self.yaw = wrap(self.yaw + turn)


def run(case, spec, trace=False):
    name, start, walls, things, box, refuse = case
    me = Car(*start, spec)
    park = parking.Park(box, spec, 0.0)
    plans, real = [], parking.plan

    def timed(*a, **k):
        t = time.perf_counter()
        out = real(*a, **k)
        plans.append(time.perf_counter() - t)
        if trace:
            print("  plan", out[1] or [(w, round(len(p) * parking.STEP, 1)) for w, p in out[0]],
                  "from", [round(v, 2) for v in a[0]], f"{1000 * plans[-1]:.0f} ms")
        return out
    parking.plan = timed
    hit, now, n = "", 0.0, 0
    while now < 120 and not park.result:
        x, y, yaw = me.pose()
        wheel, gas, brake, hold = park.step(now, x, y, yaw, me.speed, me.angle, walls, things)
        me.step(wheel, gas, brake, hold)
        if n % 3 == 0:
            hit = hit or contact(*me.pose(), spec, walls, things)
        if trace and n % 60 == 0:
            print(f"  t={now:4.1f} x={x:6.2f} y={y:6.2f} yaw={math.degrees(yaw):6.1f} v={me.speed:5.2f} "
                  f"leg {park.i} {park.phase} room {park.limit:.1f}")
        now, n = now + DT, n + 1
    parking.plan = real
    ok, u, v, e, percent = parking.correct(me.pose(), box)
    return dict(name=name, result=park.result or "timeout", ok=ok, u=abs(u), v=abs(v), e=math.degrees(abs(e)),
                percent=percent, t=now, moves=park.moves, hit=hit, plan=max(plans, default=0), refuse=refuse)


if __name__ == "__main__":
    only = next((a for a in sys.argv[1:] if a != "-v"), "")
    for label, spec in CARS.items():
        rows = [run(c, spec, "-v" in sys.argv) for c in cases() if only in c[0]]
        print(f"\n== {label}: {len(rows)} cases")
        for r in rows:
            print(f"{r['name'][:34]:34s} {r['result'][:40]:40s} {r['percent']:3.0f}% along {r['u']:.2f} across {r['v']:.2f} "
                  f"angle {r['e']:4.1f} {r['t']:5.1f}s {r['moves']} moves plan {1000 * r['plan']:.0f} ms {r['hit']}")
        want = [r for r in rows if not r["refuse"]]
        good = [r for r in want if r["result"] == "ok" and r["ok"]]
        fine = [r for r in good if r["u"] <= 0.25 and r["v"] <= 0.15 and r["e"] <= 3]
        if good:
            mean = lambda k: sum(r[k] for r in good) / len(good)
            print(f"accepted by the rule {len(good)}/{len(want)}, within 0.25/0.15/3 {len(fine)}/{len(want)}, "
                  f"contacts {sum(bool(r['hit']) for r in rows)}, refused as they should "
                  f"{sum(r['refuse'] and r['result'] not in ('ok', 'timeout') for r in rows)}/{sum(r['refuse'] for r in rows)}")
            print(f"mean along {mean('u'):.2f} across {mean('v'):.2f} angle {mean('e'):.1f} time {mean('t'):.1f} s "
                  f"moves {mean('moves'):.1f}, longest plan {1000 * max(r['plan'] for r in rows):.0f} ms")
