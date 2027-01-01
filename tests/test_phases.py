"""Phases: several members of a team at work at the same time, each on a card of its own, and the director who checks all of them."""
import atexit, json, os, random, shutil, sqlite3, sys, tempfile, threading, time, unittest, unittest.mock as mock
from pathlib import Path
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), os.environ.get("BOARD_APP") or str(HERE.parent / "src")]
OWN = tempfile.mkdtemp(); atexit.register(shutil.rmtree, OWN, True); os.makedirs(OWN + "/home")
os.environ.update(BOARD_DATA=OWN + "/data", BOARD_HOME=OWN + "/home", HOME=OWN + "/home")      # for good: what is said about a model depends on what is in there
import local_agent as L
import server as S
import test_board as B
from test_board import Agent, post, state
from test_local import MODEL, Model
SIX = ("claude", "codex", "gemini", "claude", "codex", "gemini")      # claude directs codex, gemini, claude-2, codex-2 and gemini-2
GONE = S.RETURN_AFTER + 1

def card(owner, title, *files, **more): return dict({"owner": owner, "title": title, "task": "Do %s." % title, "files": list(files), "check": "%s is right" % title}, **more)
def yes(*nums): return [{"number": n, "verdict": "accept", "note": "Read it"} for n in nums]
def back(num, note="Not right yet", **more): return dict({"number": num, "verdict": "return", "note": note}, **more)
def drop(num, note="Not needed"): return {"number": num, "verdict": "drop", "note": note}

