# Self-driving for Taxi Life

Makes **Taxi Life: A City Driving Simulator** drive itself, turning your real **Logitech G920** wheel. No game mod and no AI while driving: just Python.

![Driving itself in traffic](docs/images/driving-itself.jpg)

| With a passenger | Past roadworks |
|---|---|
| ![](docs/images/traffic-with-passenger.jpg) | ![](docs/images/roadworks.jpg) |

## Watch it drive

Click a preview for the full video.

| City traffic at night | Ride with a drop-off | ULTIMATE, no passenger |
|---|---|---|
| [![City traffic at night](docs/videos/city-traffic.gif)](docs/videos/city-traffic.mp4) | [![Ride with a drop-off](docs/videos/ride-and-drop-off.gif)](docs/videos/ride-and-drop-off.mp4) | [![ULTIMATE, no passenger](docs/videos/ultimate.gif)](docs/videos/ultimate.mp4) |

Real drives, shown at double speed. They look a bit choppy because they are made from about 4 pictures a second, and there is no sound.

## What you need

| | |
|---|---|
| Windows PC | Windows 10 or 11 |
| Game | Taxi Life on **Epic Games** (version 1.18, build 30464) or **Steam**. Steam is new and not tested yet, see below |
| Wheel | Logitech G920, with Logitech G HUB |
| Python | 3.12 or newer from [python.org](https://www.python.org/downloads/). Tick **Add python.exe to PATH** |

## Set it up (once)

1. Press **Code** > **Download ZIP** on this page and unzip it.
2. Double-click **`1 - SETUP.bat`**. It says what is missing, and reads the city map out of your copy of the game.

## Drive

1. Start the game and get in the car, engine running, on a road.
2. Double-click **`2 - DRIVE.bat`**. A button appears at the top of the screen.

   ![The Self-Drive button with its three modes](docs/images/button.png)

3. Pick a mode, click the game, press **F8**.

| Mode | What it does |
|---|---|
| CHILL | Calm, obeys everything |
| MAD MAX | Quick, overtakes, behaves near police |
| ULTIMATE | No rules when empty, careful with a passenger |

**To stop: press the brake.** F8 or the button also work.

It gets better as it drives, because it remembers the streets it has seen.

## Start over

**`3 - START OVER.bat`** makes it forget everything it learned on this PC (kept in `backup/`, not deleted).

## Good to know

- It is not perfect. It still bumps into things sometimes. Keep your foot near the brake.
- After a game update it may stop working until the addresses in `finder.py` are updated.
- **Steam:** setup now finds the game in your Steam library. Driving on Steam has not been tested yet: the memory addresses in `finder.py` come from the Epic copy and may be different on Steam. Start the game, get in the car and run `python finder.py`: if it prints `player ...` with a car, it works. If not, please open an issue with what it printed. Also turn **Steam Input** off for Taxi Life (Steam > Taxi Life > Properties > Controller) so Steam does not take the wheel.
- Single player only. It reads the game's memory and presses Q, E and V.

Giving this to an AI assistant? Tell it: **"Read AGENTS.md and set this up."**

Details for changing the code: [SELF-DRIVING-T3-CODE.md](SELF-DRIVING-T3-CODE.md).