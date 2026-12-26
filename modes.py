"""Driving modes, pedal control, lane learning and overtaking. No game or wheel access here."""
import json
import math
import os
from collections import namedtuple

from driver import wrap

NOSE = 2.35
UNDER = 2.0 / 3.6          # aim this far under the speed limit
HERE = os.path.dirname(os.path.abspath(__file__))

# share: of the speed limit.  side, brake: m/s^2.  gas: pedal limit, kp: how eagerly it is pressed.
# gap: metres left to the car in front, headway: plus this many seconds.
# faster: overtake when it gains this much (m/s), None = never.  cut: room needed to a car behind
# in the other lane.  swap: seconds a lane change takes.
Mode = namedtuple("Mode", "name share side brake gas kp gap headway faster cut swap light_room")
MODES = [
    Mode("CHILL", 0.80, 1.5, 1.4, 0.45, 0.14, 3.5, 1.4, None, 99, 4.0, 99),
    Mode("STANDARD", 1.00, 2.0, 1.8, 0.65, 0.18, 3.0, 1.0, 5.0, 12, 3.4, 60),
    Mode("HURRY", 1.00, 2.7, 2.4, 0.85, 0.28, 2.6, 0.7, 2.5, 6, 2.7, 45),
    Mode("MAD MAX", 1.00, 4.4, 4.5, 1.00, 0.50, 3.0, 0.5, 0.8, 2.5, 1.6, 25),
    Mode("ULTIMATE", 1.00, 7.0, 7.5, 1.00, 0.70, 2.4, 0.2, 0.2, 1.0, 1.25, 0),     # MAD MAX, only wilder
]
MAD_MAX, ULTIMATE = MODES[3], MODES[4]
SHOWN = [MODES[0], MAD_MAX, ULTIMATE]       # on the button


BITE = 20.0                # m/s^2 per full brake pedal of this car, see vehicle.py


def foot(brake):
    """Real pedal for a wanted braking of brake * 8 m/s^2. Measured in the game: the Parallax slows by about
    20 m/s^2 per full pedal, up to 15.5, so a little is a lot; a heavy car needs more pedal. Full stays full."""
    return max(8.0 * brake / BITE, 0.4 * brake if brake < 0.7 else 0.28 + 2.4 * (brake - 0.7))


def able(mode, most):
    """This mode, braking no harder than the car can (`most`, m/s^2)."""
    return mode if mode.brake <= 0.75 * most else mode._replace(brake=0.75 * most)


class Pedals:
    """Gas and brake for a wanted speed. Never presses the gas near the ceiling.

    Given `need` (m/s^2 of braking that avoiding a collision takes, 0 = nothing is close) the brake moves like a
    foot: it builds up at about 8 m/s^3 and stays moderate unless we are far above the wanted speed or `need`
    says so. Without `need` (None: the caller cannot tell) it brakes as hard and as fast as the speed asks.

    A target of 0 always ends in a standstill: below 2 m/s it watches how fast the car really slows and presses
    a little more until it does, so it cannot creep on down a slope."""

    def __init__(self):
        self.push = self.acc = self.old = 0.0
        self.calm = None            # speed with the measuring noise taken out
        self.gas = self.brake = 0.0
        self.firm = 0.0             # extra brake for the last metre, because of a slope

    def step(self, speed, target, ceiling, mode, dt, need=None):
        """(gas, brake, hold)"""
        raw = speed
        if self.calm is None:
            self.old = raw
        self.calm = speed = raw if self.calm is None else self.calm + min(1.0, dt / 0.1) * (raw - self.calm)
        self.acc += min(1.0, dt / 0.12) * ((speed - self.old) / max(dt, 1e-3) - self.acc)
        self.old = speed
        target = min(target, ceiling - UNDER)
        if target < 0.3 and abs(speed) < 0.4:
            self.push = self.gas = self.brake = self.firm = 0.0
            return 0.0, 0.0, True
        soon = speed + max(0.0, min(5.0, self.acc)) * 0.35       # where the speed is heading
        e = target - soon
        if abs(e) < 2.0:
            self.push = max(0.0, min(0.5, self.push + 0.06 * e * dt))
        elif e < 0:
            self.push = 0.0
        gas = max(0.0, min(mode.gas, mode.kp * e + self.push)) if e > -0.3 else 0.0
        over = speed - target
        start = 0.45 if self.brake > 0 or target < 3.0 else 0.8      # a little over: coast (but not when stopping)
        brake = 0.24 * (over - 0.45) if over > start else 0.0
        if target < 0.3 and 0 < speed < 2.0:
            slow = 0.5 + 0.6 * speed                                 # m/s^2: gently, and it does end
            self.firm = max(0.0, min(0.5, self.firm + 0.35 * min(2.0, slow + self.acc) * dt))
            brake = max(brake, slow / 8 + self.firm)
        else:
            self.firm = 0.0
        rate = 100.0
        if need is not None:
            brake = min(brake, 0.6 + 0.16 * max(0.0, over - 2.0))
            rate = 1.0 + 1.5 * max(0.0, min(2.0, over - 1.0))          # pedal travel a second, 4 at the very most
        if need is not None and need > 2.5:
            brake = max(brake, min(1.0, need / 7.0))
            rate = 1.5 + 4.0 * (need - 2.5)
        brake = min(1.0, brake)
        if brake > self.brake:
            self.brake = min(brake, self.brake + rate * dt)
        else:
            self.brake = max(brake, self.brake - (4.0 if over < -1.5 else 1.6) * dt)     # free road: let go
        if soon > ceiling - 0.2:
            gas = self.gas = 0.0
        if raw > ceiling - 0.1:
            self.brake = max(self.brake, min(1.0, 0.15 + 0.5 * (raw - ceiling + 0.1)))
        if self.brake > 0.02 or brake > 0.02:             # also while it is only just building up
            self.gas = 0.0
            return 0.0, min(1.0, foot(self.brake)), False
        self.brake = 0.0
        if gas > self.gas:
            self.gas = min(gas, self.gas + (2.2 if need is not None else 5.0) * dt)
        else:
            self.gas = max(gas, self.gas - 3.0 * dt)
        return self.gas, 0.0, False


