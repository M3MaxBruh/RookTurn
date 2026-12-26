"""The maintainer's tool: a version is built for both processor types, signed, checked with the app's own code, and published as it was made. Test keys, and a stand-in for GitHub's command."""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
BUILDS = sys.platform == "darwin" and not subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], capture_output=True).returncode
PASSWORD = "correct horse battery staple"
GH = '''#!/bin/sh
echo "$*" >> "$GH_LOG"
case "$1 $2" in
"api repos/"*) echo '{"status": "'"$GH_STATUS"'"}';;
"release create") mkdir -p "$GH_WEB/latest/download" "$GH_WEB/download/$3"; for f in "$@"; do case "$f" in *.zip) cp "$f" "$GH_WEB/download/$3/";; *update.json) cp "$f" "$GH_WEB/latest/download/";; esac; done;;
esac
'''

@unittest.skipUnless(BUILDS, "needs Apple's command line tools")
class Release(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(dir="/tmp", prefix="r")); self.addCleanup(shutil.rmtree, self.tmp, True); self.repo, self.place = Path(self.tmp) / "repo", Path(self.tmp) / "Release"; self.repo.mkdir()
        for d in ("src", "tools"): shutil.copytree(ROOT / d, self.repo / d, ignore=shutil.ignore_patterns("__pycache__"))
        for f in ("build.sh", "CHANGELOG.md", ".gitignore"): shutil.copy(ROOT / f, self.repo / f)
        self.env = dict(os.environ, RELEASE_FOLDER=str(self.place), RELEASE_TEST_KEYS="1", TMPDIR=self.tmp, GIT_CONFIG_GLOBAL="/dev/null", GH_LOG=self.tmp + "/gh.log", GH_WEB=self.tmp + "/web", GH_STATUS="ahead", RELEASE_TEST_ADDRESS="file://" + self.tmp + "/web", RELEASE_TEST_WAIT="0.05", PATH=self.tmp + "/bin:" + os.environ["PATH"])
        (Path(self.tmp) / "bin").mkdir(); g = Path(self.tmp) / "bin/gh"; g.write_text(GH); g.chmod(0o755); self.git("init", "-q"); self.commit()
    def git(self, *a): return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=x", "-c", "user.email=x@x.invalid", *a], check=True, capture_output=True, text=True, env=self.env).stdout
    def commit(self): self.git("add", "-A"); self.git("commit", "-q", "--allow-empty", "-m", "x")
    def tool(self, *a): r = subprocess.run([sys.executable, str(self.repo / "tools/release.py"), *a], env=self.env, capture_output=True, text=True); return r.returncode, r.stdout + r.stderr
    def program(self, *a, said=""): r = subprocess.run([str(self.place / "RookTurn Release Key.app/Contents/MacOS/RookTurn Release Key"), *a], input=said, capture_output=True, text=True, timeout=60); return r.returncode, r.stdout + r.stderr
    def set(self, **d): f = self.repo / "src/app.json"; f.write_text(json.dumps(dict(json.loads(f.read_text()), **d), indent=2)); self.commit()

    def test_from_the_keys_to_what_is_public(self):
        version = json.loads((ROOT / "src/app.json").read_text())["version"]; at = self.place / version; self.assertIn("no keys yet", self.tool("make")[1]); self.assertEqual(self.tool("key")[0], 0)
        # the keys: once, only for this person, and the reserve only with its password
        self.assertEqual(self.program("make", said=PASSWORD + "\n")[0], 0); self.assertIn("already", self.program("make", said=PASSWORD + "\n")[1]); keys = json.loads((self.place / "public.json").read_text()); spare = self.place / "RookTurn reserve key.txt"
        self.assertEqual({oct(f.stat().st_mode & 0o777) for f in (self.place / "main.key", spare)}, {"0o600"}); self.assertNotIn("horse", spare.read_text()); order = Path(self.tmp) / "order"; order.write_text(json.dumps({"format": 1, "version": "9.9.9", "build": 7, "sha256": "a" * 64}))
        self.assertIn("not right", self.program("reserve", str(order), str(spare), said="something else\n")[1]); self.assertEqual(self.program("reserve", str(order), str(spare), said=PASSWORD + "\n")[0], 0); self.assertIn("sign RookTurn 9.9.9, build 7, checksum aaaaaaaaaaaa", self.program("sign", str(order))[1]); order.write_text("{}"); self.assertIn("not the text of an update", self.program("sign", str(order))[1])
        # nothing is made from a state that is not clear
        self.assertIn("not the two keys", self.tool("make")[1]); self.set(update_keys=keys); (self.repo / "more").write_text("x"); self.assertIn("not committed", self.tool("make")[1]); (self.repo / "more").unlink(); self.set(version="0.0.9"); self.assertIn("not 0.0.9", self.tool("make")[1]); self.set(version=version); self.assertEqual([x for x in self.place.iterdir() if x.is_dir() and x.suffix != ".app"], [])
        # the button: it is for one commit, says why if nothing is made, and shows the facts before the question for a finger
        self.assertEqual(self.tool("window")[0], 0); press = lambda: subprocess.run([str(self.place / ("Make RookTurn %s.app/Contents/MacOS/Make RookTurn" % version))], env={k: v for k, v in self.env.items() if k != "RELEASE_FOLDER"}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=170).stdout
        self.commit(); said = press(); self.assertRegex(said, r"\[It was not made\] Nothing was changed.*the source has changed since this was prepared.*\[Try again\|Quit\]"); self.assertFalse(at.exists()); self.assertEqual(self.tool("window")[0], 0); said = press(); self.assertRegex(said, r"(?s)\[Make RookTurn %s\].*\[Building…\].*\[Your signature\].*Version %s\nBuild \d+\nSHA-256 [0-9a-f]{64}.*\[RookTurn %s is made\]" % ((version,) * 3)); z = at / ("RookTurn-%s.zip" % version); sha = hashlib.sha256(z.read_bytes()).hexdigest(); self.assertIn(sha, said); self.assertEqual(sorted(f.name for f in at.iterdir()), sorted([z.name, "update.json", "notes.md", "made.json"])); self.assertIn("only once", self.tool("make")[1])
        subprocess.run(["/usr/bin/ditto", "-x", "-k", str(z), self.tmp + "/out"], check=True); app = Path(self.tmp) / "out/RookTurn.app"; a = json.loads((app / "Contents/Resources/app.json").read_text()); self.assertEqual((a["release"], a["update_keys"], a["version"]), (True, keys, version)); self.assertFalse([f for f in app.rglob("*") if f.is_symlink()])
        self.assertEqual(set(subprocess.run(["/usr/bin/lipo", "-archs", str(app / "Contents/MacOS/RookTurn")], capture_output=True, text=True).stdout.split()), {"arm64", "x86_64"})      # only this Mac's own kind is started: running the Intel part on an Apple chip makes macOS warn its owner about an old app
        self.assertIn('"build": %d' % a["build"], subprocess.run([str(app / "Contents/MacOS/RookTurn"), "--try"], capture_output=True, text=True).stdout)
        self.assertNotIn(self.tmp.encode(), (app / "Contents/MacOS/RookTurn").read_bytes()); self.assertFalse(Path(self.tmp, "gh.log").exists())      # making it asked nobody
        # publishing: only what was made, only if its source is there, and never by itself
        self.env["GH_STATUS"] = "diverged"; self.assertIn("Push it first", self.tool("publish")[1]); self.assertNotIn("release create", Path(self.tmp, "gh.log").read_text()); self.env["GH_STATUS"] = "ahead"; good = z.read_bytes(); z.write_bytes(good + b"x"); self.assertIn("not what was made", self.tool("publish")[1]); z.write_bytes(good)
        code, said = self.tool("publish"); self.assertEqual(code, 0, said); self.assertIn("exactly what was made", said); log = Path(self.tmp, "gh.log").read_text().splitlines(); self.assertIn("--draft --target " + self.git("rev-parse", "HEAD").strip(), log[-2]); self.assertIn("--draft=false --latest", log[-1]); self.assertEqual((Path(self.tmp) / "web/latest/download/update.json").read_bytes(), (at / "update.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
