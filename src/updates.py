"""Stops the work before an update of the app and starts it again afterwards.

The Mac window finds, checks and puts in place the new version (Updates.swift). It alone gives the orders here, over the private
socket that also takes the answers to approvals. What was stopped is written down in the board, so that it comes back even if the
Mac goes down in between.
"""
import json
import os
import sqlite3
import threading
import time

KEEP = float(os.environ.get("BOARD_UPDATE_KEEP", "3600"))      # seconds after the last sign of the update in which the agents still come back by themselves
STOPS = "An update is stopping the agents. Click Not now in the corner to call it off."
SAID = "The owner installs an update of the app. Each agent finishes its current To Do, then closes, and comes back afterwards."
OVER = "Work goes on. The app was updating itself."
OFF = "Work goes on. The update was called off."
LATE = "The app was not back within an hour after an update stopped the agents, so work is paused. Resume work to open them."


class Updates:
    """resume and end_all are server.py's, set by its main."""
    def __init__(self, board, error):
        self.board, self.error, self.resume, self.end_all = board, error, None, None

    # ---------- what is written down ----------
    def marker(self):
        """{"projects": those to bring back, "with": pick_up or fresh, "at": last sign of the update, "back": they are coming back}, or None."""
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

    def begin(self, d):
        b = self.board
        with b.cond:
            if self.stopping():
                return self.status(d)
            for p in self.projects():
                if p["refresh"] or p["id"] in b.closing or self.marker():
                    return {"ok": False, "wait": True, "error": "%s is busy: its agents are being refreshed, removed or brought back." % p["name"]}
            if b.quitting:
                raise self.error("The app is quitting.")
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
            if m and not self.late(m):
                self.go_on(m)
        return {}

    # ---------- the way back ----------
    def late(self, m):
        """Nothing starts by itself long after. Under the board's lock."""
        if abs(time.time() - m["at"]) <= KEEP:
            return False
        for pid in m["projects"]:
            if self.board.one("SELECT 1 x FROM projects WHERE id=? AND archived=0 AND stop=1", pid):
                self.board.say(pid, "system", LATE)
        self.write(None)
        self.board.changed()
        return True

    def tick(self):
        """The window never came back, for example because the board is only used in a browser now."""
        with self.board.cond:
            m = self.marker()
            if m and not m["back"]:
                self.late(m)

    def go_on(self, m, said=OVER):
        m = dict(m, back=True, at=time.time())
        self.write(m)
        self.board.changed()
        threading.Thread(target=self.bring_back, args=(m, said), daemon=True).start()

    def bring_back(self, m, said):
        b, left = self.board, list(m["projects"])

        def one(pid):
            with b.cond:
                p = b.one("SELECT path FROM projects WHERE id=? AND archived=0", pid)
                if p:
                    b.folder_opens(p["path"], pid, None)      # macOS asks again after an update, and nobody may be there to answer
            end = time.time() + 40
            while True:
                try:
                    with b.cond:
                        if b.one("SELECT 1 x FROM projects WHERE id=? AND archived=0 AND stop=1", pid):
                            self.resume(b, pid, m["with"], said=said)
                    break
                except (self.error, OSError) as e:      # one that is still closing, or was just found again
                    if time.time() > end:
                        with b.cond:
                            b.say(pid, "system", "The agents could not be opened again after the update, so work is paused. %s" % e)
                            b.changed()
                        break
                time.sleep(1)
            with b.cond:
                left.remove(pid)
                self.write(dict(m, projects=left) if left else None)
        each = [threading.Thread(target=one, args=(pid,), daemon=True) for pid in m["projects"]]      # one that waits does not hold up the others
        for t in each:
            t.start()
        for t in each:
            t.join()
        with b.cond:
            self.write(None)
            b.changed()
