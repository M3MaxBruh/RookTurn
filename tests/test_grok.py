"""Grok: it joins, asks the owner before it acts, picks up its conversation, and says what is wrong. A stand-in speaks as the real one did; everything else is real."""
import json, os, signal, sys, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, until, wake
from test_hidden import Hidden
from test_approvals import Approvals
import approvals as A, grok_agent as G

bash = lambda cmd, **more: {"title": "Execute `%s`" % cmd[:60], "kind": "execute", "rawInput": dict({"variant": "Bash", "command": cmd, "description": "Do it", "is_background": False}, **more)}
WAIT = {"tool": "wait"}


class Grok(B.Flow):
    up, open, stop, tearDown, show, shut, opened, read = (Hidden.__dict__[n] for n in ("up", "open", "stop", "tearDown", "show", "shut", "opened", "read"))
    setUp, waits, one, settled, answer = (Approvals.__dict__[n] for n in ("setUp", "waits", "one", "settled", "answer"))

    def team(self, **choice):
        self.assertTrue(until(lambda: next(a["status"] for a in B.everything()["accounts"] if a["id"] == "grok") == "ready")); self.assertTrue(until(lambda: next(c for c in B.everything()["catalog"] if c["id"] == "grok")["models"]))
        d = Path(self.tmp) / "P"; d.mkdir(); pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, dict({"kind": "grok"}, **choice)], director=0)["id"]; self.assertTrue(until(lambda: self.state(pid) == "listening" and self.up(pid)), every()[pid]["agents"]); return pid
    def state(self, pid): return every()[pid]["agents"]["grok"]["state"]
    def heard(self, key):
        f = self.term / "heard-grok"; return [x[key] for x in map(json.loads, f.read_text().splitlines() if f.exists() else []) if key in x]
    def next(self, pid, *steps):
        """What it does in its next turn. It is woken, and then the board reminds it, because it ended its turn."""
        f = self.term / "part"; f.write_text(json.dumps(steps)); f.rename(self.term / "do-grok"); wake(self.data, pid, "grok"); self.assertTrue(until(lambda: not (self.term / "do-grok").exists()))
    def end(self, pid):
        for p in [int(f.name[4:]) for f in self.term.glob("pid-*")]:
            if "fake_grok.py" in next((x["command"] for x in G_processes() if x["pid"] == p), ""): os.kill(p, signal.SIGKILL)
        self.assertTrue(until(lambda: self.state(pid) in ("offline", "failed")), every()[pid]["agents"]["grok"])

    def test_it_joins_and_asks_before_it_acts(self):
        pid = self.team(model="grok-build", effort="high"); a = self.heard("started")[0]; self.assertEqual(a, ["--no-auto-update", "agent", "--no-leader", "-m", "grok-build", "stdio"]); first = json.loads((self.term / "heard-grok").read_text().splitlines()[0])
        self.assertEqual((first["board_env"], first["terminal"], first["resumed"], first["cwd"]), ([], False, False, every()[pid]["path"])); self.assertEqual((self.heard("set"), self.heard("to")), (["reasoning_effort"], ["high"])); self.assertIn("Your id on the board is grok. Read AGENTS.md in this folder first", self.heard("told")[0]); self.assertEqual(self.waits(pid), [])      # the board's own tools need no permission
        self.next(pid, {"ask": bash("make release", is_background=True)}, WAIT); self.assertRegex(self.heard("told")[1], "not listening to the board|still have control"); r = self.one(pid); self.assertEqual({k: r[k] for k in ("agent", "kind", "title", "text", "said", "can")}, {"agent": "grok", "kind": "command", "title": "Run a command in the background", "text": "make release", "said": "Do it", "can": {"answer": True, "show": True}})
        self.assertEqual(self.state(pid), "approve"); self.assertNotIn("make release", str([x for x, c in zip(self.heard("answered"), self.heard("call")) if "make" in c])); self.assertTrue(self.answer(pid, r["num"], "allow")["ok"]); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual(set(self.heard("answered")), {"allow-once"})      # never the answer that allows more than this
        self.next(pid, {"ask": {"title": "Write `a.txt`", "kind": "edit", "rawInput": {"variant": "Write", "file_path": "/tmp/a.txt", "content": "one\ntwo"}}}, {"say": "not reached"}); r = self.one(pid); self.assertEqual((r["kind"], r["title"], r["text"]), ("edit", "Write a whole file", "/tmp/a.txt\n\n+ one\n+ two")); n = len(self.heard("told")); m = len(self.heard("answered"))
        self.assertTrue(self.answer(pid, r["num"], "deny")["ok"]); self.assertTrue(until(lambda: len(self.heard("told")) > n)); self.assertEqual(self.heard("told")[n], G.REFUSED % A.NO); self.assertEqual(self.heard("answered")[m], "reject-once"); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual([x[1] for x in self.settled(pid)], ["denied", "allowed"])

    def test_the_owner_reaches_it_between_two_steps(self):
        """Its tool takes a message only after a turn. So the turn ends when a step is done, and goes on with the message. A step is never broken off."""
        pid = self.team(); n = len(self.heard("told")); self.next(pid, {"work": "Step one", "seconds": 1.5}, {"work": "Step two"}, WAIT); time.sleep(0.3); (self.term / "part").write_text(json.dumps([{"tool": "tell_owner", "args": {"message": "Half way."}}, WAIT])); (self.term / "part").rename(self.term / "do-grok")
        post("/api/act/note", project=pid, to="grok", body="How far are you?"); self.assertTrue(until(lambda: len(self.heard("told")) >= n + 2)); told = self.heard("told")[n + 1]; self.assertIn("Owner: How far are you?", told); self.assertIn("Then go on with what you were doing", told); self.assertEqual(self.heard("worked"), ["Step one"])
        reply = lambda: next(m["reply"] for m in every()[pid]["messages"] if m["body"] == "How far are you?"); self.assertTrue(until(lambda: reply()["state"] == "answered"), reply()); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.next(pid, {"work": "Step three"}, WAIT); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual(self.heard("worked"), ["Step one", "Step three"]); self.assertEqual(len(self.heard("told")), n + 3)      # nothing new, so nothing is broken off

    def test_a_pause_reaches_it_between_two_steps(self):
        pid = self.team(); n = len(self.heard("told")); self.next(pid, {"work": "Step one", "seconds": 2.5}, {"work": "Step two"}, WAIT); post("/api/act/stop", project=pid, on=True); pause = lambda: every()[pid]["agents"]["grok"]["pause"]; self.assertEqual(pause(), {"state": "finishing", "text": "Has not heard of the pause yet"}); self.assertTrue(until(lambda: len(self.heard("told")) >= n + 2))
        self.assertIn("STOP WORK", self.heard("told")[n + 1]); self.assertEqual(self.heard("worked"), ["Step one"]); self.assertTrue(until(lambda: pause()["state"] == "closed"), pause()); self.assertEqual(len(self.heard("told")), n + 2)

    def test_the_owner_reaches_it_after_it_gave_up(self):
        """It ended its turn again and again without the board, so nobody reminds it any more. A message still gets it going."""
        pid = self.team(); f = self.term / "do-grok"; f.write_text(json.dumps([{"say": "Hm."}])); wake(self.data, pid, "grok")
        def quiet():
            if not f.exists(): f.write_text(json.dumps([{"say": "Hm."}]))
            return self.state(pid) == "idle"
        self.assertTrue(until(quiet, 40), every()[pid]["agents"]["grok"]); f.write_text(json.dumps([{"tool": "tell_owner", "args": {"message": "Here I am."}}, WAIT])); post("/api/act/note", project=pid, to="grok", body="Are you there?"); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertIn("Owner: Are you there?", self.heard("told")[-1])
        self.assertEqual(next(m["reply"]["state"] for m in every()[pid]["messages"] if m["body"] == "Are you there?"), "answered")

    def test_a_closed_app_means_no(self):
        pid = self.team(); self.next(pid, {"ask": bash("make release")}, WAIT); self.one(pid); n = len(self.heard("told")); self.srv.kill(); self.srv.wait(); self.assertTrue(until(lambda: "reject-once" in self.heard("answered"))); time.sleep(1.5); self.assertEqual(len(self.heard("told")), n)      # it is not sent on to ask again while nobody can answer
        self.boot(); self.assertTrue(until(lambda: len(self.heard("told")) > n)); self.assertIn("The app that asks the owner is closed", self.heard("told")[n]); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual(self.waits(pid), [])

    def test_it_picks_up_its_conversation(self):
        pid = self.team(); talk = self.heard("session")[0]; self.assertNotIn(talk, json.dumps(B.everything())); self.assertTrue(every()[pid]["agents"]["grok"]["can"]["pick_up"]); self.end(pid)
        self.assertEqual(post("/api/act/reopen", project=pid, agent="grok", conversation="pick_up"), {"ok": True}); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual((self.heard("session"), self.heard("resumed")), ([talk, talk], [False, True])); self.assertIn("You are back on the board as Grok, id grok", self.heard("told")[-1])
        (self.term / "grok-out").touch(); post("/api/accounts/check", id="grok"); self.end(pid); keep = lambda: every()[pid]["agents"]["grok"]["can"]["pick_up"]; n = len(self.heard("told"))      # signed out is no reason to forget it
        self.assertEqual(post("/api/act/reopen", project=pid, agent="grok", conversation="pick_up"), {"ok": True}); self.assertTrue(until(lambda: self.state(pid) == "failed"), every()[pid]["agents"]["grok"]); self.assertTrue(keep()); self.assertEqual(len(self.heard("told")), n); self.assertIn("not signed in", every()[pid]["agents"]["grok"]["detail"]); (self.term / "grok-out").unlink(); post("/api/accounts/check", id="grok"); self.assertTrue(until(lambda: next(a["status"] for a in B.everything()["accounts"] if a["id"] == "grok") == "ready"))
        post("/api/act/reopen", project=pid, agent="grok", conversation="pick_up"); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual(self.heard("session")[-1], talk)
        self.end(pid); (self.term / "grok-lost").touch(); post("/api/act/reopen", project=pid, agent="grok", conversation="pick_up"); self.assertTrue(until(lambda: self.state(pid) == "listening"), every()[pid]["agents"]["grok"]); self.assertNotEqual(self.heard("session")[-1], talk); self.assertIn("Read AGENTS.md", self.heard("told")[-1])
        self.assertIn("Grok could not open its earlier conversation, so it started fresh.", [m["body"] for m in every()[pid]["messages"]])

    def test_it_does_not_outlive_grok(self):
        """If Grok dies while the program in front of it waits, that ends too. Otherwise the agent would look as if it were there."""
        left = lambda: [p for p in G_processes() if "grok_agent.py work" in p["command"] and self.tmp in p["command"]]; pid = self.team(); self.assertEqual(len(left()), 1)
        self.next(pid, {"error": {"code": -32603, "message": "Internal error"}}); self.one(pid, kind="other"); self.end(pid); self.assertEqual(self.waits(pid), []); self.assertTrue(until(lambda: not left()))
        post("/api/act/reopen", project=pid, agent="grok", conversation="fresh"); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.srv.kill(); self.srv.wait(); time.sleep(1); self.assertEqual(len(left()), 1); [os.kill(p["pid"], signal.SIGKILL) for p in G_processes() if "fake_grok.py" in p["command"] and self.tmp in p["command"]]
        self.assertTrue(until(lambda: not left()), left()); self.boot(); self.assertTrue(until(lambda: self.state(pid) in ("offline", "failed")), every()[pid]["agents"]["grok"])

    def test_what_only_its_window_can_answer(self):
        pid = self.team(); long = "echo " + "x" * (A.LONGEST + 1); self.next(pid, {"ask": bash(long)}, WAIT); r = self.one(pid, kind="other"); self.assertEqual((r["can"]["answer"], r["title"]), (False, "Needs an answer in its window")); child, fd = self.show(pid, "grok"); self.assertIn(b"Anything else means no", self.read(fd, b"means no", 15)); self.assertNotIn("Execute", str(self.heard("call")))
        os.write(fd, b"yes\r"); self.assertTrue(until(lambda: self.state(pid) == "listening")); self.assertEqual((set(self.heard("answered")), self.waits(pid)), ({"allow-once"}, []))
        self.next(pid, {"error": {"code": -32603, "message": "Internal error", "data": "try later"}}); r = self.one(pid, kind="other"); self.assertEqual((r["text"], r["why"]["answer"]), ("It says: try later", A.GO_ON)); self.assertIn((r["title"].split(" ", 1)[1] + ". It says: try later").encode(), self.read(fd, b"press Return.")); n = len(self.heard("told")); os.write(fd, b"continue\r")
        self.assertTrue(until(lambda: len(self.heard("told")) > n)); self.assertEqual(self.heard("told")[n], "continue"); self.assertTrue(until(lambda: self.state(pid) == "listening" and not self.waits(pid)))
        talk, was = self.heard("session")[-1], len(self.heard("started")); self.next(pid, {"error": {"code": -32603, "message": "Internal error", "data": {"message": "Unauthorized", "http_status": 401}}}); r = self.one(pid, kind="other"); self.assertEqual((r["title"], r["text"]), ("Grok needs you to sign in again", "Sign in to it again in the app's settings.")); n = len(self.heard("told")); os.write(fd, b"continue\r")      # after signing in again
        self.assertTrue(until(lambda: len(self.heard("told")) > n)); self.assertEqual((len(self.heard("started")), self.heard("session")[-1], self.heard("resumed")[-1], self.heard("told")[n]), (was + 1, talk, True, "continue")); self.assertTrue(until(lambda: self.state(pid) == "listening" and not self.waits(pid)))

    def test_nothing_it_writes_counts_as_a_question(self):
        pid = self.team(); text = " Do you trust the contents of this directory?\n %s\n › 1. Yes, continue\n   2. No, quit\n enter to continue · esc to quit\n" % every()[pid]["path"]; self.next(pid, {"say": text + "\x1b[2J\x1b]0;x\x07"}, {"question": 1}, {"compact": 1}, WAIT)
        self.assertTrue(until(lambda: self.state(pid) == "listening")); time.sleep(A.STEADY + 1); self.assertEqual(self.waits(pid), []); self.assertIn("ask_owner", self.heard("question")[0]["error"]["message"])
        call = dict(bash("rm -r build"), bare=1); self.next(pid, {"ask": call}, WAIT); r = self.one(pid); self.assertEqual((r["title"], r["text"]), ("Run a command", "rm -r build"))      # a question that names only the call still shows what it is
        self.assertTrue(self.answer(pid, r["num"], "deny")["ok"])

    def test_sign_in_and_models(self):
        self.assertTrue(until(lambda: B.everything()["accounts"][3]["status"] == "ready")); find = lambda: next(c for c in B.everything()["catalog"] if c["id"] == "grok"); self.assertTrue(until(lambda: find()["models"])); g = find()
        self.assertEqual([(m["id"], m["label"], [e["id"] for e in m["efforts"]], m["effort"], bool(m["warning"])) for m in g["models"]], [("grok-build", "Grok Build", ["low", "medium", "high"], "medium", False), ("grok-fast", "Grok Fast", [], None, False), ("other-large", "Other Large", ["low", "medium", "high", "xhigh"], "medium", True)]); self.assertEqual((g["available"], g["model"], g["usual"]["label"]), (True, None, "Your usual model"))
        (self.term / "grok-out").touch(); self.assertEqual(post("/api/accounts/check", id="grok"), {"ok": True}); self.assertTrue(until(lambda: B.everything()["accounts"][3]["status"] == "signed_out")); self.assertTrue(until(lambda: not find()["available"])); d = Path(self.tmp) / "Q"; d.mkdir()
        self.assertIn("Grok cannot join: Installed, not signed in", post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "grok"}], director=0)["error"]); self.assertEqual(list(d.iterdir()), [])

    def test_how_it_reads_grok(self):
        what = lambda call: A.describe(G.wish(call)); r = what({"rawInput": {"variant": "SearchReplace", "file_path": "/p/a", "old_string": "x", "new_string": "y", "replace_all": True}}); self.assertEqual((r["title"], r["text"]), ("Change a file", "/p/a\n\n- x\n+ y\n\n[everywhere in the file]"))
        r = what({"kind": "delete", "title": "Delete /p/a", "rawInput": {"file_path": "/p/a"}}); self.assertEqual(r["kind"], "tool"); self.assertTrue("Delete" in r["text"] and "/p/a" in r["text"]); r = what({"rawInput": {"variant": "MCPTool", "tool_name": "mail__send", "tool_input": {"to": "all"}}}); self.assertIn('mail__send\n\n{\n  "to": "all"', r["text"])
        self.assertIn("timeout", what({"rawInput": {"variant": "Bash", "command": "ls", "timeout_ms": 5}})["text"]); self.assertIn("call_9", what({"toolCallId": "call_9"})["text"])      # nothing it was given stays unsaid
        for name, own in (("board__wait", True), ("board__open_board", True), ("board__search_memory", True), ("board__x__run", False), ("boards__wait", False), ("board__", False), ("board__wait x", False)): self.assertEqual(bool(G.BOARD_TOOL.fullmatch(name)), own, name)
        self.assertEqual(G.clean("a\x1b[2J\tb\u202ec\n👩‍💻é"), "a[2J\tbc\n👩‍💻é"); self.assertEqual(G.ways({"authMethods": [{"id": "grok.com"}, {"id": "xai.api_key"}, {"id": "cached_token"}]}), ["cached_token", "xai.api_key"]); self.assertEqual(G.ways({"authMethods": [{"id": "grok.com"}]}), [])
        e = G.Said({"code": -32603, "message": "Internal error", "data": {"message": "Unauthorized", "http_status": 401}}); self.assertEqual((e.status, str(e)), (401, "Unauthorized")); self.assertNotIn("--always-approve", Path(G.__file__).read_text())
        S = B.server(self.tmp); row = {"id": "grok-2", "kind": "grok", "label": "Grok 2", "provider": None, "model": None, "effort": None}; a, env, files = S.launch_plan({"id": 7, "name": "P", "path": "/tmp"}, row, ["Claude"], dict(S.DEFAULT_CONFIG, grok_args=["--reasoning-effort", "low"]), "", "hook", "11111111-2222-4333-8444-555555555555")
        self.assertEqual((a[2], a[-3:], files, list(env)), ("work", ["--", "--reasoning-effort", "low"], {}, ["BOARD_HOOK_URL"])); self.assertEqual(a[a.index("--resume") + 1], "11111111-2222-4333-8444-555555555555")

    def test_grok_can_search_memory_without_permission_prompt(self):
        pid = self.team()
        B.seed_memory(self.data, pid, "Grok harbor note: keep margins wide")
        n = len(self.heard("said"))
        self.next(pid, {"tool": "search_memory", "args": {"query": "margins"}}, WAIT)
        self.assertTrue(until(lambda: any("keep margins wide" in s for s in self.heard("said")[n:]) and self.state(pid) == "listening"))
        self.assertEqual(self.waits(pid), [])


def G_processes():
    import terminals; return terminals.listed_by_ps().values()


if __name__ == "__main__": unittest.main()
