#!/usr/bin/env python3
"""Writes docs/state.sample.json: a director project showing every agent state, and a pair project in planning."""
import json
import sys
import time
from pathlib import Path

NOW = time.time()
BUSY = "Claude is in the middle of #3."


def agent(id, label, kind, role, state, **more):
    a = {"id": id, "label": label, "kind": kind, "provider": None, "provider_type": None, "model": None, "role": role, "state": state, "detail": "",
         "activity": "", "attention": state in ("approve", "idle"), "doing": None, "owes": [], "clock": 0, "running": False, "quiet": 0,
         "plans": 0, "pick": None, "usage": None if kind == "local" else kind, "pause": None, "hidden": kind != "local", "shown": False,
         "can": {"give_control": True, "remove": True, "reopen": state == "offline", "pick_up": kind != "local", "direct": role == "member", "show": kind != "local" and state != "offline", "use_window": False}, "why": {}}
    a.update(more)
    a["why"]["use_window"] = "A local model has no window." if kind == "local" else "It can run without a window."
    if not a["can"]["show"]:
        a["why"]["show"] = "A local model has no window." if kind == "local" else "It is not running."
    if kind == "local":
        a["why"]["pick_up"] = "A local model keeps no conversation between turns."
    if role != "member":
        a["why"]["direct"] = label + " already directs this team." if role == "director" else "Two agents work as a pair, without a director."
    if state != "offline":
        a["why"]["reopen"] = "It is not offline."
    return a


def no_control(a, why):
    a["can"]["give_control"] = False
    a["why"]["give_control"] = why
    return a


def no_remove(a, why):
    a["can"]["remove"] = False
    a["why"]["remove"] = why
    return a


def todo(num, owner, title, status="open", note=""):
    return {"num": num, "owner": owner, "title": title, "status": status, "note": note}


def msg(id, sender, body, kind="work", recipient="", ago=0, **more):
    return dict({"id": id, "sender": sender, "recipient": recipient, "body": body, "kind": kind, "round": None, "pick": None, "created": NOW - ago, "reply": None}, **more)


def reply(by, state, seen=None, answered=None, message=None):
    """How far the owner's message has come with the agent that has to answer it. seen and answered: seconds ago."""
    return {"by": by, "state": state, "seen": NOW - seen if seen else None, "answered": NOW - answered if answered else None, "message": message}


def name(label, kind, provider=None, removed=False):
    return {"label": label, "kind": kind, "provider": provider, "provider_type": provider, "removed": removed}


MODEL = "Example-35B-A3B-MLX-4bit"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.dont_write_bytecode = True
import catalog  # noqa: E402
import samples  # noqa: E402
import server  # noqa: E402


CONNECTIONS = [samples.omlx(key="app"), samples.connection("tensorfold", "tensorfold", "TensorFold", "http://127.0.0.1:8080/v1", "locked", "A model is running. Copy its Local API connection in TensorFold and paste it here.")]


class Models:
    """One app with a model loaded and one that wants a key, so the picker has something to show."""
    def snapshot(self):
        return CONNECTIONS

    def details(self, *a):
        return {"efforts": []}


CATALOG = catalog.Catalog(Models(), lambda: server.DEFAULT_CONFIG, {"BOARD_HOME": "/nowhere"})
CATALOG.gemini = samples.gemini_models(), ""
CATALOG.grok = samples.grok_models(), ""
CATALOG.router = type("Ready", (), {"problem": staticmethod(lambda: "")})
CATALOG.codex = lambda: ("gpt-6.3-astra", [catalog.option("gpt-6.3-astra", "GPT-6.3 Astra", "complex work", 4, ["low", "medium", "high", "xhigh", "max", "ultra"], "medium"),
                                           catalog.option("gpt-6-luna", "GPT-6 Luna", "quick, simple tasks", 2, ["low", "medium", "high"], "low")])
