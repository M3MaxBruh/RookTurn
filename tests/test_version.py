"""The version people see, and the build number that tells one build from the next."""
import json, os, re, shutil, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLEAN = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

class Version(unittest.TestCase):
    def test_what_changed_starts_with_this_version(self):
        told = re.findall(r"^## (\S+)$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M); self.assertEqual(told[0], json.loads((ROOT / "src/app.json").read_text())["version"])
        order = [tuple(map(int, v.split("."))) for v in told]; self.assertEqual(order, sorted(set(order), reverse=True)); self.assertTrue(all(len(v) == 3 for v in order))

    @unittest.skipUnless(shutil.which("git"), "needs Git")
    def test_every_commit_gets_its_own_build_number(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); at = Path(t.name) / "outer/copy"; (at / "src").mkdir(parents=True); shutil.copy(ROOT / "build.sh", at)
        (at / "src/app.json").write_text(json.dumps({"name": "Example", "id": "local.example", "version": "1.4.2", "build": 1}))
        def git(where, *a): subprocess.run(["git", "-c", "user.name=Example", "-c", "user.email=example@example.invalid", "-c", "commit.gpgsign=false", *a], cwd=where, env=CLEAN, check=True, capture_output=True)
        number = lambda where=at: subprocess.run(["/bin/zsh", str(where / "build.sh"), "--number"], env=CLEAN, capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(number(), "10402")      # a download without the history
        git(at.parent, "init", "-q"); git(at.parent, "commit", "-q", "--allow-empty", "-m", "someone else's"); self.assertEqual(number(), "10402")      # in the middle of another project
        git(at, "init", "-q"); git(at, "commit", "-q", "--allow-empty", "-m", "one"); self.assertEqual(number(), "1"); git(at, "commit", "-q", "--allow-empty", "-m", "two"); self.assertEqual(number(), "2")
        few = Path(t.name) / "few"; git(at, "clone", "-q", "--depth", "1", "file://" + str(at), str(few)); (few / "src").mkdir(); [shutil.copy(at / f, few / f) for f in ("build.sh", "src/app.json")]; self.assertEqual(number(few), "10402")      # only the newest commit
        self.assertFalse((at / "dist").exists())

if __name__ == "__main__":
    unittest.main()
