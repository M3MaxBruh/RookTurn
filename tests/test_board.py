"""Rules test: runs the real server and the real board tools, with scripted agents."""
import http.client, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unittest, unittest.mock as mock, urllib.request, urllib.error
from pathlib import Path
APP = Path(os.environ.get("BOARD_APP") or Path(__file__).resolve().parent.parent / "src")
os.environ.setdefault("BOARD_TOO_SOON", "0"); os.environ.setdefault("BOARD_PAUSE_AFTER", "1")      # stand-ins answer at once, and nobody takes a pause back
PORT = int(os.environ.get("BOARD_TEST_PORT", "47999"))      # give each run its own port to run several at once
BASE = "http://127.0.0.1:%d" % PORT

def post(url, headers=None, **d):
    h = {"Content-Type": "application/json", "X-Board": "1"}; h.update(headers or {})
    r = urllib.request.Request(BASE + url, method="POST", data=json.dumps(d).encode(), headers=h)
    try:
        return json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=60).read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())

def get(url): return json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(BASE + url, timeout=60).read())
def badge(): return get("/api/badge")
def everything(): return get("/api/state")
def state(): return everything()["projects"][0]

def seed_memory(data, project, text):
    """Populate just the temporary database of a subprocess fixture, without an owner API."""
    path = (Path(data) / "board.db").resolve(strict=True)
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
    try:
        now = time.time()
        return db.execute("INSERT INTO memories(project,text,created,updated) VALUES(?,?,?,?)",
                          (project, text, now, now)).lastrowid
    finally:
        db.close()

