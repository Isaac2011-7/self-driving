# Self-driving T3 code: everything about this project

Handed over on 22 December 2026. The user moves the work from Claude Code (desktop app) to T3 Code. This file holds what was built, how it works, what was measured, what failed and what is next. The code is in this folder.

Contents
1. What the user wants
2. State now, and the next jobs
3. How to run it and how to test it
4. How the program works
5. What was measured (numbers to trust)
6. How the user drives, and how ULTIMATE copies it
7. Parking
8. Fares, patience and the next ride
9. Mistakes made and what fixed them
10. The test programs
11. Recording the user's driving
12. Logs and how to read them
13. What was changed outside this folder, and how to remove it
14. Files in this folder
15. Not known, not built
Appendices A to G: the original notes, unchanged (memory offsets, fares, garage, scenery, city map, driving playbook, turns)

---

## 1. What the user wants

Full self-driving in Taxi Life with the **real wheel turning**: smooth, never hitting people, cars or objects. A button on the screen with three modes.

| Mode | Behaviour |
|---|---|
| CHILL | Calm, obeys everything |
| MAD MAX | Like Tesla's Mad Max: quick, overtakes, does not crash; behaves near police |
| ULTIMATE, nobody aboard | "No rules": no speed limit, red lights, lanes or police. Weaves through cars, uses oncoming lanes, **drives the way the user drives**. Not jerky, no hesitation, no hitting people |
| ULTIMATE, passenger aboard | Obeys red lights, 10 to 15 mph over the limit, watches the patience bar |

In all modes: avoid all objects, reverse properly when stuck, blinkers, speed bumps, police, automatic fares, know which car it is.

Their own words, over time: "avoid all objects at all costs", "way too jerky", "it stopped and thought people were coming", "I don't know why it says it was blocked when nothing was blocking it", "it doesn't know how to park", "there's hesitation". On the recordings of their own driving: do not copy the mistakes, crashes or pedestrians; copy the turns, how they slow down and how they get around cars.

What they were about to ask for when they moved to T3 Code: take over the computer, put self-driving in ULTIMATE, do **4 or 5 taxi rides, record them all, list what went wrong and what went right, then fix it.** That has not been done. They stopped it before screen control was granted, so nothing was clicked.

---

## 2. State now, and the next jobs

### After the five rides of 22 December, 16:52 to 17:46
The user let it drive 5 rides in ULTIMATE (4 finished; ride 4 was given up after 8 minutes in a jam). Evidence: `recordings/rides_1222_1652` (pictures, drive logs, hits, `problems.txt` with what the user reported and how they got out by hand). The fixes below were put in the same evening. **They are only tested in simulation: check them in the logs of the next real drive.** The version before is `old_versions/before_rides_fix`.

| What went wrong | Cause | Fix |
|---|---|---|
| Hit parked cars, poles, pots it knew | The car turns 11 to 20 % less than assumed at speed; only the planned line was checked, not the car's own track | `driver.slip()`, `unstick.foresee()`, no bend cutting beside walls (`Driver._held`) |
| 400 contacts with a fountain, not in the map | Level names lost their number, so 24 levels were skipped | `scenery.levels()`; what is touched twice becomes a wall (`blackbox.touch`) |
| Pushed with "-39 cm each side" | Negative room was accepted | `unstick.tight()`, `touch.pressing()` |
| Hit moving cars | Traffic was checked on the lane, not on the line really driven; car against us counted as driving off | check after `racer.plan`, `unstick.clash()` at any speed |
| Stood 8 minutes behind a stuck car | tight mode switched off the planner that goes round; the jam timer reset itself | forward ways first, one clean reverse, then waiting (`Patience`) |
| Rolled 20 m past the pick-up | hardly any brake under 0.8 m/s, on a slope | `Pedals`: target 0 ends in a standstill |
| Did not take the next ride | the finished ride is still listed while the summary is open | `fares.over`; V 2.5 s after the summary |
| "no counter moved" | those counters are reset at once by the game | reads the game's list of broken laws (not yet seen live) |

Check in the next drive: "close to something" or "braking for a car" with nothing there (phantoms, hesitation); V after a drop-off; `laws` in `fare_events.jsonl` at the first real knock; nearest_known above 2 in `hits.jsonl` (still missing from the map). Not solved: the 75 km/h hit at 14:48; very tight parking gaps; in a narrow street empty ULTIMATE still makes 3 to 4 short reverses. The drive replays went from 78 % and 87 % of the user's distance to 75 % and 86 %, own-fault car hits from 4 and 1 or 2 to 2 and 1, windows touching a wall from 10 and 7 to 1 and 0.

Merging trap: `autopilot.session()` is one long function. Two changes used the names `hard` and `failed` for different things; look for that when combining work.

### The big car (22 December, 22:43 to 22:53, Halcyon)
Evidence: `recordings/halcyon_1222_2243`. It hit cars at 33 to 79 km/h and stood wedged between two cars for minutes. Its size was known; its strength was not: **the Halcyon brakes with 6.4 m/s2 at full pedal and pulls with 2.6; the Parallax with 15.7 and 5.7.** All planning used the Parallax numbers, and the last check even let go of the pedal (`hard / 18`). Section 5 has the Parallax values only.
- `vehicle.py`: `KNOWN`, `CAREFUL` for a new car, `strength()` sets what all planners count on, `Learner` measures while driving and keeps it in `cars.json` (made on the first difference).
- Both cars turn 8 % less than their tyres ask for at walking pace: `driver.slip()`, `maneuver.LAZY`.
- Wedged: `Escape` presses up to the full pedal in a weak car; "the game does not let the car move" reset its own timer and never tried again; straight back may go closer to standing cars after three failures.
- Tests: `whole_cars.py` cases fast, slows, parked, wedged with `CAR=halcyon`, `KNOWS=no` for a car never measured. "round mad" with the Halcyon does not always find the way.
- ULTIMATE stops about 4 m short of a standing car, to be able to swing out; the user wants never closer than 2 to 3 feet.

### Earlier: the drive of 14:44 to 14:59 (history)
It was driven with the newest version (swapped in at about 14:41). It went badly. The simulator had passed nearly everything, so **the simulator does not cover what goes wrong in the real game.** Evidence is in `hits.jsonl` and `drives/drive-1222-14*.csv`. "Known" is the distance in metres from the hit to the nearest thing already in the program's wall list; about zero or negative means **the program knew the object was there and hit it anyway.**

| Time | Mode | Speed | Hit | Known | What it said it was doing |
|---|---|---|---|---|---|
| 14:46:38 | ULTIMATE | 34 km/h (41 to 0 at once) | parked car `BP_VehicleWithCarAlarm_C` at (4770.7, -5658.0) | -0.13 | speed bump, then bend |
| 14:46:59 | ULTIMATE | 32 | pole `BP_Pole_1_C` at (4625.2, -5689.6) | 0.03 | car ahead, 8 m |
| 14:47 | ULTIMATE | 3 to 7 | the same row of poles, about 60 contacts | 1.4 to 1.6 | "squeezing through, -10 to -35 cm each side" |
| 14:48 | ULTIMATE | 75 | AI car at (3651.3, -5224.3) | 4.8 | car ahead, 0 m |
| 14:49 | ULTIMATE | 20, then stuck | scooter `BP_Scooter_Interactive_01_C` at (3834.3, -4802.5) | -0.16 | bend coming |
| 14:49:51 | ULTIMATE | 70 | pole at (3743.5, -4729.8) | -0.18 | speed bump |
| 14:53 | MAD MAX (passenger) | 3 to 4 | accident barrier `S_RoadCrashBarrier_Whit` at (4416.6, -5544.3), about 110 contacts | -0.09 | "squeezing through, -39 cm each side" |
| 14:55 | HURRY / CHILL (passenger) | 30 to 35 | AI car at (4976.6, -5475.2) | 3.9 | bend |

Contacts named `Barcelona_Generated_Roa...` are the road surface itself (bumps, kerbs), not crashes.

The passenger's patience fell from 70 to 36 between 14:53:35 and 14:54:18 while it pushed against the barrier, and to 0 at 14:58:59. The ride was lost. **The car is at 0 % repairs**, so it needs a tow and a repair before more rides; the program does not take new rides while the car is low.

### Job 1: it hits things it knows about
Facts: the parked car, both poles, the scooter and the barrier were in the wall list. Two of the hits came while the reason was "bend" or "bend coming", two while "speed bump".

Not yet looked into. Places to check first (these are guesses):
- `driver.py` `reshape()` / `racing_line()` with `brain.reach = 0.8` and `brain.bold` (both new, ULTIMATE only) cut the inside of bends. `Fence` / `narrow` in `autopilot.py` may not be checked against that final line.
- `style.py` `Weaver.plan()` clears walls with only 0.12 m of room in its "accepted" set, and removes walls around the car's own position for the first 3 stations.
- `bump_speed()` only changes speed; the line past parked cars near a speed bump comes from the planner.
- The last safety check, `unstick.touches()`, looks only about as far as `may` allows at low speed. Find out at which distance it saw each object.
- Position error: compare the logged `x, y, yaw` just before the hit with the wall circle.

Good way to do it: a small script that takes the time of each hit, loads that second of the drive log, `scenery.walls_near(x, y)` and prints the planned line, the distance to the wall along it, and what each check said. Then turn each hit into a fixed test case.

### Job 2: "squeezing through, -39 cm each side" must not push
`thread()` in `unstick.py` returns the room. With clearly negative room (say under -5 cm) it should stop, back off and look for another way, not press on. It made about 170 contacts in two places in one drive. The minus values were accepted on purpose because the map draws some things too fat (`slim` takes 0.18 m off). A repeated contact in `hits.jsonl` / `blackbox.py` at the same place is proof that the object is real: use that as the signal to stop pushing.

### Job 3: it drove into moving cars (75 km/h and 30 to 35 km/h)
Look at both moments: 14:48 at (3651, -5224) and 14:55:3x at (4976, -5475). Check whether the car was in `world.things`, when it appeared and what speed was planned.

