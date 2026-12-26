"""Remembers what the car hit, from the game's own collision record. Reads only.

Hitting the same standing thing twice proves it is there, whatever the map says: touch.solid has it as walls."""
import json
import math
import os
import struct
import time

from game import GameLost

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "hits.jsonl")
CACHE = 0x528            # FHitCollisionCache in the car: +8 when, +0x18 actor, +0x20 component, +0x2C place

ROAD = ("Generated_Ro", "SpeedBump", "Speedbump", "Sidewalk", "Landscape")
MOVING = ("AIVehicle", "AICar", "FGear", "Pedestrian")


class Touch:
    """What we have run into since this program started."""

    def __init__(self):
        self.recent = []         # [(when, x, y)] what we touched lately
        self.spots = []          # [(x, y)] where we touched a standing thing more than once: the map is not drawn too fat there
        self.solid = []          # [(x, y, radius)] walls the map did not have

    def add(self, now, x, y, s, known, fixed=True):
        """Something was touched at (x, y); `known`: metres to the nearest wall we knew of."""
        c, z = math.cos(s["yaw"]), math.sin(s["yaw"])
        along = (x - s["x"]) * c + (y - s["y"]) * z
        again = fixed and any(math.dist((x, y), q[1:]) < 0.8 and now - q[0] > 0.04 for q in self.recent)
        self.recent = [q for q in self.recent if now - q[0] < 6.0] + [(now, x, y)] * (along > -1.0)      # from behind: not our doing
        if not again:
            return
        if all(math.dist((x, y), q) > 0.5 for q in self.spots):
            self.spots = self.spots[-40:] + [(x, y)]
        if known > 0.15 and all(math.dist((x, y), q[:2]) > 0.45 for q in self.solid):
            along = max(-1.4, min(1.4, along))              # just beyond the paint, away from our middle
            dx, dy = x - s["x"] - along * c, y - s["y"] - along * z
            d = math.hypot(dx, dy) or 1.0
            self.solid.append((round(x + 0.3 * dx / d, 2), round(y + 0.3 * dy / d, 2), 0.3))

    def pressing(self, now):
        """Pushing against something that does not give way: several touches within the last second."""
        return sum(0 <= now - q[0] < 1.0 for q in self.recent) >= 3


touch = Touch()


class BlackBox:
    def __init__(self, g):
        self.g, self.count = g, 0
        self.last = self._when()

    def _when(self):
        try:
            return self.g.get(self.g.addr[0] + CACHE + 8, "q")
        except (GameLost, struct.error, TypeError):
            return 0

    def _name(self, obj):
        try:
            return f"{self.g.finder.class_name(obj)} {self.g.finder.name(obj)}" if obj > 0x10000 else ""
        except (GameLost, struct.error, UnicodeError):
            return ""

    def look(self, s, speed, mode, why, walls):
        """Call often; writes one line per new collision and returns True for it."""
        when = self._when()
        if when == self.last:
            return False
        self.last = when
        self.count += 1
        try:
            h = self.g.addr[0] + CACHE
            actor, part = self.g.get(h + 0x18, "2Q")
            x, y, z = (v / 100 for v in self.g.get(h + 0x2C, "3f"))
            mesh = ""
            if part > 0x10000 and any(k in self._name(part) for k in ("StaticMesh", "SplineMesh")):
                mesh = self._name(self.g.get(part + 0x488, "Q"))
            known = min((math.dist((x, y), w[:2]) - w[2] for w in walls), default=None)
            what = self._name(actor)
            full = what + self._name(part) + mesh
            if not any(k in full for k in ROAD):
                touch.add(time.perf_counter(), x, y, s, 9.0 if known is None else known, not any(k in full for k in MOVING))
            row = dict(t=round(time.time(), 1), what=what, part=self._name(part), mesh=mesh, hit=[round(x, 2), round(y, 2)],
                       car=[round(s["x"], 2), round(s["y"], 2), round(s["yaw"], 3)], kmh=round(speed * 3.6), mode=mode, why=why,
                       energy=round(self.g.get(h + 0x28, "f"), 1), nearest_known=None if known is None else round(known, 2))
            with open(FILE, "a") as fh:
                fh.write(json.dumps(row) + "\n")
        except (GameLost, struct.error, OSError):
            pass
        return True