class Phase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True); self.dir = Path(self.tmp) / "Harbor"; self.dir.mkdir()
        for p in (mock.patch.object(S, "notify", lambda *a: None), mock.patch.object(S, "TOO_SOON", 0), mock.patch.object(S, "PAUSE_AFTER", 0)): p.start(); self.addCleanup(p.stop)

    # ---------- a board in memory ----------
    def board(self, *kinds, path=":memory:"):
        kinds = kinds or SIX; self.b = b = S.Board(path); b.cond.acquire(); b.opened = 0
        self.pid = pid = S.add_project(b, str(self.dir), "Map the harbor", [{"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None} for k in kinds], 0)
        b.run("UPDATE projects SET phase='working', planners='[]' WHERE id=?", pid); [b.beat(pid, a) for a in b.ids(pid)]; [b.drain(pid, a) for a in b.ids(pid)]; return b
    def go(self, who, tool, /, **a): r = self.b.use(tool, self.pid, who, a); self.listens = bool(r.get("wait")); return r["text"]
    def no(self, words, who, tool, /, **a):
        with self.assertRaises(S.BoardError) as e: self.b.use(tool, self.pid, who, a)
        self.assertIn(words, str(e.exception)); return str(e.exception)
    def hear(self, who): self.b.beat(self.pid, who); return self.b.wait(self.pid, who, 0)
    def begin(self, *cards, name="Offline"): return self.go("claude", "start_phase", name=name, cards=list(cards))
    def work(self, who, num, result="Done and read"): self.go(who, "start_todo", number=num); return self.go(who, "finish_todo", number=num, result=result)
    def states(self): return {c["number"]: c["state"] for c in self.view()["cards"]}
    def view(self): return self.b.snapshot()["projects"][0]["batch"]
    def lose(self, who, down=""): self.b.facts(self.pid, who).update(seen=0, down=down); self.b.phases.watch(self.b.project(self.pid), S.RETURN_AFTER); g = self.b.phases.gone_since; g.update({k: v - GONE for k, v in g.items() if v and k == (self.pid, who)}); self.b.phases.watch(self.b.project(self.pid), S.RETURN_AFTER)
    def watch(self): self.b.phases.watch(self.b.project(self.pid), S.RETURN_AFTER)
    def write(self, name, text="x"): f = self.dir / name; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(text)
    def said(self): return [m["body"] for m in self.b.q("SELECT body FROM messages")]

    def test_six_cards_and_five_workers(self):
        b = self.board(); self.write("ui/Compare.swift"); self.write("notes.md"); team = b.ids(self.pid)
        said = self.begin(card("codex", "compare", "ui/Compare.swift"), card("gemini", "sync", "sync/"), card("claude-2", "words", "README.md"), card("codex-2", "look"), card("gemini-2", "icon", "icon.svg"), card("codex", "print", "print.py"))
        self.assertIn("Phase 1 began: #1 compare (Codex)", said); self.assertTrue(self.listens); self.assertIsNone(self.hear("claude")); self.assertEqual(b.project(self.pid)["turn"], "claude"); self.assertEqual(set(self.states().values()), {"queued"})
        texts = {a: self.hear(a) for a in team[1:]}; self.assertIn("Phase 1 · #1 compare\nDo compare.\nWrite only ui/Compare.swift.", texts["codex"]); self.assertIn("Read only.", texts["codex-2"]); self.assertNotIn("#6", texts["codex"])
        for a, text in texts.items(): self.assertEqual([t for t in ("compare", "sync", "words", "look", "icon") if "Do %s." % t in text], [{"codex": "compare", "gemini": "sync", "claude-2": "words", "codex-2": "look", "gemini-2": "icon"}[a]]); self.assertNotIn("Team, by id", text); self.assertLess(len(text), 420)
        for a, n in zip(team[1:], (1, 2, 3, 4, 5)): self.assertIn("Started #%d" % n, self.go(a, "start_todo", number=n))
        self.assertEqual(sum(a["running"] for a in b.snapshot()["projects"][0]["agents"].values()), 5); self.assertEqual(self.states()[6], "queued"); self.no("still on #1", "codex", "start_todo", number=6)
        self.write("ui/Compare.swift", "longer"); self.write("sync/new.py"); self.write("notes.md", "someone else")
        for a, n in (("gemini", 2), ("claude-2", 3), ("codex-2", 4), ("gemini-2", 5)): self.assertEqual(self.go(a, "finish_todo", number=n, result="r%d" % n), "#%d is in. Call wait." % n); self.assertIsNone(self.hear("claude")); self.assertIsNone(self.hear(a))
        text = self.go("codex", "finish_todo", number=1, result="Both fit"); self.assertIn("Your next card:\n\nPhase 1 · #6 print", text); self.no("Wait for every card", "claude", "check_cards", cards=yes(2)); self.assertIsNone(self.hear("claude")); self.work("codex", 6)
        text = self.hear("claude"); self.assertIn("All 6 cards are in. Check each yourself.", text); self.assertIn("#1 Codex · compare · Both fit\nChanged under this card: ui/Compare.swift\n", text); self.assertIn("Changed under this card: sync/new.py", text); self.assertIn("Changed, but on no card: notes.md\nFile changes do not identify the writer.", text)
        v = self.view(); self.assertEqual((v["stage"], v["outside"], v["incomplete"], v["waiting"], v["number"], v["name"]), ("review", ["notes.md"], False, [], 1, "Offline")); self.assertEqual(set(v), {"number", "name", "stage", "waiting", "cards", "outside", "incomplete"}); self.assertEqual(set(v["cards"][0]), {"number", "owner", "state", "seconds", "since", "reason", "attempt"})
        self.assertTrue(all(t["status"] == "open" for t in b.todos(self.pid))); self.no("before assigning", "claude", "start_phase", name="Two", cards=[card("codex", "more")])
        text = self.go("claude", "check_cards", cards=yes(1, 2, 3)); self.assertIn("Still to check: #4, #5, #6", text); self.assertFalse(self.listens); text = self.go("claude", "check_cards", cards=yes(4, 5, 6)); self.assertIn("Phase 1 is finished, and you have control", text); self.assertFalse(self.listens)
        self.assertNotIn("batch", b.snapshot()["projects"][0]); self.assertTrue(all(t["status"] == "done" for t in b.todos(self.pid))); self.assertEqual(b.todo(self.pid, 1)["note"], "Both fit\nChecked by Claude: Read it"); self.assertIn("Phase 1, Offline, is finished: accepted #1, #2, #3, #4, #5, #6. Changed, but on no card: notes.md.", self.said())
        self.assertIn("YOU HAVE CONTROL", self.hear("claude")); self.assertIn("Phase 2 began", self.begin(card("codex", "more"))); self.assertIn("Phase 2 · #7", self.hear("codex"))

    def test_a_card_that_comes_back_twice(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.work("codex", 1); self.work("gemini", 2); self.hear("claude")
        self.assertIn("Still to check: #1", self.go("claude", "check_cards", cards=[back(2, "The pier is missing")])); self.assertEqual(self.states(), {1: "submitted", 2: "returned"}); self.assertIsNone(self.hear("gemini")); self.no("returned already", "claude", "check_cards", cards=yes(2))      # it goes out after the last verdict
        self.assertEqual(self.go("claude", "check_cards", cards=yes(1)), "Noted: #1 accepted."); self.assertTrue(self.listens); self.assertEqual(self.states(), {1: "accepted", 2: "queued"}); self.assertEqual(self.view()["stage"], "revising"); self.assertIsNone(self.hear("claude")); self.assertIsNone(self.hear("codex"))
        self.assertIn("Returned · The pier is missing", self.hear("gemini")); self.work("gemini", 2); self.assertIn("Already checked: #1 accepted.", self.hear("claude")); self.go("claude", "check_cards", cards=[back(2, "Its name too", files=["b", "c"])]); self.assertTrue(self.listens)
        text = self.hear("gemini"); self.assertIn("Returned · Its name too", text); self.assertIn("Write only b, c.", text); self.assertEqual([c["attempt"] for c in self.view()["cards"]], [1, 3]); self.assertEqual(self.view()["cards"][1]["reason"], "Its name too"); self.work("gemini", 2); self.assertIn("finished", self.go("claude", "check_cards", cards=yes(2)))

    def test_a_card_that_waits_for_the_owner_holds_the_phase(self):
        b = self.board("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c"), card("gemini", "four", "d")); self.go("codex", "start_todo", number=1); self.go("gemini", "start_todo", number=2)
        self.no("not yours", "gemini", "ask_owner", question="Blue?", todo_number=1); self.assertIn("The phase waits for the answer", self.go("codex", "ask_owner", question="Blue?", options=["Yes"], todo_number=1)); self.assertEqual(self.states(), {1: "blocked", 2: "running", 3: "queued", 4: "queued"}); self.assertEqual(self.view()["waiting"], ["D1"])
        self.no("then wait for the owner to answer D1", "codex", "start_todo", number=3); self.assertIsNone(self.hear("codex")); self.assertIn("waits for the owner to answer D1. Call wait", self.go("gemini", "finish_todo", number=2, result="ok")); self.assertIsNone(self.hear("gemini")); self.assertIsNone(self.hear("claude"))      # nobody was stopped, nothing new begins
        for verdict in (back(1), drop(1), yes(1)[0]): self.no("#1 is waiting for the owner", "claude", "check_cards", cards=[verdict])
        self.no("part of phase 1", "claude", "edit_todo", number=1, status="dropped"); b.decide(self.pid, 1, "Yes"); self.assertIsNone(self.hear("claude")); text = self.hear("codex"); self.assertIn("The owner decided D1 (Blue?): Yes", text); self.assertIn("acknowledge", text); self.assertIn("#1 one", text)
        self.go("codex", "acknowledge", items=["D1"]); self.work("codex", 1); self.work("codex", 3)
        # the last card comes in just as somebody asks: for its own card that is in already
        self.work("gemini", 4); self.go("codex", "give_owner_todo", title="Try the print", todo_number=3); self.assertIsNone(self.hear("claude")); self.assertEqual((self.states()[3], self.view()["stage"], self.view()["waiting"]), ("blocked", "working", ["Y1"])); b.complete(self.pid, 1, True, "It is upside down"); self.assertIsNone(self.hear("claude"))
        self.assertIn("It is upside down", self.hear("codex")); b.complete(self.pid, 1, False); self.assertEqual(self.states()[3], "blocked"); b.complete(self.pid, 1, True, "Now it is fine"); self.hear("codex"); self.go("codex", "acknowledge", items=["Y1"]); self.work("codex", 3); self.assertIn("All 4 cards are in", self.hear("claude"))
        # the director asks while it checks: the answer wakes the director, and nobody else
        self.go("claude", "ask_owner", question="Keep it?", todo_number=1); self.no("Wait for every card", "claude", "check_cards", cards=yes(2)); self.assertIsNone(self.hear("claude")); b.decide(self.pid, 2, "Keep it"); self.assertIsNone(self.hear("codex")); self.assertIn("Keep it", self.hear("claude")); self.go("claude", "acknowledge", items=["D2"]); self.assertIn("finished", self.go("claude", "check_cards", cards=yes(1, 2, 3, 4)))

    def test_a_stuck_card_goes_to_someone_else(self):
        b = self.board("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c")); self.no("Start it with start_todo", "codex", "done", message="Finished"); self.go("codex", "start_todo", number=1); self.go("gemini", "start_todo", number=2)
        self.assertIn("went back to Claude", self.go("codex", "done", message="I need b as well")); self.assertTrue(self.listens); text = self.hear("claude"); self.assertIn("#1 is stuck. The others go on.\n#1 Codex · one · Stuck: I need b as well", text); self.assertIn("Team, by id", text); self.assertIsNone(self.hear("claude")); self.assertIsNone(self.hear("claude"))      # told once
        self.assertIn("#3 three", self.hear("codex")); self.no("not handed in", "claude", "check_cards", cards=yes(1)); self.no("Cards #1 and #2 both claim b. Please combine them into one card.", "claude", "check_cards", cards=[back(1, files=["a", "b"])]); self.no("Choose an available member", "claude", "check_cards", cards=[back(1, owner="claude")])
        self.assertIn("returned", self.go("claude", "check_cards", cards=[back(1, "a is enough", owner="claude-2")])); self.assertTrue(self.listens); self.assertIn("Returned · a is enough", self.hear("claude-2")); self.no("Work only on #3", "codex", "finish_todo", number=1, result="Late"); self.no("Work only on #3", "codex", "start_todo", number=1)
        self.work("claude-2", 1); self.work("codex", 3); self.no("not yours now", "codex", "finish_todo", number=1, result="Later"); self.go("gemini", "finish_todo", number=2, result="ok"); self.go("claude", "check_cards", cards=yes(1, 2, 3)); self.assertEqual(b.todo(self.pid, 1)["owner"], "claude-2")

    def test_a_worker_that_is_gone(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c")); self.go("codex", "start_todo", number=1); b.facts(self.pid, "codex").update(seen=0); self.watch(); self.assertEqual(self.states()[1], "running"); self.lose("codex", "Its Terminal closed")
        self.assertEqual(self.states(), {1: "stuck", 2: "queued", 3: "stuck"}); text = self.hear("claude"); self.assertIn("#1, #3 are stuck", text); self.assertIn("Its Terminal closed", text); self.assertIsNone(self.hear("claude")); self.no("not available", "claude", "check_cards", cards=[back(1)])
        b.facts(self.pid, "codex").update(down=""); self.hear("codex"); self.watch(); self.assertEqual(self.states()[1], "queued"); self.assertIn("begun before", self.hear("codex"))      # it is back, and goes on by itself
        self.lose("codex"); self.assertEqual(self.states()[1], "stuck"); self.assertIn("stuck", self.hear("claude")); self.go("claude", "check_cards", cards=[back(1, owner="gemini"), drop(3, "The print can wait")]); self.assertEqual(self.states(), {1: "queued", 2: "queued", 3: "dropped"}); self.assertIn("Claude dropped #3 three: The print can wait", self.said())
        self.work("gemini", 1); self.work("gemini", 2); self.assertIn("All 3 cards", self.hear("claude")); self.assertIn("dropped #3", (self.go("claude", "check_cards", cards=yes(1, 2)), self.said()[-1])[1])

    def test_a_worker_that_has_to_sign_in_again(self):
        """It is still open and may go on by itself, so nobody else gets its card before it is closed."""
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.go("codex", "start_todo", number=1); ask = b.approvals.add(self.pid, "codex", source="notice", kind="window", text="", title="Codex needs you to sign in again", why=S.approvals.GO_ON)
        self.watch(); self.assertEqual(self.states()[1], "running"); b.phases.gone_since[(self.pid, "codex")] -= GONE; self.watch(); self.assertIn("sign in again", self.hear("claude")); self.no("Wait for Codex to stop before reassigning #1", "claude", "check_cards", cards=[back(1, owner="gemini")]); self.no("sign in again", "claude", "check_cards", cards=[back(1)])
        self.assertIsNone(self.hear("claude")); b.approvals.settle(self.pid, ask); self.watch(); self.assertEqual(self.states()[1], "queued"); self.go("codex", "start_todo", number=1); ask = b.approvals.add(self.pid, "codex", source="notice", kind="window", text="", title="Codex needs you to sign in again", why=S.approvals.GO_ON); self.watch(); b.phases.gone_since[(self.pid, "codex")] -= GONE; self.watch(); self.hear("claude")
        b.facts(self.pid, "codex").update(seen=0); self.go("claude", "check_cards", cards=[back(1, owner="gemini")]); self.assertIn("#1 one", self.hear("gemini"))

    def test_no_file_on_two_cards(self):
        b = self.board("claude", "codex", "gemini"); self.write("Ui/Map.swift"); os.symlink(self.dir / "Ui", self.dir / "link"); full = str(self.dir / "Ui/Map.swift")
        for x, y in (("a.md", "a.md"), ("a.md", "A.MD"), ("caf\u00e9.md", "cafe\u0301.md"), ("Ui/", "ui/map.swift"), ("Ui", "Ui/Map.swift"), ("Ui/Map.swift", full), ("link/Map.swift", "Ui/Map.swift"), ("./a.md", "a.md"), ("/tmp/x", "/private/tmp/X"), ("src/", "src/deep/er/")):
            for owner in ("gemini", "codex"): self.assertIn("Please combine them into one card.", self.no("Cards 1 and 2 both claim ", "claude", "start_phase", name="One", cards=[card("codex", "one", x), card(owner, "two", y)]), (x, y))
        self.assertEqual((b.todos(self.pid), b.phases.on(self.pid)), ([], None))      # all or nothing
        for bad in ("", " ", "../x", "a/../b", ".git/config", str(self.dir), ".", "./", "a//b", None): self.no("Choose a valid path", "claude", "start_phase", name="One", cards=[card("codex", "one", bad)])
        self.begin(card("codex", "one", "Ui/", "a.md"), card("gemini", "two", "Uim", "/tmp/elsewhere.md")); self.assertEqual(self.b.phases.cards(b.phases.on(self.pid))[0]["files"], ["Ui/", "a.md"]); self.work("codex", 1); self.work("gemini", 2); self.assertIn("Files outside this project were not compared.", self.hear("claude"))

    def test_what_a_phase_needs(self):
        b = self.board("claude", "codex", "gemini"); start = lambda words, *cards, who="claude", name="One": self.no(words, who, "start_phase", name=name, cards=list(cards))
        start("Only the director", card("codex", "x"), who="codex"); self.no("Only the director", "codex", "check_cards", cards=yes(1)); self.no("no active phase", "claude", "check_cards", cards=yes(1)); start("at least one card"); start("Give the phase a name", card("codex", "x"), name=" "); start("available member for card 1", card("claude", "x")); start("available member for card 1", card("nobody", "x"))
        start("needs a title", dict(card("codex", "x"), title="")); start("what shows that card 1 is right", card("codex", "x", check=" ")); start("List the files", {"owner": "codex", "title": "x", "check": "y"}); start("too long", card("codex", "x", task="y" * 1501)); start("Card 1 needs", "x"); start("not the number", card("codex", "x", number="soon"))
        self.go("claude", "add_todos", items=[{"title": "Old", "owner": "codex"}, {"title": "Mine"}]); start("#1 must be open and listed only once", {"number": 1, "files": [], "check": "y"}, {"number": "#1", "files": [], "check": "y"}); start("no To Do #9", card("codex", "x", number=9)); self.go("claude", "start_todo", number=2); start("Finish the current card", card("codex", "x")); self.go("claude", "finish_todo", number=2)
        self.go("claude", "ask_members", tasks=[{"member": "codex", "task": "Look"}]); start("outstanding reports", card("codex", "x")); self.go("codex", "report", report="Seen"); b.run("UPDATE projects SET phase='planning', planners='[\"claude\",\"codex\"]'"); start("Finish planning", card("codex", "x")); b.run("UPDATE projects SET phase='working'"); b.stop_work(self.pid, True); start("STOP WORK", card("codex", "x")); b.stop_work(self.pid, False)
        b.facts(self.pid, "gemini").update(seen=0); start("Gemini is not available", card("gemini", "x")); self.hear("gemini"); b.note(self.pid, "claude", "Hello?"); start("ANSWER THE OWNER", card("codex", "x")); self.go("claude", "tell_owner", message="Hi")
        self.begin({"number": 1, "files": ["a"], "check": "y", "owner": "gemini"}); self.assertEqual((b.todo(self.pid, 1)["owner"], b.todo(self.pid, 1)["title"]), ("gemini", "Old"))
        self.no("Call wait", "claude", "done", message="x", to="codex"); self.no("Call wait", "claude", "open_board"); self.no("Call wait", "claude", "ask_members", tasks=[{"member": "codex", "task": "Look"}]); self.no("begin nothing yourself", "claude", "start_todo", number=1); self.no("nothing to hand back", "codex", "done", message="x"); self.no("Claude has control", "codex", "add_todos", items=["x"]); self.no("Claude", "codex", "take_control")
        check = lambda words, *cards: self.no(words, "claude", "check_cards", cards=list(cards)); check("Wait for every card", *yes(1)); self.go("gemini", "start_todo", number=1); self.no("Say in result", "gemini", "finish_todo", number=1); self.go("gemini", "finish_todo", number=1, result="ok"); check("not in phase", *yes(7)); check("listed twice", *yes(1, 1)); check("Say what you checked", {"number": 1, "verdict": "accept", "note": ""}); check("can be accept", {"number": 1, "verdict": "fine", "note": "x"}); check("Give a list")
        self.assertIn("has the whole card", self.hear("claude")); self.assertIn("Files: a\nCheck: y", self.go("claude", "status", show=["#1"]))

    def test_only_in_a_team(self):
        for kinds in (("claude",), ("claude", "codex")): self.board(*kinds); self.no("Only the director can manage phases.", "claude", "start_phase", name="x", cards=[card("codex", "x")])

    def test_handing_in_twice(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.no("Start it with start_todo", "codex", "finish_todo", number=1, result="x"); self.no("Work only on #1", "codex", "finish_todo", number=2, result="x"); self.work("codex", 1, "First"); self.assertEqual(self.go("codex", "finish_todo", number=1, result="Second"), "#1 is in. Call wait."); self.assertEqual(b.todo(self.pid, 1)["note"], "First")
        self.no("in already", "codex", "start_todo", number=1); self.work("gemini", 2); self.go("claude", "check_cards", cards=yes(1)); self.assertIn("is in", self.go("codex", "finish_todo", number=1, result="Third")); self.assertEqual(self.states()[1], "accepted"); self.go("claude", "check_cards", cards=yes(2)); self.no("not in progress", "codex", "finish_todo", number=1, result="Fourth")

    def test_nobody_goes_round_in_circles(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); heard = [self.hear("codex") for _ in range(8)]; self.assertEqual([bool(h) for h in heard], [True] * 4 + [False] * 4); self.assertEqual(self.states()[1], "stuck"); self.assertIn("came back 4 times", self.hear("claude")); self.assertIsNone(self.hear("claude"))
        self.go("claude", "check_cards", cards=[back(1)]); self.assertIn("#1", self.hear("codex")); self.work("codex", 1); self.go("gemini", "start_todo", number=2)
        for who, words in (("claude", "Phase 1 is running. Call the board tool wait"), ("codex", "there is a card for you"), ("gemini", "still on #2")): b.facts(self.pid, who).update(last_call=1, nudges=0); self.assertIn(words, b.left_early(self.pid, who)); self.assertEqual([bool(b.left_early(self.pid, who)) for _ in range(8)], [True] * 5 + [False] * 3)
        self.go("gemini", "finish_todo", number=2, result="ok"); b.facts(self.pid, "claude")["nudges"] = 0; self.assertIn("check_cards", b.left_early(self.pid, "claude"))

    def test_the_owner_during_a_phase(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.go("codex", "start_todo", number=1); b.note(self.pid, "all", "How far?"); text = self.hear("claude"); self.assertIn("ANSWER THE OWNER FIRST", text); self.assertIn("Phase 1 is running: 0 of 2", text); self.go("claude", "tell_owner", message="Two at work"); self.assertIsNone(self.hear("claude"))
        b.note(self.pid, "codex", "Use blue"); self.assertIsNone(self.hear("claude")); text = b.in_between(self.pid, "codex"); self.assertIn("Use blue", text); self.assertNotIn("You do not have control", text); self.go("codex", "tell_owner", message="Yes"); b.note(self.pid, "gemini", "And you?"); self.assertNotIn("Then call wait again", self.hear("gemini").split("\n")[2]); self.go("gemini", "tell_owner", message="Soon")
        b.add_todos(self.pid, "owner", [{"title": "Later", "owner": "gemini"}]); self.assertIsNone(self.hear("claude")); self.assertEqual(self.states(), {1: "running", 2: "queued"})      # it waits for the next phase
        for words, do in (("Phase 1 is running. Claude has control", lambda: b.give_control(self.pid, "codex")), ("Phase 1 is running", lambda: b.give_control(self.pid, "open")), ("part of phase 1. Write to Claude", lambda: b.edit_todo(self.pid, "owner", 2, status="dropped")), ("part of phase 1", lambda: b.edit_todo(self.pid, "owner", 2, owner="codex"))):
            with self.assertRaises(S.BoardError) as e: do()
            self.assertIn(words, str(e.exception))
        b.edit_todo(self.pid, "owner", 2, title="Two, better"); s = b.snapshot()["projects"][0]; self.assertIn("Phase 1", s["why"]["open_board"]); self.assertFalse(s["agents"]["codex"]["can"]["give_control"]); self.assertFalse(s["agents"]["codex"]["can"]["direct"]); self.assertIn("Two, better", self.hear("gemini"))

    def test_the_clocks(self):
        b = self.board("claude", "codex", "gemini"); now = [5000.0]
        with mock.patch.object(S.time, "time", lambda: now[0]):
            for a in b.ids(self.pid): b.beat(self.pid, a)
            clock = lambda: {k: (round(v["clock"]), v["running"]) for k, v in b.snapshot()["projects"][0]["agents"].items()}; b.run("UPDATE agents SET clock=0"); b.run("UPDATE projects SET since=NULL")
            def later(n): now[0] += n; [b.facts(self.pid, a).update(seen=now[0]) for a in b.ids(self.pid)]
            self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.go("codex", "start_todo", number=1); later(10); self.go("gemini", "start_todo", number=2); self.hear("claude"); later(10); self.assertEqual(clock(), {"claude": (0, False), "codex": (20, True), "gemini": (10, True)}); c = self.view()["cards"][0]; self.assertEqual((c["seconds"], c["since"]), (0, 5000.0))
            self.go("codex", "finish_todo", number=1, result="ok"); later(5); self.go("gemini", "finish_todo", number=2, result="ok"); c = self.view()["cards"]; self.assertEqual([(x["seconds"], x["since"]) for x in c], [(20, None), (15, None)]); self.hear("claude"); later(7); self.assertEqual(clock(), {"claude": (7, True), "codex": (20, False), "gemini": (15, False)})
            self.go("claude", "check_cards", cards=[back(1), back(2)]); self.hear("claude"); later(50); self.assertEqual(clock()["claude"], (7, False)); self.go("codex", "start_todo", number=1); later(4); b.closed(self.pid, "codex"); b.rescue(); later(9); b.rescue(); self.assertEqual(self.view()["cards"][0]["seconds"], 24)

    # ---------- the team changes ----------
    def test_a_worker_is_removed(self):
        b = self.board("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c")); self.work("codex", 1); b.remove_agent(self.pid, "codex"); self.assertEqual(self.states(), {1: "submitted", 2: "queued", 3: "stuck"}); text = self.hear("claude"); self.assertIn("Codex was removed", text); self.assertIn("Claude decides who gets #1, #3", " ".join(self.said()))
        self.assertIsNone(self.hear("claude")); self.no("Choose an available member", "claude", "check_cards", cards=[back(3)]); self.go("claude", "check_cards", cards=[back(3, owner="claude-2")]); self.work("claude-2", 3); self.work("gemini", 2); self.hear("claude"); self.go("claude", "check_cards", cards=yes(1, 2, 3)); self.assertEqual(b.todo(self.pid, 1)["owner"], "codex")

    def test_one_that_waited_for_the_owner_is_removed(self):
        b = self.board("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.go("codex", "start_todo", number=1); self.go("codex", "ask_owner", question="Blue?", todo_number=1); b.remove_agent(self.pid, "codex"); self.assertEqual(self.states()[1], "blocked"); self.assertIsNone(self.hear("claude")); b.decide(self.pid, 1, "Yes"); text = self.hear("claude"); self.assertIn("was removed", text); self.assertIn("Blue?", text)

    def test_down_to_two(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c"), card("gemini", "four", "d")); self.work("codex", 1); self.go("codex", "start_todo", number=3); a = b.snapshot()["projects"][0]["agents"]["gemini"]; self.assertEqual((a["can"]["remove"], a["leaves"]), (True, {"todos": [2, 4], "to": "claude", "phase": True}))
        b.remove_agent(self.pid, "gemini"); self.assertEqual((b.ids(self.pid), self.states()), (["claude", "codex", "gemini"], {1: "submitted", 2: "stuck", 3: "running", 4: "stuck"})); a = b.snapshot()["projects"][0]["agents"]["gemini"]; self.assertEqual((a["leaving"], set(a["can"].values())), (True, {False})); b.leavers(); self.assertEqual(len(b.ids(self.pid)), 3)      # two would have no phase, so it stays on the list while the other is on a card
        self.assertRaises(S.BoardError, b.set_director, self.pid, "gemini"); self.no("leaving", "claude", "check_cards", cards=[back(2, owner="gemini")]); self.go("codex", "done", message="Stuck"); b.leavers(); self.assertEqual(b.ids(self.pid), ["claude", "codex"]); self.assertIsNone(b.phases.on(self.pid)); self.assertEqual({t["num"]: (t["owner"], t["status"]) for t in b.todos(self.pid)}, {1: ("codex", "open"), 2: ("claude", "open"), 3: ("codex", "open"), 4: ("claude", "open")}); text = " ".join(self.said()); self.assertIn("Phase 1 ended with them. Now ordinary To Dos: #1, #2, #3, #4. Handed in, but not checked: #1.", text); self.assertIn("they work as a pair again", text)
        self.assertIn("YOU HAVE CONTROL", self.hear("claude")); self.assertIn("Do two.", self.go("claude", "status", show=["#2"])); self.go("claude", "start_todo", number=2); self.go("claude", "finish_todo", number=2, result="ok"); self.go("claude", "done", message="Yours"); self.assertIn("YOU HAVE CONTROL", self.hear("codex"))

    def test_the_director_goes_and_two_are_left(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); b.remove_agent(self.pid, "claude"); self.assertEqual((b.project(self.pid)["turn"], b.phases.on(self.pid)), ("codex", None)); self.assertIn("YOU HAVE CONTROL", self.hear("codex"))

    def test_another_director(self):
        b = self.board("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.assertRaises(S.BoardError, b.set_director, self.pid, "codex"); self.assertRaises(S.BoardError, b.remove_agent, self.pid, "claude", "gemini"); b.set_director(self.pid, "claude-2"); self.assertEqual(b.project(self.pid)["turn"], "claude-2"); self.assertIsNone(self.hear("claude-2")); self.assertIsNone(self.hear("claude"))
        self.work("codex", 1); self.work("gemini", 2); text = self.hear("claude-2"); self.assertIn("All 2 cards are in", text); self.assertIn("now directs the team", text); self.no("Only the director", "claude", "check_cards", cards=yes(1)); b.remove_agent(self.pid, "claude-2", "claude"); self.assertEqual(b.project(self.pid)["turn"], "claude"); self.assertIn("All 2 cards are in", self.hear("claude")); self.assertIn("finished", self.go("claude", "check_cards", cards=yes(1, 2)))

    def test_someone_joins(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"))
        with mock.patch.object(b.catalog, "check", lambda *a: ("", None)): new = b.add_agent(self.pid, {"kind": "claude"})
        self.assertIsNone(self.hear("claude")); self.assertIsNone(self.hear(new)); self.no("on no card", new, "done", message="x"); self.lose("codex"); self.hear("claude"); self.go("claude", "check_cards", cards=[back(1, owner=new)]); self.assertIn("#1 one", self.hear(new))

    # ---------- pausing, closing, other versions ----------
    def test_a_pause_in_the_middle(self):
        b = self.board("claude", "codex", "gemini"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c")); self.go("codex", "start_todo", number=1); self.go("gemini", "start_todo", number=2); b.stop_work(self.pid, True); text = self.hear("codex"); self.assertIn("Finish #1 and nothing else", text); self.assertIn("Do one.", text)
        text = self.go("codex", "finish_todo", number=1, result="ok"); self.assertNotIn("#3", text); self.no("STOP WORK", "codex", "start_todo", number=3); self.assertIsNone(self.hear("claude")); self.assertIsNone(self.hear("codex")); b.closed(self.pid, "gemini"); [b.closed(self.pid, a) for a in ("codex", "claude")]; self.assertEqual(self.states(), {1: "submitted", 2: "queued", 3: "queued"})
        time.sleep(0.01); b.rescue(); self.assertEqual(self.states()[2], "queued"); b.stop_work(self.pid, False); self.assertIsNone(self.hear("claude")); self.assertIn("begun before", self.hear("gemini")); self.work("gemini", 2); self.assertIn("#3 three", self.hear("codex")); self.work("codex", 3); self.assertIn("All 3 cards", self.hear("claude"))

    def test_the_app_is_closed_and_opened_again(self):
        """Also in the middle of checking. The version before, 0.11.0, knows none of this and can still read all of it."""
        f = self.tmp + "/board.db"; b = self.board("claude", "codex", "gemini", path=f); self.write("a"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b")); self.go("codex", "start_todo", number=1); self.write("a", "new"); b.db.close(); self.b = b = S.Board(f); b.cond.acquire(); [b.beat(self.pid, a) for a in b.ids(self.pid)]; self.assertEqual(self.states(), {1: "running", 2: "queued"}); self.assertIsNone(self.view()["cards"][0]["since"])
        b.rescue(); self.assertTrue(self.view()["cards"][0]["since"]); self.assertIn("You are on it", self.hear("codex")); self.go("codex", "finish_todo", number=1, result="ok"); self.work("gemini", 2); self.assertIn("Changed under this card: a\n", self.hear("claude")); self.go("claude", "check_cards", cards=[back(2, "Again")]); b.db.close(); self.b = b = S.Board(f); b.cond.acquire(); [b.beat(self.pid, a) for a in b.ids(self.pid)]; self.assertEqual(self.states(), {1: "submitted", 2: "returned"})
        self.assertIn("All 2 cards", self.hear("claude")); self.go("claude", "check_cards", cards=yes(1)); self.assertIn("Again", self.hear("gemini")); self.assertEqual({r[0] for r in sqlite3.connect(f).execute("SELECT DISTINCT status FROM todos")} - {"open", "done", "blocked", "doing", "dropped"}, set()); self.assertEqual(b.project(self.pid)["turn"], "claude")

    def test_after_a_version_that_knows_no_phases(self):
        """What it can have done meanwhile: finished or dropped a card, handed control on, removed agents."""
        b = self.board("claude", "codex", "gemini", "claude"); self.begin(card("codex", "one", "a"), card("gemini", "two", "b"), card("codex", "three", "c")); b.run("UPDATE todos SET status='done' WHERE num=1"); b.run("UPDATE todos SET status='dropped' WHERE num=3"); b.run("UPDATE projects SET turn='open'"); b.run("UPDATE agents SET removed=1 WHERE id='gemini'"); b.rescue(); self.assertEqual(b.project(self.pid)["turn"], "claude"); self.assertEqual(self.states(), {1: "accepted", 2: "stuck", 3: "dropped"}); self.assertIn("Its agent was removed", self.hear("claude"))
        b.run("UPDATE agents SET removed=1 WHERE id='claude-2'"); b.rescue(); self.assertIsNone(b.phases.on(self.pid)); self.assertEqual(b.todo(self.pid, 2)["owner"], "claude"); self.assertIn("ordinary To Dos: #2", self.said()[-1]); self.assertIn("YOU HAVE CONTROL", self.hear("claude"))

    def test_a_folder_that_cannot_be_compared(self):
        b = self.board("claude", "codex", "gemini")
        with mock.patch.object(S.phases.changes, "take", lambda *a: None): self.begin(card("codex", "one", "a")); self.assertTrue(self.view()["incomplete"]); self.work("codex", 1); text = self.hear("claude")
        self.assertIn("Comparison incomplete. Some files could not be checked.", text); self.go("claude", "check_cards", cards=yes(1)); [self.write("many/%03d" % i) for i in range(3)]; self.begin(card("codex", "two", "x")); [self.write("new/%03d" % i) for i in range(50)]; (self.dir / "many/000").unlink(); self.work("codex", 2); text = self.hear("claude"); self.assertIn("many/000 (deleted), new/000", text); self.assertIn("and 21 more", text); self.assertEqual(len(self.view()["outside"]), 31)

    def test_whatever_happens_a_phase_comes_to_its_end(self):
        """Random walks: work, stuck cards, questions, late answers, verdicts, pauses, agents that go, come back, are removed or added. After each step somebody is woken, at work or asked, and in the end every phase is over."""
        first, last = map(int, os.environ.get("PHASE_WALKS", "0-20").split("-"))
        for seed in range(first, last): self.walk(random.Random(seed), seed)
    def walk(self, r, seed):
        b, pid, trail = self.board(), self.pid, []; away = set(); num = [0]
        def do(who, tool, **a):
            try: self.b.use(tool, pid, who, a); trail.append((who, tool, a)); return True
            except S.BoardError as e: trail.append((who, tool, a, str(e)[:60])); return False
        def close(why=""): [b.limit_closed(pid, a, why) for a in b.limits_due()[0].get(pid, [])]      # what the app does twice a second
        def limit(who, until=None):
            """It reaches its usage limit and is closed, or sometimes cannot be."""
            b.reached_limit(pid, who, until); kept = "It hangs" if r.random() < .2 else ""; close(kept); away.add(who); trail.append(who + " at its limit"); cards = b.phases.cards(b.phases.on(pid)) if b.phases.on(pid) else []
            self.assertFalse([c for c in cards if c["agent"] == who and c["state"] in ("queued", "running")], (seed, trail[-8:])); self.assertFalse(b.todos(pid, who, "doing"), (seed, trail[-8:]))
        def comes(who):
            away.discard(who); b.beat(pid, who); trail.append(who + " is back")
            if b.limit(pid, who): b.facts(pid, who).update(closing=False, kept=""); b.answered(pid, who); self.assertIsNone(b.limit(pid, who))
        def new(): d = b.director(pid); team = [a for a in b.ids(pid) if a != d and a not in away]; num[0] += 1; return do(d, "start_phase", name="n", cards=[card(r.choice(team), "c", "f%d-%d" % (num[0], i)) for i in range(r.randint(1, 7))]) if team and d not in away and not b.project(pid)["stop"] else None
        def check(kind=None):
            on = b.phases.on(pid) if b.director(pid) not in away else None
            for c in b.phases.cards(on) if on else []:
                v = kind or r.choice(("accept", "accept", "return", "drop")); v = r.choice(("return", "drop")) if c["state"] == "stuck" else v; team = [a for a in b.ids(pid) if a != b.director(pid) and a not in away]
                if c["state"] in ("submitted", "stuck") and team: do(b.director(pid), "check_cards", cards=[dict({"number": c["num"], "verdict": v, "note": "n"}, **({"owner": r.choice(team)} if v == "return" and (c["agent"] not in team or r.random() < .3) else {}))]) or c["state"] == "stuck" and do(b.director(pid), "check_cards", cards=[drop(c["num"])])
        def answer():
            for table, end in (("decisions", "answered"), ("errands", "finished")):
                for x in b.q("SELECT * FROM %s WHERE %s IS NULL" % (table, end)): b.decide(pid, x["num"], "Yes") if table == "decisions" else b.complete(pid, x["num"], True, "ok"); trail.append("answered")
        def act(who, honest=False):
            text = self.hear(who) if who not in away else None; do(who, "tell_owner", message="Yes") if text and "ANSWER THE OWNER" in text else None; [do(who, "acknowledge", items=[k[0]]) for k in b.pending(pid, who)]
            on = b.phases.on(pid); c = on and b.phases.next(b.phases.cards(on), who)
            if not text or not c or who == b.director(pid): return bool(text)
            if c["state"] == "queued": do(who, "start_todo", number=c["num"])
            how = 0 if honest else r.random()
            if how < .55: do(who, "finish_todo", number=c["num"], result="ok")
            elif how < .7: do(who, "done", message="stuck")
            elif how < .85: do(who, r.choice(("ask_owner", "give_owner_todo")), **dict({"todo_number": c["num"]}, question="q?") if r.random() < .5 else {"title": "t", "todo_number": c["num"]})
        def sound():
            close(); b.leavers(); away.intersection_update(b.ids(pid)); self.watch(); p, on = b.project(pid), b.phases.on(pid); b.snapshot()
            if not on: return
            cards, d = b.phases.cards(on), b.director(pid); self.assertEqual(p["turn"], d, (seed, trail[-8:])); self.assertEqual({c["agent"] for c in cards if c["state"] in ("queued", "running")} - set(b.ids(pid)), set(), (seed, trail[-8:]))
            for a in b.ids(pid): self.assertLessEqual(len([c for c in cards if c["agent"] == a and c["state"] == "running"]), 1); self.assertFalse(a != d and [t for t in b.todos(pid, a, "doing") if t["id"] not in [c["todo"] for c in cards]])
            if p["stop"] or away: return
            lively = b.phases.waits_for(cards) or [c for c in cards if c["state"] == "stuck"] or b.phases.reviewing(cards) or any(b.phases.next(cards, a) for a in b.ids(pid) if a != d); self.assertTrue(lively, (seed, [c["state"] for c in cards], trail[-8:]))
            if not (b.phases.reviewing(cards) or b.pending(pid, d) or b.owed(pid, d)): self.hear(d); self.assertIsNone(self.hear(d), (seed, trail[-8:]))
        for step in range(120):
            team, x = [a["id"] for a in b.team(pid) if not a["leaving"]], r.random(); paused = b.project(pid)["stop"]
            if not b.phases.on(pid) and len(team) > 2: new()
            elif x < .55: act(r.choice(team))
            elif x < .7: check()
            elif x < .78: answer()
            elif x < .83: b.stop_work(pid, not paused); trail.append("pause" if not paused else "resume")
            elif x < .9:
                a = r.choice(team)
                if a in away: comes(a)
                elif r.random() < .5: limit(a, r.choice((None, time.time() + 999)))
                elif a != b.director(pid): away.add(a); self.lose(a); trail.append(a + " is gone")
            elif x < .93: b.note(pid, r.choice(team + ["all"]), "Hm?")
            elif x < .96 and len(team) > 2:
                try: a = r.choice(team); b.remove_agent(pid, a, r.choice([t for t in team if t != a])); away.discard(a); trail.append(a + " removed"); away.update({a} & set(b.ids(pid)))
                except S.BoardError: pass
            elif x < .98 and len(team) > 2:
                try: b.set_director(pid, r.choice(team)); trail.append("director " + b.director(pid))
                except S.BoardError: pass
            for a in list(b.ids(pid)):
                if a not in away: b.facts(pid, a)["seen"] = time.time()
            sound()
        b.stop_work(pid, False); [comes(a["id"]) for a in b.team(pid) if a["id"] in away and not a["leaving"]]; self.watch()      # from here on everyone does what it should
        for _ in range(60):
            if not b.phases.on(pid): break
            answer(); [act(a, True) for a in b.ids(pid)]; check("accept"); sound()
        b.leavers(); self.assertEqual(([a["id"] for a in b.team(pid) if a["leaving"]], away - set(b.ids(pid))), ([], set()), (seed, trail[-12:]))
        self.assertIsNone(b.phases.on(pid), (seed, self.states() if b.phases.on(pid) else "", trail[-12:])); b.db.close()

    # ---------- the real server, with the real board tools ----------
    boot = B.Flow.boot
    def serve(self, *kinds, **more):
        home = Path(B.home(self.tmp, "claude", "codex", "agy")); (home / ".local/bin/agy").write_text("#!/bin/sh\n[ $1 = models ] && echo 'gemini-helium-high  Gemini Helium (High)'\nexit 0\n"); self.env = dict(os.environ, BOARD_PORT=str(B.PORT), BOARD_DATA=self.tmp + "/data", BOARD_NO_TERMINAL="1", BOARD_HOME=str(home), HOME=str(home), BOARD_RETURN_AFTER="1", BOARD_DOWN_AFTER="1", **more); self.boot(); self.addCleanup(lambda: (self.srv.kill(), self.srv.wait()))
        r = post("/api/projects", path=str(self.dir), goal="Map the harbor", director=0, agents=[{"kind": k, "model": MODEL} if k == "omlx" else {"kind": k} for k in kinds]); self.assertIn("id", r, r); self.pid = r["id"]; self.a = {i: Agent(self.pid, i) for i in state()["roster"] if not i.startswith("local")}; self.addCleanup(lambda: [(a.p.kill(), a.p.wait(), a.p.stdin.close(), a.p.stdout.close()) for a in self.a.values()])
        first = state()["planners"]; c, o = self.a[first[0]], self.a[first[1]]; w = {i: a.start("wait") for i, a in self.a.items() if a is not c}; c.do("wait")
        for n in range(3): cw = c.start("done", message="c%d" % n); o.text(w[first[1]]); w[first[1]] = o.start("done", message="o%d" % n); c.text(cw)
        self.assertEqual((state()["phase"], state()["turn"]), ("working", "claude")); return w
    def until(self, what, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            s = state()
            if what(s): return s
            time.sleep(0.05)
        self.fail("never happened; last state: " + json.dumps({k: s.get(k) for k in ("turn", "batch", "todos")})[:1500] + str([m["body"] for m in s["messages"][-4:]]))

    def test_five_at_once_through_the_board_tools(self):
        w = self.serve("claude", "codex", "gemini", "claude", "codex", "gemini"); c, team = self.a["claude"], [i for i in self.a if i != "claude"]; cw = c.start("start_phase", name="Offline", cards=[card(i, "job %s" % i, "%s.md" % i) for i in team] + [card("codex", "last", "last.md")])
        for i in team: self.assertIn("Do job %s." % i, self.a[i].text(w[i]))
        self.assertTrue(c.pending(cw)); [self.a[i].do("start_todo", number=n) for n, i in enumerate(team, 1)]; s = state(); self.assertEqual([x["state"] for x in s["batch"]["cards"]], ["running"] * 5 + ["queued"]); self.assertEqual(sum(a["running"] for a in s["agents"].values()), 5)
        for n, i in enumerate(team, 1): (self.dir / (i + ".md")).write_text("x"); self.assertIn("#%d is in" % n, self.a[i].do("finish_todo", number=n, result="Written")); w[i] = self.a[i].start("wait") if i != "codex" else None
        self.assertTrue(c.pending(cw)); a = self.a["codex"]; a.do("start_todo", number=6)
        # the app is closed and opened again in the middle
        self.srv.kill(); self.srv.wait(); self.boot(); self.until(lambda s: all(x["state"] in ("listening", "working") for x in s["agents"].values())); self.assertTrue(c.pending(cw)); a.do("finish_todo", number=6, result="Written too"); w["codex"] = a.start("wait"); text = c.text(cw); self.assertIn("All 6 cards are in", text); self.assertIn("Changed under this card: gemini-2.md", text); self.assertNotIn("AGENTS.md", text)
        self.assertTrue(all(self.a[i].pending(w[i]) for i in team)); cw = c.start("check_cards", cards=yes(1, 2, 3, 4, 5) + [back(6)]); self.assertIn("Returned · Not right yet", a.text(w["codex"])); self.assertTrue(c.pending(cw)); a.do("start_todo", number=6); a.p.stdin.close(); self.assertIn("#6 is stuck", c.text(cw, 45)); w["gemini"] and self.assertTrue(self.a["gemini"].pending(w["gemini"]))
        cw = c.start("check_cards", cards=[back(6, owner="gemini")]); self.assertIn("#6 last", self.a["gemini"].text(w["gemini"])); self.a["gemini"].do("start_todo", number=6); self.a["gemini"].do("finish_todo", number=6, result="ok"); c.text(cw); self.assertIn("finished", c.do("check_cards", cards=yes(6))); self.assertNotIn("batch", state())

    def test_two_local_agents_at_the_same_time(self):
        """Both are in the middle of a reply at once, and each can write only what stands on its card."""
        m = Model(); self.addCleanup(m.close); both, asked = threading.Barrier(2, timeout=20), {}; (Path(B.home(self.tmp)) / ".omlx").mkdir()
        def reply(req):
            me = "local-1" if "Your id is local-1" in req["messages"][0]["content"] else "local-2"; n = asked.setdefault(me, []); n.append(req); file, num = {"local-1": ("one.md", 1), "local-2": ("two.md", 2)}[me]; other = {"one.md": "two.md", "two.md": "one.md"}[file]
            if len(n) == 2: both.wait()
            return [("start_todo", {"number": num}), ("write_file", {"path": other, "content": "wrong"}), ("write_file", {"path": file, "content": me}), ("finish_todo", {"number": num, "result": "Wrote %s" % file})][len(n) - 1]
        m.script = [reply] * 8; w = self.serve("claude", "codex", "omlx", "omlx", BOARD_CHECK_EVERY="0.3", BOARD_FIND=json.dumps({"omlx": "http://127.0.0.1:%d" % m.port})); c = self.a["claude"]; self.until(lambda s: s["agents"]["local-1"]["state"] == s["agents"]["local-2"]["state"] == "listening")
        said = c.do("start_phase", name="Two", cards=[card("local-1", "one", "one.md"), card("local-2", "two", "two.md")]); self.assertIn("run on the same computer", said); self.assertIn("All 2 cards are in", said); self.assertEqual(((self.dir / "one.md").read_text(), (self.dir / "two.md").read_text()), ("local-1", "local-2"))
        for me, other in (("local-1", "two.md"), ("local-2", "one.md")):
            last = asked[me][-1]["messages"]; self.assertIn("each on a card of its own", last[0]["content"]); self.assertIn("%s is outside #%s" % (other, me[-1]), json.dumps(last)); self.assertNotIn("#%d" % (3 - int(me[-1])), last[1]["content"]); self.assertNotIn("open_board", [t["function"]["name"] for t in asked[me][0]["tools"]]); self.assertEqual(len(asked[me]), 4)
        self.assertIn("finished", c.do("check_cards", cards=yes(1, 2)))

    def test_a_local_agent_that_cannot_go_on(self):
        m = Model(); self.addCleanup(m.close); (Path(B.home(self.tmp)) / ".omlx").mkdir(); m.script = [("write_file", {"path": "one.md", "content": "x"}), ("start_todo", {"number": 1}), ("done", {"message": "I need two.md too"}), "Hm.", "Hm.", "Really."]
        w = self.serve("claude", "codex", "omlx", BOARD_CHECK_EVERY="0.3", BOARD_FIND=json.dumps({"omlx": "http://127.0.0.1:%d" % m.port})); c = self.a["claude"]; self.until(lambda s: s["agents"]["local-1"]["state"] == "listening"); said = c.do("start_phase", name="One", cards=[card("local-1", "one", "one.md")]); self.assertIn("Stuck: I need two.md too", said); self.assertFalse((self.dir / "one.md").exists()); self.assertIn("Call start_todo first", json.dumps(m.asked[1]["messages"]))
        said = c.do("check_cards", cards=[back(1, files=["one.md", "two.md"])]); self.assertIn("Stuck: Really.", said); time.sleep(1); self.assertEqual(len(m.asked), 6); self.assertIn("finished", c.do("check_cards", cards=[drop(1)]))

    def test_a_local_model_directs(self):
        """It has no wait to call: done ends its turn while the phase runs. If it can't check the cards, the owner hears of it once."""
        m = Model(); self.addCleanup(m.close); (Path(B.home(self.tmp)) / ".omlx").mkdir(); b = self.board("claude", "codex", "gemini"); b.run("UPDATE agents SET kind='local', provider='omlx', model='m'  WHERE id='claude'"); b.models = mock.Mock(); b.models.snapshot.return_value = []; b.models.problem.return_value = None
        quiet = mock.patch.object(L.LocalAgent, "run", lambda self: None); quiet.start(); self.addCleanup(quiet.stop); a = L.LocalAgent(b, b.models, self.pid, b.member(self.pid, "claude")); files = L.Files(str(self.dir)); use = lambda tool, /, **x: a.use(files, tool, json.dumps(x)); self.assertIn("start_phase", [t["function"]["name"] for t in a.tools(None)])
        self.assertEqual(use("start_phase", name="One", cards=[card("codex", "one", "a")])[1], True); self.assertEqual(use("done", message="Waiting"), ("", True)); b.note(self.pid, "claude", "How far?"); text = self.hear("claude")
        with mock.patch.object(a, "turn") as turn: a.woken(text)
        self.assertIs(turn.call_args[0][1], L.ANSWERING); use("tell_owner", message="Soon"); self.work("codex", 1); self.assertIn("check_cards", use("done", message="x")[0]); self.assertTrue(self.hear("claude")); a.give_up("I got lost"); self.assertIsNone(self.hear("claude")); self.assertIsNone(self.hear("claude")); self.assertEqual([e["title"] for e in b.q("SELECT title FROM errands")], ["Claude could not check the cards"])
        b.note(self.pid, "claude", "Try again"); self.assertIn("All 1 cards", self.hear("claude")); self.assertEqual(use("check_cards", cards=[back(1)])[1], True); self.work("codex", 1); self.assertEqual(use("check_cards", cards=yes(1))[1], False)

    def test_director_hears_once_when_phase_worker_needs_owner(self):
        """A waiting phase director hears once per worker approval hold with a safe summary, never loops, preserves submitted cards and respects STOP."""
        b = self.board("claude", "codex", "gemini")
        self.begin(card("codex", "build parser", "a.py"), card("gemini", "run checks", "b.py"))
        self.work("codex", 1, "Parser ready")
        self.go("gemini", "start_todo", number=2)
        self.assertIsNone(self.hear("claude"))
        ask = b.approvals.add(self.pid, "gemini", source="screen", kind="other", title="Needs an answer in its window", text="python3 -c 'SECRET_PHASE_CMD'", why="Only its own window can answer this.")
        text = self.hear("claude")
        self.assertIsNotNone(text)
        self.assertIn("#2 Gemini (gemini) · run checks", text)
        self.assertIn("owner", text.lower())
        self.assertIn("wait", text.lower())
        self.assertNotIn("SECRET_PHASE_CMD", text)
        self.assertNotIn("python3", text)
        self.assertIsNone(self.hear("claude"))
        self.assertEqual(self.states(), {1: "submitted", 2: "running"})
        # Paused team is never woken for a new approval.
        b.stop_work(self.pid, True)
        ask2 = b.approvals.add(self.pid, "gemini", source="hook", kind="command", title="Run a command", text="echo secret_paused")
        self.assertIsNone(self.hear("claude"))
        b.stop_work(self.pid, False)
        b.approvals.settle(self.pid, ask, "window")
        b.approvals.settle(self.pid, ask2, "window")
        self.go("gemini", "finish_todo", number=2, result="Checks passed")
        review = self.hear("claude")
        self.assertIn("All 2 cards are in", review)
        self.assertIn("Parser ready", review)
        self.assertIn("Checks passed", review)
        self.assertIn("finished", self.go("claude", "check_cards", cards=yes(1, 2)))

if __name__ == "__main__":
    unittest.main()
