"""Finds walls and the quickest way for ULTIMATE, in a process of its own so the steering never waits.

Runs only while ULTIMATE is driving.
"""
import math
import multiprocessing as mp
import queue
import threading
import time

from driver import resample


def _work(pipe):
    import maneuver
    import scenery
    from finder import Finder
    from game import Game, GameLost
    from shortcut import drivable
    from street import Marks
    game, spot, goal, jam, line, walls = None, None, None, None, [], []
    marks, finder = Marks(), None
    while True:
        try:
            while pipe.poll(0.02 if spot or jam else 1.0):
                kind, *rest = pipe.recv()
                if kind == "look":
                    spot, goal, line = rest[0], rest[1] or goal, rest[2]
                else:
                    jam = rest
            if jam:
                (x, y, yaw, base, near, things, spec, squeeze, learned), jam = jam, None
                close = [(a, b, max(0.05, r - 0.18) if squeeze else r) for a, b, r in walls if abs(a - x) < 60 and abs(b - y) < 60] + learned
                try:
                    pipe.send(("legs", maneuver.escape(x, y, yaw, base, near, close, things, spec)))
                except (ValueError, IndexError, ZeroDivisionError, OverflowError, TypeError) as e:
                    print("escape failed:", e, flush=True)
                    pipe.send(("legs", []))
            if not spot:
                continue
            x, y, z, yaw = spot
            spot, moved = None, []
            try:
                if game is None:
                    game, finder = Game(), None
                finder = finder or Finder(game, GameLost)
                pipe.send(("marks", *marks.look(game, finder, x, y)))
                scenery.build(x, y, game=game, budget=0.3)            # more of the city loads as we drive
                moved = scenery.props_near(x, y, 170, z, game=game)   # bins, chairs and so on, where they are now
            except GameLost:
                game = None
            walls = moved + scenery.walls_near(x, y, 170, z)
            near = 30
            if not line:                # no route: what is around us and straight ahead, or the list gets too long
                line = [(x + d * math.cos(yaw), y + d * math.sin(yaw)) for d in range(0, 171, 8)]
                near = 60
            if line:                                                  # only what is near us or the way ahead
                cells = {(int(px // 12) + a, int(py // 12) + b) for px, py in line for a in (-1, 0, 1) for b in (-1, 0, 1)}
                walls = [w for w in walls if (int(w[0] // 12), int(w[1] // 12)) in cells
                         or abs(w[0] - x) < near and abs(w[1] - y) < near]
            pipe.send(("walls", walls))
            if goal:
                pipe.send(("way", goal, drivable(scenery.fastest((x, y), goal, yaw))))
                goal = None
        except (EOFError, OSError, BrokenPipeError):
            return


class Scout:
    def __init__(self):
        self._start()
        self.walls, self.ready, self.asked = [], False, 0.0
        self.goal, self.line, self.at, self.wait, self.use = None, None, 0, 0.0, None
        self.bumps, self.police = [], []
        self.learned = []                                 # walls the game did not show us, but we ran into: blackbox.py
        self.legs = None                                  # the answer to escape(): None while it thinks

    def _start(self):
        self.pipe, far = mp.Pipe()
        self.proc = mp.Process(target=_work, args=(far,), daemon=True)
        self.proc.start()
        self.born = time.time()
        self.inbox, self.outbox = queue.SimpleQueue(), queue.SimpleQueue()
        # The driving loop never touches the pipe itself: both ends sending at once would lock up.
        threading.Thread(target=self._reader, args=(self.pipe, self.inbox), daemon=True).start()
        threading.Thread(target=self._writer, args=(self.pipe, self.outbox), daemon=True).start()

    @staticmethod
    def _reader(pipe, inbox):
        try:
            while True:
                inbox.put(pipe.recv())
        except (OSError, EOFError, TypeError):
            pass

    @staticmethod
    def _writer(pipe, outbox):
        try:
            while True:
                what = outbox.get()
                if what is None:
                    return
                pipe.send(what)
        except (OSError, EOFError, ValueError, TypeError):
            pass

    def _send(self, *what):
        """The helper must never end a drive: if it is gone, start another."""
        if not self.proc.is_alive() and time.time() - self.born > 3:
            print("helper restarted", flush=True)
            self.goal = None
            self._start()
        if self.outbox.qsize() < 20:
            self.outbox.put(what)

    def _news(self):
        while not self.inbox.empty():
            yield self.inbox.get()
    def listen(self):
        for m in self._news():
            if m[0] == "walls":
                self.walls, self.ready = m[1] + self.learned, True
            elif m[0] == "marks":
                self.bumps, self.police = m[1:]
            elif m[0] == "legs":
                self.legs = m[1]
            elif m[1] == self.goal:
                self.line, self.at, self.use = (resample(m[2], 1.0, 1e9) if len(m[2]) > 1 else []), 0, None

    def learn(self, walls):
        """All that was found by running into it so far."""
        if len(walls) != len(self.learned):
            old = len(self.learned)
            self.learned = list(walls)
            self.walls = self.walls + self.learned[old:]

    def escape(self, x, y, yaw, base, near, things, spec, squeeze=False):
        """Ask for a way out of a tight spot; self.legs has it a moment later."""
        self.legs = None
        self._send("jam", x, y, yaw, base[:120], near, [t for t in things if math.dist((t.x, t.y), (x, y)) < 60], spec, squeeze,
                   [w for w in self.learned if math.dist(w[:2], (x, y)) < 60])

    def look(self, now, x, y, z, yaw, goal, line=()):
        """Ask for what is around and, for a new goal, the way there. Never waits."""
        self.listen()
        ask = None
        if goal and (self.goal is None or math.dist(goal, self.goal) > 5):
            self.goal, self.line, ask = goal, None, goal
            self.wait = now
        elif self.line and now - self.wait > 3 and self.off(x, y) > 14:
            self.wait, ask = now, self.goal               # we left it: find a new way
        if ask or now - self.asked > 0.4:
            self.asked = now
            self._send("look", (x, y, z, yaw), ask, list(line[::8]))
    def off(self, x, y):
        near = range(max(0, self.at - 10), min(len(self.line), self.at + 90))
        self.at = min(near, key=lambda i: math.dist(self.line[i], (x, y)), default=self.at)
        return math.dist(self.line[self.at], (x, y))

    def way(self, x, y, gps):
        """What is left of the quickest way, or None to follow the GPS (`gps` metres long).
        Decided once for each way found: no going back and forth between the two."""
        if not self.line or self.off(x, y) > 9:
            return None
        if self.use is None:
            self.use = len(self.line) - self.at < gps - 40
        if not self.use:
            return None
        return self.line[self.at:]

    def close(self):
        self.outbox.put(None)
        self.proc.terminate()
        try:
            self.pipe.close()
        except OSError:
            pass
        self.proc.terminate()
        self.proc.join(1)


if __name__ == "__main__":
    from game import Game
    g = Game()
    g.feed()
    s, r = g.state(), g.route()
    q, t0, first = Scout(), time.time(), None
    worst = 0.0
    while time.time() - t0 < 30 and not (q.ready and q.line is not None):
        a = time.perf_counter()
        q.look(a, s["x"], s["y"], s["z"], s["yaw"], r[-1] if r else None, resample(r) if r else ())
        worst = max(worst, time.perf_counter() - a)
        time.sleep(0.01)
    w = q.way(s["x"], s["y"], 1e9)
    from vehicle import describe
    from world import World
    world, base = World(g), resample([(s["x"], s["y"])] + r[1:]) if r else [(s["x"] + i, s["y"]) for i in range(60)]
    world.update(time.perf_counter(), s["x"], s["y"])
    t1 = time.time()
    q.escape(s["x"], s["y"], s["yaw"], base, 0, world.things, describe(g))
    while q.legs is None and time.time() - t1 < 5:
        q.listen()
        time.sleep(0.01)
    print("way out from here:", q.legs, f"in {time.time() - t1:.2f} s; bumps {len(q.bumps)}, police {len(q.police)}")
    q.proc.terminate()
    q.proc.join(2)
    q.born, q.ready, t1 = 0.0, False, time.time()
    while not q.ready and time.time() - t1 < 12:
        q.look(time.perf_counter(), s["x"], s["y"], s["z"], s["yaw"], None, base)
        time.sleep(0.02)
    print(f"helper killed on purpose: back after {time.time() - t1:.1f} s, {len(q.walls)} walls")
    print(f"ready after {time.time() - t0:.1f} s, {len(q.walls)} walls near, quickest way {len(w or [])} m,",
          f"GPS {sum(math.dist(a, b) for a, b in zip(r, r[1:])):.0f} m, longest wait {1000 * worst:.0f} ms")
    q.close()
    g.close()