CATALOG.local_efforts = lambda *a: ["off", "low", "high", "xhigh"]
CHOSEN = {"claude": ("fable", "max"), "codex": ("gpt-6.3-astra", "ultra"), "claude-2": ("opus", "medium"), "claude-3": ("haiku", "low"), "local-1": (MODEL, "xhigh")}
team = {
    "claude": no_control(agent("claude", "Claude", "claude", "director", "working", doing=3, owes=[15], detail="Waiting for reports", clock=1864, running=True, plans=3, pick="claude"), "Claude already has control."),
    "codex": no_control(agent("codex", "Codex", "codex", "member", "listening", owes=[16], clock=2310, plans=3, pick="claude"), BUSY),
    "claude-2": no_control(agent("claude-2", "Claude 2", "claude", "member", "approve", detail="Needs your approval", clock=412), BUSY),
    "claude-3": no_control(agent("claude-3", "Claude 3", "claude", "member", "looking", detail="Looking into R2 for Claude: Review store.py for lost notes when two windows save at once.", quiet=12), BUSY),
    "codex-2": no_control(agent("codex-2", "Codex 2", "codex", "member", "offline", detail="Not connected", clock=77), BUSY),
    "local-1": no_control(agent("local-1", "Example 35B", "local", "member", "looking", provider="omlx", model=MODEL, clock=240, detail="Looking into R3 for Claude: Review the help text against what the app really does.", activity="Reading docs/help.md"), BUSY),
    "local-3": no_control(agent("local-3", "Sample 12B", "local", "member", "unavailable", provider="tensorfold", model="sample-12b-it", detail="Sample 12B is not loaded in TensorFold", clock=31), BUSY),
}
for a in team.values():
    a["model"], a["effort"] = CHOSEN.get(a["id"], (a["model"], None))
    a.update(model_label=CATALOG.describe(a)["model"], effort_label=catalog.effort_name(a["effort"]))
for a in team.values():
    a["provider_type"] = a["provider"]      # apps found on this Mac have their type as id
big = {
    "id": 1, "name": "Harbor Notes", "path": "/Users/you/Projects/Harbor Notes", "goal": "A small notes app that works offline.",
    "phase": "working", "mode": "director", "director": "claude", "planners": ["claude", "codex"], "turn": "claude", "stop": False, "stopped": False, "refresh": False, "closes_at": None,
    "can": {"open_board": False, "add_agent": True, "restore": True, "refresh": True, "vault": False, "open_vault": True}, "why": {"open_board": BUSY, "vault": "This project has a vault: Harbor Notes Vault."},
    "vault": {"name": "Harbor Notes Vault", "there": True, "opens": "obsidian"},
    "looks": [{"num": 2, "asker": "claude", "agent": "claude-3", "task": "Review store.py for lost notes when two windows save at once.", "created": NOW - 90, "started": NOW - 88},
              {"num": 3, "asker": "claude", "agent": "local-1", "task": "Review the help text against what the app really does.", "created": NOW - 90, "started": NOW - 89}],
    "roster": list(team), "agents": team,
    "names": {"claude": name("Claude", "claude"), "codex": name("Codex", "codex"), "claude-2": name("Claude 2", "claude"), "claude-3": name("Claude 3", "claude"), "codex-2": name("Codex 2", "codex"),
              "local-1": name("Example 35B", "local", "omlx"), "local-2": name("Old helper", "local", "omlx", True), "local-3": name("Sample 12B", "local", "tensorfold")},
    "todos": [todo(1, "claude", "Store notes on disk", "done", "Notes survive a restart. 12 tests pass."),
              todo(2, "local-2", "List every place the date format is used", "done", "Found 6 places, listed in docs/dates.md."),
              todo(3, "claude", "Sync when the network returns", "doing"), todo(4, "codex", "Design the empty state and the note list"),
              todo(5, "claude-2", "Search across titles and text", "blocked"), todo(6, "local-1", "Write a README section about keyboard shortcuts"),
              todo(7, "codex-2", "Draw the app icon in three sizes"), todo(8, "local-3", "Check the help text for spelling")],
    "decisions": [{"num": 1, "asker": "claude-2", "question": "Should search look inside archived notes?", "context": "It is slower on large libraries, by about half a second.",
                   "options": ["No, leave archived notes out", "Yes, search everything"], "todo": 5, "answer": None, "answered": None},
                  {"num": 2, "asker": "codex", "question": "Light or dark first?", "context": "", "options": [], "todo": None, "answer": "Dark", "answered": NOW - 60}],
    "approvals": [], "settled": [], "errands": [{"num": 1, "asker": "claude", "title": "Open the app on your phone", "details": "1. Join the same Wi-Fi.\n2. Open the link on the About page.\nYou should see your notes within a few seconds.",
                 "todo": None, "result": "", "finished": None}],
    "messages": [msg(1, "system", "Planning is done. Claude takes control first, as both agreed.", "system", ago=5400),
                 msg(2, "claude", "Codex, please take the empty state. The data model is in store.py and every note has a title, text and updated time.", recipient="codex", ago=900),
                 msg(3, "owner", "Please keep the text large enough to read at arm's length.", "note", "all", ago=600),
                 msg(4, "owner", "Use the shorter shortcut list.", "note", "local-1", ago=500, reply=reply("local-1", "none", 480)),
                 msg(5, "local-2", "The list is in docs/dates.md. I found 6 places and changed none of them.", recipient="claude", ago=400),
                 msg(6, "system", "The owner removed Old helper. Its unfinished To Dos went to Claude.", "system", ago=300),
                 msg(9, "claude", "Where is the save order decided?", "ask", "codex", 200, round=1),
                 msg(10, "codex", "In store.py:88, save_all. It writes the index before the notes, so a crash between the two leaves an entry with no note. I did not run it.", "report", "claude", 150, round=1),
                 msg(11, "claude", "Review store.py for lost notes when two windows save at once.", "ask", "claude-3", 90, round=2),
                 msg(12, "claude", "Review the help text against what the app really does.", "ask", "local-1", 90, round=3),
                 msg(13, "owner", "How far is the sync?", "note", "claude", 80, reply=reply("claude", "answered", 74, 60, 14)),
                 msg(14, "claude", "Notes now sync when the network returns. Next I check what happens when both devices changed the same note.", "tell", "owner", 60),
                 msg(15, "owner", "Please don't lose either version when that happens.", "note", "claude", 20, reply=reply("claude", "read", 12)),
                 msg(16, "owner", "Show me the empty state when you have a first draft.", "note", "codex", 4, reply=reply("codex", "waiting"))],
}
turn = "Control follows the planning order until planning is finished."
pair = {a: no_control(agent(a, a.title(), a, "peer", s, plans=n, pick="codex" if n else None, clock=c, running=a == "codex"), turn) for a, s, n, c in (("claude", "listening", 2, 140), ("codex", "working", 1, 95))}
for one in pair.values():      # from before models could be chosen
    one.update(model=None, model_label=CATALOG.describe(one)["model"], effort=None, effort_label="")
    no_remove(one, "A project needs at least two agents. Add another first.")
