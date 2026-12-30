"""The agents come back after an update, whatever goes wrong on the way, and an update never waits for something that is over."""
import contextlib, io, json, os, shutil, sqlite3, sys, tempfile, threading, time, unittest, unittest.mock as mock
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent)]
from test_board import server

CHOICE = {"kind": "claude", "provider": None, "provider_type": None, "model": None, "effort": None, "label": None}
BACK, NOT_BACK = "Work goes on. The app was updating itself.", "The agents could not be opened again after the update, so work is paused."


def until(what, seconds=40):
    end = time.time() + seconds
    while not what() and time.time() < end: time.sleep(0.02)
    return what()


class Returns(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.S = S = server(self.tmp); self.b = b = S.Board(":memory:"); b.updates.resume = S.resume; self.u = b.updates; self.log = io.StringIO()
        for p in (mock.patch.object(S, "restore", lambda *a, **k: 1), mock.patch.object(S.updates, "TRIES", 1.5, create=True), contextlib.redirect_stderr(self.log)): p.__enter__(); self.addCleanup(p.__exit__, None, None, None)
        self.ids = [self.project(n) for n in ("Harbor", "Orchard")]

    def project(self, name):
        (Path(self.tmp) / name).mkdir()
        with self.b.cond: return self.S.add_project(self.b, str(Path(self.tmp) / name), "Go on", [dict(CHOICE)], 0)
    def stopped(self):
        """As after an update: everything is paused by it, and the new version has just opened."""
        with self.b.cond:
            for pid in self.ids: self.b.stop_work(pid, True, "The owner installs an update of the app.")
            self.b.set_setting("update", json.dumps({"projects": self.ids, "with": "pick_up", "at": time.time(), "back": False}))
    def order(self, what): return self.u.order({"update": what})
    def marker(self):
        with self.b.cond: return self.b.setting("update") or None
    def stops(self):
        with self.b.cond: return [bool(self.b.project(p)["stop"]) for p in self.ids]
    def said(self, text):
        """How often each project was told this."""
        with self.b.cond: return [self.b.one("SELECT count(*) n FROM messages WHERE project=? AND body LIKE ?", p, text + "%")["n"] for p in self.ids]
    def ended(self): return until(lambda: not [t for t in threading.enumerate() if "bring_back" in t.name or "(one)" in t.name or getattr(t, "_target", None) and t._target.__name__ in ("bring_back", "one")], 60)
    @contextlib.contextmanager
    def broken(self, name, when):
        """The database fails here as it does when no more files can be opened, for as long as this lasts."""
        real = getattr(self.b, name)
        def fails(*a, **k):
            if when(*a): raise sqlite3.OperationalError("unable to open database file")
            return real(*a, **k)
        with mock.patch.object(self.b, name, fails): yield
    def dead(self):
        """Harbor could not be opened, and neither that nor the end of the update could be written down. Orchard is back."""
        self.stopped(); real = self.u.resume
        def resume(b, pid, *a, **k):
            if pid == self.ids[0]: raise self.S.BoardError("The project folder is gone.")
            return real(b, pid, *a, **k)
        with mock.patch.object(self.u, "resume", resume), self.broken("say", lambda pid, sender, body, *a: body.startswith(NOT_BACK)), self.broken("set_setting", lambda key, value: key == "update" and '"at"' not in value or key == "update" and json.loads(value)["projects"] != self.ids):
            self.assertTrue(self.order("started")["ok"]); self.assertTrue(self.ended())
        self.assertTrue(json.loads(self.marker())["back"]); self.assertEqual((self.stops(), self.said(NOT_BACK)), ([True, False], [0, 0]))

    # ---------- errors on the way back ----------
    def test_an_error_while_it_is_said_is_tried_again(self):
        self.stopped(); fails = [1]
        with self.broken("say", lambda pid, sender, body, *a: pid == self.ids[0] and body == BACK and fails and fails.pop()):
            self.order("started"); self.assertTrue(self.ended())
        self.assertEqual((self.stops(), self.said(BACK), self.marker()), ([False, False], [1, 1], None))

    def test_an_error_that_stays_is_logged_and_holds_up_nobody(self):
        self.stopped()
        with self.broken("say", lambda pid, *a: pid == self.ids[0]):
            self.order("started"); self.assertTrue(self.ended())
        self.assertEqual((self.stops(), self.said(BACK), self.marker()), ([True, False], [0, 1], None))      # paused as a whole, so Resume work does all of it
        self.assertIn("Project %d could not be told that work stays paused after an update: OperationalError" % self.ids[0], self.log.getvalue())
        with self.b.cond: self.S.resume(self.b, self.ids[0])
        self.assertEqual(self.stops(), [False, False])

    def test_any_other_error_is_told_in_plain_words(self):
        self.stopped()
        with mock.patch.object(self.S, "restore", mock.Mock(side_effect=KeyError("window"))): self.order("started"); self.assertTrue(self.ended())
        self.assertEqual((self.stops(), self.said(NOT_BACK + " Resume work to open them."), self.marker()), ([True, True], [1, 1], None)); self.assertEqual(self.log.getvalue().count("KeyError"), 2)

    def test_the_last_step_fails(self):
        self.stopped()
        with self.broken("set_setting", lambda key, value: key == "update" and value == ""): self.order("started"); self.assertTrue(self.ended())
        self.assertIsNotNone(self.marker()); self.u.tick(); self.assertEqual((self.marker(), self.stops(), self.said(NOT_BACK)), (None, [False, False], [0, 0]))

    # ---------- a marker nobody works on ----------
    def test_a_dead_marker_is_cleared_by_the_clock(self):
        self.dead(); self.u.tick(); self.u.tick(); self.assertEqual((self.marker(), self.stops(), self.said(NOT_BACK)), (None, [True, False], [1, 0]))

    def test_a_dead_marker_is_cleared_by_the_next_update(self):
        self.dead(); r = self.order("begin"); self.assertTrue(r["ok"], r); self.assertEqual(self.said(NOT_BACK), [1, 0]); self.assertFalse(json.loads(self.marker())["back"])

    def test_what_the_owner_did_since_is_left_alone(self):
        self.dead()
        with self.b.cond: self.b.stop_work(self.ids[0], False); self.b.stop_work(self.ids[0], True)
        self.u.tick(); self.assertEqual((self.marker(), self.stops(), self.said(NOT_BACK)), (None, [True, False], [0, 0]))

    def test_clearing_that_fails_is_tried_again_and_said_once(self):
        self.dead()
        with self.broken("set_setting", lambda *a: True): self.u.tick(); self.u.tick()
        self.assertEqual((self.said(NOT_BACK), self.log.getvalue().count("could not be cleared")), ([0, 0], 1)); self.u.tick(); self.assertEqual((self.marker(), self.said(NOT_BACK)), (None, [1, 0]))

    def test_one_of_an_earlier_run_waits_for_the_window(self):
        """The Mac went down while the agents came back. The next opening brings them back, so the clock must not be faster."""
        self.stopped()
        with self.b.cond: self.b.set_setting("update", json.dumps(dict(json.loads(self.marker()), back=True)))
        self.u.tick(); self.assertIsNotNone(self.marker()); self.assertEqual(self.said(NOT_BACK), [0, 0]); self.order("started"); self.assertTrue(self.ended()); self.assertEqual((self.marker(), self.stops(), self.said(BACK)), (None, [False, False], [1, 1]))

    @contextlib.contextmanager
    def asked(self, name):
        """macOS holds whoever opens this project's folder."""
        go, real = threading.Event(), os.scandir
        def slow(path): return (str(path) == str(Path(self.tmp) / name) and go.wait(120), real(path))[1]
        with mock.patch.object(self.S.os, "scandir", slow):
            try: yield go
            finally: go.set(); self.ended()

    def waits(self):
        """Harbor is back, and that is written down, too: a moment lies between the two. Only Orchard is still on its way, at its folder."""
        self.assertTrue(until(lambda: self.stops() == [False, True] and json.loads(self.marker())["projects"] == self.ids[1:] and str(Path(self.tmp) / "Orchard") in self.b.folders))

    def test_a_return_that_still_waits_is_left_alone(self):
        self.stopped()
        with self.asked("Orchard") as go:
            self.order("started"); self.waits(); late = mock.patch.object(self.S.updates, "KEEP", 0.5); late.start(); self.addCleanup(late.stop); time.sleep(1); self.u.tick(); self.assertTrue(self.order("begin")["wait"]); self.assertTrue(self.order("started")["ok"]); self.u.tick()      # started: the window was closed and opened again
            self.assertEqual((json.loads(self.marker())["projects"], self.said(NOT_BACK), self.said("The app was not back")), (self.ids[1:], [0, 0], [0, 0])); go.set(); self.assertTrue(self.ended())
        self.assertEqual((self.marker(), self.stops(), self.said(BACK)), (None, [False, False], [1, 1]))

    def test_a_project_taken_off_the_board_holds_up_nothing(self):
        self.stopped()
        with self.asked("Orchard") as go:
            self.order("started"); self.waits()
            with self.b.cond: self.b.run("UPDATE projects SET archived=1 WHERE id=?", self.ids[1])
            r = self.order("begin"); self.assertTrue(r["ok"], r); mine = self.marker(); go.set(); self.assertTrue(self.ended())
        self.assertEqual(self.marker(), mine)      # the late one does not touch the new update

    # ---------- what the window says ----------
    def test_it_names_the_project_and_the_reason(self):
        one, two = self.ids; why = lambda: (lambda r: r["error"] if r.get("wait") else r)(self.order("begin"))
        with self.b.cond: self.b.closing.add(two)
        self.assertEqual(why(), "Orchard is being removed from the board."); self.b.closing.clear()
        with self.b.cond: self.b.run("UPDATE projects SET stop=1, refresh=1 WHERE id=?", two)
        self.assertEqual(why(), "The agents in Orchard are being refreshed.")
        with self.b.cond: self.b.run("UPDATE projects SET stop=0, refresh=0 WHERE id=?", two)
        self.stopped()
        with self.asked("Orchard") as go:
            self.order("started"); self.waits(); look = self.b.folders[str(Path(self.tmp) / "Orchard")]
            with self.b.cond: look["since"] = time.time(); self.assertEqual(why(), "The agents in Orchard are coming back after an update.")      # counted from now, however long Harbor took
            asks = "Orchard is waiting for its folder: if macOS asks on your screen whether the app may use it, click Allow."; self.assertTrue(until(lambda: why() == asks), why())
            with self.b.cond: self.b.closing.add(one)
            self.assertEqual(why(), asks); self.b.closing.clear()      # the one that needs the owner comes first
            go.set(); self.assertTrue(self.ended())
        self.assertTrue(self.order("begin")["ok"])

    def test_the_second_project_is_the_busy_one(self):
        self.stopped()
        with self.asked("Orchard"):
            self.order("started"); self.waits(); r = self.order("begin"); self.assertTrue(r["wait"]); self.assertIn("Orchard", r["error"]); self.assertNotIn("Harbor", r["error"])


if __name__ == "__main__":
    unittest.main()
