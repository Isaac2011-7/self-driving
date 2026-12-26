"""Opens the Self-Drive button. Started from the Start menu; does not need Claude."""
import ctypes
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HIDDEN = 0x08000000


def say(text):
    ctypes.windll.user32.MessageBoxW(None, text, "Self Driving", 0x40040)


def running():
    ask = ("@(Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and "
           "$_.CommandLine -like '*autopilot.py*' }).Count")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, text=True, creationflags=HIDDEN)
    return out.stdout.strip() not in ("", "0")


def main():
    if running():
        if "--check" not in sys.argv:
            say("Self Driving is already open.\n\nLook for the button at the top of the screen, click the game and press F8.")
        return 2
    if "--check" in sys.argv:
        return 0
    python = os.path.join(os.path.dirname(sys.executable), "python.exe")
    with open(os.path.join(HERE, "overlay.log"), "w") as out, open(os.path.join(HERE, "overlay.err"), "w") as err:
        p = subprocess.Popen([python, "-u", "autopilot.py"], cwd=HERE, stdout=out, stderr=err, creationflags=HIDDEN)
    try:
        p.wait(4)
    except subprocess.TimeoutExpired:
        return 0
    with open(os.path.join(HERE, "overlay.err")) as fh:
        say("Self Driving could not start.\n\n" + fh.read()[-600:])
    return 1


if __name__ == "__main__":
    sys.exit(main())