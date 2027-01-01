"""Team rules: any mix of agents, a director for three or more, adding, removing and losing agents."""
import json, os, re, shutil, sqlite3, sys, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent)]
import test_board as B
from test_board import Agent, post, state
from test_connections import Fake, model, MODEL
DOCS = Path(__file__).resolve().parents[1] / "docs/state.sample.json"

class Team(B.Flow):
    # reuse the set-up helpers only, not the tests
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(); self.agents, self.dirs = {}, {}; self.addCleanup(self.stop)
        self.o = Fake("k"); home = Path(B.home(self.tmp)); (home / ".omlx").mkdir(); (home / ".omlx/api.key").write_text("k")
        self.o.pages = {"/health": (False, {"engine_pool": {}}), "/v1/models/status": (True, {"models": [model(MODEL), model("Other-7B", False)]})}
        self.env = dict(os.environ, BOARD_PORT=str(B.PORT), BOARD_DATA=self.tmp + "/data", BOARD_NO_TERMINAL="1", BOARD_NO_LOCAL_AGENTS="1", BOARD_RETURN_AFTER="1", BOARD_OPEN_VAULT="/usr/bin/true", BOARD_OBSIDIAN="/nowhere",
                        BOARD_HOME=str(home), HOME=str(home), BOARD_FIND=json.dumps({"omlx": "http://127.0.0.1:%d" % self.o.port, "tensorfold": []}))
        self.boot(); self.assertTrue(post("/api/connections/save", id="omlx", use_app_key=True)["ok"])
    def tearDown(self): pass
    def stop(self):
        for a in self.agents.values(): a.p.kill(); a.p.wait(); a.p.stdout.close(); a.p.stdin.close()
        self.srv.kill(); self.srv.wait(); self.o.close(); shutil.rmtree(self.tmp, ignore_errors=True)
    def new(self, *kinds, connect=True, boss=None):
        d = Path(self.tmp) / ("P%d" % time.time_ns()); d.mkdir()
        r = post("/api/projects", path=str(d), agents=[{"kind": k, "model": MODEL} if k == "omlx" else {"kind": k} for k in kinds], director=boss if boss is not None else kinds.index("claude") if "claude" in kinds else 0)
        if "id" not in r: return r
        self.pid = r["id"]; self.dirs[self.pid] = d
        if connect: self.join(*state()["roster"])
        return state()
    def join(self, *ids):
        for i in ids: self.agents[i] = Agent(self.pid, i)
        time.sleep(0.2)
    def act(self, name, **a): return post("/api/act/" + name, project=self.pid, **a)
    def plan_all(self):
        """Both planners send three messages; everyone else waits. Returns the pending waits by id."""
        x, y = state()["planners"]; w = {i: a.start("wait") for i, a in self.agents.items() if i != x}
        self.agents[x].do("wait")
        for n in range(3):
            for me, you in ((x, y), (y, x)):
                if n == 2: self.agents[me].do("add_todos", items=[{"title": me + " job"}])
                w[me] = self.agents[me].start("done", message="p%d" % n, first_control=x)
                if (me, n) != (y, 2): self.agents[you].text(w[you])
        return w

    def test_choices_at_start(self):
        self.assertIn("at least one agent", self.new()["error"])
        self.assertIn("at most", self.new(*["claude"] * 9)["error"]); self.assertIn("Choose Claude, Codex", self.new("claude", "gpt")["error"])
        d = Path(self.tmp) / "x"; d.mkdir()
        self.assertIn("not loaded in oMLX", post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "omlx", "model": "Other-7B"}])["error"])
        self.assertIn("no model loaded", post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "tensorfold", "model": "x"}])["error"])
        three = [{"kind": k} for k in ("claude", "codex", "codex")]
        for bad in (None, 3, -1, "codex", True): self.assertIn("Choose who directs", post("/api/projects", path=str(d), agents=three, director=bad)["error"])
        self.assertFalse((d / "AGENTS.md").exists())          # a refused start leaves the folder alone
        for kinds, ids, planners in ((("claude", "claude"), ["claude", "claude-2"], ["claude", "claude-2"]), (("codex", "codex"), ["codex", "codex-2"], ["codex", "codex-2"]),
                                     (("omlx", "omlx"), ["local-1", "local-2"], ["local-1", "local-2"]), (("codex", "claude"), ["codex", "claude"], ["codex", "claude"]),
                                     (("omlx", "claude", "codex"), ["local-1", "claude", "codex"], ["claude", "local-1"]), (("omlx", "codex", "omlx"), ["local-1", "codex", "local-2"], ["local-1", "codex"])):
            s = self.new(*kinds, connect=False); self.assertEqual((s["roster"], s["planners"], s["turn"]), (ids, planners, planners[0]))
            self.assertEqual(s["mode"], "pair" if len(ids) == 2 else "director"); self.assertEqual(s["director"], None if len(ids) == 2 else planners[0])
            self.assertTrue(all(a["state"] == "starting" for a in s["agents"].values()))
        self.assertEqual([a["label"] for a in s["agents"].values()], ["Example 35B", "Codex", "Example 35B 2"])
        s = self.new("claude", "codex", "omlx", connect=False, boss=2); self.assertEqual((s["director"], s["planners"], s["turn"]), ("local-1", ["local-1", "claude"], "local-1"))

    def test_solo_withdraw_wakes_for_freed_todo(self):
        self.new("claude")
        c = self.agents["claude"]
        c.do("wait")
        c.do("add_todos", items=[{"title": "Map"}])
        c.do("ask_owner", question="Color?", todo_number=1)
        c.do("give_owner_todo", title="Check size", todo_number=1)
        w = c.start("open_board")
        self.assertTrue(c.pending(w))
        r = post("/api/agent/withdraw", project=self.pid, agent="claude", args={"item": "D1"})
        self.assertNotIn("error", r)
        self.assertEqual(state()["todos"][0]["status"], "blocked")
        self.assertTrue(c.pending(w))
        r = post("/api/agent/withdraw", project=self.pid, agent="claude", args={"item": "Y1"})
        self.assertNotIn("error", r)
        self.assertEqual(state()["todos"][0]["status"], "open")
        text = c.text(w, 4)
        self.assertIn("Map", text)
        c.do("take_control")
        self.assertEqual(state()["turn"], "claude")

    def test_solo_work_and_owner(self):
        s = self.new("claude")
        self.assertEqual((s["mode"], s["director"], s["planners"], s["turn"], s["phase"]), ("solo", None, [], "claude", "working"))
        self.assertEqual(s["agents"]["claude"]["role"], "solo")
        c = self.agents["claude"]
        self.assertIn("You work alone", c.do("wait"))
        self.assertIn("needs one agent", self.act("remove-agent", agent="claude")["error"])
        for tool, args in [("done", {"message": "Never sent"}), ("ask_members", {"tasks": []}), ("report", {"report": "No"})]:
            self.assertIn("alone", c.do(tool, **args))
        self.assertEqual(s["messages"], state()["messages"])
        c.do("add_todos", items=[{"title": "Map"}])
        self.assertIn("open To Dos", c.do("open_board"))
        c.do("ask_owner", question="Color?", todo_number=1)
        w = c.start("open_board")
        self.assertTrue(c.pending(w))
        self.act("decide", num=1, answer="Blue")
        self.assertIn("Blue", c.text(w))
        c.do("take_control")
        c.do("acknowledge", items=["D1"])
        c.do("start_todo", number=1)
        c.do("finish_todo", number=1)
        c.do("give_owner_todo", title="Check the map")
        w = c.start("open_board")
        self.assertTrue(c.pending(w))
        self.act("complete", num=1, result="Looks good")
        self.assertIn("Looks good", c.text(w))
        c.do("take_control")
        c.do("acknowledge", items=["Y1"])
        w = c.start("open_board")
        self.assertTrue(c.pending(w))
        self.act("note", to="all", body="Which color?")
        self.assertIn("Which color?", c.text(w))
        c.do("tell_owner", message="Blue")
        self.assertIn("You work alone", c.do("take_control"))

    def test_solo_team_changes(self):
        self.new("claude")
        c = self.agents["claude"]
        c.do("wait")
        c.do("add_todos", items=["Map"])
        c.do("start_todo", number=1)
        self.assertEqual(self.act("add-agent", kind="codex"), {"id": "codex"})
        self.assertEqual(state()["mode"], "pair")
        self.assertIn("as a pair", c.do("status"))
        self.assertIn("choose who directs", self.act("add-agent", kind="claude")["error"])
        self.act("add-agent", kind="claude", director="claude")
        self.assertEqual(state()["mode"], "director")
        self.act("remove-agent", agent="claude-2")
        self.assertIn("could not be closed, so it stays on the team", self.act("remove-agent", agent="claude")["error"])
        self.act("remove-agent", agent="codex")
        s = state()
        self.assertEqual((s["mode"], s["turn"], s["agents"]["claude"]["doing"]), ("solo", "claude", 1))

    def test_solo_ends_planning(self):
        self.new("claude", "codex")
        self.agents["claude"].do("add_todos", items=["Map"])
        self.act("remove-agent", agent="claude")
        s = state()
        self.assertEqual((s["turn"], s["phase"], s["planners"], s["todos"][0]["owner"]), ("codex", "working", [], "codex"))
        self.assertIn("work alone", self.agents["codex"].do("wait"))

    def test_same_kind_pair(self):
        for kinds in (("claude", "claude"), ("omlx", "omlx")):
            a, b = self.new(*kinds)["roster"]; w = self.plan_all(); A, C = self.agents[a], self.agents[b]
            self.assertIn("YOU HAVE CONTROL", A.text(w[a])); self.assertIn("as both agreed", state()["messages"][-1]["body"])
            w[a] = A.start("done", message="over to you"); self.assertIn("over to you", C.text(w[b])); self.assertEqual(state()["turn"], b)
            C.do("start_todo", number=2); C.do("finish_todo", number=2); w[b] = C.start("open_board"); self.assertIn("BOARD IS OPEN", A.text(w[a]))

    def test_director(self):
        self.new("codex", "omlx", "claude", "claude"); c, a, q, c2 = (self.agents[i] for i in ("claude", "codex", "local-1", "claude-2"))
        self.assertIn("Planning is between Claude and Codex", q.do("status"))
        w = self.plan_all(); t = c.text(w["claude"]); self.assertIn("you direct this team", t); self.assertIn("local-1 (Example 35B): Example 35B, suited to small, clear tasks", t); self.assertTrue(q.pending(w["local-1"]))
        self.assertIn("Claude has control", q.do("start_todo", number=1)); self.assertIn("Claude directs this team", q.do("take_control"))
        self.assertIn("Say who takes control", c.do("done", message="go")); self.assertIn("no agent 'bob'", c.do("done", message="go", to="bob")); self.assertIn("already have control", c.do("done", message="go", to="claude"))
        c.do("add_todos", items=[{"title": "Write help", "owner": "local-1"}])
        wc = c.start("done", message="Please write help", to="local-1"); t = q.text(w["local-1"]); self.assertIn("Please write help", t); self.assertIn("Claude directs this team", t)
        self.assertTrue(a.pending(w["codex"])); self.assertEqual(state()["turn"], "local-1")
        self.assertIn("hand back to Claude", q.do("done", message="x", to="codex")); self.assertIn("Hand back with done", q.do("open_board"))
        q.do("start_todo", number=3); self.assertIn("middle of #3", self.act("control", to="claude")["error"]); self.assertEqual(state()["agents"]["local-1"]["leaves"], {"todos": [3], "to": "claude", "phase": False}); self.assertTrue(state()["agents"]["local-1"]["can"]["remove"])
        q.do("finish_todo", number=3); w["local-1"] = q.start("done", message="Help is written"); self.assertIn("Help is written", c.text(wc))
        self.assertIn("still work to give out: #1 claude job (Claude); #2 codex job (Codex)", c.do("open_board"))
        c.do("edit_todo", number=1, status="dropped"); c.do("edit_todo", number=2, status="dropped"); wc = c.start("open_board"); self.assertTrue(c.pending(wc))
        # on an open board everything the owner says reaches the director, and only the director is woken
        self.act("note", to="local-1", body="Shorter please"); t = c.text(wc); self.assertIn("The owner to Example 35B: Shorter please", t); self.assertIn("take_control", t)
        t = q.text(w["local-1"]); self.assertIn("ANSWER THE OWNER FIRST", t); self.assertIn("Owner: Shorter please", t); self.assertIn("change no files and no To Dos", t); self.assertTrue(a.pending(w["codex"])); c.do("take_control")      # the one it is for is woken to answer
        self.assertIn("counts as your answer", q.do("tell_owner", message="I will")); w["local-1"] = q.start("wait"); self.assertTrue(q.pending(w["local-1"]))
        wc = c.start("done", message="See the owner's note", to="local-1"); self.assertIn("See the owner's note", q.text(w["local-1"]))
        self.act("note", to="all", body="Nice"); self.assertEqual(state()["messages"][-1]["recipient"], "all"); self.assertIn("Nice", c.text(wc)); c.do("tell_owner", message="Thank you"); wc = c.start("wait")
        q.do("ask_owner", question="Tone?"); w["local-1"] = q.start("done", message="asked"); c.text(wc); wc = c.start("open_board"); self.assertTrue(c.pending(wc))
        self.act("decide", num=1, answer="Warm"); self.assertIn("Warm", c.text(wc))

    def test_add_and_remove(self):
        self.new("claude", "codex")
        self.assertIn("not loaded", self.act("add-agent", kind="omlx", model="Other-7B")["error"])
        self.assertIn("choose who directs", self.act("add-agent", kind="omlx", model=MODEL)["error"]); self.assertEqual(state()["roster"], ["claude", "codex"]); self.assertIn("work as a pair", self.act("set-director", agent="codex")["error"])
        self.assertEqual(self.act("add-agent", kind="omlx", model=MODEL, label="Helper <b>", director="claude"), {"id": "local-1"}); self.join("local-1"); s = state()
        self.assertEqual((s["mode"], s["director"], s["planners"], s["names"]["local-1"]["label"]), ("director", "claude", ["claude", "codex"], "Helper <b>")); self.assertIn("Claude now directs", s["messages"][-1]["body"])
        w = self.plan_all(); c, a, q = (self.agents[i] for i in ("claude", "codex", "local-1")); c.text(w["claude"])
        c.do("add_todos", items=[{"title": "Half", "owner": "codex"}, {"title": "Stuck", "owner": "codex"}]); wc = c.start("done", message="go", to="codex"); a.text(w["codex"])
        a.do("start_todo", number=4); a.do("ask_owner", question="Which?", todo_number=4); a.do("start_todo", number=3)
        self.assertIn("could not be closed, so it stays on the team", self.act("remove-agent", agent="codex")["error"]); a.p.stdin.close(); a.p.wait(5); time.sleep(0.2)
        self.assertEqual(self.act("remove-agent", agent="codex"), {"ok": True}); s = state()
        self.assertEqual((s["roster"], s["mode"], s["turn"], s["names"]["codex"]["removed"]), (["claude", "local-1"], "pair", "claude", True)); self.assertNotIn("codex", s["agents"])
        self.assertEqual([(t["num"], t["owner"], t["status"]) for t in s["todos"]], [(1, "claude", "open"), (2, "claude", "open"), (3, "claude", "open"), (4, "claude", "blocked")]); self.assertEqual(s["decisions"][0]["asker"], "claude")
        self.assertIn("unfinished To Dos went to Claude: #2, #3, #4", c.text(wc)); self.act("decide", num=1, answer="Left"); self.assertIn("Off the owner", c.do("acknowledge", items=["D1"]))
        self.assertEqual(self.act("add-agent", kind="codex", director="new"), {"id": "codex-2"}); self.assertEqual(state()["director"], "codex-2"); self.act("set-director", agent="claude"); self.assertIn("Claude now directs", state()["messages"][-1]["body"]); self.assertEqual(state()["agents"]["codex-2"]["label"], "Codex")      # ids are never reused, but the name is free again
        # the director can go too, once the owner says who directs next
        self.act("add-agent", kind="claude"); self.assertIn("Choose who directs it next", self.act("remove-agent", agent="claude")["error"]); self.assertIn("Choose who directs it next", self.act("remove-agent", agent="claude", director="claude")["error"])
        self.assertEqual(self.act("remove-agent", agent="claude", director="local-1"), {"ok": True}); self.assertEqual((state()["director"], state()["turn"]), ("local-1", "local-1"))
        self.assertIn("no longer on this project", c.do("wait")); self.assertEqual(post("/api/hook/stop?project=%d&agent=claude" % self.pid), {})

    def test_agent_names(self):
        names = lambda: [a["label"] for a in state()["agents"].values()]
        self.new("claude", "codex", "codex", connect=False); self.assertEqual(names(), ["Claude", "Codex", "Codex 2"])
        self.act("add-agent", kind="codex"); self.assertEqual(names()[-1], "Codex 3")
        self.act("remove-agent", agent="codex"); self.assertEqual(names(), ["Claude", "Codex 2", "Codex 3"])      # still two, so still numbered
        self.act("remove-agent", agent="codex-2"); self.assertEqual(names(), ["Claude", "Codex"]); self.assertIn("Codex 3 is now just Codex.", state()["messages"][-1]["body"])
        self.act("add-agent", kind="codex", director="claude"); self.assertEqual(state()["agents"]["codex-4"]["label"], "Codex 2")
        for bad, why in (("  ", "Write a name"), ("x" * 41, "40 characters"), ("Owner", "used by the board"), ("claude", "Another agent"), ("CODEX", "Another agent")): self.assertIn(why, self.act("rename-agent", agent="codex-4", label=bad)["error"])
        self.assertIn("no agent", self.act("rename-agent", agent="codex", label="X")["error"]); self.join("claude")
        self.assertEqual(self.act("rename-agent", agent="codex-3", label="  Design   <b> "), {"ok": True}); self.assertEqual(names(), ["Claude", "Design <b>", "Codex"])      # the other needs no number now
        self.assertEqual(state()["messages"][-1]["body"], "The owner renamed Codex to Design <b>. Codex 2 is now just Codex."); self.assertIn("Design <b> is still codex-3", self.agents["claude"].do("status"))
        self.act("rename-agent", agent="codex-4", label="Codex 7"); self.act("remove-agent", agent="codex-3"); self.assertEqual(names(), ["Claude", "Codex 7"])      # a name the owner chose keeps its number
        self.srv.kill(); self.srv.wait(); self.boot(); self.assertEqual(names(), ["Claude", "Codex 7"])

    def test_remove_a_planner(self):
        self.new("claude", "codex", "omlx"); c, a, q = (self.agents[i] for i in ("claude", "codex", "local-1")); aw, qw = a.start("wait"), q.start("wait"); c.do("wait")
        cw = c.start("done", message="one"); a.text(aw); self.act("remove-agent", agent="codex"); s = state(); self.assertEqual((s["planners"], s["turn"], s["phase"]), (["claude", "local-1"], "local-1", "planning"))
        self.assertIn("message 1 of 3", q.text(qw)); q.start("done", message="mine", first_control="local-1"); self.assertIn("mine", c.text(cw))

    def test_new_director_while_planning(self):
        self.new("claude", "codex"); c, a = self.agents["claude"], self.agents["codex"]; aw = a.start("wait"); c.do("wait"); cw = c.start("done", message="one", first_control="claude"); a.text(aw)
        self.act("add-agent", kind="omlx", model=MODEL, director="new"); s = state(); self.assertEqual((s["planners"], s["turn"], s["director"]), (["local-1", "claude"], "local-1", "local-1"))
        self.join("local-1"); q = self.agents["local-1"]; self.assertIn("You direct this team", q.text(q.start("wait"))); self.assertIn("has control right now", a.do("done", message="two")); self.assertTrue(c.pending(cw))
        self.act("set-director", agent="codex"); s = state(); self.assertEqual((s["planners"], s["turn"]), (["codex", "claude"], "codex")); self.assertIn("message 1 of 3", a.do("wait"))
        self.assertIn("message 2 of 3", a.do("done", message="two")); a.start("done", message="three"); self.assertIn("message 2 of 3", c.text(cw))      # whoever has sent fewer goes next

    def test_solo_does_not_stop_the_watcher(self):
        # Leave a solo project disconnected through several watch cycles. The next
        # project's director must still recover control from a missing member.
        self.new("claude", connect=False)
        self.check_lost_member()

    def test_solo_after_an_idle_pair(self):
        self.new("claude", "codex")
        waits = self.plan_all()
        a = self.agents["claude"]
        a.text(waits["claude"])
        for num in (1, 2):
            a.do("edit_todo", number=num, status="dropped")
        w = a.start("open_board")
        self.assertTrue(a.pending(w))
        self.act("remove-agent", agent="codex")
        self.assertIn("You work alone", a.text(w))
        self.assertTrue(a.pending(a.start("open_board")))
        self.assertEqual(state()["turn"], "open")

    def test_lost_member_returns_control(self):
        self.check_lost_member()

    def check_lost_member(self):
        self.new("claude", "codex", "omlx"); w = self.plan_all(); c, a = self.agents["claude"], self.agents["codex"]; c.text(w["claude"])
        wc = c.start("done", message="go", to="codex"); a.text(w["codex"]); a.do("start_todo", number=2); a.p.stdin.close(); a.p.wait(5)
        t = c.text(wc, 8); self.assertIn("Codex cannot continue (it is not connected), so control went to Claude. #2 is open again", t); self.assertEqual(state()["todos"][1]["status"], "open")
        self.assertIn("Codex is not available", c.do("done", message="go", to="codex")); self.assertIn("not available", self.act("control", to="codex")["error"])
        self.assertEqual(state()["agents"]["codex"]["state"], "offline"); self.assertEqual(self.act("reopen", agent="codex"), {"ok": True}); self.assertEqual(state()["agents"]["codex"]["state"], "starting")
        for n in (1,): c.do("edit_todo", number=n, status="dropped")
        wc = c.start("open_board"); self.assertTrue(c.pending(wc)); self.join("codex"); self.assertIn("BOARD IS OPEN", c.text(wc))       # its work can be given out again

    def test_restore_after_restart(self):
        everything = lambda: B.everything()["projects"]
        self.env["BOARD_SETTLE"] = "3"
        self.new("claude", "codex", connect=False); one = self.pid; self.new("claude", "codex", "claude", connect=False); two = self.pid
        def restart(): self.srv.kill(); self.srv.wait(); shutil.rmtree(Path(self.tmp) / "data/launch", ignore_errors=True); self.boot()
        opened = lambda: sorted(f.name for f in (Path(self.tmp) / "data/launch").glob("*.command"))
        def settled():
            for _ in range(60):
                if all(p["can"]["restore"] for p in everything()): return
                time.sleep(0.1)
            self.fail("restore was never offered")
        # just after opening, terminals may still be open, so nothing can be opened twice
        restart(); s = everything(); self.assertEqual({a["state"] for p in s for a in p["agents"].values()}, {"offline"})
        self.assertFalse(any(p["can"]["restore"] or a["can"]["reopen"] for p in s for a in p["agents"].values())); self.assertIn("still running", s[0]["why"]["restore"])
        self.assertIn("still running", self.act("reopen")["error"]); self.assertIn("still running", self.act("reopen", agent="codex")["error"]); self.assertIn("still running", post("/api/restore-all")["error"]); self.assertEqual(opened(), [])
        # one project at a time, leaving alone an agent that came back by itself
        self.agents["left open"] = Agent(two, "codex"); settled(); self.assertEqual(self.act("reopen"), {"ok": True})
        self.assertEqual(opened(), ["%d-claude-2.command" % two, "%d-claude.command" % two]); s = {p["id"]: p for p in everything()}
        self.assertEqual([a["state"] for a in s[two]["agents"].values()], ["starting", "working", "starting"]); self.assertEqual({a["state"] for a in s[one]["agents"].values()}, {"offline"})
        self.assertFalse(s[two]["can"]["restore"]); self.assertIn("Nothing to reconnect", self.act("reopen")["error"])
        self.assertEqual(post("/api/restore-all"), {"restored": 2, "problems": []}); self.assertIn("%d-codex.command" % one, opened()); self.assertIn("Nothing to reconnect", post("/api/restore-all")["error"])
        # all projects at once; one whose folder is gone does not hold up the rest
        self.agents.pop("left open").p.kill(); shutil.rmtree(self.dirs[one]); restart(); settled(); r = post("/api/restore-all")
        self.assertEqual(r["restored"], 3); self.assertEqual(len(r["problems"]), 1); self.assertIn("no longer at", r["problems"][0])
        self.assertEqual(len(opened()), 3); self.assertTrue(next(p for p in everything() if p["id"] == one)["can"]["restore"])

    def test_side_tasks(self):
        self.new("claude", "codex", "omlx"); w = self.plan_all(); c, a, q = (self.agents[i] for i in ("claude", "codex", "local-1")); c.text(w["claude"])
        for bad, text in (([], "list of tasks"), ([{"member": "claude", "task": "x"}], "ask yourself"), ([{"member": "codex", "task": " "}], "needs a member"), ([{"member": "codex", "task": "x"}] * 2, "one thing at a time"), ([{"member": "zed", "task": "x"}], "no agent")):
            self.assertIn(text, c.do("ask_members", tasks=bad))
        self.assertEqual(state()["looks"], []); c.do("start_todo", number=1)
        self.assertIn("Codex (R1), Example 35B (R2)", c.do("ask_members", tasks=[{"member": "codex", "task": "Where are dates formatted?"}, {"member": "local-1", "task": "Review store.py"}]))
        ta, tq = a.text(w["codex"]), q.text(w["local-1"]); self.assertIn("DO NOT CHANGE ANYTHING: Claude asks you to look into R1 while others work: Where are dates", ta); self.assertIn("Review store.py", tq); self.assertNotIn("store.py", ta)
        s = state(); self.assertEqual((s["turn"], s["agents"]["codex"]["state"], s["agents"]["local-1"]["state"]), ("claude", "looking", "looking")); self.assertIn("R1 for Claude: Where are dates", s["agents"]["codex"]["detail"])
        self.assertEqual([(x["num"], x["asker"], x["agent"]) for x in s["looks"]], [(1, "claude", "codex"), (2, "claude", "local-1")]); self.assertEqual([m["kind"] for m in s["messages"][-2:]], ["ask", "ask"])
        self.assertIn("Claude has control", a.do("start_todo", number=2)); self.assertIn("Claude has control", q.do("ask_members", tasks=[{"member": "codex", "task": "x"}]))
        c.do("finish_todo", number=1); self.assertIn("R1 from Codex, R2 from Example 35B are still out", c.do("done", message="x", to="codex")); g = c.start("get_reports"); self.assertTrue(c.pending(g)); self.assertEqual(state()["agents"]["claude"]["detail"], "Waiting for reports")
        w["codex"] = a.start("report", report="In dates.py:4"); self.assertTrue(c.pending(g)); w["local-1"] = q.start("report", report="No mistakes found"); t = c.text(g)
        for x in ("All reports are in", "Report R1 from Codex, asked to: Where are dates formatted?\nIn dates.py:4", "No mistakes found"): self.assertIn(x, t)
        s = state(); self.assertEqual((s["looks"], s["messages"][-1]["kind"], s["messages"][-1]["round"], s["messages"][-1]["sender"]), ([], "report", 2, "local-1")); self.assertTrue(a.pending(w["codex"]))
        self.assertIn("Nobody is waiting", q.do("report", report="again")); q.start("wait")
        # an agent that never answers, one that vanishes, one no longer needed, and Stop Work all leave the director free
        c.do("ask_members", tasks=[{"member": "codex", "task": "Again?"}]); a.text(w["codex"]); self.assertIn("have not reported yet", post("/api/hook/stop?project=%d&agent=codex" % self.pid)["reason"])
        self.assertIn("LOOK", a.do("wait")); aw = a.start("wait"); self.assertIn("It gave no report", c.text(c.start("get_reports"))); self.assertTrue(a.pending(aw))
        c.do("ask_members", tasks=[{"member": "codex", "task": "More?"}]); a.text(aw); a.p.stdin.close(); a.p.wait(5); self.assertIn("It is not connected", c.text(c.start("get_reports"), 8))
        c.do("ask_members", tasks=[{"member": "local-1", "task": "Hm?"}]); self.assertIn("R5 is withdrawn", c.do("withdraw", item="r5")); c.do("ask_members", tasks=[{"member": "local-1", "task": "Hm?"}]); self.act("stop", on=True); end = time.time() + 10
        while state()["looks"] and time.time() < end: time.sleep(0.2)
        self.assertEqual(state()["looks"], []); self.assertIn("The owner paused work before it began", c.do("status"))

    def test_side_task_in_a_pair_and_removal(self):
        self.new("claude", "codex"); w = self.plan_all(); c, a = self.agents["claude"], self.agents["codex"]; c.text(w["claude"])
        c.do("ask_members", tasks=[{"member": "codex", "task": "Review"}]); a.text(w["codex"]); self.assertIn("do not have control", a.do("status")); self.assertEqual(self.act("control", to="codex"), {"ok": True})
        self.assertEqual(state()["looks"], []); self.assertIn("YOU HAVE CONTROL", a.do("wait")); self.act("control", to="claude"); c.do("ask_members", tasks=[{"member": "codex", "task": "Review"}])
        self.act("add-agent", kind="omlx", model=MODEL, director="claude"); self.assertEqual(self.act("remove-agent", agent="codex"), {"ok": True}); self.assertIn("It was removed", c.do("status")); self.assertEqual(state()["looks"], [])

    def test_what_a_tool_needs(self):
        """An agent that mixes the tools up is told what is missing, and what every tool needs is what its description says."""
        self.new("claude", "codex", "omlx"); c = self.agents["claude"]; self.assertIn("done needs message. You sent only number, result. Call done again with message.", c.do("done", number=1, result="Finished")); self.assertIn("start_todo needs number. You sent nothing.", c.do("start_todo"))
        S = B.server(self.tmp); import local_agent as L; text = (Path(S.__file__).parent / "board_mcp.py").read_text(); shared = {}; exec(text[text.index("NUM = "):text.index("out_lock")], shared)
        for tools in ({t["name"]: t["inputSchema"] for t in shared["TOOLS"]}, {t["function"]["name"]: t["function"]["parameters"] for t in L.TOOLS}): self.assertEqual({n: d["required"][0] for n, d in tools.items() if n in S.NEEDS}, {n: k for n, k in S.NEEDS.items() if n in tools})
        self.assertEqual({t["name"] for t in shared["TOOLS"] if t["inputSchema"]["required"]}, set(S.NEEDS))

    def test_gemini_joins_and_is_kept_listening(self):
        f = Path(self.tmp) / "home/.local/bin/agy"; f.write_text("#!/bin/sh\n[ $1 = models ] && echo 'gemini-helium-high  Gemini Helium (High)'\nexit 0\n"); f.chmod(0o755); self.srv.kill(); self.srv.wait(); self.boot(); folder = Path(self.tmp) / "gem"; folder.mkdir()
        for _ in range(200):
            if "gemini-helium" in json.dumps(B.everything()["catalog"][2]): break      # it is there before its models are
            time.sleep(0.1)
        g = {"kind": "gemini", "model": "gemini-helium", "effort": "high"}; self.pid = post("/api/projects", path=str(folder), goal="", agents=[g, g])["id"]; s = state(); self.assertEqual([(i, a["label"], a["model_label"]) for i, a in s["agents"].items()], [("gemini", "Gemini", "Gemini Helium"), ("gemini-2", "Gemini 2", "Gemini Helium")])
        run = (Path(self.tmp) / "data/launch" / ("%d-gemini-2.command" % self.pid)).read_text(); self.assertIn("gemini-helium-high", run); self.assertEqual([x.name for x in folder.iterdir()], ["AGENTS.md"]); a = Agent(self.pid, "gemini"); self.addCleanup(lambda: (a.p.kill(), a.p.wait())); a.do("status")
        hook = lambda **d: post("/api/hook/stop?project=%d&agent=gemini" % self.pid, **d); self.assertEqual(hook(terminationReason="USER_CANCELED"), {}); r = hook(terminationReason="NO_TOOL_CALL"); self.assertEqual(r["decision"], "continue"); self.assertIn("You still have control", r["reason"])

    @unittest.skipUnless(DOCS.exists(), "the sample is not shipped with the app")
    def test_a_vault_through_the_page(self):
        d = Path(self.tmp) / "Harbor"; d.mkdir(); two = [{"kind": "claude"}, {"kind": "codex"}]; r = post("/api/projects", path=str(d), agents=two, vault=True); self.pid = r["id"]; self.assertEqual(state()["vault"]["name"], "Harbor Vault"); self.assertTrue((d / "Harbor Vault/Start here.md").is_file()); self.assertIn("has a vault", self.act("vault")["error"])
        s = self.new("claude", "codex", connect=False); self.assertIsNone(s["vault"]); self.assertIn("no vault yet", self.act("open-vault")["error"]); r = self.act("vault"); self.assertEqual((r["new"], r["todo"], state()["vault"]["there"], state()["todos"][0]["owner"]), (True, 1, True, "claude")); self.assertTrue((self.dirs[self.pid] / r["name"]).is_dir())
        self.assertEqual(self.act("open-vault", **{"in": "finder"}), {"opened": "finder", "path": os.path.realpath(self.dirs[self.pid] / r["name"])})

    def test_state_matches_the_sample(self):
        sample, self.pid = json.loads(DOCS.read_text()), None; self.new("claude", "codex", "omlx"); c = self.agents["claude"]
        c.do("add_todos", items=[{"title": "T"}]); c.do("ask_owner", question="Q", options=["a"]); c.do("give_owner_todo", title="J")
        real = B.everything()
        def same(want, got, at):
            missing = set(want) - set(got); self.assertFalse(missing, "%s lacks %s" % (at, missing))
        same(sample, real, "state"); w, g = sample["projects"][0], real["projects"][0]; same(w, g, "project"); self.assertEqual(set(w["can"]), set(g["can"]))
        for k in ("todos", "decisions", "errands", "messages"): same(w[k][0], g[k][0], k)
        same(w["agents"]["claude"], g["agents"]["claude"], "agent"); same(w["names"]["codex"], g["names"]["codex"], "names"); 
        for k in ("setup",): same(sample[k], real[k], k)
        for k in ("accounts", "connections", "connection_types"): same(sample[k][0], real[k][0], k)
        same(sample["connections"][0]["models"][0], real["connections"][0]["models"][0], "model"); self.assertEqual(sample["connection_types"], real["connection_types"])
        for i in (0, 4, 5): same(sample["catalog"][i], real["catalog"][i], "catalog")
        for i in (0, 5): same(sample["catalog"][i]["models"][0], real["catalog"][i]["models"][0], "choice")
        same(sample["openrouter"], real["openrouter"], "openrouter"); same(real["openrouter"], sample["openrouter"], "the sample of openrouter")
        self.assertEqual(set(w["agents"]["claude"]["can"]), set(g["agents"]["claude"]["can"]))

    def test_gemini_working_folders_scope_and_http_denial(self):
        f = Path(self.tmp) / "home/.local/bin/agy"; f.write_text("#!/bin/sh\n[ $1 = models ] && echo 'gemini-helium-high  Gemini Helium (High)'\nexit 0\n"); f.chmod(0o755); self.srv.kill(); self.srv.wait(); self.boot()
        for _ in range(200):
            if "gemini-helium" in json.dumps(B.everything()["catalog"][2]): break
            time.sleep(0.1)
        folder = Path(self.tmp) / "gem-team"; extra = Path(self.tmp) / "Extra Folder"; folder.mkdir(); extra.mkdir()
        g = {"kind": "gemini", "model": "gemini-helium", "effort": "high"}
        self.pid = post("/api/projects", path=str(folder), goal="", agents=[g, {"kind": "claude"}], gemini_folders=[str(extra)])["id"]
        self.assertNotIn("gemini_folders", state())
        self.assertIn("error", post("/api/act/workspace", project=self.pid, workspace="add", path=str(extra)))
        self.assertIn("Unknown board tool", post("/api/agent/workspace", project=self.pid, agent="gemini", args={"path": str(extra)})["error"])
        # Persist a validated trusted folder and verify only Gemini gets it on next launch, keeping model and board args intact.
        real_extra = os.path.realpath(str(extra)); st = os.lstat(real_extra)
        db = sqlite3.connect(self.tmp + "/data/board.db"); db.execute("INSERT INTO gemini_folders(project,path,dev,ino,added) VALUES(?,?,?,?,?)", (self.pid, real_extra, st.st_dev, st.st_ino, time.time())); db.commit(); db.close()
        self.env["BOARD_SETTLE"] = "0"; self.srv.kill(); self.srv.wait(); self.boot()
        self.assertEqual(state()["gemini_folders"], [real_extra])
        self.assertEqual(post("/api/act/reopen", project=self.pid), {"ok": True})
        gem_run = (Path(self.tmp) / "data/launch" / ("%d-gemini.command" % self.pid)).read_text()
        claude_run = (Path(self.tmp) / "data/launch" / ("%d-claude.command" % self.pid)).read_text()
        import shlex
        self.assertIn("--add-dir " + shlex.quote(real_extra), gem_run)
        self.assertIn("gemini-helium-high", gem_run); self.assertNotIn(real_extra, claude_run)
        self.assertNotIn(real_extra, gem_run.split(" -i ", 1)[1])

for n in dir(B.Flow):       # these belong to test_board.py
    if n.startswith("test_") and n not in Team.__dict__: setattr(Team, n, None)
del B.Flow
if __name__ == "__main__":
    unittest.main()
