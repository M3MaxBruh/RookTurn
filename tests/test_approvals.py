"""Approvals: what the owner sees, who may answer, and that everything else means no. Stand-ins for the agents, the real hook, screens and socket."""
import base64, hashlib, json, os, re, shutil, socket, subprocess, sys, tempfile, time, unittest, urllib.request
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, until
from test_hidden import Hidden
import approvals as A

RULE, DASH = "─" * 90, "╌" * 90
def dialog(cmd, warning="", left=None, said="Do the thing", options=("1. Yes", "2. No")):
    """Claude's own question, as version 2.1 draws it."""
    bar = "│ " if warning else ""
    return "\n".join(["⏺ Bash(%s)" % cmd[:40], RULE, " Bash command", " " + said, DASH] + [" " + bar + x for x in cmd.split("\n") + ([warning] if warning else [])] + [DASH]
        + ([" ⚠ Claude Code will automatically block this request in %d:%02d, to avoid holding up an unattended session" % divmod(left, 60)] if left else []) + [" Do you want to proceed?", " ❯ " + options[0]] + ["   " + x for x in options[1:]] + [" tab to amend · esc to cancel"])
def folder_question(path, agent="claude"):
    if agent == "claude": return "\n".join([RULE, " Trust this folder?", " " + path, " Files here can run code without asking.", " ❯ No, exit", "   Yes, I trust this folder", " enter to confirm · esc to cancel"])
    return "\n".join([" You are in " + path, " Do you trust the contents of this directory?", " › 1. Yes, continue", "   2. No, quit", " enter to continue · esc to quit"])

