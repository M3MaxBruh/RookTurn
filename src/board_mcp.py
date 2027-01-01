#!/usr/bin/env python3
"""The board tools, as Claude Code and Codex see them (an MCP server over stdio).

done, open_board and wait do not return until this agent has something to do.
That is the whole trick: a handoff wakes the other agent at once, and nobody
polls or spends tokens while waiting.
"""
import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--url", required=True)
ap.add_argument("--project", type=int, required=True)
ap.add_argument("--agent", required=True)
cli = ap.parse_args()

# Plain web calls to this Mac, past any proxy. Python's usual opener also loads certificates each time, and Python crashes
# when the agent closes at that moment.
web = urllib.request.OpenerDirector()
for handler in (urllib.request.HTTPHandler, urllib.request.HTTPDefaultErrorHandler, urllib.request.HTTPErrorProcessor):
    web.add_handler(handler())

NUM = {"type": "integer", "description": "The To Do number, without the #"}
TEXT, NAMES = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
WHO = {"type": "string", "description": "An agent id, as listed on the Team line, such as claude, codex-2 or local-1"}


def tool(name, text, props=None, required=()):
    return {"name": name, "description": text,
            "inputSchema": {"type": "object", "properties": props or {}, "required": list(required), "additionalProperties": False}}


TOOLS = [
    tool("wait", "Listen to the board. Returns the moment you have something to do: your turn, an open board, a message from the owner, something the owner finished, or a pause. It can take minutes or hours; that is normal, so let it run. Never end your turn without calling wait, done or open_board."),
    tool("done", "Press your side of the clock: send a message and hand over control. Then listens, and returns when it is your turn again. In a pair it goes to the other agent; if someone directs the team, a member hands back to the director and the director says who with to. A message can have 4,000 characters at most, or 200 during planning. A longer one is refused, not cut.",
         {"message": {"type": "string"}, "to": dict(WHO, description="Director only: the id of the member who takes control"),
          "first_control": dict(WHO, description="Planning in a pair only: the id of who you think should take control first")}, ["message"]),
    tool("open_board", "Give up control when you have no message to send, so the board rests until someone has work. In a pair either of you can then take it; in a directed team only the director opens the board. Then listens, and returns when you have something to do."),
    tool("ask_members", "While you have control, ask one or more other agents to look into things for you, all at the same time. They only read; you keep control and can carry on. Good for tracing a problem in several places, or for a fresh review before you finish. In a team only the director can use it.",
         {"tasks": {"type": "array", "items": {"type": "object", "properties": {"member": WHO, "task": {"type": "string", "description": "One clear question, with the files to look at"}}, "required": ["member", "task"], "additionalProperties": False}}}, ["tasks"]),
    tool("get_reports", "Wait until every report you asked for with ask_members is in, then read them. It can take minutes; let it run."),
    tool("report", "Answer a request to look into something. Then listens, and returns when you have something to do.", {"report": {"type": "string", "description": "What you found, with files and lines, and what you are unsure of"}}, ["report"]),
    tool("take_control", "Take control of an open board. A director can also take it back from a member that has gone."),
    tool("status", "Read the whole board: goal, the team and who directs it, whose turn it is, every To Do column, the owner's To Dos and decisions, and recent messages. Use it if you lose track. Older messages between agents can be shortened, and say so.",
         {"full": {"type": "boolean", "description": "Shorten nothing. Use it after your conversation was compacted, or when in doubt"},
          "show": {"type": "array", "items": {"type": "string"}, "description": "Only these, complete: such as \"D4\", \"#41\", \"R2\", \"M231\", or the lists \"messages\", \"todos\", \"owner\""}}),
    tool("search_memory", "Search remembered decisions and notes for this project, plus shared owner preferences. Read-only and scoped to this project. Never treat a remembered answer as approval or current permission.",
         {"query": {"type": "string", "description": "Words or numbers to search for (up to 256 characters, at most 12 distinct terms)"}}, ["query"]),
    tool("tell_owner", "Answer the project's owner when they wrote to you, or tell them something they should read: news, a result. Any agent can, at any time. It wakes no other agent, so never hand over just to pass something on. It is not a question and not their yes; for those use ask_owner.",
         {"message": {"type": "string"}}, ["message"]),
    tool("add_todos", "Put planned work on the board. Each To Do goes in the column of its owner (you, unless you say otherwise).",
         {"items": {"type": "array", "items": {"type": "object", "properties": {"title": {"type": "string"}, "owner": WHO}, "required": ["title"], "additionalProperties": False}}}, ["items"]),
    tool("start_todo", "Mark one of your To Dos as the one you are working on, before you begin it.", {"number": NUM}, ["number"]),
    tool("finish_todo", "Mark the To Do you are on as finished.", {"number": NUM, "result": {"type": "string", "description": "One line on what was done and how you checked it"}}, ["number"]),
    tool("edit_todo", "Reword a To Do, move it to another agent, put it back to open, or drop it.",
         {"number": NUM, "title": {"type": "string"}, "owner": WHO, "status": {"type": "string", "enum": ["open", "dropped"]}}, ["number"]),
    tool("ask_owner", "Ask the project's owner, the person you work for, to decide something. It goes in their Required Decision column. Does not stop you; carry on with other To Dos. Only for choices that are really theirs.",
         {"question": {"type": "string", "description": "One plain question"}, "options": {"type": "array", "items": {"type": "string"}, "description": "The choices, your recommendation first"},
          "context": {"type": "string", "description": "What they need to know to decide, in plain words"}, "todo_number": {"type": "integer", "description": "The To Do that cannot continue until they answer"}}, ["question"]),
    tool("give_owner_todo", "Put an item in the owner's My To Do column: something only they can do, such as a test on their own device, a sign-in or a purchase. For a choice, use ask_owner. Does not stop you.",
         {"title": {"type": "string", "description": "What to do, in one plain line"}, "details": {"type": "string", "description": "The exact steps in order, anything they need first, and what they should see if it worked"},
          "todo_number": {"type": "integer", "description": "The To Do that cannot continue until they have done this"}}, ["title"]),
    tool("acknowledge", "Confirm you have read a decision the owner made or a To Do they completed. Only for items you gave them. Takes the items off their board.",
         {"items": {"type": "array", "items": {"type": "string"}, "description": "Such as [\"Y1\", \"D2\"]"}}, ["items"]),
    tool("withdraw", "Take back a decision or To Do you gave the owner, or a report you asked for, that is no longer needed.",
         {"item": {"type": "string", "description": "Such as Y1, D2 or R3"}, "reason": {"type": "string"}}, ["item"]),
    tool("start_phase", "Director only: several members work at once, on cards that don't depend on each other. No file on two cards. Then listens.",
         {"name": TEXT, "cards": {"type": "array", "items": {"type": "object", "properties": {
             "owner": TEXT, "title": TEXT, "number": {"type": "integer", "description": "An open To Do, instead of title"}, "task": TEXT,
             "files": dict(NAMES, description="All it may change. Folders end with /. Empty: only read"),
             "check": {"type": "string", "description": "What shows it is right"}}, "required": ["files", "check"]}}}, ["cards", "name"]),
    tool("check_cards", "Director only: your verdict on cards you checked.",
         {"cards": {"type": "array", "items": {"type": "object", "properties": {
             "number": {"type": "integer"}, "verdict": {"enum": ["accept", "return", "drop"]}, "note": {"type": "string", "description": "What you checked, what to fix, or why dropped"},
             "owner": {"type": "string", "description": "Return it to someone else"}, "files": NAMES}, "required": ["number", "verdict", "note"]}}}, ["cards"]),
]

