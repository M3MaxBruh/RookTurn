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
        a, c, g = everything()["accounts"]; self.assertEqual([(x["id"], x["status"]) for x in (a, c, g)], [("claude", "signed_out"), ("codex", "ready"), ("gemini", "missing")]); self.assertEqual((a["can"]["sign_in"], c["can"]["sign_in"], g["can"]["sign_in"]), (True, False, False))
        self.assertTrue(all(x["install_url"].startswith("https://") and x["install_command"] for x in (a, c, g))); cat = everything()["catalog"]; self.assertEqual([(x["id"], x["available"], x["reason"]) for x in cat], [("claude", False, "Installed, not signed in"), ("codex", True, ""), ("gemini", False, "Not installed on this Mac")])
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

    def test_owner_name_and_setup(self):
        self.assertEqual(everything()["setup"], {"done": False, "owner_name": ""}); (Path(self.tmp) / "in").touch(); post("/api/accounts/check", id="claude"); self.until("ready")
        self.assertEqual(post("/api/setup/owner", name="  Robin <b>\n Example "), {"ok": True}); self.assertEqual(everything()["setup"]["owner_name"], "Robin b Example"); self.assertIn("40 characters", post("/api/setup/owner", name="x" * 41)["error"]); self.assertIn("used by the board", post("/api/setup/owner", name="Everyone")["error"]); post("/api/setup/owner", name="Robin")
        d = Path(self.tmp) / "P"; d.mkdir(); self.pid = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; self.assertIn("its owner, Robin, the person", (d / "AGENTS.md").read_text()); self.assertIn("and Robin, the owner of this project", (Path(self.tmp) / "data/launch/1-claude.command").read_text())
        c = B.Agent(self.pid, "claude"); self.addCleanup(lambda: (c.p.kill(), c.p.wait(), c.p.stdout.close(), c.p.stdin.close())); post("/api/act/note", project=self.pid, to="claude", body="Hello"); self.assertIn("Robin: Hello", c.do("status") + c.do("wait")); self.assertIn("used by the board", post("/api/act/rename-agent", project=self.pid, agent="codex", label="robin")["error"])
        post("/api/setup/done"); self.assertTrue(everything()["setup"]["done"]); self.srv.kill(); self.srv.wait(); self.boot(); self.assertEqual(everything()["setup"], {"done": True, "owner_name": "Robin"})

for n in dir(B.Flow):       # these belong to test_board.py
    if n.startswith("test_") and n not in Sign.__dict__: setattr(Sign, n, None)
if __name__ == "__main__": unittest.main()
