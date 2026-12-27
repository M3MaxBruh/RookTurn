"""Finds and closes the terminal sessions this app opened, in windows or hidden, and no others.

A session is known by the script it runs, <data>/launch/<project>-<agent>.command, which macOS lists as the exact
command of its shell. Titles and names are never used. Before anything is closed, the shell's process id, start time,
script and terminal device must all still match what the owner was shown.
"""
import ctypes
import json
import os
import re
import signal
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path

APP_NAME = json.loads((Path(__file__).resolve().parent / "app.json").read_text(encoding="utf-8"))["name"]
SHELL, VIEWER = "/bin/zsh -il", "/bin/zsh -f"
KEEPER = Path(__file__).resolve().parent / "keeper.py"
OSASCRIPT = os.environ.get("BOARD_OSASCRIPT", "/usr/bin/osascript")      # replaced only when testing
CHANGED = "Its session changed, so it was left alone."
ENDED = "It had just ended by itself."
SETTLES = 2      # seconds in which a session that looks different is looked at again
HANG_UP, TERMINATE = (float(x) for x in os.environ.get("BOARD_CLOSE_WAIT", "8,4").split(","))      # seconds to wait after each request to end


class TerminalError(Exception):
    pass


# Every tab counts as a window of its own here, even when several share one window on screen.
LIST = """tell application "Terminal"
set out to ""
repeat with i from 1 to count of windows
try
set w to window i
set t to tab 1 of w
set out to out & (id of w) & "|" & (tty of t) & "|" & (count of processes of t) & "|" & (count of tabs of w) & linefeed
end try
end repeat
return out
end tell"""

# Looks once more inside the same request, so nothing can start in the window between looking and closing.
CLOSE = """on run a
tell application "Terminal"
set n to (item 1 of a) as integer
if not (exists window id n) then return "closed"
set w to window id n
if (count of tabs of w) is not 1 or (tty of tab 1 of w) is not (item 2 of a) then return "changed"
if (count of processes of tab 1 of w) is not 0 then return "busy"
close w
return "closed"
end tell
end run"""


FRONT = """on run a
tell application "Terminal"
repeat with w in windows
try
if (tty of tab 1 of w) is (item 1 of a) then
set index of w to 1
activate
return "shown"
end if
end try
end repeat
return "gone"
end tell
end run"""


