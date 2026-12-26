"""Pause work closes the agents: who only listens at once and without being woken, who works after its current To Do. Resume work opens them again."""
import json, os, sqlite3, sys, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_context import Context, S, PAIR, TEAM
from test_hidden import Hidden
from test_terminals import every, until, wake
S.TOO_SOON = 0; os.environ.update(BOARD_TOO_SOON="0", BOARD_PAUSE_AFTER="1")      # these answer at once, and nobody takes a pause back
OLD = 60      # seconds ago, long enough for everything that waits a little


class Pause(B.Flow):
    setUp, board = (Context.__dict__[n] for n in ("setUp", "board"))
    def tearDown(self): pass
    def pause(self, b, pid, listening=()):
        """The owner clicked Pause a while ago. These agents wait on the board."""
        for a in listening: b.facts(pid, a).update(waiting=1, since=time.time() - OLD)
        b.stop_work(pid, True); b.paused_at[pid] -= OLD
    def how(self, b, pid): return {i: a["pause"]["state"] for i, a in b.snapshot()["projects"][0]["agents"].items()}
    def refused(self, go, *a, **k):
        with self.assertRaises(S.BoardError) as e: go(*a, **k)
        return str(e.exception)
    def doing(self, b, pid, agent): b.run("UPDATE projects SET turn=? WHERE id=?", agent, pid); b.add_todos(pid, agent, ["Draw the map"]); b.run("UPDATE todos SET status='doing' WHERE project=?", pid)

    # ---------- who is closed, and when
    def test_who_listens_is_closed_without_being_woken(self):
        for kinds in (PAIR, TEAM):
            b, pid = self.board(*kinds, turn="open"); self.assertIsNone(b.snapshot()["projects"][0]["agents"]["codex"]["pause"]); b.stop_work(pid, True); self.assertIsNone(b.wait(pid, "codex", 0.01)); b.facts(pid, "codex").update(waiting=1); self.assertEqual(b.to_close(), {}); self.assertEqual(self.how(b, pid)["codex"], "closing")      # a click can be taken back for a moment
            b.paused_at[pid] -= OLD; self.assertEqual(b.to_close(), {pid: ["codex"]}); self.assertEqual(b.to_close(), {}); self.assertEqual(self.how(b, pid), dict({i: "finishing" for i in b.ids(pid)}, codex="closing")); self.assertFalse(b.snapshot()["projects"][0]["stopped"])
            b.note(pid, "codex", "One more thing"); self.assertIsNone(b.wait(pid, "codex", 0.01)); b.facts(pid, "codex")["waiting"] = 0; b.closed(pid, "codex"); a = b.snapshot()["projects"][0]["agents"]["codex"]; self.assertEqual((a["state"], a["pause"]["state"], a["attention"], a["owes"] != []), ("paused", "closed", False, True))      # it was on its way out, so the message waits
            self.assertEqual(b.member(pid, "codex")["away"], 1); self.assertNotIn("was closed while", str(b.q("SELECT body FROM messages")))

    def test_who_works_finishes_its_to_do_first(self):
        b, pid = self.board(*TEAM); self.doing(b, pid, "claude"); self.pause(b, pid, ["codex", "claude-2"]); self.assertEqual(b.to_close(), {pid: ["codex", "claude-2"]}); a = b.snapshot()["projects"][0]["agents"]["claude"]; self.assertEqual(a["pause"], {"state": "finishing", "text": "Finishing #1, Draw the map"})
        said = b.use("finish_todo", pid, "claude", {"number": 1, "result": "Drawn"})["text"]; self.assertIn("STOP WORK", said); self.assertIn("You are closed then", said); self.assertEqual(b.to_close(), {}); b.facts(pid, "claude").update(waiting=1, since=time.time()); self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(b.todos(pid)[0]["status"], "done")

    def test_a_to_do_in_progress_wakes_a_listener_once(self):
        b, pid = self.board(*PAIR); self.doing(b, pid, "claude"); b.stop_work(pid, True); b.paused_at[pid] -= OLD; t = b.wait(pid, "claude", 0.01); self.assertIn("STOP WORK", t); self.assertIsNone(b.wait(pid, "claude", 0.01)); f = b.facts(pid, "claude"); f.update(waiting=1, since=time.time()); self.assertEqual(b.to_close(), {})      # it may still be putting it away
        f["since"] -= OLD; self.assertEqual(b.to_close(), {pid: ["claude"]}); b.closed(pid, "claude"); self.assertEqual(b.todos(pid)[0]["status"], "open"); self.assertIn("Claude was closed while it was working. #1 is open again and may be half done.", [m["body"] for m in b.q("SELECT body FROM messages")]); self.assertTrue(b.has_mail(pid, "claude"))

    def test_an_answer_and_a_question_keep_it_open(self):
        b, pid = self.board(*PAIR); self.pause(b, pid, PAIR); b.note(pid, "claude", "How far are you?"); f = b.facts(pid, "codex"); f["needs"] = "Run a command"; self.assertEqual(b.to_close(), {}); s = b.snapshot()["projects"][0]["agents"]; self.assertEqual([s[a]["pause"]["text"] for a in PAIR], ["Answering you", "Waits for your answer"])
        f["needs"] = ""; self.assertEqual(b.to_close(), {pid: ["codex"]}); self.assertIn("Owner: How far", b.in_between(pid, "claude")); b.use("tell_owner", pid, "claude", {"message": "Half way."}); self.assertEqual(b.to_close(), {pid: ["claude"]})

    def test_it_may_simply_end_its_turn(self):
        b, pid = self.board(*PAIR); self.pause(b, pid); self.assertIsNone(b.left_early(pid, "codex")); s = b.snapshot()["projects"][0]["agents"]["codex"]; self.assertEqual((s["state"], s["attention"]), ("listening", False)); self.assertEqual(b.to_close(), {pid: ["codex"]})      # a reminder would cost a request
        self.doing(b, pid, "claude"); b.facts(pid, "claude")["last_call"] = time.time(); t = b.left_early(pid, "claude"); self.assertIn("Finish #1", t); self.assertIn("closed then", t); self.assertEqual(b.to_close(), {})

    def test_who_is_in_the_middle_of_work_hears_of_it_once(self):
        b, pid = self.board(*PAIR); b.stop_work(pid, True); self.assertEqual(b.in_between(pid, "claude"), ""); b.paused_at[pid] -= OLD; t = b.in_between(pid, "claude"); self.assertIn("STOP WORK", t); self.assertIn("Start nothing new", t); self.assertEqual(b.in_between(pid, "claude"), "")
        self.doing(b, pid, "codex"); b.note(pid, "codex", "Thanks"); t = b.in_between(pid, "codex"); self.assertIn("Owner: Thanks", t); self.assertIn("Finish #1 and nothing else", t); b.stop_work(pid, False); self.assertEqual(b.in_between(pid, "codex"), "")

    def test_close_now(self):
        b, pid = self.board(*TEAM); self.assertIn("not paused", self.refused(b.close_now, pid)); self.doing(b, pid, "claude"); b.stop_work(pid, True); b.facts(pid, "codex")["needs"] = "Run a command"; b.close_now(pid, "claude"); self.assertEqual(b.to_close(), {pid: ["claude"]}); b.closed(pid, "claude"); self.assertEqual(b.todos(pid)[0]["status"], "open")
        self.assertIn("not running", self.refused(b.close_now, pid, "claude")); self.refused(b.close_now, pid, "zed"); b.close_now(pid); self.assertEqual(b.to_close(), {pid: ["codex", "claude-2"]})

    def test_one_that_cannot_be_closed_stands_by(self):
        b, pid = self.board(*PAIR); self.pause(b, pid, PAIR); b.to_close(); b.closed(pid, "claude", "Its window could not be matched"); b.closed(pid, "codex"); s = b.snapshot()["projects"][0]; self.assertTrue(s["stopped"]); self.assertEqual(s["agents"]["claude"]["pause"], {"state": "here", "text": "Its window could not be matched"}); self.assertEqual(b.to_close(), {})
        b.facts(pid, "claude")["kept_at"] -= 61; self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(self.how(b, pid)["claude"], "here"); b.closed(pid, "claude", "Still"); b.close_now(pid, "claude"); self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(self.how(b, pid)["claude"], "closing")
        b.closed(pid, "claude", "Still"); self.assertIsNone(b.wait(pid, "claude", 0.01)); b.stop_work(pid, False); self.assertEqual(b.facts(pid, "claude")["kept"], ""); self.assertIn("YOU HAVE CONTROL", b.wait(pid, "claude", 0.01))

    def test_a_local_agent_stays(self):
        b, pid = self.board(*PAIR); b.run("UPDATE agents SET kind='local', provider='omlx', provider_type='omlx', model='m' WHERE id='codex'"); self.pause(b, pid, PAIR); self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(b.snapshot()["projects"][0]["agents"]["codex"]["pause"], {"state": "here", "text": "Stands by"}); b.close_now(pid); self.assertFalse(b.facts(pid, "codex")["now"])

    # ---------- what stays closed
    def test_reconnecting_leaves_a_paused_board_alone(self):
        b, pid = self.board(*PAIR); self.pause(b, pid); [b.closed(pid, a) for a in PAIR]; self.assertEqual(b.restorable(pid), ([], S.PAUSED)); self.assertEqual(b.gone(pid)[0], list(PAIR)); s = b.snapshot()["projects"][0]; self.assertEqual((s["can"]["restore"], s["why"]["restore"], s["stopped"]), (False, S.PAUSED, True))
        self.assertIn(S.PAUSED, self.refused(S.restore, b, pid)); self.assertIn(S.PAUSED, self.refused(S.restore, b, pid, "codex")); self.refused(S.restore_all, b); a = s["agents"]["codex"]; self.assertEqual((a["can"]["reopen"], a["why"]["reopen"]), (False, S.PAUSED)); b.note(pid, "codex", "Are you there?"); self.assertTrue(b.snapshot()["projects"][0]["agents"]["codex"]["can"]["reopen"])
        b.stop_work(pid, False); s = b.snapshot()["projects"][0]; self.assertTrue(s["can"]["restore"]); self.assertEqual({a["state"] for a in s["agents"].values()}, {"offline"}); self.assertIsNone(s["agents"]["codex"]["pause"])


