# Guide for an AI assistant

This program drives **Taxi Life: A City Driving Simulator** (Epic v1.18.30464, or Steam, Windows) from outside the game and turns a real **Logitech G920**. Plain Python 3.12, standard library only.

## Setting it up for someone
Do these in order and tell them, in plain words, only the step that needs them.
1. Check Python 3.12+ (`python --version`). Install it if missing.
2. Run `python check_setup.py`. Fix each MISSING line, run it again until it says Ready. They install the game and G HUB and plug in the wheel themselves.
3. They start the game, sit in the car with the engine on, on a road.
4. They double-click `2 - DRIVE.bat`, pick a mode, click the game, press F8. Tell them first: **the brake stops it**.
5. Optional Start menu entry: `add_to_start_menu.ps1`.

If something fails: `overlay.err` and `overlay.log`. A different game build means the addresses at the top of `finder.py` are wrong (`python finder.py` shows what it finds).
Steam: `scenery.game_dir()` finds the game in a Steam library, but the addresses in `finder.py` were only checked on the Epic copy. On Steam, run `python finder.py` first and say plainly if it finds no car.
To start fresh: `python start_over.py` (ask them first).

## Changing the code
- Read sections 1 to 4 of [SELF-DRIVING-T3-CODE.md](SELF-DRIVING-T3-CODE.md) first; look up the rest by heading. It is the original author's working notes: dates, logs, recordings and folders such as `old_versions/` that it mentions are not in this repo.
- Test: `python tests/run_all.py` (a few minutes, no game needed; run `check_setup.py` first). The `--replay` option needs driving recordings that are not included.
- Map data (`citymap.json`, `scenery_*.json`, `lanes.json`) comes from the player's own game. Never commit it.

## Rules that must hold
- Never replace or stop a running `autopilot.py` while `driving.flag` exists: the car is moving. To close it, create `close.flag` and wait.
- The player pressing the brake must always end self-driving at once.
- Never hit people. This outranks speed in every mode.
- By hand the wheel must feel like a normal car's (`GameFeel.REAL` in `autopilot.py`), faded in after self-driving.
- Only the keys Q, E and V may be pressed, as now. Ask before adding a key or anything that spends in-game money.
- Nothing may scan or run in the background unless the user started it.
- Passing in simulation is not proof. Say plainly what was only simulated.