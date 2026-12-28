"""Says what is ready and what is missing, then builds the city map from your own copy of the game.

  python check_setup.py        (or double-click "1 - SETUP.bat")
"""
import os
import subprocess
import sys

import citymap
import scenery

GAME_BUILD = "30464"            # the memory addresses in finder.py are for this build (v1.18.30464, Epic)


def shell(command):
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True).stdout.strip()


def say(ok, good, bad):
    print(("  OK    " + good) if ok else ("  MISSING  " + bad))
    return ok


def main():
    print("Self-driving setup check\n")
    ok = say(os.name == "nt", "Windows", "this only works on Windows")
    ok &= say(sys.version_info >= (3, 12), "Python " + sys.version.split()[0], "install Python 3.12 or newer from python.org")
    game = say(os.path.isfile(scenery.PAK), "Taxi Life found: " + scenery.game_dir(),
               "Taxi Life (Epic Games or Steam). Installed somewhere else? Set TAXILIFE_DIR to its folder")
    ok &= game
    if game:
        build = shell("Get-ChildItem $env:ProgramData\\Epic\\EpicGamesLauncher\\Data\\Manifests\\*.item | "
                      "ForEach-Object { Get-Content $_ -Raw | ConvertFrom-Json } | "
                      "Where-Object DisplayName -like '*Taxi Life*' | ForEach-Object AppVersionString")
        if GAME_BUILD not in build:
            print(f"  WARNING  game build is not {GAME_BUILD} ({build or 'unknown'}). The addresses at the top of finder.py "
                  "may need updating before it can drive.")
    ok &= say(bool(shell("Get-PnpDevice -PresentOnly | Where-Object InstanceId -like '*VID_046D&PID_C262*'")),
              "Logitech G920 plugged in", "plug in the Logitech G920 and its power adapter")
    ok &= say(bool(shell("Get-Process lghub* -ErrorAction SilentlyContinue")), "Logitech G HUB running", "install and open Logitech G HUB")
    if game:
        print("\nReading the city from the game (under a minute)...")
        citymap.load()
        scenery.lane_spots()
        print("  OK    map built")
    print("\nReady. Start the game, then double-click \"2 - DRIVE.bat\"." if ok else "\nFix what is MISSING, then run this again.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())