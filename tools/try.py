#!/usr/bin/env python3
"""Opens the built app as a test copy, to look at and click through. Nothing in it is real.

    python3 tools/try.py              until you quit it
    python3 tools/try.py 3            for three minutes at most
    python3 tools/try.py --no-window  only the board, for a browser and for the tests

Its agents are stand-ins that wait and do nothing, so nothing you allow is ever run. It has its own home folder, data and
port, finds no accounts or local models of yours, and cannot open your Keychain. However it ends, it ends only what it
started and removes its folder.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ABOUT = json.loads((ROOT / "src/app.json").read_text(encoding="utf-8"))
APP = ROOT / "dist" / (ABOUT["name"] + ".app") / "Contents"
FAKE = ROOT / "tests/fake_terminal.py"
KEEP = ("USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "__CF_USER_TEXT_ENCODING", "XPC_FLAGS", "XPC_SERVICE_NAME")
sys.path.insert(0, str(ROOT / "src"))
import terminals  # noqa: E402


def spare_port():
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            if s.getsockname()[1] != ABOUT["port"]:
                return s.getsockname()[1]


def fill(folder):
    """Runs on its own with the copy's settings: a team at work and a pair in planning, before the app opens."""
    import server as S
    b = S.Board(S.DATA / "board.db")
    b.check_choice = lambda c: dict({"provider": None, "provider_type": None, "model": None, "effort": None, "label": None}, **c)
    S.launch = lambda *a: None      # they start later, from the app itself
    now = time.time()
    with b.cond:
        b.set_setting("setup_done", "1")
        team = S.start_project(b, str(Path(folder, "Harbor Notes")), "Make the notes work offline.", [{"kind": k} for k in ("claude", "codex", "gemini")], 0)["id"]
        S.start_project(b, str(Path(folder, "Field Guide")), "Write a short guide to the birds of the harbor.", [{"kind": k} for k in ("codex", "gemini")])
        for n, (owner, title, status, note) in enumerate((("codex", "List what needs a connection", "done", "Three places, all in sync.py."), ("claude", "Keep changes while offline", "doing", ""),
                                                          ("codex", "Test saving without a network", "open", ""), ("gemini", "Draw the offline badge", "open", "")), 1):
            b.run("INSERT INTO todos(project,num,owner,title,status,note,created_by,created,started,finished) VALUES(?,?,?,?,?,?,?,?,?,?)", team, n, owner, title, status, note, "claude", now - 900,
                  now - 600 if status != "open" else None, now - 300 if status == "done" else None)
        for who, to, text in (("claude", "codex", "Please list every place that needs a connection."), ("codex", "claude", "Done: three places, all in sync.py. Saving is the only one that loses work."),
                              ("owner", "claude", "Please keep it simple.")):
            b.say(team, who, text, to, "note" if who == "owner" else "work")
        b.run("INSERT INTO decisions(project,num,asker,question,context,options,created) VALUES(?,1,'claude',?,?,?,?)", team, "Should notes also sync over a phone's connection?", "It can cost the person money.",
              json.dumps(["Ask each time (recommended)", "Always", "Never"]), now - 200)
        b.run("UPDATE projects SET phase='working', turn='claude', since=? WHERE id=?", now - 600, team)
        b.run("UPDATE agents SET away=1")


def ask(env, path, body=None):
    head = {"X-Board": "1", "Content-Type": "application/json"}
    r = urllib.request.Request("http://127.0.0.1:%s%s" % (env["BOARD_PORT"], path), None if body is None else json.dumps(body).encode(), head)
    return json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=10).read())


