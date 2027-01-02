"""Agents without windows: they start, survive the app, can be shown, and only the right ones end. Stand-ins for the agents, real terminals."""
import json, os, pty, re, select, shutil, signal, socket, sqlite3, struct, subprocess, sys, tempfile, time, unittest, fcntl, termios
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, until, settled, sweep, tried, wake, why, FAKE
import shell, terminals

class Hidden(B.Flow):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="h", dir="/tmp")); self.term = Path(self.tmp) / "term"; self.data = Path(self.tmp) / "data"; self.addCleanup(self.stop); h = B.home(self.tmp)
        subprocess.run([sys.executable, FAKE, "setup", str(self.term), str(self.data)], check=True, env=dict(os.environ, FAKE_HIDDEN="1")); (self.term / "note").write_text("#!/bin/sh\necho \"$1\" >> '%s/opened'\n" % self.tmp); (self.term / "note").chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k != "BOARD_NO_TERMINAL"}
        self.env.update(BOARD_PORT=str(B.PORT), BOARD_DATA=str(self.data), BOARD_NO_LOCAL_AGENTS="1", BOARD_HOME=h, HOME=h, ZDOTDIR=h, BOARD_SETTLE="1", BOARD_OPEN=str(self.term / "note"), BOARD_OSASCRIPT="/usr/bin/false", BOARD_CLOSE_WAIT="3,1"); self.boot()
    def tearDown(self): pass
    def stop(self):
        settled(); self.srv.kill(); self.srv.wait()
        sweep(self.tmp)      # their keepers end by themselves
        shutil.rmtree(self.tmp, ignore_errors=True)
    def new(self, *kinds, wait=True):
        d = Path(self.tmp) / ("P %d" % time.time_ns()); d.mkdir(); pid = post("/api/projects", path=str(d), agents=[{"kind": k} for k in kinds], director=0)["id"]
        if wait: self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"])
        return pid
    def up(self, pid): return all(a["state"] in ("listening", "working") and a["can"]["show"] for a in every()[pid]["agents"].values())
    def open(self, pid): return terminals.find(self.data / "launch", pid)
    def remove(self, pid): p = post("/api/act/removal-plan", project=pid); return p, tried(self.tmp, post("/api/act/remove", project=pid, close=True, token=p["token"]))
    def show(self, pid, agent, rows=33, cols=101):
        """Do what Terminal does with the script that Show opens. Returns the window's end of its terminal."""
        n = len(self.opened()); self.assertEqual(post("/api/act/show", project=pid, agent=agent), {"ok": True}); self.assertEqual(len(self.opened()), n + 1); child, fd = pty.fork()
        if not child: time.sleep(0.2); os.execv("/bin/zsh", ["-zsh", "-f", "-c", "'%s' ; exit" % self.opened()[-1]])
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0)); self.addCleanup(self.shut, child, fd); return child, fd
    def shut(self, child, fd):
        for do in (lambda: os.close(fd), lambda: os.kill(child, signal.SIGKILL), lambda: os.waitpid(child, 0)):
            try: do()
            except OSError: pass
    def opened(self): f = Path(self.tmp) / "opened"; return f.read_text().splitlines() if f.exists() else []
    def read(self, fd, want, seconds=8):
        got, end = b"", time.time() + seconds
        while want not in got and time.time() < end:
            if select.select([fd], [], [], 0.1)[0]:
                try: got += os.read(fd, 65536)
                except OSError: break
        return got

    def test_no_windows_and_only_its_own_end(self):
        one, two = self.new("claude", "codex"), self.new("codex", "claude"); a = every()[one]["agents"]["claude"]; self.assertEqual((a["hidden"], a["shown"], a["can"]["show"], a["can"]["use_window"]), (True, False, True, False)); self.assertEqual(self.opened(), [])
        self.assertEqual([s["hidden"] for s in self.open(one)], [True, True]); self.assertEqual(oct((self.data / "run").stat().st_mode & 0o777), "0o700"); other = self.open(two)
        p, r = self.remove(one); self.assertEqual((p["windows"], p["can"], [(x["action"], x["hidden"]) for x in p["agents"]]), (0, {"close": True, "remove": False}, [("close", True)] * 2)); self.assertTrue(r["removed"], why(r)); self.assertEqual([x["result"] for x in r["results"]], ["closed", "closed"])
        self.assertEqual((self.open(one), self.open(two)), ([], other)); self.assertTrue(until(lambda: not list((self.data / "run").glob("%d-*" % one)))); self.assertTrue(self.up(two))


    def test_one_that_leaves_late_does_not_take_the_next_ones_place(self):
        pid = self.new("claude", "codex"); s = next(s for s in self.open(pid) if s["agent"] == "claude"); keeper = terminals.processes()[s["pid"]]["ppid"]; at = self.data / ("run/%d-claude.sock" % pid); at.unlink(); at.write_text("the next one"); os.kill(s["pid"], signal.SIGHUP); self.assertTrue(until(lambda: not terminals.exists(keeper), 20)); self.assertEqual(at.read_text(), "the next one"); at.unlink()

    def test_agents_outlive_the_app(self):      # and the app finds them again
        pid = self.new("claude", "codex"); before = self.open(pid); self.srv.kill(); self.srv.wait(); time.sleep(0.5); self.assertEqual(self.open(pid), before); (self.data / "run/77-old.sock").touch(); self.boot()
        self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"]); self.assertEqual(self.open(pid), before); self.assertIn("Nothing to reconnect", post("/api/act/reopen", project=pid)["error"]); self.assertTrue(until(lambda: not (self.data / "run/77-old.sock").exists()))

    def test_gemini_never_works_in_a_turn_without_its_tools(self):
        """Its program lists the tools when a turn begins, and starts the board's server only then. That turn ends before the model is asked, and a second one begins."""
        at = lambda what: float((self.term / (what + "-gemini")).read_text()); lines = lambda name: (self.term / name).read_text().splitlines() if (self.term / name).exists() else []
        for n, late in enumerate((0, 3), 1):
            (self.term / "late-gemini").write_text(str(late)); (self.term / "thinks-gemini").unlink(missing_ok=True); pid = self.new("claude", "gemini"); self.assertTrue(until((self.term / "thinks-gemini").exists, 20), every()[pid]["agents"]["gemini"])
            self.assertGreater(at("thinks"), at("tools") + 0.8); self.assertEqual((len(lines("early")), lines("begins-gemini")), (n, ["continue"] * n)); self.assertIn("goes on by itself", lines("early")[-1]); self.assertTrue(until(lambda: every()[pid]["agents"]["gemini"]["state"] == "listening", 10))
        think = lambda pid, n: json.loads(subprocess.run(json.loads((self.data / ("launch/%d-gemini/.agents/hooks.json" % pid)).read_text())["board"]["PreInvocation"][0]["command"], shell=True, input=json.dumps({"conversationId": "c", "rootConversationId": "c", "invocationNum": n}), capture_output=True, text=True).stdout)
        self.assertEqual((think(pid, 0), think(pid, 1)), ({}, {})); self.srv.kill(); self.srv.wait(); self.boot(); self.assertEqual(think(pid, 0), {})      # only the first turn after a start, not after the app was opened again
        (self.term / "late-gemini").write_text("60"); two = self.new("claude", "gemini", wait=False); self.assertTrue(until(lambda: len(lines("early")) == 3, 20)); time.sleep(3); self.assertEqual(lines("begins-gemini"), ["continue"] * 2)      # nothing is typed while the tools are missing

    def test_one_without_the_boards_tools_says_so(self):
        (self.term / "blind-gemini").touch(); pid = self.new("claude", "gemini"); card = lambda: (lambda a: (a["state"], a["detail"]))(every()[pid]["agents"]["gemini"]); url = "http://127.0.0.1:%d/api/" % B.PORT
        curl = lambda tool: json.loads(subprocess.run(["/usr/bin/curl", "-q", "-s", "-m", "10", "-X", "POST", "-H", "X-Board: 1", "-H", "Content-Type: application/json", "--data-binary", json.dumps({"project": pid, "agent": "gemini", "args": {"message": "Hello"}}), url + "agent/" + tool], capture_output=True, text=True).stdout)
        self.assertEqual(card()[0], "working"); n = len(every()[pid]["messages"])
        for tool in ("tell_owner", "beat", "done", "wait"): self.assertIn("only from its own tools", curl(tool)["error"])
        self.assertEqual(len(every()[pid]["messages"]), n); self.assertEqual(card()[0], "idle"); self.assertIn("doesn't see the board's tools. Click Show, then type continue", card()[1])
        stop = lambda: post("/api/hook/stop?project=%d&agent=gemini" % pid, terminationReason="NO_TOOL_CALL"); self.assertIn("If you don't have the board tools, say so and stop", stop()["reason"]); self.assertEqual(stop(), {}); self.assertEqual(card()[0], "idle")
        post("/api/agent/status", project=pid, agent="gemini", args={}); self.assertNotIn("tools", card()[1]); self.assertEqual(card()[0], "working")      # its tools are there after all

    def test_claude_and_gemini_are_handed_what_the_owner_wrote(self):
        """Through the very commands that their tools run after a step and before a thought."""
        pid = self.new("claude", "gemini"); launch = self.data / "launch"; [wake(self.data, pid, a) for a in ("claude", "gemini")]; self.assertTrue(until(lambda: all(a["state"] == "working" for a in every()[pid]["agents"].values())))
        run = lambda command, **d: json.loads(subprocess.run(command, shell=True, input=json.dumps(d), capture_output=True, text=True, timeout=20).stdout); step = lambda **d: run(json.loads((launch / ("%d-claude-settings.json" % pid)).read_text())["hooks"]["PostToolUse"][0]["hooks"][0]["command"], hook_event_name="PostToolUse", tool_name="Bash", **d)
        think = lambda n: run(json.loads((launch / ("%d-gemini" % pid) / ".agents/hooks.json").read_text())["board"]["PreInvocation"][0]["command"], invocationNum=n, conversationId="c", rootConversationId="c"); self.assertEqual((step(), think(1)), ({}, {})); [post("/api/act/note", project=pid, to=a, body="Für %s: how “far” are you?\n2 lines" % a) for a in ("claude", "gemini")]
        self.assertEqual(step(agent_id="helper"), {}); self.assertIn("Owner: Für claude: how “far” are you?\n2 lines", step()["hookSpecificOutput"]["additionalContext"]); self.assertIn("Owner: Für gemini: how", think(2)["injectSteps"][0]["userMessage"]); self.assertEqual((step(), think(3)), ({}, {}))
        ask = lambda **d: post("/api/hook/notes?project=%d&agent=claude" % pid, **d); self.assertEqual(ask(), {"waiting": False}); post("/api/act/note", project=pid, to="claude", body="Third"); self.assertEqual(ask(), {"waiting": True}); self.assertIn("Owner: Third", ask(take=True)["text"]); self.assertEqual(ask(take=True), {"text": ""})      # as Grok's go-between asks
        self.assertEqual([m["reply"]["state"] for m in every()[pid]["messages"] if m["kind"] == "note"], ["read"] * 3)

    def test_codex_is_told_that_the_owner_wrote(self):
        """In its hidden terminal, while it works, and only where one types to it. A question that is on the screen gets no key at all."""
        (self.term / "box-codex").touch(); ask, keys = self.term / "asks-codex", self.term / "keys-codex"; pid = self.new("claude", "codex"); typed = self.term / "typed-codex"; said = lambda: typed.read_text() if typed.exists() else ""; state = lambda: every()[pid]["messages"][-1]["reply"]["state"]
        ask.write_text("Model limits reached. Go on with a smaller model?\n› Yes, switch\n  No\n"); mode = lambda: every()[pid]["agents"]["codex"]["state"]
        wake(self.data, pid, "codex"); self.assertTrue(until(lambda: mode() == "working"), mode())      # its call to the board has come back, and it works
        post("/api/act/note", project=pid, to="codex", body="How far are you?"); num = every()[pid]["messages"][-1]["id"]; time.sleep(3); self.assertEqual((said(), keys.read_bytes()), ("", b"")); ask.unlink()
        self.assertTrue(until(lambda: "(M%d)" % num in said())); self.assertRegex(said(), r"^The owner wrote to you on the board \(M%d\)\. .*just go on\.\n$" % num); self.assertNotIn("How far", said()); time.sleep(1.5); self.assertEqual((said().count("\n"), state()), (1, "waiting"))

    def test_picking_up_a_conversation(self):
        read = lambda what, a: (self.term / ("%s-%s" % (what, a))).read_text(); started = lambda a: json.loads(read("args", a).splitlines()[-1]); can = lambda pid: {i: (a["can"]["pick_up"], a["why"].get("pick_up", "")) for i, a in every()[pid]["agents"].items()}; kinds = ("claude", "codex", "gemini")
        pid = self.new(*kinds); self.assertTrue(until(lambda: all(c for c, _ in can(pid).values())), can(pid)); talk = {a: read("talk", a) for a in kinds}; self.assertFalse(any(t in json.dumps(B.everything()) for t in talk.values()))
        def quit(): self.assertEqual(post("/api/end-all"), {"stuck": []}); self.srv.kill(); self.srv.wait(); self.boot(); self.assertTrue(until(lambda: every()[pid]["can"]["restore"]))
        def back(says): self.assertTrue(until(lambda: self.up(pid) and all(len(read("args", a).splitlines()) == says for a in kinds), 20), every()[pid]["agents"])
        quit(); self.assertIn("Choose pick_up or fresh", post("/api/act/reopen", project=pid, conversation="latest")["error"]); self.assertEqual(self.open(pid), []); seen = [{"project": pid, "agent": a, "pick_up": True} for a in kinds]
        for wrong in (seen[:2], seen + [{"project": pid, "agent": "x", "pick_up": True}], seen[:2] + [dict(seen[2], pick_up=False)]):      # not what the owner saw
            for path in ("/api/act/reopen", "/api/restore-all"): self.assertIn("changed, so nothing was started", post(path, project=pid, conversation="pick_up", seen=wrong)["error"])
        self.assertIn("List each agent", post("/api/act/reopen", project=pid, seen=["claude"])["error"]); self.assertEqual(self.open(pid), []); self.assertEqual(post("/api/act/reopen", project=pid, conversation="pick_up", seen=seen), {"ok": True}); back(2)
        for a in kinds:      # the very same one, by its id, with a few words instead of the whole introduction
            args = started(a); self.assertIn(talk[a], args); self.assertIn("You are back on the board as %s, id %s" % (a.capitalize(), a), args[-1] if a != "claude" else args[2]); self.assertFalse({"--continue", "-c" if a != "codex" else "--continue", "--last"} & set(args)); self.assertEqual(read("talk", a), talk[a])
        self.assertEqual(started("claude")[:2], ["--resume", talk["claude"]]); self.assertEqual((started("codex")[0], started("codex")[-2]), ("resume", talk["codex"]))
        quit(); self.assertEqual(post("/api/restore-all")["restored"], 3); back(3); self.assertTrue(until(lambda: all(c for c, _ in can(pid).values())))      # no choice: fresh
        for a in kinds: self.assertNotEqual(read("talk", a), talk[a]); self.assertIn("Read AGENTS.md in this folder first", " ".join(started(a))); self.assertNotIn(talk[a], started(a))
        quit(); new = {a: read("talk", a) for a in kinds}; [(self.term / ("lost-" + a)).touch() for a in kinds]; self.assertEqual(post("/api/restore-all", conversation="pick_up")["restored"], 3); self.assertTrue(until(lambda: self.up(pid) and all(read("talk", a) != new[a] for a in kinds) and all(c for c, _ in can(pid).values()), 20), every()[pid]["agents"])
        said = [m["body"] for m in every()[pid]["messages"] if "could not open its earlier conversation, so it started fresh" in m["body"]]; self.assertEqual(sorted(said), ["%s could not open its earlier conversation, so it started fresh." % a.capitalize() for a in kinds])
        self.assertEqual([len(read("args", a).splitlines()) for a in kinds], [5, 5, 4]); self.assertEqual(len(self.open(pid)), 3)      # once, in the same terminal
        quit(); (self.term / (read("talk", "claude") + ".jsonl")).unlink(); self.assertEqual(can(pid)["claude"], (False, "Its earlier conversation is no longer on this Mac.")); [(self.term / ("lost-" + a)).unlink() for a in kinds]
        self.assertEqual(post("/api/act/reopen", project=pid, agent="codex", conversation="pick_up"), {"ok": True}); self.assertTrue(until(lambda: every()[pid]["agents"]["codex"]["state"] == "listening")); self.assertEqual(started("codex")[0], "resume"); self.assertEqual(every()[pid]["agents"]["gemini"]["state"], "offline")

    def test_only_its_own_tool_names_a_conversation(self):
        pid = self.new("claude", "codex"); self.assertTrue(until(lambda: all(a["can"]["pick_up"] for a in every()[pid]["agents"].values()))); hook = lambda kind, agent, **d: post("/api/hook/%s?project=%d&agent=%s" % (kind, pid, agent), **d); one = "01234567-89ab-cdef-0123-456789abcdef"
        def kept(agent): db = sqlite3.connect(self.data / "board.db"); r = db.execute("SELECT conversation FROM agents WHERE project=? AND id=?", (pid, agent)).fetchone()[0]; db.close(); return json.loads(r)["id"]
        was = kept("claude"), kept("codex"); hook("seen", "claude", session_id="--continue"); hook("seen", "claude", session_id=one + " x"); hook("clear", "claude", session_id=one, agent_id="helper"); self.assertEqual(hook("not-resumed", "claude"), {}); hook("turn-ended", "codex", **{"thread-id": one}); self.assertEqual((kept("claude"), kept("codex")), was)
        hook("seen", "claude", session_id=one); self.assertEqual(kept("claude"), one)      # after /clear it is in another one
        post("/api/act/add-agent", project=pid, kind="codex", director="codex"); self.assertTrue(until(lambda: self.up(pid))); post("/api/act/remove-agent", project=pid, agent="claude", director=None); db = sqlite3.connect(self.data / "board.db"); self.assertIsNone(db.execute("SELECT conversation FROM agents WHERE project=? AND id='claude'", (pid,)).fetchone()[0]); db.close()

    def test_one_look_that_finds_nothing_proves_nothing(self):
        """While its keeper answers, an agent is not gone. And one that nobody can see any more is asked again."""
        import hidden, unittest.mock as mock; h = hidden.Hidden(self.data, B.PORT, None, lambda *a: None, lambda *a: None, lambda *a: None); k = mock.Mock(over=False, expected=False); h.links[(5, "claude")] = k; session = {"pid": 1, "hidden": True, "agent": "claude"}; looks = [[], [session]]
        with mock.patch.object(hidden.terminals, "find", lambda *a: looks.pop(0)), mock.patch.object(hidden.terminals, "close", return_value=[{"result": "closed"}]) as close: self.assertTrue(h.finish(5, "claude")); close.assert_called_once()
        k.over = True
        with mock.patch.object(hidden.terminals, "find", lambda *a: []), mock.patch.object(hidden.terminals, "close") as close: self.assertTrue(h.finish(5, "claude")); close.assert_not_called()
        (self.data / "run").mkdir(exist_ok=True); (self.data / "run/6-codex.sock").touch(); said = [False, True]
        with mock.patch.object(h, "connect", return_value=True), mock.patch.object(h, "finish", lambda *a: said.pop(0)): [t.join(10) for t in h.find_again(lambda *a: False)]
        self.assertEqual(said, [])

    def test_a_slow_keeper_is_not_lost(self):
        import hidden, threading; run = self.data / "run"; run.mkdir(exist_ok=True); (run / "78-old.sock").touch(); s = socket.socket(socket.AF_UNIX); s.bind(str(run / "77-claude.sock")); s.listen(8); self.addCleanup(s.close); found = threading.Event(); hello = threading.Event()
        def keeper():      # answers nobody at first
            while True:
                try: c, _ = s.accept()
                except OSError: return
                if hello.is_set(): c.sendall(b'{"child": 1, "shown": false}\n'); self.kept = c
                else: c.close()
        threading.Thread(target=keeper, daemon=True).start(); h = hidden.Hidden(self.data, B.PORT, None, found.set, lambda *a: None, lambda *a: None); h.find_again(lambda *a: True)
        self.assertTrue(until(lambda: not (run / "78-old.sock").exists())); time.sleep(3); self.assertTrue((run / "77-claude.sock").exists()); hello.set(); self.assertTrue(found.wait(8)); self.assertTrue(h.link(77, "claude"))

    def test_a_window_outlives_the_app(self):
        pid = self.new("claude", "codex"); child, fd = self.show(pid, "claude"); self.assertIn(b"I am claude", self.read(fd, b"I am claude")); self.srv.kill(); self.srv.wait(); os.write(fd, b"still here\r"); self.assertIn(b"You said still here", self.read(fd, b"You said still here")); self.boot(); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["shown"]))      # a window stays, too
        said = []; t = B.threading.Thread(target=lambda: said.append(self.read(fd, b"It has ended", 20))); t.start(); p, r = self.remove(pid); t.join(); self.assertEqual(p["windows"], 1); self.assertEqual([(x["id"], x["result"]) for x in r["results"]], [("claude", "window_left"), ("codex", "closed")], why(r)); self.assertTrue(r["removed"], why(r)); self.assertIn(b"It has ended", said[0])

    def test_quitting_ends_them_all(self):
        one, two = self.new("claude", "codex"), self.new("codex", "claude"); (self.term / "screen-codex").write_text("x"); c = B.Agent(one, "claude"); self.addCleanup(lambda: (c.p.kill(), c.p.wait(), c.p.stdout.close(), c.p.stdin.close()))
        c.do("status"); r = post("/api/act/todo", project=one, title="Sync notes", owner="claude"); db = sqlite3.connect(self.data / "board.db"); db.execute("UPDATE todos SET status='doing'"); db.commit(); db.close()
        other = subprocess.Popen(["/bin/sleep", "60"]); self.addCleanup(lambda: (other.kill(), other.wait())); child, fd = self.show(two, "claude"); self.assertIn(b"I am claude", self.read(fd, b"I am claude", 20)); self.assertTrue(until(lambda: every()[two]["agents"]["claude"]["shown"]))
        p = post("/api/quit-plan"); self.assertEqual(p["count"], 4); self.assertIn("end 4 agents?", p["title"]); self.assertIn("Claude and Codex in P ", p["text"]); self.assertRegex(p["text"], r"Claude in P \d+ is working on #1, Sync notes\."); self.assertIn("may be half done", p["text"]); self.assertIn("Reconnect all agents", p["text"])
        c.p.kill(); said = []; t = B.threading.Thread(target=lambda: said.append(self.read(fd, b"It has ended", 20))); t.start(); r = post("/api/end-all"); t.join(); self.assertEqual((self.open(one), self.open(two)), ([], []), r); self.assertEqual(r, {"stuck": []}); self.assertIsNone(other.poll()); self.assertIn(b"It has ended", said[0]); self.assertEqual(post("/api/quit-plan")["count"], 0)
        s = every()[one]; self.assertEqual({a["state"] for a in s["agents"].values()}, {"offline"}); self.assertEqual(s["todos"][0]["status"], "open"); self.assertIn("may be half done", s["messages"][-1]["body"])
        # after opening again nothing starts, and there is nothing to wait for
        self.srv.kill(); self.srv.wait(); self.env["BOARD_SETTLE"] = "30"; self.boot(); time.sleep(1); self.assertEqual((self.open(one), self.open(two)), ([], [])); self.assertTrue(all(p["can"]["restore"] for p in every().values())); self.assertEqual(post("/api/act/reopen", project=one, agent="claude"), {"ok": True})
        self.assertTrue(until(lambda: len(self.open(one)) == 1)); self.assertTrue(until(lambda: every()[one]["agents"]["claude"]["can"]["show"])); self.assertEqual(post("/api/restore-all")["restored"], 3); self.assertTrue(until(lambda: self.up(one) and self.up(two)))

    def test_quitting_names_who_stays(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); r = post("/api/end-all"); self.assertEqual(len(r["stuck"]), 1); self.assertIn("Codex in P ", r["stuck"][0]); self.assertIn("still running", r["stuck"][0])
        s = every()[pid]["agents"]; self.assertEqual((s["claude"]["state"], s["codex"]["state"] in ("listening", "working")), ("offline", True)); self.assertEqual(post("/api/act/reopen", project=pid), {"ok": True})      # Cancel: the board goes on

    def test_quitting_catches_one_that_is_opening(self):
        pid = self.new("claude", "codex", wait=False); r = post("/api/end-all"); self.assertEqual(r["stuck"], []); time.sleep(2); self.assertEqual(self.open(pid), [])

    def test_a_copy_of_the_shell_is_no_second_session(self):
        """For each $(...) and each command zsh makes a copy of itself, which macOS lists with the same command until it runs something else.
        It was taken for an agent with a window, so quitting while an agent opened asked Terminal and warned that it was still running."""
        home = Path(self.env["BOARD_HOME"]); (home / ".zshrc").write_text(": $(zmodload zsh/zselect; : > '%s/copy'; zselect -t 400)\n" % self.tmp)      # a login setup that takes 4 seconds in a copy
        pid = self.new("claude", "codex", wait=False); self.assertTrue(until((Path(self.tmp) / "copy").exists)); self.assertTrue(until(lambda: len({s["agent"] for s in self.open(pid)}) == 2))
        procs = terminals.processes(); shells = {s["pid"] for s in self.open(pid)}; self.assertTrue(any(p["ppid"] in shells and p["command"] == procs[p["ppid"]]["command"] for p in procs.values() if p["ppid"] in procs), "no copy to be seen")
        self.assertEqual([(s["agent"], s["hidden"]) for s in self.open(pid)], [("claude", True), ("codex", True)]); self.assertEqual(post("/api/end-all"), {"stuck": []}); self.assertEqual(self.open(pid), [])
        run = str(self.data / "run"); row = lambda pid, ppid: {"pid": pid, "ppid": ppid, "uid": os.getuid(), "tty": "ttys900", "start": "1.0", "command": "/bin/zsh -f %s/show-1-claude.command" % run}      # and the same for a window onto one
        self.assertEqual([v["pid"] for v in terminals.viewers(run, 1, {n: row(n, up) for n, up in ((50, 1), (51, 50), (52, 51))})], [50])

    def test_off_the_board_keeps_no_agents(self):
        pid = self.new("claude", "codex"); self.srv.kill(); self.srv.wait(); import sqlite3; db = sqlite3.connect(self.data / "board.db"); db.execute("UPDATE projects SET archived=1"); db.commit(); db.close(); self.boot(); self.assertTrue(until(lambda: not self.open(pid)))

    def test_a_test_home_never_meets_the_real_tools(self):
        import hidden; old = dict(os.environ); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old))); os.environ["BOARD_HOME"] = self.env["BOARD_HOME"]; env = hidden.environment(); self.assertEqual((env["HOME"], env["ZDOTDIR"], env["PATH"]), (self.env["BOARD_HOME"],) * 2 + ("/usr/bin:/bin:/usr/sbin:/sbin",))
        pid = self.new("claude", "codex")
        for f in (self.data / "launch").glob("*.command"): self.assertNotIn(shell.PATHS, f.read_text())      # only the PATH: Python itself may well come from one of those folders
        for tool in ("claude", "codex", "agy"): self.assertNotIn("/", subprocess.run(["/bin/zsh", "-ilc", shell.prepare() + "; command -v " + tool], env=env, capture_output=True, text=True).stdout.replace(self.env["BOARD_HOME"], ""). replace("/.local/bin/" + tool, ""), tool)      # macOS's login setup would find them
        # and what the keeper ignores, the agent does not
        self.assertEqual((self.term / "hangs-up-claude").read_text(), "yes")

    def test_show(self):
        pid = self.new("claude", "codex"); mine = self.open(pid); child, fd = self.show(pid, "claude"); self.assertIn(b"I am claude", self.read(fd, b"I am claude")); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["shown"])); self.assertFalse(every()[pid]["agents"]["codex"]["shown"])
        os.write(fd, b"hello\r"); self.assertIn(b"You said hello", self.read(fd, b"You said hello")); self.assertTrue(until(lambda: (self.term / "typed-claude").exists())); self.assertEqual((self.term / "typed-claude").read_text(), "hello 101x33\n")
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 20, 70, 0, 0)); time.sleep(0.4); os.write(fd, b"smaller\r"); self.read(fd, b"You said smaller"); self.assertIn("smaller 70x20", (self.term / "typed-claude").read_text())
        n = len(self.opened()); self.assertEqual(post("/api/act/show", project=pid, agent="claude"), {"ok": True}); self.assertEqual(len(self.opened()), n)      # it is open already, so no second one
        os.close(fd); self.assertTrue(until(lambda: not every()[pid]["agents"]["claude"]["shown"])); self.assertEqual(self.open(pid), mine); self.assertTrue(self.up(pid))      # closing it leaves the agent alone
        child, fd = self.show(pid, "claude"); self.assertIn(b"You said smaller", self.read(fd, b"You said smaller")); self.assertIn("is not", post("/api/act/show", project=pid, agent="ghost")["error"].lower() + " is not")

    def test_a_view_closed_by_force_leaves_the_agent_running(self):
        """Terminal asks whether to end what runs in the window. Terminate there ends only the view."""
        import hidden
        pid = self.new("claude", "codex")
        mine = self.open(pid)
        starts = (self.term / "args-claude").read_text()

        def reopen(want):
            # Keep the same rows so a resize cannot crop the pending line from the saved screen.
            child, fd = self.show(pid, "claude", hidden.ROWS, hidden.COLS)
            self.assertIn(want, self.read(fd, want))
            self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["shown"]))
            return child, fd

        pending = b""
        for fragment, force in [(b"half a li", [signal.SIGHUP]),
                                (b"ne of", [signal.SIGHUP, signal.SIGKILL]),
                                (b" input", [signal.SIGKILL])]:
            child, fd = reopen(pending or b"I am claude")
            view = terminals.viewers(self.data / "run", pid)
            self.assertEqual(len(view), 1)
            # A write can finish before the viewer forwards the keys. With local echo
            # off, the new fragment must have come back through the keeper.
            self.assertFalse(termios.tcgetattr(fd)[3] & termios.ECHO)
            self.assertEqual(os.write(fd, fragment), len(fragment))
            self.assertIn(fragment, self.read(fd, fragment))
            pending += fragment
            family = [child] + terminals.below(terminals.processes(), child)
            self.assertIn(view[0]["pid"], family)
            for sig in force:
                terminals.signal_all([{"pid": k} for k in family], sig)
            self.shut(child, fd)
            self.assertTrue(until(lambda: not every()[pid]["agents"]["claude"]["shown"]))
            self.assertEqual(self.open(pid), mine)
            self.assertTrue(self.up(pid), every()[pid]["agents"])

        # Reopen even after the last SIGKILL. The original agent must receive the line exactly once.
        _, fd = reopen(pending)
        os.write(fd, b"\r")
        self.assertIn(b"You said " + pending, self.read(fd, b"You said " + pending))
        self.assertEqual((self.term / "typed-claude").read_text(), f"half a line of input {hidden.COLS}x{hidden.ROWS}\n")
        self.assertEqual(self.open(pid), mine)
        self.assertEqual((self.term / "args-claude").read_text(), starts)

    # ---------- an agent in a Terminal window of its own ----------
    def in_windows(self, *kinds):
        """A project whose agents could not start hidden, so the owner chose Start in Terminal for each. The stand-in for Terminal really runs them."""
        self.srv.kill(); self.srv.wait(); self.env.update(BOARD_OPEN=str(self.term / "open"), BOARD_OSASCRIPT=str(self.term / "osascript")); self.boot(); good = self.config(claude_command="no-such-tool", codex_command="no-such-tool")
        pid = self.new(*kinds, wait=False); self.assertTrue(until(lambda: all(a["state"] == "failed" for a in every()[pid]["agents"].values()))); (self.data / "config.json").write_text(good)
        for a in every()[pid]["agents"]: self.assertEqual(post("/api/act/use-window", project=pid, agent=a), {"ok": True})
        self.assertTrue(until(lambda: all(self.on(pid, a) and x["can"]["pick_up"] for a, x in every()[pid]["agents"].items())), every()[pid]["agents"]); self.assertEqual({(s["agent"], s["hidden"], s["use"]) for s in self.open(pid)}, {(a, False, "agent") for a in every()[pid]["agents"]}); time.sleep(1.5); return pid
    def config(self, **new): f = self.data / "config.json"; was = f.read_text(); f.write_text(json.dumps(dict(json.loads(was), **new))); return was
    def on(self, pid, a): return every()[pid]["agents"][a]["state"] in ("listening", "working")
    def starts(self, a): return [json.loads(x) for x in (self.term / ("args-" + a)).read_text().splitlines()]
    def shut_window(self, pid, a): subprocess.run([sys.executable, FAKE, "shut", str(self.term), "%d-%s" % (pid, a)], check=True)

    def test_a_closed_window_never_ends_its_agent(self):
        pid = self.in_windows("claude", "codex"); talk = {a: (self.term / ("talk-" + a)).read_text() for a in ("claude", "codex")}; card = lambda a: every()[pid]["agents"][a]
        for a in ("claude", "codex"):
            self.assertFalse(card(a)["hidden"]); self.shut_window(pid, a); self.assertTrue(until(lambda: card(a)["hidden"] and card(a)["can"]["show"] and self.on(pid, a)), card(a)); self.assertEqual(len(self.starts(a)), 2); self.assertIn(talk[a], self.starts(a)[-1])      # with its conversation
        self.assertEqual([(s["agent"], s["hidden"]) for s in self.open(pid)], [("claude", True), ("codex", True)]); said = [m["body"] for m in every()[pid]["messages"] if "Terminal window" in m["body"]]; self.assertEqual(said, ["The Terminal window of %s was closed. %s is opened again without a window." % (n, n) for n in ("Claude", "Codex")])
        # it ends soon after: that is said, and it is not tried again and again
        (self.term / "quit-codex").touch(); self.assertTrue(until(lambda: card("codex")["state"] == "offline" and "ended soon after" in card("codex")["detail"]), card("codex")); self.assertTrue(card("codex")["detail"].startswith("Its Terminal window was closed. ")); (self.term / "quit-codex").unlink(); time.sleep(4); self.assertEqual(len(self.starts("codex")), 2); self.assertEqual(card("codex")["state"], "offline")
        self.assertEqual(post("/api/act/reopen", project=pid, agent="codex"), {"ok": True}); self.assertTrue(until(lambda: self.on(pid, "codex"))); self.assertTrue(card("codex")["hidden"]); self.assertNotIn("closed", card("codex")["detail"])

    def test_a_closed_window_and_no_way_back(self):
        pid = self.in_windows("claude", "codex"); (self.term / "gone").write_text("#!/bin/sh\nexit 1\n"); (self.term / "gone").chmod(0o755); self.config(claude_command="no-such-tool", codex_command=str(self.term / "gone")); card = lambda a: every()[pid]["agents"][a]
        for a, why in (("claude", "the Claude command was not found"), ("codex", "Codex closed before it reached the board")):
            self.shut_window(pid, a); self.assertTrue(until(lambda: card(a)["state"] == "failed"), card(a)); self.assertTrue(card(a)["detail"].startswith("Its Terminal window was closed. It could not start: " + why), card(a)["detail"]); self.assertTrue(card(a)["can"]["use_window"])
        time.sleep(4); self.assertEqual((len(self.starts("claude")), len(self.starts("codex"))), (1, 1)); self.assertEqual(sum("opened again without" in m["body"] for m in every()[pid]["messages"]), 2); self.assertEqual({card(a)["state"] for a in ("claude", "codex")}, {"failed"})

    def test_one_that_leaves_by_itself_is_not_brought_back(self):
        pid = self.in_windows("claude", "codex"); (self.term / "quit-codex").touch(); self.assertTrue(until(lambda: next(s["use"] for s in self.open(pid) if s["agent"] == "codex") == "idle")); (self.term / "quit-codex").unlink(); time.sleep(3)
        self.shut_window(pid, "codex"); time.sleep(4); a = every()[pid]["agents"]["codex"]; self.assertEqual((a["state"], a["detail"], len(self.starts("codex"))), ("offline", "Not connected", 1))
        self.assertEqual(post("/api/act/reopen", project=pid, agent="codex"), {"ok": True}); self.assertTrue(until(lambda: self.on(pid, "codex") and every()[pid]["agents"]["codex"]["can"]["show"])); self.assertTrue(every()[pid]["agents"]["codex"]["hidden"])      # Start in Terminal was for that one time

    def test_ended_by_the_app_is_no_closed_window(self):
        """A pause, a limit, taking it off the team, and quitting end it, too. Only the next start brings it back, and that one is hidden."""
        pid = self.in_windows("claude", "codex", "codex"); card = lambda a: every()[pid]["agents"][a]; count = lambda: tuple(len(self.starts(a)) for a in ("claude", "codex", "codex-2")); said = lambda: [m["body"] for m in every()[pid]["messages"] if "Terminal window" in m["body"]]
        self.assertEqual(post("/api/act/remove-agent", project=pid, agent="codex-2"), {"ok": True})
        post("/api/hook/failed?project=%d&agent=claude" % pid, error_type="billing_error", error="billing_error"); self.assertTrue(until(lambda: card("claude")["state"] == "limit"), card("claude")); self.assertTrue(until(lambda: not any(s["agent"] == "claude" for s in self.open(pid)))); time.sleep(3); self.assertEqual((card("claude")["state"], count(), said()), ("limit", (1, 1, 1), []))
        post("/api/act/stop", project=pid, on=True); self.assertTrue(until(lambda: card("codex")["state"] == "paused" and not any(s["agent"] == "codex" for s in self.open(pid)))); time.sleep(3); self.assertEqual((count(), said()), ((1, 1, 1), []))
        post("/api/act/stop", project=pid, on=False, conversation="pick_up"); self.assertTrue(until(lambda: self.on(pid, "codex"))); self.assertTrue(card("codex")["hidden"]); self.assertEqual(self.starts("codex")[-1][0], "resume")
        two = self.in_windows("claude", "codex"); n = count(); self.assertEqual(post("/api/end-all"), {"stuck": []}); time.sleep(3); self.assertEqual((count(), self.open(two)), (n, [])); self.assertEqual({(a["state"], a["detail"]) for a in every()[two]["agents"].values()}, {("offline", "Not connected")})
        self.assertEqual(post("/api/act/reopen", project=two), {"ok": True}); self.assertTrue(until(lambda: self.up(two))); self.assertEqual([s["hidden"] for s in self.open(two)], [True, True])

    def test_a_window_from_an_earlier_version(self):
        """Before, one failed start was enough for an ordinary window at every later start."""
        pid = self.new("claude", "codex"); self.assertEqual(post("/api/end-all"), {"stuck": []}); self.srv.kill(); self.srv.wait(); db = sqlite3.connect(self.data / "board.db"); db.execute("UPDATE agents SET own_window=1"); db.commit(); db.close(); self.boot(); self.assertTrue(until(lambda: every()[pid]["can"]["restore"]))
        self.assertEqual(post("/api/act/reopen", project=pid, conversation="pick_up"), {"ok": True}); self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"]); self.assertEqual(self.opened(), []); self.assertTrue(all(a["hidden"] for a in every()[pid]["agents"].values()))

    def test_nobody_else_gets_in(self):
        pid = self.new("claude", "codex"); path = str(self.data / "run" / ("%d-claude.sock" % pid)); key = {"do": "type", "id": "1", "keys": "stolen\r", "while": []}
        def attempt(*lines):
            s = socket.socket(socket.AF_UNIX); s.settimeout(3); s.connect(path)
            try:
                for l in lines: s.sendall(json.dumps(l).encode() + b"\n")
                s.sendall(b"k" + struct.pack(">I", 7) + b"stolen\r"); return s.recv(100)
            except OSError: return b""
            finally: s.close()
        self.assertEqual(attempt({"as": "app"}, key), b""); self.assertEqual(attempt(key), b""); self.assertEqual(attempt({"as": "view", "ticket": "x", "rows": 20, "cols": 80}), b"")
        # with the ticket from the script, but not from the window the app opened
        post("/api/act/show", project=pid, agent="claude"); ticket = re.search(r"\b[0-9a-f]{48}\b", Path(self.opened()[-1]).read_text())[0]; self.assertEqual(attempt({"as": "view", "ticket": ticket, "rows": 20, "cols": 80}), b"")
        child, fd = pty.fork()      # the real script again: its ticket is used up now
        if not child: os.execv("/bin/zsh", ["-zsh", "-f", "-c", "'%s' ; exit" % self.opened()[-1]])
        self.addCleanup(self.shut, child, fd); self.assertIn(b"not let in", self.read(fd, b"not let in")); time.sleep(0.3); self.assertFalse((self.term / "typed-claude").exists()); self.assertTrue(self.up(pid))
        # from inside an agent's own terminal, with a fresh ticket and the right script
        post("/api/act/show", project=pid, agent="claude"); (self.term / "run-codex").write_text(self.opened()[-1]); self.assertTrue(until(lambda: (self.term / "ran-codex").exists())); self.assertIn("not let in", (self.term / "ran-codex").read_text()); self.assertFalse(every()[pid]["agents"]["claude"]["shown"])

    def test_one_that_cannot_start(self):
        cfg = json.loads((self.data / "config.json").read_text()); (self.data / "config.json").write_text(json.dumps(dict(cfg, claude_command="no-such-tool", codex_command=str(self.term / "gone")))); (self.term / "gone").write_text("#!/bin/sh\nexit 1\n"); (self.term / "gone").chmod(0o755)
        pid = self.new("claude", "codex", wait=False); self.assertTrue(until(lambda: all(a["state"] == "failed" for a in every()[pid]["agents"].values()))); a = every()[pid]["agents"]; self.assertIn("the Claude command was not found", a["claude"]["detail"]); self.assertIn("Codex closed before it reached the board", a["codex"]["detail"])
        self.assertEqual((a["codex"]["attention"], a["codex"]["can"]["use_window"], a["codex"]["can"]["show"], a["codex"]["can"]["reopen"]), (True, True, False, False)); (self.data / "config.json").write_text(json.dumps(cfg)); self.assertEqual(post("/api/act/use-window", project=pid, agent="codex"), {"ok": True})
        self.assertEqual(len(self.opened()), 1); a = every()[pid]["agents"]["codex"]; self.assertEqual((a["state"], a["hidden"]), ("starting", False)); self.assertIn("/bin/zsh -il\n", Path(self.opened()[0]).read_text()); self.assertIn("not waiting for that", post("/api/act/use-window", project=pid, agent="codex")["error"])
        self.assertEqual(post("/api/act/reopen", project=pid), {"ok": True}); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] == "listening" or every()[pid]["agents"]["claude"]["state"] == "working"))      # Restore tries hidden again

    def test_leaving_removing_and_not_ending(self):
        pid = self.new("claude", "codex", "codex"); (self.term / "quit-codex").touch(); self.assertTrue(until(lambda: every()[pid]["agents"]["codex"]["state"] == "offline")); self.assertTrue(until(lambda: [s["agent"] for s in self.open(pid)] == ["claude", "codex-2"]), self.open(pid)); (self.term / "quit-codex").unlink()      # its shell ends a moment after it
        self.assertEqual(post("/api/act/reopen", project=pid, agent="codex"), {"ok": True}); self.assertTrue(until(lambda: self.up(pid))); self.assertEqual(len(self.open(pid)), 3)
        self.assertEqual(post("/api/act/remove-agent", project=pid, agent="codex-2"), {"ok": True}); self.assertTrue(until(lambda: [s["agent"] for s in self.open(pid)] == ["claude", "codex"])); self.assertNotIn("codex-2", every()[pid]["agents"])
        (self.term / "stubborn-claude").touch(); post("/api/act/remove-agent", project=pid, agent="ghost"); two = self.new("claude", "codex"); p, r = self.remove(two); self.assertFalse(r["removed"]); self.assertIn("Claude could not be closed", r["error"]); self.assertIn(two, every())

    def test_gemini_trusted_working_folders_apply_on_reconnect_and_resume(self):
        read = lambda what, a: (self.term / ("%s-%s" % (what, a))).read_text()
        started = lambda a: json.loads(read("args", a).splitlines()[-1])
        add_dirs = lambda argv: [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir" and i + 1 < len(argv)]
        extra = Path(self.tmp) / "Trusted Extra Folder"; extra.mkdir(); real_extra = os.path.realpath(str(extra)); st = os.lstat(real_extra)
        pid = self.new("claude", "gemini"); self.assertTrue(until(lambda: every()[pid]["agents"]["gemini"]["can"]["pick_up"]), every()[pid]["agents"])
        board_dir = str(self.data / "launch" / ("%d-gemini" % pid))
        self.assertEqual(add_dirs(started("gemini")), [board_dir]); self.assertNotIn("--add-dir", started("claude"))
        talk = read("talk", "gemini")

        # Add trusted folder while running: takes effect on next reconnect (both resumed and fresh), never on Claude.
        db = sqlite3.connect(self.data / "board.db"); db.execute("INSERT INTO gemini_folders(project,path,dev,ino,added) VALUES(?,?,?,?,?)", (pid, real_extra, st.st_dev, st.st_ino, time.time())); db.commit(); db.close()
        self.assertEqual(post("/api/end-all"), {"stuck": []}); self.srv.kill(); self.srv.wait(); self.boot(); self.assertTrue(until(lambda: every()[pid]["can"]["restore"]))
        self.assertEqual(every()[pid]["gemini_folders"], [real_extra])
        self.assertEqual(post("/api/act/reopen", project=pid, conversation="pick_up"), {"ok": True})
        self.assertTrue(until(lambda: self.up(pid) and len(read("args", "gemini").splitlines()) == 2, 20), every()[pid]["agents"])
        resumed_args = started("gemini")
        self.assertEqual(add_dirs(resumed_args), [board_dir, real_extra]); self.assertIn(talk, resumed_args); self.assertNotIn(real_extra, resumed_args[-1]); self.assertNotIn("--add-dir", started("claude"))

        # Fresh reconnect also passes the trusted folder.
        self.assertEqual(post("/api/end-all"), {"stuck": []}); self.srv.kill(); self.srv.wait(); self.boot(); self.assertTrue(until(lambda: every()[pid]["can"]["restore"]))
        self.assertEqual(post("/api/act/reopen", project=pid, conversation="fresh"), {"ok": True})
        self.assertTrue(until(lambda: self.up(pid) and len(read("args", "gemini").splitlines()) == 3, 20), every()[pid]["agents"])
        fresh_args = started("gemini")
        self.assertEqual(add_dirs(fresh_args), [board_dir, real_extra]); self.assertNotIn("--conversation", fresh_args); self.assertNotIn(real_extra, fresh_args[-1])

        # Removing the folder takes effect on next reconnect.
        db = sqlite3.connect(self.data / "board.db"); db.execute("DELETE FROM gemini_folders WHERE project=?", (pid,)); db.commit(); db.close()
        self.assertEqual(post("/api/end-all"), {"stuck": []}); self.srv.kill(); self.srv.wait(); self.boot(); self.assertTrue(until(lambda: every()[pid]["can"]["restore"]))
        self.assertNotIn("gemini_folders", every()[pid])
        self.assertEqual(post("/api/act/reopen", project=pid, conversation="pick_up"), {"ok": True})
        self.assertTrue(until(lambda: self.up(pid) and len(read("args", "gemini").splitlines()) == 4, 20), every()[pid]["agents"])
        self.assertEqual(add_dirs(started("gemini")), [board_dir])

for n in dir(B.Flow):       # these belong to test_board.py
    if n.startswith("test_") and n not in Hidden.__dict__: setattr(Hidden, n, None)
if __name__ == "__main__": unittest.main()
