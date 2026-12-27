"""Pause work closes the agents: who only listens at once and without being woken, who works after its current To Do. Resume work opens them again."""
import json, os, sys, time, types, unittest
from unittest import mock
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_context import Context, S, PAIR, TEAM
S.TOO_SOON = 0      # these answer at once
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

    # ---------- all agents start again with an empty context
    def test_what_agents_hear_of_a_refresh(self):
        b, pid = self.board(*TEAM); self.doing(b, pid, "claude"); b.refresh(pid); said = b.status(pid, "claude"); self.assertIn("paused this project to refresh all agents", said); self.assertIn("Finish #1 and nothing else", said); self.assertIn("start again with an empty context. What is only in this conversation is lost", said); self.assertNotIn(S.CLOSES, said); p = b.snapshot()["projects"][0]; self.assertEqual((p["refresh"], p["stop"], p["can"]["refresh"], p["why"]["refresh"]), (True, True, False, S.REFRESHING)); self.assertEqual(b.to_reopen(), [])
        b.note(pid, "codex", "How far?"); self.assertFalse(b.snapshot()["projects"][0]["agents"]["codex"]["can"]["reopen"]); b.paused_at[pid] -= OLD; self.assertEqual(b.to_reopen(), [])      # Claude is not done
        b.run("UPDATE todos SET status='done'"); [b.facts(pid, a).update(met=True, idle=True) for a in b.ids(pid)]; [b.closed(pid, a) for a in b.ids(pid)]; self.assertEqual(b.to_reopen(), [pid]); b.resuming.add(pid); self.assertEqual(b.to_reopen(), []); b.resuming.discard(pid); b.stop_work(pid, True); self.assertEqual(b.to_reopen(), []); self.assertIn("stay closed until it goes on", b.q("SELECT body FROM messages ORDER BY id DESC LIMIT 1")[0]["body"])      # paused instead
        self.assertIn("choose a fresh start", self.refused(b.refresh, pid)); b.stop_work(pid, False); self.assertTrue(b.snapshot()["projects"][0]["can"]["refresh"])

    def test_a_board_from_before_can_be_refreshed(self):
        b, pid = self.board(*PAIR); b.db.execute("ALTER TABLE projects DROP COLUMN refresh"); b.add_columns(); self.assertTrue(b.snapshot()["projects"][0]["can"]["refresh"]); b.refresh(pid); self.assertTrue(b.snapshot()["projects"][0]["refresh"])

    # ---------- who is closed, and when
    def test_who_listens_is_closed_without_being_woken(self):
        for kinds in (PAIR, TEAM):
            b, pid = self.board(*kinds, turn="open"); self.assertIsNone(b.snapshot()["projects"][0]["agents"]["codex"]["pause"]); b.stop_work(pid, True); self.assertIsNone(b.wait(pid, "codex", 0.01)); b.facts(pid, "codex").update(waiting=1); self.assertEqual(b.to_close(), {}); self.assertEqual(self.how(b, pid)["codex"], "closing")      # a click can be taken back for a moment
            b.paused_at[pid] -= OLD; self.assertEqual(b.to_close(), {pid: ["codex"]}); self.assertEqual(b.to_close(), {}); self.assertEqual(self.how(b, pid), dict({i: "finishing" for i in b.ids(pid)}, codex="closing")); self.assertFalse(b.snapshot()["projects"][0]["stopped"])
            b.note(pid, "codex", "One more thing"); self.assertIsNone(b.wait(pid, "codex", 0.01)); b.facts(pid, "codex")["waiting"] = 0; b.closed(pid, "codex"); a = b.snapshot()["projects"][0]["agents"]["codex"]; self.assertEqual((a["state"], a["pause"]["state"], a["attention"], a["owes"] != []), ("paused", "closed", False, True))      # it was on its way out, so the message waits
            self.assertEqual(b.member(pid, "codex")["away"], 1); self.assertNotIn("was closed while", str(b.q("SELECT body FROM messages")))

    def test_who_works_finishes_its_to_do_first(self):
        b, pid = self.board(*TEAM); self.doing(b, pid, "claude"); self.pause(b, pid, ["codex", "claude-2"]); self.assertEqual(b.to_close(), {pid: ["codex", "claude-2"]}); how = lambda: b.snapshot()["projects"][0]["agents"]["claude"]["pause"]; self.assertEqual(how(), {"state": "finishing", "text": S.UNHEARD}); self.assertIn("Finish #1", b.in_between(pid, "claude")); self.assertEqual(how(), {"state": "finishing", "text": "Finishing #1, Draw the map"})
        said = b.use("finish_todo", pid, "claude", {"number": 1, "result": "Drawn"})["text"]; self.assertIn("STOP WORK", said); self.assertIn("You are closed then", said); self.assertEqual(b.to_close(), {}); b.facts(pid, "claude").update(waiting=1, since=time.time()); self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(b.todos(pid)[0]["status"], "done")

    def test_a_to_do_in_progress_wakes_a_listener_once(self):
        b, pid = self.board(*PAIR); self.doing(b, pid, "claude"); b.stop_work(pid, True); self.assertIsNone(b.wait(pid, "claude", 0.01)); b.paused_at[pid] -= OLD; t = b.wait(pid, "claude", 0.01); self.assertIn("STOP WORK", t); self.assertIsNone(b.wait(pid, "claude", 0.01)); f = b.facts(pid, "claude"); f.update(waiting=1, since=time.time()); self.assertEqual(b.to_close(), {})      # it may still be putting it away
        f["since"] -= OLD; self.assertEqual(b.to_close(), {pid: ["claude"]}); b.closed(pid, "claude"); self.assertEqual(b.todos(pid)[0]["status"], "open"); self.assertIn("Claude was closed while it was working. #1 is open again and may be half done.", [m["body"] for m in b.q("SELECT body FROM messages")]); self.assertTrue(b.has_mail(pid, "claude"))

    def test_an_answer_and_a_question_keep_it_open(self):
        b, pid = self.board(*PAIR); self.pause(b, pid, PAIR); b.note(pid, "claude", "How far are you?"); f = b.facts(pid, "codex"); f["needs"] = "Run a command"; self.assertEqual(b.to_close(), {}); s = b.snapshot()["projects"][0]["agents"]; self.assertEqual([s[a]["pause"]["text"] for a in PAIR], ["Answering you", "Waits for your answer"])
        self.assertIn("pause.text===" + json.dumps(s["codex"]["pause"]["text"]), (S.APP / "index.html").read_text())      # the page knows by these words that the owner has to answer before an update can go on
        f["needs"] = ""; self.assertEqual(b.to_close(), {pid: ["codex"]}); self.assertIn("Owner: How far", b.in_between(pid, "claude")); b.use("tell_owner", pid, "claude", {"message": "Half way."}); self.assertEqual(b.to_close(), {pid: ["claude"]})

    def test_it_may_simply_end_its_turn(self):
        b, pid = self.board(*PAIR); self.pause(b, pid); self.assertIsNone(b.left_early(pid, "codex")); s = b.snapshot()["projects"][0]["agents"]["codex"]; self.assertEqual((s["state"], s["attention"]), ("listening", False)); self.assertEqual(b.to_close(), {pid: ["codex"]})      # a reminder would cost a request
        self.doing(b, pid, "claude"); b.facts(pid, "claude")["last_call"] = time.time(); t = b.left_early(pid, "claude"); self.assertIn("Finish #1", t); self.assertIn("closed then", t); self.assertEqual(b.to_close(), {})

    def test_who_is_in_the_middle_of_work_hears_of_it_once(self):
        b, pid = self.board(*PAIR); b.stop_work(pid, True); self.assertEqual(b.in_between(pid, "claude"), ""); b.paused_at[pid] -= OLD; t = b.in_between(pid, "claude"); self.assertIn("STOP WORK", t); self.assertIn("Start nothing new", t); self.assertEqual(b.in_between(pid, "claude"), "")
        self.doing(b, pid, "codex"); b.note(pid, "codex", "Thanks"); t = b.in_between(pid, "codex"); self.assertIn("Owner: Thanks", t); self.assertIn("Finish #1 and nothing else", t); b.stop_work(pid, False); self.assertEqual(b.in_between(pid, "codex"), "")

    # ---------- one that works without a word to the board hears of it all the same
    def codex(self, **more):
        """Codex works in a hidden terminal: its screen moves, and one can type into it. Returns (board, project, its facts, the keys pressed, what stands where one types)."""
        b, pid = self.board("claude", "codex", "claude", turn="codex"); keys, box = [], [S.CODEX_READY]
        def type(p, agent, k, shown, stands):
            if box[0] != stands: return False
            if k: keys.append(k); box[0] = k[6:-6] if k.startswith("\x1b[200~") else S.CODEX_READY
            return True
        b.hidden = types.SimpleNamespace(type=type, link=lambda *a: types.SimpleNamespace(shown=False)); f = b.facts(pid, "codex"); return b, pid, f, keys, box
    def works(self, f, seconds=9): now = time.monotonic(); f.update(moves=(now - seconds, now), alive=now)
    PASTE = "\x1b[200~%s\x1b[201~" % S.KNOCK_PAUSED

    def test_a_busy_codex_is_told_in_its_window(self):
        b, pid, f, keys, box = self.codex(); how = lambda: b.snapshot()["projects"][0]["agents"]["codex"]["pause"]["text"]; b.stop_work(pid, True); self.works(f); b.knock(); self.assertEqual((keys, how()), ([], S.UNHEARD))      # the click can still be taken back
        b.paused_at[pid] -= OLD
        for no in ({"waiting": 1}, {"collecting": 1}, {"needs": "Asks"}, {"idle": True}, {"moves": (0.0, 0.0)}, {"moves": (time.monotonic() - 1, time.monotonic())}): was = {k: f[k] for k in no}; f.update(no); b.knock(); self.assertEqual(keys, [], no); f.update(was)      # one that has stopped, or only drew its window, is closed and not woken
        b.approvals.of = lambda *a: ["a question"]; b.knock(); del b.approvals.of; box[0] = "Dear Codex"; b.knock(); self.assertEqual(keys, []); box[0] = S.CODEX_READY
        b.knock(); self.assertEqual(keys, [self.PASTE, "\r"]); self.works(f); b.knock(); self.assertEqual((len(keys), how()), (2, S.UNHEARD)); self.assertEqual(b.to_close(), {}); self.assertIn("STOP WORK", b.status(pid, "codex")); self.assertEqual(how(), "Finishing what it is on"); self.works(f); b.knock(); self.assertEqual(len(keys), 2)      # once, and the card says when it has heard
        b.stop_work(pid, False); b.refresh(pid); b.paused_at[pid] -= OLD; self.works(f); b.knock(); self.assertEqual(keys[2:], [self.PASTE, "\r"]); self.assertIn("to refresh all agents", b.status(pid, "codex"))

    def test_the_notice_goes_when_work_goes_on(self):
        b, pid, f, keys, box = self.codex(); real = b.hidden.type; b.hidden.type = lambda p, a, k, *w: k != "\r" and real(p, a, k, *w); b.stop_work(pid, True); b.paused_at[pid] -= OLD; self.works(f); b.knock(); self.assertEqual((keys, box[0], f["typed"]), ([self.PASTE], S.KNOCK_PAUSED, S.KNOCK_PAUSED)); b.stop_work(pid, False); b.hidden.type = real; b.knock()
        self.assertEqual((keys[1:], box[0], f["typed"]), (["\x7f" * len(S.KNOCK_PAUSED)], S.CODEX_READY, "")); b.knock(); self.assertEqual(len(keys), 2)

    def test_a_notice_that_got_stuck_is_not_lost(self):
        def start():
            b, pid, f, keys, box = self.codex(); b.note(pid, "codex", "How far?"); b.run("UPDATE messages SET created=created-5"); self.works(f); return b, f, keys, box, b.hidden.type
        def later(b, f): f["typed_at"] = time.monotonic() - 60; self.works(f); b.knock()
        b, f, keys, box, real = start(); b.hidden.type = lambda p, a, k, *w: (real(p, a, k, *w), None)[1]; b.knock(); b.hidden.type = real; box[0] = keys[0][6:-6]; later(b, f); self.assertEqual((keys[-1], box[0], len(f["told_of"])), ("\r", S.CODEX_READY, 1))      # pasted, but nobody said so in time: it is sent as it stands there
        b, f, keys, box, real = start(); b.hidden.type = lambda *a: None; b.knock(); b.hidden.type = real; self.works(f); b.knock(); self.assertEqual(keys, []); later(b, f); later(b, f); self.assertEqual([k[:6] for k in keys], ["\x1b[200~", "\r"])      # it never arrived
        b, f, keys, box, real = start(); b.hidden.type = lambda p, a, k, *w: k != "\r" and real(p, a, k, *w); b.knock(); b.hidden.type = real; box[0] = "My own words"; later(b, f); self.assertEqual((len(keys), box[0]), (1, "My own words")); box[0] = S.CODEX_READY; later(b, f); later(b, f); self.assertEqual(([k[:6] for k in keys], len(f["told_of"])), (["\x1b[200~"] * 2 + ["\r"], 1))      # someone wrote there instead: their words stay, and it comes when they are gone

    def test_a_message_brings_the_pause_too(self):
        b, pid, f, keys, box = self.codex(); real = b.hidden.type; b.stop_work(pid, True); b.paused_at[pid] -= OLD; b.note(pid, "codex", "How far?"); num = b.q("SELECT id FROM messages WHERE kind='note'")[-1]["id"]; self.works(f); b.knock(); self.assertEqual(keys, []); b.run("UPDATE messages SET created=created-5"); b.knock(); self.assertEqual(keys, ["\x1b[200~%s\x1b[201~" % (S.KNOCK % (num, num)), "\r"])
        self.works(f); b.knock(); self.assertEqual(len(keys), 2); t = b.status(pid, "codex", show=["M%d" % num]); self.assertIn("How far?", t); self.assertIn("STOP WORK", t); self.works(f); b.knock(); self.assertEqual(len(keys), 2)      # one notice for both
        b, pid, f, keys, box = self.codex(); real = b.hidden.type; b.hidden.type = lambda p, a, k, *w: k != "\r" and real(p, a, k, *w); b.stop_work(pid, True); b.paused_at[pid] -= OLD; self.works(f); b.knock(); b.hidden.type = real; b.note(pid, "codex", "How far?"); b.run("UPDATE messages SET created=created-5"); b.knock(); self.works(f); b.knock(); self.assertEqual([k[:14] for k in keys], [self.PASTE[:14], "\x7f" * 14, "\x1b[200~The owne", "\r"]); self.assertIn("wrote to you", keys[2])

    def test_a_project_off_the_board_holds_up_no_other(self):
        b, gone, *_ = self.codex(); b.run("UPDATE agents SET kind='grok' WHERE project=? AND id='claude'", gone); pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('Q','/tmp','G',1,'working','codex')"); [b.enroll(pid, dict(dict.fromkeys(("provider", "provider_type", "model", "effort", "label")), kind=k)) for k in PAIR]; keys = []; b.hidden.type = lambda p, a, k, *w: not keys.append((p, k))
        b.facts(pid, "codex").update(seen=time.time(), met=True); b.stop_work(gone, True); b.stop_work(pid, True); b.paused_at[pid] -= OLD; b.paused_at[gone] -= OLD; [self.works(b.facts(p, "codex")) for p in (gone, pid)]; b.run("UPDATE projects SET archived=1 WHERE id=?", gone); b.knock(); self.assertEqual({p for p, k in keys}, {pid})
        ask = lambda **d: S.Handler.hook(types.SimpleNamespace(board=b), "notes", gone, "claude", d); self.assertEqual((ask(), ask(take=True)), ({"waiting": False}, {"text": ""}))

    def test_a_screen_that_moves(self):
        b, pid = self.board(*PAIR); b.approvals = S.approvals.Approvals(b, lambda *a: None); f = b.facts(pid, "codex"); now = [100.0]
        with mock.patch.object(S.time, "monotonic", lambda: now[0]):
            for t, want in ((100, (100, 100)), (102, (100, 102)), (104, (100, 104)), (108, (108, 108))): now[0] = t; b.on_screen(pid, "codex", [str(t)]); self.assertEqual(f["moves"], want)

    def test_grok_hears_between_two_steps(self):
        b, pid = self.board("claude", "grok", turn="grok"); ask = lambda **d: S.Handler.hook(types.SimpleNamespace(board=b), "notes", pid, "grok", d); self.assertEqual(ask(), {"waiting": False}); b.stop_work(pid, True); self.assertEqual(ask(), {"waiting": False}); b.paused_at[pid] -= OLD; f = b.facts(pid, "grok"); f["idle"] = True; self.assertEqual(ask(take=True), {"text": ""})      # one that has stopped is not woken
        self.assertEqual(ask(), {"waiting": True}); self.assertFalse(f["idle"]); t = ask(take=True)["text"]; self.assertIn("STOP WORK", t); self.assertIn("Start nothing new", t); self.assertEqual((ask(), ask(take=True)), ({"waiting": False}, {"text": ""}))

    def test_every_way_of_hearing_counts(self):
        for hear in (lambda b, p: b.status(p, "claude"), lambda b, p: b.reply(p, "claude", "Done."), lambda b, p: b.in_between(p, "claude"), lambda b, p: (b.facts(p, "claude").update(last_call=1), b.left_early(p, "claude")), lambda b, p: b.wait(p, "claude", 0.01)):
            b, pid = self.board(*PAIR); self.doing(b, pid, "claude"); self.pause(b, pid); how = lambda: b.snapshot()["projects"][0]["agents"]["claude"]["pause"]["text"]; self.assertEqual(how(), S.UNHEARD); hear(b, pid); self.assertEqual(how(), "Finishing #1, Draw the map"); self.assertEqual(b.in_between(pid, "claude"), "")

    # ---------- found in review
    def quiet(self, b, pid, agent, seconds): b.facts(pid, agent)["alive"] -= seconds
    def test_one_that_was_got_going_again_is_not_closed(self):
        """It had stopped with a To Do in progress. The owner typed continue in its window, and it works without a word to the board."""
        b, pid = self.board(*PAIR); self.doing(b, pid, "claude"); b.approvals = S.approvals.Approvals(b, lambda *a: None); f = b.facts(pid, "claude"); f["idle"] = True; self.pause(b, pid); self.assertEqual(b.to_close(), {}); self.assertEqual(b.snapshot()["projects"][0]["agents"]["claude"]["pause"]["text"], "Finishing #1, Draw the map"); self.quiet(b, pid, "claude", S.QUIET + 1); b.on_screen(pid, "claude", ["Working"]); self.assertEqual(b.to_close(), {})
        h = S.Handler.__new__(S.Handler); h.board = b; h.hook("clear", pid, "claude", {"hook_event_name": "PreToolUse"}); self.assertFalse(f["idle"]); f["idle"] = True; h.hook("clear", pid, "claude", {"agent_id": "helper"}); self.assertTrue(f["idle"]); self.quiet(b, pid, "claude", S.QUIET + 1); self.assertEqual(b.to_close(), {pid: ["claude"]})      # nothing moves any more
        b.closed(pid, "claude"); self.assertEqual(b.todos(pid)[0]["status"], "open")

    def test_taken_back_at_once_nothing_has_changed(self):
        b, pid = self.board(*TEAM); [b.facts(pid, a).update(last_call=time.time()) for a in b.ids(pid)]; b.ask_members(pid, "claude", [{"member": "codex", "task": "Look at the bridge"}]); self.assertIn("LOOK", b.wait(pid, "codex", 0.01)); b.stop_work(pid, True); self.assertIn("call the board tool report", b.left_early(pid, "codex")); self.assertIn("wait now", b.left_early(pid, "claude")); self.assertEqual((b.to_close(), b.facts(pid, "claude")["idle"]), ({}, False))      # it is reminded as ever
        self.assertEqual(S.resume(b, pid, "pick_up"), 0); self.assertEqual(len(b.looks(pid)), 1); self.assertIn("went to Claude", b.report(pid, "codex", "It holds.")); self.assertIn("YOU HAVE CONTROL", b.wait(pid, "claude", 0.01))

    def test_a_report_is_finished_first(self):
        b, pid = self.board(*TEAM); self.doing(b, pid, "claude"); b.ask_members(pid, "claude", [{"member": "codex", "task": "Look at the bridge"}, {"member": "claude-2", "task": "Look at the harbor"}]); b.wait(pid, "codex", 0.01); b.facts(pid, "claude")["collecting"] = 1; self.pause(b, pid, ["claude-2"]); self.assertEqual(b.to_close(), {pid: ["claude-2"]}); b.closed(pid, "claude-2"); self.assertEqual([x["num"] for x in b.looks(pid)], [1])      # one that never began
        self.assertIn("Finish looking into R1, call report", b.in_between(pid, "codex")); s = b.snapshot()["projects"][0]["agents"]; self.assertEqual((s["codex"]["pause"]["text"], s["claude"]["pause"]["text"]), ("Finishing its report R1", S.UNHEARD)); self.assertIn("call the board tool report", (b.facts(pid, "codex").update(last_call=1), b.left_early(pid, "codex"))[1]); b.report(pid, "codex", "It holds."); self.assertIsNone(b.left_early(pid, "codex")); self.assertEqual(b.to_close(), {pid: ["codex"]})
        t = b.get_reports(pid, "claude", 0.01); self.assertIn("It holds.", t); self.assertIn("before it began", t); b.finish_todo(pid, "claude", 1, "Drawn"); self.assertEqual(b.to_close(), {pid: ["claude"]})

    def test_a_question_before_it_connected(self):
        b, pid = self.board(*PAIR); b.facts(pid, "codex").update(seen=0.0, launched=time.time()); b.approvals.add(pid, "codex", kind="trust", title="Trust this folder?", text="/tmp", source="screen"); self.assertEqual(b.mood(pid, b.member(pid, "codex"))[0], "trust"); b.stop_work(pid, True); s = b.snapshot()["projects"][0]; self.assertEqual(s["agents"]["codex"]["pause"]["state"], "closing"); self.assertFalse(s["stopped"]); b.close_now(pid, "codex"); self.assertEqual(b.to_close(), {pid: ["codex"]})
        b.facts(pid, "codex").update(closing=False, now=False); b.paused_at[pid] -= OLD; self.assertEqual(b.to_close(), {pid: ["codex"]}); b.facts(pid, "codex").update(closing=False); b.note(pid, "codex", "Hm?"); self.assertEqual(b.to_close(), {}); self.assertEqual(self.how(b, pid)["codex"], "finishing")      # it is there to answer

    def test_nobody_hangs_on_for_ever(self):
        b, pid = self.board(*PAIR); self.pause(b, pid); b.hidden = type("Hidden", (), {"link": lambda self, *a: type("Link", (), {"shown": False})()})(); self.assertEqual(b.to_close(), {}); self.quiet(b, pid, "codex", S.SILENT + 1); self.assertEqual(b.to_close(), {pid: ["codex"]})      # nobody saw it stop
        self.doing(b, pid, "claude"); b.approvals.add(pid, "claude", kind="other", title="Reached its limit", text="Later", source="notice", why=S.approvals.GO_ON); self.assertEqual(b.to_close(), {pid: ["claude"]})      # that is no question
        b, pid = self.board(*PAIR); self.pause(b, pid); b.approvals.add(pid, "codex", kind="command", title="Run", text="make", source="hook"); b.hidden = None; self.quiet(b, pid, "codex", 9 * S.SILENT); self.assertEqual(b.to_close(), {})      # but a real one waits for the owner, however long

    def test_resuming_while_the_app_still_looks_around(self):
        b, pid = self.board(*PAIR); self.pause(b, pid); b.facts(pid, "codex").update(seen=0.0, met=False); b.opened = time.time(); self.assertTrue(self.refused(S.resume, b, pid, "pick_up")); self.assertTrue(b.project(pid)["stop"]); self.assertEqual(b.resuming, set())

    def test_closing_one_now_leaves_the_others_their_moment(self):
        b, pid = self.board(*TEAM); [b.facts(pid, a).update(waiting=1) for a in b.ids(pid)]; b.stop_work(pid, True); at = b.snapshot()["projects"][0]["closes_at"]; b.close_now(pid, "codex"); self.assertEqual(b.to_close(), {pid: ["codex"]}); self.assertEqual(b.snapshot()["projects"][0]["closes_at"], at)

    def test_control_can_go_to_one_that_is_closed(self):
        b, pid = self.board(*TEAM); self.pause(b, pid); b.closed(pid, "codex"); b.facts(pid, "codex")["seen"] = 0.0; self.assertIn("STOP WORK", (b.done(pid, "claude", "Draw the pier next", None, "codex"), b.reply(pid, "claude", ""))[1]); self.assertEqual(b.project(pid)["turn"], "codex"); self.assertTrue(b.has_mail(pid, "codex"))      # it reads that when work goes on

    def test_close_now(self):
        b, pid = self.board(*TEAM); self.assertIn("not paused", self.refused(b.close_now, pid)); self.doing(b, pid, "claude"); b.stop_work(pid, True); b.facts(pid, "codex")["needs"] = "Run a command"; b.close_now(pid, "claude"); self.assertEqual(b.to_close(), {pid: ["claude"]}); b.closed(pid, "claude"); self.assertEqual(b.todos(pid)[0]["status"], "open")
        self.assertIn("not running", self.refused(b.close_now, pid, "claude")); self.refused(b.close_now, pid, "zed"); b.close_now(pid); self.assertEqual(b.to_close(), {pid: ["codex", "claude-2"]})

    def test_one_that_cannot_be_closed_stands_by(self):
        b, pid = self.board(*PAIR); self.pause(b, pid, PAIR); b.to_close(); b.closed(pid, "claude", "Its window could not be matched"); b.closed(pid, "codex"); self.assertEqual(self.how(b, pid)["claude"], "closing"); b.facts(pid, "claude")["kept_from"] -= S.STAYS; s = b.snapshot()["projects"][0]      # not at once: often it ends a moment later
        self.assertTrue(s["stopped"]); self.assertEqual(s["agents"]["claude"]["pause"], {"state": "here", "text": "Its window could not be matched"}); self.assertEqual(b.to_close(), {})
        self.assertEqual(b.facts(pid, "claude")["kept_at"], float("inf")); b.facts(pid, "claude")["kept_at"] = time.time() - 16; self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(self.how(b, pid)["claude"], "here"); b.closed(pid, "claude", "Still"); b.facts(pid, "claude")["kept_at"] = time.time() - 16; self.assertEqual(b.to_close(), {}); b.facts(pid, "claude")["kept_at"] = time.time() - 61; self.assertEqual(b.to_close(), {pid: ["claude"]}); b.closed(pid, "claude", "Still"); b.close_now(pid, "claude"); self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(self.how(b, pid)["claude"], "closing")
        b.closed(pid, "claude", "Still"); self.assertIsNone(b.wait(pid, "claude", 0.01)); b.stop_work(pid, False); self.assertEqual(b.facts(pid, "claude")["kept"], ""); self.assertIn("YOU HAVE CONTROL", b.wait(pid, "claude", 0.01))
        # it has ended after all: then it counts as closed, with everything that belongs to that
        self.doing(b, pid, "claude"); b.stop_work(pid, True); b.facts(pid, "claude")["now"] = True; b.to_close(); b.closed(pid, "claude", "Still"); self.assertEqual(b.todos(pid)[-1]["status"], "doing"); b.facts(pid, "claude")["seen"] = 0.0; b.to_close(); self.assertEqual((b.facts(pid, "claude")["kept"], b.todos(pid)[-1]["status"]), ("", "open"))

    def test_one_look_that_misses_a_session_is_not_enough(self):
        """On a busy Mac macOS's list can lack a program for a moment, and one that has just ended still looks connected."""
        b, pid = self.board(*PAIR); one = lambda a, n: {"pid": n, "start": "x", "agent": a, "use": "agent", "hidden": True}; both = [one("claude", 1), one("codex", 2)]; asked = []
        def close(folder, project, group, shows=None): asked.extend(s["agent"] for s in group); return [{"agent": s["agent"], "result": "closed", "detail": ""} for s in group]
        def go(*looks):
            looks = list(looks); asked.clear(); self.pause(b, pid, PAIR); [b.facts(pid, a).update(seen=time.time() + 60, closing=True) for a in PAIR]
            with mock.patch.object(S.terminals, "processes", lambda also=(): {}), mock.patch.object(S.terminals, "find", lambda *a: looks.pop(0) if len(looks) > 1 else looks[0]), mock.patch.object(S.terminals, "close", close), mock.patch.object(S.terminals, "viewers", lambda *a: []), mock.patch.object(S, "STAYS", 0.5): S.close_paused(b, pid, list(PAIR))
            return {a: b.facts(pid, a)["kept"] for a in PAIR}
        self.assertEqual((go([], both[1:], both), sorted(asked)), ({"claude": "", "codex": ""}, ["claude", "codex"])); r = go(both[1:]); self.assertIn("not from a terminal", r["claude"]); self.assertEqual(r["codex"], "")
        looks = [[], both]; [b.facts(pid, a).update(seen=time.time() + 60) for a in PAIR]      # the same before a project is removed
        with mock.patch.object(S.terminals, "processes", lambda also=(): {}), mock.patch.object(S.terminals, "find", lambda *a: looks.pop(0) if len(looks) > 1 else looks[0]), mock.patch.object(S.terminals, "viewers", lambda *a: []): self.assertIn("End them first", self.refused(S.remove_project, b, pid))

    def test_a_session_that_looks_changed_is_looked_for_once_more(self):
        """What the first look found can have been a passing thing. Only one that is different twice is told to the owner."""
        b, pid = self.board(*PAIR); one = lambda a, n: {"pid": n, "start": "x", "agent": a, "use": "agent", "hidden": True}; both = [one("claude", 1), one("codex", 2)]; asked = []
        for times, why in ((1, ""), (9, S.terminals.CHANGED.rstrip("."))):
            def close(folder, project, group, shows=None): asked.append([s["agent"] for s in group]); return [{"agent": s["agent"], "result": "still_open", "detail": S.terminals.CHANGED} if s["agent"] == "codex" and len(asked) <= times else {"agent": s["agent"], "result": "closed", "detail": ""} for s in group]
            asked.clear(); self.pause(b, pid, PAIR); [b.facts(pid, a).update(seen=time.time() + 60, closing=True) for a in PAIR]
            with mock.patch.object(S.terminals, "processes", lambda also=(): {}), mock.patch.object(S.terminals, "find", lambda *a: both), mock.patch.object(S.terminals, "close", close), mock.patch.object(S, "STAYS", 0.5): S.close_paused(b, pid, list(PAIR))
            self.assertEqual((asked, b.facts(pid, "claude")["kept"], b.facts(pid, "codex")["kept"]), ([["claude", "codex"], ["codex"]], "", why))

    def test_a_local_agent_stays(self):
        b, pid = self.board(*PAIR); b.run("UPDATE agents SET kind='local', provider='omlx', provider_type='omlx', model='m' WHERE id='codex'"); self.pause(b, pid, PAIR); self.assertEqual(b.to_close(), {pid: ["claude"]}); self.assertEqual(b.snapshot()["projects"][0]["agents"]["codex"]["pause"], {"state": "here", "text": "Stands by"}); b.updates.write({"projects": [pid], "with": "pick_up", "at": time.time(), "back": False}); u = b.updates.status(); self.assertEqual((len(u["waiting"]), u["stuck"]), (1, [])); self.assertIn("Claude", u["waiting"][0]); b.updates.write(None); b.close_now(pid); self.assertFalse(b.facts(pid, "codex")["now"])

    # ---------- what stays closed
    def test_reconnecting_leaves_a_paused_board_alone(self):
        b, pid = self.board(*PAIR); self.pause(b, pid); [b.closed(pid, a) for a in PAIR]; self.assertEqual(b.restorable(pid), ([], S.PAUSED)); self.assertEqual(b.gone(pid)[0], list(PAIR)); s = b.snapshot()["projects"][0]; self.assertEqual((s["can"]["restore"], s["why"]["restore"], s["stopped"]), (False, S.PAUSED, True))
        self.assertIn(S.PAUSED, self.refused(S.restore, b, pid)); self.assertIn(S.PAUSED, self.refused(S.restore, b, pid, "codex")); self.refused(S.restore_all, b); a = s["agents"]["codex"]; self.assertEqual((a["can"]["reopen"], a["why"]["reopen"]), (False, S.PAUSED)); b.note(pid, "codex", "Are you there?"); self.assertTrue(b.snapshot()["projects"][0]["agents"]["codex"]["can"]["reopen"]); [b.facts(pid, a).update(failed="It could not start.") for a in PAIR]; self.assertEqual([a["can"]["reopen"] for a in b.snapshot()["projects"][0]["agents"].values()], [False, True]); [b.facts(pid, a).update(failed="") for a in PAIR]
        b.stop_work(pid, False); s = b.snapshot()["projects"][0]; self.assertTrue(s["can"]["restore"]); self.assertEqual({a["state"] for a in s["agents"].values()}, {"offline"}); self.assertIsNone(s["agents"]["codex"]["pause"])

if __name__ == "__main__": unittest.main()
