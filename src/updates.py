"""Stops the work before an update of the app and starts it again afterwards.

The Mac window finds, checks and puts in place the new version (Updates.swift). It alone gives the orders here, over the private
socket that also takes the answers to approvals. What was stopped is written down in the board, so that it comes back even if the
Mac goes down in between.
"""
import json
import os
import sqlite3
import sys
import threading
import time

KEEP = float(os.environ.get("BOARD_UPDATE_KEEP", "3600"))      # seconds after the last sign of the update in which the agents still come back by themselves
TRIES = 40        # seconds in which one project's return is tried again after an error
STOPS = "An update is stopping the agents. Click Not now in the corner to call it off."
SAID = "The owner installs an update of the app. Each agent finishes its current To Do, then closes, and comes back afterwards."
OVER = "Work goes on. The app was updating itself."
OFF = "Work goes on. The update was called off."
LATE = "The app was not back within an hour after an update stopped the agents, so work is paused. Resume work to open them."
FAILED = "The agents could not be opened again after the update, so work is paused. %s"
REFRESHED, REMOVED = "The agents in %s are being refreshed.", "%s is being removed from the board."      # why an update has to wait, for the owner
RETURNING = "The agents in %s are coming back after an update."
ASKS = "%s is waiting for its folder: if macOS asks on your screen whether the app may use it, click Allow."


def log(what, e):
    print("%s: %s: %s" % (what, type(e).__name__, e), file=sys.stderr, flush=True)


