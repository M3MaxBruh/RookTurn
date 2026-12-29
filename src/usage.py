"""How much is left of each plan, for the agents' cards.

The person's own signed-in tools say it. Asking them uses no tokens and needs no key.

The rules, all kept here:
- What a tool answers can hold account details. It is read, and then only numbers, times and this app's own words leave this
  file. It is never part of the page's state, a log or an error.
- A tool is asked only while an agent of its kind is open in a project that is not paused, and once after one has stopped at
  its limit or with an error that may be one. Never while the board is locked.
  Each one has a time limit, is asked once at a time, and is ended afterwards.
- OpenRouter is not asked here: openrouter.py looks at the key anyway.
"""
import json
import math
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import shell

EVERY, AGAIN = 300, 60          # seconds between readings, and until the next try after one that failed
CLOSE, OFTEN = 30, 120          # percent left of the 5 hours below which Claude and Codex are read more often, and the seconds between readings then
LOW = {"session": 15, "weekly": 5}      # percent from which on a limit is low, if it will not last until its reset either
TRIES = 3                       # failures in a row after which it is no longer asked every minute
GEMINI_EVERY = 900              # seconds between readings of Gemini, and only after it worked. Google describes this command but promises nothing about asking it often
OLD = {"gemini": GEMINI_EVERY + EVERY}      # seconds after which a reading is no longer current. 600 for the rest
TICK = 5
LONGEST = 30                    # seconds a tool may take. Then it is ended
HOUR, WEEK = 3600, 7 * 86400
GREEN, YELLOW = 0.9, 0.55       # the pace from which on it is green, and yellow. Below that it is red
LITTLE = 0.1                    # the share of a dollar limit below which it is yellow
MOST = 1_000_000                # characters of an answer that are read
NAMES = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "grok": "Grok", "openrouter": "OpenRouter", "openrouter_free": "OpenRouter, free models"}
ASKED = ("claude", "codex", "gemini")
SILENT = "%s's tool does not say how much is left."
RESET = "The limit was reset. New numbers follow with the next reading."
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


class Unread(Exception):
    """No numbers. state: signed_out or unavailable. The words are this app's own."""
    def __init__(self, state, why):
        super().__init__(why)
        self.state, self.why = state, why


