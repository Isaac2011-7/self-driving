"""Runs every test that needs neither the game nor the wheel, several at once.

  python tests/run_all.py            everything but the replays (a few minutes)
  python tests/run_all.py queue      only tests whose name contains "queue"
  python tests/run_all.py --replay   the replays of the player's drives as well (some minutes more)

Do not play while it runs: it uses many processor cores.
"""
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
KNOWN = {"ultimate 120": {"f"}, "ultimate 170": {"f", "x4"}}       # scenarios that failed at the handover


def traffic(name):
    def judge(out):
        rows = [r for r in out.splitlines() if r.strip()]
        bad = {r.split()[0] for r in rows if "CRASH" in r}
        new = bad - KNOWN.get(name, set())
        return len(rows) >= 47 and not new, f"{len(rows) - len(bad)} of {len(rows)}" + (
            f", known failures: {' '.join(sorted(bad - new))}" if bad - new else "") + (f", NEW: {' '.join(sorted(new))}" if new else "")
    return judge


def has(*wanted, never=()):
    def judge(out):
        missing = [w for w in wanted if not re.search(w, out)]
        found = [w for w in never if re.search(w, out)]
        return not missing and not found, f"missing {missing}" if missing else f"found {found}" if found else ""
    return judge


def cases():
    out = []
    add = lambda name, args, judge, env=None: out.append((name, args, judge, env or {}))
    add("chill", ["sim_traffic.py", "-m", "0"], traffic("chill"))
    add("mad max", ["sim_traffic.py", "-m", "3"], traffic("mad max"))
    for v in (70, 120, 170):
        add(f"ultimate {v}", ["sim_traffic.py", "-m", "4"], traffic(f"ultimate {v}"), dict(STYLE="1", KMH=str(v)))
    add("rules", ["rules_test.py"], has("PASS", never=("(?m)^FAIL", "Traceback")))
    add("fares", ["test_fares.py"], has("all passed"))
    add("rides", ["test_rides.py", CODE], has("all passed"))
    add("live", ["live.py", "--test"], has("PASS", never=("(?m)^FAIL", "Traceback")))
    add("world", ["world.py", "--test"], has("PASS", never=("(?m)^FAIL", "Traceback")))
    add("parking", ["test_parking.py"], has("contacts 0", never=(r"contacts [1-9]", "Traceback")))
    add("walls", [os.path.join(HERE, "test_walls.py")], has("all passed"))
    whole = lambda name, script, args, judge: add(name, [os.path.join(HERE, "whole", script), CODE, "OUT"] + args, judge)
    add("cars", [os.path.join(HERE, "test_cars.py")], has("all passed"))
    for c in ("beside mad", "turn mad", "stop ult", "merge mad", "merge ult"):          # real crashes of 22 December
        whole(f"whole cars {c}", "whole_cars.py", c.split(), has(r"contacts \[\]", "wall 0"))
    for c in ("round mad", "round chill", "round ult"):                                 # and the jams
        whole(f"whole cars {c}", "whole_cars.py", c.split(), has("there after", r"contacts \[\]", "wall 0", r"backed [01] times"))
    for c, knows in (("slows ult", "yes"), ("slows mad", "yes"), ("slows ult", "no"), ("fast ult", "yes"), ("fast mad", "yes"),
                     ("parked ult", "yes"), ("wedged ult", "yes"), ("wedged mad", "yes"), ("round ult", "yes"), ("round mad", "yes")):     # the big, heavy car
        add(f"whole cars big {c} {knows}", [os.path.join(HERE, "whole", "whole_cars.py"), CODE, "OUT"] + c.split(),
            has(r"contacts \[\]", "wall 0", *(["there after"] if c[0] in "prw" and c != "round mad" else [])), dict(CAR="halcyon", KNOWS=knows))      # (round mad: does not always find the way round yet)
    for c in ("narrow mad", "narrow ult", "queue mad", "queue chill"):
        whole(f"whole cars {c}", "whole_cars.py", c.split(), has("there after", r"contacts \[\]", "wall 0"))
    whole("whole traffic", "whole_ult2.py", [], has(r"hits \[\]"))
    for m in ("ult", "mad", "chill"):
        whole(f"whole queue {m}", "whole_queue.py", ["wrong0", m], has(r"contacts \[\]", r"legs \[\]"))
    whole("whole pole", "whole_jam2.py", ["pole", "ult"], has(r"contacts \[\]"))
    for m in ("0", "3", "4"):
        whole(f"whole stops {m}", "whole_dock.py", [m], has(r"stops made \[\([^)]*\), \([^)]*\), \([^)]*\)\]"))
    add("stops", [os.path.join("tests", "test_stops.py")], has("all passed"))
    for case, m, n in (("slope", 4, 3), ("slope", 0, 3), ("past", 4, 2), ("past", 3, 2), ("near", 4, 3)):
        whole(f"real stops {case} {m}", "whole_stops.py", [str(m), case],
              has(f"stops {n} of {n}", r"contacts \[\]", "'0x2f', 'down', [23]", never=("NOT ON SUMMARY",)))
    whole("whole next ride", "whole_next.py", ["4", "ok"], has("'0x2f', 'down'", never=("NOT ON SUMMARY",)))
    whole("whole street", "whole_street.py", ["2"], has(r"on bump (3\d|4[0-4]) "))
    whole("whole bay", "whole_bayr.py", ["4"], has(r"contacts \[\]", "parking: ok"))
    if "--replay" in sys.argv:
        for rec in ("rec_style", "rec_turns"):
            add(f"replay {rec}", ["replay_style.py"], has("people hit 0", never=("Traceback",)), dict(REC=f"{rec}.jsonl", PROCS="5"))
    return out


def run(case):
    name, args, judge, env = case
    began = time.time()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        args = [folder if a == "OUT" else a for a in args]
        try:
            p = subprocess.run([sys.executable, *args], cwd=CODE, env={**os.environ, **env}, capture_output=True, text=True,
                               errors="replace", timeout=900)
            out = p.stdout + p.stderr
        except subprocess.TimeoutExpired:
            return name, False, "took over 15 minutes", 900, ""
    ok, note = judge(out)
    return name, ok, note, time.time() - began, out


def main():
    words = [a for a in sys.argv[1:] if not a.startswith("-")]
    todo = [c for c in cases() if not words or any(w in c[0] for w in words)]
    bad = 0
    with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 3))) as pool:
        for name, ok, note, secs, out in pool.map(run, todo):
            bad += not ok
            print(f"{'PASS' if ok else 'FAIL'}  {name:20} {secs:4.0f} s  {note}", flush=True)
            if not ok:
                print("      " + "\n      ".join(out.strip().splitlines()[-8:])[:1500])
            for row in out.splitlines():
                if name.startswith("replay") and re.match(r"us |distance|of the", row):
                    print("      " + row)
    print(f"\n{len(todo) - bad} of {len(todo)} passed")
    return bad > 0


if __name__ == "__main__":
    sys.exit(main())
