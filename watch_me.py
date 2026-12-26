"""Records how the player drives: steering, pedals, speed and nearby traffic. Reads only.

One beep: recording. Two beeps: finished. It ends when the player leaves the game for 12 seconds,
or after 9 minutes of driving."""
import json
import math
import time
import winsound

from game import Game, GameLost
from lights import next_light, signals
from mission import speed_limit
from vehicle import describe
from world import World

FILE = "my_driving.jsonl"
MAX_LIVE, MAX_WAIT, AWAY = 1200, 1800, 12


def main():
    g, w, live, last_seen, begun = None, None, 0.0, time.time(), time.time()
    rows = crashes = 0
    struck = 0
    old = None
    with open(FILE, "w") as out:
        while live < MAX_LIVE and time.time() - begun < MAX_WAIT + MAX_LIVE:
            now = time.perf_counter()
            try:
                if g is None:
                    g = Game()
                if not g.focused():
                    if live > 20 and time.time() - last_seen > AWAY:
                        break
                    old = None
                    time.sleep(0.3)
                    continue
                last_seen = time.time()
                if g.finder is None:
                    g.feed()
                    w = World(g)
                    winsound.Beep(880, 150)
                s = g.state()
            except GameLost:
                time.sleep(1.0)
                if g:
                    g.close()
                g = None
                continue
            row = dict(t=round(now, 3), x=round(s["x"], 3), y=round(s["y"], 3), yaw=round(s["yaw"], 4),
                       tyre=round(s["steer"][0], 2), axis=round(s["wheel_axis"], 4),
                       gas=round(g.get(g.addr[2] + 0x30C, "f"), 3), brake=round(g.get(g.addr[2] + 0x310, "f"), 3),
                       hand=g.get(g.addr[0] + 0x3F1, "B"))
            try:                                    # gear, last collision; the car itself once in a while
                row["gear"] = g.get(g.get(g.addr[0] + 0x2A0, "Q") + 0x2E0, "i")
                when = g.get(g.addr[0] + 0x530, "q")
                if when != struck:
                    struck, row["struck"] = when, [round(v / 100, 2) for v in g.get(g.addr[0] + 0x554, "2f")]
                if rows % 900 == 0:
                    row["car"] = {k: round(v, 2) if isinstance(v, float) else v for k, v in describe(g).items()}
            except GameLost:
                pass
            if rows % 3 == 0:
                w.update(now, s["x"], s["y"], 60.0)
                row["near"] = [[t.kind[0], round(t.x, 1), round(t.y, 1), round(t.yaw, 2), round(t.vx, 1), round(t.vy, 1),
                                round(t.half, 1)] for t in w.things]
                row["limit"] = min((v for v in (speed_limit(g, a) for a in w.limits) if v), default=None)
                ahead = [(s["x"] + i * math.cos(s["yaw"]), s["y"] + i * math.sin(s["yaw"])) for i in range(80)]
                near = [r for r in w.signals if abs(r[2] - s["x"]) < 90 and abs(r[3] - s["y"]) < 90]
                q = next_light(ahead, signals(g, near))
                row["light"] = [q["state"], round(q["distance"], 1)] if q else None
            out.write(json.dumps(row) + "\n")
            if old:
                live += min(0.2, now - old)
            old = now
            rows += 1
            time.sleep(max(0.0, 0.033 - (time.perf_counter() - now)))
    if g:
        g.close()
    winsound.Beep(880, 120)
    winsound.Beep(1175, 160)
    print(f"recorded {live:.0f} s of driving, {rows} samples")


if __name__ == "__main__":
    main()