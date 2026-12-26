"""Natural steering test. Nothing moves until a button is clicked.

  python wheel_test.py          open the test window
  python wheel_test.py --sim    run every move on a simulated wheel
  python wheel_test.py --check  open the real wheel, read it, send no force
"""
import sys
import threading
import time

from steering import MAX_FORCE, MOVES, Run


def simulate(strokes, sign=1, friction=8.0, drag=0.05, start=0.0, hold_at=None):
    """hold_at: seconds after which a hand clamps the wheel."""
    pos, vel, t, dt, peak = start, 0.0, 0.0, 0.01, 0.0
    r = Run(t, pos, strokes)
    held_for = 0.0
    while r.result is None and t < 60:
        t += dt
        f = r.step(t, pos)
        peak = max(peak, abs(f))
        if hold_at is not None and t > hold_at:
            vel, held_for = 0.0, held_for + dt
            continue
        push = sign * f
        if abs(vel) < 0.5 and abs(push) <= friction:
            vel = 0.0
        else:
            vel += (push - friction * (1 if (vel or push) > 0 else -1) - drag * vel) * 25 * dt
        pos += vel * dt
    worst = max((abs(w - p) for _, w, p, _ in r.log), default=0)
    return r.result or (False, "never ended"), peak, worst, pos, held_for


def run_sim():
    good = True

    def report(ok, text):
        nonlocal good
        good &= ok
        print("PASS" if ok else "FAIL", text)
    for name, s in MOVES.items():
        for label, kw in (("normal", {}), ("reversed, stiff, off centre", dict(sign=-1, friction=14.0, start=60.0)),
                          ("loose", dict(friction=3.0, drag=0.02))):
            (ok, msg), peak, worst, end, _ = simulate(s, **kw)
            report(ok and peak <= MAX_FORCE and worst < 35 and abs(end) < 8,
                   f"{name}, {label}: {msg} worst lag {worst:.0f} deg, ends at {end:.0f}, peak {peak:.0f}%")
        hold = 13.5 if name == "City drive" else 2.0
        (ok, msg), peak, _, _, held = simulate(s, hold_at=hold)
        report(not ok and "took over" in msg and held < 2.5, f"{name}, grabbed: {msg} after {held:.1f}s")
    (ok, msg), *_ = simulate(MOVES["Lane change"], hold_at=0.0)
    report(not ok, f"no power: {msg}")
    return 0 if good else 1


def main():
    import csv
    import ctypes
    import tkinter as tk
    from ctypes import wintypes
    from wheel import Wheel

    root = tk.Tk()
    root.title("Wheel test")
    root.attributes("-topmost", True)
    root.geometry("460x400")
    root.update()
    u = ctypes.WinDLL("user32")
    u.GetAncestor.restype = wintypes.HWND
    u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    hwnd = u.GetAncestor(root.winfo_id(), 2)

    if "--check" in sys.argv:
        w = Wheel(hwnd)
        try:
            print("Opened:", w.name, f"angle {w.angle():.1f} deg. No force sent.")
        finally:
            w.close()
        return 0

    state = {"thread": None, "stop": False, "sign": 0, "text": None}
    msg = tk.StringVar(value="Keep hands, cables and sleeves clear of the wheel.\nCorners turn it more than half a turn, quickly.")
    tk.Label(root, textvariable=msg, font=("Segoe UI", 11), wraplength=430, height=3).pack(pady=(12, 4))

    def work(name):
        """Motor loop, kept off the window thread so it stays smooth."""
        wheel = run = None
        text = "Stopped."
        try:
            wheel = Wheel(hwnd)
            run = Run(time.perf_counter(), wheel.angle(), MOVES[name], state["sign"])
            due = time.perf_counter()
            while not state["stop"]:
                f = run.step(time.perf_counter(), wheel.angle())
                state["sign"] = run.servo.sign
                if run.result:
                    text = run.result[1]
                    break
                wheel.force(f)
                due = max(due + 0.01, time.perf_counter())
                time.sleep(max(0.0, due - time.perf_counter()))
        except Exception as e:
            text = f"Stopped: {e}"
        finally:
            if wheel:
                wheel.close()
        if run and run.log:
            with open("last_run.csv", "w", newline="") as fh:
                out = csv.writer(fh)
                out.writerow(("time", "wanted", "actual", "force"))
                out.writerows([f"{v:.3f}" for v in row] for row in run.log)
        state["text"] = f"{name}: {text}"

    def halt(_=None):
        state["stop"] = True
        return "break"

    def click(name):
        if state["thread"]:
            halt()
            return
        state.update(stop=False, text=None)
        msg.set(f"{name}...")
        for b in buttons:
            b.config(text="STOP")
        state["thread"] = threading.Thread(target=work, args=(name,), daemon=True)
        state["thread"].start()

    buttons = []
    for name in MOVES:
        b = tk.Button(root, text=name, font=("Segoe UI", 13, "bold"), width=24, takefocus=0,
                      command=lambda n=name: click(n))
        b.pack(pady=4)
        buttons.append(b)
    tk.Label(root, text="To stop: click any button, press Esc or Space, or hold the wheel.",
             font=("Segoe UI", 9)).pack(pady=8)

    def watch():
        if state["thread"] and not state["thread"].is_alive():
            state["thread"] = None
            msg.set(state["text"])
            print(state["text"], flush=True)
            for b, name in zip(buttons, MOVES):
                b.config(text=name)
        root.after(50, watch)

    def close():
        halt()
        if state["thread"]:
            state["thread"].join(1.0)
        root.destroy()

    root.bind("<Escape>", halt)
    root.bind("<space>", halt)
    root.protocol("WM_DELETE_WINDOW", close)
    watch()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(run_sim() if "--sim" in sys.argv else main())
