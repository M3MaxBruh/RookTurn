"""New versions of the app: found, accepted, put in place and taken back. Whole apps in a folder of their own, a stand-in for GitHub, and keys made for each run."""
import base64, datetime, fcntl, hashlib, http.server, json, os, plistlib, shutil, signal, socket, sqlite3, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, left, settled, sweep, until, wake
from test_hidden import Hidden
import terminals

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"      # the parts that these apps are made of
BUILDS = sys.platform == "darwin" and not subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], capture_output=True).returncode
OURS, HUB = "local.rookturn.update-test", B.PORT + 4000


def program():
    """The window's program, compiled for tests. Tests that run side by side share it."""
    folder = os.environ.get("BOARD_TEST_SHARED") or tempfile.mkdtemp(prefix="updates"); out = Path(folder) / "update-window"
    with open(Path(folder) / "update-window.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not out.exists():
            subprocess.run(["/usr/bin/xcrun", "swiftc", "-Onone", "-swift-version", "5", "-parse-as-library", "-D", "TESTING", "-o", str(out) + ".new", *(str(SRC / x) for x in ("Dashboard.swift", "Updates.swift")), str(ROOT / "tests/window.swift")], check=True, capture_output=True, env=dict(os.environ, TMPDIR=folder))
            os.rename(str(out) + ".new", out)
    return out


def sign(folder, *how):
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--identifier", OURS, *(how or ("--options", "runtime")), str(folder)], check=True, capture_output=True)


class Key:
    def __init__(self, folder, name):
        self.name, self.file = name, Path(folder) / (name + ".pem"); subprocess.run(["/usr/bin/openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(self.file)], check=True, capture_output=True)
        self.public = base64.b64encode(subprocess.run(["/usr/bin/openssl", "ec", "-in", str(self.file), "-pubout", "-outform", "DER"], check=True, capture_output=True).stdout[-65:]).decode()
    def sign(self, text):
        return {"key": self.name, "signature": base64.b64encode(subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-sign", str(self.file)], input=b"RookTurn update 1\n" + text, check=True, capture_output=True).stdout).decode()}


class Hub(http.server.ThreadingHTTPServer):
    """What stands where GitHub is."""
    allow_reuse_address = True
    def __init__(self):
        self.files, self.asked, self.held = {}, [], {}; hub = self      # held: {path: an event to wait for before answering}
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hub.asked.append((self.path, dict(self.headers))); code, head, body = hub.files.get(self.path, (404, {}, b"no")); self.path in hub.held and hub.held[self.path].wait(60); self.send_response(code)
                for k, v in head.items(): self.send_header(k, v)
                if "Content-Length" not in head and "Close" not in head: self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try: self.wfile.write(body)
                except OSError: pass      # the app hung up
            def log_message(self, *a): pass
        self.server_name = "x"; super().__init__(("127.0.0.1", HUB), H); threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    def server_bind(self): http.server.socketserver.TCPServer.server_bind(self)      # as in local_server.py


@unittest.skipUnless(BUILDS, "needs Apple's command line tools")
class Updates(B.Flow):
    new, up, open = (Hidden.__dict__[n] for n in ("new", "up", "open"))

    def setUp(self):
        self.srv, self.opened_here = None, []; self.boot = lambda: None; Hidden.setUp(self); self.program = program(); self.hub = Hub(); self.addCleanup(lambda: (self.hub.shutdown(), self.hub.server_close()))
        self.main, self.reserve, self.stranger = (Key(self.tmp, n) for n in ("main", "reserve", "stranger")); self.apps = Path(self.tmp) / "Apps"; self.apps.mkdir(); self.place = self.apps / "RookTurn.folder"; self.folder = self.data / "update"
        self.env.update(BOARD_TEST_PLACE=self.tmp, BOARD_TEST_WATCH="6", BOARD_PAUSE_AFTER="0.5", TMPDIR=self.tmp); self.make(self.place, "1.0.0", 100)
    def tearDown(self): pass
    def stop(self):
        def end(pids):
            for pid in pids:
                try: os.kill(pid, signal.SIGKILL)
                except OSError: pass      # it has just ended by itself
        end(self.pids()); watchers = lambda: [int(x.split(None, 1)[0]) for x in subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.splitlines() if Path(self.tmp).name in x and "--watch-update" in x]
        end(watchers())
        settled(); self.stop_board(); self.srv = subprocess.Popen(["/usr/bin/true"])      # settled asks the board who is still being opened, so first
        gone = until(lambda: (sweep(self.tmp), left(self.tmp).endswith("  nothing"))[1], 20); still = left(self.tmp); Hidden.stop(self); self.assertTrue(gone, still)      # a keeper that never met its app waits 10 seconds for it
    def stop_board(self):
        try: pid = B.get("/api/health")["pid"]; os.kill(pid, signal.SIGKILL)
        except (OSError, ValueError, KeyError, TypeError): return
        self.assertTrue(until(lambda: not self.board()))
    def board(self):
        try: return B.get("/api/health")
        except (OSError, ValueError): return None

    # ---------- making apps and releases ----------
    def make(self, at, version, build, change=None, how=(), release=True):
        """A whole app of that version, signed as build.sh does it. change(folder) spoils it before it is signed."""
        r = at / "Contents/Resources"; r.mkdir(parents=True); (at / "Contents/MacOS").mkdir(); shutil.copy(self.program, at / "Contents/MacOS/RookTurn")
        for f in SRC.iterdir():
            if f.suffix in (".py", ".sh", ".md", ".html", ".css", ".js"): shutil.copy(f, r / f.name)
        about = dict(json.loads((SRC / "app.json").read_text()), id=OURS, version=version, build=build, release=release, updates="http://127.0.0.1:%d/releases" % HUB, update_keys={"main": self.main.public, "reserve": self.reserve.public})
        (r / "app.json").write_text(json.dumps(about)); info = (SRC / "Info.plist").read_text()
        for k, v in {"name": "RookTurn", "id": OURS, "version": version, "build": build}.items(): info = info.replace("{{%s}}" % k, str(v))
        (at / "Contents/Info.plist").write_text(info)
        if change: change(at)
        sign(at, *how); return at
    def release(self, version, build, change=None, how=(), keys=None, around=None, **said):
        """Puts a release on the stand-in. change spoils the app, around the folder that is zipped, said what update.json says."""
        t = Path(tempfile.mkdtemp(dir=self.tmp)); app = self.make(t / "x/RookTurn.folder", version, build, change, how); around and around(t / "x"); z = t / ("RookTurn-%s.zip" % version)
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--norsrc", "--noextattr", *(["--keepParent", str(app)] if not around else [str(t / "x")]), str(z)], check=True); data = z.read_bytes(); shutil.rmtree(t)
        d = dict({"format": 1, "app": OURS, "version": version, "build": build, "macos": "13.0", "date": "2027-01-10", "file": "RookTurn-%s.zip" % version, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                  "notes": [{"version": version, "text": "What is new."}, {"version": "1.0.0", "text": "Old news."}]}, **said)
        text = json.dumps(d).encode(); self.latest(json.dumps({"signed": base64.b64encode(text).decode(), "signatures": [k.sign(text) for k in keys or (self.main,)]}).encode())
        self.hub.files["/releases/download/v%s/%s" % (version, d["file"])] = (200, {}, data); return d
    def latest(self, body, code=200, **head): self.hub.files["/releases/latest/download/update.json"] = (code, head, body)

    # ---------- the app under test ----------
    def start(self, **env):
        n = len(self.pids()); p = subprocess.Popen([str(self.place / "Contents/MacOS/RookTurn")], env=dict(self.env, **env), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); self.addCleanup(p.wait); self.addCleanup(p.kill); self.opened_here.append(p)
        self.assertTrue(until(lambda: len(self.pids()) > n)); self.assertTrue(until(lambda: (p.poll(), self.board())[1], 20), self.said())      # poll: one that ended is really gone
        self.assertTrue(until(lambda: all(a["status"] != "checking" for a in B.get("/api/state")["accounts"][:2]), 20)); return p
    def lines(self, name): f = Path(self.tmp) / name; return f.read_text().splitlines() if f.exists() else []
    def pids(self): return [int(x) for x in self.lines("pids")]
    def said(self): return self.lines("said")
    def views(self): return [json.loads(x) for x in self.lines("views")]
    def tell(self, line):
        """An order for the app that is open now."""
        a, o = Path(self.tmp) / "answer", Path(self.tmp) / "order"; a.unlink(missing_ok=True); (Path(self.tmp) / "order.new").write_text(line); os.rename(Path(self.tmp) / "order.new", o)
        if not until(a.exists, 20) and not a.exists(): self.fail(self.silence(line, o))
        return json.loads(a.read_text())[0]
    def silence(self, line, order):
        """Why the app may have given no answer: is it still there, did it take the order, and what is it doing right now?"""
        pid = self.pids()[-1]; row = subprocess.run(["/bin/ps", "-o", "pid=,stat=,etime=,time=,command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        try: waits = "still lies there, for %.0f s" % (time.time() - order.stat().st_mtime)
        except OSError: waits = "was taken"
        busy = subprocess.run(["/usr/bin/sample", str(pid), "1", "-mayDie"], capture_output=True, text=True).stdout.split("Call graph:")[-1].splitlines()[1:45] if row and " Z" not in row else []
        return "\n".join(["No answer to " + line, "The order " + waits, "The app: " + (row or "%d has ended" % pid), "All started: %s" % self.pids(), "It said: %s" % self.said()[-5:], "Its load: %s" % (os.getloadavg(),), *busy])
    def do(self, what, **more): self.tell("update " + json.dumps(dict({"do": what}, **more)))
    def view(self): return self.tell("view")
    def reaches(self, *states, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            v = self.views(); [p.poll() for p in self.opened_here]
            if v and v[-1]["state"] in states: return v[-1]
            time.sleep(0.05)
        self.fail("It never came to %s: %s, %s" % (states, [(v["state"], v["why"]) for v in self.views()][-6:], self.said()[-3:]))
    def looks(self, *states):
        n = len(self.views()); self.do("look"); self.assertTrue(until(lambda: len(self.views()) > n, 20)); return self.reaches(*states)
    def here(self): return json.loads((self.place / "Contents/Resources/app.json").read_text())["version"]
    def runs(self, version): return until(lambda: ([p.poll() for p in self.opened_here], (self.board() or {}).get("build") == version)[1], 40)
    def polite(self):
        """From now on an agent that has control ends its turn soon after work was paused, which a stand-in does not do by itself."""
        def go():
            seen = {}
            while not over.wait(0.4):
                try:
                    for pid, p in every().items():
                        for a in p["agents"].values():
                            if p["stop"] and a["state"] == "working" and time.time() - seen.setdefault((pid, a["id"], p["closes_at"]), time.time()) > 1.2: post("/api/hook/stop?project=%d&agent=%s" % (pid, a["id"]))
                except (OSError, ValueError, KeyError, TypeError): pass      # no board just now
        over = threading.Event(); t = threading.Thread(target=go, daemon=True); t.start(); self.addCleanup(lambda: (over.set(), t.join()))

    # ---------- finding ----------
    def test_finding_a_new_version(self):
        self.start(); self.reaches("current"); self.assertTrue(until(lambda: self.hub.asked or self.view()["problem"] == "" and time.localtime().tm_hour == 0 and time.localtime().tm_min < 11, 20)); self.hub.asked.clear()
        v = self.looks("current"); self.assertEqual((v["problem"], v["looked"], v["can"]), ("There is no release on GitHub.", 0, {"install": False, "cancel": False, "close_now": False}))
        path, head = self.hub.asked[-1]; self.assertEqual(path, "/releases/latest/download/update.json"); self.assertEqual((head["User-Agent"], head["Accept-Language"]), ("RookTurn", "*")); self.assertLessEqual(set(head), {"Host", "User-Agent", "Accept", "Accept-Language", "Accept-Encoding", "Connection", "Priority"})
        # not again within an hour, then again, and not again that day once it worked
        now = time.time(); n = len(self.hub.asked); noon = datetime.datetime.now().replace(hour=12, minute=0).timestamp() + 86400; tick = lambda t: (self.tell("tick %f" % t), time.sleep(0.4), len(self.hub.asked) - n)[2]
        self.assertEqual((tick(noon), tick(noon + 1800)), (1, 1)); d = self.release("1.0.1", 101); self.assertEqual((tick(noon + 3700), tick(noon + 7400), tick(noon + 20000)), (2, 2, 2)); v = self.reaches("available")
        self.assertEqual((v["new"], v["date"], v["text"], v["notes"], v["problem"], v["can"]["install"]), ("1.0.1", "2027-01-10", "Update available", d["notes"][:1], "", True)); self.assertEqual(tick(noon + 86400), 3); self.assertGreater(v["looked"], now)
        # what is wrong changes nothing that is known
        known = self.folder / "update.json"; good = known.read_bytes(); told = json.loads(good); text = base64.b64decode(told["signed"]); outer = lambda t, *k: json.dumps({"signed": base64.b64encode(t).decode(), "signatures": [x.sign(t) for x in k]}).encode()
        bad = {"half": good[: len(good) // 2], "much": good + b" " * 70_000, "stranger": outer(text, self.stranger), "changed": json.dumps(dict(told, signed=base64.b64encode(text.replace(b'"build": 101', b'"build": 999')).decode())).encode(), "nobody": outer(text),
               "other app": outer(text.replace(OURS.encode(), b"local.other"), self.main), "format": outer(text.replace(b'"format": 1', b'"format": 2'), self.main), "file": outer(text.replace(b"RookTurn-1.0.1.zip", b"../../x-1.0.1.zip"), self.main), "version": outer(text.replace(b'"version": "1.0.1", "build"', b'"version": "1.0.1/..", "build"'), self.main)}
        for name, body in bad.items(): self.latest(body); self.assertTrue(self.looks("available")["problem"], name); self.assertEqual(known.read_bytes(), good, name)
        for code, head in ((302, {"Location": "http://127.0.0.1:%d/x" % (HUB + 1)}), (302, {"Location": "http://example.invalid/x"}), (500, {}), (200, {"Content-Length": "9999999"})): self.latest(b"x", code, **head); self.assertTrue(self.looks("available")["problem"], (code, head))
        self.latest(good, 302, Location="/moved"); self.hub.files["/moved"] = (200, {}, good); self.assertEqual(self.looks("available")["problem"], "")      # GitHub sends it on, as it does for each file
        self.release("1.0.2", 102, keys=(self.stranger, self.reserve)); self.assertEqual(self.looks("available")["new"], "1.0.2"); self.latest(good); self.assertEqual(self.looks("available")["new"], "1.0.2")      # the reserve key counts, and nothing leads back
        # once it is told not to look, it does not, and says nothing
        (self.data / "config.json").write_text('{"updates": false}'); n = len(self.hub.asked); self.do("look"); self.assertEqual(tick(noon + 9 * 86400), 0); v = self.view(); self.assertEqual((v["on"], v["state"], v["new"], v["notes"], v["can"]["install"]), (False, "current", "", [], False)); self.do("install"); time.sleep(0.3); self.assertEqual(self.here(), "1.0.0")
        # the day and the hour, by the clock on the wall
        at = lambda *t: datetime.datetime(*t, tzinfo=datetime.timezone(datetime.timedelta(hours=1))).timestamp(); due = lambda now, looked, tried=0, late=300: self.tell("due %f %f %f %f" % (now, looked, tried, late)); y = at(2027, 1, 9, 23, 50)
        self.assertEqual([due(at(2027, 1, 10, 0, 4), y), due(at(2027, 1, 10, 0, 6), y), due(at(2027, 1, 10, 23, 0), at(2027, 1, 10, 0, 6)), due(at(2027, 1, 10, 9, 0), y, at(2027, 1, 10, 8, 30)), due(at(2027, 1, 10, 9, 31), y, at(2027, 1, 10, 8, 30))], [False, True, False, False, True])
        self.assertTrue(due(at(2027, 1, 10, 9, 0), at(2027, 3, 1, 9, 0), at(2027, 3, 1, 9, 0)))      # the clock was set back

    # ---------- accepting ----------
    def test_what_is_not_accepted(self):
        self.start(); self.reaches("current"); inside = lambda f, **d: (lambda a: (a / "Contents/Resources/app.json").write_text(json.dumps(dict(json.loads((a / "Contents/Resources/app.json").read_text()), **d)))); n = [100]
        def info(**d):
            def do(a): f = a / "Contents/Info.plist"; f.write_bytes(plistlib.dumps(dict(plistlib.loads(f.read_bytes()), **d)))
            return do
        def broken(a): (a / "Contents/Resources/server.py").write_text("this is not a program")
        def silent(a): shutil.copy("/usr/bin/true", a / "Contents/MacOS/RookTurn")
        def link(x): os.symlink("/etc/hosts", x / "RookTurn.folder/Contents/Resources/link")
        def touched(x): (x / "RookTurn.folder/Contents/Resources/server.py").open("a").write("# more\n")
        cases = {"one byte less": dict(size=-1), "other content": dict(sha256="0" * 64), "id": dict(change=info(CFBundleIdentifier="local.other")), "number": dict(change=info(CFBundleVersion="7")), "app.json": dict(change=inside(0, build=7)), "built by someone": dict(change=inside(0, release=False)), "other data": dict(change=inside(0, data_folder="Other")),
                 "two things": dict(around=lambda x: (x / "more").write_text("x")), "a link": dict(around=link), "changed after signing": dict(around=touched), "no runtime": dict(how=("--options", "0x0")), "server": dict(change=broken), "window": dict(change=silent), "macOS": dict(macos="99.0")}
        for name, case in cases.items():
            n[0] += 1; version = "1.0.%d" % n[0]; d = self.release(version, n[0], **{k: v for k, v in case.items() if k != "size"})
            if "size" in case: self.hub.files["/releases/download/v%s/%s" % (version, d["file"])] = (200, {}, self.hub.files["/releases/download/v%s/%s" % (version, d["file"])][2][:-1])
            if name == "macOS": v = self.looks("by_hand"); self.assertIn("macOS 99.0", v["why"]); self.do("install"); time.sleep(0.3); self.assertEqual(self.view()["state"], "by_hand"); continue
            self.assertEqual(self.looks("available")["new"], version, name); self.do("install"); v = self.reaches("failed", "stopping", "installing"); self.assertEqual(v["state"], "failed", name); self.assertTrue(v["why"], name); self.assertEqual("does not run" in v["why"], name in ("server", "window"), (name, v["why"]))
            self.assertEqual((self.here(), self.board()["build"], [f.name for f in self.folder.iterdir() if f.name not in ("settings.json", "update.json", "started.json")]), ("1.0.0", 100, []), name)
        self.assertFalse(any(v["state"] in ("stopping", "installing") for v in self.views()))      # nobody was stopped for any of these
        # only named, never replaced: built here, or in a folder that may not be changed
        os.chmod(self.apps, 0o555); self.addCleanup(os.chmod, self.apps, 0o755); self.release("1.1.0", 200); self.assertIn("may not change", self.looks("by_hand")["why"]); os.chmod(self.apps, 0o755); self.assertEqual(self.looks("available")["new"], "1.1.0")
        other = Path(self.tmp).parent / (Path(self.tmp).name + "-not-ours"); other.mkdir(); self.addCleanup(shutil.rmtree, other, True); (other / "a").mkdir(); (other / "b").mkdir(); self.assertEqual(self.tell("swap %s|%s" % (other / "a", other / "b")), 18)      # a test's own program refuses everything outside its folder
        os.kill(self.pids()[-1], signal.SIGKILL); self.stop_board(); shutil.rmtree(self.place); self.make(self.place, "1.0.0", 100, release=False); self.start(); v = self.reaches("by_hand"); self.assertIn("built on this Mac", v["why"]); self.do("show"); self.assertTrue(self.said()[-1].endswith("/releases/latest"))

    # ---------- the whole way ----------
    def test_solo_update_returns_to_work(self):
        self.polite()
        self.start()
        pid = self.new("claude")
        self.release("1.0.1", 101)
        self.looks("available")
        self.do("install")
        self.reaches("updated", seconds=60)
        self.assertTrue(until(lambda: self.up(pid), 40))
        self.assertEqual(every()[pid]["turn"], "claude")

    def test_from_one_version_to_the_next_and_back(self):
        self.polite(); self.start(); one, two, rests = self.new("claude", "codex"), self.new("codex", "claude"), self.new("claude", "codex"); post("/api/act/stop", project=rests, on=True); self.assertTrue(until(lambda: every()[rests]["stopped"], 30)); self.release("1.0.1", 101)
        self.looks("available"); self.do("install"); self.reaches("stopping"); self.assertEqual(B.get("/api/state")["update"], {"projects": [one, two]})
        self.assertIn("Click Not now", post("/api/act/stop", project=one, on=False)["error"]); self.assertIn("Click Not now", post("/api/act/reopen", project=one)["error"]); self.assertIn("error", post("/api/restore-all")); self.assertIn("Click Not now", post("/api/act/add-agent", project=one, kind="gemini", director="claude")["error"]); self.assertIn("Click Not now", post("/api/act/refresh", project=two)["error"])
        v = self.reaches("updated", seconds=60); self.assertEqual((v["version"], v["text"], [n["version"] for n in v["notes"]]), ("1.0.1", "Updated to 1.0.1", ["1.0.1"])); self.assertEqual((self.here(), self.board()["build"], len(self.pids())), ("1.0.1", 101, 2))
        self.assertTrue(until(lambda: self.up(one) and self.up(two), 40), every()); self.assertTrue(every()[rests]["stop"]); self.assertEqual(self.open(rests), []); self.assertTrue((self.folder / "board before.db").exists()); self.assertEqual(oct((self.folder / "board before.db").stat().st_mode & 0o777), "0o600"); self.assertIsNone(B.get("/api/state")["update"])
        self.assertEqual(json.loads((self.folder / "app/RookTurn.folder/Contents/Resources/app.json").read_text())["version"], "1.0.0"); self.do("dismiss"); self.assertEqual(self.reaches("current")["notes"], [])
        # the next one does not start: this one comes back by itself, and so do the agents
        self.release("1.0.2", 102, change=lambda a: (a / "Contents/Resources/ends-at-once").touch()); self.do("restart", **{"with": "fresh"}); self.looks("available"); self.do("install"); v = self.reaches("undone", seconds=70)
        self.assertEqual((v["text"], v["version"], self.here(), self.board()["build"]), ("1.0.2 did not start, 1.0.1 is back", "1.0.1", "1.0.1", 101)); self.assertTrue(until(lambda: self.up(one) and self.up(two), 40), every()); self.assertTrue(every()[rests]["stop"])
        self.do("dismiss"); self.reaches("available"); self.do("auto", on=True); time.sleep(1); self.assertEqual(self.view()["state"], "available"); self.assertEqual(self.said()[-1:], [x for x in self.said()[-1:] if "is ready" not in x])      # Autoupdate leaves that one alone

    def test_called_off_refused_and_stuck(self):
        self.start(BOARD_TEST_REFUSE="1"); pid = self.new("claude", "codex"); wake(self.data, pid, "claude"); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] == "working")); self.release("1.0.1", 101); self.looks("available")
        self.do("install"); v = self.reaches("stopping"); self.assertTrue(until(lambda: "Claude in" in self.view()["why"])); v = self.view(); self.assertEqual(v["can"], {"install": False, "cancel": True, "close_now": True}); self.do("cancel"); self.reaches("available"); self.assertTrue(until(lambda: not every()[pid]["stop"] and self.up(pid), 40), every()[pid]); self.polite()
        # one cannot be closed: nothing is exchanged, and it is named
        (self.term / "stubborn-codex").touch(); two = self.new("claude", "codex"); (self.term / "stubborn-codex").unlink(); self.do("install"); v = self.reaches("stuck", seconds=60); self.assertEqual((v["why"].count("Codex in"), "Claude in" in v["why"]), (1, False)); self.assertEqual((v["can"], self.board()["build"]), ({"install": True, "cancel": True, "close_now": False}, 100))
        self.do("cancel"); self.reaches("available"); self.assertTrue(until(lambda: not any(p["stop"] for p in every().values()) and all(a["state"] in ("listening", "working") for p in every().values() for a in p["agents"].values()), 40), every()); self.assertIn("called off", every()[two]["messages"][-1]["body"]); self.do("install"); self.reaches("stuck", seconds=60)
        for x in subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.splitlines():
            if Path(self.tmp).name in x and "fake_terminal.py" in x and "codex" in x: os.kill(int(x.split(None, 1)[0]), signal.SIGKILL)
        self.do("install")
        # macOS says no: nothing changed, and everyone is back
        v = self.reaches("blocked", seconds=60); self.assertIn("did not let RookTurn replace itself", v["why"]); self.assertEqual((self.here(), len(self.pids())), ("1.0.0", 1)); self.assertTrue(until(lambda: self.board() and self.up(pid), 40), every())
        self.do("show"); self.assertTrue(self.said()[-1].rstrip("/").endswith("update/app/RookTurn.folder")); self.assertTrue((self.folder / "app/RookTurn.folder").exists()); self.do("dismiss"); self.reaches("available")

    def test_one_that_closes_late_is_waited_for(self):
        # the corner said that it cannot be closed. Once it has ended the update goes on, and nobody has to click
        self.env["BOARD_CLOSE_WAIT"] = "1,1"; self.polite(); self.start(); (self.term / "stubborn-codex").touch(); pid = self.new("claude", "codex"); (self.term / "stubborn-codex").unlink(); self.release("1.0.1", 101); self.looks("available"); n = len(self.views()); self.do("install"); v = self.reaches("stuck"); self.assertIn("Codex in", v["why"]); time.sleep(3)
        for x in subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.splitlines():
            if Path(self.tmp).name in x and "fake_terminal.py" in x and "codex" in x: os.kill(int(x.split(None, 1)[0]), signal.SIGKILL)
        self.reaches("updated", seconds=60); said = [v["state"] for v in self.views()[n:]]; self.assertEqual(said.count("stuck"), 1, said); self.assertEqual(said[said.index("stuck") + 1:][:1], ["installing"], said); self.assertTrue(until(lambda: self.up(pid), 40), every())

    def test_a_session_that_macos_does_not_show_for_a_moment(self):
        """As on a very busy Mac: from the first look on, for a second and a half, Claude's session is missing from the list."""
        shutil.rmtree(self.place); self.make(self.place, "1.0.0", 100, change=lambda a: (a / "Contents/Resources/terminals.py").open("a").write("""
whole = find
def find(folder, project, procs=None):
    out, f = whole(folder, project, procs), Path(os.environ["BOARD_DATA"]) / "missing"
    if f.exists() and not f.read_text(): f.write_text(str(time.time() + 1.5))
    return [s for s in out if s["agent"] != "claude"] if f.exists() and time.time() < float(f.read_text()) else out
""")); self.polite(); self.start(); pid = self.new("claude", "codex"); self.release("1.0.1", 101); self.looks("available"); (self.data / "missing").touch(); n = len(self.views()); self.do("install"); v = self.reaches("updated", "stuck", seconds=60); self.assertEqual((v["state"], v["why"]), ("updated", "")); self.assertTrue((self.data / "missing").read_text())
        self.assertNotIn("stuck", [v["state"] for v in self.views()[n:]]); self.assertTrue(until(lambda: self.up(pid), 40), every())

    # ---------- Autoupdate ----------
    def test_by_itself_and_at_the_next_opening(self):
        p = self.start(); self.release("1.0.1", 101); self.looks("available"); self.do("auto", on=True); v = self.reaches("ready"); self.assertEqual((v["text"], v["auto"], v["can"]["install"]), ("Restart to update", True, True))
        # The ready view is recorded before the alert, which follows a settings save.
        self.assertTrue(until(lambda: any("is ready" in x for x in self.said()), 5), self.said())
        self.assertEqual([x for x in self.said() if "is ready" in x], ["RookTurn 1.0.1 is ready: Click Restart to update in the lower left corner when it suits you."])
        self.assertEqual((self.here(), len(self.pids())), ("1.0.0", 1)); self.release("1.0.2", 102); self.looks("downloading", "ready"); self.assertEqual(self.reaches("ready")["new"], "1.0.2"); self.assertEqual([f.name for f in self.folder.glob("*.zip")], ["RookTurn-1.0.2.zip"])      # the newer one took its place
        # the board still runs, so somebody may be at work: it asks
        p.kill(); p.wait(); p = self.start(); self.reaches("ready"); self.assertEqual(self.here(), "1.0.0"); self.do("auto", on=False); self.assertEqual(self.reaches("available")["new"], "1.0.2"); self.do("auto", on=True); self.reaches("ready")
        # changed while it waited: not used, and the app opens as it was
        z = next(self.folder.glob("*.zip")); good = z.read_bytes(); z.write_bytes(good[:-1] + b"?"); p.kill(); p.wait(); self.stop_board(); p = self.start(); v = self.reaches("failed"); self.assertIn("damaged", v["why"]); self.assertEqual((self.here(), z.exists()), ("1.0.0", False)); p.kill(); p.wait(); p = self.start(); self.reaches("ready"); self.assertEqual(z.read_bytes(), good)      # it is gone, and was fetched anew
        # nobody is at work: it is put in place before the board starts, once, and without a question
        p.kill(); p.wait(); self.stop_board(); self.start(); self.assertTrue(self.runs(102)); v = self.reaches("updated"); self.assertEqual((v["version"], self.here()), ("1.0.2", "1.0.2")); self.assertEqual(len([x for x in self.said() if "is ready" in x]), 2)

    def test_a_new_version_that_hangs(self):
        self.polite(); self.start(); pid = self.new("claude", "codex"); self.release("1.0.1", 101, change=lambda a: (a / "Contents/Resources/hangs").touch()); self.looks("available"); self.do("install"); self.assertEqual(self.reaches("undone", seconds=70)["version"], "1.0.0"); self.assertTrue(until(lambda: self.up(pid), 40)); self.assertEqual(self.here(), "1.0.0")
        hung = self.pids()[1]; self.assertTrue(until(lambda: not subprocess.run(["/bin/kill", "-0", str(hung)], capture_output=True).returncode == 0))      # the one that hung is gone

    def test_a_slow_version_and_a_download_that_fails(self):
        # The clock is turned on by an hour below. Before midnight that would be the next day, with a look of its own first: for this app it is about noon.
        self.env["TZ"] = "Etc/GMT%+d" % (datetime.datetime.now(datetime.timezone.utc).hour - 12)      # a zone that exists: Python stops at a made-up GMT-0100. In these names + is west
        # its board answers but its window has not said so: nothing is undone
        self.start(); self.release("1.0.1", 101, change=lambda a: (a / "Contents/Resources/mute").touch()); self.looks("available"); self.do("install"); self.assertTrue(self.runs(101)); time.sleep(8); self.assertEqual((self.here(), self.board()["build"], self.view()["state"], len(self.pids())), ("1.0.1", 101, "updated", 2)); self.do("dismiss")
        # with Autoupdate, one that cannot be loaded is tried again after an hour, and a bad one only a day later
        d = self.release("1.0.2", 102); at = "/releases/download/v1.0.2/" + d["file"]; good = self.hub.files.pop(at); self.do("auto", on=True); self.do("look"); self.assertTrue(until(lambda: self.view()["problem"])); v = self.view(); self.assertEqual(v["state"], "available"); n = lambda: len([p for p, _ in self.hub.asked if p == at]); self.assertEqual(n(), 1)
        now = time.time(); late = lambda t: (self.tell("tick %f" % (now + t)), time.sleep(0.5), n())[2]; self.assertEqual(late(1800), 1); self.hub.files[at] = (200, {}, good[2][:-1] + b"?"); late(3700); self.assertTrue(until(lambda: n() == 2)); self.assertTrue(until(lambda: "damaged" in self.view()["problem"])); self.hub.files[at] = good
        self.assertEqual((late(3700), late(7400)), (2, 2)); self.do("auto", on=True); self.reaches("ready"); self.assertEqual(n(), 3)

    def test_a_window_that_dies_while_its_board_runs(self):
        self.polite(); self.start(); pid = self.new("claude", "codex"); self.release("1.0.1", 101, change=lambda a: (a / "Contents/Resources/dies").touch()); self.looks("available"); self.do("install"); self.assertTrue(self.runs(101)); v = self.reaches("undone", seconds=50)
        self.assertEqual((v["version"], self.here(), self.board()["build"]), ("1.0.0", "1.0.0", 100)); self.assertTrue(until(lambda: self.up(pid), 40), every())

    def test_a_waiting_file_that_went_bad(self):
        self.start(); pid = self.new("claude", "codex"); d = self.release("1.0.1", 101); at = "/releases/download/v1.0.1/" + d["file"]; good = self.hub.files[at]; self.looks("available"); self.do("auto", on=True); self.reaches("ready"); z = self.folder / d["file"]
        bad = (200, {}, good[2][:-1] + b"?"); z.write_bytes(bad[2]); self.hub.files[at] = bad; n = len(self.views()); self.do("install"); self.reaches("failed"); self.assertFalse({"stopping", "installing"} & {v["state"] for v in self.views()[n:]}); self.assertEqual((every()[pid]["stop"], z.exists()), (False, False))      # nobody was stopped for it
        self.do("install"); time.sleep(0.2); self.reaches("failed"); self.assertFalse(every()[pid]["stop"]); self.hub.files[at] = good; self.polite(); self.do("install"); self.assertEqual(self.reaches("updated", seconds=60)["version"], "1.0.1"); self.assertTrue(until(lambda: self.up(pid), 40), every())      # and it gets better by itself

    def test_a_look_that_ends_during_an_update(self):
        self.start(); pid = self.new("claude", "codex"); self.release("1.0.1", 101); self.looks("available"); known = (self.folder / "update.json").read_bytes(); at = "/releases/latest/download/update.json"; go = self.hub.held[at] = threading.Event(); self.release("1.0.2", 102); n = len(self.hub.asked); self.do("look"); self.assertTrue(until(lambda: len(self.hub.asked) > n))
        self.do("install"); self.reaches("stopping"); go.set(); time.sleep(1); self.assertEqual((self.view()["new"], self.view()["state"], (self.folder / "update.json").read_bytes()), ("1.0.1", "stopping", known)); self.do("cancel"); self.reaches("available"); self.assertEqual(self.looks("available")["new"], "1.0.2")      # it looks again when nothing is under way
        self.assertTrue(until(lambda: not every()[pid]["stop"]))

    def test_the_power_goes(self):
        # while agents are stopped: they come back at the next opening
        p = self.start(); pid = self.new("claude", "codex"); wake(self.data, pid, "claude"); self.assertTrue(until(lambda: every()[pid]["agents"]["claude"]["state"] == "working")); self.release("1.0.1", 101); self.looks("available"); self.do("install"); self.reaches("stopping"); p.kill(); p.wait(); self.stop_board(); p = self.start(); self.assertTrue(until(lambda: not every()[pid]["stop"], 60), every()[pid]); self.assertTrue(until(lambda: self.up(pid), 60), every()[pid]); self.reaches("available")
        # after the exchange, before anything opened: opening it by hand is enough
        p.kill(); p.wait(); self.stop_board(); (self.folder / "app").mkdir(exist_ok=True); d = json.loads((self.folder / "settings.json").read_text()) if (self.folder / "settings.json").exists() else {}; shutil.rmtree(self.folder / "app"); (self.folder / "app").mkdir(); os.rename(self.place, self.folder / "app/RookTurn.folder"); self.make(self.place, "1.0.1", 101)
        (self.folder / "exchange.json").write_text(json.dumps({"from": "1.0.0", "from_build": 100, "to": "1.0.1", "build": 101, "place": str(self.place)})); db = sqlite3.connect(str(self.data / "board.db")); db.execute("UPDATE projects SET stop=1"); db.execute("INSERT INTO settings(key,value) VALUES('update',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps({"projects": [pid], "with": "fresh", "at": time.time() - 600, "back": False}),)); db.commit(); db.close()
        p = self.start(); self.reaches("updated"); self.assertTrue(until(lambda: not every()[pid]["stop"], 60)); self.assertTrue(until(lambda: self.up(pid), 60))
        # and long after, nothing starts by itself
        self.polite(); p.kill(); p.wait(); post("/api/act/stop", project=pid, on=True); self.assertTrue(until(lambda: every()[pid]["stopped"], 30)); self.stop_board(); db = sqlite3.connect(str(self.data / "board.db")); db.execute("UPDATE settings SET value=? WHERE key='update'", (json.dumps({"projects": [pid], "with": "pick_up", "at": time.time() - 4000, "back": False}),)); db.commit(); db.close()
        self.start(); self.assertTrue(until(lambda: B.get("/api/state")["update"] is None)); time.sleep(1.5); s = every()[pid]; self.assertTrue(s["stop"]); self.assertIn("within an hour", json.dumps(s["messages"])); self.assertEqual(self.open(pid), []); self.assertIsNone(post("/api/act/stop", project=pid, on=False).get("error"))

    # ---------- doors ----------
    def test_only_the_window_gives_these_orders(self):
        self.start(); pid = self.new("claude", "codex"); self.reaches("current")
        for path in ("/api/update", "/api/update/begin", "/api/act/update", "/api/act/begin", "/api/setup/update", "/api/agent/update", "/api/agent/begin"): self.assertIn("error", post(path, project=pid, agent="claude", update="begin", do="install"), path)
        s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(str(self.data / "run/answers.sock"))      # another program at the private socket hears nothing at all
        try: s.sendall(b'{"update": "begin", "once": "x"}\n'); self.assertEqual(s.recv(100), b"")
        except OSError: pass
        s.close(); self.assertFalse(every()[pid]["stop"]); self.assertIsNone(B.get("/api/state")["update"])
        for body in ('"install"', '{"do": 1}', '{"do": "auto", "on": "yes"}', '{"do": "restart", "with": "latest"}', '{"do": "close_now"}', '{"do": "cancel"}', '{"do": "install"}', "[]"): self.tell("update " + body) if body[0] != '"' else None
        v = self.view(); self.assertEqual((v["state"], v["auto"], v["restart"]), ("current", False, "pick_up")); self.assertTrue(until(lambda: self.tell("js typeof state") == "object")); self.assertIsNone(self.tell("js window.told ?? null"))
        # the page hears it, and what it sends arrives
        self.tell("js (window.updateChanged = u => { window.told = u }, 1)"); self.tell("js (window.webkit.messageHandlers.update.postMessage({do: 'restart', with: 'fresh'}), 1)"); self.assertTrue(until(lambda: (self.tell("js window.told ?? null") or {}).get("restart") == "fresh"))


if __name__ == "__main__":
    unittest.main()
