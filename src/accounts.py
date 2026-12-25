"""Whether Claude, Codex, Gemini and Grok are installed and signed in, and opening each one's own sign-in.

Every person signs in with the maker's own command. This module runs that command's status check and looks at
its exit code only. What it prints can hold an email address, so it is thrown away unread. No password, key or
account detail ever reaches this app.
"""
import os
import shlex
import sys
import threading
import time
from pathlib import Path

import shell

# kind: name, maker, install page, install command, setting that names the command, "am I signed in", "sign me in", usual name
MAKERS = {
    "claude": ("Claude", "Anthropic", "https://code.claude.com/docs/en/setup", "curl -fsSL https://claude.ai/install.sh | bash", "claude_command", ("auth", "status"), ("auth", "login"), "claude"),
    "codex": ("Codex", "OpenAI", "https://github.com/openai/codex", "curl -fsSL https://chatgpt.com/codex/install.sh | sh", "codex_command", ("login", "status"), ("login",), "codex"),
    "gemini": ("Gemini", "Google", "https://antigravity.google/docs/getting-started/?tab=cli", "curl -fsSL https://antigravity.google/cli/install.sh | bash", "gemini_command", ("login", "--status"), ("login",), "agy"),
    "grok": ("Grok", "SpaceXSI", "https://docs.grok.com/build/overview", "curl -fsSL https://x.ai/cli/unified/install.sh | bash", "grok_command", None, ("login",), "grok"),      # it has no status check
}
SAYS = {"checking": "Checking", "missing": "Not installed on this Mac", "signed_out": "Installed, not signed in", "signing_in": "Finish signing in in the Terminal window",
        "ready": "Signed in", "error": "It did not answer in time"}
GO_BETWEEN = str(Path(__file__).resolve().parent / "grok_agent.py")
ANSWER = 20              # seconds a status check may take
SIGN_IN = 600            # seconds a sign-in is watched
EVERY = {"ready": 1800, "signing_in": float(os.environ.get("BOARD_SIGN_IN_EVERY", "3"))}      # seconds between checks; 120 for the rest


class AccountError(Exception):
    """Written for the owner."""


def entry(kind, status):
    """What the page gets for one account."""
    name, maker, url, install = MAKERS[kind][:4]
    can = {"sign_in": status == "signed_out", "check": status not in ("checking", "signing_in")}
    why = {} if can["sign_in"] else {"sign_in": {"missing": "Install it first.", "ready": "It is already signed in.", "error": "Check again first.", "signing_in": "Its sign-in is already open in Terminal."}.get(status, "Wait for the check to finish.")}
    if not can["check"]:
        why["check"] = "It is being checked now."
    return {"id": kind, "name": name, "maker": maker, "status": status, "detail": SAYS[status], "install_url": url, "install_command": install, "can": can, "why": why}


class Accounts:
    def __init__(self, config, on_change=lambda: None, env=os.environ, open_script=None, folder=None):
        self.config, self.on_change, self.open_script, self.folder = config, on_change, open_script, folder      # config(): the app's settings, read when needed
        self.env = env
        self.lock, self.wake = threading.RLock(), threading.Event()
        self.status, self.due, self.until = {k: "checking" for k in MAKERS}, {k: 0.0 for k in MAKERS}, {}

    def command(self, kind):
        return self.config().get(MAKERS[kind][4]) or MAKERS[kind][7]

    def look(self, kind):
        """Ask the tool itself, in the shell that agents start in. Only the exit code is used; its output is never read."""
        ask = [self.command(kind), *MAKERS[kind][5]] if MAKERS[kind][5] else [sys.executable or "/usr/bin/python3", GO_BETWEEN, "signed-in", self.command(kind)]
        try:
            found, code, _ = shell.run(ask, ANSWER, env=self.env)
        except OSError:
            return "error"
        if not MAKERS[kind][5] and code in (2, 127):      # what grok_agent.py says beside yes and no
            found, code = code != 127, None
        return "missing" if found is False else "error" if code is None else "signed_out" if code else "ready"

    def check(self, kind):
        """Look again now and say so if it changed."""
        found = self.look(kind)
        with self.lock:
            if found == "signed_out" and time.time() < self.until.get(kind, 0):
                found = "signing_in"
            else:
                self.until.pop(kind, None)
            changed, self.status[kind] = self.status[kind] != found, found
            self.due[kind] = time.time() + EVERY.get(found, 120)
        if changed:
            self.on_change()
        return found

    def watch(self):
        while True:
            now = time.time()
            with self.lock:
                due = [k for k in MAKERS if self.due[k] <= now]
            looks = [threading.Thread(target=self.check, args=(k,), daemon=True) for k in due]      # side by side, so a slow one holds up no other
            for t in looks:
                t.start()
            for t in looks:
                t.join()
            with self.lock:
                nap = min(self.due.values()) - time.time()
            self.wake.wait(max(0.2, min(nap, 60)))
            self.wake.clear()

    # ---------- what the page asks for ----------
    def entry(self, kind):
        with self.lock:
            return entry(kind, self.status[kind])

    def snapshot(self):
        return [self.entry(k) for k in MAKERS]

    def problem(self, kind):
        """Why this kind cannot join a project, or "". One that did not answer may still work, so it can."""
        with self.lock:
            s = self.status[kind]
        return "" if s in ("ready", "error") else SAYS[s]

    def allowed(self, kind, what):
        if kind not in MAKERS:
            raise AccountError("There is no such account.")
        e = self.entry(kind)
        if not e["can"][what]:
            raise AccountError(e["why"][what])

    def recheck(self, kind):
        self.allowed(kind, "check")
        self.set(kind, "checking")

    def sign_in(self, kind):
        """Open Terminal at the tool's own sign-in, then watch until it says it is signed in."""
        self.allowed(kind, "sign_in")
        f = Path(self.folder) / ("sign-in-%s.command" % kind)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join(["#!/bin/zsh -il", "clear", shell.prepare(self.env), " ".join(shlex.quote(w) for w in (self.command(kind), *MAKERS[kind][6])), "echo", "echo 'You can close this window.'", ""]), encoding="utf-8")
        f.chmod(0o700)
        self.open_script(f)
        self.set(kind, "signing_in", SIGN_IN)

    def set(self, kind, status, watch=0):
        with self.lock:
            self.status[kind], self.due[kind] = status, time.time() + (EVERY["signing_in"] if watch else 0)
            if watch:
                self.until[kind] = time.time() + watch
        self.on_change()
        self.wake.set()
