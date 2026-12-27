"""Pause and resume with real programs in real terminals: they close, only the right ones, and come back when work goes on. Stand-ins for the agents."""
import json, os, sqlite3, sys, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_hidden import Hidden
from test_terminals import every, until, wake


class PauseLive(B.Flow):
    setUp, tearDown, stop, new, up, open, show, shut, opened, read = (Hidden.__dict__[n] for n in ("setUp", "tearDown", "stop", "new", "up", "open", "show", "shut", "opened", "read"))
    def how(self, pid): return {i: a["pause"] and a["pause"]["state"] for i, a in every()[pid]["agents"].items()}
    def closed(self, pid):
        time.sleep(1.2)      # in the first moments it would be reminded as ever
        [post("/api/hook/stop?project=%d&agent=%s" % (pid, a["id"])) for a in every()[pid]["agents"].values() if a["state"] == "working"]      # one that has control ends its turn, which a stand-in does not do by itself
        self.assertTrue(until(lambda: every()[pid]["stopped"]), self.how(pid)); self.assertEqual(self.open(pid), [])
    def starts(self, a): f = self.term / ("args-" + a); return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    def talk(self, a): return (self.term / ("talk-" + a)).read_text()

    def test_solo_pause_resume_refresh_quit_reconnect(self):
        pid = self.new("claude")
        post("/api/act/stop", project=pid, on=True)
        self.closed(pid)
        self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="fresh"), {"opened": 1})
        self.assertTrue(until(lambda: self.up(pid)))
        self.assertEqual(post("/api/act/refresh", project=pid), {"ok": True})
        time.sleep(1.2)
        post("/api/hook/stop?project=%d&agent=claude" % pid)
        self.assertTrue(until(lambda: not every()[pid]["stop"] and self.up(pid), 30))
        self.assertEqual(post("/api/quit-plan")["count"], 1)
        self.assertEqual(post("/api/end-all")["stuck"], [])
        self.assertEqual(post("/api/restore-all", conversation="fresh")["restored"], 1)
        self.assertTrue(until(lambda: self.up(pid)))
        self.assertEqual(every()[pid]["turn"], "claude")

    def test_pause_closes_and_resume_opens(self):
        pid, other = self.new("claude", "codex", "gemini"), self.new("codex", "claude"); there = self.open(other); self.assertTrue(until(lambda: all(a["can"]["pick_up"] for a in every()[pid]["agents"].values()))); talk = {a: self.talk(a) for a in ("gemini",)}; n = len(self.starts("claude"))
        self.assertEqual(post("/api/act/stop", project=pid, on=True), {"ok": True}); self.closed(pid); s = every()[pid]; self.assertEqual({(a["state"], a["pause"]["state"]) for a in s["agents"].values()}, {("paused", "closed")}); self.assertEqual([m["body"] for m in s["messages"] if "could not" in m["body"] or "went" in m["body"]], []); self.assertEqual(self.open(other), there)      # only its own
        self.assertIn("paused", post("/api/act/reopen", project=pid)["error"]); self.assertIn("error", post("/api/restore-all")); self.assertEqual(self.open(pid), []); self.assertEqual(len(self.starts("claude")), n)
        self.assertIn("pick_up or fresh", post("/api/act/stop", project=pid, on=False, conversation="latest")["error"]); wrong = [{"project": pid, "agent": "claude", "pick_up": True}]; self.assertIn("nothing was started", post("/api/act/stop", project=pid, on=False, conversation="pick_up", seen=wrong)["error"]); self.assertTrue(every()[pid]["stop"])      # nothing opened, so it stays paused
        self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="pick_up"), {"opened": 3}); self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"]); self.assertEqual(self.talk("gemini"), talk["gemini"]); self.assertIn("You are back on the board", str(self.starts("gemini")[-1])); self.assertFalse(every()[pid]["stop"])
        post("/api/act/stop", project=pid, on=True); self.closed(pid); self.assertIn("pick_up or fresh", post("/api/act/stop", project=pid, on=False, conversation="none")["error"]); self.assertEqual(post("/api/act/stop", project=pid, on=False), {"opened": 3}); self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"]); self.assertIn("You are back on the board", str(self.starts("gemini")[-1]))      # work never goes on without them

    def test_a_message_opens_one_and_it_closes_again(self):
        pid = self.new("claude", "codex"); post("/api/act/stop", project=pid, on=True); self.closed(pid); self.assertEqual(post("/api/act/note", project=pid, to="claude", body="Later."), {"ok": True}); time.sleep(1); self.assertEqual(self.open(pid), [])      # it waits
        self.assertEqual(post("/api/act/note", project=pid, to="claude", body="How far are you?", open=True), {"opened": 1}); self.assertEqual(self.how(pid)["claude"], "opening"); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] == "working"), every()[pid]["agents"]["claude"]); self.assertEqual([s["agent"] for s in self.open(pid)], ["claude"]); self.assertEqual(self.how(pid), {"claude": "finishing", "codex": "closed"})
        c = B.Agent(pid, "claude"); said = c.do("tell_owner", message="Half way."); self.assertIn("counts as your answer", said); self.assertIn("STOP WORK", said); c.p.kill(); c.p.wait(); c.p.stdout.close(); c.p.stdin.close(); self.closed(pid); s = every()[pid]; self.assertEqual({m["reply"]["state"] for m in s["messages"] if m["kind"] == "note"}, {"answered"}); self.assertTrue(s["stop"])

    def test_it_ended_its_turn_and_work_goes_on(self):
        """Nothing can wake one that ended its turn while work was paused, so it is closed and opened again."""
        pid = self.new("claude", "codex"); n = len(self.starts("claude")); post("/api/act/stop", project=pid, on=True); self.assertTrue(until(lambda: self.how(pid)["codex"] == "closed")); self.assertEqual(self.how(pid)["claude"], "finishing"); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="pick_up"), {"opened": 2}); self.assertTrue(until(lambda: self.up(pid) and len(self.starts("claude")) == n + 1), every()[pid]["agents"])
        post("/api/act/stop", project=pid, on=True); time.sleep(1.2); until(lambda: self.how(pid)["codex"] == "closed"); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertEqual(post("/api/act/note", project=pid, to="claude", body="How far are you?", open=True), {"opened": 1}); self.assertTrue(until(lambda: every()[pid]["messages"][-1]["reply"]["state"] == "read"), every()[pid]["messages"][-1])

    def test_quitting_and_removing_while_they_close(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); post("/api/act/stop", project=pid, on=True); self.assertTrue(until(lambda: self.how(pid)["codex"] == "closing")); self.assertTrue(until(lambda: len([s for s in self.open(pid)]) < 2, 5)); r = post("/api/end-all"); self.assertEqual([x[:5] for x in r["stuck"]], ["Codex"], r)      # Claude, closed by both, is no trouble
        (self.term / "stubborn-codex").unlink(); two = self.new("claude", "codex"); post("/api/act/stop", project=two, on=True); post("/api/act/close-now", project=two); time.sleep(0.6); p = post("/api/act/removal-plan", project=two); self.assertTrue(p["can"]["remove"], p); self.assertTrue(post("/api/act/remove", project=two)["removed"])

    def test_taken_back_and_close_now(self):
        self.srv.kill(); self.srv.wait(); self.env["BOARD_PAUSE_AFTER"] = "6"; self.boot(); pid = self.new("claude", "codex"); there = self.open(pid); post("/api/act/stop", project=pid, on=True); s = every()[pid]; self.assertTrue(0 < s["closes_at"] - time.time() <= 6); time.sleep(1); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="pick_up"), {"opened": 0}); time.sleep(6.5); self.assertEqual(self.open(pid), there); self.assertTrue(self.up(pid))
        post("/api/act/todo", project=pid, title="Sync notes", owner="codex"); wake(self.data, pid, "codex"); d = sqlite3.connect(self.data / "board.db", timeout=20)
        with d: d.execute("UPDATE todos SET status='doing'")
        d.close(); post("/api/act/stop", project=pid, on=True); self.assertEqual(self.how(pid)["codex"], "finishing"); time.sleep(6.2); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: self.how(pid)["claude"] == "closed"), self.how(pid)); self.assertEqual([s["agent"] for s in self.open(pid)], ["codex"]); self.assertEqual(post("/api/act/close-now", project=pid), {"ok": True}); self.closed(pid); s = every()[pid]; self.assertEqual(s["todos"][0]["status"], "open"); self.assertIn("Codex was closed while it was working. #1 is open again", s["messages"][-1]["body"])

    def test_a_pause_outlives_the_app(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); self.srv.kill(); self.srv.wait(); d = sqlite3.connect(self.data / "board.db", timeout=20)
        with d: d.execute("UPDATE projects SET stop=1, stop_epoch=stop_epoch+1")
        d.close(); self.boot(); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: every()[pid]["stopped"] and self.how(pid) == {"claude": "closed", "codex": "here"}, 30), self.how(pid)); a = every()[pid]["agents"]["codex"]; self.assertIn("still running", a["pause"]["text"]); self.assertEqual(a["state"], "listening")      # asked, never forced
        self.srv.kill(); self.srv.wait(); self.boot(); time.sleep(2); self.assertFalse(every()[pid]["can"]["restore"]); self.assertEqual(every()[pid]["agents"]["claude"]["state"], "paused"); self.assertEqual(self.open(pid), []); new = post("/api/act/add-agent", project=pid, kind="gemini", director="claude")["id"]; time.sleep(1); self.assertEqual(every()[pid]["agents"][new]["state"], "paused"); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="fresh"), {"opened": 2}); self.assertTrue(until(lambda: all(every()[pid]["agents"][i]["can"]["show"] and every()[pid]["agents"][i]["state"] in ("working", "listening") for i in ("claude", new))), every()[pid]["agents"])

    def test_refresh_all_agents(self):
        """Each closes when it is done and comes back by itself, with an empty context."""
        pid, other = self.new("claude", "codex", "gemini"), self.new("codex", "claude"); there = self.open(other); before = {x["agent"]: x for x in self.open(pid)}; self.assertTrue(until(lambda: all(a["can"]["pick_up"] for a in every()[pid]["agents"].values()))); n = {a: len(self.starts(a)) for a in ("claude", "codex", "gemini")}; talk = self.talk("gemini"); self.assertTrue(every()[pid]["can"]["refresh"])
        post("/api/act/todo", project=pid, title="Sync notes", owner="claude"); wake(self.data, pid, "claude"); d = sqlite3.connect(self.data / "board.db", timeout=20)
        with d: d.execute("UPDATE todos SET status='doing'")
        self.assertEqual(post("/api/act/refresh", project=pid), {"ok": True}); time.sleep(1.2); post("/api/hook/stop?project=%d&agent=codex" % pid); s = every()[pid]; self.assertTrue(s["refresh"] and s["stop"]); self.assertFalse(s["can"]["refresh"]); self.assertIn("being refreshed", post("/api/act/refresh", project=pid)["error"]); self.assertTrue(until(lambda: self.how(pid)["codex"] == self.how(pid)["gemini"] == "closed"), self.how(pid)); self.assertEqual([x["agent"] for x in self.open(pid)], ["claude"]); self.assertEqual(every()[pid]["agents"]["codex"]["detail"], "Closed. Starts again with an empty context"); self.assertIn("being refreshed", post("/api/act/reopen", project=pid, agent="codex")["error"]); self.assertEqual(post("/api/act/note", project=pid, to="codex", body="How far?", open=True), {"ok": True}); time.sleep(1); self.assertEqual([x["agent"] for x in self.open(pid)], ["claude"])      # Claude is still at it, so they wait for it
        with d: d.execute("UPDATE todos SET status='done'")
        d.close(); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: not every()[pid]["stop"], 30), self.how(pid)); self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"]); s = every()[pid]; self.assertFalse(s["refresh"]); self.assertTrue(s["can"]["refresh"]); self.assertIn("All agents started again with an empty context.", [m["body"] for m in s["messages"]])
        for a in n: self.assertEqual(len(self.starts(a)), n[a] + 1, a); self.assertIn("Read AGENTS.md", str(self.starts(a)[-1])); self.assertIn("This project is under way", str(self.starts(a)[-1]))
        self.assertNotEqual(self.talk("gemini"), talk); self.assertEqual(self.open(other), there)

    def test_a_refresh_that_ends_early(self):
        """The owner lets work go on or pauses it instead, and the app is closed in the middle."""
        self.srv.kill(); self.srv.wait(); self.env["BOARD_PAUSE_AFTER"] = "4"; self.boot(); pid = self.new("claude", "codex"); there = self.open(pid); post("/api/act/refresh", project=pid); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="pick_up"), {"opened": 0}); time.sleep(5); s = every()[pid]; self.assertFalse(s["refresh"] or s["stop"]); self.assertEqual(self.open(pid), there)
        post("/api/act/refresh", project=pid); post("/api/act/stop", project=pid, on=True); s = every()[pid]; self.assertTrue(s["stop"] and not s["refresh"]); self.assertIn("Resume it", s["why"]["refresh"]); time.sleep(4); self.closed(pid); time.sleep(1.5); self.assertEqual(self.open(pid), [])      # paused instead: they stay closed
        d = sqlite3.connect(self.data / "board.db", timeout=20); self.srv.kill(); self.srv.wait()
        with d: d.execute("UPDATE projects SET refresh=1")
        d.close(); self.boot(); time.sleep(5.5); s = every()[pid]; self.assertTrue(s["stop"] and not s["refresh"]); self.assertIn("Resume work to open them", s["messages"][-1]["body"]); self.assertEqual(self.open(pid), [])

    def test_a_refresh_that_cannot_close_or_open(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); n = len(self.starts("codex")); post("/api/act/refresh", project=pid); time.sleep(1.2); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: not every()[pid]["stop"], 40), self.how(pid)); self.assertIn("except Codex", every()[pid]["messages"][-1]["body"]); self.assertEqual(len(self.starts("codex")), n); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] == "working"), every()[pid]["agents"]); self.assertEqual(every()[pid]["agents"]["codex"]["state"], "listening"); (self.term / "stubborn-codex").unlink()
        pid = self.new("claude", "codex"); folder = Path(every()[pid]["path"]); post("/api/act/refresh", project=pid); self.assertTrue(until(lambda: self.how(pid)["codex"] == "closed")); folder.rename(str(folder) + "-gone"); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: every()[pid]["stop"] and not every()[pid]["refresh"], 30), self.how(pid)); s = every()[pid]; self.assertIn("could not be opened again, so work is paused", s["messages"][-1]["body"]); self.assertEqual(self.open(pid), [])


if __name__ == "__main__": unittest.main()
