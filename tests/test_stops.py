"""Stopping, checked without the game: a target of 0 ends in a standstill in every mode, on the flat, on a slope and with a
car that creeps, without a jab; and a stop at a box ends in it.   python test_stops.py [code folder]   (seconds)

Brake, gas and slope as measured in the real drive of 22 Dec, 17:18: there it rolled on for 35 s at 0.55 to 0.77 m/s
with target 0, because the road pushed with about 0.6 m/s^2 and the brake was all but let go below 0.8 m/s."""
import math
import os
import sys

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import modes

bad = 0


def check(name, ok, more=""):
    global bad
    bad += not ok
    print("PASS" if ok else "FAIL", name, more)


class Car:
    """push: what the road and the idling motor do, m/s^2. The speed is seen a little late, as Car.sense() measures it."""

    def __init__(self, v, push):
        self.v, self.x, self.push, self.seen, self.hard, self.was = v, 0.0, push, [v] * 13, 0.0, 0.0

    def step(self, gas, brake, hold, dt=0.01):
        a = 5.7 * gas + self.push - 0.1
        stop = min(15.5, 20 * brake) + (3.0 if hold else 0.0)
        new = self.v + (a - math.copysign(stop, self.v)) * dt
        if self.v * new <= 0 and abs(a) < stop:
            new = 0.0
        if not hold:                                       # the felt braking; the handbrake only takes the last bit
            self.hard = max(self.hard, (self.v - new) / dt)
        self.v, self.x = new, self.x + new * dt
        self.seen = self.seen[1:] + [self.v]
        return self.seen[0]


def stop(mode, v, push, need):
    car, feet, seen, gas = Car(v, push), modes.Pedals(), v, 0.0
    for n in range(1200):
        g, b, hold = feet.step(seen, 0.0, 99.0, mode, 0.01, need)
        gas = max(gas, g)
        seen = car.step(g, b, hold)
        if n > 60 and car.v == 0 and hold:
            break
    return n / 100, car, gas


for mode in modes.MODES:
    worst, rows = 0.0, []
    for push in (0.0, 0.35, 0.6, 0.85, 1.3, -0.4):
        for v in (0.5, 0.8, 1.5, 3.0):
            for need in (0.0, None):
                secs, car, gas = stop(mode, v, push, need)
                rolled = v * v / 1.2 + 1.2
                if secs > 5 or abs(car.v) > 0.01 or car.x > rolled or car.hard > 1.2 + 1.6 * v or gas > 0:
                    rows.append((push, v, need, f"{secs:.1f} s", f"{car.x:.1f} m", f"{car.hard:.1f} m/s2"))
                worst = max(worst, secs)
    check(f"{mode.name}: target 0 is a standstill", not rows, f"longest {worst:.1f} s" + (f", not: {rows[:4]}" if rows else ""))

# the drive log is on the disk while driving, and a drive that was cut off is kept
import tempfile
import threading
import time

import autopilot as a

here = os.getcwd()
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    os.chdir(folder)
    a.HERE, modes.Lanes.FILE = folder, os.path.join(folder, "lanes_test.json")
    row = (1.0, 2.0, 3.0, 0.1, 5.0, 6.0, 0.0, 1.0, 1.0, 0.0, 0.5, 0.0, "bend", "", -1.0, 50.0, "CHILL", 0.0)
    now = os.path.join(folder, "drive_now.csv")
    count = lambda name: sum(1 for _ in open(name))
    p = a.Autopilot()

    def drive(rows):
        p.on, p.log = True, [row] * rows
        t = threading.Thread(target=p.keep_log, args=(p.log,), daemon=True)
        t.start()
        time.sleep(1.5)
        return t

    if hasattr(p, "keep_log"):
        t = drive(40)
        check("the log is on the disk while driving", count(now) == 41, count(now))
        p.on = False                                       # as if the program was killed: save_log() never runs
        t.join(3)
        drive(5)
        kept = os.listdir("drives")
        check("a drive that was cut off is kept", len(kept) == 1 and count(os.path.join("drives", kept[0])) == 41, kept)
        p.log.append(row)
        time.sleep(1.1 if len(os.listdir("drives")) and kept[0][6:17] == time.strftime("%m%d-%H%M%S") else 0)
        p.save_log()
        check("the end of a drive: one whole file, nothing left over", not os.path.exists(now) and count("last_drive.csv") == 7
              and len(os.listdir("drives")) == 2, os.listdir("."))
    else:
        check("the log is on the disk while driving", False)
    os.chdir(here)

print("all passed" if not bad else f"{bad} FAILED")
sys.exit(bad > 0)
