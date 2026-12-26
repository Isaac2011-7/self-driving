"""The rides on offer and which screen is open, read from the game. Only NextRide presses a key (V, once per summary).

  python rides.py
"""
import ctypes as C
import math
import struct
import threading
import time

from game import Game, GameLost

PER_KM, OVERALL, DIFFICULTY = 0xBE4, 0xBE0, 0xBE8      # UCarpoolSettings
LOAD = (GameLost, struct.error, UnicodeError, OverflowError)


class Rides:
    def __init__(self, g):
        self.g, self.found = g, None

    def _objects(self):
        """Looks through the whole game once (slow: do it off the driving loop)."""
        if self.found is None:
            got = self.g.finder.objects(["UISubsystem", "CarpoolSettings"])
            # the class default object is first in the table; a live subsystem has a player controller
            ui = [a for a in got["UISubsystem"] if self.g.get(a + 0x108, "Q")]
            self.found = (ui[0] if ui else 0, got["CarpoolSettings"][0] if got["CarpoolSettings"] else 0)
        return self.found

    def screen(self):
        """"map", "summary", "dialogue", "radial menu" or "road"; then what was read."""
        g = self.g
        g.finder.player()
        if g.finder.on_map:
            return "map", {}
        ui = self._objects()[0]
        if not ui:
            return "unknown", {}
        summary, dialogue, radial = (g.get(ui + at, "Q") for at in (0x98, 0x128, 0x130))
        seen = dict(summary=summary, dialogue=dialogue, radial=radial,
                    accepting_allowed=bool(g.get(ui + 0x139, "B")))
        out = dict(seen)
        if summary and g.finder.class_name(summary).startswith("WBP") and "Uber" in g.finder.class_name(summary):
            nxt = g.get(summary + 0x430, "Q")
            button = g.get(nxt + 0x2E0, "Q") if nxt else 0
            out.update(next_task=bool(nxt), back_enabled=bool(g.get(summary + 0x438, "B")))
            if button:
                table, row = g.get(button + 0x2F8, "QI")
                if table:
                    block = g.get(g.finder.base + 0x5E43880 + 0x10 + 8 * (row >> 16), "Q")
                    n = g.get(block + 2 * (row & 0xFFFF), "H")
                    out["accept_action"] = g.raw(block + 2 * (row & 0xFFFF) + 2, n >> 6).decode("latin1")
        world = g.finder.world
        settings = g.get(g.get(world + 0x30, "Q") + 0x258, "Q")        # level -> world settings
        out["paused"] = bool(g.get(settings + 0x370, "Q"))             # PauserPlayerState
        if dialogue:
            return "dialogue", out
        if radial:
            return "radial menu", out
        # the summary pauses the game; its pointer alone may be left over from the last ride
        return ("summary" if summary and out["paused"] else "paused" if out["paused"] else "road"), out

    def hails(self):
        """People hailing: [(x, y, box heading, marker)]. Stop in the box, then the Interaction button."""
        g, out = self.g, []
        for a in g.finder.markers():
            try:
                if "TakeTask" not in g.finder.class_name(a):
                    continue
                qx, qy, qz, qw, x, y, _ = g.get(g.get(a + 0x130, "Q") + 0x1C0, "7f")
            except LOAD:
                continue
            if x or y:
                yaw = math.atan2(2 * (qw * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz))
                out.append((x / 100, y / 100, yaw + math.pi / 2, a))
        return out

    def offers(self, busy_ok=False):
        """[dict(id, pickup, destination, to_pickup km, ride km, pay (estimate), score)], best first."""
        g = self.g
        if not g.tasks:
            return []
        s = self._objects()[1]
        per_km = g.get(s + PER_KM, "i") if s else 0
        overall = g.get(s + OVERALL, "i") if s else 1
        hard = {}
        if s:
            p, n, cap = g.get(s + DIFFICULTY, "Qii")
            for i in range(n if p and 0 < n <= min(cap, 16) else 0):       # TSet element: key, value, two ints
                key, value = g.get(p + 16 * i, "B"), g.get(p + 16 * i + 4, "f")
                hard[key] = value
        car = g.state() if g.addr else None
        data, num, cap = g.get(g.tasks + 0xC8, "Qii")
        out = []
        for i in range(num if data and 0 < num <= min(cap, 500) else 0):
            try:
                task = g.get(data + 8 * i, "Q")
                kind = g.finder.class_name(task)
                p, n, c = g.get(task + 0x78, "Qii")
                if "Uber" not in kind or not p or not 1 < n <= min(c, 16):
                    continue                        # taxi rides only
                pts = [tuple(v / 100 for v in g.get(p + 48 * k + 16, "2f")) for k in range(n)]
                ride = sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) / 1000
                away = math.dist((car["x"], car["y"]), pts[0]) / 1000 if car else 0.0
                level = g.get(task + 0xC0, "B")
                pay = ride * per_km * overall * hard.get(level, 1.0)
                out.append(dict(id=g.raw(task + 0x48, 16).hex(), pickup=pts[0], destination=pts[-1],
                                to_pickup=round(away, 2), ride=round(ride, 2), difficulty=level,
                                pay=round(pay, 2), score=round(pay / (away + ride + 0.4), 2)))
            except LOAD:
                continue
        return sorted(out, key=lambda q: (-q["score"], q["to_pickup"]))


