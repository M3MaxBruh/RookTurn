#!/usr/bin/env python3
"""Shows index.html with made-up states, without the real server, an account or a model. Nothing is saved.

    python3 tools/preview.py                       the board in use
    python3 tools/preview.py nothing               a setup screen, as the first run
    python3 tools/preview.py nothing --settings    the same, reached from Settings on a board in use
    python3 tools/preview.py --list                every sample
    python3 tools/preview.py my-state.json         a file of your own; the page updates when you save it

While it runs, http://127.0.0.1:47720/samples switches between them. The setup actions really change the sample. What a tested address answers:

    this Mac                        works, except: port 1 is off, port 2 wants a key, port 3 answers in the wrong format
    192.168.*, 10.*, *.local        needs consent first, then works, except: port 1 is on but shares nothing, port 4 cannot be reached
                                    (as when macOS blocks it), port 5 does not answer, port 6 is a name that is not found
    anything else                   refused, as a public address
    the key "wrong"                 not accepted

Allow and Deny work as in the app's own window. http://127.0.0.1:47720/?browser shows the page as a plain browser has it, without them.
"""
# Stands in for the Mac window, which is the only thing that can answer in the real app.
WINDOW = """<script>window.webkit = {messageHandlers: {approval: {postMessage: async m => {
  const r = await fetch("/preview/answer", {method: "POST", headers: {"X-Board": "1"}, body: JSON.stringify(m)}); window.approvalAnswered?.(await r.json()) }},
  update: {postMessage: async m => { await fetch("/preview/update", {method: "POST", headers: {"X-Board": "1"}, body: JSON.stringify(m)}) }}}};
  addEventListener("load", () => { let last; const look = async () => { try { const t = await (await fetch("/preview/update")).text(); if (t !== last) { last = t; window.updateChanged?.(JSON.parse(t)) } } catch {} setTimeout(look, 300) }; look() })</script>"""
import errno
import html
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import samples  # noqa: E402
import connections  # noqa: E402
import local_server  # noqa: E402

ROOT = samples.ROOT
PAGE = ROOT / "src/index.html"
NAME = json.loads((ROOT / "src/app.json").read_text(encoding="utf-8"))["name"]
NOT_ALLOWED = "The vault could not be created in that folder (Operation not permitted), so nothing was changed. If macOS blocked it, allow %s in System Settings, Privacy & Security, Files and Folders." % NAME
PORT = 47720
FAR = {1: ConnectionRefusedError(), 4: OSError(errno.EHOSTUNREACH, ""), 5: TimeoutError(), 6: socket.gaierror()}      # why another computer cannot be reached


class Refused(Exception):
    """Status 400, with a sentence for the page."""


def tidy(url):
    """(the address, this Mac or not). The app's own rules, except that no name is looked up here."""
    try:
        at = connections.Address(url)
    except connections.LinkError as e:
        raise Refused(str(e))
    near = connections.where_literal(at.host) or ("mac" if at.host == "localhost" else "network" if at.host.endswith(".local") else "public")
    if near == "public":
        raise Refused(connections.PUBLIC)
    return at, near == "mac"


