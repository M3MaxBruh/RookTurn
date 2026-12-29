"""Closing a removed project's Terminal sessions: only the right ones, only as confirmed, and honest about what is left."""
import json, os, shutil, signal, sqlite3, subprocess, sys, tempfile, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
import terminals
FAKE = str(Path(__file__).resolve().parent / "fake_terminal.py")

def every(): return {p["id"]: p for p in json.loads(B.urllib.request.build_opener(B.urllib.request.ProxyHandler({})).open(B.BASE + "/api/state").read())["projects"]}
def wake(data, pid, agent):
    """Its call to the board comes back once: it has control for a moment."""
    p = every()[pid]; other = next(a for a in p["roster"] if a != agent); d = sqlite3.connect(data / "board.db", timeout=20)
    with d: d.execute("UPDATE projects SET phase='working', turn=? WHERE id=?", (other, pid))
    d.close(); post("/api/act/control", project=pid, to=agent); until(lambda: every()[pid]["agents"][agent]["state"] != "listening"); post("/api/act/control", project=pid, to=other)

def until(test, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if test(): return True
        time.sleep(0.1)
    return False

def settled():
    """Nobody is still starting, or it would outlive the test: the sweep cannot see it yet. Not for ever, and not if the board is gone."""
    try: until(lambda: not any(a["state"] == "starting" for p in every().values() for a in p["agents"].values()), 6)
    except (OSError, ValueError, KeyError): pass

def sweep(tmp):
    """End every stand-in of one test. By ps, which has the whole command of those that outlived their window, too."""
    for p in terminals.listed_by_ps().values():
        if str(Path(FAKE).parent / "fake_") in p["command"] and tmp in p["command"]:
            try: os.kill(p["pid"], signal.SIGKILL)
            except OSError: pass

def left(tmp):
    """Each process of one test that still runs, with its state, its parent and its command, so that a failure explains itself."""
    rows = [l.split(None, 5) for l in subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,stat=,etime=,tty=,command="], capture_output=True, text=True).stdout.splitlines()]
    ours = {r[0] for r in rows if len(r) == 6 and tmp in r[5]}
    while True:      # and what those started
        more = {r[0] for r in rows if len(r) > 5 and r[1] in ours} - ours
        if not more: break
        ours |= more
    return "\nStill running:\n" + ("\n".join("  id %s, parent %s, state %s, for %s, on %s: %s" % tuple(r) for r in rows if r[0] in ours) or "  nothing")

def tried(tmp, r):
    """An answer to a removal, which says what is left if it did not work."""
    if not r.get("removed"): r["left"] = left(tmp)
    return r
def why(r): return "%s%s" % ({k: v for k, v in r.items() if k not in ("left", "plan")}, r.get("left", ""))

class Closing(B.Flow):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.term = Path(self.tmp) / "term"; self.data = Path(self.tmp) / "data"; self.addCleanup(self.stop)
        subprocess.run([sys.executable, FAKE, "setup", str(self.term), str(self.data)], check=True)
        self.env = {k: v for k, v in os.environ.items() if k != "BOARD_NO_TERMINAL"}
        self.env.update(BOARD_PORT=str(B.PORT), BOARD_DATA=str(self.data), BOARD_NO_LOCAL_AGENTS="1",
                        BOARD_HOME=B.home(self.tmp), HOME=B.home(self.tmp), ZDOTDIR=B.home(self.tmp),      # the shells in the windows load nobody's own setup
                        BOARD_OPEN=str(self.term / "open"), BOARD_OSASCRIPT=str(self.term / "osascript"), BOARD_CLOSE_WAIT="6,2")
        self.boot()
    def tearDown(self): pass
    def stop(self):
        settled(); self.srv.kill(); self.srv.wait()
        for pid in range(1, 9):
            procs = terminals.processes()
            for s in terminals.find(self.data / "launch", pid, procs):
                for k in [s["pid"]] + terminals.below(procs, s["pid"]):
                    try: os.kill(k, signal.SIGKILL)
                    except OSError: pass
        sweep(self.tmp)
        shutil.rmtree(self.tmp, ignore_errors=True)
    def new(self, *kinds):
        d = Path(self.tmp) / ("P %d" % time.time_ns()); d.mkdir()
        pid = post("/api/projects", path=str(d), agents=[{"kind": k} for k in kinds], director=0)["id"]
        self.assertTrue(until(lambda: all(a["state"] == "listening" or a["state"] == "working" for a in every()[pid]["agents"].values())), every()[pid]["agents"])
        return pid
    def open(self, pid): return terminals.find(self.data / "launch", pid)
    def plan(self, pid): return post("/api/act/removal-plan", project=pid)
    def remove(self, pid, **a): return tried(self.tmp, post("/api/act/remove", project=pid, **a))
    def windows(self): return len(list(self.term.glob("window-*.json")))
    def actions(self, plan): return {a["id"]: a["action"] for a in plan["agents"]}

    def test_closes_only_this_project(self):
        one, two = self.new("claude", "codex"), self.new("claude", "codex"); other = self.open(two)
        p = self.plan(one); self.assertEqual((p["windows"], p["can"]), (2, {"close": True, "remove": False})); self.assertEqual(self.actions(p), {"claude": "close", "codex": "close"})
        self.assertIn("still running. End them first", self.remove(one)["error"])                       # an older page, or no confirmation
        self.assertIn("still running. End them first", self.remove(one, token=p["token"])["error"]); self.assertEqual(len(self.open(one)), 2)
        for bad in ("", self.plan(two)["token"]):                                                         # nothing confirmed, or confirmed for another project
            r = self.remove(one, close=True, token=bad); self.assertTrue(r["changed"]); self.assertFalse(r["removed"]); self.assertEqual(r["plan"]["token"], p["token"])
        self.assertEqual((len(self.open(one)), self.windows()), (2, 4))
        r = self.remove(one, close=True, token=p["token"]); self.assertTrue(r["removed"], why(r)); self.assertEqual({x["id"]: x["result"] for x in r["results"]}, {"claude": "closed", "codex": "closed"})
        self.assertEqual((self.open(one), self.open(two), self.windows()), ([], other, 2)); self.assertEqual(list(every()), [two])
        self.assertTrue(all(a["state"] in ("listening", "working") for a in every()[two]["agents"].values()))

    def test_a_lost_conversation_in_a_window(self):
        pid = self.new("claude", "codex"); state = lambda: every()[pid]["agents"]["claude"]["state"]; starts = lambda: [json.loads(x) for x in (self.term / "args-claude").read_text().splitlines()]; leave = self.term / "quit-claude"
        leave.touch(); self.assertTrue(until(lambda: state() == "offline")); leave.unlink(); (self.term / "lost-claude").touch(); n = self.windows(); self.assertEqual(post("/api/act/reopen", project=pid, agent="claude", conversation="pick_up"), {"ok": True})
        self.assertTrue(until(lambda: state() in ("listening", "working"))); self.assertEqual(["--resume" in x for x in starts()], [False, True, False]); self.assertEqual(self.windows(), n + 1); self.assertTrue(any("started fresh" in m["body"] for m in every()[pid]["messages"]))
        leave.touch(); self.assertTrue(until(lambda: state() == "offline")); time.sleep(0.5); self.assertEqual(len(starts()), 3)      # one that leaves by itself is not started again

    def test_windows_everywhere_and_one_is_closed(self):
        """The owner wants windows, so none is replaced by a hidden terminal. It only says why the agent is gone."""
        pid = self.new("claude", "codex"); time.sleep(1.5); subprocess.run([sys.executable, FAKE, "shut", str(self.term), "%d-claude" % pid], check=True); card = lambda: every()[pid]["agents"]["claude"]; self.assertTrue(until(lambda: card()["detail"] == "Its Terminal window was closed"), card()); time.sleep(3)
        self.assertEqual((card()["state"], card()["hidden"], len((self.term / "args-claude").read_text().splitlines()), [s["agent"] for s in self.open(pid)]), ("offline", False, 1, ["codex"])); self.assertEqual(post("/api/act/reopen", project=pid, agent="claude"), {"ok": True}); self.assertTrue(until(lambda: card()["state"] in ("listening", "working"))); self.assertEqual((card()["hidden"], self.windows()), (False, 2))

    def test_refused_by_macos(self):
        pid = self.new("claude", "codex"); (self.term / "deny").touch(); p = self.plan(pid); before = self.open(pid)
        self.assertIn("System Settings", self.remove(pid, close=True, token=p["token"])["error"]); self.assertEqual(self.open(pid), before)
        self.assertFalse(every()[pid]["closing"]); (self.term / "deny").unlink(); r = self.remove(pid, close=True, token=p["token"]); self.assertTrue(r["removed"], why(r))

    def test_one_will_not_close(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); p = self.plan(pid)
        r = self.remove(pid, close=True, token=p["token"]); self.assertFalse(r["removed"]); self.assertIn("because Codex could not be closed", r["error"])
        self.assertEqual({x["id"]: x["result"] for x in r["results"]}, {"claude": "closed", "codex": "still_open"})
        s = every()[pid]; self.assertFalse(s["closing"]); self.assertEqual(s["agents"]["claude"]["state"], "offline"); self.assertEqual(self.windows(), 1)
        self.assertEqual({a["id"]: a["action"] for a in r["plan"]["agents"]}["claude"], "none")

    def test_agent_that_left(self):
        pid = self.new("claude", "codex"); p = self.plan(pid); (self.term / "quit-claude").touch()
        self.assertTrue(until(lambda: [s["use"] for s in self.open(pid)] == ["idle", "agent"]), self.open(pid))
        self.assertTrue(self.remove(pid, close=True, token=p["token"])["changed"])                        # not what was confirmed any more
        (self.term / "quit-codex").touch(); self.assertTrue(until(lambda: self.plan(pid)["can"]["remove"] and self.plan(pid)["windows"] == 2)); p = self.plan(pid)      # its goodbye counts at once
        self.assertEqual((p["can"], p["windows"]), ({"close": True, "remove": True}, 2)); self.assertIn("It has left", p["agents"][0]["why"])
        idle = next(s for s in self.open(pid) if s["agent"] == "claude"); shell = terminals.below(terminals.processes(), idle["pid"])[0]
        w = next(json.loads(f.read_text()) for f in self.term.glob("window-*.json") if json.loads(f.read_text())["tty"] == idle["tty"])
        self.assertEqual(next(s for s in terminals.find(self.data / "launch", pid, dict(terminals.processes()) | {999999: {"pid": 999999, "ppid": shell, "uid": os.getuid(), "tty": idle["tty"], "start": "x", "command": "vim"}}) if s["agent"] == "claude")["use"], "other")
        r = self.remove(pid, close=True, token=p["token"]); self.assertTrue(r["removed"], why(r)); self.assertEqual((self.windows(), self.open(pid)), (0, [])); self.assertTrue(w)

    def test_quitting_closes_ordinary_windows(self):
        one, two = self.new("claude", "codex"), self.new("codex", "claude"); (self.term / "deny").touch(); r = post("/api/end-all"); self.assertEqual(len(r["stuck"]), 4); self.assertIn("System Settings", r["stuck"][0]); self.assertEqual(self.windows(), 4)
        (self.term / "deny").unlink(); (self.term / "quit-claude").touch(); self.assertTrue(until(lambda: sum(s["use"] == "idle" for s in self.open(one) + self.open(two)) == 2)); self.assertEqual(post("/api/end-all"), {"stuck": []}); self.assertEqual((self.windows(), self.open(one) + self.open(two)), (0, []))

    def test_simple_removal(self):
        pid = self.new("claude", "codex"); p = self.plan(pid); r = self.remove(pid, close=True, token=p["token"]); self.assertTrue(r["removed"], why(r))
        self.assertIn("no longer on the board", self.plan(pid)["error"]); self.assertIn("no longer on the board", self.remove(pid)["error"])
        pid = self.new("claude", "codex"); [(self.term / ("quit-" + a)).touch() for a in ("claude", "codex")]
        self.assertTrue(until(lambda: self.plan(pid)["can"]["remove"], 45)); self.assertTrue(self.remove(pid)["removed"]); self.assertEqual(self.windows(), 2)      # on a busy Mac their goodbye can get lost, and the board notices after 25 seconds. Windows stay unless he asks

    def test_starting_and_unknown(self):
        env = self.env; self.srv.kill(); self.srv.wait(); self.env = dict(env, BOARD_NO_TERMINAL="1"); self.boot()
        d = Path(self.tmp) / "Q"; d.mkdir(); pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]
        p = self.plan(pid); self.assertEqual(p["can"], {"close": False, "remove": False}); self.assertIn("still opening", p["why"]["close"])
        self.assertIn("still opening", self.remove(pid)["error"]); a = B.Agent(pid, "claude"); self.addCleanup(lambda: (a.p.kill(), a.p.wait(), a.p.stdout.close(), a.p.stdin.close()))
        self.assertTrue(until(lambda: "cannot recognise" in self.plan(pid)["agents"][0]["why"] or "can recognise" in self.plan(pid)["agents"][0]["why"]))
        self.assertIn("error", self.remove(pid, close=True, token=self.plan(pid)["token"])); self.assertIn(pid, every())

    def test_no_adding_while_closing(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); p = self.plan(pid); got = []
        t = B.threading.Thread(target=lambda: got.append(self.remove(pid, close=True, token=p["token"]))); t.start()
        self.assertTrue(until(lambda: every()[pid]["closing"], 5)); s = every()[pid]; self.assertEqual((s["can"]["add_agent"], s["can"]["restore"]), (False, False))
        for r in (post("/api/act/add-agent", project=pid, kind="claude", director="claude"), post("/api/act/reopen", project=pid), post("/api/act/reopen", project=pid, agent="claude"), self.remove(pid), self.remove(pid, close=True, token=p["token"])):
            self.assertIn("being closed", r["error"])
        t.join(); self.assertFalse(got[0]["removed"]); self.assertFalse(every()[pid]["closing"])

    def test_looks_again_after_macos_asked(self):
        """The owner can take a minute to answer macOS. What happened in the window meanwhile counts."""
        import unittest.mock as mock; launch = self.data / "launch"; me = os.getuid(); f = os.path.realpath(launch / "5-claude.command")
        p = lambda pid, up, command, start="1": {"pid": pid, "ppid": up, "uid": me, "tty": "ttys900", "start": start, "command": command}; shell = {900001: p(900001, 1, terminals.SHELL + " " + f), 900002: p(900002, 900001, "claude")}
        idle = {900001: shell[900001], 900003: p(900003, 900001, terminals.SHELL)}; s = terminals.find(launch, 5, shell); self.assertEqual(s[0]["use"], "agent")
        for later, result in ((idle | {900004: p(900004, 900003, "vim notes")}, "in_use"), ({900001: p(900001, 1, "somebody else", "2")}, "still_open"), ({}, "window_left")):      # the second has another program's id now
            now = [shell]
            def asked(): now[0] = later; return {"ttys900": [7]}
            with mock.patch.object(terminals, "processes", lambda also=(): now[0]), mock.patch.object(terminals, "windows", asked), mock.patch.object(terminals, "signal_all") as hit, mock.patch.object(terminals, "SETTLES", 0.5), mock.patch.object(terminals, "exists", lambda pid: pid in later): r = terminals.close(launch, 5, s)
            self.assertEqual(r[0]["result"], result); hit.assert_not_called()
        # one look that misses it is not enough to call it changed
        looks, asked = [shell, {}], []
        with mock.patch.object(terminals, "processes", lambda also=(): looks.pop(0) if looks else shell), mock.patch.object(terminals, "windows", lambda: {"ttys900": [7]}), mock.patch.object(terminals, "exists", lambda pid: not asked), mock.patch.object(terminals, "signal_all", side_effect=lambda *a: asked.append(1)) as hit: terminals.close(launch, 5, s)
        self.assertEqual({p["pid"] for p in hit.call_args_list[0][0][0]}, {900001, 900002})

    def test_one_that_has_ended_and_was_not_collected_yet(self):
        """On a slow Mac its keeper takes a while to notice. Until then it is in macOS's list, but without its terminal and its command."""
        launch = self.data / "launch"; launch.mkdir(exist_ok=True); f = Path(os.path.realpath(launch)) / "5-claude.command"; f.write_text("sleep 60\ntrue\n")
        for ends_first in (True, False):
            child, fd = os.forkpty()
            if not child: os.execv("/bin/zsh", terminals.SHELL.split() + [str(f)])
            try:
                self.assertTrue(until(lambda: [s["use"] for s in terminals.find(launch, 5)] == ["agent"])); s = terminals.find(launch, 5)
                if ends_first: terminals.signal_all([{"pid": p} for p in [child] + terminals.below(terminals.processes(), child)], signal.SIGHUP); self.assertTrue(until(lambda: terminals.processes()[child]["tty"] == "??"))
                at = time.time(); r = terminals.close(launch, 5, [dict(s[0], hidden=True)]); self.assertEqual((r[0]["result"], r[0]["detail"]), ("closed", "It had just ended by itself." if ends_first else "")); self.assertFalse(terminals.exists(child)); self.assertLess(time.time() - at, 4)
            finally:
                for do in (lambda: os.set_blocking(fd, False), lambda: os.read(fd, 65536), lambda: os.close(fd), lambda: os.kill(child, signal.SIGKILL), lambda: os.waitpid(child, 0)):      # nobody read what it wrote, so it was still ending
                    try: do()
                    except OSError: pass

    def test_both_process_lists_agree(self):
        child, fd = os.forkpty()
        if not child: os.execv("/bin/sh", ["/bin/sh", "-c", "sleep 30; echo 'a  b' ''"])
        self.addCleanup(os.waitpid, child, 0); self.addCleanup(os.close, fd); self.addCleanup(os.kill, child, signal.SIGKILL); time.sleep(0.3)
        for _ in range(5):      # programs come and go in between, so only those that stayed the same meanwhile are compared
            early, slow, fast = terminals.listed(), terminals.listed_by_ps(), terminals.listed(); both = {k for k in set(slow) & set(fast) if all(early.get(k, {}).get(w) == fast[k][w] for w in ('ppid', 'uid', 'tty', 'start'))}; self.assertGreater(len(both), len(slow) * 0.8)
            wrong = [(k, slow[k][w], fast[k][w]) for k in both for w in ("ppid", "uid", "tty") if slow[k][w] != fast[k][w]]
            wrong += [(k, slow[k]["start"], fast[k]["start"]) for k in both if time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(float(fast[k]["start"]))).split() != [w.zfill(2) if w.isdigit() else w for w in slow[k]["start"].split()]]
            if not wrong: break
        self.assertEqual(wrong, []); self.assertEqual(fast[child]["command"], slow[child]["command"]); self.assertTrue(fast[child]["tty"].startswith("ttys")); self.assertIn("a  b", fast[child]["command"])
        self.assertIn("test_", terminals.processes([os.getpid()])[os.getpid()]["command"]); self.assertTrue(terminals.same(terminals.listed(), fast[child])); size = terminals.SIZE; terminals.SIZE = 640
        try: self.assertIsNone(terminals.listed()); self.assertIn(os.getpid(), terminals.processes())      # an answer it does not know: ps is asked instead
        finally: terminals.SIZE = size

    def test_matching(self):
        me, root = os.getuid(), str(self.data / "launch"); ok = "/bin/zsh -il %s/12-claude-2.command" % root
        def row(n, command, uid=me, tty="ttys090"): return {n: {"pid": n, "ppid": 1, "uid": uid, "tty": tty, "start": "s", "command": command}}
        found = lambda *a, **k: [s["agent"] for s in terminals.find(root, 12, row(*a, **k))]
        self.assertEqual(found(5, ok), ["claude-2"])
        for bad in (ok + " x", "vim %s/12-claude-2.command" % root, ok.replace("/12-", "/1-"), ok.replace("/12-", "/112-"), ok.replace("/launch/", "/launch/x/"), "/bin/zsh -il /tmp/12-claude-2.command", "/bin/zsh -il"): self.assertEqual(found(5, bad), [], bad)
        self.assertEqual((found(5, ok, uid=me + 1), found(5, ok, tty="??")), ([], []))
        s = terminals.find(root, 12, row(5, ok))[0]; self.assertTrue(terminals.same(row(5, ok), s))
        self.assertFalse(terminals.same(row(5, ok, tty="ttys091"), s)); self.assertFalse(terminals.same({}, s)); self.assertFalse(terminals.same({5: dict(row(5, ok)[5], start="later")}, s))

if __name__ == "__main__": unittest.main()