def script(text, *args, timeout=15):
    try:
        r = subprocess.run([OSASCRIPT, "-e", text, *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise TerminalError("Terminal did not answer. If macOS is asking whether %s may control Terminal, choose Allow, then try again." % APP_NAME)
    if r.returncode:
        if "-1743" in r.stderr:
            raise TerminalError("macOS is not letting %s control Terminal. Allow it in System Settings, Privacy & Security, Automation, or close the windows yourself." % APP_NAME)
        raise TerminalError("Terminal could not be asked about its windows: " + (r.stderr.strip() or "unknown reason"))
    return r.stdout.strip()


def processes(also=()):
    """{pid: {pid, ppid, uid, tty, start, command}} for everything that runs.

    command is the whole one for this person's programs in a terminal, the ones that started those, and the ids in also. For the rest
    it can be just a name.
    """
    for _ in range(3):      # ps writes the start time in another way, so it is only for a Mac where the quick list never works
        out = listed(also)
        if out:
            return out
    return listed_by_ps()


# macOS's own list in one call: half a millisecond, where ps takes a tenth of a second and longer when several ask at once.
# These are the places of the facts in struct kinfo_proc (sys/sysctl.h). They are checked against this very process each time.
SIZE, START, FLAGS, PID, UID, NAME, PPID, TTY = 648, 0, 32, 40, 420, 243, 560, 572
LIBC = ctypes.CDLL(None, use_errno=True)
LIBC.devname.restype, LIBC.devname.argtypes = ctypes.c_char_p, [ctypes.c_int32, ctypes.c_uint16]


def sysctl(*numbers):
    mib, size = (ctypes.c_int * len(numbers))(*numbers), ctypes.c_size_t(0)
    if LIBC.sysctl(mib, len(numbers), None, ctypes.byref(size), None, 0):
        return b""
    size.value += 100 * SIZE      # some may start in between
    buf = ctypes.create_string_buffer(size.value)
    return buf.raw[:size.value] if not LIBC.sysctl(mib, len(numbers), buf, ctypes.byref(size), None, 0) else b""


def command_of(pid):
    """The command line of one of this person's own processes, or "" if it has just ended."""
    raw = sysctl(1, 49, pid)      # KERN_PROCARGS2: how many, the program, then each argument
    if len(raw) < 5:
        return ""
    end = raw.find(b"\0", 4)
    return b" ".join(raw[end:].lstrip(b"\0").split(b"\0")[:struct.unpack_from("<i", raw)[0]]).decode("utf-8", "replace").rstrip()


def listed(also=()):
    """The same as listed_by_ps, or None if macOS answers in a way this does not know."""
    raw, out, tty = sysctl(1, 14, 0), {}, {-1: "??"}      # KERN_PROC_ALL
    if not raw or len(raw) % SIZE:
        return None
    for at in range(0, len(raw), SIZE):
        pid, uid, ppid, dev = (struct.unpack_from("<i", raw, at + n)[0] for n in (PID, UID, PPID, TTY))
        if dev not in tty:
            tty[dev] = (LIBC.devname(dev, stat.S_IFCHR) or b"??").decode()
        sec, micro = struct.unpack_from("<qi", raw, at + START)
        out[pid] = {"pid": pid, "ppid": ppid, "uid": uid, "tty": tty[dev], "start": "%d.%06d" % (sec, micro), "command": raw[at + NAME:at + NAME + 16].split(b"\0")[0].decode("utf-8", "replace")}
    me = out.get(os.getpid())
    if not me or (me["ppid"], me["uid"]) != (os.getppid(), os.geteuid()) or not 0 <= time.time() - float(me["start"]) < 10 * 365 * 86400:
        return None
    mine = {p["pid"] for p in out.values() if p["tty"] != "??"}
    for pid in mine | {out[k]["ppid"] for k in mine} | set(also):
        if pid in out and out[pid]["uid"] == me["uid"]:
            out[pid]["command"] = command_of(pid) or out[pid]["command"]
    return out


def listed_by_ps():
    r = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,uid=,tty=,lstart=,command="], capture_output=True, text=True,
                       errors="replace", env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}, timeout=15)
    out = {}
    for line in r.stdout.splitlines():
        w = line.split(None, 9)
        if len(w) == 10:
            out[int(w[0])] = {"pid": int(w[0]), "ppid": int(w[1]), "uid": int(w[2]), "tty": w[3], "start": " ".join(w[4:9]), "command": w[9].rstrip()}
    if os.getpid() not in out:
        raise TerminalError("The list of running programs could not be read, so no window was touched.")
    return out


def below(procs, pid):
    """Everything started from this process, nearest first."""
    out, look = [], [pid]
    while look:
        up = look.pop(0)
        kids = [p["pid"] for p in procs.values() if p["ppid"] == up and p["pid"] not in out and p["pid"] != pid]
        out += kids
        look += kids
    return out


def find(folder, project, procs=None):
    """This project's open sessions: [{agent, pid, start, tty, command, hidden, use}].

    hidden: it has no window, because one of this app's keepers holds its terminal. use is agent (it is still running), idle (it has left and the window waits at a prompt), or other (it has left and
    something else runs there).
    """
    procs = processes() if procs is None else procs
    folder, out = os.path.realpath(folder), []
    for p in procs.values():
        if p["uid"] != os.getuid() or not p["command"].startswith(SHELL + " /") or not p["tty"].startswith("ttys"):
            continue
        path = Path(os.path.realpath(p["command"][len(SHELL) + 1:]))      # Terminal may resolve links in the path
        name = re.fullmatch(r"(\d+)-(.+)\.command", path.name)
        if not name or str(path.parent) != folder or int(name[1]) != project or copied(procs, p):
            continue
        kids = [k for k in below(procs, p["pid"]) if procs[k]["ppid"] == p["pid"]]
        prompt = [k for k in kids if procs[k]["command"] == SHELL]
        use = "agent" if not prompt else "other" if below(procs, prompt[0]) else "idle"
        out.append(dict({k: p[k] for k in ("pid", "start", "tty", "command")}, agent=name[2], hidden=kept(procs, p), use=use))
    return sorted(out, key=lambda s: (s["agent"], s["pid"]))


