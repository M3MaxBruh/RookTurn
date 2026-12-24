"""Runs one test with a time limit: limit.py SECONDS FILE CLASS.TEST

A test that takes longer fails at the place where it was waiting, with a list of what it had started, and it still cleans up after itself.
"""
import os, runpy, signal, subprocess, sys, tempfile

class TooLong(BaseException): pass      # so that no `except Exception` in a test takes it for something else

def started(me):
    """What this test has started and still runs, one line each. What let go of its parent is known by the test's own folders."""
    rows = [l.split(None, 3) for l in subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,etime=,command="], capture_output=True, text=True, errors="replace").stdout.splitlines()]
    ours, size = {str(me)} | {r[0] for r in rows if len(r) == 4 and any(f in r[3] for f in folders)}, 0
    while size != len(ours): size = len(ours); ours |= {r[0] for r in rows if len(r) == 4 and r[1] in ours}
    return ["  id %s, parent %s, for %s: %s" % (r[0], r[1], r[2], r[3][:200]) for r in rows if len(r) == 4 and r[0] in ours - {str(me)}]

def late(*_):
    raise TooLong("This test took longer than %s seconds.\nIt had started, and these still run:\n%s" % (seconds, "\n".join(started(os.getpid())) or "  nothing"))

if __name__ == "__main__":
    seconds, folders, make = sys.argv[1], [], tempfile.mkdtemp; del sys.argv[:2]
    tempfile.mkdtemp = lambda *a, **k: folders.append(make(*a, **k)) or folders[-1]
    signal.signal(signal.SIGALRM, late); signal.setitimer(signal.ITIMER_REAL, float(seconds), 120)      # again after two minutes, in case its cleanup gets stuck too
    runpy.run_path(sys.argv[0], run_name="__main__")
