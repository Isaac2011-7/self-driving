"""Taxi Life self-driving. Turns the real wheel along the game's GPS route.

  python autopilot.py              show the Self-Drive button (F8 also toggles it)
  python autopilot.py --drive 30 --mode 3   engage at once, stop after 30 seconds (testing)

Traffic lights, the speed limit, other cars and people come from live.py. Be ready to brake.
"""
import collections
import csv
import ctypes as C
import gc
import json
import math
import os
import shutil
import sys
import threading
import time
import traceback

import parking
from blackbox import BlackBox, touch
from driver import Driver, wrap
from fares import Fares, approach, length
from finder import GENGINE, module_base
from game import Game, GameLost, find_pid
from live import Senses
from maneuver import Snug, clear
from modes import MAD_MAX, MODES, SHOWN, ULTIMATE, LaneKeeper, Lanes, Pedals, Steady, able
from steering import Servo
from style import Weaver
from rides import NextRide
from scout import Scout
from street import BUMP, Blinkers, bump_speed, police_ahead, signal
from ultimate import Racer
from unstick import Escape, Patience, clash, foresee, touches
from unstick import tight as tight_way
from vehicle import Learner, describe, fit
from wheel import SIGN, Wheel
from world import required

HERE = os.path.dirname(os.path.abspath(__file__))
VK_F8 = 0x77
RIDE_OVER = 19.0            # km/h over the limit with a passenger. It aims 2 below: 11 mph. Above 20 they lose patience
CLOSE = os.path.join(HERE, "close.flag")
ENGAGED = os.path.join(HERE, "driving.flag")         # exists only while self-driving
user32 = C.WinDLL("user32")

# offsets from the game's symbols
THROTTLE_LOCK, TARGET_PEDALS, CURRENT_PEDALS, HANDBRAKE = 0xF8, 0x304, 0x30C, 0x3F1


class Car:
    """Speed measurement and pedals."""

    def __init__(self, game):
        self.g = game
        self.track = collections.deque()
        self.speed = 0.0
        self.control = Pedals()
        self.pedals = (0.0, 0.0)
        self.back = -9.0             # when it last rolled backwards
        self.owned = None

    def sense(self, now):
        s = self.g.state()
        if self.owned and self.owned != tuple(self.g.addr):
            raise GameLost("You changed car.")
        q = self.track
        if not q or (s["x"], s["y"]) != q[-1][1:]:       # the game moves the car once per frame
            q.append((now, s["x"], s["y"]))
        while len(q) > 2 and now - q[0][0] > 0.25:
            q.popleft()
        if len(q) > 3 and now - q[-1][0] < 0.12:
            n = len(q)                                   # slope of a straight-line fit: steadier than two points
            c, z = math.cos(s["yaw"]), math.sin(s["yaw"])
            tm = sum(p[0] for p in q) / n
            dm = sum(p[1] * c + p[2] * z for p in q) / n
            top = sum((p[0] - tm) * (p[1] * c + p[2] * z - dm) for p in q)
            low = sum((p[0] - tm) ** 2 for p in q)
            if low > 1e-4:
                self.speed = top / low
        elif q and now - q[-1][0] > 0.12:
            self.speed = 0.0
        return s

    def take(self):
        self.owned = tuple(self.g.addr)
        self.g.put(self.owned[2] + THROTTLE_LOCK, "2B", 1, 1)

    def press(self, gas, brake, hold=False):
        if self.owned is None:                 # the watchdog let go of them
            raise GameLost("Stopped: the program stalled. You have control.")
        car, _, inp, _ = self.owned
        self.pedals = (gas, brake)
        self.g.put(inp + THROTTLE_LOCK, "2B", 1, 1)      # every time: the game unlocks them after boarding
        self.g.put(inp + TARGET_PEDALS, "4f", gas, brake, gas, brake)
        self.g.put(car + HANDBRAKE, "B", 1 if hold else 0)

    def drive(self, target, ceiling, mode, dt, need=None):
        # Rolling backwards: the gas would only brake, and then be ignored until pressed anew.
        # So stop with the handbrake, all pedals up, and only then press the gas.
        if self.speed < -0.35:
            self.back = time.perf_counter()
        if time.perf_counter() - self.back < 0.2:
            self.press(0.0, 0.0, True)
            return
        gas, brake, hold = self.control.step(self.speed, target, ceiling, mode, dt, need)
        self.press(gas, brake, hold)

    def release(self, park=False):
        """Give the pedals back to the driver. Safe to call at any time."""
        if self.owned:
            car, _, inp, _ = self.owned
            self.owned = None
            try:
                self.g.put(inp + TARGET_PEDALS, "4f", 0, 0, 0, 0)
                self.g.put(inp + THROTTLE_LOCK, "2B", 0, 0)
                if park:
                    self.g.put(car + HANDBRAKE, "B", 1)
            except GameLost:
                pass


