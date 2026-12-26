#!/usr/bin/env python3
"""A stand-in for Grok Build, as version 2.0.25 answered when it was tried without an account: fake_grok.py DIR [Grok's own arguments].

It speaks the Agent Client Protocol on its input and output and starts the board tools it is given, as Grok does.

Files in DIR change what happens: grok-out (nobody is signed in), grok-lost (no earlier conversation can be opened), grok-models (JSON, what it offers).
do-AGENT holds the steps of its next turn, a JSON list. Without it, a turn listens to the board. {"tool": NAME, "args": {}} calls a board tool,
{"ask": {...}} asks for permission with this tool call and then does it, {"say": TEXT} writes, {"compact": 1} shortens the conversation, {"question": 1}
asks the person, {"error": {...}} ends the turn with an error.
What happened is in heard-AGENT (JSON, one line each): how it was started, what it was told, and what it was allowed to do.
"""
import json, os, subprocess, sys, threading, time, uuid
from pathlib import Path

home, args = Path(sys.argv[1]), sys.argv[2:]
(home / ("pid-%d" % os.getpid())).touch()
out, lock, waiting, stopped = sys.stdout, threading.Lock(), {}, threading.Event()
me, session, board, now = "nobody", "", None, {"model": args[args.index("-m") + 1] if "-m" in args else "grok-build", "effort": "medium"}
MODELS = [{"modelId": "default", "name": "Auto"}, {"modelId": "grok-build", "name": "Grok Build", "_meta": {"supportsReasoningEffort": True, "reasoningEfforts": [{"value": v} for v in ("low", "medium", "high")], "reasoningEffort": "medium"}},
          {"modelId": "grok-fast", "name": "Grok Fast"}, {"modelId": "other-large", "name": "Other Large", "_meta": {"supportsReasoningEffort": True}}]
offered = json.loads((home / "grok-models").read_text()) if (home / "grok-models").exists() else MODELS
signed_in = not (home / "grok-out").exists()


def reaches_terminal():
    try: os.close(os.open("/dev/tty", os.O_RDWR)); return True
    except OSError: return False
def note(**what):
    with open(home / ("heard-" + me), "a") as f: f.write(json.dumps(what) + "\n")
def send(**m):
    with lock: out.write(json.dumps(dict(m, jsonrpc="2.0")) + "\n"); out.flush()
def tell(**u): send(method="session/update", params={"sessionId": session, "update": u})
def ask(method, params):
    n = "q" + uuid.uuid4().hex[:6]; got = waiting[n] = [threading.Event(), None]; send(id=n, method=method, params=params)
    while not got[0].wait(0.1):
        if stopped.is_set(): return None
    return got[1]
def options():
    levels = [x["value"] for x in next((m for m in offered if m["modelId"] == now["model"]), {}).get("_meta", {}).get("reasoningEfforts", [])]
    return [{"id": "model", "category": "model", "currentValue": now["model"]}] + ([{"id": "reasoning_effort", "category": "thought_level", "currentValue": now["effort"], "options": [{"value": v} for v in levels]}] if levels else [])