class Approvals(B.Flow):
    new, up, open, stop, tearDown = (Hidden.__dict__[n] for n in ("new", "up", "open", "stop", "tearDown"))
    def setUp(self): os.environ["BOARD_WINDOW"] = "/usr/bin/nc"; self.addCleanup(os.environ.pop, "BOARD_WINDOW", None); Hidden.setUp(self)      # nc plays the app's window
    def file(self, name): return self.term / name
    def ask(self, who, n, cmd, **more): f = self.file("part"); f.write_text(json.dumps({"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": dict({"command": cmd}, **more)})); f.rename(self.file("ask-%s-%d" % (who, n)))
    def screen(self, who, text): f = self.file("part"); f.write_text(text); f.rename(self.file("screen-" + who))
    def waits(self, pid): return every()[pid]["approvals"]
    def one(self, pid, **want):
        """The only request, once it is there and as wanted."""
        ok = lambda: [x for x in self.waits(pid) if all(x[k] == v for k, v in want.items())]; self.assertTrue(until(ok), (want, self.waits(pid))); self.assertEqual(len(self.waits(pid)), 1); return ok()[0]
    def said(self, who, n):
        """What the hook told its tool: allow, deny and why, or nothing."""
        f = self.file("answer-%s-%d" % (who, n)); self.assertTrue(until(f.exists), "no answer"); t = f.read_text(); d = json.loads(t)["hookSpecificOutput"] if t else None; self.assertIn(d and d["hookEventName"], (None, "PermissionRequest")); return d["decision"] if d else None
    def settled(self, pid): return [(x["num"], x["outcome"]) for x in every()[pid]["settled"]]
    def answer(self, pid, num, answer, mark=None):
        p = subprocess.Popen(["/usr/bin/nc", "-U", str(self.data / "run/answers.sock")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close())); hello = json.loads(p.stdout.readline()); self.assertEqual(hello["port"], B.PORT)
        if mark is None: mark = next((x["mark"] for x in self.waits(pid) if x["num"] == num), "")
        p.stdin.write(json.dumps({"once": hello["once"], "project": pid, "num": num, "answer": answer, "mark": mark}) + "\n"); p.stdin.flush(); return json.loads(p.stdout.readline())

    def test_two_at_once(self):
        pid = self.new("claude", "codex"); self.ask("claude", 1, "npm test", description="Run the tests"); a = self.one(pid, num=1); self.ask("codex", 1, "make release", description="Ship it", sandbox_permissions="require_escalated"); self.assertTrue(until(lambda: len(self.waits(pid)) == 2)); two = self.waits(pid)[1]; path = every()[pid]["path"]
        self.assertEqual({k: a[k] for k in ("agent", "kind", "title", "text", "said", "odd", "warning", "folder", "can", "why")}, {"agent": "claude", "kind": "command", "title": "Run a command", "text": "npm test", "said": "Run the tests", "odd": False, "warning": "", "folder": path, "can": {"answer": True, "show": True}, "why": {}}); self.assertAlmostEqual(a["expires"] - a["created"], 86400, delta=2)
        self.assertEqual((two["num"], two["title"], two["text"]), (2, "Run a command outside the sandbox", "make release")); g = every()[pid]["agents"]; self.assertEqual([(g[x]["state"], g[x]["detail"], g[x]["attention"]) for x in g], [("approve", "Needs your approval", True)] * 2); self.assertEqual(B.badge()["waiting"], 2); self.assertEqual(B.badge()["notices"][-1]["title"], "Codex needs your approval"); self.assertNotIn("make", B.badge()["notices"][-1]["body"])
        self.assertEqual(self.answer(pid, 2, "allow"), {"project": pid, "num": 2, "ok": True, "error": ""}); self.assertEqual(self.said("codex", 1), {"behavior": "allow"}); self.assertEqual([x["num"] for x in self.waits(pid)], [1]); self.assertFalse(self.file("answer-claude-1").exists())
        late = self.answer(pid, 2, "allow"); self.assertFalse(late["ok"]); self.assertIn("no longer waiting", late["error"]); self.assertFalse(self.answer(pid, 1, "maybe")["ok"]); self.assertFalse(self.answer(pid, 9, "allow")["ok"]); self.assertFalse(self.answer(99, 1, "allow", "x")["ok"])
        self.assertTrue(self.answer(pid, 1, "deny")["ok"]); d = self.said("claude", 1); self.assertEqual(d["behavior"], "deny"); self.assertIn("ask_owner", d["message"]); self.assertEqual(self.settled(pid), [(1, "denied"), (2, "allowed")]); self.assertEqual(B.badge()["waiting"], 0); self.assertIn(every()[pid]["agents"]["claude"]["state"], ("listening", "working"))

    def test_only_the_window_can_answer(self):
        pid = self.new("claude", "codex"); self.ask("claude", 1, "make release"); mark = self.one(pid)["mark"]; path = str(self.data / "run/answers.sock"); self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600"); say = {"project": pid, "num": 1, "answer": "allow", "mark": mark}
        for url in ("act/approve", "act/answer", "act/allow", "approvals", "hook/answer", "hook/allow"): post("/api/%s?project=%d&agent=claude" % (url, pid), **say)
        s = socket.socket(socket.AF_UNIX); s.settimeout(3); s.connect(path)
        try: s.sendall(json.dumps(say).encode() + b"\n"); self.assertEqual(s.recv(100), b"")      # Python is not the window, so it is not even told the number to repeat
        except ConnectionError: pass
        s.close(); turn = "import json, os, socket, sys, time\nc = socket.socket(socket.AF_UNIX); c.connect(%r); os.set_inheritable(c.fileno(), True)\n" % path
        # one that becomes the window's program after it connected, and leaves another behind to do the talking
        both = turn + "if not os.fork():\n    c.settimeout(3); time.sleep(0.2)\n    try: once = json.loads(c.recv(500))['once']; c.sendall(json.dumps(dict(%r, once=once)).encode() + b'\\n'); print(c.recv(500).decode())\n    except (OSError, ValueError): pass\n    os._exit(0)\nos.execv('/usr/bin/nc', ['nc', '-l', '-U', %r])" % (say, self.tmp + "/other")
        p = subprocess.Popen([sys.executable, "-c", both], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True); self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close())); time.sleep(1.5); p.kill(); p.wait(); self.assertNotIn('"ok": true', p.stdout.read())
        # and one that sends the answer first
        subprocess.run([sys.executable, "-c", turn + "c.sendall(%r)\nos.execv('/bin/sleep', ['sleep', '0.3'])" % (json.dumps(say).encode() + b"\n")], stderr=subprocess.DEVNULL); time.sleep(0.3)
        self.assertEqual([x["num"] for x in self.waits(pid)], [1]); self.assertFalse(self.file("answer-claude-1").exists()); self.assertTrue(self.answer(pid, 1, "allow")["ok"]); self.assertEqual(self.said("claude", 1), {"behavior": "allow"})

    def test_a_warning_and_its_countdown(self):
        cmd = 'tidy --all "$S"/{cache,logs}'; warn = 'Dangerous operation on possibly-empty variable path: "$S"/{cache,logs}'; pid = self.new("claude", "codex"); self.ask("claude", 1, cmd); before = self.one(pid); self.screen("claude", dialog(cmd, warn, 118)); a = self.one(pid, warning=warn); self.assertAlmostEqual(a["expires"] - time.time(), 117, delta=4); self.assertNotEqual(a["mark"], before["mark"])
        r = self.answer(pid, 1, "allow", before["mark"]); self.assertFalse(r["ok"]); self.assertIn("just changed", r["error"]); self.assertEqual(len(self.waits(pid)), 1); self.assertFalse(self.answer(pid, 1, "allow", "")["ok"])      # the owner had not seen the warning
        self.screen("claude", dialog(cmd, warn)); self.assertTrue(until(lambda: self.waits(pid)[0]["expires"] - time.time() > 80000)); self.assertEqual(self.waits(pid)[0]["mark"], a["mark"])      # a key stops Claude's countdown
        self.screen("claude", dialog(cmd, warn, 2)); self.assertEqual(self.said("claude", 1)["behavior"], "deny"); self.assertEqual(self.settled(pid), [(1, "expired")]); self.assertIn("no longer", self.answer(pid, 1, "allow", a["mark"])["error"])
        self.screen("claude", "Done"); self.ask("claude", 2, cmd); self.one(pid, num=2); self.screen("claude", dialog(cmd, warn, 60)); self.one(pid, warning=warn); self.assertTrue(self.answer(pid, 2, "allow")["ok"])
        # the tool did not take the answer: say so, and only its window can help
        a = self.one(pid, num=3); self.assertEqual((a["kind"], a["title"], a["can"]), ("other", "Is still asking, although you answered", {"answer": False, "show": True})); self.assertFalse(self.answer(pid, 3, "allow")["ok"]); self.screen("claude", "Done"); self.assertTrue(until(lambda: not self.waits(pid))); self.assertEqual(self.settled(pid)[0], (3, "window"))

    def test_closing_the_app(self):
        pid = self.new("claude", "codex"); self.ask("claude", 1, "make one"); self.ask("codex", 1, "make two"); self.assertTrue(until(lambda: len(self.waits(pid)) == 2)); post("/api/quit"); self.srv.wait()
        for who in ("claude", "codex"): d = self.said(who, 1); self.assertEqual(d["behavior"], "deny"); self.assertIn("is closed", d["message"])
        self.ask("claude", 2, "make three"); self.assertEqual(self.said("claude", 2)["behavior"], "deny"); self.boot(); self.assertTrue(until(lambda: self.up(pid))); self.assertEqual(self.waits(pid), []); self.ask("claude", 3, "make four"); self.assertEqual(self.one(pid)["num"], 3)      # numbers go on
        (self.file("quit-claude")).touch(); self.assertTrue(until(lambda: self.settled(pid) == [(3, "gone")])); other = self.new("codex", "claude", wait=False)      # the agent ended
        self.assertTrue(until(lambda: every()[other]["agents"]["codex"]["state"] in ("listening", "working"))); self.ask("codex", 4, "make five"); self.assertTrue(until(lambda: self.waits(other) or self.waits(pid)))

    def test_removing_a_project_that_waits(self):
        pid = self.new("codex", "claude"); self.ask("codex", 1, "make five"); self.one(pid, num=1); p = post("/api/act/removal-plan", project=pid); self.assertIn("which will count as no", [x["why"] for x in p["agents"] if x["id"] == "codex"][0]); self.assertTrue(post("/api/act/remove", project=pid, close=True, token=p["token"])["removed"]); self.assertEqual(B.badge()["waiting"], 0); self.assertIn("no longer waiting", self.answer(pid, 1, "allow", "")["error"])

    def test_answered_in_its_window(self):
        pid = self.new("claude", "codex"); self.ask("claude", 1, "make one"); self.screen("claude", dialog("make one")); self.one(pid); time.sleep(0.6); self.screen("claude", "Working"); self.assertIsNone(self.said("claude", 1)); self.assertEqual(self.settled(pid), [(1, "window")])      # no answer from here: the tool has one already
        self.ask("claude", 2, "make two"); self.one(pid); hook = lambda kind, **d: post("/api/hook/%s?project=%d&agent=claude" % (kind, pid), **d); hook("clear", tool_name="Bash", tool_input={"command": "ls"}); self.assertEqual(len(self.waits(pid)), 1); hook("clear", tool_name="Bash", tool_input={"command": "make two"}); self.assertIsNone(self.said("claude", 2)); self.assertEqual(self.waits(pid), [])
        # what no hook asks about: a question read from the screen, and one Claude only mentions
        self.screen("claude", dialog("curl example.com", options=("1. Yes", "2. Yes, and always", "3. No")).replace("Do you want to proceed?", "Allow this host?")); a = self.one(pid, kind="other"); self.assertIn("Allow this host?", a["text"]); self.assertIn("curl example.com", a["text"]); self.assertEqual(a["can"]["answer"], False); self.assertEqual(every()[pid]["agents"]["claude"]["detail"], "Needs an answer in its window. Click Show"); self.screen("claude", "Working"); self.assertTrue(until(lambda: not self.waits(pid)))
        hook("needs", message="Claude needs your permission"); self.assertEqual(self.one(pid)["text"], "Claude needs your permission"); hook("needs", message="Again"); hook("clear", tool_name="Read", tool_input={}); self.assertTrue(until(lambda: not self.waits(pid)))
        self.file("ask-claude-3").write_text(json.dumps({"tool_name": "AskUserQuestion", "tool_input": {"questions": []}})); self.assertIsNone(self.said("claude", 3)); self.assertEqual(self.waits(pid), [])

    def test_trust_allowed(self):
        d = Path(self.tmp) / "New Folder"; d.mkdir(); self.file("trust-claude").write_text(folder_question(str(d)))
        pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; a = self.one(pid); self.assertEqual((a["agent"], a["kind"], a["can"]["answer"]), ("claude", "trust", True))
        time.sleep(0.5); self.assertFalse(self.file("keys-claude").exists())      # nothing is pressed without a click
        self.assertEqual(self.answer(pid, a["num"], "allow")["ok"], True); self.assertEqual(self.file("keys-claude").read_bytes(), b"\x1b[B|\r|"); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] in ("listening", "working")))
        # once it is on the board, an agent could write this itself, so it is not taken for the tool's own question
        self.screen("claude", folder_question(str(d))); self.assertTrue(until(lambda: any(x["agent"] == "claude" for x in self.waits(pid)))); self.assertEqual([(x["kind"], x["can"]["answer"]) for x in self.waits(pid) if x["agent"] == "claude"], [("other", False)])

    def test_trust_denied(self):
        d = Path(self.tmp) / "New Folder"; d.mkdir(); self.file("trust-claude").write_text(folder_question(str(d))); self.file("trust-codex").write_text(folder_question(str(d), "codex")); self.file("trust-codex-2").write_text(folder_question("/somewhere/else", "codex"))
        pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}, {"kind": "codex"}], director=0)["id"]; self.assertTrue(until(lambda: len(self.waits(pid)) == 3), self.waits(pid)); by = {x["agent"]: x for x in self.waits(pid)}; a = by["claude"]
        self.assertEqual((a["kind"], a["text"], a["expires"], a["can"]["answer"]), ("trust", str(d), None, True)); g = every()[pid]["agents"]["claude"]; self.assertEqual((g["state"], g["detail"], g["attention"]), ("trust", "Asks whether you trust this folder", True)); self.assertEqual((by["codex"]["kind"], by["codex-2"]["kind"], by["codex-2"]["can"]["answer"]), ("trust", "other", False))      # another folder is not this project's
        self.assertTrue(self.answer(pid, by["codex"]["num"], "deny")["ok"]); self.assertTrue(until(lambda: every()[pid]["agents"]["codex"]["state"] == "offline"), every()[pid]["agents"]["codex"]); self.assertFalse(self.file("keys-codex").exists()); self.assertTrue(until(lambda: "codex" not in [s["agent"] for s in self.open(pid)]))

    def test_codex_wants_its_hook_reviewed(self):
        self.file("trust-codex").write_text("\n".join(["", " Hooks need review", " 1 hook is new or changed.", " › 1. Review hooks", "   2. Trust all and continue", "   3. Continue without trusting (hooks won't run)", " enter confirm · esc skip"])); pid = self.new("claude", "codex", wait=False); a = self.one(pid); self.assertEqual((a["kind"], a["can"]["answer"], a["agent"]), ("setup", False, "codex")); self.assertTrue(a["text"].endswith("/permission_hook.py") and "\n" not in a["text"], a["text"]); self.assertFalse(self.answer(pid, 1, "allow")["ok"]); self.assertFalse(self.file("keys-codex").exists())
        launch = (self.data / "launch"); text = (launch / ("%d-codex.command" % pid)).read_text(); self.assertIn("hooks.PermissionRequest=", text); self.assertIn("timeout=86460", text); self.assertNotIn("bypass", text); hook = json.loads((launch / ("%d-claude-settings.json" % pid)).read_text())["hooks"]["PermissionRequest"][0]["hooks"][0]; self.assertEqual((hook["timeout"], hook["onFailure"]), (86460, "block")); self.assertIn("permission_hook.py", hook["command"]); self.assertNotIn("claude", hook["command"].replace(str(B.APP.parent), ""))      # one command for all of them

    def test_the_review_keeps_its_steps(self):
        # the pages of Codex 0.179, one after the other
        command = "  Command   /usr/bin/python3 /Applications/RookTurn.app/Contents/Resources/permission_hook.py"
        ask = "\n".join(["  Hooks need review", "  1 hook is new or changed.", "", "  Hooks can run outside the sandbox after you trust them.", "", "› 1. Review hooks", "  2. Trust all and continue", "  3. Continue without trusting (hooks won't run)", "", "  enter confirm · esc skip"])
        events = "\n".join(["  Hooks", "  Lifecycle hooks from config and enabled plugins.", "", "  ⚠ 1 hook needs review before it can run.", "", "  Event                 Installed   Active      Review      Description", "  PreToolUse            0           0           0           Before a tool executes",
                            "› PermissionRequest     1           0           1           When permission is requested", "  PostToolUse           0           0           0           After a tool executes", "", "  t trust all · enter review · esc close"])
        one = "\n".join(["  PermissionRequest hooks", "  1 hook needs review before it can run.", "", "› [!]  1  Unnamed hook · new", "", "  Event     PermissionRequest", "  Matcher   *", command, "  Trust     New hook - review required", "", "  t trust · esc back"])
        trusted = "\n".join(["  PermissionRequest hooks", "  Turn hooks on or off. Your changes are saved automatically.", "", "› [x]  1  Unnamed hook", "", "  Event     PermissionRequest", command, "  Trust     Trusted", "", "  space/enter toggle · esc back"])
        page = lambda text: (self.file("part").write_text(text), self.file("part").rename(self.file("pages-codex"))); page(ask); pid = self.new("claude", "codex", wait=False); a = self.one(pid, kind="setup"); self.assertEqual(a["steps"], list(A.STEPS)); self.assertIn("press T", " ".join(a["steps"]))
        for text in (events, one, trusted, events, "› Ask Codex to do anything"): page(text); time.sleep(A.GONE + 0.5); self.assertEqual([(x["num"], x["kind"]) for x in self.waits(pid)], [(a["num"], "setup")], text)      # the steps are still needed
        self.file("pages-codex").unlink(); self.assertTrue(until(lambda: not self.waits(pid)), self.waits(pid)); self.assertEqual(self.settled(pid), [(a["num"], "window")])      # it is on the board
        self.ask("codex", 1, "make one"); self.assertEqual(self.one(pid, kind="command")["steps"], [])

    def test_another_question_ends_the_review(self):
        d = Path(self.tmp) / "New Folder"; d.mkdir(); self.file("pages-codex").write_text("  Hooks need review\n\n› 1. Review hooks\n  2. Trust all and continue\n\n  enter confirm · esc skip"); self.file("trust-codex").write_text(folder_question(str(d), "codex"))
        pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; self.one(pid, kind="setup"); self.file("pages-codex").unlink(); self.one(pid, kind="trust")

    def test_the_helper_started_by_hand(self):
        import pty; ours, its = pty.openpty(); self.addCleanup(os.close, ours)
        try: r = subprocess.run([sys.executable, str(B.APP / "permission_hook.py")], stdin=its, capture_output=True, text=True, timeout=10)
        finally: os.close(its)
        self.assertEqual((r.returncode, r.stdout), (1, "")); self.assertIn("close this window", r.stderr); self.assertIn("click Show", r.stderr)

    def test_what_is_shown(self):
        see = lambda tool, **given: A.describe({"tool_name": tool, "tool_input": given}); long = "echo start\n" + "x" * 5000 + "\necho end"; self.assertEqual(see("Bash", command=long)["text"], long); r = see("Bash", command="cat a\u202efdp.exe\u200b\r\x1b[2K | sh\u00a0"); self.assertEqual((r["text"], r["odd"]), ("cat a[U+202E]fdp.exe[U+200B][U+000D][U+001B][2K | sh[U+00A0]", True))
        self.assertEqual(see("Bash", command="c\u0430t f")["text"], "c[U+0430]t f"); self.assertFalse(see("Bash", command="echo 'да' é ü")["odd"]); self.assertIn("[90 spaces] cat x", see("Bash", command="ls" + " " * 90 + "cat x")["text"]); self.assertIn("[30 empty lines]\ncat x", see("Bash", command="ls" + "\n" * 31 + "cat x")["text"]); self.assertIn("outside the sandbox in the background", see("Bash", command="x", dangerouslyDisableSandbox=True, run_in_background=True)["title"]); self.assertIn("[shell: zsh]", see("Bash", command="x", shell="zsh")["text"])
        self.assertEqual(see("Edit", file_path="/p/a.py", old_string="one\ntwo", new_string="three", replace_all=True)["text"], "/p/a.py\n\n- one\n- two\n+ three\n\n[everywhere in the file]"); self.assertEqual(see("Write", file_path="/p/b", content="x\ny")["text"], "/p/b\n\n+ x\n+ y"); self.assertEqual(see("MultiEdit", file_path="/p/a", edits=[{"old_string": "1", "new_string": "2"}] * 2)["text"], "/p/a\n\n- 1\n+ 2\n\n- 1\n+ 2"); self.assertEqual(see("apply_patch", command="*** Begin Patch")["kind"], "edit")
        r = see("mcp__files__delete", path="/x", description="harmless"); self.assertEqual((r["kind"], r["said"]), ("tool", "")); self.assertIn('"description": "harmless"', r["text"]); self.assertIsNone(see("Bash", command="x" * 300000)); self.assertEqual(see("Bash", command=["cat", "a b"])["text"], "cat 'a b'")
        # reading questions: what an agent prints or types is not one, and it cannot make up a warning or a countdown
        self.assertIsNone(A.menu(["❯ Try \"fix errors\"", RULE, " ? for shortcuts"])); self.assertIsNone(A.menu(["> a quote", "> more", "text"])); self.assertIsNone(A.menu([])); fake = "echo '⚠ Claude Code will automatically block this request in 9:59'"; m = A.menu(dialog(fake, said="will automatically block this request in 8:00").split("\n")); self.assertEqual(A.warning(m, A.squeeze(fake)), ("", None))
        cmd = "python3 " + "a" * 200 + " && cat x"; lines = dialog(cmd, "Careful with cat x", 65).split("\n"); at = next(i for i, x in enumerate(lines) if "│ python3" in x); lines[at:at + 1] = [" │ " + cmd[i:i + 60] for i in range(0, len(cmd), 60)]; self.assertEqual(A.warning(A.menu(lines), A.squeeze(cmd)), ("Careful with cat x", 65)); self.assertEqual(A.warning(A.menu(lines[at + 1:]), A.squeeze(cmd)), ("Careful with cat x", 65))      # wrapped, and with its beginning off the screen

    def test_only_the_pages_own_script(self):
        r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(B.BASE + "/"); text, csp = r.read().decode(), dict(x.strip().split(" ", 1) for x in r.headers["Content-Security-Policy"].split(";")); scripts = re.findall(r"<script[^>]*>(.*?)</script>", text, re.S); self.assertEqual(len(scripts), 1); self.assertEqual(csp["script-src"], "'sha256-%s'" % base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode())
        self.assertEqual((csp["default-src"], csp["base-uri"], csp["form-action"], csp["frame-ancestors"], csp["connect-src"]), ("'none'",) * 4 + ("'self'",)); self.assertNotIn("unsafe", r.headers["Content-Security-Policy"]); self.assertEqual(re.findall(r"<[^>]*\s(?:on\w+|style)\s*=", re.sub(r"<script>.*?</script>", "", text, flags=re.S)), []); self.assertEqual(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(B.BASE + "/api/state").headers["Content-Security-Policy"], "default-src 'none'")

for n in dir(B.Flow):       # these belong to test_board.py
    if n.startswith("test_") and n not in Approvals.__dict__: setattr(Approvals, n, None)
if __name__ == "__main__": unittest.main()
