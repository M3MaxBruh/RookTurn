"""An agent at its usage limit: its work goes back at once, it is closed, and it comes back when the limit is over. Stand-ins for the agents, real terminals and hooks; the rarer cases on a board in memory."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest, unittest.mock as mock
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, until
from test_hidden import Hidden
from test_phases import Phase, card, back, yes
import server as S

LINE = "─" * 60
CODEX = "• Reading the map\n\n■ You've hit your usage limit. Try again later.\n\n%s\n› Ask Codex to do anything\n%s\n  gpt" % (LINE, LINE)
CLAUDE = "\n".join(["⏺ Reading the map", LINE, " You've hit your limit · resets 9pm (America/New_York)", " ❯ 1. Stop and wait for limit to reset", "   2. Add funds to continue", "   3. Upgrade your plan", " enter to confirm · esc to cancel"])
QUOTA = {"terminationReason": "ERROR", "error": "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 2h."}
WAITS = "⏺ Reading the map\n%s\n ❯ \n%s\n  Usage limit reached · limit resets 9pm (America/New_York)\n  Continuing automatically at 9pm\n  ? for shortcuts" % (LINE, LINE)
TOLD = "reached its usage limit"


class AtLimit(B.Flow):
    # ---------- the real server and stand-ins for the agents ----------
    new, up, open, stop = (Hidden.__dict__[n] for n in ("new", "up", "open", "stop"))
    board, go, no, hear, begin, work, states, view, watch, said = (Phase.__dict__[n] for n in ("board", "go", "no", "hear", "begin", "work", "states", "view", "watch", "said"))
    def setUp(self): pass
    def tearDown(self): pass

    def serve(self, *kinds, **env):
        """A project that is past its planning. The first one directs, if they are more than two."""
        more = dict({"BOARD_LIMIT_TRIES": "3600,3600", "BOARD_AFTER_A_TRY": "2"}, **env); os.environ.update(more); self.addCleanup(lambda: [os.environ.pop(k, None) for k in more]); Hidden.setUp(self)
        if "grok" in kinds: self.assertTrue(until(lambda: next(a["status"] for a in B.everything()["accounts"] if a["id"] == "grok") == "ready"))
        (Path(self.env["HOME"]) / ".zshenv").open("a").write("export BOARD_GROK_BUSY=1\n")      # nothing the server was started with reaches an agent
        self.pid = self.new(*kinds); self.sql("UPDATE projects SET phase='working', planners='[]'"); return self.pid
    def sql(self, text):
        d = S.sqlite3.connect(self.data / "board.db", timeout=20)
        with d: d.execute(text)
        d.close()
    def all(self): return every()[self.pid]
    def one(self, who): return self.all()["agents"][who]
    def now(self, who, want, seconds=25): self.assertTrue(until(lambda: self.one(who)["state"] == want, seconds), (want, self.one(who)))
    def call(self, who, tool, **args): return post("/api/agent/" + tool, project=self.pid, agent=who, args=args)
    def busy(self, who, *titles):
        """It has control and is on the first of these To Dos: its call to the board has come back, as when it works."""
        first = self.all()["roster"][0]
        if self.all()["turn"] != first: post("/api/act/control", project=self.pid, to=first)
        r = self.call(first, "add_todos", items=[{"title": t, "owner": who} for t in titles]); self.assertNotIn("error", r)
        if who != first: self.assertEqual(post("/api/act/control", project=self.pid, to=who), {"ok": True})
        self.now(who, "working"); num = min(t["num"] for t in self.all()["todos"] if t["owner"] == who and t["status"] == "open"); self.assertNotIn("error", self.call(who, "start_todo", number=num)); return num
    def hook(self, who, name, **says):
        """Run what this tool was told to run when its turn ends."""
        args = json.loads((self.term / ("args-" + who)).read_text().splitlines()[-1])
        if "--add-dir" not in args: hooks = json.loads(Path(args[args.index("--settings") + 1]).read_text())["hooks"]; hooks = [h for x in hooks.get(name, []) for h in x["hooks"]]
        else: hooks = json.loads((Path(args[args.index("--add-dir") + 1]) / ".agents/hooks.json").read_text())["board"].get(name, [])
        self.assertTrue(hooks, "%s runs nothing at %s" % (who, name)); return "".join(subprocess.run(h["command"], shell=True, input=json.dumps(says), capture_output=True, text=True).stdout for h in hooks)
    def screen(self, who, text): f = self.term / "part"; f.write_text(text); f.rename(self.term / ("screen-" + who))
    def told(self): return [m["body"] for m in self.all()["messages"] if m["sender"] == "system" and TOLD in m["body"]]
    def running(self): return {s["agent"] for s in self.open(self.pid)}
    def closed(self, who): self.assertTrue(until(lambda: who not in self.running()), self.one(who)); self.assertEqual(self.one(who)["state"], "limit")
    def todo(self, num): return next((t["owner"], t["status"]) for t in self.all()["todos"] if t["num"] == num)
    def grok(self, *steps): f = self.term / "part"; f.write_text(json.dumps(steps)); f.rename(self.term / "do-grok")
    def cards(self): return {c["number"]: c["state"] for c in self.all()["batch"]["cards"]}
    def start(self, *cards): self.assertNotIn("error", self.call("claude", "start_phase", name="One", cards=list(cards)))

    def test_gemini_in_a_team(self):
        """Its hook says so. The director has control at once, the To Do is open, and it comes back when the owner wants."""
        self.serve("claude", "codex", "gemini"); num = self.busy("gemini", "Map", "Pier"); began = time.time(); self.hook("gemini", "Stop", **QUOTA); self.now("gemini", "limit", 5); a, p = self.one("gemini"), self.all()
        self.assertEqual((p["turn"], self.todo(num), p["director"]), ("claude", ("gemini", "open"), "claude")); self.assertLess(abs(a["limit"]["until"] - began - 7200), 20); self.assertEqual(a["limit"]["again"], a["limit"]["until"] + 60); self.assertEqual((a["limit"]["todo"], a["limit"]["to"]), (num, None)); self.assertEqual(a["leaves"], {"todos": [num], "to": "claude", "phase": False})
        self.assertEqual(len(self.told()), 1); self.assertIn("until ", self.told()[0]); self.closed("gemini"); self.assertIn("not available", self.call("claude", "done", message="Go on", to="gemini")["error"]); self.assertIn("reached its limit", post("/api/act/control", project=self.pid, to="gemini")["error"])
        self.assertNotIn("error", self.call("claude", "edit_todo", number=num, owner="codex")); self.assertEqual(self.one("gemini")["limit"]["to"], "codex"); self.assertTrue(self.one("gemini")["can"]["try_again"]); self.assertEqual(post("/api/try-again", project=self.pid, agent="gemini"), {"ok": True}); self.now("gemini", "listening"); a = self.one("gemini")
        self.assertEqual((a["state"], "limit" in a, self.all()["turn"], self.todo(num)), ("listening", False, "claude", ("codex", "open"))); self.assertEqual(len(self.told()), 1); self.assertIn("not at its limit", post("/api/try-again", project=self.pid, agent="gemini")["error"])

    def test_codex_in_a_phase(self):
        """Its screen says so. Its card is stuck at once, and someone else gets it."""
        self.serve("claude", "codex", "gemini", "claude"); self.start(card("codex", "one", "a"), card("gemini", "two", "b")); self.assertTrue(until(lambda: self.one("codex")["state"] == "working")); self.call("codex", "start_todo", number=1); self.screen("codex", CODEX); self.now("codex", "limit", 8); self.assertEqual(self.cards(), {1: "stuck", 2: "queued"})
        reason = next(c["reason"] for c in self.all()["batch"]["cards"] if c["number"] == 1); self.assertIn("It has reached its limit", reason); self.assertIsNone(self.one("codex")["limit"]["until"]); self.assertEqual(self.one("codex")["leaves"], {"todos": [1], "to": "claude", "phase": True}); self.assertTrue(until(lambda: self.one("claude")["state"] == "working"))
        self.assertNotIn("error", self.call("claude", "check_cards", cards=[back(1, owner="claude-2")])); self.assertNotIn("codex", self.running()); self.assertEqual((self.cards()[1], self.one("codex")["limit"]["to"], len(self.told())), ("queued", "claude-2", 1))      # only when it was closed

    def test_a_team_of_three_loses_one_in_a_phase(self):
        self.serve("claude", "codex", "gemini"); self.start(card("codex", "one", "a"), card("gemini", "two", "b"))
        for who, num in (("codex", 1), ("gemini", 2)): self.now(who, "working"); self.assertNotIn("error", self.call(who, "start_todo", number=num))
        self.assertTrue(self.one("gemini")["can"]["remove"]); self.assertEqual(post("/api/act/remove-agent", project=self.pid, agent="gemini"), {"ok": True}); self.assertNotIn("gemini", self.running()); a = self.one("gemini"); self.assertTrue(a["leaving"]); self.assertFalse(any(a["can"].values()), a["can"]); self.assertEqual(self.cards(), {1: "running", 2: "stuck"})
        self.assertIn("leaving", post("/api/act/set-director", project=self.pid, agent="gemini")["error"]); self.assertNotIn("error", self.call("codex", "finish_todo", number=1, result="ok")); self.assertTrue(until(lambda: self.all()["roster"] == ["claude", "codex"])); self.assertNotIn("batch", self.all()); self.assertEqual({n: self.todo(n)[0] for n in (1, 2)}, {1: "codex", 2: "claude"}); self.assertTrue(self.one("codex")["running"] or self.all()["turn"] == "claude")

    def test_claude_in_a_pair(self):
        """Its own hook for a turn that ended with an error. Without a known end it tries by itself, and says nothing new if that fails."""
        self.serve("claude", "codex", BOARD_LIMIT_TRIES="4,3600"); num = self.busy("claude", "Map"); self.assertEqual(self.hook("claude", "StopFailure", error="rate_limit", last_assistant_message="You've hit your session limit"), ""); self.now("claude", "limit", 5); self.assertEqual((self.all()["turn"], self.todo(num)), ("codex", ("claude", "open"))); (self.term / "blind-claude").touch(); self.closed("claude"); self.screen("claude", CLAUDE)
        n = lambda: len((self.term / "args-claude").read_text().splitlines()); self.assertTrue(until(lambda: n() == 2)); self.assertIn("--resume", (self.term / "args-claude").read_text().splitlines()[1]); self.assertEqual(self.one("claude")["detail"], "Trying again"); self.assertTrue(until(lambda: self.one("claude")["limit"]["until"])); self.closed("claude"); self.assertEqual((len(self.told()), self.all()["approvals"], self.all()["turn"]), (1, [], "codex"))
        self.assertLess(0, self.one("claude")["limit"]["again"] - time.time()); (self.term / "blind-claude").unlink(); (self.term / "screen-claude").unlink(); post("/api/try-again", project=self.pid, agent="claude"); self.now("claude", "listening"); self.assertEqual(n(), 3)

    def test_a_busy_server_is_no_limit(self):
        """Claude is asked how much is left. Nothing is closed for it, and nothing is taken away."""
        self.serve("claude", "codex"); num = self.busy("claude", "Map"); self.hook("claude", "StopFailure", error="rate_limit", last_assistant_message="API Error: Server is temporarily limiting requests (not your usage limit)"); self.hook("claude", "StopFailure", error="overloaded", last_assistant_message="API Error: Overloaded"); self.screen("claude", WAITS.replace("limit resets 9pm (America/New_York)", "wrapping up")); time.sleep(3.5)
        self.assertEqual((self.one("claude")["state"], self.all()["turn"], self.todo(num), self.told()), ("working", "claude", ("claude", "doing"), [])); self.assertIn("claude", self.running()); self.assertNotIn("limit", self.one("claude"))
        self.screen("claude", WAITS); self.now("claude", "limit", 8); self.assertGreater(self.one("claude")["limit"]["until"], time.time()); self.assertEqual(self.all()["turn"], "codex"); self.closed("claude")      # it would go on by itself later, with work that is someone else's by then

    def test_the_director(self):
        """It keeps its role and control, the workers go on, and the owner can choose another."""
        self.serve("claude", "codex", "gemini", "claude"); self.start(card("codex", "one", "a")); self.now("codex", "working"); self.call("codex", "start_todo", number=1); self.hook("claude", "StopFailure", error="billing_error"); self.closed("claude"); p = self.all(); self.assertEqual((p["director"], p["turn"], self.cards(), len(self.told())), ("claude", "claude", {1: "running"}, 1)); self.assertIsNone(self.one("claude")["leaves"]["to"] if "leaves" in self.one("claude") else None)
        self.assertNotIn("error", self.call("codex", "finish_todo", number=1, result="ok")); self.assertEqual(self.cards(), {1: "submitted"}); self.assertEqual(post("/api/act/set-director", project=self.pid, agent="claude-2"), {"ok": True}); self.now("claude-2", "working"); self.assertNotIn("error", self.call("claude-2", "check_cards", cards=yes(1))); self.assertEqual(self.all()["turn"], "claude-2"); self.assertEqual(self.todo(1)[1], "done")
        self.assertIn("reached its limit", post("/api/act/set-director", project=self.pid, agent="claude")["error"])

    def test_one_alone(self):
        self.serve("claude", BOARD_LIMIT_TRIES="4,3600"); num = self.busy("claude", "Map"); self.screen("claude", CLAUDE); self.now("claude", "limit", 8); a = self.one("claude"); self.assertGreater(a["limit"]["until"], time.time()); self.assertEqual((self.all()["approvals"], len(self.told()), self.todo(num)), ([], 1, ("claude", "open"))); self.closed("claude")
        self.sql("UPDATE agents SET at_limit=json_set(at_limit, '$.again', 1, '$.until', 0)"); self.srv.kill(); self.srv.wait(); (self.term / "screen-claude").unlink(); self.boot(); self.now("claude", "offline"); self.assertTrue(self.one("claude")["can"]["reopen"])      # the app was closed until then, so it waits like every other agent of a project that is not open

    def test_grok(self):
        """The words count at once. Without them it is asked once more after a minute, and only then it is a limit."""
        self.serve("claude", "grok"); wait = {"error": {"code": -32003, "message": "Rate limited"}}; heard = lambda: [x["told"] for x in map(json.loads, (self.term / "heard-grok").read_text().splitlines()) if "told" in x]
        self.grok(wait); num = self.busy("grok", "Map"); self.assertTrue(until(lambda: len(heard()) >= 3), (heard(), self.one("grok"))); self.assertEqual((self.told(), self.all()["approvals"]), ([], [])); self.assertEqual(heard()[2], heard()[1]); self.assertNotIn("error", self.call("grok", "finish_todo", number=num)); self.assertEqual(post("/api/act/control", project=self.pid, to="claude"), {"ok": True}); self.now("grok", "listening"); self.call("claude", "add_todos", items=[{"title": "Pier", "owner": "grok"}])
        self.grok({"error": {"code": -32003, "message": "Rate limited", "data": {"http_status": 429, "message": "You've hit your usage limit: Example gives you more."}}}); post("/api/act/control", project=self.pid, to="grok"); self.now("grok", "limit"); self.closed("grok"); self.assertEqual((len(self.told()), self.all()["approvals"]), (1, [])); self.assertEqual((self.all()["turn"], self.todo(num + 1), self.one("grok")["limit"]["until"]), ("claude", ("grok", "open"), None))

    def test_removed_in_the_middle_of_a_task(self):
        """Closed first. One that cannot be closed stays, and the page hears why."""
        self.serve("claude", "codex", "gemini"); num = self.busy("gemini", "Map"); self.assertTrue(self.one("gemini")["can"]["remove"]); self.assertEqual(self.one("gemini")["leaves"], {"todos": [num], "to": "claude", "phase": False}); self.assertEqual(post("/api/act/remove-agent", project=self.pid, agent="gemini"), {"ok": True})
        self.assertNotIn("gemini", self.running()); self.assertEqual((self.all()["roster"], self.all()["turn"], self.todo(num)), (["claude", "codex"], "claude", ("claude", "open")))

    def test_one_that_cannot_be_closed_stays(self):
        new = Hidden.new
        def stubborn(test, *k): (self.term / "stubborn-codex").touch(); return new(test, *k)
        with mock.patch.object(AtLimit, "new", stubborn): self.serve("claude", "codex")
        num = self.busy("codex", "Map"); r = post("/api/act/remove-agent", project=self.pid, agent="codex"); self.assertIn("could not be closed, so it stays on the team", r.get("error", "")); self.assertEqual((self.all()["roster"], self.todo(num)), (["claude", "codex"], ("codex", "doing")))

    def test_what_it_asked_leaves_with_it(self):
        self.serve("claude", "codex", "grok"); self.grok({"error": {"code": -32000, "message": "Authentication required"}}); post("/api/act/control", project=self.pid, to="grok"); self.assertTrue(until(lambda: self.all()["approvals"])); self.assertEqual(self.told(), []); self.assertNotEqual(self.one("grok")["state"], "limit")
        self.assertEqual(post("/api/act/remove-agent", project=self.pid, agent="grok"), {"ok": True}); self.assertEqual(self.all()["approvals"], []); time.sleep(2); self.assertEqual(self.all()["approvals"], [])

    def test_another_reason_is_named(self):
        self.serve("claude", "codex", "grok", BOARD_RETURN_AFTER="1"); self.grok({"error": {"code": -32000, "message": "Authentication required"}}); self.start(card("grok", "one", "a"), card("codex", "two", "b")); self.assertTrue(until(lambda: self.cards()[1] == "stuck")); self.assertEqual(next(c["reason"] for c in self.all()["batch"]["cards"] if c["number"] == 1), "Grok needs you to sign in again."); self.assertNotIn("limit", self.one("grok"))

    def test_a_pause_and_a_restart_at_the_limit(self):
        self.serve("claude", "codex", "gemini", BOARD_LIMIT_TRIES="6,3600"); self.busy("codex", "Map"); self.screen("codex", CODEX); self.now("codex", "limit", 8); self.closed("codex"); (self.term / "screen-codex").unlink(); post("/api/act/stop", project=self.pid, on=True); self.assertIn("paused", post("/api/try-again", project=self.pid, agent="codex")["error"]); time.sleep(6.5); self.assertEqual(self.one("codex")["state"], "limit"); self.assertNotIn("codex", self.running())
        post("/api/act/stop", project=self.pid, on=False, conversation="pick_up"); self.assertTrue(until(lambda: self.up(self.pid), 40), self.all()["agents"]); self.assertEqual(len(self.told()), 1)
        self.busy("codex", "Pier"); self.screen("codex", CODEX); self.now("codex", "limit", 8); self.closed("codex"); (self.term / "screen-codex").unlink(); self.srv.kill(); self.srv.wait(); self.boot(); self.assertEqual(self.one("codex")["state"], "limit"); post("/api/try-again", project=self.pid, agent="codex"); self.now("codex", "listening"); self.assertEqual(len(self.told()), 1)      # soon after the last one, so no news

    # ---------- a board in memory ----------
    def memory(self, *kinds, path=":memory:"):
        """Time goes as fast as wanted, and nothing is really closed or opened."""
        Phase.setUp(self); b = self.board(*kinds, path=path); self.ahead, real, self.opened_again = 0, time.time, []; b.hidden = None
        for p in (mock.patch.object(S.time, "time", lambda: real() + self.ahead), mock.patch.object(S, "launch", lambda b, p, who, *a: self.opened_again.append(who[0])), mock.patch.object(S, "load_config", dict)): p.start(); self.addCleanup(p.stop)
        self.addCleanup(b.db.close); return b
    def later(self, seconds, *away):
        self.ahead += seconds; [self.b.beat(self.pid, a["id"]) for a in self.b.team(self.pid) if a["id"] not in away and not (self.b.limit(self.pid, a["id"]) or {}).get("closed")]
    def tick(self, why=""):
        """What the app does twice a second. why: they cannot be closed. Returns whom it closed and whom it opened."""
        out, due = self.b.limits_due(); out = out.get(self.pid, []); [self.b.limit_closed(self.pid, a, why) for a in out]; [S.open_again(self.b, *x) for x in due]; return out, [a for _, a in due]
    def hit(self, who, until=None, **more): self.b.reached_limit(self.pid, who, until, **more)
    def listens_again(self, who): self.b.beat(self.pid, who); self.b.answered(self.pid, who)
    def view_of(self, who): return self.b.snapshot()["projects"][0]["agents"][who]
    def news(self): return [x for x in self.said() if TOLD in x and "is closed, " not in x and not x.startswith("You ")]

    def test_silent_tries(self):
        """After 5 minutes, then every hour, and the owner reads of it once."""
        b = self.memory("claude", "codex", "gemini"); self.hit("codex"); self.assertEqual(self.tick(), (["codex"], [])); self.assertEqual(self.tick(), ([], [])); self.later(299); self.assertEqual(self.tick(), ([], [])); self.later(2); self.assertEqual(self.tick(), ([], ["codex"])); self.assertEqual(self.tick(), ([], [])); self.assertIsNone(self.view_of("codex")["limit"]["again"]); self.assertEqual(self.view_of("codex")["why"]["try_again"], "It is being tried now.")
        for n in range(4): b.beat(self.pid, "codex"); self.hit("codex"); self.assertEqual(self.tick(), (["codex"], [])); self.assertAlmostEqual(self.view_of("codex")["limit"]["again"], S.time.time() + 3600, delta=5); self.later(3599); self.assertEqual(self.tick(), ([], [])); self.later(2); self.assertEqual(self.tick(), ([], ["codex"]))
        self.assertEqual(len(self.news()), 1); self.listens_again("codex"); self.assertNotIn("limit", self.view_of("codex")); self.later(S.LASTS + 1); self.hit("codex"); self.assertEqual(len(self.news()), 2); self.assertEqual(self.opened_again, ["codex"] * 5)

    def test_the_mac_sleeps_past_the_end(self):
        b = self.memory("claude", "codex"); end = S.time.time() + 3600; self.hit("codex", end); self.tick(); self.assertEqual(self.view_of("codex")["limit"]["until"], end); self.later(3630); self.assertEqual(self.tick(), ([], [])); self.later(9 * 3600); self.assertEqual(self.tick(), ([], ["codex"])); self.assertEqual(self.tick(), ([], []))
        self.later(S.TRYING + 1); self.tick(); self.assertNotIn("limit", self.view_of("codex"))      # it says nothing, so it counts like any other
        for odd in (-5, S.FARTHEST + 5, -S.time.time()): self.later(S.LASTS + 1); self.hit("codex", S.time.time() + odd); self.assertIsNone(self.view_of("codex")["limit"]["until"]); self.b.limit_over(self.pid, "codex")

    def test_it_cannot_be_closed(self):
        """It is asked again now and then, nothing can be given to it, and it is not stuck when the limit is over."""
        b = self.memory("claude", "codex", "gemini"); self.hit("codex", S.time.time() + 1000); b.facts(self.pid, "codex")["closing"] = False; self.assertEqual(self.tick("It hangs"), (["codex"], [])); self.assertEqual((self.view_of("codex")["state"], self.view_of("codex")["detail"]), ("limit", "It hangs")); self.no("not available", "claude", "done", message="Go", to="codex")
        for _ in range(5): self.assertEqual(self.tick(), ([], []))
        self.later(1100); self.assertEqual(self.tick("It hangs"), ([], [])); self.assertNotIn("limit", self.view_of("codex")); self.assertEqual(self.view_of("codex")["state"], "idle"); self.assertEqual(self.opened_again, [])

    def test_everybody_at_the_limit(self):
        b = self.memory("claude", "codex", "gemini"); self.go("claude", "add_todos", items=[{"title": "Map"}]); self.go("claude", "start_todo", number=1)
        for who in ("claude", "codex", "gemini"): self.hit(who)
        self.assertEqual((b.project(self.pid)["turn"], b.todo(self.pid, 1)["status"], len(self.news())), ("claude", "open", 3)); self.assertEqual(self.tick(), (["claude", "codex", "gemini"], [])); b.rescue(); self.assertEqual(b.project(self.pid)["turn"], "claude"); self.later(301); self.assertEqual(self.tick()[1], ["claude", "codex", "gemini"]); [self.listens_again(a) for a in b.ids(self.pid)]; self.assertIn("YOU HAVE CONTROL", self.hear("claude"))

    def test_a_pair_where_both_are_gone_and_one_comes_back(self):
        b = self.memory("claude", "codex"); self.hit("codex", S.time.time() + 9000); self.tick(); self.hit("claude", S.time.time() + 100); self.assertEqual(b.project(self.pid)["turn"], "claude"); self.tick(); self.later(200); self.assertEqual(self.tick()[1], ["claude"]); self.listens_again("claude"); self.assertIn("YOU HAVE CONTROL", self.hear("claude")); self.no("Nothing was sent", "claude", "done", message="Yours"); self.assertEqual(b.project(self.pid)["turn"], "claude")

    def test_while_the_owner_is_asked(self):
        """The question stays, the work goes back, and it waits for the answer."""
        b = self.memory("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c")); self.go("codex", "start_todo", number=1); self.go("gemini", "start_todo", number=2); self.go("codex", "ask_owner", question="Blue?", todo_number=1); self.hit("codex"); self.tick(); self.assertEqual(self.states(), {1: "blocked", 2: "running", 3: "stuck"}); self.go("gemini", "finish_todo", number=2, result="ok"); self.assertIn("#3", self.hear("claude")); self.assertEqual(self.view_of("codex")["leaves"]["todos"], [1, 3])
        b.decide(self.pid, 1, "Yes"); self.watch(); self.assertEqual(self.states()[1], "stuck"); self.go("claude", "check_cards", cards=[back(1, "It is blue", owner="gemini"), back(3, owner="claude-2")] + yes(2)); self.assertIn("It is blue", self.hear("gemini")); self.assertIn("#3 three", self.hear("claude-2"))

    def test_it_comes_back_to_a_card_nobody_took(self):
        b = self.memory("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.go("codex", "start_todo", number=1); self.hit("codex"); self.assertEqual(self.states()[1], "stuck"); self.tick(); self.assertIn("#1 is stuck", self.hear("claude")); self.assertIsNone(self.hear("claude")); self.no("not available", "claude", "check_cards", cards=[back(1)])
        self.later(301); self.tick(); self.watch(); self.assertEqual(self.states()[1], "stuck"); self.listens_again("codex"); self.hear("codex"); self.watch(); self.assertEqual(self.states()[1], "queued"); self.assertIn("begun before", self.hear("codex")); self.hit("codex"); self.assertIn("#1 is stuck", self.hear("claude")); self.assertEqual(len(self.news()), 1)      # stuck again is news for the director, not for the owner

    def test_paused_and_opened_anew(self):
        file = os.path.join(tempfile.mkdtemp(), "board.db"); self.addCleanup(shutil.rmtree, os.path.dirname(file), True); b = self.memory("claude", "codex", "gemini", path=file); self.hit("codex", S.time.time() + 100); b.stop_work(self.pid, True); self.assertEqual(self.tick(), ([], [])); b.limit_closed(self.pid, "codex"); self.later(500); self.assertEqual(self.tick(), ([], [])); self.assertRaises(S.BoardError, b.try_now, self.pid, "codex"); b.stop_work(self.pid, False); b.resuming.discard(self.pid); b.closing.discard(self.pid); self.assertEqual(self.tick()[1], ["codex"])
        self.hit("codex", S.time.time() + 100); self.tick(); two = S.Board(file); self.addCleanup(two.db.close); two.cond.acquire(); self.addCleanup(two.cond.release); self.assertEqual(two.limit(self.pid, "codex")["until"], b.limit(self.pid, "codex")["until"]); self.b = two; two.hidden = None; self.assertEqual(self.tick(), ([], [])); self.later(200, "claude", "codex", "gemini"); self.tick(); self.assertIsNone(two.limit(self.pid, "codex")); self.assertEqual(self.opened_again, ["codex"])      # nobody of this project is open

    def test_the_owner_chooses(self):
        b = self.memory("claude", "codex", "gemini"); self.hit("gemini", by_itself=False, why="Your money is used up"); self.tick(); v = self.view_of("gemini"); self.assertEqual((v["limit"]["again"], v["detail"], v["can"]["try_again"]), (None, "Your money is used up", True)); self.later(90000); self.assertEqual(self.tick(), ([], [])); b.try_now(self.pid, "gemini"); self.assertEqual(self.tick()[1], ["gemini"]); b.facts(self.pid, "gemini")["failed"] = "No"; self.tick(); self.assertNotIn("limit", self.view_of("gemini"))
        self.hit("claude"); v = self.view_of("claude"); self.assertIn("claude", (b.director(self.pid), b.project(self.pid)["turn"])); self.assertTrue(v["can"]["remove"]); b.set_director(self.pid, "codex"); b.rescue(); self.assertEqual((b.director(self.pid), b.project(self.pid)["turn"]), ("codex", "codex")); self.assertRaises(S.BoardError, b.set_director, self.pid, "claude"); self.assertEqual(self.view_of("claude")["why"]["direct"], "It is at its usage limit.")

    def test_a_request_leaves_with_its_agent(self):
        b = self.memory("claude", "codex", "gemini"); b.approvals.add(self.pid, "gemini", source="notice", kind="other", title="Gemini could not go on", text="", why=S.approvals.GO_ON); self.assertEqual(len(b.snapshot()["projects"][0]["approvals"]), 1); b.remove_agent(self.pid, "gemini"); self.assertEqual(b.snapshot()["projects"][0]["approvals"], [])

    def test_what_openrouter_refuses(self):
        b = self.memory("claude", "openrouter"); b.router = mock.Mock(money={"left": 3.0}, **{"find.return_value": None}); b.usage = None; who = b.ids(self.pid)[1]
        for left, no, limit in ((3.0, "402", False), (0.0, "402", True), (None, "402", True), (3.0, "403", False), (None, "403", False), (0.0, "403", True), (0.0, "500", False), (0.0, "429", False), (0.0, "401", False)): b.router.money = {"left": left}; self.assertEqual(bool(b.spent(self.pid, who, no)), limit, (left, no))

    def test_the_plan_says_when(self):
        b = self.memory("codex", "claude"); end = S.time.time() + 5000; b.usage = mock.Mock(); b.usage.used_up.return_value = (False, None); b.facts(self.pid, "codex")["doubt"] = S.time.time(); self.tick(); self.assertNotIn("limit", self.view_of("codex"))      # never on a guess
        b.usage.used_up.return_value = (True, None); self.tick(); self.assertEqual(self.view_of("codex")["state"], "limit"); b.usage.ask.assert_called_with("codex"); b.usage.used_up.return_value = (True, end); self.tick(); self.assertEqual((self.view_of("codex")["limit"]["until"], self.view_of("codex")["limit"]["again"]), (end, end + S.A_LITTLE))
        b.usage.used_up.return_value = (False, None); self.hit("claude", end - 900); self.assertEqual(self.view_of("claude")["limit"]["until"], end - 900); b.usage.used_up.return_value = (True, end); self.tick(); self.assertEqual(self.view_of("claude")["limit"]["until"], end)      # its own words until the plan is read

    def test_a_doubt_ends(self):
        b = self.memory("claude", "codex"); b.usage = mock.Mock(); b.usage.current.return_value = []; b.usage.used_up.return_value = (False, None); f = b.facts(self.pid, "codex"); b.in_doubt(self.pid, "codex"); b.usage.ask.assert_called_with("codex"); first = f["doubt"]; self.later(300); self.tick(); b.in_doubt(self.pid, "codex"); self.assertEqual(f["doubt"], first); self.later(301); self.tick(); self.assertEqual(f["doubt"], 0.0); b.usage.used_up.return_value = (True, None); self.tick(); self.assertNotIn("limit", self.view_of("codex"))
        page = mock.Mock(board=b); hook = lambda kind, **d: S.Handler.hook(page, kind, self.pid, "claude", d); f = b.facts(self.pid, "claude"); b.usage.used_up.return_value = (False, None)
        for goes_on in (lambda: b.answered(self.pid, "claude"), lambda: hook("clear", hook_event_name="PostToolUse"), lambda: hook("stop")):
            hook("failed", error="rate_limit", last_assistant_message="API Error: Request rejected (429)"); self.assertTrue(f["doubt"]); hook("clear", hook_event_name="PostToolUse", agent_id="helper"); self.assertTrue(f["doubt"]); goes_on(); self.assertEqual(f["doubt"], 0.0)
        hook("failed", error="overloaded"); self.assertEqual(f["doubt"], 0.0)


if __name__ == "__main__":
    unittest.main()