class Sample:
    """The state on show, and what the setup actions do to it."""
    def __init__(self, name="board", first=None, file=None):
        self.cond, self.version = threading.Condition(threading.RLock()), 0
        self.show(name, first, file)

    def show(self, name, first=None, file=None):
        with self.cond:
            self.name, self.file, self.update = name, file, samples.update(name)
            self.state = json.loads(file.read_text(encoding="utf-8")) if file else samples.build(name, first)
            self.next, self.allowed = 1 + max([int(c["id"][1:]) for c in self.state.get("connections", []) if c["id"][1:].isdigit()] or [0]), set()
            for p in self.state.get("projects", []):
                for x in p.get("approvals", []):
                    if x["expires"]:
                        self.after(x["expires"] - time.time(), lambda pid=p["id"], num=x["num"]: self.settle(pid, num, "expired"))
            self.go_on()
            self.changed()

    def go_on(self):
        """A pause that is under way carries on."""
        for p in self.state.get("projects", []):
            for a in p["agents"].values():
                how = (a.get("pause") or {}).get("state")
                if how in ("closing", "finishing") and a["state"] != "approve":
                    self.after(20 if how == "finishing" else 8, lambda p=p, a=a: p["stop"] and a["state"] != "paused" and self.close(p, a, True))

    def settle(self, pid, num, outcome):
        """Take a request off the list. False if it is not there any more."""
        p = next((p for p in self.state["projects"] if p["id"] == pid), None)
        x = next((x for x in p["approvals"] if x["num"] == num), None) if p else None
        if not x:
            return False
        p["approvals"].remove(x)
        p["settled"] = ([{"num": num, "agent": x["agent"], "title": x["title"], "outcome": outcome, "at": time.time()}] + p["settled"])[:10]
        a = p["agents"][x["agent"]]
        ends = x["kind"] == "trust" and outcome != "allowed"
        a.update(state="offline" if ends else "listening", detail="Not connected" if ends else "", attention=False)
        self.changed()
        return True

    def reopen(self, p, a, how=None, words=""):
        a.update(state="starting" if how else "listening", detail="Starting" if how else "", attention=False, pause={"state": how, "text": words} if how else None)
        a["can"].update(reopen=False, show=a["kind"] != "local")
        a["why"]["reopen"] = "It is not offline."
        a["why"].pop("show", None) if a["can"]["show"] else None
        p["stopped"] = False if how else p["stopped"]

    def close(self, p, a, done=False):
        """One agent is closed because work is paused. done: its To Do is finished, otherwise that is open again."""
        t = next((t for t in p["todos"] if t["num"] == a["doing"]), None)
        if t:
            t["status"] = "done" if done else "open"
        words = samples.AGAIN if p["refresh"] else samples.CLOSED
        a.update(state="paused", detail=words, attention=False, activity="", quiet=0, running=False, shown=False, doing=None, pause={"state": "closed", "text": words})
        a["can"].update(show=False, use_window=False, reopen=bool(a["owes"]) and not p["refresh"])
        a["why"].update(show="It is not running.", use_window="It can run without a window.", **({} if a["can"]["reopen"] else {"reopen": samples.REFRESHING if p["refresh"] else samples.PAUSED}))
        p["approvals"] = [x for x in p["approvals"] if x["agent"] != a["id"]]
        if p["turn"] == a["id"]:
            p["turn"] = "open"
        p["stopped"] = all(x["pause"] and x["pause"]["state"] in ("closed", "here") for x in p["agents"].values())
        if p["stopped"] and p["refresh"]:
            self.after(2, lambda: p["refresh"] and self.goes_on(p, "All agents started again with an empty context."))
        self.changed()

    def goes_on(self, p, words=None):
        """Work goes on, and the agents that are closed are opened. Returns how many."""
        gone = [a for a in p["agents"].values() if a["state"] in ("paused", "failed")]
        p.update(stop=False, stopped=False, refresh=False, closes_at=None)
        for a in gone:
            self.reopen(p, a)
        for a in p["agents"].values():
            a["pause"] = None
        p["can"].update(restore=any(x["state"] == "offline" for x in p["agents"].values()), refresh=True)
        p["why"].pop("refresh", None)
        p["why"].pop("restore", None) if p["can"]["restore"] else p["why"].update(restore="Nothing to reconnect. Every agent is connected or starting.")
        if words:
            p["messages"].append({"id": max([m["id"] for m in p["messages"]] or [0]) + 1, "sender": "system", "recipient": "", "body": words, "kind": "system", "round": None, "pick": None, "created": time.time(), "reply": None})
        self.changed()
        return len(gone)

    def answer(self, d):
        """What the Mac window does with an answer."""
        out = {"project": d.get("project"), "num": d.get("num"), "ok": False, "error": ""}
        x = next((x for p in self.state["projects"] if p["id"] == d.get("project") for x in p["approvals"] if x["num"] == d.get("num")), None)
        if d.get("answer") not in ("allow", "deny"):
            return dict(out, error="Choose Allow or Deny.")
        if not x:
            return dict(out, error="That request is no longer waiting. Nothing was allowed.")
        if not x["can"]["answer"]:
            return dict(out, error=x["why"]["answer"])
        if d["answer"] == "allow" and d.get("mark") != x["mark"]:
            return dict(out, error="That request has just changed, so nothing was allowed. Look at it again.")
        self.settle(d["project"], d["num"], "allowed" if d["answer"] == "allow" else "denied")
        return dict(out, ok=True)

    def changed(self):
        with self.cond:
            self.version += 1
            self.cond.notify_all()

    def router(self, status, *rest):
        self.state["openrouter"] = samples.openrouter(status, *rest)[0] if status else rest[0]
        samples.refresh(self.state)
        self.changed()

    def account(self, id, status):
        self.state["accounts"] = [samples.account(id, status) if a["id"] == id else a for a in self.state["accounts"]]
        samples.refresh(self.state)
        self.changed()

    def later(self, id, status, seconds):
        self.after(seconds, lambda: self.account(id, status))

    def after(self, seconds, what):
        shown = self.state

        def go():
            with self.cond:
                if self.state is shown:      # not when another sample was picked meanwhile
                    what()
        t = threading.Timer(max(seconds, 0), go)
        t.daemon = True
        t.start()

    def find(self, id):
        c = next((c for c in self.state["connections"] if c["id"] == id), None)
        if not c:
            raise Refused("That connection is not on the list any more.")
        return c

    def look(self, d, saving=False):
        """What test and save both do first: the answer, and the key that would be used."""
        c = self.find(d["id"]) if d.get("id") else None
        if not c and d.get("type") not in [t["type"] for t in samples.TYPES]:
            raise Refused("Choose what kind of server it is.")
        at, here = tidy(d.get("url") or (c or {}).get("url"))
        url, host = at.url, at.host
        key, typed = str(d.get("key") or ""), bool(d.get("key"))
        same = bool(c and c["url"] and at.origin == tidy(c["url"])[0].origin)
        no = {"ok": False, "url": url, "trouble": ""}
        if not here and not d.get("allow_network") and at.origin not in self.allowed and not (same and c["network"]):
            return dict(no, needs_network_consent=True, host=host, detail="%s is another computer. Files from your projects would be sent to it%s." % (host, "" if url.startswith("https") else ", and without https others on the network could read them")), None
        if c and c["has_key"] and not typed and not same and not saving:
            return dict(no, needs_key=True, detail="The address changed, so the saved key was not sent. Paste the key for the new one."), None
        app_key = bool(d.get("use_app_key") and c and c["can"]["use_app_key"])
        has = typed or app_key or bool(c and c["has_key"] and same and not d.get("clear_key"))
        port = at.port
        if same and c.get("trouble"):      # a sample of a computer that cannot be reached stays that way
            return dict(no, detail=c["detail"], trouble=c["trouble"]), None
        if port in FAR and not here:
            wrong, why = connections.trouble(at, FAR[port])
            return dict(no, detail=why, trouble=wrong), None
        if port == 1:
            return dict(no, detail="Nothing answers at this address."), None
        if key == "wrong" or (c and c["status"] == "locked" and c["has_key"] and not typed):
            return dict(no, needs_key=True, detail="It did not accept %s key." % ("that" if typed else "the saved")), None
        if not has and (port == 2 or (c and c["status"] == "locked") or (c or d)["type"] == "tensorfold"):
            return dict(no, needs_key=True, detail="It wants a key."), None
        if port == 3:
            return dict(no, detail="Something answered, but not in the format of this kind of server."), None
        source = ("app" if app_key else "memory" if (c or d)["type"] == "tensorfold" else "keychain") if typed or app_key else c["key_source"] if has else None
        return {"ok": True, "url": url, "detail": "1 model ready", "models": [samples.model("example-coder-30b", "Example Coder 30b")]}, source

    def save(self, d):
        c = self.find(d["id"]) if d.get("id") else None
        name = str(d.get("name") or (c or {}).get("name") or "").strip()
        if not name or len(name) > 40:
            raise Refused("Give it a name of 1 to 40 characters.")
        if c and d.get("clear_key") and not d.get("key") and not d.get("use_app_key") and (not d.get("url") or tidy(d["url"])[0].url == c["url"]):
            asks = c["has_key"] and c["type"] in ("omlx", "tensorfold")
            c.update(name=name, has_key=False, key_source=None, **(dict(status="locked", detail="It wants a key.", models=[]) if asks else {}))      # always works, whatever the server says
            c["can"]["use_app_key"] = c["type"] == "omlx"
            return {"ok": True, "id": c["id"], "url": c["url"], "detail": c["detail"]}
        r, source = self.look(d, True)
        if not r["ok"] and (not d.get("anyway") or r.get("needs_key") or r.get("needs_network_consent")):
            return r
        at, here = tidy(r["url"])
        if not here:
            self.allowed.add(at.origin)
        id = c["id"] if c else "c%d" % self.next
        self.next += 0 if c else 1
        new = samples.connection(id, (c or d)["type"], name, r["url"], "ready" if r["ok"] else "off", r["detail"], r.get("models", []), found=bool(c and c["found"]), network=not here, key=source, trouble=r.get("trouble", ""))
        self.state["connections"] = [new if x["id"] == id else x for x in self.state["connections"]] + ([] if c else [new])
        return {"ok": True, "id": id, "url": new["url"], "detail": r["detail"]}

    def updating(self, d):
        """What the window does with the page's messages about updates. With a click it goes through all steps."""
        what, u = d.get("do"), self.update
        def to(name, seconds=0, then=None, **more):
            def go():
                if self.update and self.update["state"] == was["state"]:
                    keep = {k: was[k] for k in ("auto", "restart", "looked")}
                    self.update = samples.update("update-" + name, **dict(keep, **more))
                    self.state["update"] = {"projects": [p["id"] for p in self.state["projects"][:1]]} if name in ("stopping", "stuck") else None
                    p = next(iter(self.state["projects"]), None)
                    if p and p["stop"] != (name in ("stopping", "stuck", "installing")):      # the agents stop for it, and come back
                        self.post("/api/act/stop", {"project": p["id"], "on": not p["stop"]})
                    if then:
                        then()
                    self.changed()
            was = self.update
            self.after(seconds, go) if seconds else go()
        if not u:
            return
        if what == "install" and u["can"]["install"]:
            steps = lambda: to("stopping", 2, lambda: to("installing", 6, lambda: to("updated", 3)))
            to("stopping", then=lambda: to("installing", 5, lambda: to("updated", 3))) if u["state"] in ("ready", "stuck") else to("downloading", then=steps)
        elif what == "cancel" and u["can"]["cancel"]:
            to("available")
        elif what == "close_now" and u["can"]["close_now"]:
            to("installing", then=lambda: to("updated", 3))
        elif what == "look" and u["on"]:
            self.update = dict(u, looked=time.time(), problem="")
        elif what == "dismiss" and u["state"] in ("updated", "undone", "failed", "blocked"):
            to("current" if u["state"] == "updated" else "available")
        elif what == "auto" and isinstance(d.get("on"), bool):
            to("ready", 0, auto=True) if d["on"] and u["state"] == "available" else to("available", auto=False) if not d["on"] and u["state"] == "ready" else setattr(self, "update", dict(u, auto=d["on"]))
        elif what == "restart" and d.get("with") in ("pick_up", "fresh"):
            self.update = dict(u, restart=d["with"])

    def post(self, path, d):
        s = self.state
        if path == "/api/setup/owner":
            name = " ".join(str(d.get("name") or "").split())
            if len(name) > 40:
                raise Refused("A name can have 40 characters at most.")
            s["setup"]["owner_name"] = name
        elif path == "/api/setup/rules":
            text = "\n".join(line.rstrip() for line in str(d.get("rules") or "").splitlines()).strip()
            if len(text) > 1000:
                raise Refused("Your rules can have 1,000 characters at most. These have %s." % format(len(text), ","))
            s["setup"]["rules"] = text
        elif path == "/api/setup/usage":
            if not isinstance(d.get("on"), bool):
                raise Refused("Send on as true or false.")
            s["usage"] = samples.usage((self.name if self.name != "usage-off" else "usage") if d["on"] else "usage-off")
        elif path == "/preview/answer":
            return self.answer(d)
        elif path == "/preview/update":
            self.updating(d)
        elif path == "/api/act/note":      # it is read after two seconds and answered after five more
            p = next((p for p in s["projects"] if p["id"] == d.get("project")), None)
            body, to = str(d.get("body") or "").strip(), d.get("to")
            by = (p["director"] or (p["turn"] if p["turn"] in p["roster"] else p["roster"][0])) if to == "all" else to
            if not body or by not in p["agents"]:
                raise Refused("Write a note first." if not body else "There is no such agent.")
            num = max(m["id"] for x in s["projects"] for m in x["messages"]) + 1
            m = {"id": num, "sender": "owner", "recipient": to, "body": body, "kind": "note", "round": None, "pick": None, "created": time.time(), "reply": {"by": by, "state": "waiting", "seen": None, "answered": None, "message": None}}
            p["messages"].append(m)
            a = p["agents"][by]
            a.setdefault("owes", []).append(num)
            opened = bool(d.get("open") is True and p["stop"] and not p["refresh"] and a["state"] == "paused")
            if p["stop"] and a["state"] == "paused":
                if not p["refresh"]:
                    a["can"]["reopen"] = True      # to have it answer
                    a["why"].pop("reopen", None)
                if not opened:      # the message waits until work goes on
                    self.changed()
                    return {"ok": True}
                self.reopen(p, a, "opening", "Opening to answer you")

            def read():
                if opened:
                    a.update(state="working", pause={"state": "finishing", "text": "Answering you"})
                m["reply"].update(state="read", seen=time.time())
                self.changed()

            def answer():
                p["messages"].append({"id": num + 1000, "sender": by, "recipient": "owner", "body": "This is what an answer looks like.", "kind": "tell", "round": None, "pick": None, "created": time.time(), "reply": None})
                m["reply"].update(state="answered", answered=time.time(), message=num + 1000)
                a["owes"].remove(num)
                if opened:
                    self.after(2, lambda: self.close(p, a))
                self.changed()
            self.after(2, read)
            self.after(7, answer)
            if opened:
                self.changed()
                return {"opened": 1}
        elif path in ("/api/act/stop", "/api/act/refresh"):
            p = next((p for p in s["projects"] if p["id"] == d.get("project")), None)
            again = path.endswith("refresh")
            if again and not p["can"]["refresh"]:
                raise Refused(p["why"]["refresh"])
            if d.get("on") or again:
                p.update(stop=True, stopped=False, refresh=again, looks=[], closes_at=time.time() + 5)
                p["can"].update(restore=False, refresh=False)
                p["why"].update(restore=samples.REFRESHING if again else samples.PAUSED, refresh=samples.REFRESHING if again else samples.PAUSED_ALREADY)
                for a in p["agents"].values():
                    ends = "finishing" if a["doing"] or a["state"] == "approve" else "here" if a["kind"] == "local" else "closed" if a["state"] in ("offline", "failed") else "closing"
                    self.close(p, a) if ends == "closed" else a.update(pause={"state": ends, "text": {"finishing": "Finishing #%s" % a["doing"] if a["doing"] else "Waits for your answer", "here": "Stands by", "closing": "Closes in a moment"}[ends]})
                    if ends == "closing":
                        self.after(5, lambda a=a: p["stop"] and self.close(p, a))
                    elif ends == "finishing":
                        self.after(20, lambda a=a: p["stop"] and self.close(p, a, True))
            else:
                if d.get("conversation") not in (None, "fresh", "pick_up"):
                    raise Refused("Choose pick_up or fresh.")
                gone = [a for a in p["agents"].values() if a["state"] in ("paused", "failed")]
                if gone and d.get("seen") is not None and {(x["project"], x["agent"], x["pick_up"]) for x in d["seen"]} != {(p["id"], a["id"], a["can"]["pick_up"]) for a in gone}:
                    raise Refused("The agents or their conversations changed, so nothing was started. Choose Reconnect again to review them.")
                return {"opened": self.goes_on(p)}
        elif path in ("/api/act/vault", "/api/act/open-vault"):
            p = next((p for p in s["projects"] if p["id"] == d.get("project")), None)
            can = path.rsplit("/", 1)[1].replace("-", "_")
            if not p["can"][can]:
                raise Refused(p["why"][can])
            if can == "open_vault":
                return {"opened": d.get("in") or p["vault"]["opens"], "path": p["path"] + "/" + p["vault"]["name"]}      # nothing is really opened
            if self.name == "vault-fails":
                raise Refused(NOT_ALLOWED)
            samples.give_vault(p)
            self.changed()
            num = max([t["num"] for t in p["todos"]] or [0]) + 1
            who = p["director"] or (p["turn"] if p["turn"] in p["roster"] else p["roster"][0])
            p["todos"].append({**p["todos"][0], "id": 900 + num, "num": num, "owner": who, "status": "open", "note": "", "title": "Fill the vault with what this project has taught so far" if p["director"] else "Agree with the other agent which of you fills the vault with what this project has taught so far"})
            return {"name": p["vault"]["name"], "new": True, "todo": num}
        elif path == "/api/act/close-now":
            p = next((p for p in s["projects"] if p["id"] == d.get("project")), None)
            if not p["stop"]:
                raise Refused("Work is not paused.")
            on = [a for a in p["agents"].values() if a["kind"] != "local" and a["state"] != "paused" and d.get("agent") in (None, a["id"])]
            if d.get("agent") and not on:
                raise Refused("%s is not running." % p["agents"][d["agent"]]["label"])
            for a in on:
                a["pause"] = {"state": "closing", "text": "Closing"}
                self.after(2, lambda a=a: self.close(p, a))
        elif path == "/api/act/show" or path == "/api/act/use-window":
            p = next((p for p in s["projects"] if p["id"] == d.get("project")), None)
            a, can = (p["agents"].get(d.get("agent")) if p else None), "show" if path.endswith("show") else "use_window"
            if not a or not a["can"].get(can):
                raise Refused(a["why"][can] if a else "There is no such agent.")
            a.update(shown=True) if can == "show" else a.update(hidden=False, state="starting", detail="", attention=False)
        elif path in ("/api/act/reopen", "/api/restore-all"):
            if d.get("conversation") not in (None, "fresh", "pick_up"):
                raise Refused("Choose pick_up or fresh.")
            one = next((p for p in s["projects"] if p["id"] == d.get("project")), None)
            if one and one["stop"]:
                a = one["agents"].get(d.get("agent"))
                if not a or not a["owes"]:
                    raise Refused(samples.PAUSED)
                self.reopen(one, a, "opening", "Opening to answer you")
                self.after(4, lambda: (a["owes"].clear(), self.close(one, a)))
                self.changed()
                return {"ok": True}
            back = [(p, a) for p in s["projects"] if not p["stop"] and (path.endswith("all") or p["id"] == d.get("project")) for a in p["agents"].values() if a["state"] in ("offline", "failed") and d.get("agent") in (None, a["id"])]
            if back and d.get("seen") is not None and {(x["project"], x["agent"], x["pick_up"]) for x in d["seen"]} != {(p["id"], a["id"], a["can"]["pick_up"]) for p, a in back}:
                raise Refused("The agents or their conversations changed, so nothing was started. Choose Reconnect again to review them.")
            if not back:
                raise Refused("Nothing to reconnect. Every agent is connected or starting.")
            for p, a in back:
                a.update(state="listening", detail="", attention=False)
                a["can"].update(reopen=False, use_window=False, show=a["kind"] != "local")
                a["why"].update(reopen="It is not offline.", use_window="It can run without a window." if a["kind"] != "local" else "A local model has no window.")
                p["can"]["restore"] = any(x["state"] in ("offline", "failed") for x in p["agents"].values())
                p["why"].update({} if p["can"]["restore"] else {"restore": "Nothing to reconnect. Every agent is connected or starting."})
            self.changed()
            if path.endswith("all"):
                return {"restored": len(back), "problems": []}
        elif path == "/api/setup/done":
            s["setup"]["done"] = True
        elif path in ("/api/accounts/check", "/api/accounts/sign-in"):
            a = next((a for a in s["accounts"] if a["id"] == d.get("id")), None)
            can = "check" if path.endswith("check") else "sign_in"
            if not a or not a["can"][can]:
                raise Refused(a["why"][can] if a else "There is no such account.")
            self.account(a["id"], "checking" if can == "check" else "signing_in")
            self.later(a["id"], a["status"] if can == "check" else "ready", 1.5 if can == "check" else 4)
        elif path == "/api/connections/test":
            return self.look(d)[0]
        elif path == "/api/connections/save":
            r = self.save(d)
            samples.refresh(s)
            self.changed()
            return r
        elif path == "/api/connections/remove":
            c = self.find(d.get("id"))
            used = next((p["name"] for p in s["projects"] for a in p["agents"].values() if a["provider"] == c["id"]), None)
            if used or not c["can"]["remove"]:
                raise Refused("An agent in %s uses it. Remove that agent first." % used if used else c["why"]["remove"])
            s["connections"].remove(c)
            samples.refresh(s)
        elif path == "/api/openrouter/save":
            key = str(d.get("key") or "").strip()
            if key not in samples.fake_openrouter.KEYS:
                raise Refused("Paste your OpenRouter key." if not key else "OpenRouter does not accept this key. Nothing was saved." if key.startswith("sk-or-") else "An OpenRouter key starts with sk-or-. This is another one, so it was not sent anywhere.")
            self.router(*samples.ROUTER["openrouter-checking"])
            self.after(2, lambda: self.router("ready", "Ready", True, key))
        elif path == "/api/openrouter/check":
            now = s["openrouter"]
            self.router(*samples.ROUTER["openrouter-checking"])
            self.after(1.5, lambda: self.router(None, now))
        elif path == "/api/openrouter/remove":
            self.router(*samples.ROUTER["openrouter-none"])
        elif path == "/api/projects" and not s["projects"]:
            if d.get("vault") and self.name == "vault-fails":
                raise Refused(NOT_ALLOWED)
            s["projects"] = [p for p in samples.build("board")["projects"] if p["mode"] == "pair"]      # any project will do, to see where it leads
            if d.get("vault"):
                samples.give_vault(s["projects"][0])
            self.changed()
            return {"id": s["projects"][0]["id"]}
        else:
            return {"ok": True, "id": 1, "path": "/Users/you/Example"}
        self.changed()
        return {"ok": True}


