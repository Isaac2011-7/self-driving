"""Natural steering motion and the motor control that follows it.

Drivers steer in overlapping strokes whose speed is bell shaped: a soft start,
fastest in the middle, a soft finish. A stroke is (start s, duration s, degrees).
Angles are right positive, 0 is wheel centre.
"""
import math

MAX_FORCE = 45.0     # percent of motor strength
MAX_SPEED = 800.0    # degrees per second; faster than this is a fault
FIGHT_SEC = 0.35


def stroke(t, start, dur, deg):
    """Angle and speed of one minimum-jerk stroke."""
    x = (t - start) / dur
    if x <= 0:
        return 0.0, 0.0
    if x >= 1:
        return deg, 0.0
    return deg * x**3 * (10 - 15 * x + 6 * x * x), deg / dur * 30 * x * x * (1 - x)**2


def path(strokes, t):
    parts = [stroke(t, *s) for s in strokes]
    return sum(p[0] for p in parts), sum(p[1] for p in parts)


def change(strokes, at=0.0, size=1.0, time=1.0):
    return [(at + s * time, d * time, a * size) for s, d, a in strokes]


# Turn in, tighten, ease off mid-corner, unwind in two strokes, settle.
CORNER = [(0, 1.4, 150), (0.7, 1.2, 80), (2.3, 0.9, -12), (2.9, 1.5, -150), (3.6, 1.3, -76), (4.7, 0.7, 8)]
LANE = [(0, 0.9, 22), (0.7, 1.2, -42), (1.7, 1.0, 24), (2.6, 0.7, -4)]
KEEP = [(0, 0.6, 4), (1.0, 0.7, -7), (2.1, 0.6, 3)]
MOVES = {
    "Right corner": CORNER,
    "Left corner": change(CORNER, size=-0.8, time=1.15),
    "Lane change": change(LANE, size=-1) + change(LANE, at=4.0),
    "City drive": (KEEP + change(CORNER, at=3.2) + change(KEEP, at=9.0, size=-1)
                   + change(LANE, at=12.0, size=-1) + change(CORNER, at=16.0, size=-0.8, time=1.15)
                   + change(KEEP, at=22.5)),
}


class Servo:
    """Turns a wanted angle and speed into motor force, and notices a driver's hands."""

    def __init__(self, t, pos, sign=0):
        self.t0 = self.last_t = t
        self.start = self.last = pos
        self.sign = sign            # which way positive force turns; 0 = find out
        self.vel = self.i = self.fight = 0.0
        self.stop = None            # reason, once stopped

    def _halt(self, why):
        self.stop = why
        return 0.0

    def measure(self, t, pos):
        dt = min(max(t - self.last_t, 1e-3), 0.05)
        self.vel += 0.4 * ((pos - self.last) / dt - self.vel)
        self.last, self.last_t = pos, t
        if abs(self.vel) > MAX_SPEED:
            self._halt("Stopped: the wheel moved too fast.")
        return dt

    def find_sign(self, t, pos):
        """Push softly, a little harder each moment, until the wheel moves 2 degrees."""
        self.measure(t, pos)
        off = pos - self.start
        if abs(off) > 2.0:
            self.sign = 1 if off > 0 else -1
            return 0.0
        f = (t - self.t0) * 20.0
        if f > 30.0:
            return self._halt("The wheel did not move. Check its power adapter, or let go of it.")
        return f

    def follow(self, t, pos, want, want_vel):
        dt = self.measure(t, pos)
        if self.stop:
            return 0.0
        err = want - pos
        closing = self.vel * (1 if err > 0 else -1)
        # Off target and not catching up: someone is holding or turning it.
        held = abs(err) > 12.0 + 0.05 * abs(want_vel) and closing < 15.0
        self.fight = self.fight + dt if held else max(0.0, self.fight - dt)
        if self.fight > FIGHT_SEC:
            return self._halt("Stopped: you took over the wheel.")
        self.i = max(-10.0, min(10.0, self.i + 3.0 * err * dt))
        f = 2.0 * err + self.i + 0.12 * (want_vel - self.vel) + 0.03 * want_vel + 6.0 * math.tanh(want_vel / 15.0)
        return self.sign * max(-MAX_FORCE, min(MAX_FORCE, f))


class Run:
    """Centre the wheel, then play one move."""

    def __init__(self, t, pos, strokes, sign=0):
        self.servo = Servo(t, pos, sign)
        self.strokes, self.begin = strokes, None
        self.length = max(s + d for s, d, _ in strokes)
        self.result, self.log = None, []

    def step(self, t, pos):
        s, want = self.servo, pos
        if not s.sign:
            f = s.find_sign(t, pos)
        else:
            if self.begin is None:
                self.settle = max(0.4, abs(pos) / 120.0)
                self.begin, self.home = t + self.settle, pos
            tt = t - self.begin
            home, hv = stroke(tt, -self.settle, self.settle, -self.home)
            want, wv = path(self.strokes, tt)
            want, wv = want + self.home + home, wv + hv
            f = s.follow(t, pos, want, wv)
            if tt > self.length + 0.4 and not s.stop:
                self.result = (True, "Done.")
                f = 0.0
        self.log.append((t, want, pos, f))
        if s.stop:
            self.result = (False, s.stop)
        return f
