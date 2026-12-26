"""The taxi depot: watch the subagents work.  python farm.py  ->  http://localhost:8765

Only reads the logs the subagents write anyway; it sends them nothing. Works only while the page is open,
and closes by itself 20 minutes after the page was last seen."""
import json
import os
import re
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8765
LONG = "\\\\?\\" if os.name == "nt" else ""
SEEN = [time.time()]


def logs():
    """The log folder of this folder's newest session."""
    root = LONG + os.path.join(os.path.expanduser("~"), ".claude", "projects", re.sub(r"[^A-Za-z0-9]", "-", HERE))
    best = [(os.path.getmtime(p), p) for p in (os.path.join(root, n, "subagents") for n in os.listdir(root))
            if os.path.isdir(p)]
    return max(best)[1] if best else None


def when(text):
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def activity(tool, args):
    """(where it happens, what to say) for one tool call."""
    args = args if isinstance(args, dict) else {}
    cmd = str(args.get("command", ""))
    if tool in ("PowerShell", "Bash"):
        if "replay_style" in cmd and "python" in cmd:
            return "test", "Comparing with your recorded drives"
        if re.search(r"python[^\n]*sim_|sim\.ps1", cmd):
            return "test", "Running crash tests"
        if re.search(r"python[^\n]*(test|whole_|replay)", cmd):
            return "test", "Running tests"
        if re.search(r"\.write\(|WriteAllText|Set-Content|Out-File|Copy-Item", cmd):
            return "desk", "Changing the code"
        if re.search(r"Get-Content|Select-String|Get-ChildItem", cmd) and "python" not in cmd:
            return "library", "Looking through files"
        return "desk", "Working something out"
    if tool in ("Edit", "Write", "NotebookEdit"):
        return "desk", "Changing the code"
    if tool in ("Read", "Grep", "Glob"):
        picture = str(args.get("file_path", "")).lower().endswith((".jpg", ".png"))
        return "library", "Looking at pictures of your drive" if picture else "Reading"
    if tool in ("WebSearch", "WebFetch"):
        return "library", "Searching the web"
    if tool == "SubagentHandback":
        return "desk", "Handing in the report"
    if tool in ("SendMessage", "Agent"):
        return "desk", "Talking to a subagent"
    return "desk", "Working"


class Log:
    """One transcript, read only from where the last look ended."""

    def __init__(self, path, tail=None):
        self.path, self.pos = path, 0
        self.first = self.last = self.stop = None
        self.tools, self.open, self.recent = 0, {}, []
        if tail:
            self.pos = max(0, os.path.getsize(path) - tail)
            self.skip = self.pos > 0
        else:
            self.skip = False

    def update(self):
        size = os.path.getsize(self.path)
        if size <= self.pos:
            return
        with open(self.path, "rb") as fh:
            fh.seek(self.pos)
            data = fh.read(size - self.pos)
        end = data.rfind(b"\n") + 1                  # the last line may be half written
        self.pos += end
        lines = data[:end].split(b"\n")
        if self.skip:
            lines, self.skip = lines[1:], False
        for line in lines:
            if line.strip():
                try:
                    self.take(json.loads(line))
                except (ValueError, AttributeError):
                    continue

    def take(self, row):
        t = when(row.get("timestamp"))
        if t:
            self.first, self.last = self.first or t, t
        kind, msg = row.get("type"), row.get("message") or {}
        if kind not in ("assistant", "user"):
            return
        self.stop = msg.get("stop_reason") if kind == "assistant" else None
        parts = msg.get("content")
        for part in parts if isinstance(parts, list) else []:
            if part.get("type") == "tool_use":
                self.tools += 1
                name = part.get("name", "")
                if name.endswith(("update_plan", "mark_chapter", "ToolSearch")):
                    continue
                place, text = activity(name, part.get("input"))
                self.open[part.get("id")] = (place, text, t)
                if not self.recent or self.recent[-1][1] != text:
                    self.recent = (self.recent + [(t, text)])[-6:]
            elif part.get("type") == "tool_result":
                self.open.pop(part.get("tool_use_id"), None)

    def now(self):
        return list(self.open.values())[-1] if self.open else None


class Depot:
    def __init__(self):
        self.lock, self.folder, self.all, self.main = threading.Lock(), logs(), {}, None
        self.made, self.answer = 0.0, None

    def state(self):
        with self.lock:
            if time.time() - self.made > 1.0:
                self.answer, self.made = self.look(), time.time()
            return self.answer

    def look(self):
        now, out = time.time(), []
        for name in sorted(os.listdir(self.folder)) if self.folder else []:
            if not (name.startswith("agent-") and name.endswith(".jsonl")):
                continue
            key, path = name[6:-6], os.path.join(self.folder, name)
            try:
                log = self.all.setdefault(key, Log(path))
                log.update()
                with open(path[:-6] + ".meta.json", encoding="utf8") as fh:
                    meta = json.load(fh)
            except (OSError, ValueError):
                continue
            done, doing = bool(meta.get("finished")), log.now()
            quiet = not done and not doing and now - (log.last or now) > 600
            place, text, since = doing or ("desk", "Thinking", log.last)
            out.append(dict(id=key, job=meta.get("description") or "Helper", done=done, quiet=quiet,
                            place="lounge" if done or quiet else place,
                            text="Finished" if done else "No news for a while" if quiet else text,
                            since=since, first=log.first, last=log.last, tools=log.tools, recent=log.recent))
        out.sort(key=lambda q: (q["done"], -(q["last"] or 0)))
        return dict(now=now, agents=out, boss=self.boss())

    def boss(self):
        path = os.path.dirname(self.folder) + ".jsonl" if self.folder else ""
        try:
            self.main = self.main or Log(path, tail=600_000)
            self.main.update()
        except OSError:
            return dict(text="Away", busy=False)
        doing = self.main.now()
        if self.main.stop == "end_turn":
            return dict(text="Waiting for you", busy=False)
        return dict(text=doing[1] if doing else "Thinking", busy=True)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        host = self.headers.get("Host", "").split(":")[0]
        if host not in ("localhost", "127.0.0.1"):
            return self.send_error(403)
        SEEN[0] = time.time()
        if self.path == "/state":
            body, kind = json.dumps(DEPOT.state()).encode(), "application/json"
        elif self.path == "/":
            with open(os.path.join(HERE, "farm.html"), "rb") as fh:
                body, kind = fh.read(), "text/html; charset=utf-8"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *k):
        pass


if __name__ == "__main__":
    DEPOT = Depot()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)

    def leave():
        while time.time() - SEEN[0] < 1200:
            time.sleep(15)
        server.shutdown()
    threading.Thread(target=leave, daemon=True).start()
    print(f"http://localhost:{PORT}", flush=True)
    server.serve_forever()