def proposal(screen, seen, fares_active, speed):
    """What to press now: (key, why) or None. Only the summary: the map needs the mouse on an icon (see notes).
    fares_active: a ride is still under way. (The game lists a finished ride until its summary is closed.)
    The caller presses once, then must see the screen change before anything else is pressed."""
    if screen != "summary" or abs(speed) > 0.1 or fares_active:
        return None
    if seen.get("next_task") and seen.get("accept_action") == "NavCancel" and seen.get("accepting_allowed"):
        return "V", "exit and accept the nearest ride"
    if seen.get("back_enabled"):
        return "Escape", "close the summary"
    return None


V = 0x2F                                  # scan code


class NextRide:
    """Presses V on the summary after a drop-off: "exit and accept next". Once per summary, never another key.
    The game is read in a thread of its own, and only while watch(True): the first look takes 0.7 s."""

    def __init__(self, make=Game, key=None):
        self.make, self.want, self.quit = make, False, False
        self.seen, self.since, self.pressed, self.held, self.done = None, None, 0.0, False, False
        if key is None:
            u = C.WinDLL("user32")
            key = lambda scan, up: u.keybd_event(0, scan, 0x8 | (0x2 if up else 0), 0)
        self.key = key
        threading.Thread(target=self.run, daemon=True).start()

    def watch(self, on):
        if not on:
            self.seen = self.since = None
            self.done = False
        self.want = on

    def run(self):
        g = rides = None
        while not self.quit:
            time.sleep(0.2)
            if not self.want:
                continue
            try:
                if g is None:
                    g = self.make()
                    g.feed()
                    rides = Rides(g)
                got = rides.screen()
                if got[0] == "unknown":
                    rides.found = None               # look again
                    time.sleep(3)
                if self.want:                        # only while the game itself is in front
                    self.seen = (time.perf_counter(), *got) if g.focused() else None
            except LOAD + (OSError, RuntimeError):
                self.seen = None
                if g:
                    g.close()
                g = None
                time.sleep(2)
        if g:
            g.close()

    def step(self, now, active, speed, low):
        """Call some 10 times a second while waiting with the game in front. Returns what to show, or ""."""
        if self.held:
            if now - self.pressed > 0.08:
                self.off()
            return "taking the next ride"
        if not self.seen or now - self.seen[0] > 0.6:
            self.since = None                        # not known what is open: press nothing
            return ""
        if self.seen[1] != "summary":
            self.since, self.done = None, False
            return ""
        if self.done:
            return "" if now - self.pressed < 4 else "V did not work: close the summary yourself"
        act = proposal(self.seen[1], self.seen[2], active, speed)
        if low:
            return ""                                # it has to go to the garage first
        if not act or act[0] != "V":
            self.since = None
            return "" if active else "no next ride offered: close the summary"
        self.since = self.since or now
        if now - self.since < 2.5:                   # let the screen finish opening (2.5 s worked 4 times of 4 in the game)
            return "taking the next ride"
        self.held, self.done, self.pressed = True, True, now
        self.key(V, False)
        print("next ride: V pressed", flush=True)
        return "taking the next ride"

    def off(self):
        if self.held:
            self.held = False
            self.key(V, True)

    def close(self):
        self.off()
        self.quit = True


if __name__ == "__main__":
    g = Game()
    g.feed()
    r = Rides(g)
    print("screen:", r.screen(), "hails:", len(r.hails()))
    print("would press:", proposal(*r.screen(), False, 0.0), "(nothing is pressed)")
    s = r._objects()[1]
    if s:
        print("price per km", g.get(s + PER_KM, "i"), "overall", g.get(s + OVERALL, "i"))
    rows = r.offers()
    print(len(rows), "rides on offer")
    for q in rows[:6]:
        print({k: q[k] for k in ("to_pickup", "ride", "difficulty", "pay", "score", "pickup")})
    g.close()