### Job 4: then do what the user asked
4 or 5 rides in ULTIMATE, recorded (section 11), list of right and wrong, fixes.

### Still failing in simulation
- `f`: a car swerves into us at the last moment, at 120 and 170 km/h (about 0.3 s of warning).
- `x4`: a car pulls out late, at 170 km/h (fixed at 120).
- `works` (roadworks) in MAD MAX: a light touch while backing out.
- Very tight parking gaps (5.9 m half spacing) are often refused.

### Works in simulation, and not confirmed in the real game
- Parking with `parking.py` (section 7). Watch the first real parkings.
- Pressing V for the next ride (section 8). The screen was read correctly in the real game; the key press itself has never been seen to work there.

---

## 3. How to run it and how to test it

Needs: Windows, Python 3.12 (only the standard library), the Logitech G920, the game. Logitech G HUB is installed.

- **Start:** `python -u autopilot.py`, or `self_driving.pyw`, or `Start Self-Drive.bat`. A small button appears at the top of the screen. Pick CHILL, MAD MAX or ULTIMATE, click the game, press **F8** or the button.
- **Stop:** press the brake (at once), F8, or the button. The X closes the program.
- **Test without the button:** `python autopilot.py --drive 30 --mode 3` engages at once and stops after 30 s. Modes: 0 CHILL, 3 MAD MAX, 4 ULTIMATE.
- The engine must run, and the car should stand on or near the road. If it asks to turn the wheel a little, do that and press F8 again.
- The game freezes when another window is in front. The overlay is made so that it never takes the focus.
- **Only one copy may run.** On handover a copy may still be running from the old folder: close it with its X before starting this one.

**Swapping in a new version safely:** if `driving.flag` exists, wait. Otherwise create an empty file `close.flag`, wait until the old process has ended, delete `close.flag` if it is still there, start the new one with its output in `overlay.log` and `overlay.err`.

**Tests:** `python tests/run_all.py`. See section 10.

---

## 4. How the program works

### One pass of the loop
`autopilot.py`, `Autopilot.session()`, 100 times a second:

1. Read the wheel (`wheel.py`) and the car (`game.py`). Player braking more than 0.12 ends it at once.
2. Ten times a second, taking turns: the GPS route and the fare; then the traffic, the plan and the speed.
3. Choose a line and a speed:
   - ULTIMATE with nobody aboard: `style.py` `Weaver.decide()`.
   - Otherwise: `live.py` `Senses.update()` (lights, limit, cars, people) and `modes.py` `LaneKeeper` (overtaking), with `ultimate.py` `Racer` only for small dodges and standing things.
   - Tight place: `unstick.py` `thread()` ("squeezing through").
4. `driver.py` `Driver.plan()` turns the line into a wheel angle and a bend speed; `smooth()` makes it a natural movement.
5. Last safety check: `unstick.py` `touches()` ("obstacle close", "right behind it").
6. Cannot go on: `maneuver.py` finds legs, `unstick.py` `Escape` drives them.
7. At a stop: `parking.py` `Park`.
8. `modes.py` `Pedals` and `foot()` turn speed into pedals; `steering.py` `Servo` turns the angle into motor force.

### Helpers beside the loop
- `scout.py`: a **separate process** that reads walls, speed bumps, police and searches ways out, so that the steering never waits.
- `fares.py`: a thread that follows the fare and the patience.
- `rides.py` `NextRide`: a thread that reads the summary screen, only while the car waits.
- `watch()`: a watchdog. If the loop stands still for 0.7 s (1.6 s when the car stands), pedals are released.
- `blackbox.py`: writes every collision to `hits.jsonl`.

### Where the game data comes from
The game is Unreal Engine 4.27. It is read and written from outside with `ReadProcessMemory` / `WriteProcessMemory`. Addresses come from the game's own debug symbols, which Epic's copy ships. Starting points relative to the exe: GWORLD 0x5FC4780, GENGINE 0x5FC0E78, GOBJECTS 0x5E7FBF0, GNAMES 0x5E43880 (`finder.py`). **A game update moves these.** Then they must be read again from the new symbols: `tools/reverse_engineering/pdb2.py`, `pdb3.py`, `pdb_enum.py`.

Only these things are written: pedals and handbrake, the input lock, and the four wheel force settings (put back afterwards).

### Coordinates
Metres; x and y as in the game, **y grows to the right**, yaw in radians. Sideways offsets are positive to the right. Wheel degrees are positive to the right; motor force is positive to the left (`SIGN = -1`).

### The wheel
HID++ feature 0x8123 (constant force) goes straight to the wheel's firmware, so the game keeps the wheel too. Forces expire by themselves after 150 ms. The motor's effect slot is wiped when the game starts: `renew()`. While driving, the game's own forces are switched off and faded in afterwards like a normal car's wheel (`GameFeel.REAL = (0.2, 0.25)`, about 0.6 Nm; (0.5, 0.65), 1.5 Nm, was way too tense for the user on 23 December; sources claim 0 to 2 or 2 to 3 Nm for normal driving, none was a measurement). Full strength (1, 1) felt far too tight after disengaging. The game had saved 0 for all four forces, so nothing was felt by hand; now REAL is set when the button opens and stays when it closes. The wheel turns at about 311 degrees a second when it has to catch up. The USB connection sometimes drops (error 1167).

### Modes
`modes.py` `MODES`: CHILL, STANDARD, HURRY, MAD MAX, ULTIMATE. The button shows three. STANDARD is not used by the button (and crashes in scenarios b2 and b3; that is old and harmless). With a passenger, `ride(patience)` picks: 55 or more MAD MAX with +19 km/h, 30 or more HURRY with +10, below that CHILL.

---

## 5. What was measured (numbers to trust)

| What | Value |
|---|---|
| Brake | about 20 m/s2 per full pedal, at most 15.5 |
| Gas | about 5.7 m/s2 at full pedal |
| Model used in all simulations | `5.7*gas - min(15.5, 20*brake)`, minus 0.25 rolling |
| Reversing | Stop, all pedals up, press the **brake** again: it drives backwards. The gas then brakes, and is ignored until let go and pressed again |
| Speed bumps | damage from 45 km/h |
| Police | fines only inside their own boxes |
| Full stop for a marker | 0.15 km/h or less |
| Keys | Q and E blinkers, V "exit and accept next", F6 quick save, F7 quick load |
| Walls | up to about 10,000 circles within 170 m, under 10 ms |

Cars differ and are read live by `vehicle.py`:

