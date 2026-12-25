"""Runs the makers' commands the way agents are started: in the person's own login shell.

Their ~/.zshrc may put a command on the PATH, make it an alias, or set a key. Looking for it any other way would say
"not installed" about a tool that works.
"""
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

import terminals

PATHS = ":$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/Applications/ChatGPT.app/Contents/Resources:/Applications/Codex.app/Contents/Resources"


def prepare(env=os.environ):
    """The line every script begins with, before it looks for a command."""
    if env.get("BOARD_HOME"):      # a test finds only what is in its own home, although macOS's login setup adds the usual folders
        return "path=(${(M)path:#${HOME}*} $HOME/.local/bin /usr/bin /bin /usr/sbin /sbin); export PATH"
    return 'export PATH="$PATH%s"' % PATHS


def run(argv, timeout, keep=False, env=os.environ, own=None):
    """(found, exit code, output). The output is thrown away unread unless keep is set.

    found: True, False, or None when the shell never got that far. The exit code is None when the command did not finish.
    own: variables for this one command. They come after the person's own shell setup, which could set the same ones.
    When the time is up, the shell and everything it started are ended.
    """
    folder, first = tempfile.mkdtemp(prefix="shell-"), "".join("%s=%s " % (k, shlex.quote(v)) for k, v in (own or {}).items())
    own = dict(os.environ)
    said, out = os.path.join(folder, "said"), os.path.join(folder, "out") if keep else "/dev/null"
    flags = "-ilc"
    if env.get("BOARD_HOME"):      # a test home stands on its own, so tests never meet the real commands
        own.update(HOME=env["BOARD_HOME"], ZDOTDIR=env["BOARD_HOME"], PATH="/usr/bin:/bin:/usr/sbin:/sbin")
        flags = "-dilc"
    own.setdefault("TERM", "xterm-256color")
    # The shell's own setup can print anything, so the answers go through a file.
    text = "\n".join([prepare(env), "if ! command -v %s >/dev/null 2>&1; then print missing >%s; exit; fi" % (shlex.quote(argv[0]), shlex.quote(said)), "print found >%s" % shlex.quote(said),
                      "%s%s </dev/null >%s 2>/dev/null" % (first, " ".join(shlex.quote(a) for a in argv), shlex.quote(out)), "print $? >>%s" % shlex.quote(said)])
    try:
        p = subprocess.Popen(["/bin/zsh", flags, text], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=own, cwd=own.get("HOME") or "/", start_new_session=True)
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            end(p)
        words = Path(said).read_text(encoding="utf-8").split() if os.path.exists(said) else []
        return None if not words else words[0] == "found", int(words[1]) if len(words) > 1 else None, Path(out).read_text(encoding="utf-8", errors="replace") if keep and os.path.exists(out) else ""
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def end(p):
    """End a shell and everything below it. Its jobs can have process groups of their own."""
    try:
        family = terminals.below(terminals.processes(), p.pid)
    except (terminals.TerminalError, OSError, subprocess.SubprocessError):
        family = []
    for kill, pid in [(os.killpg, p.pid)] + [(os.kill, k) for k in family]:
        try:
            kill(pid, signal.SIGKILL)
        except OSError:
            pass
    p.wait()