def board(env):
    """The process that serves this copy, or None. The port was free, and the program has to be the one from this folder."""
    try:
        pid = ask(env, "/api/health")["pid"]
        return pid if str(ROOT) in terminals.processes([pid])[pid]["command"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def clear(folder, env, window):
    """End what this copy started, each by its own id, and remove its folder."""
    end([window] if window else [])
    end([pid for pid in [board(env)] if pid])
    subprocess.run([sys.executable, str(FAKE), "stop", str(folder / "term")])
    for i in range(60):      # shells still write to the folder as they close
        left = [int(w[0]) for w in (line.split(None, 1) for line in subprocess.run(["/bin/ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, errors="replace").stdout.splitlines())
                if len(w) == 2 and str(folder) in w[1] and int(w[0]) != os.getpid()]
        if not left:
            break
        if i == 40:
            for pid in left:
                kill(pid, signal.SIGKILL)
        time.sleep(0.1)
    shutil.rmtree(folder, ignore_errors=True)
    print("The test copy is closed and everything it made is gone." if not folder.exists() else "Something is left in %s." % folder, flush=True)


def kill(pid, sig):
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        pass


def end(pids):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            kill(pid, sig)
        for _ in range(30):
            pids = [p for p in pids if terminals.exists(p)]
            if not pids:
                return
            time.sleep(0.1)


def main(args):
    length = next((float(a) * 60 for a in args if a.replace(".", "", 1).isdigit()), None)
    seen = "--no-window" not in args
    if seen and not (APP / "MacOS" / ABOUT["name"]).exists():
        sys.exit("The app is not built yet. Run ./build.sh first.")
    folder = Path(tempfile.mkdtemp(prefix="rookturn-try-", dir="/tmp")).resolve()      # a short path: a private connection has a limit
    home = folder / "term/home"
    env = {k: os.environ[k] for k in KEEP if k in os.environ}
    env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", SHELL="/bin/zsh", TERM="xterm-256color", HOME=str(home), CFFIXED_USER_HOME=str(home), ZDOTDIR=str(home), TMPDIR=str(folder / "tmp") + "/", PYTHONDONTWRITEBYTECODE="1",
               BOARD_PORT=str(spare_port()), BOARD_DATA=str(folder / "data"), BOARD_HOME=str(home), BOARD_SETTLE="1", BOARD_OPEN=str(folder / "term/open"), BOARD_OSASCRIPT=str(folder / "term/osascript"))
    here, there = os.pipe()
    os.set_inheritable(there, False)
    guard = os.fork()
    if not guard:      # on its own, so it clears up even when this script is ended by force. The pipe closes when the script is gone
        os.setsid()
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        os.close(there)
        window = b"".join(iter(lambda: os.read(here, 64), b""))
        try:
            clear(folder, env, int(window or 0))
        finally:
            os._exit(0)
    os.close(here)

    def stop(*a):
        raise SystemExit
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        for name in ("tmp", "Harbor Notes", "Field Guide"):
            (folder / name).mkdir()
        subprocess.run([sys.executable, str(FAKE), "setup", str(folder / "term"), str(folder / "data")], check=True, env=dict(env, FAKE_HIDDEN="1"))
        c = folder / "data/config.json"
        c.write_text(json.dumps(dict(json.loads(c.read_text()), updates=False)))      # a test copy asks nobody on the internet
        subprocess.run([sys.executable, __file__, "--fill", str(folder)], check=True, env=env)
        res = APP / "Resources" if seen else ROOT / "src"
        app = subprocess.Popen([str(APP / "MacOS" / ABOUT["name"])] if seen else ["/bin/zsh", str(res / "start.sh")], env=env, cwd=str(folder), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if seen:
            os.write(there, str(app.pid).encode())
        until, limit = time.time() + 30, time.time() + length if length else None
        while not board(env):
            if time.time() > until or (seen and app.poll() is not None):
                sys.exit("The test copy did not start.")
            time.sleep(0.2)
        print("%s TEST is open%s. Its agents are stand-ins: nothing you allow is run, and Show opens no window.\nQuit it to end the test%s." % (
            ABOUT["name"], "" if seen else " at http://127.0.0.1:%s" % env["BOARD_PORT"], ", or wait: it ends by itself after %s" % ("%g minutes" % (length / 60) if length >= 120 else "%d seconds" % length) if limit else ""), flush=True)
        while True:      # the page offers the same once it has looked
            try:
                ask(env, "/api/restore-all", {})
                break
            except urllib.error.HTTPError:
                if time.time() > until:
                    raise
                time.sleep(0.3)
        todo = [("python3 -m unittest test_saving.py", "Run the tests for saving"), ("rm -rf build/cache", "Clear the old build before the next one")]      # what its Claude asks to do, one after the other
        sent = 0
        while (app.poll() is None if seen else board(env)) and not (limit and time.time() > limit):
            if sent < len(todo):
                p = next(p for p in ask(env, "/api/state")["projects"] if p["director"])
                if (p["agents"]["claude"]["state"] in ("listening", "working") or sent) and len(p["approvals"]) + len(p["settled"]) == sent:
                    f = folder / "term/part"
                    f.write_text(json.dumps({"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": dict(zip(("command", "description"), todo[sent]))}))
                    sent += 1
                    f.rename(folder / "term" / ("ask-claude-%d" % sent))
            time.sleep(0.3)
        if limit and time.time() > limit:
            print("The time is up.", flush=True)
    except (OSError, subprocess.SubprocessError) as e:
        print("The test copy stopped: %s" % e, flush=True)
    finally:
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        os.close(there)
        os.waitpid(guard, 0)


if __name__ == "__main__":
    fill(sys.argv[2]) if sys.argv[1:2] == ["--fill"] else print(__doc__) if {"-h", "--help"} & set(sys.argv) else main(sys.argv[1:])
