"""The developer's scripts: they clean up after themselves and touch nothing else."""
import json, os, re, signal, subprocess, sys, tempfile, time, unittest, shutil
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B, terminals
from test_board import post
from test_terminals import every, until
TOOLS = Path(__file__).resolve().parents[1] / "tools"

class Tools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp, True); self.env = dict({k: v for k, v in os.environ.items() if not k.startswith("BOARD_")}, BOARD_PORT=str(B.PORT), TMPDIR=self.tmp)

    def test_nothing_is_written_into_the_app(self):
        """A single compiled copy beside a program breaks the app's signature. Each program that is started by itself, as Python would run it anywhere."""
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "app"; app.mkdir(); [shutil.copy(f, app / f.name) for f in (TOOLS.parent / "src").iterdir() if f.is_file()]; before = sorted(f.name for f in app.rglob("*")); env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
            alone = [f for f in sorted(app.glob("*.py")) if '__name__ == "__main__"' in f.read_text(encoding="utf-8") or f.name == "codex_notify.py"]; self.assertGreater(len(alone), 5)
            run = [subprocess.Popen([sys.executable, str(f), "--help"], env=dict(env, BOARD_DATA=d + "/data", BOARD_PORT="1", HOME=d), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for f in alone]; end = time.time() + 4
            while time.time() < end and any(p.poll() is None for p in run): time.sleep(0.1)      # one that waits for a board has loaded everything by then
            [(p.kill(), p.wait()) for p in run]; self.assertEqual(sorted(x.name for x in app.rglob("*")), before)

    def test_no_folder_means_nothing_happens(self):
        fake = Path(self.tmp) / "bin"; fake.mkdir()
        for name, text in (("mktemp", "exit 1"), ("pkill", "echo pkill >> '%s/used'" % self.tmp), ("killall", "echo killall >> '%s/used'" % self.tmp), ("python3", "echo python3 >> '%s/used'" % self.tmp)): (fake / name).write_text("#!/bin/sh\n%s\n" % text); (fake / name).chmod(0o755)
        for script in ("dev.sh", "test.sh"): r = subprocess.run(["/bin/zsh", "-f", str(TOOLS / script)], env=dict(self.env, PATH="%s:/usr/bin:/bin" % fake), capture_output=True, text=True, timeout=20); self.assertEqual(r.returncode, 1); self.assertIn("No temporary folder", r.stdout); self.assertFalse((Path(self.tmp) / "used").exists())

    def test_no_server_waits_for_the_network(self):
        """Python's own web server asks for this computer's name as it starts. On some networks nobody answers, and the app would open half a minute late."""
        code = "import socket, sys, time; socket.getfqdn = lambda *a: time.sleep(60); sys.path.insert(0, %r); import server; server.main()" % str(B.APP); home = B.home(self.tmp)
        p = subprocess.Popen([sys.executable, "-c", code], env=dict(self.env, BOARD_DATA=self.tmp + "/data", BOARD_NO_TERMINAL="1", BOARD_NO_LOCAL_AGENTS="1", BOARD_HOME=home, HOME=home)); self.addCleanup(lambda: (p.kill(), p.wait()))
        def answers():
            try: return B.get("/api/health")["pid"] == p.pid
            except OSError: return False
        self.assertTrue(until(answers), "The server did not answer in 20 seconds.")
        for f in [*B.APP.glob("*.py"), *TOOLS.glob("*.py")]: self.assertEqual("HTTPServer" in f.read_text(), f.name == "local_server.py", f.name)

    def test_a_stuck_test_is_stopped_and_shown(self):
        root = Path(self.tmp) / "copy"; (root / "tools").mkdir(parents=True); (root / "tests").mkdir(); shutil.copy(TOOLS / "test.sh", root / "tools"); shutil.copy(TOOLS.parent / "tests/limit.py", root / "tests")
        (root / "tests/test_demo.py").write_text("""import subprocess, tempfile, unittest
class Demo(unittest.TestCase):
    def case_fine(self): pass
    def case_wrong(self): self.fail("as planned")
    def case_stuck(self):
        p = subprocess.Popen(["/bin/sleep", "77"]); own = tempfile.mkdtemp(); subprocess.run(["/bin/sh", "-c", "/bin/sh -c 'sleep 20; : %s/apart' &" % own]); self.addCleanup(lambda: (p.kill(), p.wait(), print("cleaned up")))
        while True:
            try: p.wait()      # it waits here
            except Exception: pass
unittest.main()
""".replace("case_", "test_"))      # test.sh finds tests by that word, and must not find these here
        (root / "tests/test_later.py").write_text("import unittest\nclass Later(unittest.TestCase):\n    def case_wrong(self): pass\nunittest.main()\n".replace("case_", "test_"))      # the same name in another file, and this one passes
        r = subprocess.run(["/bin/zsh", "-f", str(root / "tools/test.sh")], env=dict(self.env, TEST_LIMIT="8", TEST_TIMES="1", TEST_JOBS="2"), capture_output=True, text=True, timeout=60); out = r.stdout
        self.assertEqual((r.returncode, r.stderr), (1, "")); self.assertRegex(out, r"(?m)^in [0-9.]+s test_demo\.test_fine$"); self.assertRegex(out, r"(?m)^in [0-9.]+s test_later\.test_wrong$"); self.assertIn("--- FAILED test_demo.test_wrong, ", out); self.assertIn("as planned", out); self.assertTrue(out.endswith("Failed: test_demo.test_stuck test_demo.test_wrong\n2 of 4 tests passed\n"), out)
        for part in ("longer than 8 seconds", "it waits here", ": /bin/sleep 77", "/apart", "cleaned up"): self.assertIn(part, out)

    def test_dev_ends_what_it_started(self):
        for script in TOOLS.glob("*.sh"): self.assertNotRegex(script.read_text(), "pkill|killall")
        near = subprocess.Popen(["/bin/sh", "-c", "sleep 60; : '%s'" % self.tmp]); self.addCleanup(lambda: (near.kill(), near.wait())); p = subprocess.Popen(["/bin/zsh", "-f", str(TOOLS / "dev.sh"), "--agents"], env=dict(self.env, BOARD_FIND=json.dumps({"omlx": "http://127.0.0.1:9"}), BOARD_KEYCHAIN="/nowhere", BOARD_SECURITY="/usr/bin/false", BOARD_WINDOW="/nowhere"), stdout=subprocess.PIPE, text=True); self.addCleanup(lambda: (p.terminate(), p.wait(20), p.stdout.close()))      # never by force: then it could not clear up
        def ready():      # only the server that this very script started
            try: pid = B.get("/api/health")["pid"]
            except OSError: return False
            up = terminals.processes([pid]).get(pid, {}).get("ppid"); self.assertEqual(up, p.pid, "Another program answers on this test's port."); return not any(a["status"] == "checking" for a in B.everything()["accounts"])
        self.assertTrue(until(ready)); s = B.everything(); self.assertEqual({a["id"]: a["status"] for a in s["accounts"]}, {"claude": "ready", "codex": "ready", "gemini": "ready", "grok": "ready"}); self.assertEqual((s["connections"], s["app"]["name"]), ([], "RookTurn TEST"))
        here = next(d for d in Path(self.tmp).resolve().iterdir() if (d / "Example One").exists()); (here / "term/stubborn-codex").touch(); pid = post("/api/projects", path=str(here / "Example One"), agents=[{"kind": "claude"}, {"kind": "codex"}])["id"]; self.assertTrue(until(lambda: all(a["state"] in ("listening", "working") for a in every()[pid]["agents"].values())), every()[pid]["agents"])
        p.send_signal(signal.SIGTERM); self.assertEqual(p.wait(20), 0); self.assertFalse(here.exists()); self.assertIsNone(near.poll()); time.sleep(0.5); left = subprocess.run(["/bin/ps", "-axww", "-o", "command="], capture_output=True, text=True).stdout; self.assertNotIn(str(here), left)

    def copy(self, *args):
        """Starts the test copy without its window: (its process, its address, its folder)."""
        before = set(Path("/tmp").resolve().glob("rookturn-try-*")); p = subprocess.Popen([sys.executable, str(TOOLS / "try.py"), "--no-window", *args], env=dict(self.env, BOARD_DATA="/nowhere", BOARD_SECURITY="/usr/bin/false", BOARD_FIND="{}"), stdout=subprocess.PIPE, text=True); self.addCleanup(lambda: (p.terminate(), p.wait(30), p.stdout.close()))
        line = p.stdout.readline(); port = int(re.search(r"127\.0\.0\.1:(\d+)", line)[1]); self.assertGreaterEqual(port, 49152); self.assertIn("RookTurn TEST is open", line)
        own = lambda: [d for d in set(Path("/tmp").resolve().glob("rookturn-try-*")) - before if (d / "data/launch/1-codex.command").exists() and "127.0.0.1:%d" % port in (d / "data/launch/1-codex.command").read_text()]; found = []      # another test can have a copy open at the same time
        self.assertTrue(until(lambda: found.extend(own()) or found)); folder = found[0]
        return p, "http://127.0.0.1:%d" % port, folder
    def gone(self, folder): return until(lambda: not folder.exists() and str(folder) not in subprocess.run(["/bin/ps", "-axww", "-o", "command="], capture_output=True, text=True).stdout, 15)

    def test_the_test_copy(self):
        p, at, folder = self.copy(); get = lambda: json.loads(B.urllib.request.build_opener(B.urllib.request.ProxyHandler({})).open(at + "/api/state", timeout=20).read()); ready = lambda s: all(a["state"] in ("listening", "working", "approve") for q in s["projects"] for a in q["agents"].values()) and sum(len(q["approvals"]) for q in s["projects"]) == 2
        self.assertTrue(until(lambda: ready(get()), 30), [(k, a["state"], a["detail"]) for q in get()["projects"] for k, a in q["agents"].items()]); s = get(); pair, team = sorted(s["projects"], key=lambda q: bool(q["director"]))
        self.assertEqual((s["app"]["name"], s["connections"], {a["status"] for a in s["accounts"]}), ("RookTurn TEST", [], {"ready"})); self.assertEqual((team["director"], team["phase"], pair["director"], pair["phase"]), ("claude", "working", None, "planning"))
        self.assertEqual([t["num"] for t in team["todos"] if t["status"] == "doing"], [2]); self.assertEqual([a["text"] for a in sorted(team["approvals"], key=lambda a: a["num"])], ["python3 -m unittest test_saving.py", "rm -rf build/cache"]); self.assertEqual(len(team["decisions"]), 1); self.assertTrue(team["path"].startswith(str(folder)))
        p.kill(); p.wait(); self.assertTrue(self.gone(folder))      # even by force it leaves nothing

    def test_the_test_copy_ends_in_time(self):
        p, at, folder = self.copy("0.05"); self.assertIn("ends by itself", p.stdout.readline()); self.assertEqual(p.wait(30), 0); self.assertIn("everything it made is gone", p.stdout.read()); self.assertTrue(self.gone(folder))

if __name__ == "__main__": unittest.main()
