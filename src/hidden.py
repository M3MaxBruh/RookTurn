"""The app's side of agents that run without a window: starts their keepers, finds them again after a restart, and shows them.

keeper.py holds each agent's terminal. This module never forces a process to end, and ends only what terminals.py
recognises as this app's own.
"""
import json
import os
import secrets
import shlex
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import terminals

ROWS, COLS = 50, 160     # large enough for a whole question; a window onto it brings its own size
ANSWERS = 10             # seconds a keeper gets to answer
KEEPER = Path(__file__).resolve().parent / "keeper.py"
CARRY = ("HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "SSH_AUTH_SOCK", "ZDOTDIR", "LANG", "LC_ALL", "LC_CTYPE", "__CF_USER_TEXT_ENCODING")


class HiddenError(Exception):
    """Written for the owner."""


def environment():
    """What a new Terminal window would start with. Nothing the app itself was started with is passed on."""
    env = {k: os.environ[k] for k in CARRY if k in os.environ}
    env.setdefault("LANG", "en_US.UTF-8")
    if os.environ.get("BOARD_HOME"):      # a test never meets this person's own tools and settings
        env.update(HOME=os.environ["BOARD_HOME"], ZDOTDIR=os.environ["BOARD_HOME"])
    return dict(env, TERM="xterm-256color", PATH="/usr/bin:/bin:/usr/sbin:/sbin")


class Link:
    """The connection to one keeper."""
    def __init__(self, sock):
        self.sock, self.lines, self.screen, self.shown, self.child, self.over, self.expected = sock, sock.makefile("rb"), [], False, 0, False, False
        self.lock, self.answers, self.answered = threading.Lock(), {}, threading.Condition()

    def send(self, **what):
        try:
            with self.lock:
                self.sock.sendall(json.dumps(what).encode() + b"\n")
            return True
        except OSError:
            return False


class Hidden:
    """on_change(): something the page shows is different. on_screen(project, agent, lines). on_end(project, agent, exit code, expected)."""
    def __init__(self, data, port, open_script, on_change, on_screen, on_end):
        self.folder, self.scripts, self.port, self.open_script = Path(data) / "run", Path(data) / "launch", port, open_script
        self.on_change, self.on_screen, self.on_end = on_change, on_screen, on_end
        self.lock, self.links = threading.RLock(), {}

    def path(self, pid, agent, what="sock"):
        return self.folder / ("%d-%s.%s" % (pid, agent, what) if what == "sock" else "show-%d-%s.command" % (pid, agent))

    def link(self, pid, agent):
        with self.lock:
            k = self.links.get((pid, agent))
        return k if k and not k.over else None

    # ---------- starting and finding again ----------
    def start(self, pid, agent, script):
        """Run this script in a hidden terminal. Waits until its keeper answers."""
        if not self.finish(pid, agent):      # one that lost the board may still be running
            raise HiddenError("It could not start, because the one from before is still running and would not end.")
        path = str(self.path(pid, agent))
        if len(path.encode()) > 100:
            raise HiddenError("It could not start without a window: the path to the app's data folder is too long.")
        spec = {"script": str(script), "socket": path, "window": str(self.path(pid, agent, "show")), "port": self.port, "rows": ROWS, "cols": COLS, "env": environment()}
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            os.chmod(self.folder, 0o700)
            if os.path.exists(path):
                os.unlink(path)
            r = subprocess.run([sys.executable or "/usr/bin/python3", str(KEEPER), "keep"], input=json.dumps(spec), text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=ANSWERS)
            ok = not r.returncode and self.connect(pid, agent)
        except (OSError, subprocess.SubprocessError):
            ok = False
        if not ok:
            raise HiddenError("It could not start without a window: its hidden terminal did not open.")

    def connect(self, pid, agent, seconds=ANSWERS):
        """Reach a keeper that is running. False if there is none."""
        path, end = str(self.path(pid, agent)), time.time() + seconds
        while time.time() < end:
            s = socket.socket(socket.AF_UNIX)
            try:
                s.settimeout(ANSWERS)
                s.connect(path)
                k = Link(s)
                k.send(**{"as": "app"})
                first = k.lines.readline()
                if first:
                    d = json.loads(first)
                    k.child, k.shown = d["child"], d["shown"]
                    s.settimeout(None)
                    with self.lock:
                        self.links[(pid, agent)] = k
                    threading.Thread(target=self.follow, args=(pid, agent, k), daemon=True).start()
                    return True
            except (OSError, ValueError, KeyError):
                pass
            s.close()
            time.sleep(0.05)
        return False

    def follow(self, pid, agent, k):
        """Take in what a keeper says until it ends."""
        code = None
        try:
            for line in k.lines:
                d = json.loads(line)
                if "screen" in d:
                    k.screen = d["screen"]
                    self.on_screen(pid, agent, k.screen)
                elif "shown" in d:
                    k.shown = d["shown"]
                    self.on_change()
                elif "typed" in d:
                    with k.answered:
                        k.answers[d["typed"]] = d["ok"]
                        k.answered.notify_all()
                elif "ended" in d:
                    code = d["ended"]
        except (OSError, ValueError):
            pass
        k.over, k.shown = True, False
        try:
            self.path(pid, agent, "show").unlink()
        except OSError:
            pass
        k.sock.close()
        with k.answered:
            k.answered.notify_all()
        self.on_end(pid, agent, code, k.expected)

    def held(self, pid, agent, f):
        """Whether a program still has this socket: it takes connections, or the agent it belongs to still runs."""
        if not f.is_socket():
            return False
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            try:
                s.connect(str(f))
                return True
            except FileNotFoundError:
                return False
            except ConnectionRefusedError:      # nobody there, or a keeper with too many waiting
                pass
            except OSError:
                return True
        try:
            return any(s["hidden"] and s["agent"] == agent for s in terminals.find(self.scripts, pid))
        except (terminals.TerminalError, OSError, subprocess.SubprocessError):
            return True

    def find_again(self, wanted):
        """After the app opens: reach every keeper that is still running. wanted(project, agent): whether it still has a place on the board."""
        def one(f):
            pid, agent = f.stem.split("-", 1)
            while not self.connect(int(pid), agent, 3):
                if not self.held(int(pid), agent, f):
                    try:
                        f.unlink()      # only a leftover
                    except OSError:
                        pass
                    return
                time.sleep(2)      # its keeper is busy, and this socket is the only way to it
            if not wanted(int(pid), agent):
                for _ in range(5):      # nobody can see it any more, so nobody else would ask it again
                    if self.finish(int(pid), agent):
                        break
                    time.sleep(2)
            else:
                self.on_change()
        threads = [threading.Thread(target=one, args=(f,), daemon=True) for f in (self.folder.glob("*.sock") if self.folder.exists() else ()) if f.stem.split("-", 1)[0].isdigit() and "-" in f.stem]
        for t in threads:
            t.start()
        return threads

    # ---------- using one ----------
    def type(self, pid, agent, keys, while_shown, box=None):
        """Press keys, but only while all of these texts are still on its screen. True if they were pressed, None if nobody said so in time: they may have been.

        box: and only while Codex's place to type holds exactly this and nothing else. That has a word of its own, "write", because a
        terminal that is still running from before 0.6.0 cannot look there. It does not know the word and presses nothing.
        """
        k, mark = self.link(pid, agent), secrets.token_hex(8)
        if not k or not k.send(**{"do": "type" if box is None else "write", "id": mark, "keys": keys, "while": list(while_shown), "box": box}):
            return False
        with k.answered:
            k.answered.wait_for(lambda: mark in k.answers or k.over, ANSWERS)
            return k.answers.pop(mark, None)

    def show(self, pid, agent, title):
        """Open a Terminal window onto a running agent, or bring the open one forward."""
        k = self.link(pid, agent)
        if not k:
            raise HiddenError("It is not running.")
        script, ticket = self.path(pid, agent, "show"), secrets.token_hex(24)
        if k.shown and terminals.bring_forward(self.folder, pid, agent):
            return
        k.send(do="ticket", ticket=ticket)
        script.write_text("\n".join(["#!/bin/zsh -f", "printf '\\e]0;%%s\\a' %s" % shlex.quote(title), "clear",
                                     " ".join(shlex.quote(str(x)) for x in (sys.executable or "/usr/bin/python3", KEEPER, "show", self.path(pid, agent), ticket)), ""]), encoding="utf-8")
        script.chmod(0o700)
        self.open_script(script)

    def expect_all(self):
        """Every one of them is about to be ended on purpose."""
        with self.lock:
            for k in self.links.values():
                k.expected = True

    def expect(self, pid, agents):
        """These are about to be ended on purpose."""
        for a in agents:
            k = self.link(pid, a)
            if k:
                k.expected = True

    def finish(self, pid, agent):
        """End this agent, if it runs without a window. True once nothing of it is left."""
        k = self.link(pid, agent)
        if k:
            k.expected = True
        try:
            end = time.time() + 6
            while True:
                mine = [s for s in terminals.find(self.scripts, pid) if s["hidden"] and s["agent"] == agent]
                if mine:
                    break
                if not k or k.over or time.time() > end:      # while its keeper answers, one look that finds nothing proves nothing
                    return not k or k.over
                time.sleep(0.2)
            if not all(r["result"] in ("closed", "window_left") for r in terminals.close(self.scripts, pid, mine, self.folder)):
                return False
            end = time.time() + 6
            while k and not k.over and time.time() < end:      # its keeper has something left to say, and leaves
                time.sleep(0.05)
            return True
        except (terminals.TerminalError, OSError, subprocess.SubprocessError):
            return False