small = {
    "id": 2, "name": "Tide <Tables> & Charts", "path": "/Users/you/Projects/Tide", "goal": "", "phase": "planning", "mode": "pair", "director": None, "planners": ["claude", "codex"], "turn": "codex",
    "stop": False, "stopped": False, "refresh": False, "closes_at": None, "looks": [], "can": {"open_board": False, "add_agent": True, "restore": False, "refresh": True, "vault": True, "open_vault": False}, "vault": None, "why": {"open_vault": "This project has no vault yet.", "open_board": turn, "restore": "Nothing to restore. Every agent is connected or starting."}, "roster": ["claude", "codex"], "agents": pair,
    "names": {"claude": name("Claude", "claude"), "codex": name("Codex", "codex")}, "todos": [todo(1, "claude", "Read tide data from the public feed")], "decisions": [], "approvals": [], "settled": [], "errands": [],
    "messages": [msg(7, "system", "Project started. Claude sends the first plan.", "system", ago=300), msg(8, "claude", "I take the data feed, you take the chart. OK?", "plan", "codex", 200, round=1, pick="codex")],
}
state = {"version": 1, "app": {"name": server.ABOUT["name"], "version": server.ABOUT["version"]}, "projects": [big, small],
    "setup": {"done": True, "owner_name": "Robin", "rules": samples.RULES}, "accounts": samples.accounts("ready", "ready", "ready", "ready"), "connections": CONNECTIONS, "connection_types": samples.TYPES,
    "catalog": CATALOG.snapshot(), "openrouter": samples.openrouter()[0], "update": None, "usage": samples.usage(), "lean": server.LEAN,
    "local_agents": {"can": "Read, search and write files in the project folder, and use the board.",
                     "cannot": "Run commands, go online, open other apps, or see anything outside the project folder."}}
Path(__file__).resolve().parent.parent.joinpath("docs/state.sample.json").write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")
