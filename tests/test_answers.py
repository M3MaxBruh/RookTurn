"""What the owner writes reaches the agent it is for, also in the middle of its work, and stays open until it is answered."""
import json, os, sqlite3, sys, threading, time, types, unittest, unittest.mock as mock
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_context import Context, S, PAIR, TEAM
from test_hidden import Hidden
from test_terminals import every, until
import keeper as K
S.TOO_SOON = 0      # these answer at once
FIRST = "ANSWER THE OWNER FIRST"


class Answers(B.Flow):
    setUp, board, ask = (Context.__dict__[n] for n in ("setUp", "board", "ask"))
    def tearDown(self): pass
    def write(self, b, pid, to, text="How far are you?"): b.note(pid, to, text); return b.q("SELECT id FROM messages WHERE kind='note'")[-1]["id"]
    def reply(self, b, num): return next(m for m in b.snapshot()["projects"][0]["messages"] if m["id"] == num)["reply"]
    def refused(self, go, *a):
        with self.assertRaises(S.BoardError) as e: go(*a)
        return str(e.exception)

    # ---------- until it is answered
    def test_a_message_stays_open_until_it_is_answered(self):
        for kinds in (PAIR, TEAM):
            b, pid = self.board(*kinds); go = (lambda: b.done(pid, "claude", "Your turn", None, "codex")); num = self.write(b, pid, "claude"); r = self.reply(b, num); self.assertEqual((r["by"], r["state"], r["seen"], r["answered"], r["message"]), ("claude", "waiting", None, None, None))
            self.assertEqual(b.snapshot()["projects"][0]["agents"]["claude"]["owes"], [num]); self.assertEqual(b.snapshot()["projects"][0]["agents"]["codex"]["owes"], [])
            said = b.use("add_todos", pid, "claude", {"items": ["Map"]})["text"]; self.assertIn("New for you: Owner: How far are you?", said); self.assertIn(FIRST, said); self.assertIn('"How far are you?" (M%d)' % num, said); self.assertEqual(self.reply(b, num)["state"], "read")
            for go_on in (go, lambda: b.open_board(pid, "claude")): t = self.refused(go_on); self.assertIn("Nothing was sent yet", t); self.assertIn("(M%d)" % num, t)
            self.assertEqual(b.project(pid)["turn"], "claude"); said = b.use("tell_owner", pid, "claude", {"message": "Half way."})["text"]; self.assertIn("counts as your answer", said); self.assertNotIn(FIRST, said); r = self.reply(b, num)
            self.assertEqual((r["state"], r["message"]), ("answered", b.q("SELECT MAX(id) n FROM messages")[0]["n"])); self.assertGreaterEqual(r["answered"], r["seen"]); self.assertEqual(b.snapshot()["projects"][0]["agents"]["claude"]["owes"], []); go(); self.assertEqual(b.project(pid)["turn"], "codex")
            self.assertIsNone(next(m for m in b.snapshot()["projects"][0]["messages"] if m["kind"] == "tell")["reply"]); self.assertNotIn("asks", b.snapshot()["projects"][0]["messages"][0])

    def test_handing_over_brings_a_message_it_has_not_seen(self):
        b, pid = self.board(*TEAM); num = self.write(b, pid, "claude", "Stop at the bridge"); t = self.refused(b.open_board, pid, "claude"); self.assertIn("Owner: Stop at the bridge", t); self.assertIn(FIRST, t); self.assertEqual(self.reply(b, num)["state"], "read"); self.assertEqual(b.drain(pid, "claude"), [])      # it is given once

    def test_news_that_was_on_its_way_is_no_answer(self):
        b, pid = self.board(*TEAM); num = self.write(b, pid, "claude"); said = b.use("tell_owner", pid, "claude", {"message": "The map is ready."})["text"]; self.assertIn("It is news", said); self.assertIn(FIRST, said); self.assertEqual(self.reply(b, num)["state"], "read")
        b.use("ask_owner", pid, "claude", {"question": "Blue?"}); self.assertEqual(self.reply(b, num)["state"], "read"); two = self.write(b, pid, "claude", "And the bridge?"); b.use("status", pid, "claude", {"show": ["M%d" % two]}); self.assertIn("(M%d) and" % num, b.use("tell_owner", pid, "claude", {"message": "Both are done."})["text"]); self.assertEqual({self.reply(b, n)["state"] for n in (num, two)}, {"answered"})

    def test_a_weak_model_cannot_stop_everyone(self):
        b, pid = self.board(*PAIR); num = self.write(b, pid, "claude"); go = lambda: b.done(pid, "claude", "Your turn"); [self.refused(go) for _ in range(S.REMINDERS + 1)]; go(); r = self.reply(b, num); self.assertEqual((b.project(pid)["turn"], r["state"], r["answered"], r["message"]), ("codex", "none", None, None))
        self.assertIn('Claude went on without answering your message "How far are you?".', [m["body"] for m in b.q("SELECT * FROM messages WHERE kind='system'")])

    # ---------- an agent that waits
    def test_it_wakes_an_agent_without_control(self):
        b, pid = self.board(*TEAM, turn="codex"); wait = lambda who: b.wait(pid, who, 0.01); self.assertIsNone(wait("claude")); num = self.write(b, pid, "claude"); t = wait("claude"); self.assertTrue(t.startswith(FIRST), t); self.assertIn("change no files and no To Dos", t); self.assertIn("Owner: How far are you?", t); self.assertIn("Codex has control", t)
        self.assertIsNone(wait("claude-2")); self.assertIn(FIRST, wait("claude")); b.tell_owner(pid, "claude", "Codex is half way."); self.assertIsNone(wait("claude")); self.write(b, pid, "claude-2"); self.assertIn(FIRST, wait("claude-2")); self.assertIsNone(wait("claude"))      # a member too, and the director is not woken for that
        for _ in range(S.REMINDERS): self.assertIn(FIRST, wait("claude-2"))
        self.assertIsNone(wait("claude-2")); self.assertEqual(self.reply(b, num)["state"], "answered")

    def test_it_comes_through_after_stop_work_and_on_an_open_board(self):
        b, pid = self.board(*TEAM, turn="open"); b.run("UPDATE projects SET stop=1, stop_epoch=stop_epoch+1 WHERE id=?", pid); self.assertIsNone(b.wait(pid, "claude", 0.01)); self.write(b, pid, "claude"); t = b.wait(pid, "claude", 0.01); self.assertIn(FIRST, t); self.assertIn("STOP WORK", t); b.tell_owner(pid, "claude", "Standing by."); self.assertIsNone(b.wait(pid, "claude", 0.01))
        b, pid = self.board(*TEAM, turn="open"); self.write(b, pid, "claude"); t = b.wait(pid, "claude", 0.01); self.assertIn(FIRST, t); self.assertIn("THE BOARD IS OPEN", t); self.assertIn(FIRST, b.take_control(pid, "claude"))

    def test_it_interrupts_waiting_for_reports(self):
        b, pid = self.board(*TEAM); b.ask_members(pid, "claude", [{"member": "codex", "task": "Look"}]); self.assertIsNone(b.get_reports(pid, "claude", 0.01)); self.write(b, pid, "claude"); t = b.get_reports(pid, "claude", 5); self.assertIn("Not every report is in yet", t); self.assertIn("How far are you?", t); self.assertIsNone(b.get_reports(pid, "claude", 0.01))      # the answer may depend on what they find
        b.wait(pid, "codex", 0.01); b.report(pid, "codex", "Nothing"); self.assertIn(FIRST, b.get_reports(pid, "claude", 5))

    def test_what_a_cancelled_wait_took_comes_again(self):
        b, pid = self.board(*TEAM, turn="codex"); num = self.write(b, pid, "claude"); b.wait(pid, "claude", 0.01); self.assertEqual(self.reply(b, num)["state"], "read"); b.cancel_wait(pid, "claude", True); self.assertEqual(self.reply(b, num)["state"], "waiting"); self.assertIn("How far are you?", b.wait(pid, "claude", 0.01))

    # ---------- who answers
    def test_one_agent_answers_what_goes_to_everyone(self):
        b, pid = self.board(*TEAM, turn="codex"); num = self.write(b, pid, "all"); self.assertEqual(self.reply(b, num)["by"], "claude"); self.assertEqual(b.drain(pid, "codex"), ["Owner: How far are you? (To everyone. Claude answers it.)"]); self.assertEqual(b.owed(pid, "codex"), [])
        b, pid = self.board(*PAIR, turn="codex"); self.assertEqual(self.reply(b, self.write(b, pid, "all"))["by"], "codex"); b, pid = self.board(*PAIR, turn="open"); b.facts(pid, "claude")["seen"] = 0.0; self.assertEqual(self.reply(b, self.write(b, pid, "all"))["by"], "codex")

    def test_a_removed_agent_leaves_its_answer_to_the_director(self):
        b, pid = self.board(*TEAM); num = self.write(b, pid, "codex"); b.drain(pid, "codex"); b.drain(pid, "claude"); b.remove_agent(pid, "codex", "claude"); r = self.reply(b, num); self.assertEqual((r["by"], r["state"]), ("claude", "waiting")); self.assertTrue(any("to Codex, who is no longer here: How far are you?" in m for m in b.drain(pid, "claude")))

    def test_who_answers_for_a_removed_agent_can_read_the_message(self):
        """It was sent to someone else, so the board pointed to it and then refused to show it."""
        b, pid = self.board("claude", "codex", "claude", "gemini"); long = "Look at the map. " * 40 + "And tell me when."; num = self.write(b, pid, "codex", long); b.remove_agent(pid, "codex", "claude"); b.drain(pid, "claude"); b.appoint(pid, "claude-2"); line = b.owed_line(pid, "claude"); self.assertIn('show ["M%d"]' % num, line); self.assertNotIn("tell me when", line)
        self.assertIn(long, b.status(pid, "claude", show=["M%d" % num])); [b.say(pid, "claude-2", "note %d" % i, "claude", "work") for i in range(20)]; self.assertIn(long, b.status(pid, "claude", True)); self.assertIn("M%d" % num, b.status(pid, "claude", show=["messages"])); self.assertIn("no M%d here" % num, self.refused(lambda: b.status(pid, "gemini", show=["M%d" % num])))

    # ---------- in the middle of its work
    def hook(self, b, kind, pid, agent, **d): return S.Handler.hook(types.SimpleNamespace(board=b), kind, pid, agent, d)
    def test_claude_reads_it_beside_the_result_of_a_step(self):
        b, pid = self.board(*TEAM); step = lambda **d: self.hook(b, "clear", pid, "claude", **dict({"hook_event_name": "PostToolUse", "session_id": "s"}, **d)); self.assertEqual(step(), {}); num = self.write(b, pid, "claude"); self.assertEqual(step(agent_id="helper"), {}); self.assertEqual(self.reply(b, num)["state"], "waiting")      # not to a helper
        r = step(hook_event_name="PostToolUseFailure")["hookSpecificOutput"]; self.assertEqual(r["hookEventName"], "PostToolUseFailure"); self.assertIn("Owner: How far are you?", r["additionalContext"]); self.assertIn(FIRST, r["additionalContext"]); self.assertEqual((self.reply(b, num)["state"], step()), ("read", {}))
        num = self.write(b, pid, "claude", "word " * 3000); r = step()["hookSpecificOutput"]["additionalContext"]; self.assertLess(len(r), 5000); self.assertIn('show ["M%d"]' % num, r)      # Claude Code takes 10,000 characters
        self.write(b, pid, "codex"); self.assertEqual(self.hook(b, "clear", pid, "codex", hook_event_name="PostToolUse"), {}); self.assertEqual(len(b.owed(pid, "codex", False)), 1)

    def test_gemini_gets_it_before_its_next_thought(self):
        b, pid = self.board("claude", "gemini"); think = lambda **d: self.hook(b, "seen", pid, "gemini", **dict({"invocationNum": 3, "conversationId": "c", "rootConversationId": "c"}, **d)); self.assertEqual(think(), {}); self.write(b, pid, "gemini"); self.assertEqual(think(conversationId="helper"), {})
        self.assertIn("Owner: How far are you?", think()["injectSteps"][0]["userMessage"]); self.assertEqual(think(), {})

    def test_geminis_first_turn_needs_the_boards_tools(self):
        for window in (False, True):
            b, pid = self.board("claude", "gemini"); b.always_windows = window; f = b.facts(pid, "gemini"); turn = lambda n=0, who="c": self.hook(b, "seen", pid, "gemini", invocationNum=n, conversationId=who, rootConversationId="c"); card = lambda: b.mood(pid, b.member(pid, "gemini"))
            f["first"] = True; self.write(b, pid, "gemini"); self.assertEqual((turn(who="helper"), f["first"]), ({}, True)); r = turn(); self.assertEqual(r["terminationBehavior"], "terminate"); why = r["injectSteps"][0]["errorMessage"]["userMessage"]
            self.assertEqual(("Type continue" in why, "by itself" in why), (window, not window)); self.assertEqual(card()[0], "idle" if window else "starting"); self.assertEqual("Type continue in its Terminal window" in card()[1], window)
            self.assertEqual(self.hook(b, "stop", pid, "gemini", terminationReason="X"), {}); self.assertEqual(len(b.owed(pid, "gemini", False)), 1)      # it is not sent on in the same turn, and the owner's message is not used up
            b.second_turns(); f["tools"] = time.monotonic(); self.assertIn("How far are you?", turn()["injectSteps"][0]["userMessage"]); self.assertEqual((f["again"], card()[0], turn()), (0.0, "working", {}))      # the second one is not ended, whatever happens
            f.update(first=True, tools=time.monotonic() - 5); self.assertEqual((turn(), f["again"]), ({}, 0.0))      # one that had them in good time goes ahead
        b.always_windows = False; f.update(first=True, tools=0.0); turn(); f["again"] -= S.TOOLS_WAIT + 1; b.second_turns(); self.assertEqual((card()[0], "doesn't see the board's tools" in card()[1]), ("idle", True))      # they never came

    def test_a_turn_that_ends_brings_it(self):
        b, pid = self.board(*TEAM); b.facts(pid, "claude")["last_call"] = 1.0; self.write(b, pid, "claude"); r = self.hook(b, "stop", pid, "claude"); self.assertEqual(r["decision"], "block"); self.assertIn("Owner: How far are you?", r["reason"]); self.assertIn(FIRST, self.hook(b, "stop", pid, "claude")["reason"])
        num = self.write(b, pid, "codex"); b.facts(pid, "codex")["last_call"] = 1.0      # Codex reads it on the board, so that nothing the owner wrote stands in a command line
        with mock.patch.object(S, "nudge_codex") as nudge: self.hook(b, "turn-ended", pid, "codex", **{"thread-id": "t"}); until(lambda: nudge.called); self.assertEqual(nudge.call_args[0][2], S.KNOCK % (num, num))
        self.assertEqual(self.reply(b, num)["state"], "waiting"); self.assertIn("How far are you?", b.use("status", pid, "codex", {"show": ["M%d" % num]})["text"]); self.assertEqual(self.reply(b, num)["state"], "read")

    def test_codex_is_told_in_its_window_and_only_when_nothing_is_asked(self):
        b, pid = self.board(*TEAM); keys, screen, line = [], ["", S.CODEX_READY, ""], "─" * 60      # what was said, the place to type, what stands there instead of it
        def shows(): return [*screen[0].split("\n"), *([line, "› " + screen[1], line, "  gpt"] if not screen[2] else screen[2].split("\n"))]
        def type(p, agent, k, while_shown, box=None):
            if K.typing_box(shows()) != K.squeeze("›" + box): return False
            if k: keys.append((agent, k)); screen[1] = k[6:-6] if k.startswith("\x1b[200~") else S.CODEX_READY
            return True
        b.hidden = types.SimpleNamespace(type=type, link=lambda *a: types.SimpleNamespace(shown=False)); b.approvals.of = mock.Mock(return_value=[]); f = b.facts(pid, "codex"); paste = lambda n: "\x1b[200~%s\x1b[201~" % (S.KNOCK % (n, n))
        def later(): b.run("UPDATE messages SET created=created-5"); b.knock()
        num = self.write(b, pid, "codex"); b.knock(); self.assertEqual(keys, [])      # it may be calling the board at this moment
        for no in ({"waiting": 1}, {"needs": "Asks"}, {"collecting": 1}): was = {k: f[k] for k in no}; f.update(no); later(); f.update(was)
        b.approvals.of.return_value = ["a question"]; later(); b.approvals.of.return_value = []; self.assertEqual(keys, [])
        ask = "Allow this command?\n› 1. Yes, proceed\n  2. No\n" + line; screen[2] = ask; later(); screen[2] = ""; screen[1] = "Dear Codex, please"; screen[0] = "› " + S.CODEX_READY; later(); self.assertEqual(keys, [])      # neither an answer to a question nor something behind the owner's own words, also when Codex just printed that text
        screen[:] = ["", S.CODEX_READY, ""]; later(); self.assertEqual(keys, [("codex", paste(num)), ("codex", "\r")]); later(); self.assertEqual(len(keys), 2); self.assertNotIn("How far", str(keys)); self.assertEqual(self.reply(b, num)["state"], "waiting")
        self.write(b, pid, "claude"); later(); self.assertEqual(len(keys), 2); two = self.write(b, pid, "codex", "And now?"); real = b.hidden.type; b.hidden.type = lambda p, a, k, w, box=None: k != "\r" and real(p, a, k, w, box); later(); self.assertEqual(keys[2:], [("codex", paste(two))]); b.hidden.type = real      # Return could not be pressed
        screen[0], screen[2] = "› " + S.KNOCK % (two, two), ask; later(); self.assertEqual(len(keys), 3); screen[2] = ""; later(); self.assertEqual(keys[3:], [("codex", "\r")])      # and is not pressed at a question that comes up instead, but later, without the text a second time
        three = self.write(b, pid, "codex", "Third"); b.hidden.type = lambda p, a, k, w, box=None: k != "\r" and real(p, a, k, w, box); later(); b.hidden.type = real; b.drain(pid, "codex"); later(); self.assertEqual(keys[4:], [("codex", paste(three)), ("codex", "\x7f" * len(S.KNOCK % (three, three)))]); later(); self.assertEqual((len(keys), f["typed"]), (6, ""))      # it read that one by itself, so the text is taken out again
        b.remove_agent(pid, "claude-2"); old = self.write(b, pid, "claude"); b.run("UPDATE messages SET asks='codex' WHERE id=?", num); b.run("UPDATE messages SET seen=NULL, answered=NULL WHERE id=?", num); f["told_of"].discard(num); later(); self.assertEqual(keys[6:], [("codex", paste(num)), ("codex", "\r")])      # one that is older than the last

    def test_a_new_message_gets_through_after_the_last_reminder(self):
        b, pid = self.board(*TEAM); f = b.facts(pid, "claude"); f["last_call"] = 1.0; [self.hook(b, "stop", pid, "claude") for _ in range(S.NUDGES + 1)]; self.assertTrue(f["idle"]); self.assertEqual(self.hook(b, "stop", pid, "claude"), {}); self.write(b, pid, "claude"); self.assertIn("How far are you?", self.hook(b, "stop", pid, "claude")["reason"]); self.assertFalse(f["idle"])

    def test_what_was_said_together_with_another_call_is_no_answer(self):
        b, pid = self.board(*TEAM); num = self.write(b, pid, "claude"); self.hook(b, "clear", pid, "claude", hook_event_name="PostToolUse")
        with mock.patch.object(S, "TOO_SOON", 1.0): self.assertIn(FIRST, b.use("tell_owner", pid, "claude", {"message": "The map is ready."})["text"]); self.assertEqual(self.reply(b, num)["state"], "read"); b.run("UPDATE messages SET seen=seen-2"); self.assertIn("counts as your answer", b.use("tell_owner", pid, "claude", {"message": "Half way."})["text"])

    def test_without_control_it_is_told_to_change_nothing(self):
        b, pid = self.board(*TEAM, turn="codex"); step = lambda who: self.hook(b, "clear", pid, who, hook_event_name="PostToolUse")["hookSpecificOutput"]["additionalContext"]; self.write(b, pid, "claude", "Please fix the typo"); t = step("claude"); self.assertIn("change no files and no To Dos", t); self.assertNotIn("unless they ask for something else", t)
        b.tell_owner(pid, "claude", "Yes"); b.done(pid, "codex", "Yours"); self.write(b, pid, "claude", "And this one " * 30); t = step("claude"); self.assertNotIn("change no files", t); self.assertIn("unless they ask for something else", t); self.assertRegex(t, r'status with show \["M\d+"\] repeats it in full')

    # ---------- older boards
    def test_a_board_from_before_keeps_its_messages(self):
        import tempfile; f = Path(tempfile.mkdtemp()) / "board.db"; b = S.Board(f); pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('Harbor','/tmp','',1,'working','claude')"); [b.enroll(pid, {"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None}) for k in PAIR]; b.db.close()
        d = sqlite3.connect(f); [d.execute("ALTER TABLE messages DROP COLUMN " + c) for c in ("asks", "seen", "answered", "answer")]; d.execute("ALTER TABLE inbox DROP COLUMN message"); d.execute("INSERT INTO messages(project,sender,recipient,body,kind,created) VALUES(?,'owner','claude','Old words','note',1)", (pid,)); d.execute("INSERT INTO inbox(project,agent,body,created) VALUES(?,'claude','The owner: Old words',1)", (pid,)); d.commit(); d.close()
        b = S.Board(f); self.addCleanup(b.db.close); m = b.snapshot()["projects"][0]["messages"][-1]; self.assertEqual((m["body"], m["reply"]), ("Old words", None)); self.assertIn("Old words", b.brief(pid, "claude")); self.assertEqual(b.owed(pid, "claude"), []); b.cond.acquire(); b.done(pid, "claude", "Go"); self.assertEqual(b.project(pid)["turn"], "codex")

    def test_a_message_an_older_version_handed_out_wakes_only_once(self):
        """Someone went back to 0.5.0, which knows nothing of answers, and then on to this version again."""
        b, pid = self.board(*TEAM, turn="codex"); b.wait(pid, "claude", 0.01); num = self.write(b, pid, "claude"); b.run("UPDATE inbox SET delivered=1"); t = b.wait(pid, "claude", 0.01); self.assertIn(FIRST, t); self.assertIn("How far are you?", t); self.assertEqual(self.reply(b, num)["state"], "read"); self.assertIn("counts as your answer", b.use("tell_owner", pid, "claude", {"message": "Half way."})["text"]); self.assertIsNone(b.wait(pid, "claude", 0.01))


if __name__ == "__main__": unittest.main()
