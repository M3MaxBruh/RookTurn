"""Phases: several members of a team at work at the same time, each on a card of its own.

The director hands out all cards of a phase at once and checks every one of them at the end. Only then can the next phase begin.
turn stays with the director the whole time, and a To Do counts as done only once its card is accepted. So a version of the app
that knows no phases sees a director in control and members with open To Dos.

How far a card is follows from its To Do and four columns, so nothing can disagree: see state().
"""
import json
import os
import time
import urllib.parse

import approvals
import changes
import claims

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches(
  id INTEGER PRIMARY KEY, project INTEGER, num INTEGER, name TEXT, created REAL, finished REAL, before TEXT, changes TEXT);
CREATE TABLE IF NOT EXISTS cards(
  id INTEGER PRIMARY KEY, batch INTEGER, todo INTEGER, agent TEXT, task TEXT, files TEXT, checks TEXT, attempt INTEGER DEFAULT 1,
  submitted INTEGER DEFAULT 0, stuck TEXT DEFAULT '', gone INTEGER DEFAULT 0, verdict TEXT DEFAULT '', reason TEXT DEFAULT '',
  seconds REAL DEFAULT 0, since REAL);
"""
COMES_BACK = 4       # times a card is given to a worker that listens again without having begun, before it counts as stuck
LISTED = 30          # file names in one list
OVER = ("accepted", "dropped")
BUSY = ("queued", "running", "blocked")      # the phase waits for these


def state(c):
    """queued, running, blocked (waits for the owner), stuck, submitted, returned (goes out again after the last verdict), accepted or dropped."""
    if c["status"] in ("done", "dropped"):      # also in a version that knows no cards
        return {"done": "accepted"}.get(c["status"], "dropped")
    return ("blocked" if c["status"] == "blocked" else c["verdict"] or ("stuck" if c["stuck"] else "submitted" if c["submitted"] else "running" if c["status"] == "doing" else "queued"))


def some(cards, *states):
    return [c for c in cards if c["state"] in states]


def numbers(cards):
    return ", ".join("#%d" % c["num"] for c in cards)


def listed(names):
    return names[:LISTED] + (["and %d more" % (len(names) - LISTED)] if len(names) > LISTED else [])


class Phases:
    """Everything here runs under the board's lock."""

    def __init__(self, board, error, fits):
        self.b, self.error, self.fits, self.gone_since, self.owner_told = board, error, fits, {}, {}

    def on(self, pid):
        """The phase that is running, or None."""
        return self.b.one("SELECT * FROM batches WHERE project=? AND finished IS NULL", pid)

    def cards(self, batch):
        out = self.b.q("SELECT c.*, t.num, t.title, t.status, t.note, t.started begun FROM cards c JOIN todos t ON t.id=c.todo WHERE c.batch=? ORDER BY c.id", batch["id"])
        for c in out:
            c.update(state=state(c), files=json.loads(c["files"]))
        return out

    def card(self, pid, num):
        """(the running phase, its card for this To Do), or (None, None)."""
        batch = self.on(pid)
        c = next((c for c in self.cards(batch) if c["num"] == num), None) if batch else None
        return (batch, c) if c else (None, None)

    def set(self, c, **what):
        self.b.run("UPDATE cards SET %s WHERE id=?" % ", ".join(k + "=?" for k in what), *what.values(), c["id"])

    def next(self, cards, agent):
        """What this worker is on, or may begin now. While a card waits for the owner nothing new begins."""
        mine = [c for c in cards if c["agent"] == agent]
        return next(iter(some(mine, "running") or ([] if some(cards, "blocked") else some(mine, "queued"))), None)

    def works(self, pid, agent):
        """Whether it is on a card, so that it may change the card's files."""
        batch = self.on(pid)
        return bool(batch and [c for c in some(self.cards(batch), "running") if c["agent"] == agent])

    def unsettled(self, batch):
        """Whether the director has to decide now, and so may need to know who there is."""
        cards = self.cards(batch)
        return self.reviewing(cards) or bool(some(cards, "stuck"))

    @staticmethod
    def reviewing(cards):
        return bool(some(cards, "submitted")) and not some(cards, *BUSY)

    def waits_for(self, cards):
        """The owner's items that hold the phase, such as D4."""
        ids = [c["todo"] for c in some(cards, "blocked")]
        return ["%s%d" % (letter, x["num"]) for letter, table, end in (("D", "decisions", "answered"), ("Y", "errands", "finished")) for tid in ids
                for x in self.b.q("SELECT num FROM %s WHERE todo=? AND %s IS NULL ORDER BY num" % (table, end), tid)]

    def owner_holds(self, pid, cards):
        """(card, request) pairs for active phase workers currently waiting on the owner."""
        active = some(cards, "running", "queued")
        out = []
        for agent in dict.fromkeys(c["agent"] for c in active):
            reqs = self.b.approvals.of(pid, agent)
            if not reqs:
                continue
            mine = [c for c in active if c["agent"] == agent]
            card = next((c for c in mine if c["state"] == "running"), mine[0])
            for r in reqs:
                out.append((card, r))
        return out

    def hold_summary(self, pid, c, r):
        """Safe director-facing summary of an owner-attention hold. Never exposes commands or screen text."""
        if r.kind == "trust":
            what = "needs the owner to decide whether to trust the project folder"
        elif r.kind == "setup":
            what = "needs the owner to finish setup in its window"
        elif r.why:
            what = "needs the owner in its window"
        else:
            what = "needs the owner's approval"
        return "#%d %s (%s) · %s · %s." % (c["num"], self.b.name(pid, c["agent"]), c["agent"], c["title"], what)

    # ---------- who is woken ----------
    def wakes(self, p, batch, agent):
        """A worker for its next card. The director once all cards are in, once for each stuck one, once per worker owner hold, and for what the owner answered it."""
        if p["stop"]:
            return None
        cards, f = self.cards(batch), self.b.facts(p["id"], agent)
        if p["turn"] != agent:
            return "card" if self.next(cards, agent) else None
        if f["gave_up"]:
            return None
        new = [c for c in some(cards, "stuck") if (c["id"], c["attempt"], c["stuck"]) not in f["stuck_told"]]
        told = self.owner_told.get((p["id"], batch["id"], agent), ())
        holds = [(c, r) for c, r in self.owner_holds(p["id"], cards) if (r.num, c["id"], c["attempt"]) not in told]
        return "turn" if self.reviewing(cards) or new or holds or any(not r[5] for r in self.b.pending(p["id"], agent)) else None

    def came_back(self, pid, agent):
        """A card is about to be given to this worker. One that only listens again each time would go round in circles."""
        c, tries = self.next(self.cards(self.on(pid)), agent), self.b.facts(pid, agent)["looks"]
        key = ("card", c["id"], c["attempt"])
        tries[key] = tries.get(key, 0) + 1
        if tries[key] <= COMES_BACK:
            return True
        self.get_stuck(c, "It came back %d times without going on with it." % COMES_BACK)
        return False

    # ---------- what an agent reads ----------
    def card_text(self, batch, c):
        out = ["Phase %d · #%d %s" % (batch["num"], c["num"], c["title"])]
        out += [c["task"]] if c["task"] else []
        out.append("Write only %s. No shared builds or commits." % ", ".join(c["files"]) if c["files"] else "Read only.")
        out.append("Check: %s" % c["checks"])
        out += ["Returned · %s" % c["reason"]] if c["reason"] else []
        if c["state"] == "running":
            out.append("You are on it. Use finish_todo with the result and what you checked. If stuck, stop writing and use done with the reason.")
        else:
            out += ["Work on it has begun before, so look at what is there."] if c["begun"] and not c["reason"] else []
            out.append("Call start_todo first. Use finish_todo with the result and what you checked. If stuck, stop writing and use done with the reason.")
        return "\n".join(out)

    def in_full(self, todo):
        """The card behind a To Do, for whoever looks it up."""
        c = self.b.one("SELECT * FROM cards WHERE todo=? ORDER BY id DESC", todo["id"])
        return "" if not c else "\n" + "\n".join(x for x in (c["task"], "Files: " + (", ".join(json.loads(c["files"])) or "none, only reading"), "Check: " + c["checks"], "Returned: " + c["reason"] if c["reason"] else "", "Stuck: " + c["stuck"] if c["stuck"] else "") if x)

    def head(self, p, batch, agent):
        """The first lines of what an agent is told while a phase runs. A worker reads of its own card only."""
        cards = self.cards(batch)
        if p["turn"] == agent:
            return self.overview(p, batch, cards, agent)
        c = self.next(cards, agent)
        if c:
            return self.card_text(batch, c)
        wait = self.waits_for(cards)
        return "Phase %d %s. Call wait; you will be woken when there is a card for you." % (batch["num"], "waits for the owner to answer %s" % ", ".join(wait) if wait else "is running, and you have no card now")

    def overview(self, p, batch, cards, agent):
        pid, n, stuck, named = p["id"], batch["num"], some(cards, "stuck"), lambda c: "#%d %s · %s · " % (c["num"], self.b.name(p["id"], c["agent"]), c["title"])
        lost = [named(c) + "Stuck: " + c["stuck"] for c in stuck]
        self.b.facts(pid, agent)["stuck_told"].update((c["id"], c["attempt"], c["stuck"]) for c in stuck)
        holds = self.owner_holds(pid, cards)
        if holds:
            self.owner_told.setdefault((pid, batch["id"], agent), set()).update((r.num, c["id"], c["attempt"]) for c, r in holds)
        hold_lines = [self.hold_summary(pid, c, r) for c, r in holds]
        if self.reviewing(cards):
            under, outside, incomplete = self.compare(p, batch, cards)
            out = ["Phase %d · %s Check each yourself." % (n, "Every card is in or stuck." if stuck else "All %d cards are in." % len(cards))]
            for c in some(cards, "submitted"):
                out += [named(c) + c["note"], "Changed under this card: %s" % (", ".join(listed(under[c["id"]])) or "nothing")]
            out += lost
            judged = some(cards, "accepted", "returned", "dropped")
            out += ["Already checked: %s." % ", ".join("#%d %s" % (c["num"], c["state"]) for c in judged)] if judged else []
            out += ["Changed, but on no card: %s" % ", ".join(outside)] if outside else []
            out += ["Comparison incomplete. Some files could not be checked."] if incomplete else []
            out += ["Files outside this project were not compared."] if any(f.startswith("/") for c in cards for f in c["files"]) else []
            return "\n".join(out + ["File changes do not identify the writer.", "Use check_cards. Accept with what you checked, return with what to fix, or drop with a reason. status with show [\"#%d\"] has the whole card." % some(cards, "submitted")[0]["num"]])
        wait, busy = self.waits_for(cards), some(cards, *BUSY)
        if stuck:
            extra = (["Waiting for the owner:"] + hold_lines + ["Only the owner can answer those; do not decide for them."]) if hold_lines else []
            return "\n".join(["Phase %d · %s stuck.%s" % (n, numbers(stuck) + (" is" if len(stuck) == 1 else " are"), " The others go on." if busy else "")] + lost + extra + [
                "Use check_cards to return it, to the same member or another one, with other files if needed, or drop it with a reason. If it can only wait, call wait."])
        if hold_lines:
            return "\n".join(
                ["Phase %d is running: %d of %d cards are in.%s Needs the owner's attention:" % (
                    n, len(cards) - len(busy), len(cards), " It waits for the owner to answer %s." % ", ".join(wait) if wait else "")]
                + hold_lines
                + ["Only the owner can answer or approve this in RookTurn. Do not decide for them. Call wait to keep listening until the phase finishes or another card needs you."]
            )
        return "Phase %d is running: %d of %d cards are in.%s Call wait. You are woken when all are in, when one is stuck, and when the owner writes." % (
            n, len(cards) - len(busy), len(cards), " It waits for the owner to answer %s." % ", ".join(wait) if wait else "")

    def reminder(self, p, batch, agent):
        """For one that ended its turn without listening."""
        cards = self.cards(batch)
        if p["turn"] == agent:
            return "The cards of phase %d are in. Check them with check_cards." % batch["num"] if self.reviewing(cards) else "Phase %d is running. Call the board tool wait now, so you are woken when its cards are in." % batch["num"]
        c = self.next(cards, agent)
        if c and c["state"] == "running":
            return "You are still on #%d. Go on with it and call finish_todo, or call done with the reason if you are stuck." % c["num"]
        return "You are not listening to the board. Call the board tool wait now so you are woken when there is a card for you."

    # ---------- files ----------
    def path(self, p, text):
        """How a file or folder is named on a card: inside the project from its folder on, everything else in full. None: not a usable name."""
        text = os.path.expanduser(str(text or "").strip())
        while text.startswith("./"):
            text = text[2:]
        if claims.clean(text) is None:
            return None
        root = os.path.realpath(p["path"])
        full = os.path.realpath(os.path.join(root, text))      # follows links, so one file has one name
        inside = full.casefold().startswith(root.rstrip("/").casefold() + "/")
        name = full[len(root.rstrip("/")) + 1:] if inside else full
        if full.casefold() == root.casefold() or claims.clean(name) is None:
            return None
        return claims.clean(name) + ("/" if text.endswith("/") or os.path.isdir(full) else "")

    def claimed(self, p, who, label, files):
        """The files of a card, or an error."""
        if files is None:
            raise self.error("List the files that %s may change, or give an empty list if it only reads." % label)
        out = []
        for text in [files] if isinstance(files, str) else files:
            name = self.path(p, text)
            if not name or name.startswith("/") and self.b.member(p["id"], who)["kind"] == "local":
                raise self.error("Choose a valid path instead of %s." % (str(text)[:200] or "an empty one"))
            out += [name] if name not in out else []
        return out

    def no_clash(self, cards):
        """cards: (what it is called, its files). No two may claim the same file, or a file in the other's folder."""
        for i, (a, first) in enumerate(cards):
            for b, second in cards[i + 1:]:
                for x in first:
                    for y in second:
                        if claims.clash(x, y):
                            raise self.error("Cards %s and %s both claim %s. Please combine them into one card." % (a, b, max(x, y, key=len)))

    def take(self, p):
        return changes.take(p["path"], [p["vault"]] if p["vault"] else [])

    def compare(self, p, batch, cards):
        """({card id: its changed files}, the changed files no card claims, whether some could not be compared)"""
        found = changes.compare(json.loads(batch["before"] or "null"), self.take(p))
        under, outside = {c["id"]: [] for c in cards}, []
        for names, note in zip(found or (), ("", "", " (deleted)")):
            for name in names:
                c = next((c for c in cards if claims.covers(c["files"], name)), None)
                (under[c["id"]] if c else outside).append(name + note)
        outside = listed(sorted(outside))
        self.b.run("UPDATE batches SET changes=? WHERE id=?", json.dumps({"outside": outside, "incomplete": found is None}), batch["id"])
        return under, outside, found is None

    def may_write(self, p, agent, name):
        """The lock for local agents, asked at each write. Raises unless this file is on the card it is on."""
        c = next((c for c in some(self.cards(self.on(p["id"])), "running") if c["agent"] == agent), None)
        if not c:
            raise self.error("You are on no card, so nothing was changed. Call start_todo first.")
        if not claims.covers(c["files"], name):
            raise self.error("%s is outside #%d. Stop and use done to explain what you need." % (name, c["num"]))

    # ---------- the director's two tools ----------
    def available(self, pid, who):
        """Why this member cannot get a card now, or None."""
        if who not in self.b.ids(pid) or who == self.b.director(pid):
            return "The members are %s." % ", ".join(a for a in self.b.ids(pid) if a != self.b.director(pid))
        return self.b.reachable(pid, who) or (self.held_up(pid, who) + "." if self.held_up(pid, who) else None)

    def held_up(self, pid, agent):
        """Why this agent stopped and does not go on by itself, such as that it has to sign in again, or ""."""
        return next((r.title for r in self.b.approvals.of(pid, agent) if r.why == approvals.GO_ON), "")

    def at_limit(self, pid, agent):
        """This worker has reached its usage limit: its cards are stuck at once. Returns their numbers."""
        cards, d = some([c for c in self.cards(self.on(pid)) if c["agent"] == agent], "queued", "running"), self.b.director(pid)
        why = "I" + self.b.limit_text(pid, agent)[1:] + "."
        for c in cards:
            self.b.facts(pid, d)["stuck_told"].discard((c["id"], c["attempt"], why))      # the same words as last time are news all the same
            self.get_stuck(c, why, 1)
        return [c["num"] for c in cards]

    def number(self, value):
        text = str(value).strip().lstrip("#")
        if not text.isdigit():
            raise self.error("%s is not the number of a To Do." % str(value)[:40])
        return int(text)

    def start(self, pid, agent, name, given):
        b, p = self.b, self.b.project(pid)
        if b.director(pid) != agent:
            raise self.error("Only the director can manage phases.")
        if self.on(pid):
            raise self.error("Finish phase %d before assigning more work." % self.on(pid)["num"])
        if p["stop"]:
            raise self.error("STOP WORK is on. Do not start anything new.")
        if p["phase"] == "planning" or p["turn"] != agent:
            raise self.error("Finish planning and take control first.")
        if b.todos(pid, agent, "doing") or any(x["asker"] == agent for x in b.looks(pid)):
            raise self.error("Finish the current card and collect outstanding reports first.")
        b.need_answers(pid, agent)
        b.need_acks(pid, agent)
        name = " ".join(self.fits(name, "name").split())
        if not name:
            raise self.error("Give the phase a name.")
        if not isinstance(given, list) or not given:
            raise self.error("Include at least one card.")
        ready, seen = [], set()
        for i, x in enumerate(given, 1):      # all of them before the first is saved
            if not isinstance(x, dict):
                raise self.error("Card %d needs an owner, a title or the number of an open To Do, files and check." % i)
            t = b.todo(pid, self.number(x["number"])) if x.get("number") else None
            label, title = "#%d" % t["num"] if t else "%d" % i, "" if t else self.fits(x.get("title"), "title")
            if t and (t["status"] != "open" or t["num"] in seen):
                raise self.error("%s must be open and listed only once." % label)
            seen.add(t["num"] if t else None)
            called = label if t else "card %d" % i
            if not t and not title:
                raise self.error("Card %d needs a title, or the number of an open To Do." % i)
            who = str(x.get("owner") or (t["owner"] if t else "")).strip().lower()
            why = self.available(pid, who)
            if why:
                raise self.error("Choose an available member for %s. %s" % (called, why))
            check = self.fits(x.get("check"), "check")
            if not check:
                raise self.error("Say in check what shows that %s is right." % called)
            ready.append((t, title, who, self.fits(x.get("task"), "card's task"), self.claimed(p, who, called, x.get("files")), check, label))
        self.no_clash([(r[6], r[4]) for r in ready])
        before = json.dumps(self.take(p))
        num = (b.one("SELECT MAX(num) n FROM batches WHERE project=?", pid)["n"] or 0) + 1
        bid = b.run("INSERT INTO batches(project,num,name,created,before,changes) VALUES(?,?,?,?,?,?)", pid, num, name, time.time(), before, json.dumps({"outside": [], "incomplete": before == "null"}))
        b.web_source(pid, agent, "batch", bid)
        for t, title, who, task, files, check, _ in ready:
            if not t:
                b.add_todos(pid, agent, [{"title": title, "owner": who}])
                t = b.one("SELECT * FROM todos WHERE project=? ORDER BY num DESC LIMIT 1", pid)
            b.run("UPDATE todos SET owner=? WHERE id=?", who, t["id"])
            b.run("INSERT INTO cards(batch,todo,agent,task,files,checks) VALUES(?,?,?,?,?,?)", bid, t["id"], who, task, json.dumps(files), check)
        cards = self.cards(self.on(pid))
        b.facts(pid, agent).update(stuck_told=set(), gave_up=False)
        what = "; ".join("#%d %s (%s)" % (c["num"], c["title"], b.name(pid, c["agent"])) for c in cards)
        b.say(pid, "system", "%s began phase %d, %s: %s." % (b.name(pid, agent), num, name, what))
        b.settle(p)
        b.changed()
        return "Phase %d began: %s.%s" % (num, what, self.shared(pid, {c["agent"] for c in cards}))

    def shared(self, pid, agents):
        """Which of these local agents run on the same computer, where they slow each other down."""
        at = {}
        for a in b_team(self.b, pid, agents):
            at.setdefault(a[0], []).append(a[1])
        return "".join(" %s run on the same computer, so they slow each other down." % " and ".join(names) for host, names in at.items() if host and len(names) > 1)

    def check(self, pid, agent, given):
        """The director's verdicts. Returns (what to tell it, whether it listens now)."""
        b, p, batch = self.b, self.b.project(pid), self.on(pid)
        if b.director(pid) != agent:
            raise self.error("Only the director can manage phases.")
        if not batch:
            raise self.error("There is no active phase.")
        if not isinstance(given, list) or not given or not all(isinstance(x, dict) for x in given):
            raise self.error("Give a list of cards, each with number, verdict and note.")
        cards, plan = self.cards(batch), {}
        review = self.reviewing(cards)
        for x in given:
            num = self.number(x.get("number"))
            c, verdict, note = next((c for c in cards if c["num"] == num), None), str(x.get("verdict") or "").strip().lower(), self.fits(x.get("note"), "note")
            if not c or num in plan:
                raise self.error("#%d is not in phase %d." % (num, batch["num"]) if not c else "#%d is listed twice." % num)
            if verdict not in ("accept", "return", "drop"):
                raise self.error("The verdict for #%d can be accept, return or drop." % num)
            if c["state"] == "blocked":
                raise self.error("#%d is waiting for the owner. You cannot %s it." % (num, verdict if verdict == "accept" else "return or drop"))
            if c["state"] in OVER + ("returned",):
                raise self.error("#%d is %s already." % (num, c["state"]))
            if c["state"] != "stuck" and not review:
                raise self.error("Wait for every card before reviewing. You can resolve a stuck card now.")
            if c["state"] == "stuck" and verdict == "accept":
                raise self.error("#%d was not handed in. Return it or drop it." % num)
            if not note:
                raise self.error("Say what you checked or why you are returning or dropping #%d." % num)
            who, files = str(x.get("owner") or c["agent"]).strip().lower(), c["files"]
            if verdict == "return":
                if who != c["agent"] and c["state"] == "stuck" and c["gone"] and c["agent"] in b.ids(pid) and b.connected(pid, c["agent"]):
                    raise self.error("Wait for %s to stop before reassigning #%d. The owner can close or remove it." % (b.name(pid, c["agent"]), num))
                why = self.available(pid, who)
                if why:
                    raise self.error("Choose an available member for #%d. %s" % (num, why))
                files = self.claimed(p, who, "#%d" % num, c["files"] if x.get("files") is None else x["files"])
            plan[num] = (c, verdict, note, who, files)
        self.no_clash([("#%d" % c["num"], plan[c["num"]][4] if c["num"] in plan else c["files"]) for c in cards if c["state"] != "dropped" and plan.get(c["num"], (0, ""))[1] != "drop"])
        me = b.name(pid, agent)
        for num, (c, verdict, note, who, files) in plan.items():
            if verdict == "accept":
                b.run("UPDATE todos SET status='done', owner=?, note=?, finished=? WHERE id=?", c["agent"], "%s\nChecked by %s: %s" % (c["note"], me, note), time.time(), c["todo"])
                self.set(c, verdict="accepted")
            elif verdict == "drop":
                b.run("UPDATE todos SET status='dropped' WHERE id=?", c["todo"])
                self.set(c, verdict="dropped", reason=note)
                b.say(pid, "system", "%s dropped #%d %s: %s" % (me, num, c["title"], note))
            else:
                b.run("UPDATE todos SET status='open', owner=? WHERE id=?", who, c["todo"])
                self.set(c, verdict="returned", reason=note, agent=who, files=json.dumps(files), submitted=0, stuck="", gone=0)
                b.say(pid, agent, "#%d %s: %s" % (num, "returned" if who == c["agent"] else "goes to %s now" % b.name(pid, who), note), who, "work")
                if not review:      # the others are still working, so this one needn't wait for them
                    self.out_again(c)
        self.advance(batch)
        b.changed()
        said = "Noted: %s." % ", ".join("#%d %s" % (num, {"accept": "accepted", "return": "returned", "drop": "dropped"}[x[1]]) for num, x in plan.items())
        if not self.on(pid):
            return said + " Phase %d is finished, and you have control." % batch["num"], False
        cards = self.cards(batch)
        left, stuck = some(cards, "submitted") if self.reviewing(cards) else [], some(cards, "stuck")
        if left or stuck:
            return said + (" Still to check: %s." % numbers(left) if left else "") + (" Still stuck: %s." % numbers(stuck) if stuck else ""), False
        return said, True

    def out_again(self, c):
        self.set(c, verdict="", attempt=c["attempt"] + 1)

    def advance(self, batch):
        """After the last verdict returned cards go out again, or the phase is over."""
        cards = self.cards(batch)
        if some(cards, "submitted", "blocked"):
            return
        for c in some(cards, "returned"):
            self.out_again(c)
        if all(c["state"] in OVER for c in cards):
            told = "; ".join("%s %s" % (what, numbers(some(cards, what))) for what in OVER if some(cards, what))
            seen = json.loads(batch["changes"] or "{}")
            self.b.say(batch["project"], "system", "Phase %d, %s, is finished: %s.%s" % (batch["num"], batch["name"], told, " Changed, but on no card: %s." % ", ".join(seen["outside"]) if seen.get("outside") else ""))
            self.close(batch)

    def close(self, batch):
        self.b.run("UPDATE batches SET finished=?, before=NULL WHERE id=?", time.time(), batch["id"])
        for key in [k for k in self.owner_told if k[1] == batch["id"]]:
            del self.owner_told[key]

    # ---------- a worker's card ----------
    def begin(self, pid, agent, batch, num):
        cards = self.cards(batch)
        c, now = next((c for c in cards if c["num"] == num and c["agent"] == agent), None), next((c for c in some(cards, "running") if c["agent"] == agent), None)
        mine = self.next(cards, agent)
        if self.b.director(pid) == agent:
            raise self.error("Phase %d is running, so you begin nothing yourself. Call wait." % batch["num"])
        if now and now is not c:
            raise self.error("You are still on #%d %s. Finish it first, or call done with the reason if you are stuck." % (now["num"], now["title"]))
        if some(cards, "blocked") and not now:
            raise self.error("Finish your current card, then wait for the owner to answer %s." % ", ".join(self.waits_for(cards)))
        if c and c["state"] == "submitted":
            raise self.error("#%d is in already. Call wait." % num)
        if not c or c["state"] not in ("queued", "running"):
            raise self.error("Work only on #%d. Call wait if it is no longer yours." % mine["num"] if mine else "#%d is not yours now. Call wait." % num)
        if not now:
            self.b.run("UPDATE todos SET status='doing', started=?, finished=NULL WHERE id=?", time.time(), c["todo"])
        self.b.facts(pid, agent)["looks"].pop(("card", c["id"], c["attempt"]), None)
        self.tick(batch)
        self.b.changed()
        return "Started #%d %s. The owner can see you are on it." % (num, c["title"])

    def submit(self, pid, agent, batch, c, note):
        """finish_todo during a phase: the card is in, and the director checks it at the end."""
        num = c["num"]
        if c["agent"] != agent:
            mine = self.next(self.cards(batch), agent)
            raise self.error("Work only on #%d. Call wait if it is no longer yours." % mine["num"] if mine else "#%d is not yours now. Stop, and call wait." % num)
        if c["state"] != "submitted" and c["state"] not in OVER:      # a second time does no harm
            if c["state"] != "running":
                raise self.error("#%d is not in progress. %s" % (num, "Start it with start_todo first." if c["state"] == "queued" else "Call wait."))
            note = self.fits(note, "result")
            if not note:
                raise self.error("Say in result what you did and what you checked.")
            self.b.run("UPDATE todos SET status='open', note=? WHERE id=?", note, c["todo"])
            self.set(c, submitted=1)
            self.b.facts(pid, agent)["had"].add("#%d" % num)
            self.tick(batch)
            self.b.changed()
        cards = self.cards(batch)
        after, wait = self.next(cards, agent), self.waits_for(cards)
        if after and not self.b.project(pid)["stop"]:
            return "#%d is in. Your next card:\n\n%s" % (num, self.card_text(batch, after))
        return "#%d is in.%s Call wait." % (num, " The phase waits for the owner to answer %s." % ", ".join(wait) if wait else "")

    def hand_back(self, pid, agent, batch, message):
        """done during a phase: a worker is stuck. Everyone else has nothing to hand over."""
        cards = self.cards(batch)
        if self.b.project(pid)["turn"] == agent:
            raise self.error("The cards of phase %d are in. Check them with check_cards first." % batch["num"] if self.reviewing(cards) else "Phase %d is running, so nobody else can take control. Call wait." % batch["num"])
        message = self.fits(message, "message")
        if not message:
            raise self.error("Say what you are stuck on.")
        self.b.need_answers(pid, agent)
        c = self.next(cards, agent)
        if not c or c["state"] != "running":
            raise self.error("#%d is next for you. Start it with start_todo, or call wait. Use done only when you are stuck on a card." % c["num"] if c else "You are on no card, so there is nothing to hand back. Call wait.")
        self.b.need_acks(pid, agent)
        self.get_stuck(c, message)
        self.b.say(pid, agent, message, self.b.director(pid), "work")
        self.b.changed()
        return "#%d went back to %s." % (c["num"], self.b.name(pid, self.b.director(pid)))

    def give_up(self, pid, agent, message):
        """The same for a local model that cannot go on, whether it had begun or not."""
        c = self.next(self.cards(self.on(pid)), agent) if self.on(pid) else None
        if c:
            self.get_stuck(c, message)
            self.b.say(pid, agent, message, self.b.director(pid), "work")
            self.b.changed()

    def get_stuck(self, c, why, gone=0):
        self.b.run("UPDATE todos SET status='open' WHERE id=? AND status='doing'", c["todo"])
        self.set(c, stuck=why, gone=gone)
        self.tick({"id": c["batch"]})

    def asked(self, pid, agent, num):
        """A To Do is about to wait for the owner. A card only for its worker or the director."""
        batch, c = self.card(pid, num)
        if not c:
            return
        if agent not in (c["agent"], self.b.director(pid)):
            raise self.error("#%d is not yours, so it cannot wait for your question. Leave todo_number out." % num)
        if agent == c["agent"]:
            self.set(c, submitted=0)      # it goes on with it after the answer

    # ---------- what happens around it ----------
    def tick(self, batch):
        """Each worker's clock runs while it is on a card and connected."""
        now = time.time()
        for c in self.b.q("SELECT c.id, c.agent, c.since, c.stuck, c.verdict, t.status, t.project FROM cards c JOIN todos t ON t.id=c.todo WHERE c.batch=?", batch["id"]):
            runs = c["status"] == "doing" and self.b.connected(c["project"], c["agent"])
            if runs and not c["since"]:
                self.b.run("UPDATE cards SET since=? WHERE id=?", now, c["id"])
            elif c["since"] and not runs:
                self.b.run("UPDATE cards SET seconds=seconds+?, since=NULL WHERE id=?", now - c["since"], c["id"])
                self.b.run("UPDATE agents SET clock=clock+? WHERE project=? AND id=?", now - c["since"], c["project"], c["agent"])

    def watch(self, p, wait):
        """Every few seconds: cards whose worker has been gone or at its limit for a while are stuck, until it is back or the director decides."""
        pid, batch = p["id"], self.on(p["id"])
        if not batch:
            return
        # A version that knows no phases may have changed the team or handed control on meanwhile.
        if not self.b.director(pid):
            self.b.say(pid, "system", self.end(pid, self.b.lead(pid)).strip() or "Phase %d ended." % batch["num"])
            return self.b.changed()
        self.follow(pid)
        for c in [c for c in some(self.cards(batch), "queued", "running") if c["agent"] not in self.b.ids(pid)]:
            self.get_stuck(c, "Its agent was removed.")
        if p["stop"]:      # everyone is closed on purpose
            for key in [k for k in self.gone_since if k[0] == pid]:
                del self.gone_since[key]
            return self.tick(batch)
        for agent in {c["agent"] for c in self.cards(batch)} & set(self.b.ids(pid)):
            f, key, here = self.b.facts(pid, agent), (pid, agent), self.b.connected(pid, agent)
            limit = self.b.limit(pid, agent)
            why = "It is at its limit" if limit else self.held_up(pid, agent) if here and self.held_up(pid, agent) else "" if here or self.b.settling(pid, agent) or self.b.mood(pid, self.b.member(pid, agent))[0] in ("starting", "trust", "approve") else f["down"] or "It is not connected"
            self.gone_since[key] = why and (self.gone_since.get(key) or time.time())
            mine = [c for c in self.cards(batch) if c["agent"] == agent]
            if limit:
                if some(mine, "queued", "running"):
                    self.at_limit(pid, agent)
                    self.b.changed()
            elif why and time.time() - self.gone_since[key] >= wait:
                for c in some(mine, "queued", "running"):
                    self.get_stuck(c, why + ".", 1)
                    self.b.changed()
            elif not why:
                for c in [c for c in some(mine, "stuck") if c["gone"]]:
                    self.set(c, stuck="", gone=0)
                    self.b.changed()
        self.tick(batch)
        self.advance(batch)

    def unfinished(self, pid, agent):
        """The cards this agent has in the running phase that are not accepted or dropped yet."""
        batch = self.on(pid)
        return [c for c in self.cards(batch) if c["agent"] == agent and c["state"] not in OVER] if batch else []

    def may_direct(self, pid, agent):
        left = self.unfinished(pid, agent)
        if left:
            raise self.error("%s still has %s in this phase, and nobody checks its own cards. Choose someone else, or wait until the phase is over." % (self.b.name(pid, agent), numbers(left)))

    def follow(self, pid):
        """The director may have changed. Control goes to the new one, who checks the cards."""
        p, d = self.b.project(pid), self.b.director(pid)
        if self.on(pid) and d and p["turn"] != d:
            self.b.set_turn(p, d)

    def left(self, pid, agent, name):
        """This worker was removed. What it had not handed in waits for the director. Returns those cards' To Dos."""
        mine = [c for c in self.unfinished(pid, agent) if c["state"] not in ("submitted", "returned")]
        for c in mine:
            self.get_stuck(c, "%s was removed." % name)
        return [c["num"] for c in self.unfinished(pid, agent)]

    def end(self, pid, to):
        """Two agents are left, and a pair knows no phases. What is not accepted becomes ordinary To Dos. Returns words for it."""
        batch = self.on(pid)
        if not batch:
            return ""
        cards = [c for c in self.cards(batch) if c["state"] not in OVER]
        for c in cards:
            self.b.run("UPDATE todos SET owner=? WHERE id=?", c["agent"] if c["agent"] in self.b.ids(pid) else to, c["todo"])
        self.close(batch)
        unread = some(cards, "submitted")
        return " Phase %d ended with them. Now ordinary To Dos: %s.%s status with show [\"#%d\"] has what its card said." % (
            batch["num"], numbers(cards), " Handed in, but not checked: %s." % numbers(unread) if unread else "", cards[0]["num"]) if cards else ""

    # ---------- for the page ----------
    def view(self, p, batch):
        cards, seen = self.cards(batch), json.loads(batch["changes"] or "{}")
        busy, again = some(cards, *BUSY), any(c["attempt"] > 1 and c["state"] not in OVER for c in cards)
        return {"number": batch["num"], "name": batch["name"], "stage": "review" if not busy else "revising" if again else "working", "waiting": self.waits_for(cards),
                "cards": [{"number": c["num"], "owner": c["agent"], "state": c["state"], "seconds": int(c["seconds"]), "since": c["since"], "attempt": c["attempt"],
                           "reason": c["stuck"] if c["state"] == "stuck" else c["reason"]} for c in cards],
                "outside": seen.get("outside", []), "incomplete": bool(seen.get("incomplete"))}


def b_team(board, pid, agents):
    """(the computer it runs on, its name) for each local agent among these."""
    urls = {c["id"]: c.get("url") for c in board.models.snapshot()} if board.models else {}
    return [(urllib.parse.urlsplit(urls.get(a["provider"]) or "").hostname, a["label"]) for a in board.team(pid) if a["id"] in agents and a["kind"] == "local"]