class Agent:
    """Talks to board_mcp.py the way Claude Code and Codex do."""
    def __init__(self, pid, who):
        self.p = subprocess.Popen([sys.executable, str(APP / "board_mcp.py"), "--url", BASE, "--project", str(pid), "--agent", who],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.n, self.got, self.cv = 0, {}, threading.Condition()
        threading.Thread(target=self.read, daemon=True).start()
        self.ask("initialize", {})
    def read(self):
        for line in self.p.stdout:
            m = json.loads(line)
            if "id" in m:
                with self.cv: self.got[m["id"]] = (time.time(), m); self.cv.notify_all()
    def send(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n"); self.p.stdin.flush()
        return self.n
    def get(self, i, timeout=30):
        with self.cv:
            assert self.cv.wait_for(lambda: i in self.got, timeout), "no answer"
            return self.got[i]
    def ask(self, method, params): return self.get(self.send(method, params))[1]
    def start(self, name, /, **a): return self.send("tools/call", {"name": name, "arguments": a})
    def text(self, i, timeout=30): return self.get(i, timeout)[1]["result"]["content"][0]["text"]
    def do(self, name, /, **a): return self.text(self.start(name, **a))
    def pending(self, i): time.sleep(0.4); return i not in self.got
    def cancel(self, i):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": i}}) + "\n"); self.p.stdin.flush()

def home(tmp, *signed_in):
    """A home folder of its own, with stand-ins for the makers' commands, so no test ever meets the real ones."""
    h = Path(tmp) / "home"; (h / ".local/bin").mkdir(parents=True, exist_ok=True)
    for name in signed_in or ("claude", "codex"): (h / ".local/bin" / name).write_text("#!/bin/sh\nexit 0\n"); (h / ".local/bin" / name).chmod(0o755)
    return str(h)

def server(tmp):
    """The server's code itself, with folders of this test's own."""
    with mock.patch.dict(os.environ, BOARD_DATA=tmp + "/other", BOARD_HOME=home(tmp), HOME=home(tmp)), mock.patch.object(sys, "path", [str(APP)] + sys.path): import server as S
    return S

class Flow(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: self.srv.kill())
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp, True); self.dir = Path(self.tmp) / "My Project"; self.dir.mkdir()
        (self.dir / "AGENTS.md").write_text("# House rules\nKeep me.\n")
        self.env = dict(os.environ, BOARD_PORT=str(PORT), BOARD_DATA=self.tmp + "/data", BOARD_NO_TERMINAL="1", BOARD_HOME=home(self.tmp), HOME=home(self.tmp))
        self.boot(); self.pid = post("/api/projects", path=str(self.dir), goal="Build it", agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]
        self.c, self.a = Agent(self.pid, "claude"), Agent(self.pid, "codex")
    def boot(self):
        self.srv = subprocess.Popen([sys.executable, str(APP / "server.py")], env=self.env, cwd=self.tmp); end = time.time() + 30
        while True:      # the one that answers must be the one just started, never something else on this port
            if self.srv.poll() is not None: raise RuntimeError("The test's server did not start. Is port %d in use?" % PORT)
            try:
                if get("/api/health").get("pid") == self.srv.pid: break
            except (OSError, ValueError, AttributeError, http.client.HTTPException): pass      # also something else that was on this port and says no HTTP
            if time.time() > end: raise RuntimeError("The test's server did not answer.")
            time.sleep(0.05)
        for _ in range(100):
            if not any(a["status"] == "checking" for a in everything()["accounts"]): return
            time.sleep(0.05)
    def tearDown(self):
        for x in (self.c.p, self.a.p, self.srv): x.kill(); x.wait()
        for x in (self.c.p, self.a.p): x.stdout.close()

    def test_the_connector_never_loads_certificates(self):
        """It only talks to this Mac. Python crashed, with a message on the person's screen, when an agent closed while they were being loaded."""
        trap = self.tmp + "/certificates"; os.mkfifo(trap)      # whoever opens it waits for ever
        with mock.patch.dict(os.environ, SSL_CERT_FILE=trap): self.c.p.kill(); self.c = Agent(self.pid, "claude")
        self.assertIn("Project: My Project", self.c.text(self.c.start("status"), 8))

    def plan(self, last="claude"):
        c, a = self.c, self.a
        aw = a.start("wait")
        self.assertIn("message 1 of 3", c.do("wait"))
        self.assertIn("this one is 201", c.do("done", message="x" * 201, first_control="claude"))
        self.assertIn("first_control", c.do("done", message="hi"))
        self.assertIn("Planning is not finished", (c.do("add_todos", items=[{"title": "C one"}, {"title": "C two"}]), c.do("start_todo", number=1))[1])
        cw = c.start("done", message="plan c1", first_control="claude")
        self.assertIn("plan c1", a.text(aw))
        for n in (1, 2):
            aw = a.start("done", message="plan a%d" % n, first_control="codex")
            self.assertIn("plan a%d" % n, c.text(cw))
            cw = c.start("done", message="plan c%d" % (n + 1), first_control="claude")
            a.text(aw)
        self.assertIn("your column is empty", a.do("done", message="plan a3", first_control=last))
        a.do("add_todos", items=[{"title": "A one"}])
        aw = a.start("done", message="plan a3", first_control=last)
        return cw, aw

    def test_full_run(self):
        c, a = self.c, self.a
        cw, aw = self.plan()
        self.assertIn("YOU HAVE CONTROL", c.text(cw)); self.assertTrue(a.pending(aw))
        self.assertEqual(state()["phase"], "working")
        self.assertIn("Claude has control", a.do("start_todo", number=3))
        c.do("start_todo", number=1); self.assertIn("still on #1", c.do("start_todo", number=2))
        self.assertIn("still in progress", c.do("done", message="over"))
        self.assertIn("Next for you: #2", c.do("finish_todo", number=1, result="ok"))
        # handoff speed
        t = time.time(); cw = c.start("done", message="Your go")
        when, m = a.get(aw); self.assertIn("Your go", m["result"]["content"][0]["text"])
        print("handoff %.0f ms" % ((when - t) * 1000)); self.assertLess(when - t, 0.3)
        # decision blocks a to do, answer comes back
        a.do("start_todo", number=3); self.assertIn("D1", a.do("ask_owner", question="Red or blue?", options=["Red", "Blue"], todo_number=3))
        self.assertEqual(state()["todos"][2]["status"], "blocked")
        aw = a.start("open_board")
        self.assertIn("BOARD IS OPEN", c.text(cw)); self.assertTrue(a.pending(aw))   # Claude has work, Codex is blocked
        c.do("take_control"); c.do("start_todo", number=2)
        post("/api/act/decide", project=self.pid, num=1, answer="Blue"); self.assertTrue(a.pending(aw))
        self.assertIn("Blue", c.do("finish_todo", number=2))
        cw = c.start("open_board"); self.assertIn("Blue", a.text(aw)); self.assertTrue(c.pending(cw))
        a.do("take_control"); a.do("start_todo", number=3); a.do("acknowledge", items=["D1"]); a.do("finish_todo", number=3)
        aw = a.start("open_board"); self.assertTrue(a.pending(aw)); self.assertTrue(c.pending(cw))   # nothing left: both rest
        post("/api/act/todo", project=self.pid, title="Extra", owner="claude")
        self.assertIn("Extra", c.text(cw)); self.assertTrue(a.pending(aw))

    def test_owner_todos_and_acknowledge(self):
        c, a = self.c, self.a
        cw, aw = self.plan(); c.text(cw)
        c.do("start_todo", number=1)
        self.assertIn("Y1", c.do("give_owner_todo", title="Test on your phone", details="Open it", todo_number=1))
        c.do("ask_owner", question="Red or blue?")
        c.do("give_owner_todo", title="Buy the domain")
        s = state(); self.assertEqual([e["title"] for e in s["errands"]], ["Test on your phone", "Buy the domain"]); self.assertEqual(s["todos"][0]["status"], "blocked")
        self.assertIn("not finished Y1", c.do("acknowledge", items=["Y1"]))
        b = badge(); self.assertEqual((b["waiting"], b["connected"]), (3, ["Claude", "Codex"])); n = b["notices"]; name = state()["name"]
        self.assertEqual([(x["title"], x["body"], x["project"]) for x in n], [("Claude has a To Do for you", name + ": Test on your phone", self.pid), ("Claude needs a decision", name + ": Red or blue?", self.pid), ("Claude has a To Do for you", name + ": Buy the domain", self.pid)])
        self.assertEqual(sorted({x["id"] for x in n}), [x["id"] for x in n]); self.assertEqual(badge()["notices"], n)      # each has its own rising id, and reading does not use them up
        cw = c.start("done", message="over")
        t = a.text(aw); self.assertIn("Y1 Test on your phone (from Claude, not done yet)", t); self.assertNotIn("ACKNOWLEDGE", t)   # the other agent sees them too
        post("/api/act/complete", project=self.pid, num=1, result="Crashed on launch"); post("/api/act/decide", project=self.pid, num=1, answer="Blue")
        self.assertTrue(c.pending(cw)); self.assertEqual(state()["todos"][0]["status"], "open")
        t = a.do("status"); self.assertEqual((t.count("Crashed on launch"), t.count("Blue")), (1, 1), t)      # both answers, and each only once
        self.assertIn("from Claude", a.do("acknowledge", items=["Y1"]))
        self.assertEqual((len(state()["errands"]), len(state()["decisions"])), (2, 1))                 # stays until Claude acknowledges
        aw = a.start("done", message="back"); t = c.text(cw); self.assertIn("Crashed on launch", t); self.assertIn('acknowledge with ["D1", "Y1"]', t)
        self.assertIn("ACKNOWLEDGE", c.do("done", message="skip it")); self.assertIn("ACKNOWLEDGE", c.do("open_board"))
        self.assertIn("Off the owner's board", c.do("acknowledge", items=["D1", "y1"]))
        s = state(); self.assertEqual([e["num"] for e in s["errands"]], [2]); self.assertEqual(s["decisions"], [])
        self.assertIn("off the board", post("/api/act/complete", project=self.pid, num=1, done=False)["error"])
        self.assertIn("off the owner's board", c.do("withdraw", item="Y2", reason="Free subdomain works")); self.assertEqual(state()["errands"], [])
        # an open board: completing wakes only the agent that asked, and wait reminds it once
        for n in (3,): c.do("edit_todo", number=n, status="dropped")
        c.do("give_owner_todo", title="Sign in"); c.do("edit_todo", number=1, status="dropped"); c.do("edit_todo", number=2, status="dropped"); a_only = c.start("open_board"); self.assertTrue(a.pending(aw))
        post("/api/act/complete", project=self.pid, num=3); self.assertIn("Y3", c.text(a_only)); self.assertTrue(a.pending(aw))
        self.assertIn("ACKNOWLEDGE", c.do("wait")); cw = c.start("wait"); self.assertTrue(c.pending(cw)); c.cancel(cw)
        post("/api/act/complete", project=self.pid, num=3, done=False); self.assertIn("not done yet", c.do("status")); self.assertIsNone(state()["errands"][0]["finished"])

    def test_news_answers_and_a_lost_conversation(self):
        """Through the real tools: news wakes nobody, an answer comes once, and an agent that comes back is told everything again."""
        cw, aw = self.plan(); c, a = self.c, self.a; self.assertIn("YOU HAVE CONTROL", c.text(cw)); self.assertTrue(a.pending(aw)); long = "Red rope. " * 90 + "Then blue."
        tools = {t["name"]: t for t in c.ask("tools/list", {})["result"]["tools"]}; self.assertEqual(set(tools["status"]["inputSchema"]["properties"]), {"full", "show"}); self.assertEqual(tools["status"]["inputSchema"]["required"], [])
        self.assertIn("no agent was woken", c.do("tell_owner", message=long)); self.assertTrue(a.pending(aw)); m = state()["messages"][-1]; self.assertEqual((m["sender"], m["recipient"], m["kind"], m["body"]), ("claude", "owner", "tell", long)); self.assertEqual((state()["turn"], state()["decisions"], state()["errands"]), ("claude", [], []))
        self.assertIn("Write what the owner should know", c.do("tell_owner", message=" ")); c.do("status"); c.do("ask_owner", question="Which rope?"); post("/api/act/decide", project=self.pid, num=1, answer=long); t = c.do("add_todos", items=[{"title": "Tie it"}]); self.assertEqual(t.count(long), 1); self.assertIn('acknowledge with ["D1"]', t)
        t = c.do("edit_todo", number=1, title="C first"); self.assertNotIn("Red rope", t); self.assertIn("D1 (Which rope?), which you were told", t); self.assertIn(long, c.do("status")); self.assertIn(long, c.do("status", show=["D1"]))
        c.p.kill(); c.p.wait(); self.srv.kill(); self.srv.wait(); self.boot(); self.c = c = Agent(self.pid, "claude"); t = c.do("take_control"); self.assertEqual(t.count(long), 1); self.assertNotIn("shortened", c.do("status")); c.do("acknowledge", items=["D1"]); self.assertIn(long, c.do("status"))      # it no longer remembers, and neither does the board
        post("/api/hook/start?project=%d&agent=claude" % self.pid, source="compact"); self.assertNotIn("shortened here", c.do("status"))

    def test_long_text_is_refused_not_cut(self):
        c, a = self.c, self.a; cw, aw = self.plan("claude"); c.text(cw); before = len(state()["messages"]); todos = [t["title"] for t in state()["todos"]]
        t = c.do("done", message="x" * 4001); self.assertIn("4,001 characters, and the limit is 4,000", t); self.assertEqual((len(state()["messages"]), state()["turn"]), (before, "claude")); self.assertTrue(a.pending(aw))
        self.assertIn("limit is 300", c.do("add_todos", items=[{"title": "fine"}, {"title": "y" * 301}])); self.assertEqual([t["title"] for t in state()["todos"]], todos)      # not even the first of them
        for tool, args, n in (("ask_owner", {"question": "q" * 601}, "600"), ("ask_owner", {"question": "q", "context": "c" * 2001}, "2,000"), ("give_owner_todo", {"title": "t", "details": "d" * 3001}, "3,000"),
                              ("ask_members", {"tasks": [{"member": "codex", "task": "t" * 4001}]}, "4,000"), ("edit_todo", {"number": 1, "title": "t" * 301}, "300")): self.assertIn("limit is " + n, c.do(tool, **args))
        s = state(); self.assertEqual((s["decisions"], s["errands"], s["looks"]), ([], [], []))
        c.start("done", message="z" * 4000); self.assertIn("z" * 4000, a.text(aw)); self.assertEqual(len(state()["messages"][-1]["body"]), 4000)

    def test_stop_and_resume(self):
        c, a = self.c, self.a
        cw, aw = self.plan("codex"); a.text(aw)
        a.do("start_todo", number=3)
        post("/api/act/stop", project=self.pid, on=True)
        self.assertTrue(c.pending(cw)); self.assertFalse(state()["stopped"])      # it has nothing in progress, so it is not woken
        self.assertIn("STOP WORK", a.do("finish_todo", number=3)); self.assertIn("STOP WORK", a.do("start_todo", number=3))
        aw = a.start("wait"); self.assertTrue(a.pending(aw)); end = time.time() + 40
        while not state()["stopped"] and time.time() < end: time.sleep(0.2)
        s = state(); self.assertTrue(s["stopped"]); self.assertFalse(s["agents"]["codex"]["running"]); self.assertEqual({x["pause"]["state"] for x in s["agents"].values()}, {"here"}); self.assertIn("not from a terminal", s["agents"]["claude"]["pause"]["text"])      # these run nowhere the app could close them
        post("/api/act/stop", project=self.pid, on=False)
        self.assertIn("YOU HAVE CONTROL", a.text(aw)); self.assertTrue(c.pending(cw))

    def test_restart_interrupt_and_exit(self):
        c, a = self.c, self.a
        cw, aw = self.plan(); c.text(cw)
        for _ in range(40):
            if state()["agents"]["codex"]["state"] == "listening": break       # interrupt it once it is really listening
            time.sleep(0.05)
        a.cancel(aw); time.sleep(0.3); self.assertEqual(state()["agents"]["codex"]["state"], "working")
        r = post("/api/hook/stop?project=%d&agent=codex" % self.pid); self.assertEqual(r["decision"], "block")
        aw = a.start("wait"); time.sleep(0.2); self.assertEqual(post("/api/hook/stop?project=%d&agent=codex" % self.pid), {})
        self.srv.kill(); self.srv.wait(); time.sleep(1); self.boot()          # dashboard quits and comes back
        c.start("done", message="after restart"); self.assertIn("after restart", a.text(aw))
        a.p.stdin.close(); a.p.wait(5); time.sleep(0.2); self.assertEqual(state()["agents"]["codex"]["state"], "offline")

    def test_agents_md_and_safety(self):
        t = (self.dir / "AGENTS.md").read_text()
        self.assertTrue(t.startswith("# House rules\nKeep me.\n")); self.assertIn("Build it", t); self.assertEqual(t.count("rookturn:start"), 1)
        self.assertIn("already on the board", post("/api/projects", path=str(self.dir))["error"])
        self.assertIn("home folder", post("/api/projects", path="~")["error"])
        for h in ({"Origin": "http://evil.example"}, {"Host": "evil.example"}, {"X-Board": ""}):
            self.assertEqual(post("/api/act/stop", h, project=self.pid, on=True)["error"], "Not allowed.")

    def test_agents_md_stays_the_owners(self):
        def new(name, before=None):
            d = Path(self.tmp) / name; d.mkdir(exist_ok=True); f = d / "AGENTS.md"
            if before is not None: f.write_bytes(before)
            return f, post("/api/projects", path=str(d), goal="Go <!-- rookturn:end --> on", agents=[{"kind": "claude"}, {"kind": "codex"}])
        start, end = b"<!-- rookturn:start -->", b"<!-- rookturn:end -->"; count = lambda: len(everything()["projects"])
        # every byte outside the marked part stays: Windows line ends, other encodings, blank lines
        around = (b"\xff\xfe caf\xe9\r\n\n", b"\n\n\r\nEnd, without a line end"); f, r = new("Bytes", around[0] + start + b"old" + end + around[1]); self.assertIn("id", r); t = f.read_bytes()
        self.assertTrue(t.startswith(around[0] + start) and t.endswith(end + around[1])); self.assertNotIn(b"old", t.split(start)[1].split(b"\n")[0]); self.assertEqual((t.count(start), t.count(end)), (1, 1)); self.assertIn(b"Go  on", t); n = count()
        for i, bad in enumerate((start + b"x", b"x" + end, end + start, (start + end) * 2, start + start + end)): f, r = new("Bad %d" % i, bad); self.assertIn("damaged", r["error"]); self.assertEqual(f.read_bytes(), bad)
        # a link inside the project is followed, one that leads outside is not even read
        d = Path(self.tmp) / "In"; d.mkdir(); (d / "RULES.md").write_text("Mine\n"); (d / "AGENTS.md").symlink_to("RULES.md"); self.assertIn("id", new("In")[1]); self.assertTrue((d / "AGENTS.md").is_symlink()); self.assertTrue((d / "RULES.md").read_text().startswith("Mine\n")); n += 1
        out = Path(self.tmp) / "outside.md"; out.write_text("Not yours"); d = Path(self.tmp) / "Out"; d.mkdir(); (d / "AGENTS.md").symlink_to(out); self.assertIn("link to a file outside", new("Out")[1]["error"]); self.assertEqual(out.read_text(), "Not yours")
        (d / "AGENTS.md").unlink(); (d / "AGENTS.md").symlink_to(Path(self.tmp) / "not there"); self.assertIn("link to a file outside", new("Out")[1]["error"]); self.assertFalse((Path(self.tmp) / "not there").exists())
        # nor is one that has another name elsewhere, or that is no ordinary file
        d = Path(self.tmp) / "Twice"; d.mkdir(); os.link(out, d / "AGENTS.md"); self.assertIn("hard link", new("Twice")[1]["error"]); self.assertEqual(out.read_text(), "Not yours")
        d = Path(self.tmp) / "Pipe"; d.mkdir(); os.mkfifo(d / "AGENTS.md"); self.assertIn("not an ordinary file", new("Pipe")[1]["error"]); d = Path(self.tmp) / "Nested"; (d / "AGENTS.md").mkdir(parents=True); self.assertIn("not an ordinary file", new("Nested")[1]["error"]); self.assertEqual(count(), n)
        # a folder that cannot be written leaves no project behind
        d = Path(self.tmp) / "Locked"; d.mkdir(); d.chmod(0o500); self.addCleanup(d.chmod, 0o700); self.assertIn("Could not write AGENTS.md", new("Locked")[1]["error"]); self.assertEqual(count(), n)

    def test_which_folders(self):
        go = lambda path: post("/api/projects", path=path, agents=[{"kind": "claude"}, {"kind": "codex"}]).get("error", "")
        for path in ("", "  ", None, ".", "src", "a\0b", self.tmp + "/none"): self.assertIn("folder that exists", go(path), path)
        # the home is this test's own, and so is the folder above it: if a check ever fails, nothing real is written to. A disk is only looked at
        h = Path(home(self.tmp)); link = Path(self.tmp) / "link"; link.symlink_to(h); up = Path(self.tmp) / "up"; up.symlink_to(self.tmp)
        for path in ("~", str(h), self.tmp, str(link), str(up), str(h).upper(), str(h) + "/../"): self.assertIn("home folder or disk", go(path), path)
        self.assertTrue(all(server(self.tmp).too_wide(x) for x in ("/", "//"))); self.assertFalse((h / "AGENTS.md").exists() or (Path(self.tmp) / "AGENTS.md").exists())
        same = Path(self.tmp) / "same"; same.symlink_to(self.dir)
        for path in (str(same), str(self.dir) + "/", str(self.dir).replace("My Project", "my project")): self.assertIn("already on the board", go(path), path)
        self.assertEqual(len(everything()["projects"]), 1)

    def test_a_folder_that_moved_gets_no_agents(self):
        a, b, link = (Path(self.tmp) / x for x in ("One", "Two", "way")); a.mkdir(); b.mkdir(); link.symlink_to(a); pid = post("/api/projects", path=str(link), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; mine = lambda: next(p for p in everything()["projects"] if p["id"] == pid)
        self.assertEqual((mine()["path"], mine()["name"]), (os.path.realpath(a), "One")); link.unlink(); link.symlink_to(b)      # it goes by the real folder, so this changes nothing
        S = server(self.tmp); d = S.Board(":memory:"); d.check_choice = lambda c: dict({"provider": None, "provider_type": None, "model": None, "effort": None, "label": None}, **c); started = []
        def record(p, agent, *args, extra_dirs):
            self.assertEqual(extra_dirs, ())  # Neither Claude nor Codex should get a Gemini folder.
            started.append(agent["id"])
        with mock.patch.object(S, "write_script", record), mock.patch.object(S, "open_script"), mock.patch.object(S, "SETTLE", -1), d.cond:
            pid = S.start_project(d, str(a), "", [{"kind": "claude"}, {"kind": "codex"}])["id"]; self.assertEqual(started, ["claude", "codex"]); [d.run("UPDATE agents SET away=1"), started.clear(), d.live.clear()]
            shutil.move(a, Path(self.tmp) / "Moved"); a.symlink_to(b); self.assertEqual(d.restorable(pid)[0], ["claude", "codex"])
            for what in (lambda: S.restore(d, pid), lambda: S.restore_all(d), lambda: S.launch(d, d.project(pid), ["claude"], S.load_config())):
                with self.assertRaisesRegex(S.BoardError, "no longer at"): what()
            a.unlink(); shutil.move(Path(self.tmp) / "Moved", a)
            with mock.patch.object(S.Path, "home", lambda: a), self.assertRaisesRegex(S.BoardError, "now your home folder"): S.restore(d, pid)
            self.assertEqual((started, list(b.iterdir())), ([], [])); self.assertEqual(S.restore(d, pid), 2); self.assertEqual(started, ["claude", "codex"])

    def test_project_and_rules_come_together(self):
        """If the project cannot be saved, AGENTS.md is as it was."""
        S = server(self.tmp)
        d = Path(self.tmp) / "New"; d.mkdir(); b = S.Board(Path(self.tmp) / "other.db"); b.check_choice = lambda c: c
        with mock.patch.object(b, "enroll", side_effect=S.BoardError("no")), self.assertRaises(S.BoardError): S.start_project(b, str(d), "", [{}, {}])
        self.assertFalse((d / "AGENTS.md").exists()); self.assertEqual(b.q("SELECT * FROM projects"), [])
        def broken(*a): raise sqlite3.OperationalError("disk full")
        for before in (None, b"Mine"):
            if before: (d / "AGENTS.md").write_bytes(before)
            real, b.run = b.run, lambda sql, *a: broken() if sql == "COMMIT" else real(sql, *a)
            with mock.patch.object(S, "add_project", lambda *a: 1), self.assertRaises(sqlite3.OperationalError): S.start_project(b, str(d), "", [{}, {}])
            b.run = real; self.assertEqual((d / "AGENTS.md").read_bytes() if before else (d / "AGENTS.md").exists(), before or False); self.assertFalse(b.db.in_transaction)

    def test_grace_when_both_have_work(self):
        c, a = self.c, self.a
        cw, aw = self.plan(); c.text(cw)
        cw = c.start("open_board"); self.assertIn("BOARD IS OPEN", a.text(aw)); self.assertTrue(c.pending(cw))
        aw = a.start("wait"); self.assertIn("BOARD IS OPEN", c.text(cw, 3)); self.assertTrue(a.pending(aw))   # Codex passed, so Claude may take it

    def test_macos_asks_about_a_folder_after_an_update(self):
        """It holds whoever opens the folder until the owner has answered, which can take a night. Only that project waits for it, and then its agents come back by themselves."""
        other, asks, patch = Path(self.tmp) / "Elsewhere", Path(self.tmp) / "asks", Path(self.tmp) / "patch"; other.mkdir(); second = post("/api/projects", path=str(other), goal="Go on", agents=[{"kind": "claude"}])["id"]
        for x in (self.c.p, self.a.p, self.srv): x.kill(); x.wait()
        db = sqlite3.connect(self.tmp + "/data/board.db"); db.execute("UPDATE projects SET stop=1"); db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('update',?)", (json.dumps({"projects": [self.pid, second], "with": "pick_up", "at": time.time(), "back": False}),)); db.commit(); db.close()
        patch.mkdir(); (patch / "sitecustomize.py").write_text("import os, sys, time\ndef hook(event, args):\n    if event in ('open', 'os.scandir', 'os.listdir') and isinstance(args[0], str) and args[0].startswith(%r):\n        while os.path.exists(%r): time.sleep(0.05)\nsys.addaudithook(hook)\n" % (os.path.realpath(self.dir), str(asks)))
        asks.touch(); self.addCleanup(lambda: asks.unlink(missing_ok=True)); self.env.update(PYTHONPATH=str(patch), BOARD_WINDOW="/usr/bin/nc"); self.boot()
        nc = subprocess.Popen(["/usr/bin/nc", "-U", self.tmp + "/data/run/answers.sock"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); self.addCleanup(lambda: (nc.kill(), nc.wait(), nc.stdin.close(), nc.stdout.close()))
        once = json.loads(nc.stdout.readline())["once"]; nc.stdin.write(json.dumps({"once": once, "update": "started"}) + "\n"); nc.stdin.flush(); self.assertTrue(json.loads(nc.stdout.readline())["ok"])
        def now(): return {p["id"]: p for p in json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(BASE + "/api/state", timeout=3).read())["projects"]}
        said = lambda p: [m["body"] for m in p["messages"] if "does not open yet" in m["body"]]; end = time.time() + 12
        while (not said(now()[self.pid]) or now()[second]["stop"]) and time.time() < end: time.sleep(0.1)
        at = now(); self.assertEqual((len(said(at[self.pid])), said(at[second]), at[self.pid]["stop"], at[second]["stop"]), (1, [], True, False)); asks.unlink(); end = time.time() + 12
        while now()[self.pid]["stop"] and time.time() < end: time.sleep(0.1)
        at = now()[self.pid]; self.assertFalse(at["stop"]); self.assertEqual(len(said(at)), 1); self.assertTrue(all(a["state"] == "starting" for a in at["agents"].values()), [a["state"] for a in at["agents"].values()])

    def test_a_folder_that_does_not_open(self):
        S = server(self.tmp); b = S.Board(":memory:"); held, go = threading.Event(), threading.Event(); real = os.scandir
        def slow(path): held.set(); go.wait(20); return real(path)
        with b.cond, mock.patch.object(S.os, "scandir", slow):
            with self.assertRaisesRegex(S.BoardError, "does not open yet.*Answer it, then try again"): b.folder_opens(str(self.dir), None, 0.3)
            free = []; t = threading.Thread(target=lambda: free.append(b.cond.acquire(timeout=5) and b.cond.release())); t.start(); threading.Timer(1, go.set).start(); b.folder_opens(str(self.dir)); t.join(); self.assertEqual(free, [None]); held.clear(); b.folder_opens(str(self.dir)); self.assertFalse(held.is_set())      # the lock was free in between, and once is enough
            b.folder_opens(self.tmp + "/nowhere"); self.assertNotIn(self.tmp + "/nowhere", b.folders)      # whoever needs it says what is wrong

    def test_requests_that_nobody_waits_for_do_not_pile_up(self):
        S = server(self.tmp); import local_server, socket; b = S.Board(":memory:"); said = []; did = []; srv = local_server.LocalServer(("127.0.0.1", 0), S.Handler); port = srv.server_port
        with mock.patch.object(S.Handler, "board", b), mock.patch.object(S, "PORT", port), mock.patch.object(S.Handler, "route", lambda self, *a: did.append(a[0])), mock.patch.object(local_server.socketserver.BaseServer, "handle_error", lambda *a: said.append(sys.exc_info()[1])):
            t = threading.Thread(target=srv.serve_forever, args=(0.05,)); t.start(); self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), t.join())); files = lambda: len(os.listdir("/dev/fd")); before = files()
            def ask(line, body=""): s = socket.create_connection(("127.0.0.1", port)); s.sendall(("%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Board: 1\r\nContent-Length: %d\r\n\r\n%s" % (line, port, len(body), body)).encode()); return s
            with b.cond:      # the board is held, for example by macOS
                gone = [ask(x, "{}" if x[0] == "P" else "") for _ in range(20) for x in ("GET /api/badge", "GET /api/state", "GET /api/events", "POST /api/agent/beat")]; stays, last = ask("GET /api/badge"), ask("POST /api/end-all", "{}"); time.sleep(1); self.assertGreaterEqual(files() - before, 160); [s.close() for s in gone]; last.close(); end = time.time() + 8
                while files() - before > 2 and time.time() < end: time.sleep(0.05)
                self.assertLessEqual(files() - before, 2); self.assertEqual(did, ["/api/end-all"])      # that one counts also when nobody waits for the answer
            with stays: stays.settimeout(5); self.assertIn(b"200", stays.recv(100))      # who still waits gets the answer
            self.assertEqual(said, [])

    def test_with_more_than_1024_files_open(self):
        """select() refuses such a number, and then every wait of an agent failed."""
        import fcntl, resource, socket
        S = server(self.tmp); soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft < 3000: resource.setrlimit(resource.RLIMIT_NOFILE, (3000, hard)); self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        for least in (3, 1500):
            low, far = socket.socketpair(); near = socket.socket(fileno=fcntl.fcntl(low, fcntl.F_DUPFD, least)); low.close(); self.assertGreaterEqual(near.fileno(), least); h = S.Handler.__new__(S.Handler); h.connection = near
            self.assertFalse(h.hung_up()); far.sendall(b"x"); self.assertFalse(h.hung_up()); near.recv(1); far.close(); self.assertTrue(h.hung_up()); near.close(); self.assertTrue(h.hung_up())

    def test_mcp_search_memory_is_readonly_and_does_not_wake(self):
        cw, aw = self.plan(); c, a = self.c, self.a; c.text(cw)
        tools = {t["name"]: t for t in c.ask("tools/list", {})["result"]["tools"]}
        self.assertIn("search_memory", tools); self.assertEqual(set(tools["search_memory"]["inputSchema"]["properties"]), {"query"})
        self.assertTrue(a.pending(aw))
        data = Path(self.tmp) / "data"
        added = seed_memory(data, self.pid, "Use plain oak panels")
        seed_memory(data, None, "Prefer short commit notes")
        self.assertTrue(a.pending(aw))
        self.assertIn("Use plain oak panels", c.do("search_memory", query="oak"))
        self.assertIn("Prefer short commit notes", c.do("search_memory", query="commit"))
        self.assertIn("only query", c.do("search_memory", query="oak", project=999))
        self.assertIn("Unknown board tool", post("/api/agent/add_memory", project=self.pid, agent="claude", args={"text": "x"})["error"])
        db = sqlite3.connect(data / "board.db", isolation_level=None)
        try:
            db.execute("DELETE FROM memories WHERE id=?", (added,))
        finally:
            db.close()
        self.assertIn("No matching memories", c.do("search_memory", query="oak"))

if __name__ == "__main__":
    unittest.main()
