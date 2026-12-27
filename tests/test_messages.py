"""Which messages and To Dos each agent is sent: what is meant for it, and no more."""
import atexit, os, shutil, subprocess, sys, tempfile, time, unittest
import unittest.mock as mock
from pathlib import Path
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parent.parent / "src"))
sys.dont_write_bytecode = True
OWN = tempfile.mkdtemp(); atexit.register(shutil.rmtree, OWN, True)      # always folders of its own, whatever was set before
for k in [k for k in os.environ if k.startswith("BOARD_") and k != "BOARD_APP"]: del os.environ[k]
os.environ.update(BOARD_DATA=OWN + "/data", BOARD_HOME=OWN + "/home", HOME=OWN + "/home"); os.makedirs(OWN + "/data"); os.makedirs(OWN + "/home")
import local_agent
import server as S

class Messages(unittest.TestCase):
    def board(self, *kinds):
        b = S.Board(":memory:"); pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('Harbor','/tmp','',1,'working','claude')")
        for k in kinds: b.enroll(pid, {"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None})
        if len(kinds) > 2: b.appoint(pid, "claude")
        for who, to, text in (("claude", "codex", "one for codex"), ("codex", "claude", "two from codex"), ("claude", "gemini", "three for gemini"), ("gemini", "claude", "four from gemini"), ("owner", "claude", "five to the director"), ("owner", "codex", "six to codex"), ("owner", "all", "seven to everyone")):
            if to in kinds + ("all",) and who in kinds + ("owner",): b.say(pid, who, text, to, "work")
        return b, pid
    def sees(self, b, pid, agent): t = b.status(pid, agent); return [w for w in ("one", "two", "three", "four", "five", "six", "seven") if "%s " % w in t.split("Recent messages:")[1]], t

    def test_members_get_only_what_is_for_them(self):
        b, pid = self.board("claude", "codex", "gemini"); see, t = self.sees(b, pid, "codex"); self.assertEqual(see, ["one", "two", "six", "seven"]); self.assertIn("3 messages between others are not shown.", t)
        see, t = self.sees(b, pid, "gemini"); self.assertEqual(see, ["three", "four", "seven"]); self.assertIn("2 messages between others", t)
        see, t = self.sees(b, pid, "claude"); self.assertEqual(len(see), 7); self.assertNotIn("between others", t); b, pid = self.board("claude", "codex"); self.assertEqual(self.sees(b, pid, "codex")[0], ["one", "two", "five", "six", "seven"])      # a pair sees everything
        # the latest ones are chosen after that, so a busy team does not push a member's own messages out
        b, pid = self.board("claude", "codex", "gemini"); [b.say(pid, "claude", "more %d" % i, "gemini", "work") for i in range(30)]; self.assertEqual(self.sees(b, pid, "codex")[0], ["one", "two", "six", "seven"])

    def test_a_member_gets_fewer_than_the_director_and_a_pair(self):
        got = lambda b, pid, agent: b.status(pid, agent).split("Recent messages:")[1].count("note ")
        for kinds, codex in ((("claude", "codex", "gemini"), 6), (("claude", "codex"), 12)):
            b, pid = self.board(*kinds); [b.say(pid, "claude", "note %d" % i, "codex", "work") for i in range(20)]; self.assertEqual((got(b, pid, "claude"), got(b, pid, "codex")), (12, codex))

    def test_a_local_director_gets_the_rule_about_lean_members(self):
        b, pid = self.board("claude", "codex", "gemini"); b.run("UPDATE agents SET kind='local' WHERE id='claude'"); self.assertIn("leanest member that can do it", b.brief(pid, "claude"))

    def test_a_director_plans_and_reviews_and_the_members_do_the_work(self):
        role, own, team = "you plan and review, the members do the work", "Take a To Do yourself only if no member can do it", ("claude", "codex", "gemini")
        b, pid = self.board(*team); b.cond.acquire(); b.choose_planners(pid); on = lambda *who: [b.facts(pid, a).update(seen=time.time() if a in who else 0.0, met=True, launched=0.0) for a in b.ids(pid)]; turn = lambda who, phase="working": b.run("UPDATE projects SET turn=?, phase=? WHERE id=?", who, phase, pid)
        on(*team); turn("claude"); t = b.brief(pid, "claude"); self.assertIn(role, t); self.assertLess(t.index("Give a To Do to a member"), t.index(own)); turn("claude", "planning"); t = b.brief(pid, "claude"); self.assertIn("To Dos for the members", t); self.assertIn("You own the plan", t); self.assertIn(own, t); self.assertIn("ask the owner for one with ask_owner: another frontier agent or a local model", t)
        turn("claude"); b.add_todos(pid, "claude", ["Map", {"title": "Bridge", "owner": "codex"}]); start = lambda who, num=1: b.start_todo(pid, who, num); again = lambda: b.edit_todo(pid, "claude", 1, status="open")
        self.assertTrue(start("claude").endswith(S.YOU_DIRECT)); again(); b.edit_todo(pid, "claude", 1, owner="codex"); b.done(pid, "claude", "Yours", None, "codex"); self.assertEqual(b.project(pid)["turn"], "codex")      # what the reminder says really works
        t = b.brief(pid, "codex"); self.assertNotIn(role, t); self.assertNotIn(own, t); self.assertNotIn(S.YOU_DIRECT, start("codex", 2)); b.edit_todo(pid, "codex", 2, status="open"); b.edit_todo(pid, "codex", 1, owner="claude"); turn("claude")
        on("claude"); self.assertNotIn(S.YOU_DIRECT, start("claude")); again(); on("claude", "gemini"); b.run("UPDATE agents SET kind='local' WHERE id='gemini'"); self.assertNotIn(S.YOU_DIRECT, start("claude")); again(); on(*team); self.assertIn(S.YOU_DIRECT, start("claude"))      # nobody there, or only a local model
        b, pid = self.board("claude", "codex"); b.cond.acquire(); b.choose_planners(pid); on("claude", "codex"); turn("claude", "planning"); t = b.brief(pid, "claude"); turn("claude"); b.add_todos(pid, "claude", ["Map"]); t += b.brief(pid, "claude") + start("claude")
        for x in (role, own, S.YOU_DIRECT, "You own the plan", "another frontier agent"): self.assertNotIn(x, t)

    def test_the_board_is_read_only_under_its_lock(self):
        """Two threads that run the same query at once can each find nothing: an agent was told that its project is gone."""
        b, pid = self.board("claude", "codex", "gemini"); bare = []
        for name in ("q", "one", "run"): setattr(b, name, lambda sql, *a, real=getattr(b, name): (b.cond._is_owned() or bare.append(sql), real(sql, *a))[1])
        S.running_now(b); S.quit_plan(b); S.end_all(b); a = local_agent.LocalAgent(b, None, pid, b.member(pid, "gemini")); bare.clear(); a.stopped = True; S.running_now(b); S.quit_plan(b); S.end_all(b); a.turn("go"); a.woken("go"); self.assertEqual(bare, [])

    def test_quitting_sees_one_that_connects_meanwhile(self):
        """It was not there at the first look, and had connected before anyone asked whether something is still opening."""
        b, pid = self.board("claude", "codex"); b.facts(pid, "claude").update(seen=time.time(), met=True); session = {"pid": 1, "start": "1", "agent": "claude", "use": "agent", "hidden": True}; looks = [[], [session]]
        with mock.patch.object(S, "running_now", lambda b: {pid: (looks.pop(0) if looks else [], [])}), mock.patch.object(S.terminals, "close", return_value=[{"agent": "claude", "result": "closed", "detail": ""}]) as close: self.assertEqual(S.end_all(b), {"stuck": []})
        close.assert_called_once()

    def test_one_that_ends_by_itself_while_all_are_ended(self):
        """Each was there at the first look. Claude has ended before it was asked; Codex is another program now, and Gemini would not end."""
        b, pid = self.board("claude", "codex", "gemini"); gone = subprocess.Popen(["/usr/bin/true"]); gone.wait(); one = lambda a, n: {"pid": n, "start": "x", "agent": a, "use": "agent", "hidden": True}; looks = [[one("claude", gone.pid), one("codex", os.getpid()), one("gemini", os.getpid())]]
        said = [{"agent": a, "result": "still_open", "detail": d} for a, d in (("claude", S.terminals.ENDED), ("codex", S.terminals.CHANGED), ("gemini", "It was asked to close but is still running."))]; said[0]["result"] = "closed"
        with mock.patch.object(S, "running_now", lambda b: {pid: (looks.pop(0) if looks else [], [])}), mock.patch.object(S.terminals, "close", return_value=said): self.assertEqual([x.split()[0] for x in S.end_all(b)["stuck"]], ["Codex", "Gemini"])
        looks = [[one("claude", gone.pid)]]; said = said[:1]; b.facts(pid, "claude").update(seen=time.time() + 60, met=True)
        with mock.patch.object(S, "running_now", lambda b: {pid: (looks.pop(0) if looks else [], [])}), mock.patch.object(S.terminals, "close", return_value=said): self.assertIn("It is connected, but not from a terminal", S.end_all(b)["stuck"][0])      # its session has ended, but it has not

    def test_one_that_looks_changed_is_looked_for_once_more(self):
        b, pid = self.board("claude", "codex"); session = {"pid": 1, "start": "1", "agent": "claude", "use": "agent", "hidden": True}; said = [[{"agent": "claude", "result": "still_open", "detail": S.terminals.CHANGED}], [{"agent": "claude", "result": "closed", "detail": ""}]]; looks = [[session], [session]]
        with mock.patch.object(S, "running_now", lambda b: {pid: (looks.pop(0) if looks else [], [])}), mock.patch.object(S.terminals, "close", side_effect=said) as close: self.assertEqual(S.end_all(b), {"stuck": []})
        self.assertEqual(close.call_count, 2)

    def test_a_note_reaches_only_its_agent(self):
        b, pid = self.board("claude", "codex", "gemini"); mail = lambda: {a: b.drain(pid, a) for a in b.ids(pid)}; mail(); b.cond.acquire()
        b.note(pid, "claude", "for the director"); self.assertEqual({a: len(m) for a, m in mail().items()}, {"claude": 1, "codex": 0, "gemini": 0}); b.note(pid, "codex", "for codex"); self.assertEqual({a: len(m) for a, m in mail().items()}, {"claude": 1, "codex": 1, "gemini": 0})
        b.note(pid, "all", "for all"); self.assertEqual({a: len(m) for a, m in mail().items()}, {"claude": 1, "codex": 1, "gemini": 1})

    def test_a_turn_holds_only_what_it_needs(self):
        b, pid = self.board("claude", "codex", "gemini"); [b.run("INSERT INTO todos(project,num,owner,title,status,note,finished) VALUES(?,?,?,?,?,?,?)", pid, i, "codex" if i % 2 else "gemini", "Job %d" % i, "done" if i < 21 else "open", "how %d went" % i, i) for i in range(1, 25)]
        t = b.brief(pid, "codex"); self.assertIn("#21 Job 21", t); self.assertNotIn("Job 22", t); self.assertIn("The others have 2 To Dos.", t); self.assertIn("Job 22", b.status(pid, "codex")); self.assertIn("Job 22", b.brief(pid, "claude"))
        t = b.status(pid, "codex"); self.assertIn("how 19 went", t); self.assertNotIn("how 20 went", t); self.assertIn("#20 Job 20", t); self.assertIn("Before that: 4 more", t); self.assertIn("how 20 went", b.status(pid, "claude"))
        b.say(pid, "claude", "x" * 60, "codex", "work"); self.assertNotIn("x" * 60, b.background(pid, "codex", said="Claude: " + "x" * 60)); self.assertIn("x" * 60, b.background(pid, "codex"))      # not twice in one turn

if __name__ == "__main__": unittest.main()
