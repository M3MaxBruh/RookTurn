"""How much is left of each plan: read from stand-ins for the makers' tools, never from the real ones."""
import atexit, contextlib, io, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest
import unittest.mock as mock
from datetime import datetime, timezone
from pathlib import Path
sys.path[:0] = [os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parent.parent / "src"), str(Path(__file__).resolve().parent)]
sys.dont_write_bytecode = True
OWN = tempfile.mkdtemp(); atexit.register(shutil.rmtree, OWN, True)
for k in [k for k in os.environ if k.startswith("BOARD_") and k != "BOARD_APP"]: del os.environ[k]
os.environ.update(BOARD_DATA=OWN + "/data", BOARD_HOME=OWN + "/home", HOME=OWN + "/home"); os.makedirs(OWN + "/data"); os.makedirs(OWN + "/home/.local/bin")
import openrouter, shell, usage as U
import server as S
MAIL, ENV, HOUR, DAY = "robin@example.com", {"BOARD_HOME": OWN + "/home"}, 3600, 86400
at = lambda text: datetime.fromisoformat(text).timestamp()
NOW = at("2026-12-22T18:00:00-06:00")
CLAUDE = """You are using your plan of %s

Current session: 3%% used · 42m of 5h · resets Dec 22 at 8:30pm (America/Chicago)
Current week (all models): 32%% used · day 6 of 7 · resets Dec 24 at 4am (America/Chicago)
Current week (Large 5): 25.5%% used · resets Dec 24 at 4am (America/Chicago)
""" % MAIL
def limits(*w, id="codex"): return {"limitId": id, "planType": MAIL, **dict(zip(("primary", "secondary"), [x and {"usedPercent": x[0], "windowDurationMins": x[1], "resetsAt": x[2]} for x in w]))}
def bucket(left, window, resets="2026-12-24T10:00:00Z"): return {"id": MAIL, "name": MAIL, "window": window, "remaining_fraction": left, "reset_time": resets}
def gemini(*buckets, name="Gemini models"): return json.dumps({"response": MAIL, "command": {"name": "usage", "data": {"description": MAIL, "groups": [{"name": name, "description": MAIL, "buckets": list(buckets)}]}}})

class Board:
    """What usage.py needs of a board."""
    def __init__(self): self.cond, self.kept, self.there, self.working = threading.Condition(), {}, set(), set()
    def setting(self, k): return self.kept.get(k)
    def set_setting(self, k, v): self.kept[k] = v
    def plans_in_use(self): return set(self.there), set(self.working)