class Updates:
    """resume and end_all are server.py's, set by its main."""
    def __init__(self, board, error):
        self.board, self.error, self.resume, self.end_all = board, error, None, None
        self.coming = set()      # projects whose agents this process is bringing back right now, each in a thread of its own
        self.ours = False        # this process has brought agents back, so a marker that says "back" is its own
        self.told = set()        # projects that were told that it did not work
        self.trouble = ""        # the last error of tick, so that the log gets it once

    # ---------- what is written down ----------
    def marker(self):
        """{"projects": those to bring back, "with": pick_up or fresh, "at": last sign of the update, "back": they are coming back,
        "epochs": with back, each project's stop_epoch when that began}, or None."""
        try:
            m = json.loads(self.board.setting("update") or "null")
            return m if m and isinstance(m["projects"], list) and m["with"] in ("pick_up", "fresh") and m["at"] >= 0 and "back" in m else None
        except (ValueError, TypeError, KeyError):
            return None

    def write(self, m):
        self.board.set_setting("update", json.dumps(m) if m else "")

    def stopping(self):
        m = self.marker()
        return bool(m) and not m["back"]

    def refuse(self):
        """Nothing is opened while everything is being closed."""
        if self.stopping():
            raise self.error(STOPS)

    def view(self):
        return {"projects": self.marker()["projects"]} if self.stopping() else None

    # ---------- the window's orders ----------
    def order(self, d):
        do = {"begin": self.begin, "status": self.status, "close_now": self.close_now, "cancel": self.cancel, "finish": self.finish, "started": self.started}.get(d.get("update"))
        if not do:
            return {"ok": False, "error": "Unknown order."}
        try:
            return dict({"ok": True, "error": ""}, **do(d))
        except (self.error, OSError, sqlite3.Error) as e:
            return {"ok": False, "error": str(e)}

    def projects(self):
        return self.board.q("SELECT * FROM projects WHERE archived=0 ORDER BY id")

    def living(self):
        """The projects whose agents are really coming back now. One that was taken off the board meanwhile does not count."""
        return self.coming & {p["id"] for p in self.projects()}

    def busy(self):
        """Which project an update has to wait for, and why, or None. One that waits for the owner comes first."""
        b, living, why = self.board, self.living(), []
        for p in self.projects():
            look = b.folders.get(p["path"])
            if p["id"] in b.closing:
                why.append(REMOVED % p["name"])
            elif p["refresh"]:
                why.append(REFRESHED % p["name"])
            elif p["id"] in living:
                if look and not look["done"].is_set() and time.time() - look["since"] > 3:
                    return ASKS % p["name"]
                why.append(RETURNING % p["name"])
        return why[0] if why else None

    def begin(self, d):
        b = self.board
        with b.cond:
            if self.stopping():
                return self.status(d)
            m = self.marker()
            if m and not self.living():      # nobody works on it any more, and tick has not seen it yet
                self.clear(m, FAILED % "Resume work to open them.")
            why = self.busy()
            if why:
                return {"ok": False, "wait": True, "error": why}
            if b.quitting:
                raise self.error("The app is quitting.")
            self.told = set()
            runs = lambda p: any(b.settling(p["id"], a["id"]) or b.mood(p["id"], a)[0] not in ("offline", "failed", "paused") for a in b.team(p["id"]))
            on = [p["id"] for p in self.projects() if not p["stop"] and runs(p)]
            b.db.execute("BEGIN")      # written down and paused in one step
            try:
                self.write({"projects": on, "with": "fresh" if d.get("with") == "fresh" else "pick_up", "at": time.time(), "back": False})
                for pid in on:
                    b.stop_work(pid, True, SAID)
                b.db.execute("COMMIT")
            except BaseException:
                b.db.execute("ROLLBACK")
                raise
            b.changed()
            return self.status(d)

    def status(self, d=None):
        """closed: nobody is left. waiting: who is not done yet. stuck: who could not be closed, and why."""
        b, waiting, stuck = self.board, [], []
        with b.cond:
            m = self.marker()
            if not self.stopping():
                raise self.error("No update is stopping the agents.")
            if not 0 <= time.time() - m["at"] < 60:
                self.write(dict(m, at=time.time()))
            for p in self.projects():
                for a in b.team(p["id"]) if p["stop"] else []:
                    how, text = b.pausing(p, a)[:2]
                    who = "%s in %s" % (a["label"], p["name"])
                    if how == "here" and a["kind"] != "local":
                        stuck.append("%s: %s" % (who, text))
                    elif how not in ("here", "closed"):
                        waiting.append("%s: %s" % (who, text))
            return {"closed": not (waiting or stuck or b.closing), "waiting": waiting, "stuck": stuck}

    def close_now(self, d):
        with self.board.cond:
            self.status()
            for p in self.projects():
                if p["stop"]:
                    self.board.close_now(p["id"])
            return self.status()

    def finish(self, d):
        """Nobody works any more: end what is left, and keep a copy of the board as it is now."""
        if not self.status()["closed"]:
            raise self.error("Not every agent is closed.")
        stuck = self.end_all(self.board)["stuck"]
        if stuck:
            return {"ok": False, "error": " ".join(stuck), "stuck": stuck}
        b = self.board
        with b.cond:
            self.write(dict(self.marker(), at=time.time()))
            at = b.path.parent / "update" / "board before.db"
            at.parent.mkdir(mode=0o700, exist_ok=True)
            new = at.with_suffix(".new")
            new.unlink(missing_ok=True)
            os.close(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            copy = sqlite3.connect(str(new))
            try:
                b.db.backup(copy)
            finally:
                copy.close()
            os.replace(new, at)
        return {}

    def cancel(self, d):
        with self.board.cond:
            if not self.stopping():
                raise self.error("No update is stopping the agents.")
            self.go_on(dict(self.marker(), **{"with": "pick_up"}), OFF)
        return {}

    def started(self, d):
        """The window is open and shows the board, after an update or in any other case."""
        with self.board.cond:
            m = self.marker()
            if m and not (m["back"] and self.living()) and not self.late(m):
                self.go_on(m)
        return {}

    # ---------- the way back ----------
    def paused(self, m):
        """Those of its projects that are still paused by the update. One that the owner has resumed or paused since then is theirs."""
        then = m.get("epochs") or {}
        return [p["id"] for p in self.projects() if p["stop"] and p["id"] in m["projects"] and then.get(str(p["id"]), p["stop_epoch"]) == p["stop_epoch"]]

    def clear(self, m, text):
        """Nobody will bring these back any more. They are told so, and the marker goes, in one step. Under the board's lock."""
        with self.board.together():
            for pid in self.paused(m):
                if pid not in self.told:
                    try:
                        self.board.say(pid, "system", text)
                    except sqlite3.Error as e:
                        log("Project %s could not be told that work stays paused after an update" % pid, e)
            self.write(None)
        self.board.changed()

    def late(self, m):
        """Nothing starts by itself long after. Under the board's lock."""
        if abs(time.time() - m["at"]) <= KEEP:
            return False
        self.clear(m, LATE)
        return True

    def tick(self):
        """The window never came back, for example because the board is only used in a browser now. Or a return ended without clearing its marker.
        One that an earlier run of the app left behind waits for the window, which brings those agents back when it opens."""
        with self.board.cond:
            try:
                m = self.marker()
                if m and m["back"] and self.ours:
                    if not self.living():
                        self.clear(m, FAILED % "Resume work to open them.")
                elif m:
                    self.late(m)
                self.trouble = ""
            except sqlite3.Error as e:      # the next look tries again
                if str(e) != self.trouble:
                    self.trouble = str(e)
                    log("What an update left behind could not be cleared", e)

    def go_on(self, m, said=OVER):
        """Each project comes back in a thread of its own, so one that waits or fails does not hold up the others."""
        m = dict(m, back=True, at=time.time())
        m.setdefault("epochs", {str(p["id"]): p["stop_epoch"] for p in self.projects() if p["id"] in m["projects"]})
        self.write(m if m["projects"] else None)
        self.ours, self.told, self.coming = True, set(), set(m["projects"])
        self.board.changed()
        for pid in m["projects"]:
            try:
                threading.Thread(target=self.bring_back, args=(pid, m, said), daemon=True).start()
            except RuntimeError as e:      # no room for another thread
                self.arrived(pid, e)

    def bring_back(self, pid, m, said):
        b, opens, end, seen, why = self.board, False, None, "", None
        try:
            while True:
                try:
                    with b.cond:
                        if not opens and pid in self.paused(m):
                            b.folder_opens(b.project(pid)["path"], pid, None)      # macOS asks again after an update, and nobody may be there to answer
                            opens, end = True, time.time() + TRIES
                        if pid in self.paused(m):      # looked at again: the owner may have been faster
                            self.resume(b, pid, m["with"], said=said)
                    return
                except Exception as e:      # one that is still closing, or was just found again. Whatever it is, it must not stay without an end
                    if not isinstance(e, self.error) and str(e) != seen:
                        seen = str(e)
                        log("Project %s could not be brought back after an update, and is tried again" % pid, e)
                    end = end or time.time() + TRIES
                    if time.time() > end:
                        why = e
                        return
                time.sleep(1)
        finally:
            self.arrived(pid, why)

    def arrived(self, pid, why=None):
        """This project is back, or stays paused because of why. The last one takes the marker away. If that fails, tick does it."""
        b = self.board
        with b.cond:
            try:
                if why:
                    b.say(pid, "system", FAILED % (why if isinstance(why, self.error) else "Resume work to open them."))
                    self.told.add(pid)
            except Exception as e:      # nothing here may keep the project in coming
                log("Project %s could not be told that work stays paused after an update" % pid, e)
            self.coming.discard(pid)
            try:
                m = self.marker()
                if m and m["back"]:      # else it is another update's
                    living = self.living()
                    left = [x for x in m["projects"] if x in living]
                    self.write(dict(m, projects=left) if left else None)
            except Exception as e:
                log("The end of an update could not be written down", e)
            b.changed()