ROLL, SURE = (float(v) for v in os.environ.get("ROLL", "2.5,0.5").split(","))


class Steady:
    """Makes one calm decision out of the planner's flickering speeds: one low reading alone does not
    brake, and after easing off the gas comes back only when there is really room to go."""

    def __init__(self):
        self.before, self.out, self.braked, self.room = 99.0, 0.0, -9.0, None

    def step(self, now, cap, speed, need=0.0):
        """need: m/s^2 of braking that not hitting something takes. Real danger is believed at once."""
        low, self.before = cap if need > 3.0 else max(cap, self.before), cap
        if low < speed - 0.5:
            self.braked, self.room = now, None
        elif now - self.braked < ROLL and speed > 2.0:          # just eased off: roll on until it is clearly free
            if low > speed + 2.0:
                self.room = self.room or now
            else:
                self.room = None
            if self.room is None or now - self.room < SURE:
                low = min(low, speed + 0.2)
        self.out = min(low, max(self.out, speed) + 0.5)
        return self.out


class Lanes:
    """Remembers where traffic drives and which way, metre by metre. Kept between drives."""
    FILE = os.path.join(HERE, "lanes.json")

    def __init__(self, load=True):
        self.cells, self.limits = {}, {}
        self.city = None            # citymap.CityMap, set by live.Senses when there is one
        if load:
            try:
                with open(self.FILE) as fh:
                    d = json.load(fh)
                self.cells = {tuple(map(int, k.split(","))): v for k, v in d["cells"].items()}
                self.limits = {tuple(map(int, k.split(","))): v for k, v in d["limits"].items()}
            except (OSError, ValueError, KeyError):
                pass

    def save(self):
        with open(self.FILE + ".tmp", "w") as fh:
            json.dump(dict(cells={f"{a},{b}": [round(q, 2) for q in v] for (a, b), v in self.cells.items()},
                           limits={",".join(map(str, k)): v for k, v in self.limits.items()}), fh)
        os.replace(self.FILE + ".tmp", self.FILE)

    def watch(self, things):
        for t in things:
            v = math.hypot(t.vx, t.vy)
            if t.kind != "car" or v < 2.0:
                continue
            ux, uy = t.vx / v, t.vy / v
            if ux * math.cos(t.yaw) + uy * math.sin(t.yaw) < 0.9:
                continue                                   # sliding, reversing or turning hard
            c = self.cells.setdefault((round(t.x), round(t.y)), [0.0, 0.0, 0])
            c[0], c[1], c[2] = c[0] * 0.9 + ux, c[1] * 0.9 + uy, min(99, c[2] + 1)

    def flow(self, x, y, h):
        """1 traffic goes our way here, -1 it comes towards us or crosses, 0 never seen."""
        ux, uy, out = math.cos(h), math.sin(h), 0
        for i in (0, -1, 1):
            for j in (0, -1, 1):
                c = self.cells.get((round(x) + i, round(y) + j))
                if c:
                    n = math.hypot(c[0], c[1])
                    d = (c[0] * ux + c[1] * uy) / n if n > 0.3 else -1
                    if d < 0.3:
                        return -1
                    if d > 0.9:
                        out = 1
        return out

    def open(self, base, near, d, length):
        """Has traffic been seen going our way, and only our way, `d` metres to the right?"""
        good = total = 0
        for j in range(near + 4, min(len(base) - 2, near + int(length)), 2):
            h = math.atan2(base[j + 1][1] - base[j - 1][1], base[j + 1][0] - base[j - 1][0])
            f = self.flow(base[j][0] - d * math.sin(h), base[j][1] + d * math.cos(h), h)
            if f < 0:
                return 0.0
            good += f
            total += 1
        return good / total if total > 8 else 0.0

    @staticmethod
    def _spot(x, y, h):
        return round(x / 8), round(y / 8), round(h / (math.pi / 2)) % 4

    def learn_limit(self, x, y, yaw, limit):
        self.limits[self._spot(x, y, yaw)] = limit

    def limit_speed(self, base, near, now_limit, brake, over=0.0):
        """Brake in time for lower limits met on earlier drives."""
        best = (now_limit + over) / 3.6 - UNDER
        for j in range(near + 4, len(base) - 2, 4):
            h = math.atan2(base[j + 1][1] - base[j][1], base[j + 1][0] - base[j][0])
            q = self.limits.get(self._spot(*base[j], h))
            if q and q < now_limit:
                v = (q + over) / 3.6 - UNDER
                best = min(best, math.sqrt(v * v + 2 * brake * 0.7 * max(0.0, j - near - 14)))
        return best