def number(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def window(id, label, used, resets, length):
    return {"id": id, "label": label, "left": min(100.0, max(0.0, 100.0 - used)), "resets": resets if resets and 0 < resets < 1e11 else None, "length": length}


# ---------- Claude ----------
CLAUDE = ("-p", "/usage", "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "")      # answered without a model. Without saved sessions, plugins, hooks and board tools, which this does not need
LINE = re.compile(r"\s*Current (session|week)(?: \(([^)]+)\))?: (\d+(?:\.\d+)?)% used(.*)")
WHEN = re.compile(r"(?:([A-Z][a-z]{2}) (\d{1,2})(?:,? at|,) )?(\d{1,2})(?::(\d{2}))?(am|pm)(?: \(([^)]+)\))?")


def claude_windows(text, now):
    """From lines such as: Current week (all models): 32% used · resets Dec 24 at 4am (America/Chicago)"""
    out = []
    for m in filter(None, map(LINE.fullmatch, text.splitlines())):
        used, resets, scope = float(m[3]), re.search(r"resets (.+)", m[4]), m[2] or "all models"
        resets = reset_time(resets[1], now) if resets else None
        if m[1] == "session":
            out.append(window("session", "5-hour", used, resets, 5 * HOUR))
        elif scope == "all models":
            out.append(window("weekly", "Weekly", used, resets, WEEK))
        elif re.fullmatch(r"[A-Za-z0-9 .-]{1,30}", scope):      # a model's name is all that may stand here
            out.append(window("model", "Weekly, " + re.sub(" only$", "", scope), used, resets, WEEK))
    return out


def reset_time(text, now):
    """Seconds since 1970 for "Dec 24 at 4am (America/Chicago)" or "8:30pm (America/Chicago)". There is no year in it, so it is the one closest to now."""
    m = WHEN.match(text)
    if not m or not 1 <= int(m[3]) <= 12 or int(m[4] or 0) > 59 or m[1] and m[1] not in MONTHS:
        return None
    try:
        zone = ZoneInfo(m[6]) if m[6] else None
        here = datetime.fromtimestamp(now, zone)
    except Exception:      # a zone this Mac does not know, or no name of one
        return None
    found = []
    for n in (-1, 0, 1):
        try:
            day = datetime(here.year + n, MONTHS.index(m[1]) + 1, int(m[2])) if m[1] else datetime(here.year, here.month, here.day) + timedelta(days=n)
            found.append(day.replace(hour=int(m[3]) % 12 + 12 * (m[5] == "pm"), minute=int(m[4] or 0), tzinfo=zone).timestamp())
        except ValueError:      # February 29
            pass
    return min(found, key=lambda t: abs(t - now)) if found else None


def read_claude(command, env, folder, now=time.time):
    found, code, said = shell.run([command, *CLAUDE], LONGEST, keep=True, env=env, cwd=folder)
    out = claude_windows(said[:MOST], now()) if found else []
    if out:
        return out
    if found is False:
        raise Unread("unavailable", "Claude is not installed on this Mac.")
    if found is None or code is None:
        raise Unread("unavailable", "Claude did not answer in time.")
    if shell.run([command, "auth", "status"], LONGEST, env=env)[1]:      # signed out, it prints costs and no limits. Only the exit code of this is looked at
        raise Unread("signed_out", "Claude is signed out.")
    raise Unread("unavailable", "Claude could not say how much is left." if code else "Claude's answer was not understood.")


# ---------- Codex ----------
SIGN_IN = ("authentication required", "not logged in", "not signed in", "unauthorized", "401", "sign in", "log in", "chatgpt account required")


def codex_window(w):
    used, length, resets = number(w.get("usedPercent")), number(w.get("windowDurationMins")), number(w.get("resetsAt"))
    if used is None:
        return None
    return of_length(used, length * 60 if length and length > 0 else None, resets)


def of_length(used, length, resets):
    """A window is known by its length, because the weekly one is not always in the same place."""
    if length == WEEK:
        return window("weekly", "Weekly", used, resets, length)
    if length == 5 * HOUR:
        return window("session", "5-hour", used, resets, length)
    n, unit = (length / HOUR, "hour") if length and not length % HOUR else ((length or 0) / 60, "minute")
    return window("other", "%d %s%s" % (n, unit, "" if n == 1 else "s") if n >= 1 else "Usage", used, resets, length)


def codex_windows(reply):
    """From its answer to account/rateLimits/read."""
    error, result = reply.get("error"), reply.get("result")
    if error:
        said = str(error.get("message") if isinstance(error, dict) else "").lower()
        raise Unread("signed_out", "Codex is signed out.") if any(x in said for x in SIGN_IN) else Unread("unavailable", "Codex could not say how much is left.")
    by = result.get("rateLimitsByLimitId") if isinstance(result, dict) else None
    limits = by.get("codex") if isinstance(by, dict) and by.get("codex") else result.get("rateLimits") if isinstance(result, dict) else None
    if isinstance(limits, dict) and limits.get("limitId") in (None, "codex"):
        out = [codex_window(w) for w in (limits.get("primary"), limits.get("secondary")) if isinstance(w, dict)]
        if any(out):
            return [w for w in out if w]
    raise Unread("unavailable", "Codex's answer was not understood.")


def read_codex(command, env, folder, now=time.time):
    said = {}

    def answer(line):
        """What to send next, or None to go on listening. False: that was all."""
        try:
            d = json.loads(line)
        except ValueError:
            return None
        if not isinstance(d, dict) or d.get("id") not in (1, 2) or "method" in d:
            return None
        said[d["id"]] = d
        return False if d["id"] == 2 or d.get("error") else '{"method":"initialized"}\n{"id":2,"method":"account/rateLimits/read","params":null}\n'
    hello = json.dumps({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "rookturn", "title": "RookTurn", "version": "1.0"}}}) + "\n"      # no conversation is started
    how = shell.talk([command, "app-server"], hello, answer, LONGEST, env=env, cwd=folder, most=MOST)
    last = said.get(2) or said.get(1)
    if last and (last.get("id") == 2 or last.get("error")):
        return codex_windows(last)
    raise Unread("unavailable", {"missing": "Codex is not installed on this Mac.", "late": "Codex did not answer in time."}.get(how, "Codex could not say how much is left."))


