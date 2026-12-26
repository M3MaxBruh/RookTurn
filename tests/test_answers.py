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
        b, pid = self.board(*TEAM, turn="codex"); wait = lambda who: b.wait(pid, who, 0.01); self.assertIsNone(wait("claude")); num = self.write(b, pid, "claude"); t = wait("claude"); self.assertTrue(t.startswith(FIRST), t); self.assertIn("without control you change no files", t); self.assertIn("Owner: How far are you?", t); self.assertIn("Codex has control", t)
        self.assertIsNone(wait("claude-2")); self.assertIn(FIRST, wait("claude")); b.tell_owner(pid, "claude", "Codex is half way."); self.assertIsNone(wait("claude")); self.write(b, pid, "claude-2"); self.assertIn(FIRST, wait("claude-2")); self.assertIsNone(wait("claude"))      # a member too, and the director is not woken for that
        for _ in range(S.REMINDERS): self.assertIn(FIRST, wait("claude-2"))
        self.assertIsNone(wait("claude-2")); self.assertEqual(self.reply(b, num)["state"], "answered")

    def test_it_comes_through_after_stop_work_and_on_an_open_board(self):
        b, pid = self.board(*TEAM, turn="open"); b.run("UPDATE projects SET stop=1, stop_epoch=stop_epoch+1 WHERE id=?", pid); self.assertIn("STOP WORK", b.wait(pid, "claude", 0.01)); self.assertIsNone(b.wait(pid, "claude", 0.01)); self.write(b, pid, "claude"); t = b.wait(pid, "claude", 0.01); self.assertIn(FIRST, t); self.assertIn("STOP WORK", t); b.tell_owner(pid, "claude", "Standing by."); self.assertIsNone(b.wait(pid, "claude", 0.01))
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

    def test_a_turn_that_ends_brings_it(self):
        b, pid = self.board(*TEAM); b.facts(pid, "claude")["last_call"] = 1.0; self.write(b, pid, "claude"); r = self.hook(b, "stop", pid, "claude"); self.assertEqual(r["decision"], "block"); self.assertIn("Owner: How far are you?", r["reason"]); self.assertIn(FIRST, self.hook(b, "stop", pid, "claude")["reason"])
        num = self.write(b, pid, "codex"); b.facts(pid, "codex")["last_call"] = 1.0      # Codex reads it on the board, so that nothing the owner wrote stands in a command line
        with mock.patch.object(S, "nudge_codex") as nudge: self.hook(b, "turn-ended", pid, "codex", **{"thread-id": "t"}); until(lambda: nudge.called); self.assertEqual(nudge.call_args[0][2], S.KNOCK % (num, num))
        self.assertEqual(self.reply(b, num)["state"], "waiting"); self.assertIn("How far are you?", b.use("status", pid, "codex", {"show": ["M%d" % num]})["text"]); self.assertEqual(self.reply(b, num)["state"], "read")

    def test_codex_is_told_in_its_window_and_only_when_nothing_is_asked(self):
        b, pid = self.board(*TEAM); typed, screen = [], [S.CODEX_READY]
        def type(p, agent, keys, while_shown):
            if not all(w in screen[0] for w in while_shown): return False
            typed.append((agent, keys)); screen[0] = keys[6:-6] if keys != "\r" else S.CODEX_READY; return True
        b.hidden = types.SimpleNamespace(type=type, link=lambda *a: types.SimpleNamespace(shown=False)); b.approvals.of = mock.Mock(return_value=[])
        def later(): b.run("UPDATE messages SET created=created-5"); b.knock()
        num = self.write(b, pid, "codex"); b.knock(); self.assertEqual(typed, []); f = b.facts(pid, "codex")      # it may be calling the board at this moment
        for no in ({"waiting": 1}, {"needs": "Asks"}, {"collecting": 1}): was = {k: f[k] for k in no}; f.update(no); later(); f.update(was)
        b.approvals.of.return_value = ["a question"]; later(); b.approvals.of.return_value = []; screen[0] = "Allow this command? 1. Yes 2. No"; later(); self.assertEqual(typed, [])      # what is typed must never answer a question
        screen[0] = S.CODEX_READY; later(); self.assertEqual(typed, [("codex", "\x1b[200~%s\x1b[201~" % (S.KNOCK % (num, num))), ("codex", "\r")]); later(); self.assertEqual(len(typed), 2); self.assertNotIn("How far", str(typed)); self.assertEqual(self.reply(b, num)["state"], "waiting")
        self.write(b, pid, "claude"); later(); self.assertEqual(len(typed), 2); two = self.write(b, pid, "codex", "And now?"); later(); self.assertIn("(M%d)" % two, typed[2][1]); self.assertEqual(len(typed), 4)
        real = b.hidden.type; three = self.write(b, pid, "codex", "Third"); b.hidden.type = lambda p, a, keys, w: keys != "\r" and real(p, a, keys, w); later(); self.assertEqual(len(typed), 5); b.hidden.type = real; later(); self.assertEqual((len(typed), typed[-1][1]), (6, "\r"))      # Return failed the first time, so the text is not typed twice

    # ---------- older boards
    def test_a_board_from_before_keeps_its_messages(self):
        import tempfile; f = Path(tempfile.mkdtemp()) / "board.db"; b = S.Board(f); pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('Harbor','/tmp','',1,'working','claude')"); [b.enroll(pid, {"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None}) for k in PAIR]; b.db.close()
        d = sqlite3.connect(f); [d.execute("ALTER TABLE messages DROP COLUMN " + c) for c in ("asks", "seen", "answered", "answer")]; d.execute("ALTER TABLE inbox DROP COLUMN message"); d.execute("INSERT INTO messages(project,sender,recipient,body,kind,created) VALUES(?,'owner','claude','Old words','note',1)", (pid,)); d.execute("INSERT INTO inbox(project,agent,body,created) VALUES(?,'claude','The owner: Old words',1)", (pid,)); d.commit(); d.close()
        b = S.Board(f); self.addCleanup(b.db.close); m = b.snapshot()["projects"][0]["messages"][-1]; self.assertEqual((m["body"], m["reply"]), ("Old words", None)); self.assertIn("Old words", b.brief(pid, "claude")); self.assertEqual(b.owed(pid, "claude"), []); b.cond.acquire(); b.done(pid, "claude", "Go"); self.assertEqual(b.project(pid)["turn"], "codex")


if __name__ == "__main__": unittest.main()