def copied(procs, p):
    """Whether this is only a copy that a shell made of itself, for $(...) or to run a command. macOS lists it with the shell's own command until it runs something else."""
    up = procs.get(p["ppid"])
    return bool(up) and all(up[k] == p[k] for k in ("uid", "tty", "command"))


def kept(procs, p):
    """Whether a keeper of this app holds this shell's terminal."""
    return procs.get(p["ppid"], {}).get("command", "").endswith(" %s keep" % KEEPER)


def viewers(folder, project, procs=None):
    """Terminal windows onto this project's hidden agents: [{agent, pid, start, tty, command}]."""
    procs, folder, out = processes() if procs is None else procs, os.path.realpath(folder), []
    for p in procs.values():
        path = Path(os.path.realpath(p["command"][len(VIEWER) + 1:])) if p["command"].startswith(VIEWER + " /") else Path("/")
        name = re.fullmatch(r"show-(\d+)-(.+)\.command", path.name)
        if name and p["uid"] == os.getuid() and p["tty"].startswith("ttys") and str(path.parent) == folder and int(name[1]) == project and not kept(procs, p) and not copied(procs, p):
            out.append(dict({k: p[k] for k in ("pid", "start", "tty", "command")}, agent=name[2]))
    return sorted(out, key=lambda s: (s["agent"], s["pid"]))


def bring_forward(folder, project, agent):
    """Put the open window onto this agent in front. False if there is none."""
    mine = [v for v in viewers(folder, project) if v["agent"] == agent]
    if not mine:
        return False
    try:
        script(FRONT, "/dev/" + mine[0]["tty"], timeout=90)
    except (TerminalError, OSError):
        pass      # without permission to control Terminal the window stays where it is, and the app says it is open
    return True


def same(procs, s):
    """True while this is still the very same process: ids are reused, but not with the same start time and command."""
    p = procs.get(s["pid"])
    return bool(p) and all(p[k] == s[k] for k in ("start", "tty", "command"))


def windows():
    """Terminal's tabs that have something running: {device: [window id]}. The first time, macOS asks the owner to allow this."""
    out = {}
    for line in script(LIST, timeout=90).splitlines():
        n, tty, running, tabs = line.split("|")
        if int(running) and int(tabs) == 1:      # a finished window can still show a device that a new one now uses
            out.setdefault(tty.replace("/dev/", "", 1), []).append(int(n))
    return out


def close_viewer(v, tabs):
    """Close a window onto a hidden agent that has ended. The program in it stops by itself."""
    try:
        for _ in range(15):
            said = script(CLOSE, str(tabs[v["tty"]][0]), "/dev/" + v["tty"]) if len(tabs.get(v["tty"], [])) == 1 else "unknown"
            if said != "busy":
                return said == "closed"
            time.sleep(0.2)
    except (TerminalError, OSError):
        pass
    return False