# ---------- Gemini ----------
WORDS = {"weekly": WEEK, "week": WEEK, "daily": 86400, "day": 86400, "hourly": HOUR, "hour": HOUR}


def gemini_windows(text):
    """From `agy usage --json`. Google does not describe the answer, so everything that is not exactly as it was seen counts as not understood."""
    try:
        groups = [g for g in json.loads(text)["command"]["data"]["groups"] if isinstance(g, dict)]
        group = next((g for g in groups if "gemini" in str(g.get("name")).lower()), groups[0])
        out = []
        for b in group["buckets"]:
            left, how = number(b["remaining_fraction"]), str(b["window"]).lower()
            m = re.fullmatch(r"(\d{1,4})([dhm])(?:0m)?(?:0s)?", how)
            length = int(m[1]) * {"d": 86400, "h": HOUR, "m": 60}[m[2]] if m else WORDS.get(how)
            if left is None or not 0 <= left <= 1:
                raise ValueError
            at = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?Z", str(b.get("reset_time")))
            out.append(of_length(100 - left * 100, length, datetime.fromisoformat(at[1] + "+00:00").timestamp() if at else None))
        if out:
            return out
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        pass
    raise Unread("unavailable", "Gemini's answer was not understood.")


def read_gemini(command, env, folder, now=time.time):
    found, code, said = shell.run([command, "usage", "--json"], LONGEST, keep=True, env=env, cwd=folder)
    if found is False:
        raise Unread("unavailable", "Gemini is not installed on this Mac.")
    if found is None or code is None:
        raise Unread("unavailable", "Gemini did not answer in time.")
    if code:
        raise Unread("unavailable", "Gemini could not say how much is left.")
    return gemini_windows(said[:MOST])


READERS = {"claude": read_claude, "codex": read_codex, "gemini": read_gemini}


# ---------- what the page gets ----------
def percent(x):
    return "<1%" if 0 < x < 1 else "%d%%" % math.floor(x + 0.5)


def dollars(x):
    return "<$0.01" if 0 < x < 0.01 else "${:,.2f}".format(x)


def is_over(w, now):
    return bool(w["resets"]) and w["resets"] <= now


def level(w, now):
    """Pace is the share that is left, divided by the share of time that is left. At 1 it runs out exactly at the reset. None: not enough is known."""
    if is_over(w, now):
        return None
    if w["left"] <= 0:
        return "red"
    if not w["resets"] or not w["length"]:
        return None
    pace = w["left"] / 100 / min(1, (w["resets"] - now) / w["length"])
    return "green" if pace >= GREEN else "yellow" if pace >= YELLOW else "red"


def entry(id, state, why="", **more):
    return dict({"id": id, "name": NAMES[id], "unit": "percent", "state": state, "text": "", "left": None, "limit": None, "spent_today": None, "level": None, "window": None, "resets": None, "windows": [], "read": None, "why": why}, **more)


def view(id, reading, now):
    """One source for the page. reading: windows, read (when), state and why of the last try if that failed."""
    r = reading or {}
    windows, failed = r.get("windows"), r.get("state")
    if not windows:
        return entry(id, failed or "waiting", r.get("why") or "Not read yet.")
    old = bool(failed) or now - r["read"] >= OLD.get(id, 600)
    rows = [{"id": w["id"], "label": w["label"], "left": None if is_over(w, now) else math.floor(w["left"] + 0.5), "text": "" if is_over(w, now) else percent(w["left"]), "resets": w["resets"], "level": None if old else level(w, now)} for w in windows]
    pairs = [(w, row) for w, row in zip(windows, rows) if w["id"] != "model"]      # a limit for one model says nothing about the others
    if not pairs:
        return entry(id, "unavailable", "%s gave no limit that counts for every model." % NAMES[id], windows=rows, read=r["read"])
    main = next((x for x in pairs if x[0]["id"] == "weekly"), None) or max(pairs, key=lambda x: x[0]["length"] or 0)
    used_up = next((x for x in pairs if x[0]["id"] == "session" and x[0]["left"] <= 0 and not is_over(x[0], now)), None)      # nothing goes until then, whatever is left of the week
    w, row = used_up or main
    over = is_over(w, now)
    return entry(id, "old" if old or over else "ok", RESET if over else r.get("why") or ("Not read for a while." if old else ""), text=row["text"], left=row["left"], level=row["level"], window=w["id"], resets=w["resets"], windows=rows, read=r["read"])


