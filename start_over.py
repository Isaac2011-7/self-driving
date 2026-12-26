"""Makes the program forget what it learned on this PC, for a new player or a fresh start.

Nothing is deleted: it all moves to backup/<date and time>/.  python start_over.py
"""
import glob
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LEARNED = ("lanes.json", "cars.json", "wheel_feel.json", "citymap.json", "lane_spots.bin", "scenery_*.json", "hits.jsonl",
           "fare_events.jsonl", "fare_log.jsonl", "last_drive.csv", "last_run.csv", "overlay.log", "overlay.err", "drives")


def main():
    if os.path.exists(os.path.join(HERE, "driving.flag")):
        print("It is driving, or was not closed properly. Close Self-Drive first. (If it is closed, delete driving.flag.)")
        return 1
    found = [p for pattern in LEARNED for p in glob.glob(os.path.join(HERE, pattern))]
    if not found:
        print("Already fresh: nothing learned yet.")
        return 0
    if input("Close Self-Drive first. Type YES to start over: ").strip().upper() != "YES":
        print("Nothing changed.")
        return 0
    to = os.path.join(HERE, "backup", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(to)
    for path in found:
        shutil.move(path, to)
    print(f"Moved {len(found)} items to {to}\nNow run \"1 - SETUP.bat\".")
    return 0


if __name__ == "__main__":
    sys.exit(main())