class Board:
    """The board tools, over their own connection."""
    def __init__(self, s):
        self.p = subprocess.Popen([s["command"], *s["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=dict(os.environ, **{e["name"]: e["value"] for e in s["env"]})); self.n, self.got, self.new = 0, {}, threading.Condition()
        threading.Thread(target=self.read, daemon=True).start(); self.send("initialize", {}); self.send("tools/list", {})
    def read(self):
        for line in self.p.stdout:
            m = json.loads(line)
            if "id" in m:
                with self.new: self.got[m["id"]] = m; self.new.notify_all()
    def send(self, method, params): self.n += 1; self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n"); self.p.stdin.flush(); return self.n
    def call(self, name, given):
        i = self.send("tools/call", {"name": name, "arguments": given})
        with self.new:
            while i not in self.got:
                if stopped.is_set(): self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": i}}) + "\n"); self.p.stdin.flush(); return None
                self.new.wait(0.1)
        return self.got[i]["result"]["content"][0]["text"]


CHOICES = [{"optionId": "always-allow", "name": "always", "kind": "allow_always"}, {"optionId": "allow-once", "name": "Yes", "kind": "allow_once"}, {"optionId": "reject-once", "name": "No", "kind": "reject_once"}]
def allowed(call):
    call = dict({"toolCallId": "call_" + uuid.uuid4().hex[:6]}, **call); tell(sessionUpdate="tool_call", toolCallId=call["toolCallId"], title="use_tool", rawInput={"tool_name": "?"}); tell(sessionUpdate="tool_call_update", **{k: v for k, v in call.items() if k != "bare"})
    r = ask("session/request_permission", {"sessionId": session, "toolCall": {"toolCallId": call["toolCallId"]} if call.get("bare") else call, "options": CHOICES}); picked = ((r or {}).get("result") or {}).get("outcome", {}).get("optionId"); note(answered=picked, call=call.get("title")); return picked == "allow-once"
def turn(rid, text):
    """As the real one: a no ends the whole turn, and so does a cancel."""
    note(told=text); stopped.clear(); f = home / ("do-" + me); steps = [{"tool": "wait"}]
    if f.exists(): steps = json.loads(f.read_text()); f.unlink()
    for s in steps:
        if "say" in s: tell(sessionUpdate="agent_message_chunk", content={"type": "text", "text": s["say"]})
        elif "compact" in s: send(method="_x.ai/session_notification", params={"sessionId": session, "update": {"sessionUpdate": "auto_compact_completed"}})
        elif "question" in s: note(question=ask("cursor/ask_question", {"questions": []}))
        elif "work" in s: call = "call_" + uuid.uuid4().hex[:6]; tell(sessionUpdate="tool_call", toolCallId=call, title=s["work"]); time.sleep(s.get("seconds", 0)); tell(sessionUpdate="tool_call_update", toolCallId=call, status="completed"); note(worked=s["work"]); stopped.wait(1)
        elif "error" in s: return send(id=rid, error=s["error"])
        elif "tool" in s:
            name = "board__" + s["tool"]
            if not allowed({"title": name, "kind": "other", "rawInput": {"variant": "MCPTool", "tool_name": name, "tool_input": s.get("args", {})}}): return send(id=rid, result={"stopReason": "cancelled"})
            said = board.call(s["tool"], s.get("args", {})); note(board=s["tool"], said=said)
        elif not allowed(s["ask"]): return send(id=rid, result={"stopReason": "cancelled"})
        if stopped.is_set(): return send(id=rid, result={"stopReason": "cancelled"})
    send(id=rid, result={"stopReason": "end_turn"})


for line in sys.stdin:
    m = json.loads(line); method, p, rid = m.get("method"), m.get("params") or {}, m.get("id")
    if method is None:
        if rid in waiting: waiting[rid][1] = m; waiting[rid][0].set()
    elif method == "initialize":
        send(id=rid, result={"protocolVersion": 1, "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"list": {}, "resume": {}, "close": {}}}, "authMethods": ([{"id": "cached_token"}] if signed_in else []) + [{"id": "grok.com", "name": "Grok Build"}],
                             "_meta": {"agentVersion": "2.0.25", "modelState": {"currentModelId": now["model"], "availableModels": offered if signed_in else MODELS[:1]}}})
    elif method == "authenticate": send(id=rid, result={}) if signed_in and p.get("methodId") == "cached_token" else send(id=rid, error={"code": -32000, "message": "Authentication required"})
    elif method in ("session/new", "session/resume") and "mcpServers" not in p: send(id=rid, error={"code": -32602, "message": "Invalid params", "data": "missing field `mcpServers`"})
    elif method in ("session/new", "session/resume"):
        kept = home / ("grok-session-" + str(p.get("sessionId")))
        if method == "session/resume" and ((home / "grok-lost").exists() or not kept.exists()): send(id=rid, error={"code": -32603, "message": "Path not found.", "data": {"detail": "No such file or directory (os error 2)", "code": "FS_NOT_FOUND"}}); continue
        session = p.get("sessionId") or str(uuid.uuid4()); (home / ("grok-session-" + session)).touch(); s = p["mcpServers"][0]; me = s["args"][s["args"].index("--agent") + 1]
        note(started=args, session=session, resumed=method == "session/resume", cwd=p["cwd"], board_env=[k for k in os.environ if k.startswith("BOARD_")], terminal=reaches_terminal()); board = Board(s); send(id=rid, result=dict({"configOptions": options()}, **({} if method == "session/resume" else {"sessionId": session})))
    elif method == "session/set_config_option":
        good = p["value"] in ([x["modelId"] for x in offered] if p["configId"] == "model" else [o["value"] for o in (options() + [{}])[1].get("options", [])])
        if good: now["model" if p["configId"] == "model" else "effort"] = p["value"]; note(set=p["configId"], to=p["value"]); send(id=rid, result={"configOptions": options()})
        else: send(id=rid, error={"code": -32602, "message": "Invalid params", "data": "%s does not list %s" % (p["configId"], p["value"])})
    elif method == "session/prompt": threading.Thread(target=turn, args=(rid, p["prompt"][0]["text"]), daemon=True).start()
    elif method == "session/cancel": stopped.set()
if board: board.p.stdin.close(); board.p.wait()      # it says goodbye to the board