class LaneKeeper:
    """Where to drive relative to the GPS line: 0 on it, otherwise metres to the right."""

    def __init__(self, lanes):
        self.lanes = lanes
        self.a = self.b = 0.0
        self.p, self.length = 1.0, 1.0
        self.cap, self.note, self.slow = 99.0, "", 0
        self.lead_v = 0.0
        self.held = 99.0            # the speed the car in front leaves us
        self.borrowed = False       # in a lane that is not known to go our way

    def offset(self, ahead=0.0):
        q = max(0.0, min(1.0, (self.p + ahead) / self.length))
        return self.a + (self.b - self.a) * q * q * (3 - 2 * q)

    @property
    def busy(self):
        return self.p < self.length

    def begin(self, target, speed, mode):
        self.a, self.b, self.p = self.offset(), target, 0.0
        wide = max(1.0, 1.12 * math.sqrt(abs(target - self.a) / 3.3))              # two lanes at once take longer
        self.length = max(10.0 if mode.name == "ULTIMATE" else 13.0, speed * mode.swap * (1 + 0.012 * max(0.0, speed - 20)) * wide)
        self.slow = 0

    def shape(self, base, near, target=None, speed=0.0, mode=None):
        """The line to drive. With a target: the line it would be if we changed lane now."""
        k = self
        if target is not None:
            k = LaneKeeper(self.lanes)
            k.a = k.b = self.offset()
            k.begin(target, speed, mode)
        elif not self.busy and abs(self.b) < 0.02:
            return base
        out, n = [], len(base)
        for j, (x, y) in enumerate(base):
            i, m = max(0, j - 2), min(n - 1, j + 2)
            h = math.atan2(base[m][1] - base[i][1], base[m][0] - base[i][0])
            d = k.offset(j - near)
            out.append((x - d * math.sin(h), y + d * math.cos(h)))
        return out

    def rebase(self, old, new, x, y):
        """The game moved its line to another lane: keep driving where we are."""
        if len(old) < 50 or len(new) < 50:
            return
        at = min(range(len(new)), key=lambda i: math.dist(new[i], (x, y)))
        d = []
        for j in range(at + 6, min(at + 40, len(new) - 1), 5):
            i = min(range(1, len(old) - 1), key=lambda i: math.dist(old[i], new[j]))
            h = math.atan2(old[i + 1][1] - old[i - 1][1], old[i + 1][0] - old[i - 1][0])
            d.append(-(new[j][0] - old[i][0]) * math.sin(h) + (new[j][1] - old[i][1]) * math.cos(h))
        if len(d) < 4:
            return
        mid = sorted(d)[len(d) // 2]
        if abs(mid) > 1.0 and max(d) - min(d) < 0.9 and abs(mid) < 8:
            self.a -= mid
            self.b -= mid
            if not self.busy and abs(self.b) < 0.6:
                self.a = self.b
                self.begin(0.0, 8.0, MODES[1])

    @staticmethod
    def straight(base, near):
        """Metres until the route bends away."""
        h0 = None
        for j in range(near, len(base) - 4, 3):
            h = math.atan2(base[j + 4][1] - base[j][1], base[j + 4][0] - base[j][0])
            if h0 is None:
                h0 = h
            elif abs(wrap(h - h0)) > 0.35:
                return j - near
        return len(base) - near

    def gap_ok(self, base, near, x, y, speed, things, d, mode):
        i, m = max(0, near - 2), min(len(base) - 1, near + 3)
        h = math.atan2(base[m][1] - base[i][1], base[m][0] - base[i][0])
        c, s = math.cos(h), math.sin(h)
        mine = -(x - base[near][0]) * s + (y - base[near][1]) * c
        for t in things:
            dx, dy = t.x - x, t.y - y
            along, side = dx * c + dy * s, mine - dx * s + dy * c
            coming = t.vx * c + t.vy * s
            if 0 < along < 160 and coming < -1.0:            # it would meet us in there
                if abs(side - d) < 0.95 + t.wide + 0.4 and along - t.half - NOSE < (speed - coming) * 2.3:
                    return False
                continue
            if not -70 < along < 14:
                continue
            drift = -t.vx * s + t.vy * c
            if min(abs(side - d), abs(side + drift * 1.2 - d)) > 0.95 + t.wide + 0.4:
                continue
            tv = t.vx * c + t.vy * s
            if along > 0:
                if along - t.half - NOSE < 1.5 + max(0.0, speed - tv) * 1.2:
                    return False
            elif -along - t.half - NOSE < mode.cut + max(0.0, tv - min(speed, self.held + 3.0)) * 2.2:
                return False
        return True

    def way_ok(self, base, near, x, y, speed, things, d, mode):
        """gap_ok for the lane at d and for every lane crossed on the way there."""
        steps = max(1, round(abs(d - self.b) / 3.2))
        return all(self.gap_ok(base, near, x, y, speed, things, self.b + (d - self.b) * k / steps, mode)
                   for k in range(1, steps + 1))

    @staticmethod
    def empty(base, near, d, speed, things):
        """Nothing comes towards us or stands in the lane `d` metres to the right, for long enough to pass."""
        far, still = max(55.0, speed * 5.0), max(35.0, speed * 3.0)
        for t in things:
            j = min(range(max(0, near - 10), min(len(base) - 1, near + 165), 5),
                    key=lambda i: (base[i][0] - t.x) ** 2 + (base[i][1] - t.y) ** 2)
            h = math.atan2(base[j + 1][1] - base[j][1], base[j + 1][0] - base[j][0])
            side = -(t.x - base[j][0]) * math.sin(h) + (t.y - base[j][1]) * math.cos(h)
            along = t.vx * math.cos(h) + t.vy * math.sin(h)
            reach = far + max(0.0, -along) * 5.0 if along < -0.5 else still
            if abs(side - d) < 2.2 and -8 < j - near < reach and along < max(2.0, speed * 0.4):
                return False
        return True

    def candidates(self, base, near, need, mode):
        """[(metres to the right, how surely traffic there goes our way)], left first. From the city map
        where it knows the road (oncoming lanes: 0), otherwise from what traffic has shown."""
        city = getattr(self.lanes, "city", None)
        bold = mode.name == "ULTIMATE"
        if city:
            if not bold and any(q["dist"] < need + 60 and (q["kind"] == "narrowing" or q["kind"] == "junction"
                                                           and q["turn"] != "straight") for q in city.ahead(base, near, need + 60)):
                return []                                       # not just before a turn or where it gets narrow
            found = city.lanes_beside(base, near, need)
            if found:
                kinds = ("Driving", "Bike", "Parking") if bold else ("Driving",)
                out = [(q["offset"], 1.0 if q["direction"] == "same" and q["type"] == "Driving" else 0.0) for q in found
                       if q["type"] in kinds and (q["whole"] or bold and q["metres"] >= 30) and 1.7 < abs(q["offset"]) < (7.6 if bold else 5.0)]
                if bold:                                        # and simply beside us, if nothing is there
                    out += [(w, 0.0) for w in (-3.0, 3.0) if all(abs(w - o) > 1.0 for o, _ in out)]
                return out
        if bold:
            return [(w, self.lanes.open(base, near, w, need)) for w in (-3.0, -3.3, -3.6, 3.0, 3.3, 3.6)] + [(-6.2, 0.0), (6.2, 0.0)]
        return [(w, self.lanes.open(base, near, w, need)) for w in (-3.0, -3.3, -3.6, 3.0, 3.3, 3.6)]

    def decide(self, base, near, x, y, speed, things, cap, lead, want, light_m, mode, safe):
        """Start a lane change if it helps and is safe. `safe(path)` gives the speed traffic allows there."""
        self.cap, self.note = 99.0, "changing lane" if self.busy else ""
        self.held = 99.0
        bend = self.straight(base, near)
        bold = mode.name == "ULTIMATE"
        need = max(32.0, speed * 3.2) if bold else max(45.0, speed * 4.5)
        if self.borrowed and abs(self.b) > 0.3 and not self.empty(base, near, self.b, speed * 0.6, things):
            if self.way_ok(base, near, x, y, speed, things, 0.0, mode):
                self.begin(0.0, speed, mode)                # someone is coming: back in, now
                self.borrowed, self.note = False, "back to the GPS lane"
            else:
                self.cap, self.note = max(0.0, speed - 4.0), "dropping back in"
            return
        if self.busy:
            return
        if abs(self.b) > 0.3:                                   # out of the GPS lane: get back when we can
            back = safe(self.shape(base, near, 0.0, speed, mode))
            if bend < need + 40 or min(back, want) >= min(cap, want) - 0.5:
                if self.way_ok(base, near, x, y, speed, things, 0.0, mode) and (back > 3.0 or back >= cap - 0.5):
                    self.begin(0.0, speed, mode)
                    self.note = "back to the GPS lane"
                elif bend < need + 40:
                    self.cap = math.sqrt(2 * mode.brake * max(0.0, bend - 18))
                    self.note = "waiting to merge"
            if not bold or self.busy or bend < need + 40 or cap > 16.0:
                return                                          # ULTIMATE goes on weaving from lane to lane
        held_up = (mode.faster is not None and lead is not None and lead.kind == "car" and want - cap > mode.faster)
        # Never swing out late around a car that is braking or already close and stopped.
        tv = math.hypot(lead.vx, lead.vy) if lead is not None else 0.0
        braking, self.lead_v = self.lead_v - tv > 0.2, tv
        close = lead is not None and tv < 2.0 and (math.hypot(lead.x - x, lead.y - y) - lead.half - NOSE
                                                   < 0.9 * max(9.0 if bold else 13.0, speed * mode.swap))
        held_up = held_up and not braking and not close
        self.slow = self.slow + 1 if held_up else 0
        if (self.slow < (2 if bold else 4) or bend < need + (12 if bold else 60)
                or (light_m is not None and light_m < mode.light_room) or speed < (0.0 if bold else 2.5)):
            return
        best, self.held = None, cap
        for w, seen in sorted(self.candidates(base, near, need, mode), key=lambda q: abs(q[0] - self.b) > 4.4):
            if abs(w - self.b) < 1.5:
                continue
            wild = seen < 0.55 and bold and self.empty(base, near, w, speed, things)
            if (seen < 0.55 and not wild) or not self.way_ok(base, near, x, y, speed, things, w, mode):
                continue
            v = safe(self.shape(base, near, w, speed, mode))
            if abs(w - self.b) > 4.4 and (best or speed > 25 or min(v, want) < cap + 4.0):
                continue                                        # two lanes at once only when one does not do
            if min(v, want) > cap + mode.faster and (best is None or (min(v, want), seen) > best[:2]):
                best = (min(v, want), seen, w)
        if best:
            self.begin(best[2], speed, mode)
            self.borrowed = best[1] < 0.55
            self.note = "overtaking"
