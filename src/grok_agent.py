#!/usr/bin/env python3
"""Runs Grok Build for the board, in the agent's own terminal.

    grok_agent.py work ...            one agent, started by the script the app writes for it
    grok_agent.py signed-in COMMAND   ends with 0 if someone is signed in, 1 if not, 127 if there is no such command
    grok_agent.py models COMMAND      the models this account offers, as JSON

Grok has no hook that can say yes for the owner. It speaks the open Agent Client Protocol (ACP) instead: JSON lines on its
input and output, on which it asks before it acts. So this program stands between Grok and the terminal. It gives Grok the
board, passes its questions to the app, and shows what it does.

A question gets a yes only when the owner gave it, and only for that one action. Grok's way to allow everything is never used.
"""
import argparse
import collections
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import approvals  # noqa: E402
import limits  # noqa: E402
import permission_hook  # noqa: E402

START = 60               # seconds Grok gets for each step before its first turn
AGAIN = float(os.environ.get("BOARD_GROK_AGAIN", "3"))      # seconds between two tries to reach the app
BUSY = float(os.environ.get("BOARD_GROK_BUSY", "60"))      # seconds before one more try after an answer that can mean a short wait or a limit
SIGNED_OUT, FAILED = 121, 122      # how it ends when it never got as far as the conversation, which may be fine
WAYS = ("cached_token", "xai.api_key")      # how Grok says that it can start. The person's own sign-in comes first: a key can cost extra
BOARD_TOOL = re.compile(r"board__[a-z]+(_[a-z]+)*")      # how Grok names the board's own tools
CLIENT = {"protocolVersion": 1, "clientInfo": {"name": "rookturn", "title": "RookTurn", "version": "1"},
          "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}
REFUSED = "The action you asked for was not allowed. %s Carry on with the rest of your work."
GO_ON = "Go on with what you were doing."
TYPED = "Grok gets this when its turn ends. To reach it sooner, send it a message on the board."


class Problem(Exception):
    """Written for the owner."""


class SignedOut(Problem):
    pass


class Lost(Problem):
    """The earlier conversation cannot be opened. Only then does the start script begin a new one."""


class Said(Exception):
    """Grok answered with an error: its code, its words, and the status its model's server gave, if any."""
    def __init__(self, e):
        e = e if isinstance(e, dict) else {"message": str(e)}
        data = e.get("data")
        inner = data if isinstance(data, dict) else {"message": data}
        self.code, self.status = e.get("code"), inner.get("http_status")
        super().__init__(str(inner.get("message") or inner.get("detail") or e.get("message") or "no reason given"))


# ---------- speaking with Grok ----------
class Grok:
    """One running Grok. asked(method, params) answers what it asks, told(method, params) hears what it says."""
    def __init__(self, command, args=(), asked=None, told=lambda method, params: None):
        path = shutil.which(os.path.expanduser(command))
        if not path:
            raise FileNotFoundError(command)
        self.asked, self.told, self.lock, self.waiting, self.count, self.over = asked, told, threading.Lock(), {}, 0, False
        self.last = collections.deque(maxlen=20)      # what it printed beside the protocol, in case it cannot start
        env = {k: v for k, v in os.environ.items() if not k.startswith("BOARD_")}      # how to reach the app is not Grok's business
        # A session of its own: nothing that Grok runs can reach the terminal in which the owner may answer.
        self.p = subprocess.Popen([path, "--no-auto-update", "agent", "--no-leader", *args, "stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, start_new_session=True)
        threading.Thread(target=self.read, daemon=True).start()
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        for line in self.p.stderr:
            self.last.append(line.decode("utf-8", "replace").strip())

    def read(self):
        for line in self.p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if m.get("method") and "id" in m:
                threading.Thread(target=self.reply, args=(m,), daemon=True).start()      # an answer can take as long as the owner does
            elif m.get("method"):
                self.told(m["method"], m.get("params") or {})
            else:
                with self.lock:
                    box = self.waiting.pop(m.get("id"), None)
                if box:
                    box.put(m)
        with self.lock:
            self.over, left, self.waiting = True, list(self.waiting.values()), {}
        for box in left:
            box.put(None)

    def reply(self, m):
        try:
            out = self.asked(m["method"], m.get("params") or {}) if self.asked else None
        except Exception as e:      # whatever went wrong, it is not a yes
            print("Grok's question could not be passed on: %s" % type(e).__name__, file=sys.stderr)
            out = None
        self.send({"id": m["id"], "result": out} if out is not None else {"id": m["id"], "error": {"code": -32601, "message": "This app does not take questions here. Use the board tool ask_owner."}})

    def send(self, m):
        try:
            with self.lock:
                self.p.stdin.write(json.dumps(dict(m, jsonrpc="2.0")).encode() + b"\n")
                self.p.stdin.flush()
        except (OSError, ValueError):
            pass      # it has ended; whoever waits for an answer is told

    def ask(self, method, params, seconds=None):
        box = queue.Queue()
        with self.lock:
            if self.over:
                raise Problem("Grok has ended.")
            self.count += 1
            n, self.waiting[self.count] = self.count, box
        self.send({"id": n, "method": method, "params": params})
        try:
            m = box.get(timeout=seconds)
        except queue.Empty:
            raise Problem("Grok did not answer in time.")
        if m is None:
            raise Problem("Grok ended unexpectedly." + (" It said: " + clean(self.last[-1])[:300] if self.last else ""))
        if "error" in m:
            raise Said(m["error"])
        return m.get("result") or {}

    def end(self, session=""):
        """Ask it to end, and stay until it has: an agent that still runs must not look as if it had gone."""
        if session:
            self.send({"method": "session/cancel", "params": {"sessionId": session}})
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            self.p.wait()


def ways(hello):
    """How this Grok can start without asking anyone to sign in, the preferred way first."""
    has = [m.get("id") for m in hello.get("authMethods") or [] if isinstance(m, dict)]
    return [w for w in WAYS if w in has]


def models(hello):
    """The models it offers, each with its effort levels: [{id, name, efforts, effort}]."""
    out = []
    for m in ((hello.get("_meta") or {}).get("modelState") or {}).get("availableModels") or []:
        about = m.get("_meta") or {}
        levels = [e.get("value") for e in about.get("reasoningEfforts") or [] if isinstance(e, dict)] or (["low", "medium", "high", "xhigh"] if about.get("supportsReasoningEffort") else [])
        out.append({"id": m.get("modelId"), "name": m.get("name") or m.get("modelId"), "efforts": levels, "effort": about.get("reasoningEffort")})
    return out


# ---------- what the owner sees ----------
def clean(text):
    """Without anything that could move the cursor, change colors or turn a line around."""
    return "".join(ch for ch in str(text) if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cs", "Co", "Cn") and not "\u202a" <= ch <= "\u202e" and not "\u2066" <= ch <= "\u2069")


def wish(call):
    """What Grok wants to do, in the words of Claude's hook, which the app knows how to show whole."""
    raw = call.get("rawInput")
    raw = dict(raw) if isinstance(raw, dict) else {"input": raw} if raw is not None else {}
    if not raw:
        return {"tool_name": "Other", "tool_input": {k: v for k, v in call.items() if k != "_meta"}}
    kind, title = raw.pop("variant", None), str(call.get("title") or "")
    if kind == "Bash" and raw.get("command"):
        raw["run_in_background"] = raw.pop("is_background", None)
        return {"tool_name": "Bash", "tool_input": raw}
    if kind == "Write" and raw.get("file_path"):
        return {"tool_name": "Write", "tool_input": raw}
    if kind == "SearchReplace" and raw.get("file_path"):
        return {"tool_name": "Edit", "tool_input": raw}
    if raw.get("tool_name") and set(raw) <= {"tool_name", "tool_input"}:
        return {"tool_name": str(raw["tool_name"]), "tool_input": raw.get("tool_input")}
    return {"tool_name": str(call.get("kind") or "other").capitalize(), "tool_input": dict({"what": title}, **raw)}


def options(params):
    """{kind: id} of the answers Grok takes."""
    return {o.get("kind"): o.get("optionId") for o in reversed(params.get("options") or []) if isinstance(o, dict)}


class Agent:
    def __init__(self, cli):
        self.cli, self.grok, self.session, self.refused = cli, None, "", ""
        self.asks = os.environ.get("BOARD_HOOK_URL") or ""      # set for an agent without a window: the app asks
        self.printing, self.asking, self.fresh, self.shown, self.calls = threading.Lock(), threading.Lock(), True, set(), {}
        self.typed, self.answer, self.busy = queue.Queue(), None, False
        self.did = self.over_limit = False      # whether this turn got as far as a first step, and whether its last error was one of a limit
        self.running, self.broke_off = set(), False      # the steps it is on, and whether its turn was ended for a message from the owner

    # ---------- the window ----------
    def say(self, text, end="\n"):
        with self.printing:
            print(("" if self.fresh else "\n") + clean(text), end=end, flush=True)
            self.fresh = True

    def stream(self, text):
        text = clean(text)
        if text:
            with self.printing:
                print(text, end="", flush=True)
                self.fresh = text.endswith("\n")

    def keys(self):
        """What is typed in the window: the answer to a question, or a message for Grok."""
        for line in sys.stdin:
            box = self.answer
            if box:
                box.put(line)
            elif line.strip():
                self.typed.put(line.strip())
                if self.busy:
                    self.say(TYPED)

    # ---------- the board ----------
    def hook(self, kind, what, seconds=25):
        """Tell the app something. None if it cannot be reached."""
        try:
            return self.post("%s/api/hook/%s?project=%d&agent=%s" % (self.cli.url, kind, self.cli.project, self.cli.agent), what, seconds)
        except (OSError, ValueError):
            return None

    @staticmethod
    def post(url, what, seconds=None):
        web = urllib.request.OpenerDirector()      # past any proxy, and without loading certificates
        for handler in (urllib.request.HTTPHandler, urllib.request.HTTPDefaultErrorHandler, urllib.request.HTTPErrorProcessor):
            web.add_handler(handler())
        req = urllib.request.Request(url, method="POST", data=json.dumps(what).encode(), headers={"Content-Type": "application/json", "X-Board": "1"})
        with web.open(req, timeout=seconds) if seconds else web.open(req) as r:
            return json.loads(r.read())

    # ---------- what Grok says and asks ----------
    def told(self, method, params):
        u = params.get("update") or {}
        kind = u.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update") and not u.get("status"):      # a question may name only the call, not what it is
            self.calls[u.get("toolCallId")] = dict(self.calls.get(u.get("toolCallId")) or {}, **{k: v for k, v in u.items() if v})
        if kind == "agent_message_chunk":
            self.stream((u.get("content") or {}).get("text") or "")
        elif kind in ("tool_call", "tool_call_update"):
            self.running.add(u.get("toolCallId"))
            self.did = True
            call, name = u.get("toolCallId"), str((u.get("rawInput") or {}).get("tool_name") or "") if isinstance(u.get("rawInput"), dict) else ""
            if kind == "tool_call_update" and u.get("title") and call not in self.shown:      # the first word has only the tool's own name
                self.shown.add(call)
                self.say("• " + ("Board: " + name[7:].replace("_", " ") if BOARD_TOOL.fullmatch(name) else str(u["title"])[:300]))
            if u.get("status") == "failed":
                self.say("  That did not work.")
            if u.get("status") in ("failed", "completed"):
                self.calls.pop(call, None)
                self.shown.discard(call)
                self.running.discard(call)
                self.between()
        elif kind == "auto_compact_completed":      # it no longer has all the board told it
            self.hook("start", {}, 5)

    def between(self):
        """A step is done. Grok takes a new message only after its turn, so if the owner wrote or paused work, end the turn here: what it did stays in the conversation, and it goes on with what it is told."""
        if self.busy and not self.running and not self.broke_off and not self.refused and (self.hook("notes", {}, 5) or {}).get("waiting"):
            self.broke_off = True
            self.grok.send({"method": "session/cancel", "params": {"sessionId": self.session}})

    def asked(self, method, params):
        if method != "session/request_permission":
            return None
        can, call = options(params), params.get("toolCall") or {}
        call = dict(self.calls.get(call.get("toolCallId")) or {}, **{k: v for k, v in call.items() if v})
        raw = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else {}
        if raw.get("variant") in ("MCPTool", "UseTool") and BOARD_TOOL.fullmatch(str(raw.get("tool_name") or "")):
            yes, why = True, ""      # the board's own tools need no permission
        else:
            yes, why = self.permission(wish(call))
        if yes and can.get("allow_once"):
            return {"outcome": {"outcome": "selected", "optionId": can["allow_once"]}}
        self.refused = why or approvals.NO
        self.say("  Not allowed.")
        return {"outcome": {"outcome": "selected", "optionId": can["reject_once"]} if can.get("reject_once") else {"outcome": "cancelled"}}

    def permission(self, d):
        """(whether the owner said yes, what to tell Grok if not)"""
        if self.asks:
            try:
                r = self.post(self.asks, d)
            except (OSError, ValueError):
                return False, permission_hook.CLOSED
            if r.get("answer") != "window":
                return r.get("answer") == "allow", str(r.get("message") or "")
        with self.asking:      # one question at a time
            what = approvals.describe(d)
            self.hook("needs", {"message": "Grok asks for permission: %s" % (what or {"title": "an action"})["title"]})
            self.say("\n%s\n\n%s\n%s\n" % ((what["title"], what["text"], what["said"]) if what else (d["tool_name"], json.dumps(d["tool_input"], indent=2), "")))
            self.answer = queue.Queue()
            self.say("Allow this once? Type yes and press Return. Anything else means no: ", end="")
            try:
                yes = self.answer.get().strip().lower() in ("y", "yes")
            finally:
                self.answer = None
                self.hook("clear", {})
            return yes, "" if yes else approvals.NO

    # ---------- working ----------
    def start(self):
        c = self.cli
        try:
            self.grok = Grok(c.command, (["-m", c.model] if c.model else []) + c.more, self.asked, self.told)
        except OSError:
            raise Problem("Grok could not be started. Is %s installed?" % c.command)
        hello = self.grok.ask("initialize", CLIENT, START)
        way = ways(hello)
        if not way:
            raise SignedOut("Grok is not signed in. Sign in to it in the app's settings, then reconnect this agent.")
        self.grok.ask("authenticate", {"methodId": way[0], "_meta": {"headless": True}}, START)
        where = {"cwd": os.getcwd(), "mcpServers": [{"name": "board", "command": c.python, "args": [c.board, "--url", c.url, "--project", str(c.project), "--agent", c.agent], "env": []}]}
        if c.resume:
            has = (hello.get("agentCapabilities") or {}).get("sessionCapabilities") or {}
            try:
                made = self.grok.ask("session/resume" if "resume" in has else "session/load", dict(where, sessionId=c.resume), START)
            except (Problem, Said) as e:
                raise Lost(str(e))
            self.session = c.resume
        else:
            made = self.grok.ask("session/new", where, START)
            self.session = str(made["sessionId"])
        self.choose(made)
        self.hook("seen", {"session_id": self.session})      # so the board can offer this conversation again

    def choose(self, made):
        """The model and effort the owner picked. Grok's own switches do not always count, so what it says is what counts."""
        c = self.cli
        now = {o.get("category") or o.get("id"): o for o in made.get("configOptions") or [] if isinstance(o, dict)}
        model = (now.get("model") or {}).get("currentValue") or (made.get("models") or {}).get("currentModelId")
        if c.model and model != c.model:
            new = self.grok.ask("session/set_config_option", {"sessionId": self.session, "configId": (now.get("model") or {}).get("id") or "model", "value": c.model}, START)
            now = {o.get("category") or o.get("id"): o for o in new.get("configOptions") or [] if isinstance(o, dict)}
        level = now.get("thought_level")
        if c.effort and (level or {}).get("currentValue") != c.effort:
            try:
                self.grok.ask("session/set_config_option", {"sessionId": self.session, "configId": (level or {}).get("id") or "reasoning_effort", "value": c.effort}, START)
            except Said:
                self.say("Grok does not take the effort level %s for this model, so it uses its own." % c.effort)

    def turn(self, text):
        """One turn. Returns None when it ended by itself, or (a reason in approvals.PAUSED, what else the owner should know)."""
        self.refused, self.busy, self.broke_off, self.did = "", True, False, False
        self.running.clear()
        try:
            why = self.grok.ask("session/prompt", {"sessionId": self.session, "prompt": [{"type": "text", "text": text}]}).get("stopReason")
        except Said as e:
            if e.code == -32000 or e.status == 401:
                return "sign_in", "Sign in to it again in the app's settings."
            said = limits.grok(e.code, e.status, clean(e))
            self.over_limit = said == "wait"
            return said or ("wait" if e.status == 429 else "error"), "It says: " + clean(e)[:300]
        finally:
            self.busy = False
            self.say("")
        return ("declined", "It ended its turn without doing the work.") if why == "refusal" else None

    def still(self):
        """If Grok has died, there is nothing left to wait for."""
        if self.grok.over:
            raise Problem("Grok ended unexpectedly.")

    def pause(self):
        self.still()
        time.sleep(AGAIN)

    def heard(self, board=True):
        """What the owner types in the window, or writes to it on the board, however long that takes."""
        while True:
            try:
                return self.typed.get(timeout=1)
            except queue.Empty:
                self.still()
            new = (self.hook("notes", {"take": True}, 5) or {}).get("text") if board else ""
            if new:
                return new

    def typed_within(self, seconds):
        """What the owner types in this time, or None."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                return self.typed.get(timeout=min(1, max(0.05, end - time.monotonic())))
            except queue.Empty:
                self.still()

    def next(self):
        """What Grok gets after a turn: what the owner typed, why something was refused, or the board's reminder. None: nothing yet."""
        if not self.typed.empty():
            return self.typed.get()
        if self.refused:
            while self.refused == permission_hook.CLOSED and self.hook("clear", {}) is None:      # asking again would only be refused again
                self.pause()
            return REFUSED % self.refused
        if self.broke_off:
            return (self.hook("notes", {"take": True}) or {}).get("text") or GO_ON
        while True:
            said = self.hook("stop", {})
            if said is not None:
                return said.get("reason")
            self.pause()      # the app is closed or restarting

    def work(self):
        threading.Thread(target=self.keys, daemon=True).start()
        self.start()
        text, again = self.cli.prompt, False
        while True:
            problem = self.turn(text)
            self.still()
            if problem and problem[0] == "wait":      # too busy for a moment, or a limit that it does not call one. The second time in a row it counts
                if not again:
                    again = True
                    self.say("Grok is too busy. %s It is asked again in a moment." % problem[1])
                    text = self.typed_within(BUSY) or (approvals.TRY_AGAIN if self.did else text)
                    continue
                problem = "limit" if self.over_limit else "error", problem[1]
            again = False
            if problem:
                self.say("%s. %s\n%s" % (approvals.PAUSED[problem[0]], problem[1], approvals.GO_ON))
                self.hook("needs", {"paused": problem[0], "message": problem[1]})
            text = None if problem else self.next()
            text = text or self.heard(not problem)      # after a limit or without a sign-in it could not answer
            if problem:
                self.hook("clear", {})
            if problem and problem[0] == "sign_in":      # the one that runs may still hold the old sign-in, so a new one opens the same conversation
                self.grok.end(self.session)
                self.cli.resume = self.session
                self.start()


def main():
    ap = argparse.ArgumentParser()
    how = ap.add_subparsers(dest="how", required=True)
    for name in ("signed-in", "models"):
        how.add_parser(name).add_argument("command")
    w = how.add_parser("work")
    for name in ("command", "url", "agent", "prompt", "board"):
        w.add_argument("--" + name, required=True)
    w.add_argument("--project", type=int, required=True)
    for name in ("model", "effort", "resume"):
        w.add_argument("--" + name, default="")
    w.add_argument("more", nargs="*")
    cli = ap.parse_args()
    cli.python = sys.executable or "/usr/bin/python3"
    if cli.how != "work":
        try:
            g = Grok(cli.command)
        except OSError:
            sys.exit(127)
        try:
            hello = g.ask("initialize", CLIENT, 15)
        except (Problem, Said):
            sys.exit(2)
        finally:
            g.end()
        if cli.how == "models":
            print(json.dumps(models(hello)))
        sys.exit(0 if ways(hello) else 1)
    one = Agent(cli)

    def leave(*_):
        raise SystemExit(0)
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, leave)
    code = 0
    try:
        one.work()
    except (Problem, Said) as e:
        one.say("Grok could not start or go on. %s" % e)
        code = 1 if isinstance(e, Lost) else SIGNED_OUT if isinstance(e, SignedOut) else FAILED
    finally:
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)      # it is already ending
        if one.grok:
            one.grok.end(one.session)
    sys.exit(code)


if __name__ == "__main__":
    main()
