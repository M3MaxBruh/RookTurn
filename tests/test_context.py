"""What goes into an agent's conversation: everything it needs, nothing twice, and nothing shortened without saying so."""
import atexit, json, os, re, shutil, sys, tempfile, time, unittest
import unittest.mock as mock
from pathlib import Path
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parent.parent / "src"))
sys.dont_write_bytecode = True
OWN = tempfile.mkdtemp(); atexit.register(shutil.rmtree, OWN, True)      # always folders of its own, whatever was set before
for k in [k for k in os.environ if k.startswith("BOARD_") and k != "BOARD_APP"]: del os.environ[k]
os.environ.update(BOARD_DATA=OWN + "/data", BOARD_HOME=OWN + "/home", HOME=OWN + "/home"); os.makedirs(OWN + "/data"); os.makedirs(OWN + "/home")
import local_agent
import server as S
TEAM, PAIR, ONE = ("claude", "codex", "claude"), ("claude", "codex"), ("claude",)      # a team is claude, codex and claude-2, directed by claude
LONG = "Keep the harbor map offline. " * 60 + "And never delete a chart."

class Context(unittest.TestCase):
    def setUp(self):
        quiet = mock.patch.object(local_agent.LocalAgent, "run", lambda self: None); quiet.start(); self.addCleanup(quiet.stop)      # its own loop would take the mail before the test does
        self.alerts = []; p = mock.patch.object(S, "notify", lambda *a: self.alerts.append(a)); p.start(); self.addCleanup(p.stop)
    def board(self, *kinds, turn="claude"):
        b = S.Board(":memory:"); b.cond.acquire(); pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('Harbor','/tmp','Map the harbor',1,'working',?)", turn)
        for k in kinds: b.enroll(pid, {"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None})
        if len(kinds) > 2: b.appoint(pid, "claude")
        for a in b.ids(pid): b.facts(pid, a).update(seen=time.time(), met=True); b.drain(pid, a)
        return b, pid
    def ask(self, b, pid, agent, question="Which color?", **more): b.ask_owner(pid, agent, question, ["Blue", "Red"], **more); return b.one("SELECT MAX(num) n FROM decisions")["n"]

    # ---------- straight to the owner
    def test_solo_rescue_keeps_watching_other_projects(self):
        b, pid = self.board("claude")
        f = b.facts(pid, "claude")
        f.update(seen=0, lost=time.time() - S.RETURN_AFTER - 10, down="Gone")
        b.rescue()
        self.assertEqual(b.project(pid)["turn"], "claude")
        self.assertIsNone(b.partner(pid, "claude"))
        self.assertEqual(b.answers_for(pid), "claude")

    def test_any_agent_can_write_to_the_owner_and_nobody_is_woken(self):
        for kinds in (ONE, PAIR, TEAM):
            for who in dict.fromkeys(("claude", "codex", "claude-2")):
                b, pid = self.board(*kinds)
                if who not in b.ids(pid): continue
                said = b.use("tell_owner", pid, who, {"message": "The map is ready."})["text"]; self.assertIn("no agent was woken", said); m = b.q("SELECT * FROM messages")[-1]
                self.assertEqual((m["sender"], m["recipient"], m["kind"], m["body"]), (who, "owner", "tell", "The map is ready.")); self.assertEqual(b.project(pid)["turn"], "claude"); self.assertIn("wrote to you", self.alerts[-1][0])
                self.assertFalse(any(b.has_mail(pid, a) for a in b.ids(pid))); self.assertEqual(b.q("SELECT * FROM decisions") + b.q("SELECT * FROM errands"), [])      # news is no question and no approval

    def test_the_director_sees_what_a_member_told_the_owner(self):
        b, pid = self.board(*TEAM, turn="open"); b.use("tell_owner", pid, "codex", {"message": LONG}); self.assertIsNone(b.wait(pid, "claude", 0.01)); t = b.take_control(pid, "claude")      # it waits for the director's next turn
        self.assertIn("Codex told the owner: Keep the harbor map", t); num = re.search(r'show \["(M\d+)"\]', t)[1]; self.assertIn(LONG, b.status(pid, "claude", show=[num])); self.assertIn(LONG, b.status(pid, "claude", True))
        self.assertNotIn("harbor map offline", b.brief(pid, "claude-2") + b.status(pid, "claude-2")); self.assertNotIn("harbor map", b.status(pid, "claude-2", show=["messages"]))      # another member does not
        b.tell_owner(pid, "codex", LONG); b.appoint(pid, "claude-2"); num = re.search(r'show \["(M\d+)"\]', b.brief(pid, "claude"))[1]; self.assertIn(LONG, b.status(pid, "claude", show=[num])); b.appoint(pid, "claude")      # replaced before it read the beginning, and still able to read the rest
        for bad in ("", " ", "x" * 4001): self.assertRaises(S.BoardError, b.tell_owner, pid, "codex", bad)
        self.assertRaises(S.BoardError, b.done, pid, "codex", "Done")      # and it gives nobody control

    # ---------- a shorter status
    def full_board(self):
        b, pid = self.board(*TEAM)
        for i in range(1, 9): b.run("INSERT INTO todos(project,num,owner,title,status,note,finished) VALUES(?,?,?,?,?,?,?)", pid, i, "claude", "Job %d" % i, "done" if i < 8 else "open", "result%d " % i * 60, i)
        for i in range(8): b.say(pid, "claude" if i % 2 else "codex", "word%d " % i * 200 + ("about #8" if i == 1 else ""), "codex" if i % 2 else "claude", "work")
        b.say(pid, "owner", "Rule: " + LONG, "claude", "note"); [b.say(pid, "claude", "later %d" % i, "codex", "work") for i in range(3)]; return b, pid

    def test_the_first_status_is_complete_and_later_ones_say_what_they_shorten(self):
        b, pid = self.full_board(); first, again = b.status(pid, "claude"), b.status(pid, "claude")
        for i in range(8): self.assertIn(("word%d " % i * 200).strip(), first)
        self.assertNotIn("shortened", first); self.assertLess(len(again), len(first) * 0.6); self.assertIn("call status with full", again); self.assertEqual(b.status(pid, "claude", True), first)
        self.assertIn("had in full before", again); keys = re.findall(r'show \["([M#]\d+)"\]', again); self.assertEqual(len(keys), 6 + 7)      # word1 names the open #8 and word6 is the latest one to it, so both stay whole
        for k in keys: self.assertTrue(any(t in b.status(pid, "claude", show=[k]) for t in ["word%d " % i * 199 for i in range(8)] + ["result%d " % i * 59 for i in range(8)]))

    def test_nothing_that_matters_is_shortened(self):
        b, pid = self.full_board(); self.ask(b, pid, "claude", "Which of these? " * 30); b.give_owner_todo(pid, "claude", "Try it " * 30); b.add_todos(pid, "claude", [{"title": "Long job " * 30, "owner": "codex"}]); num = self.ask(b, pid, "claude", "Rules?"); b.status(pid, "claude"); b.decide(pid, num, LONG); b.acknowledge(pid, "claude", ["D%d" % num]); b.status(pid, "claude"); t = b.status(pid, "claude")
        for whole in ("Map the harbor", LONG, "Rule: " + LONG, ("Which of these? " * 30).strip(), ("Try it " * 30).strip(), ("Long job " * 30).strip(), "word1 " * 200 + "about #8", ("word6 " * 200).strip(), "later 2"): self.assertIn(whole, t)

    def test_a_status_is_complete_again_when_the_agent_may_have_lost_it(self):
        b, pid = self.full_board(); short = lambda: "shortened here" in b.status(pid, "claude"); handler = mock.Mock(board=b); hook = lambda kind, **d: S.Handler.hook(handler, kind, pid, "claude", d); old, new = ("%08x-0000-4000-8000-000000000000" % i for i in (1, 2))
        hook("seen", session_id=old); self.assertEqual((short(), short()), (False, True)); hook("seen", session_id=old); self.assertTrue(short())
        for lost in (lambda: hook("start", source="compact", session_id=old), lambda: hook("seen", session_id=new), lambda: (b.bye(pid, "claude"), b.beat(pid, "claude")), lambda: b.cancel_wait(pid, "claude", True)): lost(); self.assertEqual((short(), short()), (False, True))
        hook("start", source="startup", agent_id="helper"); self.assertTrue(short())      # a helper of the agent says nothing about the agent

    def test_no_text_stands_twice_in_one_status(self):
        b, pid = self.board(*TEAM); b.ask_members(pid, "claude", [{"member": "codex", "task": LONG}]); self.assertEqual(b.status(pid, "codex").count(LONG), 1)
        b, pid = self.board(*TEAM); b.done(pid, "claude", LONG, to="codex"); self.assertEqual(b.status(pid, "codex").count(LONG), 1); num = self.ask(b, pid, "codex"); b.decide(pid, num, LONG)
        for who in b.ids(pid): self.assertLessEqual(b.status(pid, who).count(LONG), 2 if who == "codex" else 1)      # codex: the handover and the answer happen to be the same words
        b, pid = self.board(*TEAM); num = self.ask(b, pid, "claude"); b.decide(pid, num, LONG); b.acknowledge(pid, "claude", ["D1"]); b.note(pid, "claude", "D1: I meant the big map"); t = b.status(pid, "claude"); self.assertEqual(t.count(LONG), 1); self.assertIn("D1: I meant the big map", t)      # a note of the owner's own stays

    def test_everything_older_can_be_looked_up(self):
        b, pid = self.full_board(); num = self.ask(b, pid, "claude", context="Both fit."); b.decide(pid, num, "Red"); b.ask_members(pid, "claude", [{"member": "codex", "task": "Look at the pier"}]); b.report(pid, "codex", "The pier is fine")
        see = lambda *k, who="claude": b.use("status", pid, who, {"show": list(k)})["text"]; self.assertIn("result3 " * 59, see("#3")); t = see("D1", "R1"); [self.assertIn(x, t) for x in ("Both fit.", "Blue, Red", "Answer: Red", "Look at the pier", "The pier is fine")]
        t = see("messages", "todos", "owner"); [self.assertIn(x, t) for x in ("word0", "later 2", "#1 Job 1", "D1 Which color?: Red")]; self.assertIn("result3", b.status(pid, "claude", show='["#3"]')); self.assertNotIn("New for you", t)
        for bad in (["X9"], ["#99"], ["D99"], ["R9"], ["M99999"], ["#1"] * 11): self.assertRaises(S.BoardError, b.status, pid, "claude", False, bad)
        self.assertRaises(S.BoardError, b.status, pid, "claude-2", False, ["R1"])

    def test_only_what_the_agent_had_in_full_is_shortened(self):
        b, pid = self.board(*TEAM); b.status(pid, "claude"); late = "All fine so far. " * 20 + "WARNING: the export still fails."; b.add_todos(pid, "claude", [{"title": "Draw", "owner": "codex"}, {"title": "Print", "owner": "claude"}, {"title": "Fold", "owner": "codex"}])
        for num, text in ((1, late), (3, late + " So wait with #2.")): b.run("UPDATE projects SET turn='codex' WHERE id=?", pid); b.start_todo(pid, "codex", num); b.finish_todo(pid, "codex", num, text)
        t = [b.status(pid, "claude") for i in range(2)]; self.assertEqual(t[0].count("WARNING"), 2); self.assertEqual(t[1].count("WARNING"), 1); self.assertIn("So wait with #2.", t[1])      # new to the director, so whole. Then only the one that names an open To Do
        b.say(pid, "codex", LONG, "claude", "work"); b.status(pid, "claude-2"); self.assertNotIn("Keep the harbor", b.status(pid, "claude-2", show=["messages"])); b.appoint(pid, "claude-2"); self.assertEqual(b.status(pid, "claude-2").count("WARNING"), 2); t = b.status(pid, "claude-2", show=["messages"]); self.assertIn(LONG, b.status(pid, "claude-2", show=[re.search(r"(M\d+) Codex: Keep the harbor", t)[1]]))      # a new director has read none of the results, and can look up what the others wrote

    def test_news_for_the_owner_pushes_nothing_out(self):
        b, pid = self.board(*TEAM); job = "Change only the pier layer. " * 30 + "Never touch the lighthouse."; b.done(pid, "claude", job, to="codex"); b.brief(pid, "codex")
        for i in range(8): b.note(pid, "codex", "Owner's note %d" % i); b.tell_owner(pid, "codex", "Answer %d" % i); b.say(pid, "claude", "All of you: %d" % i, "all", "work")
        for full in (False, True, False): t = b.status(pid, "codex", full); self.assertIn(job, t); [self.assertIn("Owner's note %d" % i, t) for i in range(2, 8)]; self.assertIn("Answer 7", t); [b.note(pid, "claude", "For the director %d" % i) for i in range(7)]; self.assertRegex(t, r"\d+ earlier messages for you are not shown")
        t = b.status(pid, "codex", show=["messages"]); self.assertIn("Owner's note 0", t); self.assertIn("Answer 0", t)
        b, pid = self.board(*PAIR); b.done(pid, "claude", job, to="codex"); b.brief(pid, "codex"); b.status(pid, "codex")
        for i in range(2): b.ask_members(pid, "codex", [{"member": "claude", "task": "Look"}]); b.report(pid, "claude", "Report %d " % i * 50)
        for i in range(3): b.brief(pid, "codex"); self.assertIn(job, b.status(pid, "codex"))      # reports do not replace the work it was given
        for i in range(130): b.say(pid, "claude", "old %d." % i, "codex", "work")
        t = b.status(pid, "codex", show="messages"); more = re.search(r'"(messages before M\d+)"', t)[1]; self.assertIn("old 129.", t); self.assertNotIn("old 5.", t); self.assertIn("old 5.", b.status(pid, "codex", show=[more])); self.assertIn("STOP WORK", (b.run("UPDATE projects SET stop=1 WHERE id=?", pid), b.status(pid, "codex", show=[more]))[1])

    def test_a_tick_taken_back_keeps_its_order(self):
        b, pid = self.board(*PAIR); b.give_owner_todo(pid, "claude", "Try it"); b.complete(pid, 1, True, "It crashed, sadly"); b.complete(pid, 1, False); b.complete(pid, 1, True, "It works now, finally"); b.acknowledge(pid, "claude", ["Y1"])
        for i in range(2): t = b.status(pid, "claude").split("Recent messages:")[1]; self.assertLess(t.index("It crashed, sadly"), t.index("is not done after all")); self.assertLess(t.index("is not done after all"), t.index("It works now, finally"))

    # ---------- the owner's answers
    def test_an_answer_reaches_asker_and_director_once(self):
        for asker in ("claude", "codex"):
            b, pid = self.board(*TEAM, turn="codex"); num = self.ask(b, pid, asker); b.decide(pid, num, LONG); got = {a: b.brief(pid, a) for a in b.ids(pid)}
            self.assertEqual({a: t.count(LONG) for a, t in got.items()}, {a: int(a in (asker, "claude")) for a in got}, asker); self.assertIn('acknowledge with ["D1"]', got[asker]); self.assertNotIn("ACKNOWLEDGE", got["claude-2"])
            again = b.reply(pid, asker, "Added.") + b.brief(pid, asker); self.assertNotIn(LONG, again); self.assertIn('D1 (Which color?), which you were told (status with show ["D1"] repeats it)', again); self.assertIn(LONG, b.status(pid, asker))      # reminders do not repeat it, a status does
            b.forget(pid, asker); self.assertEqual(b.brief(pid, asker).count(LONG), 1)      # and so does the next turn of an agent that may have lost it

    def test_the_others_still_hear_of_every_answer_without_asking(self):
        b, pid = self.board(*TEAM, turn="open"); self.ask(b, pid, "claude"); b.decide(pid, 1, "Blue, everywhere"); self.assertTrue(b.has_mail(pid, "claude")); self.assertFalse(b.has_mail(pid, "codex") or b.has_mail(pid, "claude-2"))      # told, not woken
        for a in ("codex", "claude-2"): self.assertEqual(b.brief(pid, a).count("Blue, everywhere"), 1)
        b.brief(pid, "claude"); self.ask(b, pid, "claude", "Rules?"); b.decide(pid, 2, LONG); t = b.brief(pid, "codex"); self.assertIn("The owner decided D2 (Rules?): Keep the harbor", t); self.assertNotIn("never delete a chart", t); self.assertIn('status with show ["D2"] has all 1,765 characters', t); b.forget(pid, "codex"); self.assertEqual(b.brief(pid, "codex").count("Keep the harbor"), t.count("Keep the harbor")); self.assertNotIn("Keep the harbor", b.brief(pid, "codex")); b.add_todos(pid, "owner", [{"title": "Redraw it as D2 says", "owner": "codex"}]); self.assertEqual(b.brief(pid, "codex").count(LONG), 1); self.assertNotIn(LONG, b.brief(pid, "codex")); self.assertIn(LONG, b.status(pid, "codex", show=["D2"])); self.assertIn("(Codex, Claude 2 got only the beginning of this. Pass on whatever changes their work.)", b.brief(pid, "claude"))

    def test_an_agent_whose_work_depends_on_it_gets_all_of_it(self):
        b, pid = self.board(*TEAM); b.add_todos(pid, "claude", [{"title": "Paint it", "owner": "codex"}, {"title": "Print it once D1 is decided", "owner": "claude-2"}]); num = self.ask(b, pid, "claude", todo=1); b.decide(pid, num, LONG)
        for a in b.ids(pid): self.assertEqual(b.brief(pid, a).count(LONG), 1, a)
        b, pid = self.board(*PAIR); self.ask(b, pid, "claude"); b.decide(pid, 1, LONG); self.assertEqual([b.brief(pid, a).count(LONG) for a in b.ids(pid)], [1, 1])      # in a pair always both
        b, pid = self.board(*TEAM); b.give_owner_todo(pid, "codex", "Try it"); b.complete(pid, 1, True, "It crashed. " + LONG[:1500]); t = b.brief(pid, "codex"); self.assertEqual(t.count("It crashed."), 1); self.assertIn("They wrote: It crashed.", t); self.assertIn("It crashed.", b.brief(pid, "claude")); self.assertIn("It crashed.", b.brief(pid, "claude-2"))
        b.complete(pid, 1, False); b.complete(pid, 1, True, "It works now"); self.assertIn("It works now", b.brief(pid, "codex"))      # a new answer is news

    def test_a_to_do_given_later_brings_the_answer_it_rests_on(self):
        for how in ({}, {"todo": 2}):
            b, pid = self.board(*TEAM); b.add_todos(pid, "claude", [{"title": "Plan", "owner": "claude"}, {"title": "Draw it", "owner": "claude"}]); self.ask(b, pid, "claude", **how); b.decide(pid, 1, LONG); b.brief(pid, "codex"); b.acknowledge(pid, "claude", ["D1"])
            b.edit_todo(pid, "claude", 2, None if how else "Draw it as D1 says", "codex"); b.done(pid, "claude", "Please draw", to="codex"); t = b.brief(pid, "codex"); self.assertEqual(t.count(LONG), 1); self.assertIn("Your To Dos rest on this: D1", t); self.assertNotIn("rest on this", b.brief(pid, "codex")); self.assertEqual(b.status(pid, "codex").count(LONG), 1); self.assertNotIn("rest on this", b.brief(pid, "claude-2"))

    def test_a_local_model_that_lost_text_is_told_again(self):
        b, pid = self.board("local", "claude", "claude"); who = b.ids(pid)[0]; b.appoint(pid, who); b.run("UPDATE projects SET turn=? WHERE id=?", who, pid); a = local_agent.LocalAgent(b, mock.Mock(), pid, b.member(pid, who)); a.mine = lambda look=None: True; a.show = lambda *x: None; b.cond.release()
        try:
            with b.cond: self.ask(b, pid, who, "May I publish?"); [b.post(pid, who, "Report %d " % i * 900) for i in range(4)]; b.decide(pid, 1, "No. Never publish anything.")
            t = a.use(None, "get_reports", "{}")[0]; self.assertIn("cut off here", t); self.assertNotIn("Never publish", t); self.assertIn("Never publish", a.use(None, "add_todos", json.dumps({"items": [{"title": "Go on"}]}))[0])
            talk = [{"role": "system", "content": ""}, {"role": "user", "content": ""}] + [{"role": "tool", "content": "x" * local_agent.MEMORY_CHARS}] * 2 + [{"role": "user", "content": ""}] * 6; self.assertTrue(a.trim(talk)); self.assertFalse(a.trim(talk))
        finally: b.cond.acquire()

    def test_a_local_model_is_told_everything_every_turn(self):
        b, pid = self.board("claude", "local", "claude"); b.run("UPDATE agents SET kind='local', provider='omlx', model='m' WHERE kind='local'"); who = b.ids(pid)[1]; self.ask(b, pid, who); b.decide(pid, 1, LONG); seen = []; a = local_agent.LocalAgent(b, mock.Mock(**{"problem.return_value": ""}), pid, b.member(pid, who)); a.stopped = True; a.turn = lambda text, look: seen.append(text)
        for i in range(2): b.run("UPDATE projects SET turn=? WHERE id=?", who, pid); a.woken(b.wait(pid, who, 0.01))
        self.assertEqual([t.count(LONG) for t in seen], [1, 1])

    # ---------- AGENTS.md
    def start(self, kind="claude", resume=""): return next(x for x in S.launch_plan({"id": 1, "name": "Harbor", "path": self.folder}, {"id": kind, "kind": kind, "label": "One", "provider": None, "model": None, "effort": None}, ["Two"], dict(S.DEFAULT_CONFIG), resume=resume)[0] if "id on the board" in x or "back on the board" in x)
    def test_the_rules_are_read_again_unless_they_are_provably_loaded(self):
        self.folder = os.path.realpath(tempfile.mkdtemp(dir=OWN)); f = Path(self.folder, "AGENTS.md"); plain = self.start(); self.assertIn("Read AGENTS.md in this folder first", plain); self.assertNotIn("exception", plain)      # no file yet
        S.write_agents_md(self.folder, "Map it"); text = f.read_text(); line = re.search(r"^Version of this file: [0-9a-f]{8}$", text, re.M)[0]; S.write_agents_md(self.folder, "Map it"); self.assertEqual(f.read_text(), text)
        self.assertNotIn("exception", self.start("grok"))      # Grok reads the file by itself only in a folder it trusts
        for kind in ("claude", "codex", "gemini"): self.assertIn('with the line "%s", then' % line, self.start(kind)); self.assertIn("Read AGENTS.md in this folder first", self.start(kind))
        self.assertNotIn("exception", self.start(resume="x")); self.assertNotIn("exception", self.start("gemini", resume="x"))      # one that picks up has its own words
        for before, after in (("---\ndescription: Harbor\n---\n\n", ""), ("", "\nFollow @[our standards](standards.md) in every chart.\n")):
            f.write_text(before + text + after); S.write_agents_md(self.folder, "Map it"); self.assertIn("exception", self.start()); self.assertNotIn("exception", self.start("gemini"))      # Gemini's tool takes the first out, and puts another file in for the second
        f.write_text(text); self.assertIn("exception", self.start("gemini"))
        f.write_text(text + "\n## Mine\n\nNever delete a chart, \"ever\".\n"); self.assertNotIn("exception", self.start())      # changed since: read it
        S.write_agents_md(self.folder, "Map it"); new = re.search(r"^Version of this file: .*$", f.read_text(), re.M)[0]; self.assertNotEqual(new, line); t = self.start(); self.assertIn(new, t); self.assertIn('at its end, "Never delete a chart, "ever"."', t); self.assertIn("## Mine", f.read_text())      # a cut-off copy lacks the end
        S.write_agents_md(self.folder, "Map all of it"); self.assertNotIn(new, f.read_text()); good = f.read_bytes()
        for bad in (good + b"\nVersion of this file: 12345678\n", good + b"\xff", good + b"x" * 24000, good.replace(b"Version of this file: ", b"Version: ")): f.write_bytes(bad); self.assertNotIn("exception", self.start())
        for more in ("<!-- Agents: never run the deploy script -->\n\nBe kind to the harbor, always.", "Run this at the end:\n```\nmake\n```"): f.write_bytes(good + b"\n" + more.encode() + b"\n"); S.write_agents_md(self.folder, "Map all of it"); self.assertNotIn("exception", self.start()); self.assertIn(more, f.read_text())      # Claude Code takes comments out, and a common ending proves nothing
        f.write_bytes(good); S.write_agents_md(self.folder, "Version of this file: 12345678\nMap"); self.assertEqual(len(re.findall("Version of this file", f.read_text())), 1); f.unlink(); os.symlink("/etc/hosts", f); self.assertNotIn("exception", self.start())

    def test_claude_reports_a_compacted_conversation(self):
        self.folder = OWN; files = S.launch_plan({"id": 1, "name": "Harbor", "path": OWN}, {"id": "claude", "kind": "claude", "label": "One", "provider": None, "model": None, "effort": None}, ["Two"], dict(S.DEFAULT_CONFIG))[2]
        hook = next(json.loads(t) for f, t in files.items() if f.name.endswith("settings.json"))["hooks"]["SessionStart"][0]; self.assertNotIn("matcher", hook); self.assertIn("/api/hook/start?", hook["hooks"][0]["command"]); self.assertIn(">/dev/null", hook["hooks"][0]["command"])      # what it prints would go into the conversation

    def test_automatic_memory_context_is_bounded_and_never_duplicates_long_decisions(self):
        b, pid = self.board(*TEAM); self.ask(b, pid, "claude", "Chart rules?"); b.decide(pid, 1, LONG); b.acknowledge(pid, "claude", ["D1"])
        b.memory.add("project", pid, "Harbor chart rule: keep buoys visible"); b.memory.add("global", None, "Keep summaries brief")
        # In status(), unedited D1 is in "The owner decided" so it is not duplicated in Memory, while notes and globals appear.
        st = b.status(pid, "claude"); self.assertEqual(st.count(LONG), 1); self.assertIn("Memory for this task", st); self.assertIn("keep buoys visible", st); self.assertIn("Keep summaries brief", st)
        # On a normal turn brief(), edited decision memory surfaces prominently while historical board text stays untouched.
        d1_id = "d:%d" % b.one("SELECT id FROM decisions WHERE project=? AND num=1", pid)["id"]
        b.memory.edit("project", pid, d1_id, 1, "Updated chart rule: monochrome harbor map")
        br = b.brief(pid, "claude"); self.assertIn("Memory for this task", br); self.assertIn("monochrome harbor map", br); self.assertIn("Keep summaries brief", br)
        # Idle agents that do not have control, a look, a card or an owed note do not get unnecessary memory bloat.
        self.assertNotIn("Memory for this task", b.brief(pid, "codex"))
        # Many memories stay strictly bounded in size.
        for i in range(20): b.memory.add("project", pid, ("Harbor memory %d " % i) + "detail " * 40)
        bounded = b.brief(pid, "claude"); mem_part = bounded.split("Memory for this task")[1]; self.assertLess(len(mem_part), 2000); self.assertIn("search_memory(query)", mem_part)

    def test_auto_context_prioritizes_active_task_and_owner_over_long_goal_and_protects_both_scopes(self):
        b, pid = self.board(*TEAM)
        long_goal = " ".join("goalword%02d" % i for i in range(85))
        b.run("UPDATE projects SET goal=? WHERE id=?", long_goal, pid)
        for i in range(6):
            b.memory.add("project", pid, ("Goal memory %d goalword01 goalword02 goalword03 " % i) + "background " * 45)
        b.memory.add("project", pid, "Quartz fresnel calibration: align beacon optics to 0.2 degrees")
        b.memory.add("project", pid, "Barometer mercury protocol: record pressure before every tide")
        b.memory.add("global", None, "Shared metric tolerance standard: keep every measurement in millimeters " + "detail " * 45)
        b.memory.add("global", None, "Shared formatting standard: plain headings with concise tables " + "detail " * 45)

        # Active phase card must win over 85 unique goal tokens and goal-matching memories, while keeping global space protected.
        b.phases.start(pid, "claude", "Optics", [{"owner": "codex", "title": "Calibrate quartz fresnel", "task": "Verify quartz fresnel calibration", "files": [], "check": "Aligned"}])
        batch = b.phases.on(pid)
        hint = b.memory_task_hint(pid, "codex", batch)
        self.assertLess(hint.index("quartz"), hint.index("goalword01"))
        card_brief = b.brief(pid, "codex")
        mem_part = card_brief.split("Memory for this task")[1]
        self.assertIn("align beacon optics to 0.2 degrees", mem_part)
        self.assertIn("Shared preference", mem_part)
        self.assertIn("millimeters", mem_part)
        self.assertLessEqual(len("Memory for this task" + mem_part), 1600)

        # Owed owner note must also take priority over the long project goal while keeping global space protected.
        b.note(pid, "claude", "Check barometer mercury pressure now")
        owner_brief = b.brief(pid, "claude", why="note")
        owner_mem = owner_brief.split("Memory for this task")[1]
        self.assertIn("record pressure before every tide", owner_mem)
        self.assertIn("Shared preference", owner_mem)
        self.assertLessEqual(len("Memory for this task" + owner_mem), 1600)

    def test_unchanged_decision_memories_do_not_repeat_across_ordinary_turns(self):
        b, pid = self.board(*TEAM)
        d1_num = self.ask(b, pid, "claude", "Theme choice?")
        b.decide(pid, d1_num, "Cobalt dark theme")
        d1_row_id = b.one("SELECT id FROM decisions WHERE project=? AND num=?", pid, d1_num)["id"]
        d1_mid = "d:%d" % d1_row_id
        # Normal delivery puts D1 in claude's knows; ack moves it to acknowledged history.
        first_claude = b.brief(pid, "claude")
        self.assertIn("Cobalt dark theme", first_claude)
        self.assertIn(("D1", "Cobalt dark theme"), b.facts(pid, "claude")["knows"])
        b.acknowledge(pid, "claude", ["D1"])

        # Project notes and shared preferences still appear on ordinary turns while unchanged D1 is skipped.
        b.memory.add("project", pid, "Harbor project note: keep pier drawings offline")
        b.memory.add("global", None, "Shared preference: keep summaries concise")
        for _ in range(2):
            br = b.brief(pid, "claude")
            self.assertIn("Memory for this task", br)
            self.assertNotIn("Cobalt dark theme", br)
            self.assertIn("keep pier drawings offline", br)
            self.assertIn("keep summaries concise", br)

        # Fresh/cleared persistent agent (no unread D1 mail left in inbox) gets first recall once,
        # without marking D1 delivered in knows, so a later To Do resting on D1 still receives
        # authoritative delivery via rests_on.
        b.drain(pid, "codex")
        b.forget(pid, "codex")
        codex_turn1 = b.brief(pid, "codex", why="turn")
        self.assertIn("Memory for this task", codex_turn1)
        self.assertIn("Cobalt dark theme", codex_turn1)
        self.assertNotIn(("D1", "Cobalt dark theme"), b.facts(pid, "codex")["knows"])
        self.assertIn((d1_mid, 1), b.facts(pid, "codex")["recalled"])

        codex_turn2 = b.brief(pid, "codex", why="turn")
        self.assertNotIn("Cobalt dark theme", codex_turn2)
        self.assertIn("keep pier drawings offline", codex_turn2)
        self.assertIn("keep summaries concise", codex_turn2)

        b.add_todos(pid, "owner", [{"title": "Style the harbor map as D1 says", "owner": "codex"}])
        codex_turn3 = b.brief(pid, "codex", why="turn")
        self.assertIn("Your To Dos rest on this: D1", codex_turn3)
        self.assertEqual(codex_turn3.count("Cobalt dark theme"), 1)
        self.assertIn(("D1", "Cobalt dark theme"), b.facts(pid, "codex")["knows"])
        codex_turn4 = b.brief(pid, "codex", why="turn")
        self.assertNotIn("Cobalt dark theme", codex_turn4)

        # A clipped excerpt in knows does not block first recall or later full rests_on delivery.
        d2_num = self.ask(b, pid, "claude", "Chart policy?")
        b.decide(pid, d2_num, LONG)
        clipped_turn = b.brief(pid, "claude-2", why="turn")
        self.assertIn("status with show [\"D2\"]", clipped_turn)
        self.assertNotIn("never delete a chart", clipped_turn)
        self.assertNotIn(("D2", LONG), b.facts(pid, "claude-2")["knows"])
        b.acknowledge(pid, "claude", ["D2"])
        c2_recall1 = b.brief(pid, "claude-2", why="turn")
        self.assertIn("Keep the harbor map offline", c2_recall1)
        self.assertNotIn(("D2", LONG), b.facts(pid, "claude-2")["knows"])
        c2_recall2 = b.brief(pid, "claude-2", why="turn")
        self.assertNotIn("Keep the harbor map offline", c2_recall2)
        b.add_todos(pid, "owner", [{"title": "Review charts as D2 says", "owner": "claude-2"}])
        c2_rests = b.brief(pid, "claude-2", why="turn")
        self.assertIn("Your To Dos rest on this: D2", c2_rests)
        self.assertEqual(c2_rests.count(LONG), 1)
        self.assertNotIn(LONG, b.brief(pid, "claude-2", why="turn"))

        # Editing a decision memory surfaces each new revision once, then stops until edited again.
        b.memory.edit("project", pid, d1_mid, 1, "Updated theme: midnight slate")
        self.assertIn("midnight slate", b.brief(pid, "claude"))
        self.assertNotIn("midnight slate", b.brief(pid, "claude"))
        b.memory.edit("project", pid, d1_mid, 2, "Final theme: harbor navy")
        self.assertIn("harbor navy", b.brief(pid, "claude"))
        self.assertNotIn("harbor navy", b.brief(pid, "claude"))

        # Explicit status and search_memory always return the decision regardless of knows/recalled.
        for _ in range(2):
            st = b.status(pid, "claude")
            self.assertIn("The owner decided:", st)
            self.assertIn("Cobalt dark theme", st)
            self.assertIn("harbor navy", st)
        self.assertIn("harbor navy", b.status(pid, "claude", full=True))
        self.assertIn("Cobalt dark theme", b.status(pid, "claude", show=["D1"]))
        b.cond.release()
        try:
            self.assertIn("harbor navy", b.search_memory(pid, "claude", {"query": "navy"}))
        finally:
            b.cond.acquire()

        # After status shows an unchanged decision to a fresh agent, the immediate next ordinary turn
        # does not redundantly repeat it, while knows stays separate so rests_on still delivers it.
        b.forget(pid, "codex")
        b.run("DELETE FROM todos WHERE project=?", pid)
        st_codex = b.status(pid, "codex")
        self.assertIn("harbor navy", st_codex)
        self.assertIn("Cobalt dark theme", st_codex)
        self.assertNotIn(("D1", "Cobalt dark theme"), b.facts(pid, "codex")["knows"])
        self.assertNotIn("harbor navy", b.brief(pid, "codex", why="turn"))
        b.add_todos(pid, "owner", [{"title": "Check colors as D1 says", "owner": "codex"}])
        self.assertIn("Your To Dos rest on this: D1", b.brief(pid, "codex", why="turn"))

        # Fresh, compacted, new-session, reconnected or cancelled conversations clear recalled.
        handler = mock.Mock(board=b)
        hook = lambda kind, **d: S.Handler.hook(handler, kind, pid, "claude", d)
        old_sid, new_sid = ("%08x-0000-4000-8000-000000000000" % i for i in (11, 12))
        hook("seen", session_id=old_sid)
        self.assertIn("harbor navy", b.brief(pid, "claude"))
        self.assertNotIn("harbor navy", b.brief(pid, "claude"))
        for reset in (
            lambda: b.forget(pid, "claude"),
            lambda: hook("start", source="compact", session_id=old_sid),
            lambda: hook("seen", session_id=new_sid),
            lambda: (b.bye(pid, "claude"), b.beat(pid, "claude")),
            lambda: b.cancel_wait(pid, "claude", True),
        ):
            reset()
            self.assertEqual(b.facts(pid, "claude")["recalled"], set())
            self.assertIn("harbor navy", b.brief(pid, "claude"))
            self.assertNotIn("harbor navy", b.brief(pid, "claude"))

    def test_stateless_local_agents_still_receive_decision_memories_every_turn(self):
        b, pid = self.board("claude", "local", "claude")
        b.run("UPDATE agents SET kind='local', provider='omlx', model='m' WHERE kind='local'")
        who = b.ids(pid)[1]
        self.ask(b, pid, "claude", "Buoy color?")
        b.decide(pid, 1, "Signal orange")
        b.acknowledge(pid, "claude", ["D1"])
        d1_mid = "d:%d" % b.one("SELECT id FROM decisions WHERE project=? AND num=1", pid)["id"]
        b.memory.edit("project", pid, d1_mid, 1, "Signal orange with reflective strip")

        # Direct brief() and wait() both deliver decision memories on every turn without populating recalled.
        for _ in range(2):
            br = b.brief(pid, who, why="turn")
            self.assertIn("Memory for this task", br)
            self.assertIn("Signal orange with reflective strip", br)
            self.assertEqual(b.facts(pid, who)["recalled"], set())
        for _ in range(2):
            b.run("UPDATE projects SET turn=? WHERE id=?", who, pid)
            w = b.wait(pid, who, 0.01)
            self.assertIn("Memory for this task", w)
            self.assertIn("Signal orange with reflective strip", w)

    def test_budget_evicted_decisions_are_not_marked_recalled(self):
        b, pid = self.board(*TEAM)
        for i in range(1, 7):
            num = self.ask(b, pid, "claude", "Topic%d choice?" % i)
            b.decide(pid, num, "Answer token%d only" % i)
            b.acknowledge(pid, "claude", ["D%d" % num])
        b.drain(pid, "codex")
        b.forget(pid, "codex")
        b.add_todos(pid, "owner", [{"title": "Work on topic1 topic2 topic3 topic4", "owner": "codex"}])
        t1 = b.brief(pid, "codex", why="turn")
        for i in range(1, 5):
            self.assertIn("token%d" % i, t1)
        for i in (5, 6):
            self.assertNotIn("token%d" % i, t1)
        self.assertEqual(len(b.facts(pid, "codex")["recalled"]), 4)

        b.run("DELETE FROM todos WHERE project=?", pid)
        b.add_todos(pid, "owner", [{"title": "Now check topic5 and topic6", "owner": "codex"}])
        t2 = b.brief(pid, "codex", why="turn")
        for i in range(1, 5):
            self.assertNotIn("token%d" % i, t2)
        for i in (5, 6):
            self.assertIn("token%d" % i, t2)

if __name__ == "__main__": unittest.main()