def signal_all(procs, sig):
    for p in procs:
        try:
            os.kill(p["pid"], sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            pass      # it shows up as still running


def exists(pid):
    """Whether it still runs. One that has ended, or is ending and will do nothing more, stays in macOS's list without its terminal and its command,
    until its last output was read and the program that started it has taken note. On a slow Mac that can take seconds."""
    try:
        os.kill(pid, 0)
        raw = sysctl(1, 14, 1, pid)      # KERN_PROC_PID
        return len(raw) != SIZE or not struct.unpack_from("<i", raw, FLAGS)[0] & 0x2000      # P_WEXIT. What cannot be read counts as running
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def alive(group):
    """Those still running. Not by device: macOS takes that away from a program that outlives its window's shell."""
    now = processes([p["pid"] for p in group])
    return [p for p in group if p["pid"] in now and all(now[p["pid"]][k] == p[k] for k in ("start", "command"))]


def close(folder, project, sessions, shows=None):
    """End these sessions and close their windows. shows: the folder with the scripts of windows onto hidden ones. Returns [{agent, result, detail}] in the same order.

    result: closed, window_left (ended, but its window is still there), in_use, or still_open. Raises TerminalError before
    anything has been touched if Terminal cannot be asked. Never forces a process to end.
    """
    procs = processes()
    seen = [v for v in viewers(shows, project, procs) if any(s["hidden"] and s["agent"] == v["agent"] for s in sessions)] if shows else []
    tabs = {}
    if seen or not all(s["hidden"] for s in sessions):      # Terminal is asked only when it has a window of ours
        try:
            tabs = windows()
        except TerminalError:
            if not all(s["hidden"] for s in sessions):
                raise
        procs = processes()      # macOS may have asked the owner first, and they can take a minute to answer: look again before anything is touched
        seen = [v for v in seen if same(procs, v)]
    now = {s["pid"]: s for s in find(folder, project, procs)}
    end = time.time() + SETTLES
    while time.time() < end:      # on a busy Mac one look can miss something: only what stays different has changed
        if all(same(procs, s) and s["pid"] in now or not exists(s["pid"]) for s in sessions):
            break
        time.sleep(0.2)
        procs = processes()
        now = {s["pid"]: s for s in find(folder, project, procs)}
    out, groups = [], {}
    for i, s in enumerate(sessions):
        r = {"agent": s["agent"], "result": "still_open", "detail": ""}
        out.append(r)
        ids = tabs.get(s["tty"], [])
        if not (same(procs, s) and s["pid"] in now) and not exists(s["pid"]):
            r.update(result="window_left" if ids else "closed", detail=ENDED)
        elif not same(procs, s) or s["pid"] not in now:
            r["detail"], p = CHANGED, procs.get(s["pid"], {})
            print("A session of %s was not as it was found: %s." % (s["agent"], ", ".join(k for k in ("start", "tty", "command") if p.get(k) != s[k]) or "not found again"), file=sys.stderr, flush=True)
        elif now[s["pid"]]["use"] == "other" or (s["use"] == "idle" and now[s["pid"]]["use"] != "idle"):
            r.update(result="in_use", detail="Something else is running in its window, so it was left open.")
        elif len(ids) != 1 and not s["hidden"]:
            r["detail"] = "Its window could not be matched with certainty, so it was left alone."
        else:
            family = [s["pid"]] + [k for k in below(procs, s["pid"]) if procs[k]["tty"] == s["tty"]]
            if os.getpid() in family:
                r["detail"] = "The dashboard itself runs in that window, so it was left alone."
            else:
                groups[i] = ([procs[k] for k in family], ids[0] if not s["hidden"] else None)
    # The same request Terminal makes when a window is closed by hand. All at once, so nobody picks up another's work.
    for sig, seconds in ((signal.SIGHUP, HANG_UP), (signal.SIGTERM, TERMINATE)):
        left = alive([p for g, _ in groups.values() for p in g])
        if not left:
            break
        signal_all(left, sig)
        end = time.time() + seconds
        while any(exists(p["pid"]) for p in left) and time.time() < end:      # a cheap wait: who they really are is checked before each request and at the end
            time.sleep(0.1)
    left = {p["pid"] for p in alive([p for g, _ in groups.values() for p in g])}
    for i, (group, window) in groups.items():
        if any(p["pid"] in left for p in group):
            out[i]["detail"] = "It was asked to close but is still running."
            continue
        out[i].update(result="closed")
        if window is None:
            left_open = [v for v in seen if v["agent"] == sessions[i]["agent"] and not close_viewer(v, tabs)]
            if left_open:
                out[i].update(result="window_left", detail="It ended, but the window onto it is still open.")
            continue
        try:
            for _ in range(15):      # the shell around it needs a moment to finish
                said = script(CLOSE, str(window), "/dev/" + sessions[i]["tty"])
                if said != "busy":
                    break
                time.sleep(0.2)
            why = "" if said == "closed" else "It ended, but its window is still in use, so the window was left open."
        except (TerminalError, OSError):
            why = "It ended, but its empty window could not be closed."
        if why:
            out[i].update(result="window_left", detail=why)
    return out