class GameFeel:
    """The game's own wheel forces (damper, spring, constant, vibration).

    Off while self-driving: they fight the motor. By hand the wheel feels like a normal car's: REAL.
    A normal car with power steering asks for about 2 Nm in normal driving, at a rim of some 37 cm. The G920's
    is 28 cm, so that is 1.5 Nm (0.65). But the game's spring is at its full force after the smallest turn, where a
    real car's builds up: 0.65 was way too tense (user, 23 December), so 0.25, some 0.6 Nm from 50 km/h on and
    less when slower. The damper is what one feels turning the wheel of a standing car.
    The game saves whatever is set, also the zeros of self-driving, so its own values are no guide."""
    FILE = os.path.join(HERE, "wheel_feel.json")
    REAL, FADE = (0.2, 0.25), 3.0       # damper and spring while driving by hand; seconds until the spring is all there
    turn = 0                        # goes up with every change, which ends a running fade

    def __init__(self, game):
        self.g = game
        self.at = game.get(game.get(module_base(game.pid) + GENGINE, "Q") + 0x228, "Q") + 0x230

    def own(self):
        """The player's values."""
        now = self.g.get(self.at, "4f")
        if not all(0 <= v <= 5 for v in now):
            raise GameLost("Unexpected wheel settings; not touching them.")
        try:
            with open(self.FILE) as fh:
                d = json.load(fh)
            if d["pid"] == self.g.pid:              # a restarted game has its own values back
                return d["values"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return now

    def quiet(self):
        GameFeel.turn += 1
        mine = self.own()
        with open(self.FILE, "w") as fh:
            json.dump(dict(pid=self.g.pid, values=mine), fh)
        self.g.put(self.at, "4f", 0, 0, 0, 0)

    def hand_over(self):
        GameFeel.turn += 1
        _, _, c, w = self.own()
        self.g.put(self.at, "4f", self.REAL[0], 0, c, w)
        threading.Thread(target=self._fade, args=(GameFeel.turn, self.REAL[1]), daemon=True).start()

    def _fade(self, turn, spring):
        try:
            g, t0, q = Game(), time.time(), 0.0
            while q < 1 and GameFeel.turn == turn:
                q = min(1.0, (time.time() - t0) / self.FADE)
                g.put(self.at + 4, "f", spring * q)
                time.sleep(0.05)
            g.close()
        except GameLost:
            pass

    def restore(self):
        """At once, for good: also what stays when this program closes."""
        GameFeel.turn += 1
        self.g.put(self.at, "4f", *self.REAL, *self.own()[2:])
        if os.path.exists(self.FILE):
            os.remove(self.FILE)


def recover():
    """Give back what an earlier run left: its pedals if it was cut off, and the wheel forces."""
    cut_off = os.path.exists(ENGAGED)
    if not cut_off and not os.path.exists(GameFeel.FILE):
        return
    game = Game()
    try:
        GameFeel(game).restore()
        if cut_off:
            game.feed()
            inp = game.addr[2]
            game.put(inp + TARGET_PEDALS, "4f", 0, 0, 0, 0)
            game.put(inp + THROTTLE_LOCK, "2B", 0, 0)
            os.remove(ENGAGED)
    finally:
        game.close()

def ride(patience):
    """ULTIMATE with a passenger: (driving style, km/h over the limit), calmer as their patience runs out."""
    if patience is None or patience >= 55:
        return MAD_MAX, RIDE_OVER
    if patience >= 30:
        return MODES[2], 10.0
    return MODES[0], 0.0


class Fence:
    """Is there scenery in the lane we would like to swerve into?"""

    def __init__(self, room):
        self.room, self.of, self.cells = room, None, {}

    def hits(self, walls, path, near, speed, start=2, reach=45.0):
        if walls is not self.of:
            self.of, self.cells = walls, {}
            for w in walls:
                self.cells.setdefault((int(w[0] // 3), int(w[1] // 3)), []).append(w)
        for x, y in path[max(0, near + start):near + int(max(reach, speed * 3.5)):2]:
            a, b = int(x // 3), int(y // 3)
            for i in (a - 1, a, a + 1):
                for j in (b - 1, b, b + 1):
                    for wx, wy, r in self.cells.get((i, j), ()):
                        if (wx - x) ** 2 + (wy - y) ** 2 < (self.room + r) ** 2:
                            return True
        return False


class Autopilot:
    def __init__(self):
        self.wheel = self.scout = self.blink = self.next = None
        self.wheel_game = 0          # the game that was running when the motor slot was made
        self.felt_game, self.felt_at = 0, 0.0        # the game that has got the wheel feel for driving by hand
        self.on = False
        self.beat = 0.0
        self.want = False
        self.quit = False
        self.finish = False          # come to a stop, then switch off
        self.mode = SHOWN[0]
        self.lanes = Lanes()
        self.status = "Ready"
        self.info = ""
        self.log = []
        self.over = 0                # samples above the speed limit

    def toggle(self):
        self.want = not self.want

    def connect(self):
        """Stay connected, so the wheel's position is already known when self-driving starts."""
        if self.wheel and not self.wheel.running:
            self.disconnect()
        if not self.wheel:
            self.wheel = Wheel()
            self.wheel_game = find_pid()
            time.sleep(0.05)
        return self.wheel

    def disconnect(self):
        if self.wheel:
            self.wheel.close()
            self.wheel = None

    def run(self):
        for step in (recover, self.connect):
            try:
                step()
            except (GameLost, OSError, ValueError) as e:
                self.status = str(e)
        while not self.quit:
            if self.want:
                try:
                    reason = self.session()
                except (GameLost, OSError) as e:
                    reason = str(e)
                except Exception as e:
                    traceback.print_exc()
                    reason = f"Error: {e}"
                self.on = self.want = False
                self.status = reason
                print(reason, flush=True)
                self.save_log()
            elif time.time() - self.felt_at > 3:
                self.felt_at = time.time()
                self.by_hand()
            time.sleep(0.03)
        self.disconnect()
        try:
            recover()
        except (GameLost, OSError):
            pass

    def by_hand(self):
        """Once for every start of the game: the wheel feel for driving by hand, before any self-driving."""
        pid = find_pid()
        if not pid or pid == self.felt_game:
            return
        try:
            game = Game()
            try:
                GameFeel(game).hand_over()
                self.felt_game = pid
            finally:
                game.close()
        except (GameLost, OSError):
            pass                     # still starting: try again in a moment

    def session(self):
        self.status, self.log, self.finish = "Starting...", [], False
        game = Game()
        wheel = car = feel = fares = None
        park, reason = False, ""
        try:
            if not game.focused():
                return "Click on the game, then press F8."
            game.feed()              # nothing in the game is looked at before this
            car = Car(game)
            s = car.sense(time.perf_counter())
            engine = game.get(game.addr[0] + 0x298, "Q")
            if game.get(engine + 0x240, "B") != 2:
                return "Start the engine first."
            route = game.route()
            fares = Fares(game)
            keeper = LaneKeeper(self.lanes)
            brain = Driver(keeper=keeper)
            spec = describe(game)
            for k, v in dict(brake=15.5, bite=20.0, pull=5.7).items():
                spec.setdefault(k, v)
            fit(brain, spec)
            learner = self.learner = Learner(spec)       # how hard this car brakes and pulls
            brain.reach = 0.45               # room used inside the lane to take bends well
            if route:
                brain.set_route(route, s["x"], s["y"])
                if min(math.dist(p, (s["x"], s["y"])) for p in brain.path[:60]) > 25:
                    return "Too far from the route. Drive onto the road first."
            senses = Senses(game, self.lanes)
            senses.world.refresh(time.perf_counter())
            if not senses.world.fresh:
                return "Cannot see traffic yet. Try again in a few seconds."
            feel = GameFeel(game)
            feel.quiet()
            wheel = self.connect()
            pid = find_pid()
            if pid != self.wheel_game:
                wheel.renew()
                self.wheel_game = pid
            felt, renewed = collections.deque(maxlen=30), False
            box, self.blink = BlackBox(game), Blinkers(game)
            self.next = NextRide()           # V on the summary after a drop-off
            scout = self.scout = Scout()     # walls, poles, bins, chairs: for every mode
            if wheel.last is None:
                wheel.wake()
            if wheel.read() is None:
                return "Turn the wheel a little, let go, then press F8 again."
            angle = wheel.read()[0]
            brain.angle = angle
            now = last = time.perf_counter()
            servo = Servo(now, angle, SIGN)
            open(ENGAGED, "w").close()
            gc.collect()
            sys.setswitchinterval(0.001)     # background reading must not hold up the steering
            gc.disable()                     # its pauses would be felt in the steering
            car.take()
            self.on, self.status = True, f"Driving the {spec['name']}"
            wanted, target, n, finishing = angle, 0.0, 0, False
            route_t = due = pushing = now
            sense_t, cap, why = 0.0, 0.0, "looking around"
            dock = None                      # the pick-up or drop-off place being driven into
            hold = None if route else now    # since when the car has been waiting for a fare or passenger
            was = None                       # where the last stop was
            idle = now
            on_fare = fares.active
            fence, narrow, snug = (Fence(spec["width"] + q) for q in (0.25, 0.35, 0.1))
            brain.shut = lambda x_, y_: narrow.hits(scout.walls, ((x_, y_),), 0, 0.0, 0, 1.0)
            blink, police_until, watched = self.blink, now, False
            racer, wild_now = Racer(spec["half"], spec["width"]), False
            weaver = Weaver(spec)            # ULTIMATE with nobody aboard: a line through the traffic
            stuck, free_until = now, 0.0     # since when something stands in the way; going around it until
            sudden = wild = False            # something that needs the brakes at once
            hard, hard_until = 0.0, 0.0      # braking for a car that is about to be hit, m/s^2
            guard, may = False, 99.0         # may: speed at which we could still stop before touching something
            steady = Steady()
            walls, slim, solid_now, free_now, creep = None, [], [], False, now
            thin = False                     # creeping through where only the thinner walls leave room
            frozen, queued, near_wall, behind = 0, now, 99.0, now
            parked_at = now
            tight = now                      # since when there has been no comfortable way on
            person_since = now
            begun = jam = now                # jam: since when the car cannot go on
            round_until, patience = 0.0, Patience()     # past a car that stands there for good, also in a tight place
            asked, escape, tries, docked, failed = 0.0, None, 0, 0, False
            served, rounds = None, 0         # the leg of the ride being driven; how often we drove round to the same place
            goal = route[-1] if route else None
            away = False

            def way(line):
                """The line to follow: the GPS."""
                return line

            def standing(t):
                return math.hypot(t.vx, t.vy) < 0.5
            self.beat = time.perf_counter()
            threading.Thread(target=self.watch, args=(car, game), daemon=True).start()
            threading.Thread(target=self.keep_log, args=(self.log,), daemon=True).start()
            while self.want and not self.quit:
                now = self.beat = time.perf_counter()
                if car.owned is None:
                    return "Stopped: the program stalled. You have control."
                dt, last = min(now - last, 0.05), now
                angle, gas, brake = wheel.read()
                if brake > 0.12:
                    return "You braked. You have control."
                if hold is not None and not self.next.want:
                    self.next.watch(True)
                if hold is None and self.next.want:
                    self.next.watch(False)
                if not game.focused():
                    self.next.off()
                    if hold is None or abs(car.speed) > 0.3:
                        return "Paused: the game lost focus."
                    car.press(0.0, 0.0, True)            # only waiting: stay on until the player is back
                    wheel.force(0)
                    away = True
                    time.sleep(0.05)
                    continue
                if away:
                    servo, away, idle = Servo(now, angle, SIGN), False, now
                s = car.sense(now)
                here = (s["x"], s["y"])
                picked = mode = self.mode
                over = 0.0 if mode not in (MAD_MAX, ULTIMATE) else RIDE_OVER if fares.aboard else None
                if picked is ULTIMATE and fares.aboard:
                    mode, over = ride(fares.patience)
                if mode is MAD_MAX or (picked is ULTIMATE and fares.aboard):      # behave where police can fine us
                    if police_ahead(scout.police, *here, s["yaw"]) < 20 + 0.5 * car.speed + max(0.0, car.speed ** 2 - 170) / 9:
                        police_until = now + 3
                    watched = now < police_until
                    if watched:
                        mode, over = MAD_MAX, 0.0
                else:
                    watched = False
                brain.side, brain.brake = mode.side, able(mode, spec["brake"]).brake
                if n % 5 == 0:
                    scout.look(now, *here, s["z"], s["yaw"], None, brain.base)
                    if box.look(s, car.speed, mode.name, why, scout.walls):
                        scout.learn(touch.solid)
                if n % 10 == 0 and brain.base and not narrow.hits(scout.walls, brain.base, brain.nearest(*here), 0.0, -4, 14.0):
                    tight = now                              # nothing tight about this place
                squeeze = now - tight > (1.0 if free_now else 2.5) and dock is None      # creep through
                if walls is not scout.walls:
                    walls = scout.walls
                    spots = [q for q in touch.spots if math.dist(q, here) < 60]
                    slim = [(a_, b_, r_ if spots and any(math.dist(q, (a_, b_)) < r_ + 0.5 for q in spots) else max(0.05, r_ - 0.18))
                            for a_, b_, r_ in walls]     # the map draws things too fat, but not those we touched
                solid_now = slim if squeeze and thin else walls
                brain.racing = scout.ready               # from now on only the planner sets the line
                brain.bold, brain.reach = mode is ULTIMATE, 0.8 if mode is ULTIMATE else 0.45
                free = free_now = mode is ULTIMATE                  # nobody aboard, no police: no lights, no limit
                mode = able(mode, spec["brake"])         # from here on it may be a softer copy: ask for its name
                # the street-wide planner is only for getting past something that stands in the way
                around = True
                wild = scout.ready and dock is None and hold is None and now < free_until and (not squeeze or now < round_until)
                if wild_now and not wild and dock is None and hold is None and brain.base:
                    q = brain.nearest(*here)             # back to the GPS lane, from wherever we are
                    a, b = brain.base[max(0, q - 2)], brain.base[min(len(brain.base) - 1, q + 2)]
                    h = math.atan2(b[1] - a[1], b[0] - a[0])
                    keeper = brain.keeper = LaneKeeper(self.lanes)
                    keeper.a = keeper.b = ((s["y"] - brain.base[q][1]) * math.cos(h)
                                           - (s["x"] - brain.base[q][0]) * math.sin(h))
                    keeper.begin(0.0, max(8.0, car.speed) * 1.6, mode)
                wild_now = wild
                keeper.p += max(0.0, car.speed) * dt
                if now - route_t > 0.1:
                    route_t = now
                    route = game.route()
                    goal = route[-1] if route else None
                    route = way(route)
                    on_fare = on_fare or fares.active
                    leg, over_now = getattr(fares, "leg", None), getattr(fares, "over", False)
                    if hold is None:
                        served = leg or served
                    if hold is not None:
                        senses.world.refresh(now)
                        cap, why = 0.0, self.waiting(fares)
                        why = self.next.step(now, (fares.active or fares.aboard) and not over_now, car.speed, fares.low) or why
                        moved = leg is not None and leg != served       # the next place may be right beside this one
                        fresh = route and (moved or length(route) > 25 and (was is None or math.dist(route[-1], was) > 20))
                        if not fares.free or not fares.active or not was or over_now:
                            idle = now
                        if fresh and escape is None and (fares.free or now - hold > 25) and now - hold > 1.5:
                            brain.base = brain.path = []
                            brain.set_route(route, *here)
                            keeper = brain.keeper = LaneKeeper(self.lanes)
                            hold = dock = None
                            fares.look, docked = length(route) < 150, 0
                            if moved:
                                rounds = 0
                            jam = stuck = now            # the wait does not count as being stuck
                        elif now - idle > 8 and docked and escape is None:
                            idle = now
                            if docked < 4:               # not accepted: back out and pull in again
                                escape, docked = parking.into(game, fares.ours, dock, spec, now), docked + 1
                            elif route and length(route) > 45 and rounds < 3:       # the GPS leads round to it again
                                was, rounds = None, rounds + 1
                    elif dock is None:
                        if route:
                            left = length(route)
                            fares.look = left < 150
                            if fares.active and left < 45 and (abs(keeper.offset()) < 0.4 or left < 25):
                                dock, docked = fares.spot(route), 1
                                brain.keeper = None
                                brain.base = []
                                brain.set_route(approach(route, dock), *here)
                                racer = Racer(spec["half"], spec["width"])   # it would keep its line along the lane, 0.8 m off
                            else:
                                brain.set_route(route, *here)
                        finishing = not route
                elif now - sense_t > 0.1 and hold is None and brain.base:    # not in the same pass as the route
                    sense_t = now
                    near = brain.nearest(*here)
                    things = senses.world.things
                    sudden = False
                    if wild:
                        senses.update(now, *here, car.speed, brain.path, near, mode, brain.base, s["yaw"], over, free)
                        things = senses.world.things
                        racer.bold = free
                        brain.path, cap, why = racer.plan(now, brain.base, near, *here, s["yaw"], car.speed, things, solid_now)
                        cap = min(cap, 14.0)
                        stuck = now
                        if around and any(standing(t) and min(math.dist(q, (t.x, t.y))
                                                              for q in brain.base[max(0, near - 6):near + 12]) < 2.5 for t in things):
                            free_until = max(free_until, now + 1)          # not past it yet
                    elif free and dock is None and scout.ready and not squeeze:     # as the player drives
                        cap, why = weaver.decide(now, senses, brain, near, *here, s["yaw"], car.speed, solid_now, mode)
                        if senses.thing and "ahead" in why and standing(senses.thing):
                            cap = senses.hold_back(cap, car.speed)
                            if now - stuck > (3.0 if senses.thing.kind == "person" else 1.5):
                                free_until = now + 7
                                round_until = now + 7 if senses.thing.kind == "car" else 0.0
                        else:
                            stuck = now
                        sudden = True                    # it brakes late on purpose: brake as hard as it asks
                    else:
                        lane = brain.lane(*here)
                        cap, why = senses.update(now, *here, car.speed, lane, near, mode, brain.base, s["yaw"], over, free)
                        things, thing = senses.world.things, senses.thing
                        red = senses.light and senses.light["state"] != "green"
                        if thing and "ahead" in why and standing(thing) and not red and dock is None:     # not a queue at a light
                            if free:
                                senses.gap -= 3.0    # ULTIMATE stops further back, to be able to swing out
                            cap = senses.hold_back(cap, car.speed)      # keep room to steer around it
                            patient = 3.0 if thing.kind == "person" else 1.5 if free else 7.0
                            if now - stuck > patient:
                                free_until = now + 7
                                round_until = now + 7 if thing.kind == "car" else 0.0
                        else:
                            stuck = now
                        if dock is None:
                            keeper.decide(brain.base, near, *here, car.speed, things, cap,
                                          thing if "ahead" in why else None, senses.want,
                                          senses.light["distance"] if senses.light else None, mode,
                                          lambda p: 0.0 if fence.hits(scout.walls, p, near, car.speed) else
                                          senses.traffic(p, near, car.speed, mode)[0])
                            if keeper.cap < cap:
                                cap = keeper.cap
                            if keeper.note:
                                why = keeper.note + (f" ({why})" if why else "")
                        racer.bold = free or squeeze
                        if scout.ready:                  # small dodges round objects, inside the lane
                            people = [t for t in things if t.kind == "person" and standing(t)]
                            threaded = None
                            if squeeze:
                                p_, c_, room, thin = tight_way(brain.base, near, *here, walls, slim, things, spec)
                                threaded = p_, c_, "blocked" if c_ < 0.5 else f"squeezing through, {100 * room:.0f} cm each side"
                            brain.path, c, w = threaded if squeeze and threaded else racer.plan(now, lane, near, *here, s["yaw"], car.speed, people, solid_now,
                                                          reach=(0.8 if math.dist(here, dock[:2]) > 20 else 0.25) if dock else 2.4 if squeeze else 1.6)
                            sudden = c < cap and (w == "blocked" or w.startswith("person"))
                            if c < cap:
                                cap, why = c, w
                            # the traffic was checked for the lane: check it for the line that is really driven
                            v, t_, m_ = senses.traffic(brain.path, near, car.speed, mode, 0.0 if squeeze else 0.15)
                            if v < cap - 0.3 and not (squeeze and threaded):      # it moved over for a post, towards a car
                                for share in (0.7, 0.4, 0.2, 0.0):                # not so far: between the two
                                    p_ = [(a_ + share * (c_ - a_), b_ + share * (d_ - b_)) for (a_, b_), (c_, d_) in zip(lane, brain.path)]
                                    v_, a_, b_ = senses.traffic(p_, near, car.speed, mode, 0.15)
                                    if v_ > v + 0.5 and not snug.hits(solid_now, p_, near, car.speed, 0):
                                        brain.path, v, t_, m_ = p_, v_, a_, b_
                                        if cap > 8.0:
                                            cap, why = max(8.0, car.speed - 1.5), "squeezing past"
                                        break
                            if v < cap:
                                cap, why = v, f"{t_.kind} ahead, {m_:.0f} m"
                                senses.thing, senses.gap = t_, m_
                                senses.need = max(senses.need, required(car.speed, t_, m_, s["yaw"]))
                        elif now - begun < 6:
                            cap, why = 0.0, "looking around"
                        else:
                            cap = min(cap, 8.0)
                    if scout.ready and not squeeze:      # where the car itself will go, not only its line
                        v, w = foresee(brain, (weaver.geo if free and dock is None and not wild else racer).cells, *here, s["yaw"],
                                       car.speed, cap, why, spec)
                        sudden = sudden or v < cap - 1.0
                        cap, why = v, w
                    v = bump_speed(scout.bumps, brain.path, near, mode.brake, BUMP if picked is not SHOWN[0] else 30 / 3.6)
                    if v < cap:
                        cap, why = v, "speed bump"
                    if not free:                     # the player is straight back on the gas after braking
                        cap = steady.step(now, cap, car.speed, senses.need)
                    if watched and why.startswith("limit"):
                        why = "police near, " + why
                    if not senses.world.fresh:
                        cap, why = 0.0, "cannot see traffic"
                if n % 2 == 0:
                    wanted, target = brain.plan(*here, s["yaw"], car.speed, senses.want)
                    target, reason = (cap, why) if cap <= target else (target, "bend")
                    if dock and hold is None:
                        left = (dock[0] - s["x"]) * dock[2] + (dock[1] - s["y"]) * dock[3]
                        # it runs behind a falling target by about half its speed: aim lower, or it stops past the middle
                        late, short = (4.0, 0.7) if mode.brake > 4 else (2.4, 0.4)
                        slow = max(0.0, math.sqrt(late * max(0.0, left - short)) - 0.45 * max(0.0, min(2.5, car.speed)))
                        if slow < target:
                            target, reason = slow, "pulling in"
                        if abs(car.speed) > 0.3 or escape:
                            parked_at = now
                        elif left < 0.7 or (now - parked_at > (0.6 if math.dist(here, dock[:2]) < 20 else 10.0)
                                            and not (senses.light and senses.light["state"] != "green")):
                            place = parking.box_of(fares.ours, dock)   # the game's own rule: 85 % inside, straight, still
                            if left < 0.7 and parking.correct((*here, s["yaw"]), place, spec)[0]:
                                hold, was, idle = now, dock[:2], now
                            elif now - parked_at > 0.4:
                                escape = parking.into(game, fares.ours, dock, spec, now)
                    if n % 4 == 0:
                        near_by = near_wall = 99.0
                        if 0 <= car.speed < 9 and hold is None and escape is None:
                            spare = (-0.06 if free else 0.18 if car.speed < 2.8 else 0.06)
                            look = (*here, s["yaw"], s["steer"][0], wanted / brain.ratio, max(0.5, car.speed))
                            spare = -0.02 if squeeze else spare
                            near_wall = touches(*look, solid_now, [], spec, spare)
                            near_by = min(near_wall, touches(*look, [], senses.world.things, spec, spare))
                        may = 99.0 if near_by > 90 else math.sqrt(2 * min(4.0, 0.6 * spec["brake"]) * max(0.0, near_by - 0.15 - 0.12 * car.speed))
                        guard = near_by < 0.3 or car.speed > may + 1.6         # only then the full brake
                        need, who = 0.0, None
                        if car.speed > -0.3 and hold is None and escape is None and len(brain.path) > 12:
                            need, who = clash(*here, s["yaw"], s["steer"][0], brain.path, brain.nearest(*here), car.speed,
                                              senses.world.things, spec)
                        if need >= (2.0 if car.speed < 3 else min(8.0, 0.55 * spec["brake"]) if free else min(4.0, 0.45 * spec["brake"])):
                            hard, hard_until = need, now + 0.12
                        elif now > hard_until:
                            hard = 0.0
                    if may < target:
                        target, reason = may, "obstacle close" if near_wall <= near_by else "right behind it"
                    if hold is None and len(brain.path) > 12:            # pointing well away from the line, or the
                        q = min(range(min(len(brain.path) - 9, 60)),      # wheel still has far to turn: walking pace
                                key=lambda i: math.dist(brain.path[i], here), default=0)
                        a, b = brain.path[q], brain.path[q + 8]
                        askew = abs(wrap(math.atan2(b[1] - a[1], b[0] - a[0]) - s["yaw"]))
                        slow = 99.0
                        if car.speed < 6 and (askew > (1.1 if free else 0.75) or abs(wanted - angle) > (220 if free else 130)):
                            slow = max(2.3, car.speed - 0.5)              # ease down to it, no slamming
                        if slow < target:
                            target, reason = slow, "turning carefully"
                    if guard:
                        target, reason = 0.0, "obstacle close" if near_wall <= near_by else "right behind it"
                    if hard:
                        target, reason = 0.0, "braking for a car" if car.speed > 1 else "right behind it"
                    if finishing or self.finish or hold is not None:
                        target = 0.0
                if self.finish and abs(car.speed) < 0.3:
                    park = True
                    return "Stopped."
                if finishing and hold is None and abs(car.speed) < 0.3:
                    if on_fare:              # the game took the route away: passenger or next fare
                        hold, was, idle = now, here, now
                        finishing = False
                        continue
                    park = True
                    return "Arrived. You have control."

                # Cannot go on? Never give up: find a way out, backwards if need be.
                if escape is None and hold is None and dock is None and not finishing and brain.path and now - begun > 2 and scout.ready:
                    q = min(range(min(len(brain.path) - 1, 60)), key=lambda i: math.dist(brain.path[i], here), default=0)
                    a, b = brain.path[q], brain.path[min(q + 3, len(brain.path) - 1)]
                    lost = abs(car.speed) < 3 and (brain.off > 7 or abs(wrap(math.atan2(b[1] - a[1], b[0] - a[0]) - s["yaw"])) > 1.8)
                    red = senses.light and senses.light["state"] != "green"
                    ours = ("looking", "the game", "touching")       # said by this block itself in the last pass
                    if reason != "right behind it" and not reason.startswith(ours):
                        queued = now             # standing behind a car or person is a queue, not a dead end: wait longer
                    solid = target < 0.6 and reason != "pulling in" and (not red or (guard or may < 1) and near_wall <= near_by) and (
                        reason.startswith(("blocked", "obstacle", *ours)) or (wild and "ahead" in reason)
                        or now - queued > (5.0 if free else 12.0))
                    pushed = car.pedals[0] > 0.25
                    if abs(car.speed) > 0.3 and not lost or not (solid or pushed or lost):
                        jam = now
                    if any(t.kind == "person" and math.dist((t.x, t.y), (s["x"] + 5 * math.cos(s["yaw"]), s["y"] + 5 * math.sin(s["yaw"]))) < 5
                           for t in senses.world.things) and now - person_since < 12 and not lost:
                        jam = now                    # somebody in front: wait for them or go round, no backing up
                    else:
                        person_since = now
                    c_, s_ = math.cos(s["yaw"]), math.sin(s["yaw"])
                    front = [t for t in senses.world.things if t.kind == "car" and 0 < (t.x - s["x"]) * c_ + (t.y - s["y"]) * s_ < 16
                             and abs(-(t.x - s["x"]) * s_ + (t.y - s["y"]) * c_) < 1.8]
                    # nose to nose with one that came towards us: it waits for us, not we for it
                    facing = any(standing(t) and math.cos(t.yaw - s["yaw"]) < -0.6 for t in front)
                    if front:
                        if now - behind < (3.0 if facing else 12.0 if free else 20.0) and not lost:
                            jam = now                # a car in front: that is traffic, it will move; no backing away from it
                    else:
                        behind = now
                    if car.speed > 4:
                        behind = tight = now
                    if not squeeze:
                        creep = now
                    elif now - creep < 5 and not reason.startswith("blocked"):      # give creeping through a chance before backing up
                        jam = now
                    pressing = touch.pressing(now)
                    if pressing:                       # against something that does not give way: back off, no pushing
                        jam, reason, target = min(jam, now - 2.0), "touching something", 0.0
                    if car.speed > 6:
                        tries = 0
                    if frozen >= 3:              # neither gas nor reverse moves it: a message is open, or it broke down
                        reason, target = ("the game holds the car: wedged in, or a message is open", 0.0)
                        if now - jam > 6.0:
                            frozen, jam = 2, now     # try once more every few seconds
                    elif now - jam > 1.2 and (now > patience.until or pressing or facing and now > patience.last + 4):
                        reason = "looking for a way out"
                        target = 0.0
                        back = 0.0
                        bent = abs(wrap(math.atan2(b[1] - a[1], b[0] - a[0]) - s["yaw"]))
                        if pressing or (failed or tries % 2 != squeeze) and (bent < 0.35 or tries > 1):     # more room first, straight back
                            close = [w for w in scout.walls if math.dist(w[:2], here) < 25]
                            for bit in (0.0, -8.0, 8.0):        # along a wall: easing the tail away from it
                                leg = (-1, bit, min(12.0, 4.0 + 2.0 * tries))
                                if len(patience.spots) > 2:         # nothing helped here: closer by standing cars, slowly
                                    leg = Snug(leg)
                                back = clear(*here, s["yaw"], leg, 0.0, close, senses.world.things, spec)
                                if back > 1.5:
                                    break
                        if back > 1.5:
                            escape, scout.legs = Escape([type(leg)((-1, bit, back))], spec, now), None
                            tries += 1
                        elif scout.legs:
                            escape, scout.legs = Escape(scout.legs, spec, now), None
                            tries += 1
                        elif scout.legs == [] and tries % 2 == 0:       # no way found: back off straight next
                            tries, scout.legs = tries + 1, None
                        elif now - asked > 1.0:
                            if tries % 2:                # cannot back up either: think again
                                tries += 1
                            asked = now
                            scout.escape(*here, s["yaw"], brain.base, brain.nearest(*here), senses.world.things, spec, squeeze)
                a, rate = brain.angle, 0.0
                if not escape:
                    a, rate = brain.smooth(wanted, dt)
                if escape:
                    if n % 10 == 0:
                        senses.world.update(now, *here)
                    a, g_, b_, h_ = escape.step(now, *here, s["yaw"], car.speed, angle, solid_now, senses.world.things)
                    step = 420.0 * dt                    # turn the wheel at a human pace
                    brain.angle += max(-step, min(step, a - brain.angle))
                    a, brain.rate, rate = brain.angle, 0.0, 0.0
                    reason = escape.text()
                    car.press(g_, b_, h_)
                    if escape.result:
                        parked, missed = isinstance(escape, parking.Park), escape.result != "ok"
                        print("parking:" if parked else "way out:", escape.result, flush=True)
                        frozen = frozen + 1 if escape.result == "did not move" else 0
                        failed = not parked and patience.ended(now, *here) and missed      # then not the same again
                        escape, jam, scout.legs = None, now, None
                        racer = Racer(spec["half"], spec["width"])
                        if parked:
                            if dock:
                                hold, was, idle, docked = now, dock[:2], now, max(1, docked)
                                if missed:
                                    docked = 1                           # it never got in: that is no reason to stop trying
                                    if route and length(route) > 45 and rounds < 3:
                                        was, rounds = None, rounds + 1   # not from here: drive round to it again
                                        print("parking: driving round to it again", flush=True)
                        elif hold is not None and dock:    # pull into the box again
                            hold = None
                            brain.base = brain.path = []
                            brain.set_route(approach([here], dock), *here)
                        elif around:
                            free_until = now + 6
                elif (guard or hard) and hold is None and car.speed > 0.3:
                    car.press(0.0, min(1.0, max(11.0 if guard else 0.0, min(15.0, hard / 0.9)) / spec["bite"]))
                else:
                    car.drive(target, senses.ceiling, mode, dt, None if wild or sudden else senses.need)
                wheel.force(servo.follow(now, angle, a, rate))
                felt.append(angle)
                if servo.stop and servo.fight and not renewed and max(felt) - min(felt) < 1.0:
                    renewed = True           # not a hair of movement: the motor slot may be gone, not a hand
                    wheel.renew()
                    servo = Servo(now, angle, SIGN)
                    brain.angle, brain.rate = angle, 0.0
                    print("motor slot renewed", flush=True)
                if servo.stop:
                    return servo.stop.replace("Stopped: you", "You").replace("the wheel.", "the wheel. You have control.")
                if n % 5 == 2:
                    turning = 0
                    if hold is None and escape is None and brain.path and brain.base:
                        turning = 2 if reason == "pulling in" else signal(brain.path, brain.base, brain.nearest(*here), car.speed)
                    try:
                        blink.step(now, turning)
                    except GameLost:
                        pass
                if n % 5 == 0:
                    if escape is None and hold is None and learner.step(now, car.speed, *car.pedals):
                        fit(brain, spec)
                        print("this car: brakes %.1f, per pedal %.1f, pulls %.1f m/s2" % (spec["brake"], spec["bite"], spec["pull"]), flush=True)
                    self.log.append((now, s["x"], s["y"], s["yaw"], car.speed, target, brain.off, a, angle,
                                     s["steer"][0], *car.pedals, reason,
                                     senses.light["state"] if senses.light else "",
                                     senses.light["distance"] if senses.light else -1.0, float(senses.limit or 0), mode.name, keeper.offset()))
                    self.info = (f"{car.speed * 3.6:.0f} km/h" + (f"  ·  {reason}" if reason else "")
                                 + (f"  ·  passenger {fares.patience}%{getattr(fares, 'note', '')}" if fares.patience is not None else ""))
                    if car.speed > senses.ceiling + 0.3:
                        self.over += 1
                n += 1
                due = max(due + 0.01, time.perf_counter())
                time.sleep(max(0.0, due - time.perf_counter()))
            return "Off. You have control."
        except (GameLost, OSError):
            park = True
            try:                                         # broke down while driving: brake to a stop, do not roll on
                end = time.perf_counter() + 5
                while car and car.owned and abs(car.speed) > 0.5 and time.perf_counter() < end:
                    self.beat = time.perf_counter()
                    car.sense(self.beat)
                    car.press(0.0, 0.7)
                    time.sleep(0.02)
            except (GameLost, OSError):
                pass
            raise
        finally:
            gc.enable()
            if self.next:
                self.next.close()
                self.next = None
            if self.blink:
                self.blink.off()
                self.blink = None
            if car:
                car.release(park)
            if os.path.exists(ENGAGED):
                os.remove(ENGAGED)
            if wheel:
                try:
                    wheel.force(0)
                except OSError:
                    self.disconnect()
            if fares:
                fares.stop = True
            if self.scout:
                self.scout.close()
                self.scout = None
            if feel:
                try:
                    feel.hand_over()
                except GameLost:
                    pass
            game.close()
            self.info = ""

    def watch(self, car, game):
        """If the driving loop ever stalls, or F8 is not obeyed, give the pedals back at once."""
        asked = None
        while self.on and car.owned:
            time.sleep(0.05)
            now = time.perf_counter()
            asked = None if self.want else asked or now
            if now - self.beat > (0.7 if abs(car.speed) > 0.5 else 1.6) or (asked and now - asked > 0.7):
                print("stalled: pedals released", flush=True)
                car.release(park=True)
                try:
                    GameFeel(game).hand_over()
                except (GameLost, OSError):
                    pass
                return

    @staticmethod
    def waiting(fares):
        if fares.active and not (getattr(fares, "over", False) and fares.low):
            return "waiting for the passenger"
        return f"low: {fares.low}. Tow to the garage (Tab menu)" if fares.low else "accept a fare and I will go"

    COLUMNS = "time x y yaw speed target off wheel_wanted wheel tyre gas brake why light light_m limit mode lane".split()

    @staticmethod
    def _log_name(when=None):
        """A new file name in drives/, named after the end of the drive. The last 30 drives are kept."""
        folder = os.path.join(HERE, "drives")
        os.makedirs(folder, exist_ok=True)
        for old in sorted(os.listdir(folder))[:-29]:
            os.remove(os.path.join(folder, old))
        return os.path.join(folder, time.strftime("drive-%m%d-%H%M%S.csv", time.localtime(when)))

    @staticmethod
    def _rows(fh, rows):
        csv.writer(fh).writerows([v if isinstance(v, str) else f"{v:.3f}" for v in row] for row in rows)

    def keep_log(self, rows):
        """Writes the running drive to drive_now.csv, about once a second, so that it survives if the program is
        killed. Runs beside the driving loop, which never waits for it."""
        now, done = os.path.join(HERE, "drive_now.csv"), 0
        try:
            if os.path.exists(now):                          # the last drive was cut off: keep what there is of it
                os.replace(now, self._log_name(os.path.getmtime(now)))
            with open(now, "w", newline="") as fh:
                csv.writer(fh).writerow(self.COLUMNS)
                while self.on and self.log is rows:
                    time.sleep(1.0)
                    while done < len(rows):                  # small bites: Python runs one thread at a time
                        self._rows(fh, rows[done:done + 5])
                        done = min(len(rows), done + 5)
                        time.sleep(0.002)
                    fh.flush()
        except OSError as e:
            print("drive log:", e, flush=True)

    def save_log(self):
        self.on = False                                      # ends keep_log
        try:
            self.lanes.save()
            if getattr(self, "learner", None):
                self.learner.save()
        except OSError:
            pass
        if self.log:
            name = self._log_name()
            with open(name, "w", newline="") as fh:
                csv.writer(fh).writerow(self.COLUMNS)
                self._rows(fh, self.log)
            shutil.copyfile(name, os.path.join(HERE, "last_drive.csv"))
        for _ in range(20):                                  # the running copy is not needed any more
            try:
                os.remove(os.path.join(HERE, "drive_now.csv"))
                break
            except FileNotFoundError:
                break
            except OSError:                                  # still open for a moment
                time.sleep(0.1)


def overlay(ap):
    import tkinter as tk
    user32.GetForegroundWindow.restype = C.c_void_p
    front = user32.GetForegroundWindow()
    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.attributes("-topmost", True, "-alpha", 0.92)
    root.configure(bg="#14181d")
    root.geometry(f"+{root.winfo_screenwidth() // 2 - 170}+14")
    btn = tk.Label(root, text="SELF-DRIVE  (F8)", font=("Segoe UI", 13, "bold"), fg="white", bg="#2f6fed",
                   width=32, pady=7, cursor="hand2")
    btn.grid(row=0, column=0, padx=(6, 3), pady=(6, 2))
    x = tk.Label(root, text="✕", font=("Segoe UI", 11, "bold"), fg="#aab4c0", bg="#14181d", cursor="hand2")
    x.grid(row=0, column=1, padx=(3, 8))
    row = tk.Frame(root, bg="#14181d")
    row.grid(row=1, column=0, columnspan=2, padx=6, pady=(2, 2))
    picks = []
    for m in SHOWN:
        b = tk.Label(row, text=m.name, font=("Segoe UI", 9, "bold"), width=13, pady=6, cursor="hand2")
        b.pack(side="left", padx=2)
        b.bind("<Button-1>", lambda e, m=m: setattr(ap, "mode", m))
        picks.append((b, m))
    msg = tk.Label(root, font=("Segoe UI", 9), fg="#c9d2dc", bg="#14181d")
    msg.grid(row=2, column=0, columnspan=2, pady=(0, 5))
    btn.bind("<Button-1>", lambda e: ap.toggle())
    x.bind("<Button-1>", lambda e: setattr(ap, "finish" if ap.on else "quit", True))   # driving: stop first
    root.update()
    # Never take focus: the game freezes when another window has it.
    user32.GetAncestor.restype = C.c_void_p
    hwnd = C.c_void_p(user32.GetAncestor(C.c_void_p(root.winfo_id()), 2))
    user32.GetWindowLongPtrW.restype = C.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [C.c_void_p, C.c_int, C.c_ssize_t]
    user32.SetWindowLongPtrW(hwnd, -20, user32.GetWindowLongPtrW(hwnd, -20) | 0x08000000 | 0x80)
    root.deiconify()
    root.update()
    if front:                       # Tk grabs focus when it first appears: hand it back
        user32.SetForegroundWindow(C.c_void_p(front))
    down = [True]

    def tick():
        if os.path.exists(CLOSE) and not (ap.on or ap.want):      # asked to make way for a newer version
            os.remove(CLOSE)
            ap.quit = True
        if ap.quit:
            root.destroy()
            return
        key = bool(user32.GetAsyncKeyState(VK_F8) & 0x8000)
        if key and not down[0]:
            ap.toggle()
        down[0] = key
        live = ap.on
        btn.config(text="STOP  (F8)" if live or ap.want else "SELF-DRIVE  (F8)", bg="#c8372d" if live else "#2f6fed")
        for b, m in picks:
            on = m is ap.mode
            b.config(bg=({"MAD MAX": "#c8372d", "ULTIMATE": "#8a2be2"}.get(m.name, "#2f6fed")) if on else "#2b323b", fg="white" if on else "#aab4c0")
        msg.config(text=ap.status + ("  ·  " + ap.info if ap.info else ""))
        root.after(40, tick)
    tick()
    root.mainloop()


def main():
    ap = Autopilot()
    if "--drive" in sys.argv:
        if "--mode" in sys.argv:
            ap.mode = MODES[int(sys.argv[sys.argv.index("--mode") + 1])]
        ap.want = True
        limit = float(sys.argv[sys.argv.index("--drive") + 1])
        threading.Timer(limit, lambda: setattr(ap, "finish", True)).start()
        while ap.want and not ap.quit:
            try:
                ap.want = True
                print(ap.session())
            finally:
                ap.save_log()
                ap.disconnect()
                recover()
            return 0
    t = threading.Thread(target=ap.run)
    t.start()
    try:
        overlay(ap)
    finally:
        ap.quit = True
        t.join(3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