def index():
    rows = "".join("<li><b>%s</b> %s: <a href='/sample/%s/first'>first run</a>, <a href='/sample/%s/settings'>board in use</a>%s</li>" % (
        n, html.escape(what), n, n, "<br><small>%s</small>" % html.escape(tip) if tip else "") for n, (what, _, _, tip) in samples.SAMPLES.items())
    return "<!DOCTYPE html><meta charset=utf-8><title>Samples</title><style>body{font:16px/1.6 -apple-system,sans-serif;max-width:46em;margin:2em auto;padding:0 1em}li{margin:.5em 0}pre{white-space:pre-wrap}</style><h1>Samples</h1><ul>%s</ul><pre>%s</pre>" % (
        rows, html.escape(__doc__.split("answers:\n")[1]))


class Handler(BaseHTTPRequestHandler):
    sample = None

    def log_message(self, *a):
        pass

    def send(self, code, data, kind="application/json", **headers):
        data = data if isinstance(data, bytes) else data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self.send_response(code)
        for k, v in dict({"Content-Type": kind + "; charset=utf-8", "Content-Length": str(len(data)), "Cache-Control": "no-store"}, **headers).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        s, parts = self.sample, self.path.strip("/").split("/")
        if self.path in ("/", "/?browser"):
            page = PAGE.read_text(encoding="utf-8").replace("{{name}}", NAME)
            return self.send(200, page.replace("<head>", "<head>" + WINDOW, 1) if self.path == "/" and s.update else page, "text/html")
        if self.path == "/samples":
            return self.send(200, index(), "text/html")
        if parts[0] == "sample" and len(parts) == 3 and parts[1] in samples.SAMPLES:
            s.show(parts[1], parts[2] == "first")
            return self.send(302, b"", Location="/")
        if self.path == "/preview/update":
            with s.cond:
                return self.send(200, s.update)
        if self.path == "/api/state":
            with s.cond:
                return self.send(200, s.state)
        if self.path == "/api/openrouter/models":
            with s.cond:
                r = s.state["openrouter"]
                return self.send(200, {"listed": r["listed"], "note": r["note"], "models": samples.openrouter()[1] if r["models"] else []})
        if self.path != "/api/events":
            return self.send(404, {})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        seen = None
        try:
            while True:
                with s.cond:
                    s.cond.wait_for(lambda: s.version != seen, 15)
                    seen, text = s.version, json.dumps(s.state)
                self.wfile.write(("data: %s\n\n" % text).encode())
                self.wfile.flush()
        except OSError:
            pass

    def do_POST(self):
        text = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        d = json.loads(text or "{}")
        odd = "" if self.headers.get("X-Board") else "MISSING X-Board"
        try:
            with self.sample.cond:
                answer = self.sample.post(self.path, d)
        except Refused as e:      # what was refused can hold anything, a password in an address too, so it is not repeated here
            print("POST", self.path.split("?")[0], "refused", odd, flush=True)
            return self.send(400, {"error": str(e)})
        print("POST", self.path.split("?")[0], "accepted", odd, flush=True)      # not what was sent: it can be a note, a path or a key
        self.send(200, answer)


def watch(sample):
    seen = sample.file.stat().st_mtime
    while sample.file:
        time.sleep(0.5)
        try:
            if sample.file.stat().st_mtime != seen:
                seen = sample.file.stat().st_mtime
                sample.show("file", file=sample.file)
        except (OSError, ValueError, AttributeError) as e:
            print("Not shown yet:", e, flush=True)


def main(args):
    if "-h" in args or "--help" in args:
        return print(__doc__)
    if "--list" in args:
        return print("\n".join("%-16s %s%s" % (n, what, ". " + tip if tip else "") for n, (what, _, _, tip) in samples.SAMPLES.items()))
    name = next((a for a in args if not a.startswith("-")), "board")
    if name in samples.SAMPLES:
        Handler.sample = Sample(name, False if "--settings" in args else None)
    elif Path(name).is_file():
        Handler.sample = Sample("file", file=Path(name))
        threading.Thread(target=watch, args=(Handler.sample,), daemon=True).start()
    else:
        sys.exit("There is no sample or file called %s. See: python3 tools/preview.py --list" % name)
    print("http://127.0.0.1:%d\nOther samples: http://127.0.0.1:%d/samples" % (PORT, PORT), flush=True)
    local_server.LocalServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