class Usage(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True); self.bin = Path(OWN, "home/.local/bin"); self.err = io.StringIO(); c = contextlib.redirect_stderr(self.err); c.__enter__(); self.addCleanup(c.__exit__, None, None, None)
        self.addCleanup(lambda: [f.unlink() for f in self.bin.iterdir()])
    def tool(self, name, script): f = self.bin / name; f.write_text("#!/bin/sh\necho \"$PWD|$*\" >> '%s/log'\n%s\n" % (self.tmp, script)); f.chmod(0o755)
    def prints(self, name, text, code=0): (self.tmp / name).write_text(text); self.tool(name, "[ \"$1\" = auth ] && exit 0\ncat '%s/%s'; echo %s >&2; exit %d" % (self.tmp, name, MAIL, code))
    def codex(self, reply, hello='{"id":1,"result":{}}'):
        (self.tmp / "reply").write_text(json.dumps(reply)); self.tool("codex", "read a; echo \"$a\" >> '%s/said'; echo 'not json'; echo '{\"method\":\"x\"}'; echo '%s'; read b; read c; echo \"$b\" >> '%s/said'; echo \"$c\" >> '%s/said'; cat '%s/reply'; echo; exec /bin/sleep 60" % (self.tmp, hello, self.tmp, self.tmp, self.tmp))
    def read(self, kind): return U.READERS[kind]({"gemini": "agy"}.get(kind, kind), ENV, str(self.tmp), lambda: NOW)
    def fails(self, kind, state, words):
        with self.assertRaises(U.Unread) as e: self.read(kind)
        self.assertEqual((e.exception.state, e.exception.why), (state, words)); self.assertNotIn(MAIL, e.exception.why)
    def usage(self, **more):
        self.b, self.t = Board(), NOW; status = more.pop("status", dict.fromkeys(("claude", "codex", "gemini", "grok"), "ready"))
        return U.Usage(self.b, lambda: {}, self.tmp / "folder", mock.Mock(status=status), None, env=ENV, now=lambda: self.t, **more)
    def go(self, u):
        for t in u.tick(): t.join(20)
    def shown(self, kind, *windows, **more): return U.view(kind, dict({"windows": list(windows), "read": NOW}, **more), NOW)

    # ---------- Claude
    def test_claude(self):
        self.prints("claude", CLAUDE); w = self.read("claude"); self.assertEqual([(x["id"], x["label"], x["left"], x["length"]) for x in w], [("session", "5 hours", 97, 5 * HOUR), ("weekly", "Weekly", 68, 7 * DAY), ("model", "Weekly, Large 5", 74.5, 7 * DAY)])
        self.assertEqual([x["resets"] for x in w], [at("2026-12-22T20:30:00-06:00")] + [at("2026-12-24T04:00:00-06:00")] * 2); self.assertNotIn(MAIL, json.dumps(w))
        self.assertEqual((self.tmp / "log").read_text(), "%s|-p /usage --no-session-persistence --strict-mcp-config --setting-sources \n" % os.path.realpath(self.tmp))
        self.assertEqual(U.claude_windows("Current session: 0% used", NOW), [U.window("session", "5 hours", 0, None, 5 * HOUR)]); self.assertEqual(U.claude_windows("Current week (Large only): 5% used", NOW)[0]["label"], "Weekly, Large"); self.assertEqual(U.claude_windows("Current week (%s): 5%% used" % MAIL, NOW), [])

    def test_when_claude_says_a_limit_is_reset(self):
        for text, now, then in (("Jan 2 at 12am (America/Chicago)", "2026-12-28T12:00:00-06:00", "2027-01-02T00:00:00-06:00"), ("Dec 31 at 12pm (UTC)", "2027-01-01T01:00:00+00:00", "2026-12-31T12:00:00+00:00"), ("1am (UTC)", "2026-12-22T22:00:00+00:00", "2026-12-23T01:00:00+00:00"),
                                ("11pm (UTC)", "2026-12-22T22:00:00+00:00", "2026-12-22T23:00:00+00:00"), ("Dec 24, 4:05am (UTC)", "2026-12-22T22:00:00+00:00", "2026-12-24T04:05:00+00:00"), ("Feb 29 at 1pm (UTC)", "2028-02-27T00:00:00+00:00", "2028-02-29T13:00:00+00:00")):
            self.assertEqual(U.reset_time(text, at(now)), at(then), text)
        for bad in ("", "soon", "Dec 24 at 13pm (UTC)", "Dec 24 at 0am (UTC)", "Dec 24 at 4:75am (UTC)", "Foo 24 at 4am (UTC)", "Dec 24 at 4am (Nowhere/None)", "Dec 24 at 4am (../../etc/passwd)", "Dec 40 at 4am (UTC)"): self.assertIsNone(U.reset_time(bad, NOW), bad)

    def test_claude_without_numbers(self):
        self.fails("claude", "unavailable", "Claude is not installed on this Mac."); self.prints("claude", "This week you get %s of everything" % MAIL); self.fails("claude", "unavailable", "Claude's answer was not understood."); self.prints("claude", MAIL, 3); self.fails("claude", "unavailable", "Claude could not say how much is left.")
        self.tool("claude", "[ \"$1 $2\" = 'auth status' ] && exit 1\necho 'Total cost: $0.00 for %s'" % MAIL); self.fails("claude", "signed_out", "Claude is signed out.")

    # ---------- Codex
    def test_codex(self):
        week, session = (54, 10080, NOW + 3 * DAY), (12.5, 300, NOW + HOUR)
        for order in ((week, session), (session, week), (week, None)):      # the weekly limit is known by its length, not by its place
            self.codex({"id": 2, "result": {"rateLimits": limits((99, 10080, NOW), id="other"), "rateLimitsByLimitId": {"codex": limits(*order)}}}); w = self.read("codex"); self.assertEqual({x["id"]: x["left"] for x in w}, {"weekly": 46, "session": 87.5} if None not in order else {"weekly": 46}); self.assertNotIn(MAIL, json.dumps(w))
        said = [json.loads(x) for x in (self.tmp / "said").read_text().splitlines()][:3]; self.assertEqual([x["method"] for x in said], ["initialize", "initialized", "account/rateLimits/read"]); self.assertIn("|app-server\n", (self.tmp / "log").read_text())
        self.assertEqual(U.codex_windows({"result": {"rateLimits": limits((10, 1440, None), id=None)}})[0], U.window("other", "24 hours", 10, None, DAY)); self.assertEqual(U.of_length(5, None, None)["label"], "Usage"); self.assertEqual(U.of_length(5, 60, None)["label"], "1 minute")

    def test_codex_without_numbers(self):
        no = "Codex could not say how much is left."; self.fails("codex", "unavailable", "Codex is not installed on this Mac."); self.tool("codex", "exit 0"); self.fails("codex", "unavailable", no); self.codex({}, '{"id":1,"error":{"message":"%s"}}' % MAIL); self.fails("codex", "unavailable", no)
        self.codex({"id": 2, "error": {"message": "ChatGPT authentication required for %s" % MAIL}}); self.fails("codex", "signed_out", "Codex is signed out."); self.codex({"id": 2, "error": MAIL}); self.fails("codex", "unavailable", no)
        for bad in (None, [], {}, {"rateLimits": None}, {"rateLimits": limits((1, 2, 3), id="other")}, {"rateLimits": limits(("9", 300, 1))}, {"rateLimits": limits((True, 300, 1))}, {"rateLimitsByLimitId": []}):
            with self.assertRaises(U.Unread) as e: U.codex_windows({"id": 2, "result": bad})
            self.assertEqual(e.exception.why, "Codex's answer was not understood.")
        with mock.patch.object(U, "MOST", 1000): self.tool("codex", "read a; yes '{}'"); self.fails("codex", "unavailable", no)      # it never stops talking

    # ---------- Gemini
    def test_gemini(self):
        for how in ("5h", "5h0m0s", "300m"): self.prints("agy", gemini(bucket(0.25, "weekly"), bucket(1, how, None))); self.assertEqual([(x["id"], x["left"], x["resets"], x["length"]) for x in self.read("gemini")], [("weekly", 25, at("2026-12-24T10:00:00+00:00"), 7 * DAY), ("session", 100, None, 5 * HOUR)])
        self.assertIn("|usage --json\n", (self.tmp / "log").read_text()); self.assertEqual(U.gemini_windows(gemini(bucket(0.5, "168h", "2026-12-24T10:00:00.123Z")))[0]["id"], "weekly"); self.assertEqual(U.gemini_windows(gemini(bucket(0.5, MAIL)))[0]["label"], "Usage")      # its own words never get out
        for bad in ("", "Usage: 5%", "[]", "{}", gemini(), gemini(bucket(1.5, "5h")), gemini(bucket("1", "5h")), gemini(bucket(True, "5h")), gemini({"window": "5h"}), json.dumps({"command": {"data": {"groups": []}}}), json.dumps({"command": None})): self.prints("agy", bad); self.fails("gemini", "unavailable", "Gemini's answer was not understood.")
        self.prints("agy", MAIL, 1); self.fails("gemini", "unavailable", "Gemini could not say how much is left."); (self.bin / "agy").unlink(); self.fails("gemini", "unavailable", "Gemini is not installed on this Mac.")

    # ---------- a tool that hangs
    def test_a_tool_that_hangs_is_ended_with_everything_it_started(self):
        for name in ("claude", "codex", "agy"): self.tool(name, "/bin/sleep 60 & echo $! >> '%s/pids'; echo $$ >> '%s/pids'; wait" % (self.tmp, self.tmp))
        with mock.patch.object(U, "LONGEST", 1.5):
            for kind, name in (("claude", "Claude"), ("codex", "Codex"), ("gemini", "Gemini")): t = time.time(); self.fails(kind, "unavailable", name + " did not answer in time."); self.assertLess(time.time() - t, 12)
        self.codex({"id": 2, "result": {"rateLimits": limits((1, 300, NOW))}}); self.tool("codex", (self.bin / "codex").read_text().split("\n", 2)[2].replace("exec /bin/sleep 60", "echo $$ >> '%s/pids'; exec /bin/sleep 60" % self.tmp).replace("read a;", "echo $$ >> '%s/pids'; read a;" % self.tmp)); self.assertTrue(self.read("codex"))      # and so is one that answered
        pids = (self.tmp / "pids").read_text().split(); self.assertGreaterEqual(len(pids), 7); left = lambda: subprocess.run(["/bin/ps", "-o", "pid=", "-p", ",".join(pids)], capture_output=True, text=True).stdout.split(); end = time.time() + 5
        while left() and time.time() < end: time.sleep(0.05)
        self.assertEqual(left(), [])

    # ---------- the rules
    def test_color_goes_by_pace(self):
        for used, days, color in ((0, 7, "green"), (50, 3.5, "green"), (55, 3.5, "green"), (56, 3.5, "yellow"), (72, 3.5, "yellow"), (73, 3.5, "red"), (80, 1, "green"), (40, 6, "yellow"), (100, 0.01, "red"), (0, 9, "green")):
            self.assertEqual(U.level(U.window("weekly", "", used, NOW + days * DAY, 7 * DAY), NOW), color, (used, days))
        self.assertIsNone(U.level(U.window("weekly", "", 10, None, 7 * DAY), NOW)); self.assertEqual(U.level(U.window("weekly", "", 100, None, 7 * DAY), NOW), "red"); self.assertIsNone(U.level(U.window("weekly", "", 100, NOW, 7 * DAY), NOW))      # after the reset, 0% is no longer true
        self.assertEqual([U.percent(x) for x in (0, 0.4, 1, 57.5, 99.4, 100)], ["0%", "<1%", "1%", "58%", "99%", "100%"]); self.assertEqual([U.dollars(x) for x in (0, 0.004, 4.25, 1234.5)], ["$0.00", "<$0.01", "$4.25", "$1,234.50"])

    def test_which_limit_the_card_shows(self):
        week, session, one = U.window("weekly", "Weekly", 42, NOW + 4 * DAY, 7 * DAY), U.window("session", "5 hours", 10, NOW + HOUR, 5 * HOUR), U.window("model", "Weekly, Large", 100, NOW + 4 * DAY, 7 * DAY); out = dict(session, left=0.0)
        x = self.shown("claude", session, week, one); self.assertEqual((x["state"], x["text"], x["left"], x["level"], x["window"], x["resets"], x["why"]), ("ok", "58%", 58, "green", "weekly", NOW + 4 * DAY, "")); self.assertEqual([(r["id"], r["text"], r["level"]) for r in x["windows"]], [("session", "90%", "green"), ("weekly", "58%", "green"), ("model", "0%", "red")])
        x = self.shown("claude", out, week); self.assertEqual((x["text"], x["level"], x["window"], x["resets"]), ("0%", "red", "session", NOW + HOUR)); x = self.shown("claude", dict(out, resets=NOW - 1), week); self.assertEqual((x["state"], x["text"], x["windows"][0]["left"]), ("ok", "58%", None))      # after its reset the week counts again
        x = self.shown("claude", session); self.assertEqual((x["text"], x["window"]), ("90%", "session")); x = self.shown("claude", one); self.assertEqual((x["state"], x["text"], x["level"]), ("unavailable", "", None)); self.assertEqual(len(x["windows"]), 1)

    def test_grey_when_it_is_no_longer_current(self):
        week = U.window("weekly", "Weekly", 42, NOW + 4 * DAY, 7 * DAY)
        for kind, age, state in (("claude", 599, "ok"), ("claude", 600, "old"), ("gemini", 1199, "ok"), ("gemini", 1200, "old")): x = U.view(kind, {"windows": [week], "read": NOW - age}, NOW); self.assertEqual((x["state"], x["text"], x["level"]), (state, "58%", "green" if state == "ok" else None), age); self.assertTrue(state == "ok" or x["windows"][0]["level"] is None and x["why"])
        x = self.shown("codex", week, state="unavailable", why="Codex did not answer in time."); self.assertEqual((x["state"], x["text"], x["level"], x["why"]), ("old", "58%", None, "Codex did not answer in time.")); x = self.shown("codex", dict(week, resets=NOW)); self.assertEqual((x["state"], x["text"], x["left"], x["why"]), ("old", "", None, U.RESET))
        self.assertEqual(U.view("claude", None, NOW)["state"], "waiting"); self.assertEqual(U.view("claude", {"state": "unavailable", "why": "No."}, NOW)["why"], "No.")

    def test_openrouter(self):
        m = openrouter.allowance({"limit": 5, "limit_remaining": 4.25, "limit_reset": "monthly", "usage_daily": 0.38, "free_model_daily_requests": {"used": 45, "limit": 1000, "remaining": 955}}); go = lambda id="openrouter", status="ready", read=NOW, **k: U.money(id, status, "Ready" if status == "ready" else "No", dict(m, **k), read, NOW); pick = lambda x: (x["state"], x["text"], x["level"], x["unit"])
        self.assertEqual(pick(go()), ("ok", "$4.25", None, "dollars")); self.assertEqual(pick(go(left=0.49))[2], "yellow"); self.assertEqual(pick(go(left=0.5))[2], None); self.assertEqual(pick(go(left=0)), ("ok", "$0.00", "red", "dollars")); x = go(limit=None, left=None); self.assertEqual(pick(x) + (x["left"], x["spent_today"]), ("ok", "$0.38 today", None, "dollars", None, 0.38))
        self.assertEqual(pick(go("openrouter_free")), ("ok", "955 requests", None, "requests")); self.assertEqual(pick(go("openrouter_free", free={"limit": 50, "left": 1})), ("ok", "1 request", "yellow", "requests")); self.assertEqual(pick(go("openrouter_free", free={"limit": 50, "left": 0}))[2], "red"); self.assertEqual(go("openrouter_free", free=None)["state"], "unavailable")
        self.assertEqual(pick(go(status="offline")), ("old", "$4.25", None, "dollars")); self.assertEqual(go(read=NOW - 600)["state"], "old"); self.assertEqual([U.money("openrouter", s, "No", {}, 0.0, NOW)["state"] for s in ("none", "refused", "checking", "offline")], ["signed_out", "signed_out", "waiting", "unavailable"])

    # ---------- when it is asked
    def test_asked_only_while_an_agent_is_open_and_never_twice_at_once(self):
        u = self.usage(); asked = []; hold = threading.Event(); self.addCleanup(hold.set)
        def slow(*a): asked.append(1); self.assertTrue(self.b.cond.acquire(timeout=5)); self.b.cond.release(); hold.wait(10); return [U.window("weekly", "Weekly", 42, self.t + DAY, 7 * DAY)]      # the board is free meanwhile
        with mock.patch.dict(U.READERS, claude=slow):
            self.go(u); self.assertEqual(asked, []); self.b.there = {"claude"}; first = u.tick(); self.assertEqual(len(first), 1); self.assertEqual(u.tick(), []); self.t += 9999; self.assertEqual(u.tick(), []); hold.set(); first[0].join(5)
            self.assertEqual((asked, u.snapshot()["sources"]["claude"]["state"]), ([1], "ok")); self.go(u); self.t += 299; self.go(u); self.assertEqual(len(asked), 1); self.t += 1; self.go(u); self.assertEqual(len(asked), 2); self.b.there = set(); self.t += 9999; self.go(u); self.assertEqual(len(asked), 2)
            self.b.there = {"claude"}; self.t -= 90000; self.go(u); self.assertEqual(len(asked), 3)      # the Mac's clock was set back

    def test_tries_again_soon_and_then_less_often_and_once_after_a_reset(self):
        u = self.usage(); asked = []; self.b.there = {"codex"}; answer = [U.Unread("unavailable", "No.")]
        def reader(*a):
            asked.append(self.t)
            if isinstance(answer[0], Exception): raise answer[0]
            return answer[0]
        with mock.patch.dict(U.READERS, codex=reader):
            for _ in range(180): self.go(u); self.t += 5
            self.assertEqual([b - a for a, b in zip(asked, asked[1:])], [60, 60, 60, 300, 300]); answer[0] = [U.window("weekly", "Weekly", 1, self.t + 400, 7 * DAY)]; self.t += 300; self.go(u); start, asked[:] = self.t, []      # it is reset in 100 seconds
            for _ in range(60): self.t += 5; self.go(u)
            self.assertEqual([x - start for x in asked], [100]); self.assertEqual(u.snapshot()["sources"]["codex"]["why"], U.RESET)      # once, although it still names the old reset
            answer[0] = ValueError(MAIL); self.t += 300; self.go(u); self.assertEqual(u.snapshot()["sources"]["codex"]["windows"][0]["id"], "weekly"); self.assertNotIn(MAIL, self.err.getvalue() + json.dumps(u.snapshot())); self.assertIn("ValueError", self.err.getvalue())

    def test_gemini_only_after_it_worked(self):
        u = self.usage(); asked = []; self.b.there = {"gemini"}
        with mock.patch.dict(U.READERS, gemini=lambda *a: asked.append(self.t) or [U.window("weekly", "Weekly", 42, self.t + DAY, 7 * DAY)]):
            for _ in range(50): self.t += 5; self.go(u)
            self.b.working = {"gemini"}; self.go(u); self.b.working = set(); self.go(u); self.assertEqual(asked, []); self.b.working = {"gemini"}; self.go(u); self.t += 5; self.go(u); self.assertEqual(len(asked), 1); start = self.t
            for _ in range(200): self.t += 5; self.go(u)
            self.assertEqual([x - start for x in asked], [0, 900]); self.b.working = set(); self.go(u)
            for _ in range(400): self.t += 5; self.go(u)
            self.assertEqual(len(asked), 3)      # what it did after the last reading is counted once, and then it is left alone

    def test_signed_out_and_switched_off(self):
        status = dict.fromkeys(("claude", "codex", "gemini", "grok"), "ready"); seen = []; u = self.usage(status=status, on_change=lambda: seen.append(1)); self.b.there = {"claude"}; asked = []; self.prints("claude", CLAUDE)
        with mock.patch.dict(U.READERS, claude=lambda *a: asked.append(1) or U.read_claude(*a)):
            self.go(u); self.assertEqual(u.snapshot()["sources"]["claude"]["text"], "68%"); self.assertTrue(seen); self.assertNotIn(MAIL, json.dumps(u.snapshot())); n = len(seen); self.go(u); self.assertEqual(len(seen), n)      # the page is told only of changes
            status["claude"] = "signed_out"; self.go(u); x = u.snapshot()["sources"]["claude"]; self.assertEqual((x["state"], x["windows"], x["why"]), ("signed_out", [], "Claude is signed out.")); status["claude"] = "missing"; self.t += 9999; self.go(u); self.assertEqual(len(asked), 1); status["claude"] = "ready"; self.assertEqual(u.snapshot()["sources"]["claude"]["state"], "waiting")
            u.switch(False); self.assertEqual(u.snapshot(), {"on": False, "sources": {}}); self.go(u); self.assertEqual(len(asked), 1); self.assertFalse(U.Usage(self.b, lambda: {}, self.tmp).on); u.switch(True); self.go(u); self.assertEqual((len(asked), u.snapshot()["sources"]["claude"]["text"]), (2, "68%"))
        hold = threading.Event()
        with mock.patch.dict(U.READERS, claude=lambda *a: hold.wait(10) and [U.window("weekly", "Weekly", 1, None, None)]): self.t += 9999; t = u.tick(); u.switch(False); hold.set(); t[0].join(5); self.assertEqual(u.readings, {}); u.switch(True); self.assertEqual(u.snapshot()["sources"]["claude"]["state"], "waiting")      # off counts also for a reading that was under way

    # ---------- the board's side
    def test_which_plans_are_in_use(self):
        b = S.Board(":memory:"); b.cond.acquire(); self.addCleanup(b.cond.release); pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('Harbor','/tmp','',1,'working','claude')"); b.router = mock.Mock(find=lambda m: {"free": True} if m == "example/gift" else None)
        for kind, model in (("claude", None), ("codex", None), ("gemini", None), ("openrouter", "example/large"), ("openrouter", "example/small:free"), ("openrouter", "example/gift"), ("local", "example")): b.enroll(pid, {"kind": kind, "provider": None, "provider_type": None, "model": model, "effort": None, "label": None})
        self.assertEqual([b.usage_of(a) for a in b.team(pid)], ["claude", "codex", "gemini", "openrouter", "openrouter_free", "openrouter_free", None]); self.assertEqual(b.plans_in_use(), (set(), set())); open_ = lambda *who: mock.patch.object(b, "connected", lambda p, a: a in who)
        with open_("claude", "codex"):
            b.facts(pid, "codex")["waiting"] = 1; self.assertEqual(b.plans_in_use(), ({"claude", "codex"}, {"claude"})); b.run("UPDATE projects SET stop=1"); self.assertEqual(b.plans_in_use(), (set(), set())); b.run("UPDATE projects SET stop=0, archived=1"); self.assertEqual(b.plans_in_use(), (set(), set()))

if __name__ == "__main__": unittest.main()
