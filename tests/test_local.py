"""Local agents: file limits, and whole turns against a scripted model server."""
import json, os, shutil, sys, tempfile, threading, time, unittest, unittest.mock as mock
from http.server import BaseHTTPRequestHandler
from pathlib import Path
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), os.environ.get("BOARD_APP") or str(HERE.parent / "src")]
import local_agent as L
from local_server import LocalServer
import test_board as B
from test_board import Agent, post, state
MODEL = "Example-35B-A3B-MLX-4bit"

class Model:
    """An oMLX with one model that answers from a script: a string is plain text, (name, args) a tool call, a function is called with the request."""
    def __init__(self):
        me = self; self.script, self.asked, self.loaded, self.keys, self.folder = [], [], True, [], None
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def out(self, code, body, kind="application/json"):
                self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def do_GET(self):
                if self.path == "/health": return self.out(200, b'{"engine_pool": {}}')
                self.out(200, json.dumps({"models": [{"id": MODEL, "engine_type": "vlm", "loaded": me.loaded, "model_path": me.folder}]}).encode())
            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); me.asked.append(req); me.keys.append(self.headers.get("Authorization"))
                say = me.script.pop(0) if me.script else "Nothing."
                if callable(say): say = say(req)
                if say == "FAIL": return self.out(500, b'{"error": {"message": "out of memory"}}')
                parts = [{"delta": {"content": say}}] if isinstance(say, str) else []
                if not parts:       # tool calls arrive in pieces, as they do from a real server
                    for i, (name, args) in enumerate(say if isinstance(say, list) else [say]):
                        raw = args if isinstance(args, str) else json.dumps(args); mid = len(raw) // 2
                        parts += [{"delta": {"tool_calls": [{"index": i, "id": "c%d" % i, "function": {"name": name, "arguments": ""}}]}}] + [{"delta": {"tool_calls": [{"index": i, "function": {"arguments": x}}]}} for x in (raw[:mid], raw[mid:])]
                parts.append({"delta": {}, "finish_reason": "stop"})
                self.out(200, b": keep-alive\n\n" + b"".join(b"data: " + json.dumps({"choices": [p]}).encode() + b"\n\n" for p in parts) + b"data: [DONE]\n\n", "text/event-stream")
        self.srv = LocalServer(("127.0.0.1", 0), H); self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, args=(0.05,), daemon=True).start()
    def close(self): self.srv.shutdown(); self.srv.server_close()