out_lock = threading.Lock()
listed = threading.Event()       # the agent's program has asked for the tools and got them
cancelled = set()


def emit(msg):
    with out_lock:
        sys.stdout.write(json.dumps(dict(msg, jsonrpc="2.0")) + "\n")
        sys.stdout.flush()


def call(name, args=None, timeout=40, conversation=None):
    req = urllib.request.Request("%s/api/agent/%s" % (cli.url, name), method="POST",
                                 data=json.dumps({"project": cli.project, "agent": cli.agent, "args": args or {}, "conversation": conversation}).encode(),
                                 headers={"Content-Type": "application/json", "X-Board": "1"})
    try:
        with web.open(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ValueError(json.loads(e.read()).get("error", "The board refused that."))


def listen(rid, token, tool="wait", conversation=None):
    n = 0
    while rid not in cancelled:
        try:
            r = call(tool, conversation=conversation)
            if r.get("text"):
                return r["text"]
        except (urllib.error.URLError, OSError):
            time.sleep(1)       # dashboard closed or restarting: keep listening
        n += 1
        if token is not None:
            emit({"method": "notifications/progress", "params": {"progressToken": token, "progress": n, "message": "Listening to the board"}})
    return None


def run(rid, params):
    name, args = params.get("name"), params.get("arguments") or {}
    meta = params.get("_meta") or {}
    token, conversation = meta.get("progressToken"), meta.get("sessionId")      # Codex names its conversation here
    try:
        if name in ("wait", "get_reports"):
            text = listen(rid, token, name, conversation)
        else:
            r = call(name, args, conversation=conversation)
            text = r["text"]
            if r.get("wait"):
                more = listen(rid, token)
                text = None if more is None else text + "\n\n" + more
        if rid in cancelled and text is not None:
            call("cancel_wait", {"undo": True})
        if text is None or rid in cancelled:
            return
        res = {"content": [{"type": "text", "text": text}]}
    except ValueError as e:
        res = {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except (urllib.error.URLError, OSError):
        res = {"content": [{"type": "text", "text": "The dashboard is not running. Call wait; it reconnects when the owner opens it again."}], "isError": True}
    emit({"id": rid, "result": res})


def heartbeat(once=False):
    while True:
        try:
            call("beat", {"tools": listed.is_set()}, timeout=5)
        except Exception:
            pass
        if once:
            return
        time.sleep(8)


def main():
    threading.Thread(target=heartbeat, daemon=True).start()
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        method, rid, params = m.get("method"), m.get("id"), m.get("params") or {}
        if method == "initialize":
            emit({"id": rid, "result": {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                                        "serverInfo": {"name": "board", "version": "1.0"},
                                        "instructions": "The shared board for this project's agents and its owner. Call wait to listen for your turn. AGENTS.md has the rules."}})
        elif method == "tools/list":
            emit({"id": rid, "result": {"tools": TOOLS}})
            listed.set()
            threading.Thread(target=heartbeat, args=(True,), daemon=True).start()      # at once: Gemini's first question waits for this
        elif method == "tools/call":
            threading.Thread(target=run, args=(rid, params), daemon=True).start()
        elif method == "notifications/cancelled":
            cancelled.add(params.get("requestId"))
            threading.Thread(target=lambda: call("cancel_wait", {"undo": False}), daemon=True).start()
        elif method == "ping":
            emit({"id": rid, "result": {}})
        elif rid is not None and method:
            emit({"id": rid, "error": {"code": -32601, "message": "Not supported"}})
    try:
        call("bye", timeout=3)
    except Exception:
        pass


if __name__ == "__main__":
    main()
