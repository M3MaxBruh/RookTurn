"""Owner name, sign-in checks and sign-in windows, with stand-ins for the makers' commands."""
import json, os, sys, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post, everything
import tempfile, shutil, subprocess
MAIL = "robin@example.com"

class Sign(B.Flow):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp, True); self.bin = Path(B.home(self.tmp, "codex")) / ".local/bin"; self.addCleanup(lambda: (self.srv.kill(), self.srv.wait()))
        self.tool("claude", "echo '{\"email\": \"%s\"}'; echo %s >&2; echo \"$@\" >> '%s/claude.log'; [ \"$1 $2\" = 'auth status' ] && [ ! -e '%s/in' ] && exit 1\nexit 0" % (MAIL, MAIL, self.tmp, self.tmp))
        (Path(self.tmp) / "open").write_text("#!/bin/sh\necho \"$1\" >> '%s/opened'\n" % self.tmp); (Path(self.tmp) / "open").chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k != "BOARD_NO_TERMINAL"}; self.env.update(BOARD_PORT=str(B.PORT), BOARD_DATA=self.tmp + "/data", BOARD_HOME=B.home(self.tmp, "codex"), BOARD_NO_LOCAL_AGENTS="1", BOARD_OPEN=self.tmp + "/open", BOARD_SIGN_IN_EVERY="0.2")
        self.out = open(self.tmp + "/server.log", "w"); self.addCleanup(self.out.close); self.boot()
    def boot(self):
        real = subprocess.Popen; subprocess.Popen = lambda *a, **k: real(*a, **dict(k, stdout=self.out, stderr=self.out))
        try: B.Flow.boot(self)
        finally: subprocess.Popen = real
    def tearDown(self): pass
    def tool(self, name, script): (self.bin / name).write_text("#!/bin/sh\n" + script + "\n"); (self.bin / name).chmod(0o755)
    def account(self, i=0): return everything()["accounts"][i]
    def until(self, status, i=0):
        end = time.time() + 6
        while time.time() < end and self.account(i)["status"] != status: time.sleep(0.03)
        self.assertEqual(self.account(i)["status"], status)

    def test_accounts(self):
        a, c, g, k = everything()["accounts"]; self.assertEqual([(x["id"], x["status"]) for x in (a, c, g, k)], [("claude", "signed_out"), ("codex", "ready"), ("gemini", "missing"), ("grok", "missing")]); self.assertEqual((a["can"]["sign_in"], c["can"]["sign_in"], g["can"]["sign_in"]), (True, False, False))
        self.assertTrue(all(x["install_url"].startswith("https://") and x["install_command"] for x in (a, c, g, k))); cat = everything()["catalog"]; self.assertEqual([(x["id"], x["available"], x["reason"]) for x in cat], [("claude", False, "Installed, not signed in"), ("codex", True, ""), ("gemini", False, "Not installed on this Mac"), ("grok", False, "Not installed on this Mac"), ("openrouter", False, "Enter your key under Settings first")])
        d = Path(self.tmp) / "P"; d.mkdir(); self.assertIn("Claude cannot join: Installed, not signed in", post("/api/projects", path=str(d), agents=[{"kind": "codex"}, {"kind": "claude"}])["error"]); self.assertEqual(list(d.iterdir()), [])
        self.assertIn("already signed in", post("/api/accounts/sign-in", id="codex")["error"]); self.assertIn("Install it first", post("/api/accounts/sign-in", id="gemini")["error"]); self.assertIn("no such account", post("/api/accounts/check", id="owner")["error"])
        self.assertEqual(post("/api/accounts/sign-in", id="claude"), {"ok": True}); self.assertEqual(self.account()["status"], "signing_in"); self.assertIn("already open", post("/api/accounts/sign-in", id="claude")["error"]); script = Path(Path(self.tmp, "opened").read_text().strip()); self.assertIn("claude auth login", script.read_text()); self.assertEqual(script.stat().st_mode & 0o777, 0o700)
        time.sleep(0.5); self.assertEqual(self.account()["status"], "signing_in"); (Path(self.tmp) / "in").touch(); self.until("ready"); self.assertTrue(everything()["catalog"][0]["available"]); (Path(self.tmp) / "in").unlink(); post("/api/accounts/check", id="claude"); self.until("signed_out")
        self.assertEqual(set(Path(self.tmp, "claude.log").read_text().split("\n")), {"auth status", ""})      # the app itself never runs anything but the check
        self.srv.kill(); self.srv.wait(); self.out.flush()
        for f in [f for f in Path(self.tmp, "data").rglob("*") if f.is_file()] + [Path(self.tmp, "server.log")]: self.assertNotIn(MAIL.encode(), f.read_bytes(), f)

    def test_the_persons_own_shell_setup_counts(self):
        import accounts, shell; home = Path(B.home(self.tmp, "codex")); mine = home / "versions/current"; mine.mkdir(parents=True); (self.bin / "claude").unlink(); (self.bin / "codex").unlink()
        (mine / "claude").write_text('#!/bin/sh\n[ "$EXAMPLE_KEY" = yes ]\n'); (mine / "claude").chmod(0o755); (mine / "real-codex").write_text("#!/bin/sh\nexit 0\n"); (mine / "real-codex").chmod(0o755); a = accounts.Accounts(lambda: {}, env={"BOARD_HOME": str(home)})
        self.assertEqual((a.check("claude"), a.check("codex")), ("missing", "missing")); (home / ".zshrc").write_text("echo Welcome; echo found\nexport PATH=\"$HOME/versions/current:$PATH\"\nalias codex=real-codex\n"); self.assertEqual((a.check("claude"), a.check("codex")), ("signed_out", "ready"))
        with open(home / ".zshrc", "a") as f: f.write("export EXAMPLE_KEY=yes\n")
        self.assertEqual(a.check("claude"), "ready"); self.assertEqual(shell.run(["claude", "a b", "$(id)"], 5, env={"BOARD_HOME": str(home)}), (True, 0, "")); self.assertEqual(shell.run(["echo", "$(id)", "a  b"], 5, True, {"BOARD_HOME": str(home)}), (True, 0, "$(id) a  b\n"))
        # when the time is up, everything the shell started ends too, also what it put in the background
        pids = home / "pids"; (mine / "claude").write_text("#!/bin/sh\n/bin/sleep 60 & echo $! >> '%s'; echo $$ >> '%s'; wait\n" % (pids, pids)); t = time.time(); self.assertEqual(shell.run(["claude"], 1.5, env={"BOARD_HOME": str(home)}), (True, None, "")); self.assertLess(time.time() - t, 20)
        left = lambda: subprocess.run(["/bin/ps", "-o", "pid=", "-p", ",".join(pids.read_text().split())], capture_output=True, text=True).stdout.split()
        end = time.time() + 3      # a program that was ended is listed until macOS has cleared it
        while left() and time.time() < end: time.sleep(0.05)
        self.assertEqual(left(), [])
        (home / ".zshrc").write_text("exit 0\n"); self.assertEqual(a.check("claude"), "error")      # its own setup never let the check begin

    def test_a_tool_that_does_not_answer_can_still_join(self):
        import accounts; a = accounts.Accounts(lambda: {"claude_command": "claude", "codex_command": "codex", "gemini_command": "agy"}, env={"BOARD_HOME": B.home(self.tmp, "codex")}); accounts.ANSWER = 1.5; self.addCleanup(setattr, accounts, "ANSWER", 20)
        self.tool("codex", "exec /bin/sleep 5"); self.assertEqual(a.check("codex"), "error"); self.assertEqual(a.problem("codex"), ""); self.assertEqual(a.entry("codex")["can"], {"sign_in": False, "check": True}); self.tool("codex", "exit 3"); self.assertEqual(a.check("codex"), "signed_out")

    def test_how_much_is_left_of_a_plan(self):
        self.tool("claude", "echo '%s'; echo \"$@\" >> '%s/claude.log'; [ \"$1\" = -p ] && echo 'Current week (all models): 42%% used · resets '$(date -v+3d '+%%b %%-d at %%-I%%p' | sed 's/AM$/am/; s/PM$/pm/')\nexit 0" % (MAIL, self.tmp)); post("/api/accounts/check", id="claude"); self.until("ready")
        asked = lambda: Path(self.tmp, "claude.log").read_text().count("/usage"); left = lambda: everything()["usage"]["sources"].get("claude", {}); d = Path(self.tmp) / "P"; d.mkdir(); self.assertEqual((left()["state"], asked()), ("waiting", 0))      # no agent is open
        pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; c = B.Agent(pid, "claude"); self.addCleanup(c.p.kill); c.start("wait"); end = time.time() + 20
        while time.time() < end and left()["state"] != "ok": time.sleep(0.1)
        self.assertEqual((left()["text"], left()["level"], left()["window"], asked()), ("58%", "green", "weekly", 1)); a = everything()["projects"][0]["agents"]; self.assertEqual((a["claude"]["usage"], a["codex"]["usage"]), ("claude", "codex"))
        self.assertIn("error", post("/api/setup/usage", on="no")); self.assertEqual(post("/api/setup/usage", on=False), {"ok": True}); self.assertEqual(everything()["usage"], {"on": False, "sources": {}}); self.srv.kill(); self.srv.wait(); self.boot(); self.assertFalse(everything()["usage"]["on"])
        time.sleep(1); self.assertEqual(asked(), 1); self.srv.kill(); self.srv.wait(); self.out.flush()      # it stays off after a restart
        for f in [f for f in Path(self.tmp, "data").rglob("*") if f.is_file()] + [Path(self.tmp, "server.log")]: self.assertNotIn(MAIL.encode(), f.read_bytes(), f)

    def test_owner_name_and_setup(self):
        self.assertEqual(everything()["setup"], {"done": False, "owner_name": "", "rules": ""}); (Path(self.tmp) / "in").touch(); post("/api/accounts/check", id="claude"); self.until("ready")
        self.assertEqual(post("/api/setup/owner", name="  Robin <b>\n Example "), {"ok": True}); self.assertEqual(everything()["setup"]["owner_name"], "Robin b Example"); self.assertIn("40 characters", post("/api/setup/owner", name="x" * 41)["error"]); self.assertIn("used by the board", post("/api/setup/owner", name="Everyone")["error"]); post("/api/setup/owner", name="Robin")
        d = Path(self.tmp) / "P"; d.mkdir(); self.pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; self.assertIn("its owner, Robin, the person", (d / "AGENTS.md").read_text()); self.assertIn("and Robin, the owner of this project", (Path(self.tmp) / "data/launch/1-claude.command").read_text())
        c = B.Agent(self.pid, "claude"); self.addCleanup(lambda: (c.p.kill(), c.p.wait(), c.p.stdout.close(), c.p.stdin.close())); post("/api/act/note", project=self.pid, to="claude", body="Hello"); self.assertIn("Robin: Hello", c.do("status") + c.do("wait")); self.assertIn("used by the board", post("/api/act/rename-agent", project=self.pid, agent="codex", label="robin")["error"])
        post("/api/setup/done"); self.assertTrue(everything()["setup"]["done"]); self.srv.kill(); self.srv.wait(); self.boot(); self.assertEqual(everything()["setup"], {"done": True, "owner_name": "Robin", "rules": ""})

    def test_rules_for_every_project(self):
        """The owner's own text reaches every agent, changes no file by itself, and cannot break the marks or the template."""
        import server as S
        def new(name, *kinds): d = Path(self.tmp) / name; d.mkdir(); return d / "AGENTS.md", post("/api/projects", path=str(d), goal="Say {{RULES}} and {{OWNER}}", agents=[{"kind": k} for k in kinds], director=0 if len(kinds) > 2 else None)["id"]
        def agent(pid, id): c = B.Agent(pid, id); self.addCleanup(lambda: (c.p.kill(), c.p.wait(), c.p.stdout.close(), c.p.stdin.close())); return c
        (Path(self.tmp) / "in").touch(); post("/api/accounts/check", id="claude"); self.until("ready"); f, self.pid = new("One", "claude", "codex", "claude"); before = f.read_bytes(); self.assertNotIn(b"every project", before); self.assertIn(b"Say {{RULES}} and {{OWNER}}", before); self.assertNotIn(b"\n\n\n", before)
        for bad in ("x" * 1001, None, 7, ["x"]): self.assertIn("error", post("/api/setup/rules", rules=bad))
        a = agent(self.pid, "codex"); a.do("status"); mark, end = S.local_agent.MARKS
        text = "Pictures go to Codex.  \r\n{{GOAL}} {{OWNER}}\x00\x1b\n## The clock\n" + end + mark + end[:9] + end + end[9:]; want = "Pictures go to Codex.\n{{GOAL}} {{OWNER}}\n## The clock\n" + end + mark + end[:9] + end + end[9:]
        self.assertEqual(post("/api/setup/rules", rules="Old words"), {"ok": True}); self.assertEqual(post("/api/setup/rules", rules=text), {"ok": True}); self.assertEqual(everything()["setup"]["rules"], want); self.assertEqual(f.read_bytes(), before)      # no file changes now
        said = a.do("status"); self.assertIn("changed their rules for every project. They are now:\nPictures go to Codex.", said); self.assertNotIn("Old words", said); self.assertNotIn("Pictures go", a.do("status"))      # once
        self.assertEqual(post("/api/setup/rules", rules=text), {"ok": True}); self.assertNotIn("Pictures go", a.do("status"))      # the same text again is no news
        g, two = new("Two", "claude", "codex"); t = g.read_text(); self.assertEqual((t.count(mark), t.count(end)), (1, 1)); part = t.split(mark)[1].split(end)[0]; self.assertIn("## The owner's rules for every project", part); self.assertIn("> Pictures go to Codex.\n> {{GOAL}} {{OWNER}}\n> ## The clock\n", part); self.assertEqual(part.count("\n## The clock"), 1)
        self.assertEqual(post("/api/act/add-agent", project=two, kind="codex", director="claude"), {"id": "codex-2"}); self.assertIn("Pictures go to Codex.", agent(two, "codex-2").do("status")); self.assertIn("Pictures go to Codex.", agent(two, "claude").do("wait"))      # the director sees it with its turn
        post("/api/setup/rules", rules=" \n "); self.assertEqual(everything()["setup"]["rules"], ""); self.assertIn("There are none any more", a.do("status")); S.write_agents_md(str(g.parent), "Say {{RULES}} and {{OWNER}}", "", ""); self.assertNotIn("every project", g.read_text()); self.assertEqual(g.read_bytes(), before)

for n in dir(B.Flow):       # these belong to test_board.py
    if n.startswith("test_") and n not in Sign.__dict__: setattr(Sign, n, None)
if __name__ == "__main__": unittest.main()