| Car | Wheelbase | Rear axle behind centre | Tyre angle | Half length | Half width |
|---|---|---|---|---|---|
| Halcyon | 3.21 m | 1.57 | 35 deg | 2.56 | 1.11 |
| Parallax (the user's car at the last recording) | 2.94 | 1.39 | 38 | 2.42 | 1.04 |

---

## 6. How the user drives, and how ULTIMATE copies it

Two recordings were studied picture by picture. Full notes: appendices F and G.

**Turns**

| Turn | Speed | How |
|---|---|---|
| Tight (radius under 7 m) | 12 to 17 km/h | one hard straight brake, 30 to 40 m before from 85 km/h; steering starts about 9.5 m before the corner; nearly full lock; short taps of gas |
| Medium (10 to 20 m) | 35 to 60, usually 48 | steering starts about 23 m before; gas from a quarter to two thirds of the turn |
| Wide (over 20 m) | 52 to 81, usually 60 | small steering, gas even earlier |

One brake, wheel in once, wheel out once. No coasting, no handbrake, no swinging wide first.

In the program: `driver.py` `GRIP = ((4.5, 3.4), (7, 4.8), (10, 7.5), (14, 9.5), (20, 10), (60, 10))` (radius, m/s2), used when `brain.bold`. On the user's 23 clean turns: user 201 s, program 179 s, in simulation and without traffic. **`brain.reach = 0.8` (cutting inwards) is the first suspect for the real hits in bends** (section 2).

**Getting around cars** (`style.py`): a corridor, not a lane; 0.8 to 1.0 m room planned; move once, about 25 m before; pedals on or off; wait 4 to 5 m behind a stopped car when every way is shut; never stop in front of an oncoming car; pass behind a car that pulls out late.

**The latest round on `style.py`** and why it is as it is:
- A subagent's version was safer but nearly stopped at some junctions. Each rule was then switched off in turn on the bad clips.
- Removed: "do not change side again for 0.8 s" (locked it into bad choices), and "a car driving across is gone again later" in `_spots`.
- Kept, but narrowed: the cost of 14 for ending in front of an oncoming car counts only when what blocks us is standing or head-on (`parked`). Without it, it crashes head-on in rule test 5; with it for all cars, it hesitates.
- Added: `_watch()` and `ran()`: a crossing car that brakes may stop in our way.
- Result: 83 % of the user's distance on the first drive and 87 % on the second. Own-fault hits 4 and 2. The former worst one, at 126 km/h, is gone.

---

## 7. Parking

The game's exact rule, from the machine code (`parking.py` `correct()`):
- The marker box is 6.05 m along and 2.54 m across. Its long axis is the marker's yaw + 90 degrees.
- The game puts that same box on the car's centre, turned by the car's angle, takes the upright rectangle around it, shrinks it to 0.75, and wants **at least 85 % of it inside the marker box**, at 0.15 km/h or less.
- Each alone: about 1.44 m lengthwise, 0.60 m sideways, 14 degrees. Backwards is as good as forwards. The real size of the car does not matter.
- "Incorrect parking" shows when the car stands touching the box without fulfilling this; checked every 3 s.
- Live state: marker + 0x250 is the collider; collider + 0x520 warning timer, + 0x528 accepted (these two meanings were never watched during a real parking).

`Park` plans legs, drives them, checks itself and corrects. In simulation: 34 of 39 (Halcyon) and 34 of 39 (Parallax) accepted, no contacts (since 22 December with the reversing strength measured in the real drives: 11 m/s2 per full brake pedal, the gas brakes with 14); between two parked cars about 25 s, 27 cm off centre, 5 degrees. Steering gain 0.7: with 1.2 it sawed from lock to lock. Kerbs may be missing from the wall data.

**Stopping (22 December).** `Pedals`: with target 0 it brakes until the car really stands, also downhill. When a place cannot be reached from where the car stands and the GPS leads round the block, it drives round to it again, up to 3 times, then keeps trying from where it is. A drop-off does not end the listed ride: `fares.over` is true and `fares.leg` is None until the summary is closed.

---

## 8. Fares, patience and the next ride

Patience (from the game's tables): 20 km/h or more over the limit costs 15 or 10 points, red light 9 or 6, a knock 7 or 5, a crash 14 or 10, hitting a person 100, under 25 km/h for too long 1 to 2 per 10 s. Blinkers, crossings and forbidden overtaking are switched off in the table. That is why the program goes at most 19 km/h over.

**Next ride:** after a drop-off the game shows a summary and pauses. V is "exit and accept next" and takes the **nearest** ride. The user agreed to V being pressed after each drop-off while self-driving is on. `NextRide` presses it once per summary, 2.5 s after the screen is seen, only when the game is in front, the car stands, no ride is under way (`fares.over` or none listed) and the car is not low. Never Escape. If nothing happens within 4 s it says so.

`Rides.offers()` can list all rides and rank them by pay per km. Choosing one on the map needs the mouse and is not built.

**Low** (`fares.needs()`): fuel or battery under 20 %, or any part under 30 %. Then it takes no new ride and says "Tow to the garage (Tab menu)".

---

## 9. Mistakes made and what fixed them

| Problem | Cause | Fix |
|---|---|---|
| Program froze with the gas held | both ends of a pipe were sending | sender and reader threads, watchdog |
| A pedestrian was hit | people were invisible for up to 15 s | crowd levels are read twice a second |
| A ride ended after one failed wheel write | no tolerance | 1.5 s of tolerance, then a controlled stop |
| Braked far too hard | the brake is 2.5 times stronger than assumed | `foot()` |
| Swung from lock to lock | two planners fought | one planner per situation |
| "Blocked" with nothing there | bridges, ramps, tunnels, asphalt counted as walls | `scenery._clear_streets`, checked over all 57 saved levels |
| Ran into crossing cars at red lights | the Weaver ignored them | `guard()` and `_crossing()` |
| Backed away from cars in a queue | a standing car counted as a wall | reason "right behind it", timers `queued` and `behind` |
| 17 minutes of trying to move | the game did not let the car move, probably an open message | `frozen`: says so, tries every 6 s |
| Reversed the wrong way | gas does not work right after reversing | stop on the handbrake, pedals up first |
| Career went back to October | F7 (quick load) was pressed by accident | never press F7; backups of the saves were made |
| Parking sawed at the wheel | steering gain too high | `GAIN = 0.7`, waits for the wheel |

**Lessons**
- Simulated cars and walls are too kind. Every real crash should become a test case.
- Compare against the version before on the same clips; a safer rule often brings hesitation back.
- Do not test two changes at once. Switching rules off one by one found the cause in minutes.
- Phantom obstacles and real ones look the same in the logs until `hits.jsonl` is checked.

---

## 10. The test programs

`python tests/run_all.py` runs everything below in parallel and prints one line each. Known failures are marked as such.

| Test | What it covers |
|---|---|
| `sim_traffic.py` | 47 traffic scenarios for one mode. w1 to w7 people, x1 to x5 crossing cars, o1 to o7 oncoming, q1 to q6 queues |
| `rules_test.py` | 7 small scenarios for getting round cars |
| `replay_style.py` | the user's own passes: 80 on the first drive, 53 on the second. Recorded cars do not react to us, so some hits are not avoidable (windows 77 to 79 are where the user crashed) |
| `test_fares.py`, `test_rides.py`, `test_parking.py` | fares, the V key, parking |
| `live.py --test`, `world.py --test` | lights and stopping rules |
| `sim_solo.py`, `sim_ultimate.py`, `sim_maneuver.py`, `test_citymap.py` | driving alone, the old planner, ways out, the map |
| `tests/test_walls.py`, `tests/test_cars.py`, `tests/test_stops.py` | the real crashes and missed stops of 22 December |
| `tests/whole/whole_cars.py`, `whole_stops.py` | the complete program among cars, in jams (own clock: stub every new thread of `Autopilot` there) and at stops on a slope |
| `tests/whole/*.py` | the complete `autopilot.py` with a fake game and wheel: `whole_ult2` (traffic), `whole_queue`, `whole_jam2` (pole, bins, wrong, works), `whole_dock` (stops), `whole_bayr` (parking bay), `whole_next` (V), `whole_street` (bump, police, turn). Arguments: code folder, own output folder, then case and mode |
| `tools/turncmp.py` | the user's 23 clean turns against the program |

`whole_bay.py` alone reports "no way out" when leaving: its fake helper never finds one. Use `whole_bayr.py`.

---

## 11. Recording the user's driving

1. Move `my_driving.jsonl` and the folder `video` aside, or they are mixed or overwritten.
2. Start `powershell -File record_video.ps1` (about 4 pictures a second into `video`, only while the game is in front) and `python watch_me.py` (one beep: recording; two beeps: finished; ends 12 s after leaving the game). **The user wants the beep.**
3. Then `python passes.py FILE` and `python turns.py FILE`.

While self-driving, the program writes its own drive log, so for rides driven by the program only the pictures need starting.

Recordings kept: `rec_style.jsonl` (first study, 267 s, picture time = 11:23:30.60 + t), `rec_turns.jsonl` (turns, 443 s, 13:02:33.98 + t), both in the main folder because the tests read them. Others and all pictures are in `recordings/`.

---

## 12. Logs and how to read them

- `drives/drive-MMDD-HHMMSS.csv`: the time in the name is when the drive **ended**. Columns: time x y yaw speed target off wheel_wanted wheel tyre gas brake why light light_m limit mode lane. About 20 rows a second; speeds in m/s. The newest 30 are kept.
- `hits.jsonl`: t (Unix time), what, part, mesh, hit (x, y), car (x, y, yaw), kmh, mode, why, nearest_known.
- `fare_events.jsonl`: every change of the fare; the third value of `key` is the patience.
- `drive_now.csv`: the drive that is running now, written about once a second. If the program was killed, the next start of a drive moves it to `drives/`.
- `fare_events.jsonl` also has `laws`: the last laws broken according to the game's own list (ride, free driving). Check it against the first real patience drops: it was found in the machine code only.
- `overlay.log`, `overlay.err`: output of the button; start anew with each start.
- `python tools/q2.py drives/FILE.csv` prints a summary with jolts; `tools/ep.py` lists every time it was blocked.

---

## 13. What was changed outside this folder, and how to remove it

- **Game folder**, `TaxiLife\Binaries\Win64\ue4ss\Mods\`: an early try with a mod left the folder `Autopilot` and the line `Autopilot : 1` in `mods.txt`. It is **not used** and not active, because the mod loader is off. To remove: delete the folder `Mods\Autopilot` and restore `mods.txt` from `mods.txt.before-autopilot`. `TaxiHorizon` and `THRecon` are the user's own: leave them.
- **Start menu:** the shortcut "Self Driving" was made by `add_to_start_menu.ps1`. It points to the **old** folder, which disappears with the old Claude session. Run the script once from this folder to point it here (ask the user first).
- **Wheel feel:** the four force settings in the running game are changed while driving and put back light. The normal values are 1, 1, 1, 1.
- **Copies of the save games** were put in `%LOCALAPPDATA%\TaxiHorizonTools\backups\`.
- Nothing starts by itself with Windows.

---

## 14. Files in this folder

**Driving:** `autopilot.py` main loop and button. `style.py` empty ULTIMATE. `modes.py` modes, pedals, overtaking. `driver.py` steering and bends. `live.py` lights, limits, cars. `world.py` nearby cars and people. `ultimate.py` lattice planner, now for small dodges. `unstick.py`, `maneuver.py` tight places and ways out. `parking.py`. `street.py` bumps, police, blinkers.

**Reading the game:** `finder.py`, `game.py`, `mission.py`, `lights.py`, `fares.py`, `rides.py`, `vehicle.py`, `scenery.py` (walls), `citymap.py` (all lanes), `scout.py` (helper process), `blackbox.py`.

**Wheel:** `wheel.py`, `steering.py`. `wheel_test.py` is outdated.

**Data, needed at run time:** `citymap.json`, `lanes.json`, `lane_spots.bin`, `scenery_*.json`. They can be built again, but that needs the game and some driving.

**Not used any more:** `shortcut.py`, `scenery_walls.json` (only a fallback), files with `before` in their name.

**Other:** `farm.py` and `farm.html`: a small page that showed Claude's subagents as people in a taxi depot. The user did not like it.

**Folders:** `drives` logs; `tests`; `tools` small analysis scripts (many have fixed paths and were written for one use) and `tools/reverse_engineering`; `recordings`; `old_versions` (`before_passing` is the version before the last round, `before_turns` the one before the turns).

---

## 15. Not known, not built

- **Automatic garage: not built.** The user wanted a tow and repair (about $50) when the car is low. Appendix C has the memory side. The menu actions cannot be called from outside; the player's key presses are needed. Plan: record the user doing one tow and one repair, then press the same keys. Ask before spending in-game money.
- Whether the last version parks well in the real game, and whether V works there.
- Which ride pays best is estimated, not exact.
- Kerbs and speed cameras are not in the map.

---

# Appendix A: Wheel forces and the car

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## Wheel stiffness after hand-over, and the current car

Game v1.18.30464. All reads only. "RVA" = offset from the exe's module base (`Finder.base`).
Disassembly was done with Windows' dbgeng on the exe's .text bytes, names from the game's symbols
(helper: scratchpad `dasm.py`). "Proven" = read in the code or live memory. "Inferred" = my conclusion.

### 1. Why the wheel is stiff

#### Addresses
`settings = [[base+0x5FC0E78]+0x228]` (UCarpoolUserSettings, same as `game.settings`)

| offset | field | live value |
|---|---|---|
| +0x230 | ForceFeedbackDamper | 1.0 |
| +0x234 | ForceFeedbackSpring | 1.0 |
| +0x238 | ForceFeedbackConstant | 1.0 |
| +0x23C | ForceFeedbackSineWave | 1.0 |

`wheel_feel.json` is not present, so the last restore completed.

#### When the floats are read (proven)
`UForceFeedbackEffectManager::TickComponent` (RVA 0x1ABB440) -> `ApplySteeringWheelForceFeedback`
(0x1A7C200) -> Constant (0x1A7BC90), Damper (0x1A7BF30), Spring (0x1A7C8E0). Every tick. Each is the only
caller of the next. It needs `FSteeringWheelDevice::IsSteeringWheelActive` and manager+0xB0
(bSteeringWheelEffectsEnabled). `AInputDevicesManager` was not disassembled; the manager's
`OnInputDeviceChanged` calls `DisableForceFeedback`.

- The setting is the effect's **gain** (param +0x24, put with `IForceFeedbackEffect` in SetParameters, 0xD6BD20).
  So the floats scale the force linearly, live.
- |value| <= 1e-8: `RemoveForceFeedback` -> the effect is only **stopped**, not unloaded (0xD6A2B0).
- Back above 0: `AddForce` updates the same object and calls Start if it is not running (0xD7A270 damper,
  0xD7A840 spring). **One effect per type: nothing stacks**, and no old strength survives.

#### What sets the strength (proven)
kmh = |velocity| in km/h.

Damper:
- engine running (engine+0x240 == 2), tyres not slipping: coefficient = `1 - 0.99*min(kmh/10, 1)`,
  max force 1. So **100% with the car stopped**, 1% from 10 km/h up.
- engine off: coefficient 1 at any speed.
- tyre slip over 0.2 (wheel +0x3F0 * +0x3FC): coefficient goes to -1 (loose, not heavy).

Spring:
- f = min(kmh/50, 1); coefficient = `1 + 99*f`, max force = `0.01 + 0.99*f`. Almost nothing stopped,
  very strong from 50 km/h.
- engine off: coefficient 1, max 0.01 (nothing).

Handbrake, pedal/input lock bytes (inp+0xF8..) and steering angle do not enter the damper or spring
strength (the steering *sign* matters only while the front tyres slip).

#### Live proof
WRT device object = `[base+0x5D6FBD8]` (the branch used: bUseCustomSetup `[base+0x5D6FBA9]` = 0).
Spring state at +0x10, damper at +0x50 (byte loaded, +8 params: dir[3], posCoef, negCoef, maxPos,
maxNeg, deadzone, bias, gain; +0x30 from the state start = active).

With the car stopped, engine running:
- damper: coef 1, 1, max 1, 1, gain 1.0, active -> **full damper right now**
- spring: coef 1, 1, max 0.01, 0.01, gain 1.0, active -> negligible

#### Our side
- `wheel.force(0)` sends a zero constant force with a 150 ms expiry (wheel.py). Proven from our code: it
  cannot add resistance. We send no damper or spring over HID++. The slot is kept but holds zero.
- wheel_feel/quiet leaves nothing behind: values are back at 1,1,1,1.

#### Likeliest cause
**Inferred, on the proven facts above:** nothing is stuck or doubled. While self-driving, damper and
spring are stopped, so the wheel is free. At hand-over `restore()` writes 1.0 in one step and the game
restarts the effects on its next tick: at a stop (autopilot parks) the damper is at 100% at once; at speed
the spring is at up to 100%. That is the game's own force when stopped, felt as a sudden jump.
Not tested: the user's hands on the wheel before and after. If it feels stiff even when rolling at
15+ km/h and slowly, this explanation is wrong for the damper (spring would still apply).

#### Recommended fix
Let U = saved (d, s, c, w), here (1,1,1,1). A = settings+0x230. Write floats with `put`.

1. `car.release(park)` and `wheel.force(0)` as now.
2. At once: `put(A, "4f", 0.25*d, 0.0, c, w)`. **Light damper = 0.25** (a judgement, not measured;
   try 0.15 to 0.35).
3. Spring: ramp A+4 from 0 to s, linear over 3 s, about 20 writes a second.
4. Damper: keep A at 0.25*d while kmh < 10. Once kmh >= 10 write d (the damper coefficient is 0.01 there,
   so the change cannot be felt), then delete wheel_feel.json.
5. If it is still too heavy at later stops, keep A at 0.25*d for as long as the app runs and write d only
   on exit. (Vanilla puts d back to work at every stop.)

Implementation points:
- Do not block `session()`: run the fade from the `Autopilot.run` loop or a thread with its own `Game`
  handle (`session()` closes its handle).
- A new `quiet()` during a fade must cancel it and keep U. It must not read the half-faded floats as the
  user's values (wheel_feel.json would be overwritten with them).
- Keep wheel_feel.json until the full values are back, so `recover()` still works. On quit, write U.
- If the user opens the game's settings during a fade, the reduced value could be saved (inferred).

### 2. The car

`car = game.addr[0]` (BP_Car_03_FGear_C). `vd = [car+0x658]` (DA_Car_03_Data, UPlayerVehicleData).

#### Name
| what | path | type | live |
|---|---|---|---|
| name | vd+0xB0 | FString (ptr, int num, int cap; UTF-16) | "Halcyon" |
| brand | vd+0xC0 | FString | "Halcyon" |
| class | vd+0x158 | ECarClass byte | 2 |
| stats | vd+0x80 | 5 int32: MaxSpeed, Accel, Brakes, Maneuver, Traction (menu ratings) | 6,6,4,4,5 |
| description | vd+0x160 | FText | not decoded (not needed for the name) |

No FText is needed. The game's names are its own; the data does not say which real car it copies.

All loaded data assets (brand / name): Car_01 Aphelion, Car_02 Rhea, Car_03 Halcyon, Car_04 Parallax,
Car_05 SMC, Car_06 SEDNA, Car_07 Starline Prestige / "Car07", Car_08 Victoris / "Car08",
Car_09 Sizarian / "Car09", Car_10 LEVC TX / "Car10". Use the brand (vd+0xC0).

#### Geometry (car-local, metres; x forward, origin = actor/root)
`axles = [car+0x390]` (TArray data; count car+0x398 = 2). `axle = [axles+8*i]`;
`wheel = [axle+0x210]` left, `[axle+0x218]` right.

| what | path | Halcyon | driver.py |
|---|---|---|---|
| hub position (car-local, cm) | wheel+0x360, 3 floats | front x +164.1, rear x -157.2, y +-89.2 | |
| wheelbase | difference of hub x | **3.21** | 2.95 |
| rear axle behind origin | -rear hub x | **1.57** (front 1.64 ahead) | 1.39 |
| track | difference of hub y | 1.79 | |
| wheel radius / width | wheel+0x27C / +0x280 (m) | 0.35 / 0.25 | |
| max tyre angle | [axle0+0x228] (deg); rear 0 | **35** | 38 |
| Ackermann coeff | axle+0x22C | 1.0 | |

Hub positions were cross-checked against the wheels' ground-contact points (wheel+0x2C8+0x0C, world).

Size: `mesh = [car+0x300]` (= root) -> `sk = [mesh+0x480]` -> `pa = [sk+0x168]` (PA_Car_03);
body setups TArray at pa+0x40; AggGeom at setup+0x48 (BoxElems +0x10, stride 0x58: centre +0x30, size +0x48;
ConvexElems +0x30, stride 0xB0: FBox +0x50).

| | collision | driver.py |
|---|---|---|
| length (convex x -254.4..253.4 cm) | 5.08 -> **half 2.55** | half 2.35 |
| width (convex y -102.9..103.9) | 2.07 -> **half 1.04** | half 0.95 |

Visual bounds with mirrors etc.: sk+0x88 FBoxSphereBounds (origin, extent): extent 2.56 x 1.18 x 0.88.

#### Steering
- [car+0x7C8] SteeringRatio = 12.0 (float). Used in `APlayerVehicle::RotateSteeringWheel` to turn the
  cabin's wheel model when not driving with a real wheel. It does not set the tyre angle.
- Real wheel: half rotation `[settings+0x288]` = 450.0 (user setting, all cars). axis = inp+0x110
  (bUsesSteeringWheel inp+0x10F = 1). Tyre target = MaxSteer * input (`AFGearVehicle::setSteering`).
- So **450 deg of wheel = 35 deg of tyre** (12.9:1), not 38. Inferred that the wheel input passes without a
  curve; `last_drive.csv` (49 samples over 30 deg) fits 450 deg = 33.5 deg, which includes lag.
- Live tyre angles: axle+0x26C / +0x270.

#### Mass, power, speed
| what | path | Halcyon |
|---|---|---|
| mass | car+0x310 (float, kg) | 2300 |
| centre of mass offset | car+0x320 (3f) | (0, 0, -0.125) |
| torque curve | `eng=[car+0x298]`, `[eng+0x200]`+0xA0 TArray of FRichCurveKey (stride 28, time +4, value +8) | flat 425 Nm from 427 to 7481 rpm |
| torque scale / efficiency | eng+0x210 / +0x230 | 1.0 / 0.458 (how efficiency applies was not checked) |
| rpm limit / idle | eng+0x224 / +0x21C | 5390 / 1000 |
| power | 425 Nm at 5390 rpm, before efficiency | about 240 kW (computed) |
| gear ratios / final | `tr=[car+0x2A0]`, +0x270 TArray<float> / +0x2A0 | [1.55, 5.5] / 3.385, max gear 1 (5.5 = reverse, inferred) |
| top speed | tr+0x2D0 TArray<float> mMaxSpeeds | [123.2, -34.7]; km/h (inferred, matches the ratios) |

It looks electric (one forward gear, flat torque, 3 ElectricCarModeRanges at car+0x8A0): inferred.

#### Same for all cars?
The paths are the same (class layout). The 450 deg half rotation is a user setting, so it is shared.
Geometry, tyre angle, mass, engine and speed are per car data: only Car_03 was spawned, so only its values
are known. Read them at run time when the car changes instead of using constants.


# Appendix B: Taxi fares

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## Taxi fare flow (v1.18): static analysis of exe + PDB. Nothing was run in the game.

"PROVEN" = layouts, names, or direct calls seen in the machine code. Call scanning does not show
branch conditions or order, so anything about *when* something happens is INFERRED.
UFn = has an exec* twin (callable from UE4SS Lua).

### Classes and fields (PROVEN)
- ABasePlayerState: CurrentActivity 0x708 (EActivityType FreeRide0 Uber1 Delivery2 Tourist3),
  CurrentlyOverlappedInteractiveObjects TArray 0x728. UFn AcceptTask(FGuid Id)->bool, RunTaskComplete.
- UTaskManager: AvailableTasksPool TArray<UTask*> 0xC8, ActiveTasksPool 0xD8, CurrentActiveTask FGuid 0x190.
- UTask: Id 0x48, DestinationTriggerId 0x58, Nodes TArray<FTransform> 0x78.
- UUberTask: ClientParameters 0x9C. UActiveTask: StartPosition 0x28, Task 0x38, Progress 0x40.
- ADestinationMarker (AActor): Cargo 0x230, Mesh(UParkingCollider*) 0x250, TaskId 0x270,
  MarkerType 0x298 (EPathEnd Undefined0 Start1 InProgress2 End3).
  UFn OnNodeParkingPositionReach, HandleStartMarker, HandleEndMarker, AcceptDestination.
- ATakeTaskTrigger : ADestinationMarker (street hail): bBeenNotified 0x2F0, bEnableInteractivity 0x300.
  IInteractive::OnInteractedWith UFn. TakeTask is NOT a UFn.
- UParkingCollider: MeshOrientedBox 0x5E0, MeshBox 0x61C, BoundingBoxScaling 0x530.
  UFn GetOverlappingVehicle, GetPlayerVehicleBox.

### Flow
1. Offer: tasks in AvailableTasksPool. UI: UMapPanelWidget:HandleClaimTask(Id) UFn,
   UInteractivePanel:OnClaimTask UFn (likely an event handler, not a trigger),
   UNearestUberTaskWidget:AcceptTaskAndClose() UFn, or ABasePlayerState:AcceptTask(Id) UFn.
   AcceptTask calls UUISubsystem::CreateTargetMarker (PROVEN). UUberTask::ClaimTask not a UFn.
   Street hail: park at ATakeTaskTrigger, press Interact -> UVehicleInputComponent::InteractPressed
   -> UInteractorComponent::Interact / OnInteractedWith -> TakeTask (PROVEN chain);
   TakeTask -> SpawnTrigger, BindCargoToDestination, HandleStartMarker.
2. GPS: UUberTask::HandleReachStartNode calls UNavigationSubsystem::SetTarget (PROVEN);
   the route to pickup is set when the marker is created (INFERRED). No call needed.
3. Pickup stop: ADestinationMarker::OnNodeParkingPositionReach checks radial menu, calls
   UParkingCollider::CheckSpeedRequirements, then HandleStartMarker / HandleEndMarker (PROVEN calls).
   CheckSpeedRequirements returns |speed km/h| <= 0.15 (PROVEN from bytes): a full stop.
   Position: car box inside marker box (IsBoxInParking, constant 0.5; exact fraction unknown).
   No engine/handbrake/door/key check seen in these calls (virtual call +0x638 unidentified).
4. Boarding: HandleStartMarker -> AHuman::RunPickupSequence: level sequence, fade, and disables
   engine start, handbrake, brake, throttle, blinkers, camera etc. via APlayerVehicle::Set*FunctionalityEnabled.
   Wait for it to end (ULevelSequenceSubsystem.LevelSequencePlayer 0x60).
5. Dialogue: UDialogueWidget: TimeToAnswer 0x3F8, NumOfOptions TOptional<int> 0x404.
   UFn OnDialogueOptionSelect(InIndex), HandleDefaultOption, HandleSkipNode, Close.
6. Drop-off: same stop rule. HandleEndMarker -> AcceptDestination -> (PROVEN);
   UUberTask::HandleReachEndNode -> ABasePlayerState::HandleCompleteTask (PROVEN).
7. Summary: UUberSummaryScreenPanel (: UBaseSummaryScreenPanel). UFn OnBack, Close (on base).
   Close calls AddMoney (PROVEN). OnFadeInScreenEnded can call RemoveTask, GetNearestTask,
   AcceptTask (the "exit and accept next" option, condition is INFERRED).

### Lua (UNTESTED; run on game thread)
```lua
local function live(cls)
  local out={} for _,o in ipairs(FindAllOf(cls) or {}) do
    if o:IsValid() and not o:GetFullName():find("Default__") then out[#out+1]=o end end
  return out
end
-- accept (guid = {A=,B=,C=,D=} int32s read from UTask+0x48)
local function accept(guid) return live("BasePlayerState")[1]:AcceptTask(guid) end
-- street hail, only when parked and stopped on the trigger (parameter list unverified)
local function hail(trigger) trigger:OnInteractedWith() end
-- dialogue
local function answer(i) local d=live("DialogueWidget")[1]; if d then d:OnDialogueOptionSelect(i or 0, false) end end
-- dismiss summary
local function close_summary() local s=live("UberSummaryScreenPanel")[1]; if s then s:OnBack() end end
-- detect markers
local function markers() for _,m in ipairs(live("DestinationMarker")) do
  local p=m:K2_GetActorLocation(); print(m:GetAddress(), m:GetFullName(), p.X, p.Y) end end
```
Read TaskId/MarkerType externally (address + 0x270 / 0x298); they may not be reflected properties.

### Read-only live checks first
1. Read CurrentActiveTask, AvailableTasksPool (Id, Nodes), PlayerState.CurrentActivity.
2. With a ride active: list DestinationMarker instances, read TaskId, MarkerType, position, class name;
   compare position with Nodes[0]/Nodes[-1].
3. Watch those during one manual fare to learn the stage transitions and what widgets appear.

### Unknown
Exact parking overlap fraction and box size; whether phone-accepted pickups need Interact (INFERRED no);
Interact key binding; FGuid marshalling and UFunction signatures in UE4SS; whether dialogue appears on
normal fares and times out by itself; how new offers are generated/expire; stage semantics of FProgressTracker.


# Appendix C: Garage, fuel, repairs

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## Garage / fuel / maintenance / cleanliness (v1.18, from debug symbols + one live read)

Nothing below that "calls" something has been run. Only memory reads were done.

### Values (offsets from APlayerVehicle = game.addr[0])
| Value | Path | Live |
|---|---|---|
| Fuel type | car+0x620 (UFuelComponent) +0xE0, byte: 0 Petrol, 1 Diesel, 2 Electricity (order inferred from declaration) | 2 = electric |
| Energy | fuel+0xE4 current, +0x104 capacity (float) | 412.9 / 450 (92%) |
| Maintenance | car+0x618 (UVehicleEnduranceComponent) +0x1C0 TArray<FCarPart>, stride 20: current, max, durability | 9 parts, 83-98 / 100 |
| Parts order | CarBody, Engine, Breaks, Gears, Steering, Wheel FL, FR, BL, BR | |
| Cleanliness | car+0x628 (UCleanlinessComponent) max in/out +0xC0/+0xC4, value in/out +0xDC/+0xE0 | max 0/100, value 0/79.5 (only outside seems used) |

No "low" threshold was found for the dashboard bars. Suggested own limits: energy < 20%, any part < 30, outside cleanliness < 30.

### Costs: UGameFailedData (endurance component +0x410), live
RefuelCost(+0x34)=16000, TowToGasStationCost(+0x40)=5000, QuickFixCost(+0x50)=30000,
TowToGarageOnEndEnduranceCost(+0x60)=5000, RestoreToRoadCost(+0x70)=2500, RefuelAmount(+0x80)=25, QuickFixRepairEnduranceAmount(+0x84)=40.
Money looks like cents (5000 = the user's "50"): inference.
Tow cost is multiplied by UCarpoolSettings.TowEconomyPerkModifier (+0xD28) when GTowMaintenancePerk is reached.

### Emergency radial menu: UEmergencyRadialSubmenuWidget
- TowToGarage() -> fade -> OnTowToGarage(): closest garage (UGaragesPositionsAsset::GetClosestGarageTransform), moves car, handbrake on, skips time, takes money, disables the overlapping trigger. Checks IsAnyTaskActive and first-task tutorial, so it is refused during a fare/task (inferred from the early-out).
- TowToGasStation(): same, with UFuelComponent::GetFuelType and UGasDispenserPositionsAsset::GetClosestTriggerTransform, so it picks a charger for an electric car (inferred).
- FixCar() / FixCarOnFadeInEnd(): quick fix on the spot. Has exec thunks (UFunction). Calls ToggleRadialMenu. No IsAnyTaskActive call.
- Refuel(): emergency refuel. No exec thunk.
- TowToGarage, TowToGasStation, OnTowTo*, Refuel are NOT UFunctions: Lua cannot call them. The player (or menu input) must pick them.

### Garage
- AGaragePOI: OpenGarage, CloseGarage, ExitGarage (UFunctions). UGarageTrigger: OverlappingParkingCollider, OnFadeInScreenEnded (UFunctions). UUISubsystem SetGarageUI.
- Repair inside: UGarageBottomBar::OnRepair, URepairPanelWidget::PerformMaxAction / PerformOnceAction / UpdateAllButtons (UFunctions). Which one fixes everything, and costs, not traced.
- UGarageMainPanelWidget::ExitGaragePanel.

### Stations and wash
- AGasStationPOI, ACarWashPOI, AStationTriggerBase (Cost float/int at +0x298, OwningStation +0x290), ACarWashTrigger.
- UPetrolStationInfoWidget::RefuelUp, FillProgressButtonClicked; UCarWashInfoWidget::FillProgressButtonClicked, TeleportPlayerCarToCarWash. None have exec thunks: they need player input (hold button).

### GPS destination
- UNavigationSubsystem: CurrentTarget TOptional<FVector> +0x104 (flag +0x114), CustomPath +0xD0. SetTarget / SetCustomPath / AddCustomPath are not UFunctions. UFunctions: ClearCustomPath, ResetNavigation, UpdateNavigationPath, UpdateGpsNavigation, UpdatePathProgress.
- SetTarget calls UpdatePathProgress and broadcasts OnTargetChanged.
- Untested idea (writes memory): set +0x104 and +0x114, then call UpdateNavigationPath.

### Untested Lua (UE4SS)
```lua
-- positions (read only)
for _,cls in ipairs({"GaragePOI","GasStationPOI","CarWashPOI"}) do
  for _,a in ipairs(FindAllOf(cls) or {}) do
    local p=a:K2_GetActorLocation(); print(cls, p.X, p.Y, p.Z)
  end
end
-- values (read only)
local car = FindFirstOf("PlayerVehicle")  -- may match a garage display car; prefer the controller's pawn
print(car.FuelComponent:GetFuelLevelPercent(), car.EnduranceComponent:GetCarEndurancePercent())
-- ACTION, spends money: quick fix
local w = FindFirstOf("EmergencyRadialSubmenuWidget"); if w and w:IsValid() then w:FixCar() end
```

### Safe checks first
1. Read the values again with game.py and compare with the dashboard bars.
2. List positions with the read-only Lua.
3. With the user's OK and no fare, have them use radial menu > Tow to garage once; watch money (-50) and where the car lands, and whether the garage menu opens by itself.


# Appendix D: Scenery: walls and roads

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## Scenery and roads (Taxi Life, v1.18.30464), read-only

### Memory offsets used by scenery.py
- UWorld: PersistentLevel 0x30, Levels 0x138. ULevel: Actors 0x98, visible = byte 0x1F4 bit 5.
- UObject: name 0x18, outer 0x20. AActor: hidden = 0x58 bit 5, collision on = 0x5C bit 3, OwnedComponents 0x1A0.
- Component: visible 0x14C bit 5, hidden in game 0x14D bit 2, Mobility 0x14F (2 = movable),
  ComponentToWorld 0x1C0 (quat, pos, scale at +0x20).
- BodyInstance at component 0x2C8: simulate physics +0x10 bit 0, ObjectType 0x2E6, CollisionEnabled 0x2E8,
  responses 0x340. The player car is channel 15.
- StaticMesh 0x488 (skeletal 0x480); instances 0x4E0 (FMatrix); spline mesh BodySetup 0x560.
- UStaticMesh: BodySetup 0xA8, ExtendedBounds 0x110. UBodySetup: trace flag 0x31, TriMeshes 0x38, AggGeom 0x48
  (spheres +0, boxes +0x10, capsules +0x20, convex +0x30).
- PhysX triangle mesh: nVerts 0x20, nTris 0x24, verts 0x28, indices 0x30 (16-bit when nVerts <= 65535).
- Latest collision, car+0x528 (FHitCollisionCache): time 0x08, actor 0x18, component 0x20, point 0x2C (cm).
  Component to readable name: its StaticMesh (0x488) or SkeletalMesh (0x480), then the object's name.

### Roads
- The graph is TaxiLife/Content/TrafficAIData/Barcelona.json in pakchunk0 (pak v11, zlib, not encrypted).
  World = (x, -y, z). Lane `offsets` apply as (x - uy*o, y + ux*o). Lane curves already run in driving direction.

### Walls
- A thing is its solid collision shapes; with none (bushes, parasols, sunbeds, boxes, collision off) its
  simple shapes, else its triangle outline, else its box. Looks-only building pieces are not guessed.
- In: 0.12 m to 1.8 m above the ground (nearest road height; lower ground beside the road counts).
- Out by name: ground, kerbs ("crubs"), road, wires, grass and ground-cover plants, litter, horizon, people.
  Careful with substrings: "hair_" once removed every "chair_".
- One scenery_w_<level>.json per level. The persistent level is read again by every process.
  Movable things are found again by every process and read live. scenery_walls.json (first version) is only a
  fallback for processes that never call build(), where there is no new file.

### Use (scout.py)
    scenery.build(x, y, game=game, budget=0.3)          # every pass
    walls = scenery.props_near(x, y, 170, z, game=game) + scenery.walls_near(x, y, 170, z)

### Measured (21 Dec, player driving)
- New levels: seen with their nearest circle 175 to 915 m from the car, ready 0 to 0.9 s later.
- First build in a process 3 to 9 s without a budget. Later calls 5 ms median, 316 ms max with budget=0.3.
- props_near 3 to 8 ms. walls_near 170 m up to 9 ms, about 10,000 circles.
- Sanity: GPS route 0 %. lanes.json 0.58 % with parked cars, 0.41 % without (play-area restriction blocks are
  most of the rest).

### 22 Dec: things that were hit but not known (scenery.py, finder.py, scout.py)
- Hidden actors and invisible meshes that collide are walls: building_outline__* (invisible shells round the
  buildings), *Restrictions levels (play-area colliders), collider cubes. Hidden is not the same as not solid.
- A stored scenery_w file can be half read (things that registered late were never saved). It is now used at
  once and the level is read again by every process, nearest first.
- The persistent level and *Restrictions levels are watched: pooled actors that are unhidden, moved or removed
  are read again within about 2 s; their things are live, not fixed in the grid.
- People standing at accidents (skeletal meshes in BP_Accident_*) are walls.
- finder.around looks at 17 more levels each call, so new cars or people in a quiet level show up within 1 s
  (at once in the persistent level and in levels where people already walk).
- Kerbs and speed bumps stay out on purpose (the car drives over them).


# Appendix E: The city map

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## citymap: the whole city, ahead of time (21 Dec, built and checked offline)

`citymap.py` + `citymap.json` (5.8 MB). `python citymap.py build` remakes the cache (about 10 s, reads the
game's files only; needs rebuilding after a game update). `python test_citymap.py` checks it.

### Calls (`m = citymap.load()`)
- `m.lane_at(x, y, yaw)`: None if no lane within 8 m, else id, kind (lane/connector), type, on_lane,
  oncoming (we face against it), offset (car from lane centre, right +), width, heading, limit, name,
  junction, roundabout, to_end, to_junction, left/right ("same", "oncoming", "parking", "bike",
  "nondriving", "pavement"), lanes_left/right (lanes our way), offsets_left/right, edge_left/right (metres to
  the kerb or gap), beside[offset, oncoming, type, width]. Neighbour offsets are from our lane's centre.
- `m.lanes_beside(line, near, ahead=120)`: [offset from the line (right +), direction same/oncoming, type,
  metres it lasts, whole, width]. Includes the lane the line is on (offset about 0).
- `m.ahead(line, near, reach=250)`: sorted by dist: junction (turn, angle, length, roads, light), bend
  (radius, angle, side), roundabout, light, crossing (signals), yield, speed_bump, limit (kmh), narrowing.
- `m.flow(x, y, heading)`: 1, -1, 0 as in `Lanes.flow` (only driving lanes the point is inside; in a
  junction any connector our way counts as 1).
- `m.limit(x, y, yaw)`; `m.places(kind, near=None, most=None)`: gas 12, charging 8, car_wash 7, garage 11,
  station 2 (map markers), speed_bump 254.

### Sources
- TrafficAIData/Barcelona.json (pak): lanes, connectors, road category -> limit (properties.speed_limits
  [120, 90, 70, 50, 50, 30]), MaxSpeed and Yield signs, vehicle signals, crossings, roundabout flag.
- IoStore (.utoc/.ucas, zlib): GaragesPositionsAsset_Barcelona, GasDispenserLocationBarcelona (with fuel
  type), level files for BP_SpeedBump / S_Traffic_Speedbump, BP_CarWashTrigger, BP_GasStationPOI.

### Measured
- Load 0.2 s. Median / 99 % ms: lane_at 0.05 / 0.17, flow 0.01 / 0.03, lanes_beside 0.24 / 0.50,
  ahead 0.16 / 0.62. All maxima under 2 ms except one 6.6 ms `flow` call.
- lanes.json, 34,029 cells: same way 99.2 %, oncoming 0.5 %, no road 0.3 % (99.5 % agreement where there is
  road). Traffic from lane centre: median 0.23 m, 90 % 0.54 m, 99 % 1.07 m.
- Speed limits: 98.5 % of 1,889 learned spots (187 had no lane to compare); road category alone 97.7 %.
  Drive logs: 98.4 % of 1,243 samples.
- Drive logs: on a lane 99.1 %, none against it; offset median 0.20 m, 90 % 0.90 m.
  route.json: 100 % on a lane, median 0.00 m.
- Junction turns on 593 made routes: all found; named as the game names them: left 89 %, right 94 %,
  straight 94 % (shallow forks are the difference; use `angle`).
- Against learned lanes 3.3 m beside route.json: where traffic had shown "our way" the map agrees in 264 of
  281 points, and it knows 253 more.

### Not there
- No bus-lane type (NonDriving is all there is). No pavement shapes: "pavement" means no lane there.
- No limit on junction connectors or category 6 roads (None).
- `light` is the signal post, median 17 m before the lane's end: not a stop line. Colour and timing only live.
- Car washes are the trigger positions; speed cameras not extracted; parked cars are not in any of this.
- Height is ignored: where a tunnel or bridge crosses, heading decides.

### Proposed use (not applied)
live.Senses
- `self.city = citymap.load()` in `__init__` (before driving starts).
- Limit: `self.limit or self.city.limit(x, y, yaw) or 30`.
- Every 0.25 s: `self.coming = self.city.ahead(base or path, near)`; between calls subtract the metres driven.
- For each item, a speed that brakes in time: `sqrt(v*v + 2*brake*dist)` with v = the item's own speed:
  limit: kmh (replaces `lanes.limit_speed`); bend: `sqrt(side*radius)`; speed_bump: about 25 km/h;
  junction with turn: about 20-25 km/h. One smooth curve from far away, not a late stab. Whether limits and
  bumps count when there is no passenger is the caller's rule.

modes.LaneKeeper
- Smallest change: a `Lanes` subclass whose `flow` returns `city.flow` (keep watch / limits). `Lanes.open`
  then works unchanged.
- Better: in `decide`, replace the fixed -3.0..3.6 list with
  `[q for q in city.lanes_beside(base, near, need) if q["type"] == "Driving" and 2.2 < abs(q["offset"]) < 5
  and q["whole"]]`, using q["offset"] as w. direction "same" -> allowed; "oncoming" -> only ULTIMATE and
  only if `empty()`. gap_ok and safe() stay: the map says nothing about traffic.
- Decide early from `ahead`: no new overtake if a junction with a turn or a narrowing is within `need+60`;
  from 150 m before a right (left) turn move to the rightmost (leftmost) "same" lane and stay there.
- Replace `straight()` with the dist of the first bend or turning junction.


# Appendix F: Driving playbook, first recording

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## Driving playbook (Taxi Life, one recorded run of 267 s)

t = seconds since the first row of rec_style.jsonl. Picture local time = 11:23:30.60 + t (within about 0.1-0.2 s; speedometer matched at t 13, 19.6, 88, 105, 202, 250).
"Clearance" = metres between bodies (centre distance minus about 2.1 m). The camera is a chase view, so it does not show where his eyes are. "Looks ahead" below is inferred from when he moves.

### Rules, most important first

1. **Pick a corridor, not a lane.** When traffic is ahead, choose the straight line that stays open past the next 2 or more cars and hold it, even straddling a lane line. At 80+ km/h: 45 % of the time near a lane centre, 29 % between, 25 % on a line. Sure: high. (E1, E5, E6, E12)
2. **Clearance.** Plan for 0.8-1.0 m per side (median 0.8 at 80-120, 0.9 at 120-200). Accept 0.3-0.5 m if the corridor is straight and the car is going your way. He goes below 0.3 m rarely, and the one negative value was a touch (t 179). Oncoming cars: median 1.5 m, smallest 0.6 m. Sure: high.
3. **Move early, gently, once.** When the car to be passed is about 25 m ahead (quartiles 11-32 m; 1.3 s before level, quartiles 1.1-1.6 s), shift sideways. At 80+ km/h one steering pulse is 0.25-0.5 s long with a peak of 0.04-0.08 (90 % are under 0.12, median length 0.37 s). Finish before drawing level, then drive straight. Sure: high for the numbers, medium as intent.
4. **Set up the next pass before finishing this one.** If one side clears both of the next two cars, take that side in a single move (t 181.1: cars at 27 and 37 m, one move left of nothing but right of both, both cleared). If two cars need different sides, cross over right after the first, when the second is still 17 m or more away (t 171.3-171.7). Sure: medium-high. (E7, E6, E1)
5. **Pedals are on or off.** While moving: full gas 49 %, braking 38 %, coasting 1 %. Never lift to coast. Use gas until braking is needed, then brake (median press 0.8 s, quartiles 0.4-1.4 s), then full gas at once, also while still alongside a car. Acceleration is about 5.5 m/s2 up to 160 km/h; braking 11-16 m/s2. Sure: high.
6. **Brake when the corridor closes.** With a car in the line and time to contact under about 1 s (median 0.7 s, quartiles 0.3-1.3; gap median 17 m), brake hard while steering to the gap. Nearly half of brake presses had no car in line: they are for junctions, turns, traffic further on, and holding speed. Sure: medium.
7. **Speed.** Open road: full gas to 170-187 km/h. Cars spread out, gaps straight: 110-150. Threading a queue or a junction: 30-90. The speed limit is ignored. Sure: high.
8. **Boxed in (car ahead, oncoming stream, parked cars): wait in line, then go.** Brake to the speed of the car ahead (133 to 44 km/h), sit about 10-12 m behind for about 1 s. Go back to gas when the last blocking oncoming car is still about 12 m ahead, so speed is rising as it passes, then swing out behind it. The next oncoming car was 33 m away when he crossed the line; he passed the car ahead at 0.3 m and was back by t 205.7. Sure: medium (one clear case, t 200-206). (E9)
9. **Use the oncoming side as a normal lane** when it gives the longer corridor, including its far edge (t 94-96, bridge, oncoming cars 4-7 m to his right) and the centre double line. Be laterally clear of an oncoming car (2.1 m or more centre to centre) by the time it is about 40 m away (t 244.2); closing speeds are 150-220 km/h. Sure: medium-high that he does it; medium for the 40 m. (E2, E3, E12)
10. **Markings and special lanes are free road:** parking bays when empty, green/blue line lanes, bike lanes, hatched areas, double lines, junction interiors. He does not drive on the pavement (the only off-road moment was the crash at t 249.5). Sure: high.
11. **Junctions are extra width.** With a queue at a junction, brake to 30, use the open area to angle past, full gas from the moment the line is chosen (30 to 100 km/h in 3.5 s, t 106.9-110.5), with steering up to 0.3. Sure: medium. (E4)
12. **Sharp turn.** Brake hard from 135 km/h starting about 2.5 s (roughly 60 m) before the corner, keep braking as steering builds, full lock at 25-30 km/h, full gas as soon as the wheel unwinds (t 152.5-156.5). No handbrake (used only once, at the very start while standing). Sure: high. (E8)
13. **After a light touch,** do not stop: keep the line, full gas as soon as the nose is past (t 179.2-180). Sure: medium.

### Episodes

| # | t (s) | What he does | Data and picture |
|---|---|---|---|
| E1 | 62-73 | Fast threading on a two-way-row street | 126 to 160 km/h on gas. Brake 64.0-64.4 with a car 6 m ahead-right (3.0 m aside). Passes on both sides at 0.7-1.1 m. Brake 66.0-66.8 (139 to 104) before a slower car and a queue. Holds about 2.8 m centre distance left of three cars 67.6-70.0 without moving. Runs red at 70.5 at 106 after a full brake from 131, then gas. Steering never above 0.07. |
| E2 | 92-101 | Bridge in the oncoming side, then back | 57 to 146 on continuous full gas. Rides the far left edge by the railing; oncoming cars in the lanes to his right. Crosses back at 97. Passes two same-way cars at 1.6 and 0.7 m (brake 99.1-99.5, 153 to 122). Runs red at 101.3 at 152. |
| E3 | 80-84, 92-93 | Overtaking in the oncoming lane beside a pavement | 97 to 141. At 81 pedestrians are about 1 m from the car side at 111-119 (picture: a man right beside the rear). Passes cars on his right at 1.7 and 0.8 m. At 92.3 goes between an oncoming van and a taxi at 72, gas on. |
| E4 | 105-113 | Queue at a junction with truck, taxi, two cars | Brake 105-106.5 (76 to 30), queue car 9 m ahead 2 m right. Gas at 106.9 with steer 0.18-0.27, angles past on the junction area (0.9 m), then between grey car and taxi. At 111.5 full brake 110 to 88 for stopped cars at 17 m, then gas past them; 0.28-0.48 m beside a yellow barrier and tables, at 85-95. Runs red at 112.9 at 103. No contact seen. |
| E5 | 114-117, 141-144 | Narrow fast gaps | 138 km/h, car 2.5 m right at 11 m, brake 115.4-116 with cars both sides (picture 115.9: both very close). 141-144: passes alternate sides at 0.65-1.2 m, 117-136, dabs of brake. At 143.3 sparks under the car at a crest beside a centre divider; cause unclear (bottoming or scraping). |
| E6 | 168-177 | Long high-speed thread | Brake 168.8-169.8 (114 to 86): three cars ahead. At 170.2 moves right of a car only 9 m ahead, into the edge by bike racks, gas. At 171.7 crosses back with next car at 17 m. Then holds one line 2.3-3.2 m right of four cars, 122 to 171, full gas, steering under 0.03. Clearance down to 0.28 m at 148. |
| E7 | 177-183 | Too fast into a narrowing: touch | 173 to 62: brake only from 177.8 with cars at 10 m (left) and 36 m. Passes between a car and parked scooters; side contact about 179.0 (clearance -0.24). Gas at 179.2, clears. At 181.1 one move to the right side of two cars (27, 37 m), passed at 3.0 m and 0.9 m at 105-115. |
| E8 | 152-157 | Turn at a junction | Brake 152.5-154.9 (139 to 30), steering -0.13 at 153.3 to -1.0 at 155.3, throttle 0.6 there, full gas 156.5. Wide arc using the whole junction. |
| E9 | 200-206 | No gap, then out through oncoming | Full brake 201.1-202.5 (119 to 51), follows red car 11 m ahead at 46. Gas 202.9, out 204.6 (73 to 102), passes between red car and oncoming traffic, 0.1-0.3 m, back to own side 205.7. |
| E10 | 208-218 | Nearly head-on | 147, brake to 95 behind two cars, goes to the centre line at 210 with an oncoming car 44 m away. Brake 210.7-211.7 (101 to 53) as it closes to 12 m, swerves back (steer -0.19) at 212.1. Passes the next three oncoming at gas; 214-217 follows a car, then round it at 216.9 (0.6 m). "Speeding ticket" banners appear. |
| E11 | 224-229 | Turn-around and restart | From 77 km/h, hard brake and turn (about 160 degrees), rolls to a stop near cafe tables. Full gas at 226.7, out on the oncoming side around parked cars, 39 km/h after 2 s. |
| E12 | 238-246 | Fastest overtakes | 172 on the centre double line, passes at 0.3 m (brake dabs 240.1-240.8 to 149). Out again at 243 past two cars at 160 (0.6, 0.96 m). Back right by 245 with oncoming at 24 m already 2.1 m aside; full brake 244.6-245.0 (149 to 108). |
| E13 | 247-253 | Crash at a junction | See below. Recovery: full lock, then full gas 251.7, 13 to 81 km/h in 3.5 s past a van at about 0.3-0.5 m. |
| E14 | 256-263 | Red light queue, filter past | Brake 257.5-260 behind three cars (98 to 52), at 260.4 full brake, then full right lock at 16 km/h around a teal car (very close; contact unclear in the picture), gas, away at 29 by 261.7. |

### Do NOT copy

- **Crash, t 249-250.** Entered a junction at about 100 and braked late (brake from 247.8, steering only from 248.9 to full lock), with a turning taxi crossing. The picture at 250.4 shows contact with it, 12 km/h, warning lamps lit. Cause: too fast to turn, and crossing traffic not allowed for.
- **Touch, t 179.** Braked at 170 only about 1 s before the narrowing.
- **Near head-on, t 210-212.** Moved to the centre to overtake with oncoming at about 44 m (closing about 35 m/s, so just over 1 s).
- **Pedestrians, t 81.** About 1 m from people at 110-120 km/h. Keep 2 m or slow to under 30.
- **Red lights** at 14.9, 58, 70.5, 73.6, 101.3, 112.9 at 49-152 km/h. Nothing in the pictures shows that he checked cross traffic; treat it as luck.
- **0.1-0.3 m clearances** beside barriers, tables and moving cars (t 112, 172-175, 205, 240, 245): there is no margin for a car that moves.
- Damage gauges are full at t 104 and visibly lower by t 177, lower again after t 250.

### Limits

One run by one player. Sheets sample every 0.3-1 s, so very short events may be missed. Contacts are judged from pictures plus centre distances, not from a collision signal. Numbers for passes come from passes.json (80 passes).


# Appendix G: Turns and getting round cars, second recording

*Original note, as written at the time. Where it disagrees with sections 1 to 15, the sections are newer.*

## Turns and getting round cars (rec_turns.jsonl, car Parallax: wheelbase 2.94 m, 4.84 x 2.08 m)

t = seconds from the first row. Picture local time = 13:02:33.98 + t, checked against the speedometer at t 55-59, 290-294 and 406-410 (within 0.2 s).
One run, one player. "Turn-in" = where the steering starts. "#n" = n-th entry of good_turns.json.

### 1. By radius (the rules)

| | Tight, r under 7 m (90-115 deg) | Medium, r 10-20 m | Wide, r over 20 m |
|---|---|---|---|
| Turns | #1 9 10 11 12 13 14 | #2 6 8 15 17 18 20 23 | #3 5 7 16 19 21 22 |
| Speed at middle of turn | 12-17 km/h (#1, r 6.9: 24) | 35-60, typical 48 | 52-81, typical 60 |
| Speed formula v = sqrt(a_lat * r) | a_lat 3 m/s2 | a_lat 10 m/s2 | a_lat 9-10 (one case 20, #19: do not rely on it) |
| Slowest point | before the middle (0-40 % of heading change) | before the middle, 10-60 % | before the middle, unless a hazard follows |
| Braking decel | 7-9 m/s2 (10 from 85+ km/h) | 8-11 m/s2 (up to 15 from 150) | 7-12 m/s2 (15 once, #21) |
| Brake start before turn-in | d = (v0^2 - v1^2) / (2 a). Seen: 30-40 m from 85 km/h, 10-17 m from 45-65 | 30 m from 100 km/h; 10 m from 60 | 15-30 m from 75-90; 50 m from 120; 120 m from 160 |
| Brake ends | at the start of heading change, up to 15 % (#11: 35 %) | by 0-25 % of heading | by 0-25 % |
| Turn-in point, metres before the corner (where entry and exit lines cross) | 7-13, typical 9.5 | 18-29, typical 23 (90 deg) | 19-28 |
| Peak tyre angle | 25-29 deg (full axis 1.0) | 9-13 | 5-8 |
| Travel while steering builds to 90 % | 4-13 m, typical 9 | 8-22 m, typical 18 | 4-26 m |
| Travel held above 70 % | 5-8 m | 11-22 m | 14-28 m (42 on #21) |
| Unwind (70 % to zero) | 2-4 m | 4-12 m | 3-12 m |
| Gas back on | 0.1-0.4 s after slowest point, often still at full lock (middle of turn) | 0-0.4 s after slowest; 25-70 % of heading | 0-0.4 s after slowest; 10-55 % |
| Exit speed (end of turn) | 22-33, then full gas | 65-103 on a clear road | 68-91 on a clear road |
| How sure | high (7 turns, all consistent) | medium-high | medium (mixed with traffic) |

Peak tyre angle fits atan(2.94 / r) within a few degrees (r 4.5: 33 computed, 29 = maximum seen; r 17: 10; r 29: 6). Sure: high. Another car needs its own wheelbase and lock in this formula.

### 2. Technique, all turns

1. **One brake, in a straight line, released as the wheel goes in.** Brake hard and late, keep a little brake for the first 0.2-0.7 s of steering (speed still falling), release by a quarter of the heading change. #9 10 12 13 17 19. Sure: high.
2. **Then gas, not coasting.** As soon as speed is low enough, gas, in short taps at full lock in tight turns (on 20-50 % of the time), continuous in medium and wide (40-90 %). Sure: high.
3. **Wheel goes in once and comes out once.** Smooth ramp over 1.2-2.3 s, one hold, quick unwind (0.2-0.8 s), finished 0-0.3 s before the car is straight (up to 1.3 s on #1 4 19). No sawing. No handbrake in any clean turn. Sure: high.
4. **No swing-out before a turn.** 20 m before he is within 0.3 m of his lane centre in most turns. No outside-inside-outside on city corners. #1 9 10 12 13 14. Sure: high.
5. **Cuts inward a little, stays in lane.** Tight right turns: centre of car 0.1-1.1 m to the inside of the lane path at the middle, 0.2-0.8 m still inside at exit, back to centre within 20 m. The inside wheels pass close to the kerb corner; in pictures no kerb is mounted (t 110.5, 118.5, 210.1). Sure: high.
6. **Left turns and big bends** drift up to 1.5 m either way, over junction paint and empty lanes (#3 5 15 19). Medium.
7. **Exit lane:** the nearest lane in clear road; on multi-lane roads any free one, then straighten early (#7 ends 1.4 m left of centre and drifts back). Medium.
8. **Traffic in the turn:** he slows below the usual apex speed and lets a crossing car clear, then full gas behind it (#6: 14 km/h, two cars crossing at t 47.7-49, then 65). Low-medium (one case).
9. **Exit speed follows the next thing, not the turn:** if a queue or another turn follows he stays off the gas or keeps braking (#16 20 22 23). Sure: medium.

### 3. Special shapes

| Shape | What he does | Evidence | Sure |
|---|---|---|---|
| S-bend (second turn within 1.5 s) | Full gas out of the first, one crossover of the wheel; brake for the second only as its arc starts (89 to 59 inside the arc) | #4-5 (t 36-42), #17-18 (t 278-284) | medium |
| Roundabout, open | Enter at 80-90, brake to 58 in the first third, gas from 45 %, leave across the lanes at 100+; drive the straightest arc through empty lanes | #18 (t 280-285) | low-medium, one case |
| Roundabout, traffic after it | Brake lightly the whole way round, 75 to 45 | #16, #22 | low |
| Road blocked (barrier) | Three-point turn in the junction: nose right toward the block, stop, reverse about 19 m with about 12 deg of wheel (reached 37 km/h), stop, wheel 18 deg the other way, gas. About 5 s | t 385-393, pictures r388 | medium, one case |
| U-turn | No clean one in the run | - | - |

### 4. Getting round cars: new compared with ..\frames\playbook.md

1. **Stopped queue on one side, oncoming on the other:** slow to 20-30, sit close to the standing cars (bodies 0.1 m apart), and go to full gas when the oncoming car is still about 9 m ahead and will clearly clear you. t 379-382. Medium, one case. For the program use at least 0.3 m.
2. **Slow car in a one-lane street:** follow 6-7 m behind (bumper gap 1-2 m in the data; use 3 or more) at its speed; do not force it. Full gas just before the road widens at a junction mouth and pass in the extra width (26 to 63 km/h in 1.6 s). t 226-229. Clearance was only 0.2 m; require 0.4. Medium, one case.
3. **Car ahead slowing to turn:** pass on the side away from its turn, using the bike lane beside the bollards; brake to 30 while alongside (1 m), full gas once its tail is passed. t 363-366. Medium, one case.
4. **Queue at a red light with a free lane:** move to the free lane about 2 s before reaching the last car and keep speed (90). t 341-345. Medium (red light itself not to be copied).
5. **Oncoming car and a fixed obstacle in a narrow lane:** brake on your own side (100 to 45) until the oncoming car has passed, then take the space. t 266-271. Medium.
6. **Steering while passing is tiny and the brake comes first:** slow while still behind, then pass on the gas. All of the above. Medium-high.

### 5. Do not copy

##4 (t 33-36) starts by crossing the paved corner apron. Red lights, pedestrians and contacts are ignored here as asked.

### Sheets (in this folder)

Turns: t01, t04_05, t09, t10_11, t13, t17_18, t19, t06. Cars: p229, p240, p249, p269, p343, p364, p380, r388. Scripts: an.py (per-turn numbers), br.py (brake phases), g.py (geometry), sheet.ps1.