class Local(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = Path(self.tmp) / "Proj"; self.dir.mkdir(); (self.dir / "notes.md").write_text("one\ntwo\n"); (self.dir / "AGENTS.md").write_text("Always be kind.\n")

    # ---------- files ----------
    def test_rules_come_from_the_project(self):
        me = mock.MagicMock(pid=1, id="local-1"); me.b.name.return_value = "Atlas"; me.b.rules.return_value = ""; f = L.Files(str(self.dir)); rules = lambda: next(c.rules(me, f, None) for c in vars(L).values() if hasattr(c, "rules")); a = self.dir / "AGENTS.md"; a.unlink(missing_ok=True)
        a.write_text("Use tabs\n%s\nboard rules\n%s\nBe kind" % L.MARKS); self.assertIn("Use tabs", rules()); self.assertIn("Be kind", rules()); self.assertNotIn("board rules", rules())
        self.assertNotIn("every project", rules()); me.b.rules.return_value = "Pictures go to 100% Codex"; self.assertIn("in this project comes first:\nPictures go to 100% Codex\n", rules()); me.b.rules.return_value = ""
        out = Path(self.tmp) / "private.md"; out.write_text("private words"); a.unlink(); a.symlink_to(out); self.assertNotIn("private words", rules()); a.unlink(); (self.dir / ".env").write_text("K=1234"); a.symlink_to(self.dir / ".env"); self.assertNotIn("K=1234", rules())

    def test_files_stay_inside(self):
        f, out = L.Files(str(self.dir)), Path(self.tmp) / "outside.txt"; out.write_text("secret"); (Path(self.tmp) / "Proj2").mkdir()
        os.symlink(self.tmp, self.dir / "up"); os.symlink(out, self.dir / "link.txt"); (self.dir / ".git").mkdir(); (self.dir / ".git/config").write_text("x"); (self.dir / ".env").write_text("K=1"); (self.dir / "a.pem").write_text("k")
        for p in ("../outside.txt", str(out), "up/outside.txt", "link.txt", "../Proj2/x", "/etc/passwd", "docs/../../outside.txt", ".git/config", ".GIT/config", ".env", "a.pem", "A.PEM", ".claude/settings.json", "a\0b"):
            for go in (lambda: f.read_file(p), lambda: f.write_file(p, "x"), lambda: f.edit_file(p, "s", "x")): self.assertRaises(L.Refused, go)
        for p in ("AGENTS.md", "Agents.MD", "sub/CLAUDE.md"): self.assertRaises(L.Refused, f.write_file, p, "x")
        self.assertEqual(out.read_text(), "secret"); self.assertIn("kind", f.read_file("AGENTS.md")); self.assertNotIn("secret", f.search("secret")); self.assertEqual(f.search("K=1"), "Nothing found.")
        self.assertEqual(sorted(f.list_files().split("\n")), ["AGENTS.md", "a.pem", "link.txt", "notes.md"])
    def test_file_changes(self):
        f = L.Files(str(self.dir)); self.assertIn("Read it first", self.refused(f.write_file, "notes.md", "x")); self.assertEqual(f.read_file("notes.md"), "1\tone\n2\ttwo"); self.assertIn("2 lines in all", f.read_file("notes.md", 1, 1))
        os.chmod(self.dir / "notes.md", 0o755); f.write_file("notes.md", "one\none\n"); self.assertEqual(os.stat(self.dir / "notes.md").st_mode & 0o777, 0o755)
        self.assertIn("2 times", self.refused(f.edit_file, "notes.md", "one", "x")); self.assertIn("nowhere", self.refused(f.edit_file, "notes.md", "zzz", "x")); f.edit_file("notes.md", "one\none", "é"); self.assertEqual((self.dir / "notes.md").read_text(), "é\n")
        self.assertIn("Saved a/b/c.txt", f.write_file("a/b/c.txt", "x" * 3000)); self.assertIn("more than half", self.refused(f.write_file, "a/b/c.txt", "x")); self.assertIn("a/b/c.txt:1", f.search("XXXX"))
        (self.dir / "bin").write_bytes(b"\xff\xfe\0"); self.assertIn("not a text file", self.refused(f.read_file, "bin")); self.assertFalse([p for p in self.dir.rglob(".board-*")])
    def test_the_rules_under_another_name(self):
        """AGENTS.md may lead to another file in the project. A local agent reads that one, and changes it under no name."""
        for how in ("link", "hard link", "nothing there yet"):
            d = Path(tempfile.mkdtemp(dir=self.tmp)); f = L.Files(str(d)); (d / "notes.md").write_text("mine")
            if how != "nothing there yet": (d / "RULES.md").write_text("Be kind")
            os.link(d / "RULES.md", d / "AGENTS.md") if how == "hard link" else (d / "AGENTS.md").symlink_to("RULES.md")
            for name in ("RULES.md", "rules.md", "./RULES.md", "AGENTS.md"): self.assertIn("holds the rules", self.refused(f.find, name, True), (how, name))
            self.assertTrue(f.find("RULES.md")); self.assertTrue(f.find("notes.md", True)); self.assertTrue(f.find("new.md", True))

    def test_a_folder_that_moved_mid_way(self):
        c = self.team(); real = os.path.realpath(self.dir); other = Path(self.tmp) / "Other"; other.mkdir(); os.rename(real, real + " moved"); os.symlink(other, real); self.m.script = [("write_file", {"path": "x.txt", "content": "x"}), ("done", {"message": "ok"})]
        self.assertIn("no longer where it was", c.text(c.start("done", message="go", to="local-1"), 20)); self.assertEqual(list(other.iterdir()), []); self.assertEqual(self.m.asked, [])

    def refused(self, go, *a):
        with self.assertRaises(L.Refused) as e: go(*a)
        return str(e.exception)

    # ---------- whole turns ----------
    def begin(self, *kinds, director=None):
        self.m = Model(); self.addCleanup(self.m.close); home = Path(B.home(self.tmp)); (home / ".omlx").mkdir(); (home / ".omlx/api.key").write_text("k3y")
        self.env = dict(os.environ, BOARD_PORT=str(B.PORT), BOARD_DATA=self.tmp + "/data", BOARD_NO_TERMINAL="1", BOARD_RETURN_AFTER="1", BOARD_DOWN_AFTER="1", BOARD_CHECK_EVERY="0.3",
                        BOARD_HOME=str(home), HOME=str(home), BOARD_FIND=json.dumps({"omlx": "http://127.0.0.1:%d" % self.m.port}))
        B.Flow.boot(self); self.assertTrue(post("/api/connections/save", id="omlx", use_app_key=True)["ok"]); self.addCleanup(lambda: (self.srv.kill(), self.srv.wait())); self.kinds, self.director = kinds, director
    def go(self):
        r = post("/api/projects", path=str(self.dir), goal="Tidy up", director=self.director, agents=[{"kind": k, "model": MODEL} if k == "omlx" else {"kind": k} for k in self.kinds]); self.assertIn("id", r, r); self.pid = r["id"]
        self.agents = {i: Agent(self.pid, i) for i in state()["roster"] if not i.startswith("local")}
        self.addCleanup(lambda: [(a.p.kill(), a.p.wait()) for a in self.agents.values()])
    def until(self, what, seconds=12):
        end = time.time() + seconds
        while time.time() < end:
            s = state()
            if what(s): return s
            time.sleep(0.05)
        self.fail("never happened; last state: %s" % json.dumps({k: s[k] for k in ("turn", "phase", "agents", "todos")})[:1500] + str([m["body"] for m in s["messages"][-4:]]))
    def act(self, name, **a): return post("/api/act/" + name, project=self.pid, **a)
    def team(self):
        """Claude directs Codex and a local model; planning is over and Claude has control."""
        self.begin("claude", "codex", "omlx", director=0); self.go(); c, a = self.agents["claude"], self.agents["codex"]; aw = a.start("wait"); c.do("wait")
        for n in range(3):
            cw = c.start("done", message="c%d" % n); a.text(aw); aw = a.start("done", message="a%d" % n); c.text(cw)
        self.until(lambda s: s["agents"]["local-1"]["state"] == "listening"); return c

    def test_solo_local_failure_with_open_work_rests(self):
        self.begin("omlx")
        self.m.script = [("add_todos", {"items": [{"title": "Map"}]})] + [("done", {"message": "No partner"})] * 12
        self.go()
        s = self.until(lambda s: s["turn"] == "open" and len(s["errands"]) == 1)
        self.assertEqual(s["todos"][0]["status"], "open")
        count = len(self.m.asked)
        self.assertGreater(count, 1)
        time.sleep(1.2)
        self.assertEqual(len(self.m.asked), count)

    def test_solo_local_repeated_failure(self):
        self.begin("omlx")
        self.m.script = [("done", {"message": "No partner"})] * 12
        self.go()
        self.until(lambda s: s["turn"] == "open" and len(s["errands"]) == 1)
        self.act("note", to="local-1", body="Try again")
        s = self.until(lambda s: len(self.m.asked) >= 12 and s["turn"] == "open")
        self.assertEqual(len(s["errands"]), 1)
        self.assertEqual(len(self.m.asked), 12)

    def test_solo_local_finishes_without_handoff(self):
        self.begin("omlx")
        self.m.script = [("add_todos", {"items": [{"title": "Review"}]}), ("start_todo", {"number": 1}),
                         ("finish_todo", {"number": 1}), ("done", {"message": "No partner"}),
                         ("open_board", {})]
        self.go()
        s = self.until(lambda s: s["turn"] == "open")
        self.assertEqual(s["todos"][0]["status"], "done")
        self.assertIn("work alone", self.m.asked[-1]["messages"][-1]["content"])
        self.assertNotIn("done", [t["function"]["name"] for t in self.m.asked[0]["tools"]])
        self.assertEqual(len(self.m.asked), 5)

    def test_the_owner_gets_an_answer_in_the_middle_of_a_turn(self):
        c = self.team(); note = lambda req: (self.act("note", to="local-1", body="Which file?"), ("read_file", {"path": "notes.md"}))[1]; last = lambda i: self.m.asked[i]["messages"][-1]
        self.m.script = [note, ("done", {"message": "Too early"}), ("tell_owner", {"message": "It is notes.md."}), ("done", {"message": "Ready"})]; self.assertIn("Ready", c.text(c.start("done", message="go", to="local-1"), 20))
        self.assertEqual(last(1)["role"], "user"); self.assertIn("Owner: Which file?", last(1)["content"]); self.assertIn("ANSWER THE OWNER FIRST", last(1)["content"]); self.assertIn("Nothing was sent yet", last(2)["content"]); self.assertIn("counts as your answer", last(3)["content"]); self.assertNotIn("Too early", str(state()["messages"]))
        m = next(m for m in state()["messages"] if m["body"] == "Which file?"); self.assertEqual((m["reply"]["by"], m["reply"]["state"]), ("local-1", "answered")); self.assertEqual(next(x["body"] for x in state()["messages"] if x["id"] == m["reply"]["message"]), "It is notes.md.")

    def test_the_owner_gets_an_answer_without_control(self):
        """It may read for that, but changes nothing. If its model finds no words for the tool, what it wrote is the answer."""
        c = self.team(); n = len(self.m.asked); self.m.script = [("write_file", {"path": "x.txt", "content": "x"}), ("read_file", {"path": "notes.md"}), ("tell_owner", {"message": "Two lines."})]; self.act("note", to="local-1", body="How long is it?")
        reply = lambda s, body: next(m["reply"] for m in s["messages"] if m["body"] == body); s = self.until(lambda s: reply(s, "How long is it?")["state"] == "answered" and s["agents"]["local-1"]["state"] == "listening"); self.assertEqual(s["turn"], "claude"); self.assertFalse((self.dir / "x.txt").exists())
        asked = self.m.asked[n:]; self.assertEqual({t["function"]["name"] for t in asked[0]["tools"]}, {"list_files", "read_file", "search", "search_memory", "tell_owner"}); self.assertIn("The owner wrote to you while you do not have control", asked[0]["messages"][0]["content"]); self.assertIn("no tool called write_file", asked[1]["messages"][-1]["content"]); self.assertEqual(len(asked), 3)
        self.m.script = [lambda req: (self.act("note", to="local-1", body="Found it?"), ("read_file", {"path": "notes.md"}))[1], ("tell_owner", {"message": "Not yet."}), ("report", {"report": "Two lines, no mistake."})]; c.do("ask_members", tasks=[{"member": "local-1", "task": "Check notes.md"}]); self.assertIn("Two lines, no mistake.", c.do("get_reports")); self.assertEqual(reply(state(), "Found it?")["state"], "answered")      # while it looks into something for another agent
        self.m.script = ["Only words."] * 3; self.act("note", to="local-1", body="Say something"); self.until(lambda s: reply(s, "Say something")["state"] == "answered"); self.assertEqual(state()["messages"][-1]["body"], "Only words."); self.act("stop", on=True); self.m.script = [("tell_owner", {"message": "I wait."})]
        self.act("note", to="local-1", body="Still there?"); self.until(lambda s: reply(s, "Still there?")["state"] == "answered"); self.act("stop", on=False); self.assertIn("YOU HAVE CONTROL", c.do("status"))

    def test_waits_after_quitting(self):
        """After a proper quit a local agent waits to be reconnected, like the others. After a crash it comes back by itself."""
        self.begin("claude", "omlx"); self.go(); up = lambda s: s["agents"]["local-1"]["state"] == "listening"; self.until(up); self.srv.kill(); self.srv.wait(); B.Flow.boot(self); self.until(up)
        self.agents["claude"].p.kill(); self.agents["claude"].p.wait(); self.until(lambda s: s["agents"]["claude"]["state"] == "offline"); p = post("/api/quit-plan"); self.assertEqual(p["count"], 1); self.assertIn("It ends: Example 35B in Proj.", p["text"]); self.assertEqual(post("/api/end-all"), {"stuck": []})
        time.sleep(2.5); self.assertEqual(state()["agents"]["local-1"]["state"], "offline"); self.srv.kill(); self.srv.wait(); B.Flow.boot(self); time.sleep(2.5); s = state(); self.assertEqual({a["state"] for a in s["agents"].values()}, {"offline"}); self.assertTrue(s["can"]["restore"])
        self.assertEqual(self.act("reopen", agent="local-1"), {"ok": True}); self.until(up)

    def test_chosen_effort(self):
        c = self.team(); (Path(self.tmp) / "chat_template.jinja").write_text("{% if reasoning_effort in ('low', 'xhigh') %}"); self.m.folder = self.tmp; time.sleep(0.8)
        self.assertIn("does not offer Medium", self.act("add-agent", kind="omlx", model=MODEL, effort="medium")["error"]); self.assertEqual(self.act("add-agent", kind="omlx", model=MODEL, effort="xhigh"), {"id": "local-2"})
        self.until(lambda s: s["agents"]["local-2"]["state"] == "listening"); self.assertEqual([(a["effort"], a["effort_label"]) for a in state()["agents"].values()][-2:], [(None, ""), ("xhigh", "Extra high")])
        for who, sent in (("local-2", ("xhigh", 32768)), ("local-1", (None, 16384))):
            self.m.script = [("done", {"message": "ok"})]; c.text(c.start("done", message="Your turn", to=who), 20); q = self.m.asked[-1]; self.assertEqual((q.get("reasoning_effort"), q["max_tokens"]), sent)

    def test_member_does_a_todo(self):
        c = self.team(); c.do("add_todos", items=[{"title": "Add three", "owner": "local-1"}]); seen = {}
        self.m.script = [("start_todo", {"number": 1}), [("read_file", {"path": "notes.md"}), ("search", {"text": "two"})], lambda r: (seen.update(state()["agents"]["local-1"]), ("edit_file", {"path": "notes.md", "old": "two", "new": "two\nthree"}))[1],
                         ("read_file", "{bad json"), ("write_file", {"path": "../x", "content": "x"}), ("fly", {}), ("read_file", {"wrong": 1}), "I am finished!", ("done", {"message": "early"}), ("finish_todo", {"number": 1, "result": "Read it back"}), ("done", {"message": "Added three."})]
        t = c.text(c.start("done", message="Please add three to notes.md", to="local-1"), 20); self.assertIn("Example 35B: Added three.", t); self.assertEqual((self.dir / "notes.md").read_text(), "one\ntwo\nthree\n")
        s = state(); self.assertEqual((s["todos"][0]["status"], s["turn"]), ("done", "claude")); self.assertEqual((seen["state"], seen["doing"]), ("working", 1)); self.assertTrue(seen["activity"])
        first, end = self.m.asked[0]["messages"], json.dumps(self.m.asked[-1]["messages"]); self.assertEqual(set(self.m.keys), {"Bearer k3y"})
        self.assertIn("Always be kind", first[0]["content"]); self.assertNotIn("chess clock", first[0]["content"]); self.assertIn("Please add three", first[1]["content"]); self.assertIn("Goal from the owner: Tidy up", first[1]["content"])
        for x in ("not valid JSON", "outside the project folder", "no tool called fly", "do not fit read_file", "Only tool calls reach the board", "still in progress"): self.assertIn(x, end)
        self.assertFalse((Path(self.tmp) / "x").exists())
        self.m.script = [("done", {"message": "Again."})]; self.assertIn("Again.", c.text(c.start("done", message="Once more", to="local-1"), 20)); self.assertEqual(len(self.m.asked[-1]["messages"]), 2)      # each turn starts fresh

    def test_two_look_at_once(self):
        c = self.team(); self.act("add-agent", kind="omlx", model=MODEL); self.until(lambda s: s["agents"]["local-2"]["state"] == "listening"); both, names = threading.Barrier(2, timeout=8), []
        def look(r):
            if len(r["messages"]) == 2: both.wait(); names.append(sorted(t["function"]["name"] for t in r["tools"])); return [("read_file", {"path": "notes.md"}), ("write_file", {"path": "bad.txt", "content": "x"}), ("done", {"message": "x"})]
            self.said = json.dumps(r["messages"]); return ("report", {"report": "notes.md has 2 lines"})
        self.m.script = [look] * 8; c.do("ask_members", tasks=[{"member": i, "task": "Count the lines"} for i in ("local-1", "local-2")]); t = c.text(c.start("get_reports"), 20)      # the barrier proves they ran together
        self.assertEqual(t.count("notes.md has 2 lines"), 2); self.assertEqual(names, [["list_files", "read_file", "report", "search", "search_memory"]] * 2); self.assertIn("no tool called write_file", self.said); self.assertIn("no tool called done", self.said)
        self.assertFalse((self.dir / "bad.txt").exists()); self.assertEqual(state()["turn"], "claude"); self.m.script = ["Just text."] * 3; c.do("ask_members", tasks=[{"member": "local-1", "task": "Again"}]); self.assertIn("Just text.", c.text(c.start("get_reports"), 20))

    def test_local_director_asks_and_waits(self):
        self.begin("omlx", "claude", "omlx", director=0); step = []
        def turn(r):
            me, text = r["messages"][0]["content"], r["messages"][1]["content"]
            if "You can only read" in me: return ("report", {"report": "Looks fine"})
            if "planning message" in text: return ("done", {"message": "ok"})
            step.append(1); return [("ask_members", {"tasks": [{"member": "local-2", "task": "Review notes.md"}]}), ("get_reports", {}), ("done", {"message": "Reviewed", "to": "claude"})][len(step) - 1]
        self.m.script = [turn] * 20; self.go(); c = self.agents["claude"]; t = c.do("wait")
        for _ in range(3): t = c.text(c.start("done", message="fine"), 20)
        self.assertIn("Reviewed", t); self.assertIn("Looks fine", json.dumps(self.m.asked[-1]["messages"])); self.assertEqual(state()["turn"], "claude")

    def test_two_local_models_plan_and_work(self):
        self.begin("omlx", "omlx")
        def turn(r):
            text, me = r["messages"][1]["content"], "local-1" if "Your id is local-1." in r["messages"][0]["content"] else "local-2"
            if "planning message" in text:
                if len(r["messages"]) == 2: return ("add_todos", {"items": [{"title": me + " file"}]}) if "message 1 of 3" in text else ("write_file", {"path": "early.txt", "content": "x"})
                return ("done", {"message": "plan from " + me, "first_control": "local-2"})
            mine = [t for t in state()["todos"] if t["owner"] == me and t["status"] != "done"]
            if not mine: return ("open_board", {})
            n = mine[0]["num"]
            if mine[0]["status"] == "open": return ("start_todo", {"number": n})
            return ("finish_todo", {"number": n, "result": "made"}) if (self.dir / (me + ".txt")).exists() else ("write_file", {"path": me + ".txt", "content": me})
        self.m.script = [turn] * 60; self.go(); s = self.until(lambda s: s["turn"] == "open" and all(t["status"] == "done" for t in s["todos"]), 25)
        self.assertEqual(sorted(p.name for p in self.dir.glob("*.txt")), ["local-1.txt", "local-2.txt"]); self.assertEqual(len(s["todos"]), 2); self.assertIn("Example 35B 2 takes control first, as both agreed", " ".join(m["body"] for m in s["messages"]))
        n = len(self.m.asked); time.sleep(1); self.assertEqual(len(self.m.asked), n)       # and then they rest

    def test_stuck_or_failing_model_hands_back(self):
        c = self.team(); c.do("add_todos", items=[{"title": "T", "owner": "local-1"}])
        self.m.script = [("start_todo", {"number": 1})] + ["Hmm."] * 3; t = c.text(c.start("done", message="go", to="local-1"), 20); self.assertIn("Example 35B: Hmm. #1 is open again", t)
        self.m.script = [("list_files", {})] * 8; self.assertIn("stuck repeating", c.text(c.start("done", message="go", to="local-1"), 20))
        self.m.script = ["Hmm."] * 2 + ["w" * 9000]; t = c.text(c.start("done", message="go", to="local-1"), 20); self.assertIn("w" * 2800 + " ... (the rest", t); self.assertNotIn("w" * 2801, t)
        self.m.script = ["FAIL"] * 3; self.assertIn("out of memory", c.text(c.start("done", message="go", to="local-1"), 25))

    def test_model_unloaded_and_back(self):
        c = self.team(); c.do("add_todos", items=[{"title": "T", "owner": "local-1"}])
        def gone(r): self.m.loaded = False; time.sleep(0.5); return ("start_todo", {"number": 1})
        self.m.script = [gone]; t = c.text(c.start("done", message="go", to="local-1"), 20); self.assertIn("Example 35B is not loaded in oMLX", t); self.assertIn("control went to Claude", t)
        a = state()["agents"]["local-1"]; self.assertEqual((a["state"], a["attention"], a["can"]["give_control"]), ("unavailable", False, False)); self.assertIn("not available", c.do("done", message="go", to="local-1"))
        self.m.loaded = True; self.until(lambda s: s["agents"]["local-1"]["state"] == "listening"); self.m.script = [("done", {"message": "Back."})]; self.assertIn("Back.", c.text(c.start("done", message="go", to="local-1"), 20))

    def test_stop_and_remove_mid_turn(self):
        c = self.team(); c.do("add_todos", items=[{"title": "T", "owner": "local-1"}]); hold = threading.Event()
        self.m.script = [("start_todo", {"number": 1}), lambda r: (hold.wait(10), ("finish_todo", {"number": 1, "result": "ok"}))[1]] + [("write_file", {"path": "late.txt", "content": "x"})] * 9
        cw = c.start("done", message="go", to="local-1"); self.until(lambda s: s["todos"][0]["status"] == "doing"); self.act("stop", on=True); self.agents["codex"].start("wait"); hold.set()
        self.until(lambda s: s["stopped"], 60); self.assertEqual(state()["todos"][0]["status"], "done"); time.sleep(0.5); self.assertFalse((self.dir / "late.txt").exists())      # finished its To Do, began nothing new
        hold.clear(); self.m.script = [lambda r: (hold.wait(10), ("write_file", {"path": "late.txt", "content": "x"}))[1]] * 3; self.act("stop", on=False); self.until(lambda s: s["agents"]["local-1"]["activity"] == "Thinking")
        self.assertEqual(self.act("remove-agent", agent="local-1"), {"ok": True}); self.assertIn("The owner removed Example 35B", c.text(cw)); hold.set(); time.sleep(0.7); self.assertFalse((self.dir / "late.txt").exists()); self.assertEqual(state()["turn"], "claude")

    def test_a_pause_reaches_it_between_two_steps(self):
        c = self.team(); c.do("add_todos", items=[{"title": "T", "owner": "local-1"}]); n = len(self.m.asked); look = ("read_file", {"path": "notes.md"}); words = lambda: state()["agents"]["local-1"]["pause"]["text"]; seen = []
        def pause(r): self.act("stop", on=True); seen.append(words()); time.sleep(1.2); return look
        def after(r): seen.append(words()); return ("finish_todo", {"number": 1, "result": "ok"})
        self.m.script = [("start_todo", {"number": 1}), pause, after] + [look] * 3; c.start("done", message="go", to="local-1"); self.agents["codex"].start("wait"); self.until(lambda s: s["stopped"], 60); time.sleep(0.5); asked = self.m.asked[n:]; self.assertEqual(len(asked), 3)      # closing the stand-ins alone takes 12 seconds, and longer on a slow Mac
        self.assertEqual(asked[2]["messages"][-1]["role"], "user"); self.assertIn("Finish #1 and nothing else", asked[2]["messages"][-1]["content"]); self.assertEqual(seen, ["Has not heard of the pause yet", "Finishing #1, T"])

    def test_restart_brings_local_agents_back(self):
        c = self.team(); self.srv.kill(); self.srv.wait(); B.Flow.boot(self); self.until(lambda s: s["agents"]["local-1"]["state"] == "listening")
        self.m.script = [("done", {"message": "Still here."})]; self.assertIn("Still here.", c.text(c.start("done", message="go", to="local-1"), 20))

    def test_owner_cannot_drop_started_work(self):
        c = self.team(); c.do("add_todos", items=[{"title": "T"}]); c.do("start_todo", number=1); self.assertIn("in progress", self.act("edit-todo", num=1, status="dropped")["error"]); self.assertEqual(state()["todos"][0]["status"], "doing")

    def test_local_agent_reads_memory_without_writes(self):
        c = self.team()
        B.seed_memory(Path(self.tmp) / "data", self.pid, "Local harbor convention: use cobalt ink")
        B.seed_memory(Path(self.tmp) / "data", None, "Keep local explanations brief")
        n = len(self.m.asked)
        self.m.script = [
            ("search_memory", {"query": "cobalt"}),
            ("search_memory", {"query": "cobalt", "project": 999}),
            ("add_memory", {"text": "blocked"}),
            ("done", {"message": "Checked memory."}),
        ]
        t = c.text(c.start("done", message="Check conventions", to="local-1"), 20)
        self.assertIn("Checked memory.", t)
        msgs = json.dumps(self.m.asked[n:])
        self.assertIn("use cobalt ink", msgs)
        self.assertIn("only query", msgs)
        self.assertIn("no tool called add_memory", msgs)
        # Note replies without control can also search memory read-only.
        n2 = len(self.m.asked)
        self.m.script = [("search_memory", {"query": "brief"}), ("tell_owner", {"message": "Found global preference."})]
        self.act("note", to="local-1", body="What is the global preference?")
        reply = lambda s: next(m["reply"] for m in s["messages"] if m["body"] == "What is the global preference?")
        self.until(lambda s: reply(s)["state"] == "answered")
        self.assertIn("Keep local explanations brief", json.dumps(self.m.asked[n2:]))

if __name__ == "__main__":
    unittest.main()