class PauseLive(B.Flow):
    """The same with real programs in real terminals."""
    setUp, tearDown, stop, new, up, open, show, shut, opened, read = (Hidden.__dict__[n] for n in ("setUp", "tearDown", "stop", "new", "up", "open", "show", "shut", "opened", "read"))
    def how(self, pid): return {i: a["pause"] and a["pause"]["state"] for i, a in every()[pid]["agents"].items()}
    def closed(self, pid):
        [post("/api/hook/stop?project=%d&agent=%s" % (pid, a["id"])) for a in every()[pid]["agents"].values() if a["state"] == "working"]      # one that has control ends its turn, which a stand-in does not do by itself
        self.assertTrue(until(lambda: every()[pid]["stopped"]), self.how(pid)); self.assertEqual(self.open(pid), [])
    def starts(self, a): f = self.term / ("args-" + a); return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    def talk(self, a): return (self.term / ("talk-" + a)).read_text()

    def test_pause_closes_and_resume_opens(self):
        pid, other = self.new("claude", "codex", "gemini"), self.new("codex", "claude"); there = self.open(other); self.assertTrue(until(lambda: all(a["can"]["pick_up"] for a in every()[pid]["agents"].values()))); talk = {a: self.talk(a) for a in ("gemini",)}; n = len(self.starts("claude"))
        self.assertEqual(post("/api/act/stop", project=pid, on=True), {"ok": True}); self.closed(pid); s = every()[pid]; self.assertEqual({(a["state"], a["pause"]["state"]) for a in s["agents"].values()}, {("paused", "closed")}); self.assertEqual([m["body"] for m in s["messages"] if "could not" in m["body"] or "went" in m["body"]], []); self.assertEqual(self.open(other), there)      # only its own
        self.assertIn("paused", post("/api/act/reopen", project=pid)["error"]); self.assertIn("error", post("/api/restore-all")); self.assertEqual(self.open(pid), []); self.assertEqual(len(self.starts("claude")), n)
        self.assertIn("pick_up or fresh", post("/api/act/stop", project=pid, on=False, conversation="latest")["error"]); wrong = [{"project": pid, "agent": "claude", "pick_up": True}]; self.assertIn("nothing was started", post("/api/act/stop", project=pid, on=False, conversation="pick_up", seen=wrong)["error"]); self.assertTrue(every()[pid]["stop"])      # nothing opened, so it stays paused
        self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="pick_up"), {"opened": 3}); self.assertTrue(until(lambda: self.up(pid)), every()[pid]["agents"]); self.assertEqual(self.talk("gemini"), talk["gemini"]); self.assertIn("You are back on the board", str(self.starts("gemini")[-1])); self.assertFalse(every()[pid]["stop"])
        post("/api/act/stop", project=pid, on=True); self.closed(pid); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="none"), {"opened": 0}); time.sleep(1); self.assertEqual(self.open(pid), []); self.assertEqual({a["state"] for a in every()[pid]["agents"].values()}, {"offline"}); self.assertTrue(every()[pid]["can"]["restore"])

    def test_a_message_opens_one_and_it_closes_again(self):
        pid = self.new("claude", "codex"); post("/api/act/stop", project=pid, on=True); self.closed(pid); self.assertEqual(post("/api/act/note", project=pid, to="claude", body="Later."), {"ok": True}); time.sleep(1); self.assertEqual(self.open(pid), [])      # it waits
        self.assertEqual(post("/api/act/note", project=pid, to="claude", body="How far are you?", open=True), {"opened": 1}); self.assertEqual(self.how(pid)["claude"], "opening"); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] == "working"), every()[pid]["agents"]["claude"]); self.assertEqual([s["agent"] for s in self.open(pid)], ["claude"]); self.assertEqual(self.how(pid), {"claude": "finishing", "codex": "closed"})
        c = B.Agent(pid, "claude"); said = c.do("tell_owner", message="Half way."); self.assertIn("counts as your answer", said); self.assertIn("STOP WORK", said); c.p.kill(); c.p.wait(); c.p.stdout.close(); c.p.stdin.close(); self.closed(pid); s = every()[pid]; self.assertEqual({m["reply"]["state"] for m in s["messages"] if m["kind"] == "note"}, {"answered"}); self.assertTrue(s["stop"])

    def test_taken_back_and_close_now(self):
        self.srv.kill(); self.srv.wait(); self.env["BOARD_PAUSE_AFTER"] = "6"; self.boot(); pid = self.new("claude", "codex"); there = self.open(pid); post("/api/act/stop", project=pid, on=True); s = every()[pid]; self.assertTrue(0 < s["closes_at"] - time.time() <= 6); time.sleep(1); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="pick_up"), {"opened": 0}); time.sleep(6.5); self.assertEqual(self.open(pid), there); self.assertTrue(self.up(pid))
        post("/api/act/todo", project=pid, title="Sync notes", owner="codex"); wake(self.data, pid, "codex"); d = sqlite3.connect(self.data / "board.db", timeout=20)
        with d: d.execute("UPDATE todos SET status='doing'")
        d.close(); post("/api/act/stop", project=pid, on=True); self.assertEqual(self.how(pid)["codex"], "finishing"); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: self.how(pid)["claude"] == "closed"), self.how(pid)); self.assertEqual([s["agent"] for s in self.open(pid)], ["codex"]); self.assertEqual(post("/api/act/close-now", project=pid), {"ok": True}); self.closed(pid); s = every()[pid]; self.assertEqual(s["todos"][0]["status"], "open"); self.assertIn("Codex was closed while it was working. #1 is open again", s["messages"][-1]["body"])

    def test_a_pause_outlives_the_app(self):
        (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); self.srv.kill(); self.srv.wait(); d = sqlite3.connect(self.data / "board.db", timeout=20)
        with d: d.execute("UPDATE projects SET stop=1, stop_epoch=stop_epoch+1")
        d.close(); self.boot(); post("/api/hook/stop?project=%d&agent=claude" % pid); self.assertTrue(until(lambda: every()[pid]["stopped"] and self.how(pid) == {"claude": "closed", "codex": "here"}, 30), self.how(pid)); a = every()[pid]["agents"]["codex"]; self.assertIn("still running", a["pause"]["text"]); self.assertEqual(a["state"], "listening")      # asked, never forced
        self.srv.kill(); self.srv.wait(); self.boot(); time.sleep(2); self.assertFalse(every()[pid]["can"]["restore"]); self.assertEqual(every()[pid]["agents"]["claude"]["state"], "paused"); self.assertEqual(self.open(pid), []); new = post("/api/act/add-agent", project=pid, kind="gemini", director="claude")["id"]; time.sleep(1); self.assertEqual(every()[pid]["agents"][new]["state"], "paused"); self.assertEqual(post("/api/act/stop", project=pid, on=False, conversation="fresh"), {"opened": 2}); self.assertTrue(until(lambda: all(every()[pid]["agents"][i]["can"]["show"] and every()[pid]["agents"][i]["state"] in ("working", "listening") for i in ("claude", new))), every()[pid]["agents"])


if __name__ == "__main__": unittest.main()
