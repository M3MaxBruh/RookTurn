"""Runs the makers' commands the way agents are started: in the person's own login shell.

Their ~/.zshrc may put a command on the PATH, make it an alias, or set a key. Looking for it any other way would say
"not installed" about a tool that works.
"""
import os
import select
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

import terminals

PATHS = ":$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/Applications/ChatGPT.app/Contents/Resources:/Applications/Codex.app/Contents/Resources"


def prepare(env=os.environ):
    """The line every script begins with, before it looks for a command."""
    if env.get("BOARD_HOME"):      # a test finds only what is in its own home, although macOS's login setup adds the usual folders
        return "path=(${(M)path:#${HOME}*} $HOME/.local/bin /usr/bin /bin /usr/sbin /sbin); export PATH"
    return 'export PATH="$PATH%s"' % PATHS


def surroundings(env):
    """(what the shell gets as its environment, how it is started)."""
    own = dict(os.environ)
    if env.get("BOARD_HOME"):      # a test home stands on its own, so tests never meet the real commands
        own.update(HOME=env["BOARD_HOME"], ZDOTDIR=env["BOARD_HOME"], PATH="/usr/bin:/bin:/usr/sbin:/sbin")
    own.setdefault("TERM", "xterm-256color")
    return own, "-dilc" if env.get("BOARD_HOME") else "-ilc"


def run(argv, timeout, keep=False, env=os.environ, cwd=None):
    """(found, exit code, output). The output is thrown away unread unless keep is set.

    found: True, False, or None when the shell never got that far. The exit code is None when the command did not finish.
    When the time is up, the shell and everything it started are ended.
    """
    folder, (own, flags) = tempfile.mkdtemp(prefix="shell-"), surroundings(env)
    said, out = os.path.join(folder, "said"), os.path.join(folder, "out") if keep else "/dev/null"
    # The shell's own setup can print anything, so the answers go through a file.
    text = "\n".join([prepare(env), "if ! command -v %s >/dev/null 2>&1; then print missing >%s; exit; fi" % (shlex.quote(argv[0]), shlex.quote(said)), "print found >%s" % shlex.quote(said),
                      "%s </dev/null >%s 2>/dev/null" % (" ".join(shlex.quote(a) for a in argv), shlex.quote(out)), "print $? >>%s" % shlex.quote(said)])
    try:
        p = subprocess.Popen(["/bin/zsh", flags, text], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=own, cwd=cwd or own.get("HOME") or "/", start_new_session=True)
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            end(p)
        words = Path(said).read_text(encoding="utf-8").split() if os.path.exists(said) else []
        return None if not words else words[0] == "found", int(words[1]) if len(words) > 1 else None, Path(out).read_text(encoding="utf-8", errors="replace") if keep and os.path.exists(out) else ""
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def talk(argv, first, answer, timeout, env=os.environ, cwd=None, most=1_000_000):
    """Start a command that is asked line by line, say first, and give each of its lines to answer, which returns what to send next, None, or False for enough.

    Returns "done", "late", "missing" or "ended". It is always ended afterwards, with everything it started.
    """
    own, flags = surroundings(env)
    (its_in, to), (back, its_out) = os.pipe(), os.pipe()      # apart from the shell's own input and output, which its setup may use
    name = shlex.quote(argv[0])
    text = "\n".join([prepare(env), "command -v %s >/dev/null 2>&1 || exit 127" % name, "%s <&%d >&%d 2>/dev/null" % (" ".join(shlex.quote(a) for a in argv), its_in, its_out)])
    p, end_at, got, read = None, time.monotonic() + timeout, b"", 0
    try:
        p = subprocess.Popen(["/bin/zsh", flags, text], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=own, cwd=cwd or own.get("HOME") or "/", start_new_session=True, pass_fds=(its_in, its_out))
        for fd in (its_in, its_out):
            os.close(fd)
        its_in = its_out = None
        say, look = first, select.poll()      # select() itself takes no file numbers from 1024 on
        look.register(back, select.POLLIN)
        while True:
            if say:
                try:
                    os.write(to, say.encode())      # far less than a pipe holds
                except OSError:
                    pass      # it has ended, and reading says so
                say = None
            left = end_at - time.monotonic()
            if left <= 0 or not look.poll(left * 1000):
                return "late"
            data = os.read(back, 65536)
            read += len(data)
            if not data or read > most:
                try:
                    return "missing" if p.wait(2) == 127 and not read else "ended"
                except subprocess.TimeoutExpired:
                    return "ended"
            *lines, got = (got + data).split(b"\n")
            for line in lines:
                more = answer(line.decode("utf-8", "replace"))
                if more is False:
                    return "done"
                say = (say or "") + more if more else say
    finally:
        for fd in (its_in, its_out, to, back):
            if fd is not None:
                os.close(fd)
        if p:
            end(p)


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
