# Taxi Life self-driving

A Python program that drives **Taxi Life: A City Driving Simulator** (Epic copy, v1.18.30464, Windows) from outside the game and turns a real **Logitech G920** wheel. No mod, no AI at run time: plain Python 3.12, standard library only.

**Everything known about this project is in [SELF-DRIVING-T3-CODE.md](SELF-DRIVING-T3-CODE.md).** It is long. Read its sections 1 to 4 before the first change; look up the rest by heading when you need it.

## Start here
1. The open work is in section 2 of that file. First job: check the fixes of 22 December (evening) in the logs of the next real drive.
2. Before changing anything, make a copy of the `.py` files you will touch in `old_versions/`. There is no git here.
3. Test: `python tests/run_all.py` (a few minutes, no game needed). Close the game first, or at least do not play while it runs.

## Commands
- Start the button: `python -u autopilot.py` (F8 toggles driving). Only one copy may run at a time.
- Traffic scenarios: `python sim_traffic.py -m 0` (CHILL), `-m 3` (MAD MAX); ULTIMATE: set `STYLE=1` and `KMH=70`, `120` or `170`, then `-m 4`.
- Against the player's recorded drives: `python replay_style.py`; second drive: set `REC=rec_turns.jsonl`.
- What happened in a real drive: `drives/drive-MMDD-HHMMSS.csv`, `hits.jsonl` (what was hit), `fare_events.jsonl` (passenger patience).

## Rules that must hold
- Never replace or stop a running `autopilot.py` while `driving.flag` exists: the car is moving. To close it otherwise, create `close.flag` and wait for the process to end.
- The player pressing the brake must always end self-driving at once.
- Never hit people. This outranks speed in every mode.
- By hand the wheel must feel like a normal car's: `GameFeel.REAL = (0.2, 0.25)` in `autopilot.py` (damper, spring; (0.5, 0.65) was way too tense for the user on 23 December). Always fade it in after self-driving, never at once.
- Only the keys Q and E (blinkers) and V (next ride) may be pressed, and only as now. Ask before adding any other key, or anything that spends in-game money.
- Do not touch the user's own mods `TaxiHorizon` and `THRecon` in the game folder.
- Nothing may scan or run in the background unless the user started it.
- Passing in simulation is not proof. Say plainly what was only simulated and check the logs of the next real drive.

## The user
Wants short, plain answers, no jargon. Tells you clock times when something went wrong: look them up in the logs. In ULTIMATE with nobody aboard they want it wild, fast and smooth; hesitation, sawing at the wheel and pointless reversing bother them most.
