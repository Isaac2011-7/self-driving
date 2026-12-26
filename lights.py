"""Traffic lights of a running Taxi Life. Reads game memory only.

ATrafficSignal + 0x238 is traffic::SignalState; its value names come from the
game's debug symbols. The lane rule and STOP_BACK were inferred from where the
signals sit along a saved route and have not been checked by driving.
"""
import math

from driver import wrap

# traffic::SignalState: RED, YELLOW, GREEN, RED_AND_YELLOW, TURNED_OFF, BLINKING_GREEN.
# Red+yellow means "still stop"; blinking green is green that is about to end.
STATES = {0: "red", 1: "yellow", 2: "green", 3: "red", 4: "off", 5: "green"}

FACING = 90        # signal yaw minus travel heading (degrees) for a light that faces our approach
FACING_TOL = 40
SIDE = (-1.0, 10.0)    # metres to the right of the path (negative is left)
STOP_BACK = 8.0    # stop line this far before the signal pole: the crosswalk lies between (estimate)


def signals(game, rows):
    """rows: (address, class, x, y, yaw in degrees, 0) from finder.py."""
    out = []
    for a, cls, x, y, yaw, *_ in rows:
        a = int(a)
        raw = game.get(a + 0x238, "I")
        out.append(dict(address=a, kind="pedestrian" if "Pedestrian" in cls else "car",
                        x=float(x), y=float(y), yaw=math.radians(float(yaw)),
                        state=STATES.get(raw, "unknown"), raw=raw))
    return out


def next_light(path, signals):
    """First car light governing our lane along path (starts at the car, ~1 m spacing), or None."""
    if len(path) < 2:
        return None
    s = [0.0]
    for a, b in zip(path, path[1:]):
        s.append(s[-1] + math.dist(a, b))
    best = None
    for sig in signals:
        if sig["kind"] != "car":
            continue
        p = (sig["x"], sig["y"])
        i = min(range(len(path)), key=lambda j: math.dist(path[j], p))
        if math.dist(path[i], p) > 14:
            continue
        # heading of the approach, taken before the pole so a turn in the junction does not skew it
        lo = max(0, min(i - 12, len(path) - 2))
        hi = max(lo + 1, i - 3)
        h = math.atan2(path[hi][1] - path[lo][1], path[hi][0] - path[lo][0])
        dx, dy = p[0] - path[i][0], p[1] - path[i][1]
        side = -dx * math.sin(h) + dy * math.cos(h)
        along = s[i] + dx * math.cos(h) + dy * math.sin(h)   # also right past either end of the path
        facing = math.degrees(wrap(sig["yaw"] - h - math.radians(FACING)))
        distance = along - STOP_BACK
        if not (SIDE[0] <= side <= SIDE[1] and abs(facing) <= FACING_TOL) or distance < -4:
            continue
        if best is None or distance < best["distance"]:
            best = dict(distance=max(distance, 0.0), state=sig["state"], address=sig["address"])
    return best


class Timer:
    """Learns how long each light's states last. Assumes fixed cycles.

    Feed it often, with a time that stops while the game is paused if possible:
    a pause in the middle of a phase would be counted as part of it."""

    MAX_GAP = 1.0      # a longer hole in the samples spoils the current phase

    def __init__(self):
        self.seen = {}      # address -> [state, start or None if the start was missed, last sample]
        self.length = {}    # (address, state) -> seconds

    def feed(self, t, address, state):
        cur = self.seen.get(address)
        if cur is None or not 0 <= t - cur[2] <= self.MAX_GAP:
            self.seen[address] = [state, None, t]
        elif state != cur[0]:
            if cur[1] is not None:
                self.length[address, cur[0]] = t - cur[1]
            self.seen[address] = [state, t, t]
        else:
            cur[2] = t

    def remaining(self, address):
        """Seconds until this light changes, or None if not yet known."""
        cur = self.seen.get(address)
        if cur is None or cur[1] is None:
            return None
        total = self.length.get((address, cur[0]))
        return None if total is None else max(total - (cur[2] - cur[1]), 0.0)