def money(id, status, detail, m, read, now):
    """The same for OpenRouter: dollars, or for free models the requests left today. m: what openrouter.py knows of the key."""
    free = id == "openrouter_free"
    unit = {"unit": "requests" if free else "dollars"}
    if status in ("none", "refused"):
        return entry(id, "signed_out", detail + ".", **unit)
    have = m.get("free") if free else m
    left, limit = (have or {}).get("left"), (have or {}).get("limit")
    spent = None if free else m.get("spent_today")
    if left is None and spent is None or not read:
        return entry(id, "waiting" if not read and status == "checking" else "unavailable", "Not read yet." if not read else "OpenRouter does not say how much is left.", **unit)
    old = status not in ("ready", "checking") or now - read >= 600
    shown = "red" if left is not None and left <= 0 else "yellow" if left is not None and limit and left < limit * LITTLE else None
    text = dollars(spent) + " today" if left is None else "{:,} {}".format(left, "request" if left == 1 else "requests") if free else dollars(left)
    return entry(id, "old" if old else "ok", (detail + "." if status not in ("ready", "checking") else "Not read for a while.") if old else "", text=text, left=left, limit=limit, spent_today=spent, level=None if old else shown, read=read, **unit)


class Usage:
    """board: gives what is open. config: the app's settings. accounts, router: accounts.py and openrouter.py, or None."""
    def __init__(self, board, config, folder, accounts=None, router=None, on_change=lambda: None, env=None, now=time.time):
        self.b, self.config, self.folder, self.accounts, self.router, self.on_change, self.env, self.now = board, config, Path(folder), accounts, router, on_change, env, now
        self.lock, self.wake = threading.RLock(), threading.Event()
        self.readings, self.busy, self.worked, self.seen_working, self.last = {}, set(), {}, set(), None
        self.asked = set()      # kinds of which an agent has just stopped with an error, so that one reading is due
        self.round = 0      # goes up when it is switched off, so that a reading still under way no longer counts
        with self.b.cond:
            self.on = self.b.setting("usage_off") != "1"

    # ---------- what the page gets ----------
    def snapshot(self):
        now = self.now()
        with self.lock:
            if not self.on:
                return {"on": False, "sources": {}}
            out = {k: view(k, self.readings.get(k), now) if self.status(k) != "signed_out" else entry(k, "signed_out", "%s is signed out." % NAMES[k]) for k in ASKED}
            out["grok"] = entry("grok", "none", SILENT % "Grok")
        r = self.router
        has = (r.status, r.detail, dict(r.money), r.read) if r else ("none", "Not set up", {}, 0.0)
        out.update({k: money(k, *has, now) for k in ("openrouter", "openrouter_free")})
        return {"on": True, "sources": out}

    def switch(self, on):
        with self.b.cond:
            self.b.set_setting("usage_off", "" if on else "1")
            with self.lock:
                self.on = on
                if not on:
                    self.round += 1
                    self.readings, self.worked = {}, {}
        self.wake.set()
        self.on_change()

    # ---------- when an agent has reached its limit ----------
    def used_up(self, kind):
        """(whether this plan has nothing left now, when that ends or None). Never a guess: without a reading that says so it is False."""
        now = self.now()
        with self.lock:
            windows = (self.readings.get(kind) or {}).get("windows") or []
        out = [w for w in windows if w["left"] <= 0 and not is_over(w, now)]
        out = [w for w in out if w["id"] != "model"] or out      # a limit for one model says something only if it is the only one
        return bool(out), max(w["resets"] for w in out) if out and all(w["resets"] for w in out) else None

    def current(self, kind):
        """The 5-hour and the weekly limit of this plan, in this order, as far as a current reading has them. low: nearly used up, and at this pace it does not last until the reset."""
        now = self.now()
        with self.lock:
            r = self.readings.get(kind) or {}
            if not self.on or r.get("state") or not r.get("windows") or not 0 <= now - r["read"] < OLD.get(kind, 600) or self.status(kind) == "signed_out":
                return []
            return [dict(w, low=w["left"] <= LOW[id] and level(w, now) in ("yellow", "red") and bool(w["resets"])) for id in LOW for w in r["windows"] if w["id"] == id and not is_over(w, now)]

    def ask(self, kind):
        """An agent of this kind has just stopped with an error: read once more how much is left, also if none is open any more."""
        if kind in ASKED:
            with self.lock:
                self.asked.add(kind)
            self.wake.set()

    # ---------- reading ----------
    def status(self, kind):
        return self.accounts.status.get(kind) if self.accounts else "ready"

    def due(self, kind, now):
        """Whether to ask this tool now. An agent of its kind is open."""
        r = self.readings.get(kind) or {}
        tried = r.get("tried")
        if kind in self.busy or self.status(kind) not in ("ready", "error"):
            return False
        if kind == "gemini":
            return self.worked.get(kind, 0) > (tried or 0) and (tried is None or now - tried >= GEMINI_EVERY or now < tried)
        close = any(w["id"] == "session" and w["left"] < CLOSE and not is_over(w, now) for w in r.get("windows") or [])
        if tried is None or now < tried or now - tried >= (AGAIN if r.get("state") == "unavailable" and r["failed"] <= TRIES else OFTEN if close and not r.get("state") else EVERY):
            return True
        return any(w["resets"] and tried < w["resets"] <= now for w in r.get("windows") or [])      # once as a limit is reset

    def due_once(self, kind, now):
        """The same after ask: at most once a minute."""
        tried = (self.readings.get(kind) or {}).get("tried")
        return kind in self.asked and kind not in self.busy and self.status(kind) in ("ready", "error") and (tried is None or not 0 <= now - tried < AGAIN)

    def tick(self):
        """Start the readings that are due. Returns their threads."""
        with self.b.cond:
            on, (there, working) = self.on, self.b.plans_in_use()
        now, out = self.now(), []
        with self.lock:
            for k in working & self.seen_working:      # twice in a row: one that listens looks busy for an instant now and then
                self.worked[k] = now
            self.seen_working = working
            for kind in ASKED:
                if self.status(kind) == "signed_out":
                    self.readings.pop(kind, None)      # the next sign-in can be another account
                elif on and (kind in there and self.due(kind, now) or self.due_once(kind, now)):
                    self.busy.add(kind)
                    self.asked.discard(kind)
                    out.append(threading.Thread(target=self.read, args=(kind, self.round), daemon=True))
        for t in out:
            t.start()
        self.tell()
        return out

    def read(self, kind, round):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)      # an empty folder, so that no tool looks around in anyone's files
            command = self.config().get(kind + "_command") or {"gemini": "agy"}.get(kind, kind)
            env = {"env": self.env} if self.env is not None else {}
            got = {"windows": READERS[kind](command, env.get("env", shell.os.environ), str(self.folder)), "state": None, "why": ""}
        except Unread as e:
            got = {"state": e.state, "why": e.why}
        except Exception as e:      # only its kind is told: its text could repeat what the tool said
            print("How much is left of %s could not be read: %s" % (NAMES[kind], type(e).__name__), file=sys.stderr, flush=True)
            got = {"state": "unavailable", "why": "%s could not say how much is left." % NAMES[kind]}
        now = self.now()
        with self.lock:
            self.busy.discard(kind)
            if round != self.round:
                return
            had = self.readings.get(kind) or {}
            keep = {} if got["state"] == "signed_out" else {k: had[k] for k in ("windows", "read") if k in had}
            self.readings[kind] = dict(keep, tried=now, failed=had.get("failed", 0) + 1 if got["state"] else 0, **got)
            if not got["state"]:
                self.readings[kind]["read"] = now
        self.tell()

    def tell(self):
        """Say so if the page would show something else now, also only because time went by."""
        now = self.snapshot()
        with self.lock:
            changed, self.last = now != self.last, now
        if changed:
            self.on_change()

    def watch(self):
        while True:
            try:
                self.tick()
            except Exception as e:
                print("The plans could not be looked at: %s" % type(e).__name__, file=sys.stderr, flush=True)
            self.wake.wait(TICK)
            self.wake.clear()
