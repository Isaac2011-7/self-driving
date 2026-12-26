"""Active fare and speed limit from a running Taxi Life. Read-only.

Addresses come from finder.py.
"""
import math
import struct

from game import GameLost


def _array(g, addr, limit=64):
    """(data pointer, count) of a TArray; count 0 if it looks like stale memory."""
    p, n, cap = g.get(addr, "Qii")
    return (p, n) if p > 0x10000 and p % 8 == 0 and 0 < n <= cap and n <= limit else (p, 0)


def _nodes(g, task):
    """A task's FTransform nodes as [(x, y), ...] in metres."""
    p, n = _array(g, task + 0x78)
    pts = [tuple(v / 100 for v in g.get(p + 48 * i + 16, "2f")) for i in range(n)]
    ok = all(math.isfinite(v) and abs(v) < 1e5 for xy in pts for v in xy)
    return pts if ok else []


def _active_tasks(g, tm):
    p, n = _array(g, tm + 0xD8, 16)
    for i in range(n):
        ip, m = _array(g, p + 24 * i + 8, 16)     # FActiveTaskWrapper.InnerArray
        for j in range(m):
            yield g.get(ip + 8 * j, "Q")           # UActiveTask*


def mission(game, tm):
    """None without a fare, else {id, stage, pickup, destination, stops}.

    The manager's "current task" stays empty until the passenger is in, so the
    accepted fares are read from its active pool. stage comes from where the GPS
    route ends: "to_pickup", "to_destination", or None if it matches neither."""
    try:
        current = game.raw(tm + 0x190, 16)
        found = []
        for active in _active_tasks(game, tm):
            task = game.get(active + 0x38, "Q")
            pts = _nodes(game, task)
            if len(pts) > 1:
                found.append((game.raw(task + 0x48, 16), pts))
        if not found:
            return None
        route = game.route() if game.addr else []
        best = None
        for ident, pts in found:
            stage, off = None, 1e9
            if route:
                a, b = math.dist(route[-1], pts[0]), math.dist(route[-1], pts[-1])
                off = min(a, b)
                if off < 60:
                    stage = "to_pickup" if a < b else "to_destination"
            rank = (ident != current, off)
            if best is None or rank < best[0]:
                best = (rank, dict(id=ident.hex(), stage=stage, pickup=pts[0], destination=pts[-1], stops=pts))
        return best[1]
    except (GameLost, struct.error, OverflowError):
        return None

def speed_limit(game, widget_addr):
    """km/h from a live USpeedLimitPreviewWidget, or None.

    Blueprint templates also hold 50, so a widget with no text block is rejected."""
    try:
        text, = struct.unpack("<Q", game.raw(widget_addr + 0x260, 8))
        limit = game.get(widget_addr + 0x274, "i")
        return limit if text > 0x10000 and text % 8 == 0 and 0 < limit <= 200 else None
    except (GameLost, struct.error, OverflowError):
        return None
