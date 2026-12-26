"""Made-up states for every setup screen, for tools/preview.py. Nothing here touches an account, a key or a model.

A sample is a set of accounts and connections laid over docs/state.sample.json. SAMPLES lists them all.
"""
import copy
import errno
import json
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
sys.dont_write_bytecode = True
import accounts as makers  # noqa: E402
import catalog  # noqa: E402
import connections as links  # noqa: E402
import openrouter as router  # noqa: E402
import usage as plans  # noqa: E402
from approvals import STEPS  # noqa: E402
import fake_openrouter  # noqa: E402

RULES = "Pictures and page design go to Codex.\nAsk me before adding a new dependency."
account, TYPES = makers.entry, links.TYPES


def accounts(claude, codex, gemini, grok="missing"):
    return [account("claude", claude), account("codex", codex), account("gemini", gemini), account("grok", grok)]


def model(id, label, loaded=True, usable=True, why="", warning="", context=32768):
    return {"id": id, "label": label, "loaded": loaded, "usable": usable, "why": why, "warning": warning, "context": context}


def connection(id, type, name, url, status, detail, models=(), found=True, network=False, key=None, app_key=False, trouble=""):
    return {"id": id, "type": type, "name": name, "url": url, "found": found, "network": network, "status": status, "detail": detail,
            "has_key": key is not None, "key_source": key, "can": {"edit": True, "remove": not found, "use_app_key": app_key},
            "why": {"remove": "Found on this Mac, so it is always listed."} if found else {}, "models": list(models), "trouble": trouble}


def mini(status="ready", error=None):
    """The same kind of server as on this Mac, on another computer. error: why it cannot be reached."""
    at = links.Address("http://mac-mini.local:8000"); wrong, why = links.trouble(at, error) if error else ("", "1 model loaded")
    return connection("c2", "omlx", "Mac mini", at.url, status, why, [] if error else [model("Example-70B-A7B-MLX-4bit", "Example 70B")], found=False, network=True, key="keychain", trouble=wrong)


MODEL = "Example-35B-A3B-MLX-4bit"
OLLAMA = "http://127.0.0.1:11434/v1"
SMALL, SLOW, CLOUD, NO_TOOLS = links.small(4096, "Ollama"), links.SLOW, links.CLOUD, links.NO_TOOLS


def ollama():
    return connection("ollama", "ollama", "Ollama", OLLAMA, "ready", "1 model loaded, 1 ready to load", [
        model("example-coder:30b", "Example Coder 30b"), model("example-mini:8b", "Example Mini 8b", loaded=False, warning=SLOW, context=None),
        model("example-huge:cloud", "Example Huge", loaded=False, usable=False, why=CLOUD, context=None),
        model("example-embed", "Example Embed", loaded=False, usable=False, why=NO_TOOLS, context=None)])


def omlx(**more):
    return connection("omlx", "omlx", "oMLX", "http://127.0.0.1:8000/v1", "ready", "1 model loaded", [
        model(MODEL, "Example 35B"), model("Example-3B-4bit", "Example 3B", loaded=False, usable=False, why="Load it in oMLX first.", context=None)], **more)


def studio():
    return connection("c1", "lmstudio", "Studio in the den", "http://192.168.1.50:1234/v1", "ready", "1 model loaded", [
        model("example/writer-14b", "Example Writer 14b", warning="LM Studio does not list it as trained to use tools, so it may do poorly here.", context=16384)], found=False, network=True, key="keychain")


# ---------- agents without windows, and approvals ----------
HERE = "/Users/you/Projects/Harbor Notes"
LONG = "python3 tools/import_notes.py --from ~/Downloads/export.json --into data/notes.db \\\n" + "".join("  --map 'field_%02d=column_%02d' \\\n" % (i, i) for i in range(1, 31)) + "  && rm data/notes.db.bak"


def approval(num, agent, kind, title, text, said="", warning="", seconds=86400, answer=True, why="", odd=False, steps=()):
    now = time.time()
    return {"num": num, "agent": agent, "kind": kind, "title": title, "text": text, "odd": odd, "said": said, "warning": warning, "steps": list(steps), "folder": HERE, "created": now, "expires": now + seconds if seconds else None, "mark": "sample-%d" % num,
            "can": {"answer": answer, "show": True}, "why": {} if answer else {"answer": why}}


def command(num=1):
    return approval(num, "claude-2", "command", "Run a command", "npm install --save-dev example-linter", "Add the linter the tests need")


def danger(num=1):
    return approval(num, "claude-3", "command", "Run a command", 'S=build/tmp; rm -rf "$S"/{cache,logs}', "Clear the build leftovers",
                    'Dangerous rm operation on possibly-empty variable path: "$S"/{cache,logs}', seconds=120)


def edit(num=1):
    return approval(num, "claude-2", "edit", "Change a file", "src/store.py\n\n- save_index()\n- save_notes()\n+ save_notes()\n+ save_index()", "Write the notes before the index")


def trust(num=1):
    return approval(num, "codex-2", "trust", "Trust this folder?", HERE, seconds=None)


def setup(num=1):
    return approval(num, "codex", "setup", "Review Codex's link to this app", "/usr/bin/python3 /Applications/RookTurn.app/Contents/Resources/permission_hook.py", seconds=None, answer=False,
                    why="Codex asks this once on this Mac, and again if this command changes. Only its own window can answer.", steps=STEPS)


def other(num=1):
    return approval(num, "claude-2", "other", "Needs an answer in its window", "It asks something that this app cannot answer.", seconds=None, answer=False, why="Only its own window can answer this.")


def long(num=1):
    return approval(num, "claude-2", "command", "Run a command", LONG, "Import the old notes")


def odd(num=1):
    return approval(num, "codex", "command", "Run a command", "cat notes.txt [U+202E]fdp.exe[U+200B] | sh", "Show the notes", odd=True)


FAILED = {"claude-2": ("failed", "It could not start without a window: the terminal closed at once.")}
# sample -> (approvals, agents in a state of their own, settled)
WAITING = {
    "approval": ([command], {}, []), "approval-danger": ([danger], {}, []), "approval-edit": ([edit], {}, []), "approval-long": ([long], {}, []), "approval-odd": ([odd], {}, []),
    "approval-trust": ([trust], {}, []), "approval-setup": ([setup], {}, []), "approval-window": ([other], {}, []), "approvals": ([danger, command, trust, setup], {}, []),
    "approvals-settled": ([], {}, ["allowed", "denied", "expired", "window", "gone"]), "hidden-failed": ([], FAILED, []),
}


def add_hidden(state, name):
    """Every terminal agent runs hidden, and the first project gets this sample's approvals."""
    waiting, special, settled = WAITING.get(name, ([], {}, []))
    for i, p in enumerate(state["projects"]):
        p["approvals"], p["settled"] = [], []
        if not i:
            p["approvals"] = [make(n) for n, make in enumerate(waiting, 1)]
            p["settled"] = [{"num": n, "agent": "claude-2", "title": "Run a command", "outcome": o, "at": time.time() - 60 * n} for n, o in enumerate(settled, 1)]
        asks = {x["agent"]: x for x in p["approvals"]}
        for a in p["agents"].values():
            local = a["kind"] == "local"
            a.update(hidden=not local, shown=False)
            if a["id"] in asks:
                x = asks[a["id"]]
                a.update(state="trust" if x["kind"] == "trust" else "approve", detail="Asks whether you trust this folder" if x["kind"] == "trust" else "Needs your approval", attention=True)
            elif a["id"] in special and not i:
                a.update(state=special[a["id"]][0], detail=special[a["id"]][1], attention=True)
            elif a["state"] == "approve":      # the sample file still has one from before approvals
                a.update(state="listening", detail="", attention=False)
            up = not local and a["state"] not in ("offline", "failed")
            a["can"].update(show=up, use_window=a["state"] == "failed", reopen=a["state"] == "offline")
            for k in ("reopen", "show", "use_window"):
                a["why"].pop(k, None)
            a["why"].update({} if up else {"show": "A local model has no window." if local else "It is not running."})
            a["why"].update({} if a["state"] == "failed" else {"use_window": "It can run without a window."})
            a["why"].update({} if a["state"] == "offline" else {"reopen": "It is not offline."})


# After a quit: who has a conversation to pick up. The local ones never have.
NO_TALK = {"local": "A local model keeps no conversation between turns.", "none": "It has no earlier conversation here.", "gone": "Its earlier conversation is no longer on this Mac."}
AWAY = {"reconnect": {"codex": "none", "claude-3": "gone"}, "reconnect-fresh": dict.fromkeys(("claude", "codex", "claude-2", "claude-3", "codex-2"), "none")}


def take_away(state, name):
    """Every agent is offline, as after a quit."""
    for i, p in enumerate(state["projects"]):
        for a in p["agents"].values():
            why = "local" if a["kind"] == "local" else AWAY[name].get(a["id"]) if not i or name == "reconnect-fresh" else None
            a.update(state="offline", detail="Not connected", attention=False, activity="", running=False, shown=False, doing=None, quiet=0)
            a["can"].update(reopen=True, show=False, use_window=False, pick_up=not why)
            for k in ("reopen", "pick_up"):
                a["why"].pop(k, None)
            a["why"].update({"show": "A local model has no window." if a["kind"] == "local" else "It is not running."}, **{"pick_up": NO_TALK[why]} if why else {})
        for t in p["todos"]:
            t["status"] = "open" if t["status"] == "doing" else t["status"]
        p["looks"], p["turn"] = [], p["turn"] if p["phase"] == "planning" else "open"
        p["can"]["restore"] = True
        p["why"].pop("restore", None)


PAUSED, CLOSED = "Work is paused. Resume work to open the agents again.", "Closed while work is paused"      # the server's words; a test compares them
REFRESHING, AGAIN = "The agents are being refreshed. They come back by themselves.", "Closed. Starts again with an empty context"
UNHEARD = "Has not heard of the pause yet"
PAUSED_ALREADY = "Work is paused. Resume it and choose a fresh start."
# agent -> (state, detail, how far it is with the pause, its words). See Pausing work in docs/CONTRACT.md
HALFWAY = {"claude": ("working", "", "finishing", "Finishing #3, Sync when the network returns"), "codex": ("listening", "", "closing", "Closing"),
           "claude-2": ("approve", "Needs your approval", "finishing", "Waits for your answer"), "claude-3": ("paused", CLOSED, "closed", CLOSED),
           "codex-2": ("listening", "", "here", "Its window could not be matched with certainty, so it was left alone")}


def pause(state, name):
    """The first project is paused: half way, or with everyone closed. "paused-note": a message waits for one that is closed."""
    p = state["projects"][0]
    again = name == "refreshing"
    p.update(stop=True, looks=[], closes_at=time.time() - 60, refresh=again)
    p["can"].update(restore=False, refresh=False)
    p["why"].update(restore=REFRESHING if again else PAUSED, refresh=REFRESHING if again else PAUSED_ALREADY)
    for a in p["agents"].values():
        local = a["kind"] == "local"
        mode, detail, how, words = (a["state"] if a["state"] == "unavailable" else "listening", a["detail"] if a["state"] == "unavailable" else "", "here", "Stands by") if local else HALFWAY[a["id"]] if name != "paused" else ("paused", CLOSED, "closed", CLOSED)
        words = UNHEARD if name == "pausing-unheard" and how == "finishing" and mode == "working" else words
        detail, words = (AGAIN if again and x == CLOSED else x for x in (detail, words))
        a.update(state=mode, detail=detail, pause={"state": how, "text": words}, attention=mode == "approve", activity="", quiet=0, running=how == "finishing" and a["running"], doing=a["doing"] if how == "finishing" else None)
        if how == "closed":
            a["can"].update(show=False, use_window=False, reopen=bool(a["owes"]) and not again)
            a["why"].update(show="It is not running.")
            a["why"].pop("reopen", None) if a["can"]["reopen"] else a["why"].update(reopen=REFRESHING if again else PAUSED)
        else:
            a["can"].update(show=not local, reopen=False)
            a["why"]["reopen"] = "It is not offline."
            a["why"].update(show="A local model has no window.") if local else a["why"].pop("show", None)
    p["stopped"] = all(a["pause"]["state"] in ("closed", "here") for a in p["agents"].values())
    if p["stopped"]:
        p["turn"] = "open"
        for t in p["todos"]:
            t["status"] = "open" if t["status"] == "doing" else t["status"]


NO_VAULT = "The folder %s is no longer in the project's folder. Put it back under that name, or create a new vault."
VAULTS = {"vault-none": (None, None), "vault-first": ("obsidian_first", True), "vault-finder": ("finder", True), "vault-gone": ("obsidian", False), "vault-fails": (None, None)}


def give_vault(p, opens="finder", there=True):
    """The project gets this vault, or none if opens is None."""
    name = p["name"].translate(dict.fromkeys(map(ord, "<>"))) + " Vault"
    p["vault"] = opens and {"name": name, "there": there, "opens": opens}
    ok = bool(opens and there)
    p["can"].update(vault=not ok, open_vault=ok)
    for k in ("vault", "open_vault"):
        p["why"].pop(k, None)
    p["why"].update({"vault": "This project has a vault: %s." % name} if ok else {"open_vault": NO_VAULT % name if opens else "This project has no vault yet."})


NONE, READY = ("missing",) * 4, ("ready",) * 4
# name -> (what it shows, accounts, connections, something to try)
SAMPLES = {
    "board": ("The board with everything connected", READY, lambda: [omlx(key="app"), ollama(), studio()], ""),
    "nothing": ("Nothing installed at all", NONE, lambda: [], ""),
    "signed-out": ("All four tools installed, none signed in", ("signed_out",) * 4, lambda: [], "Sign in: it turns ready after 4 seconds."),
    "one-ready": ("One account ready", ("ready", "signed_out", "missing"), lambda: [], ""),
    "ready": ("Everything ready", READY, lambda: [omlx(key="app"), ollama(), studio()], ""),
    "checking": ("Still checking", ("checking",) * 4, lambda: [connection("ollama", "ollama", "Ollama", OLLAMA, "checking", "Checking")], "It stays like this."),
    "signing-in": ("A sign-in is open in Terminal", ("signing_in", "signed_out", "missing"), lambda: [], "It stays like this."),
    "failed": ("A check failed", ("error", "ready", "signed_out"), lambda: [connection("c1", "custom", "My server", "http://127.0.0.1:8080/v1", "error", "Something answered, but not in the format of this kind of server.", found=False)], ""),
    "local-only": ("No account, one local model", NONE, lambda: [ollama()], "Start a project with the same model twice."),
    "local-none": ("No local app found", ("ready", "missing", "missing"), lambda: [], "Add a connection."),
    "local-ready": ("Local models ready", ("ready", "missing", "missing"), lambda: [ollama()], ""),
    "local-warning": ("A usable model with a small context", ("ready", "missing", "missing"), lambda: [connection("ollama", "ollama", "Ollama", OLLAMA, "ready", "1 model loaded", [model("example-coder:30b", "Example Coder 30b", warning=SMALL, context=4096)])], ""),
    "local-empty": ("Running, without a usable model", ("ready", "missing", "missing"), lambda: [connection("omlx", "omlx", "oMLX", "http://127.0.0.1:8000/v1", "empty", "No model is loaded. Load one in oMLX.", [model("Example-3B-4bit", "Example 3B", loaded=False, usable=False, why="Load it in oMLX first.", context=None)])], ""),
    "local-off": ("A saved connection that is off", ("ready", "missing", "missing"), lambda: [connection("c1", "custom", "My server", "http://127.0.0.1:8080/v1", "off", "Nothing answers at this address.", found=False)], ""),
    "local-locked": ("Keys needed", ("ready", "missing", "missing"), lambda: [connection("omlx", "omlx", "oMLX", "http://127.0.0.1:8000/v1", "locked", "oMLX wants its key.", app_key=True), connection("tensorfold", "tensorfold", "TensorFold", "", "locked", "A model is running. Copy its Local API connection in TensorFold and paste it here.")], "Let oMLX use its own key, or paste any key but wrong."),
    "local-wrong-key": ("A saved key that no longer works", ("ready", "missing", "missing"), lambda: [connection("c1", "custom", "My server", "http://127.0.0.1:8080/v1", "locked", "It did not accept the saved key.", found=False, key="keychain")], "The key wrong is refused. Any other works."),
    "other-ready": ("The same kind of server on this Mac and on another computer", ("ready", "missing", "missing"), lambda: [omlx(), mini()], "Compare the two in Add agent."),
    "other-blocked": ("Another computer that this Mac cannot reach, perhaps because macOS blocks it", ("ready", "missing", "missing"), lambda: [omlx(), mini("off", OSError(errno.EHOSTUNREACH, ""))], ""),
    "other-missing": ("Another computer whose name is not found", ("ready", "missing", "missing"), lambda: [omlx(), mini("off", socket.gaierror())], ""),
    "other-refused": ("Another computer that is on, but does not share its models", ("ready", "missing", "missing"), lambda: [omlx(), mini("off", ConnectionRefusedError())], ""),
    "other-asleep": ("Another computer that does not answer", ("ready", "missing", "missing"), lambda: [omlx(), mini("off", TimeoutError())], ""),
    "local-consent": ("Another computer, waiting for a yes", ("ready", "missing", "missing"), lambda: [], "Add a connection to http://192.168.1.50:8080, and it asks for consent first."),
}
EVERYTHING = SAMPLES["board"][1:3]
# name -> (status, its words, whether there is a key, which key of tests/fake_openrouter.py it is like)
ROUTER = {
    "openrouter-none": ("none", "Not set up", False, None), "openrouter-checking": ("checking", "Reading its models", True, None), "openrouter-ready": ("ready", "Ready", True, "sk-or-test"), "openrouter-open": ("ready", "Ready", True, "sk-or-open"),
    "openrouter-empty": ("ready", "Ready", True, "sk-or-empty"), "openrouter-refused": ("refused", "OpenRouter does not accept this key", True, None), "openrouter-offline": ("offline", "OpenRouter cannot be reached", True, "sk-or-test"),
    "openrouter-error": ("error", "OpenRouter answered with error 502", True, None), "openrouter-no-codex": ("ready", "Ready", True, "sk-or-test")}
SAMPLES.update({n: (what, READY if n != "openrouter-no-codex" else ("ready", "missing", "ready", "ready"), EVERYTHING[1], tip) for n, what, tip in (
    ("openrouter-none", "OpenRouter without a key", "Enter sk-or-test, sk-or-open or sk-or-empty. Every other key is refused."),
    ("openrouter-checking", "A key was just entered, and its models are being read", "It stays like this."),
    ("openrouter-ready", "OpenRouter with hundreds of models, and a key with a spending limit", "Add an agent, search for a model, and compare prices."),
    ("openrouter-open", "A key without a spending limit", "Worth a hint: a limit protects the owner's credit."),
    ("openrouter-empty", "Nothing left on the key, and no free requests for today", ""),
    ("openrouter-refused", "The saved key no longer works", ""), ("openrouter-offline", "OpenRouter cannot be reached now, but its models are known", ""),
    ("openrouter-error", "OpenRouter has a problem of its own", ""), ("openrouter-no-codex", "A key, but no Codex to run its models in", ""))})
SAMPLES.update({n: (what, *EVERYTHING, tip) for n, what, tip in (
    ("approval", "An agent asks to run a command", "Allow or Deny. It waits for up to a day, so no countdown is shown."),
    ("approval-danger", "Claude's own warning, with its two minute countdown", "Let it run out."),
    ("approval-edit", "An agent asks to change a file", ""),
    ("approval-long", "A command too long to fit", "All of it must be reachable before Allow."),
    ("approval-odd", "A command with invisible characters", ""),
    ("approval-trust", "Folder trust", "No time limit."),
    ("approval-setup", "Codex wants its link to this app reviewed", "Only Show."),
    ("approval-window", "Something only the agent's window can answer", "Only Show."),
    ("approvals", "Four at once", ""),
    ("approvals-settled", "Every way a request can end", ""),
    ("hidden-failed", "An agent that could not start without a window", ""),
    ("reconnect", "After a quit: some agents can pick up their conversation, some cannot, and local ones never do", "Reconnect, with either choice. In the first project one conversation is gone and one agent never had any."),
    ("reconnect-fresh", "After a quit, and nobody has a conversation to pick up", "There is nothing to choose."),
    ("pausing", "Work was just paused: one finishes, one waits for an answer, one is closing, one is closed, one cannot be closed", "Close now. Otherwise Claude finishes after 20 seconds."),
    ("pausing-unheard", "The same moment, but Claude is in the middle of a long step and has not heard of the pause", "Close now is the way to end it without waiting."),
    ("paused", "Work is paused and every agent is closed", "Resume work, with each choice. Write to an agent with and without opening it: it answers after a moment and closes again."),
    ("refreshing", "All agents are being refreshed: the same moment as in pausing, but they come back by themselves", "Close now, or wait: when the last one is closed, all start again. Resume work stops the refresh."),
    ("vault-none", "A project without a vault", "Create a vault. It is made at once, then open it."),
    ("vault-first", "A vault that Obsidian has not opened yet", "Open vault: the page explains what to do in Obsidian, and where the folder is."),
    ("vault-finder", "A vault on a Mac without Obsidian", "Open vault, which would open in Finder."),
    ("vault-gone", "A vault whose folder was moved or renamed", "Open vault says why not, and a new one can be created."),
    ("vault-fails", "A vault cannot be created", "Create a vault. macOS does not allow it."))})
SAMPLES.update({n: (what, *EVERYTHING, tip) for n, what, tip in (
    ("usage", "How much is left of each plan: one agent of every kind", "Look at the details of each. Switch it off in Settings, and on again."),
    ("usage-low", "Plans that run out before their reset, and little left on an OpenRouter key", "Yellow and red, by pace."),
    ("usage-empty", "The 5-hour limit is used up, and so is OpenRouter's", "0% in red, although much is left of the week."),
    ("usage-old", "The last readings are too old, or a limit was reset since", "Grey, with the reason in the details."),
    ("usage-open", "An OpenRouter key without a limit: what was spent today", "The words have to say that this was spent, not left."),
    ("usage-waiting", "Nothing has been read yet", ""),
    ("usage-signed-out", "The tools are signed out, and OpenRouter has no key", ""),
    ("usage-failed", "The tools gave no numbers", ""),
    ("usage-off", "Switched off in Settings", "The cards show nothing. Switch it on."))})
PAUSES = ("pausing", "pausing-unheard", "paused", "refreshing")
SAMPLES.update({n: (what, *EVERYTHING, tip) for n, what, tip in (
    ("update-current", "No new version", "Settings, with Autoupdate and Look now."),
    ("update-available", "A new version, named in the corner", "Look at the notes, then install it: it goes through every step. Not now calls it off."),
    ("update-long", "Someone skipped versions: the notes of three, one of them very long", "The notes are plain text. Nothing in them may turn into a tag."),
    ("update-by-hand", "A new version that cannot be installed from here", "A click opens the release."),
    ("update-downloading", "It is being downloaded and checked", "It stays like this."),
    ("update-ready", "Autoupdate has it ready", "It waits for the restart."),
    ("update-stopping", "Agents finish before the update", "Close now, or Not now."),
    ("update-stuck", "One agent could not be closed", "Try again, or Not now."),
    ("update-installing", "The app closes in a moment", "It stays like this."),
    ("update-failed", "The download was damaged", "Try again: it works this time."),
    ("update-blocked", "macOS did not let the app replace itself", "Show in Finder."),
    ("update-undone", "The new version did not start, and the one before is back", "Dismiss."),
    ("update-updated", "The first opening after an update", "The notes, and Dismiss."),
    ("update-off", "Looking for updates is switched off in config.json", "The corner stays empty, and Settings says so."),
    ("update-problem", "GitHub could not be reached", "Only Settings says so."),
    ("update-browser", "A plain browser while agents are stopped for an update", "The page is told nothing about versions. Only the board's update field says what goes on."))})
UPDATE_TEXTS = {"current": "", "available": "Update available", "by_hand": "Update available", "downloading": "Downloading update", "ready": "Restart to update", "stopping": "Waiting for agents", "stuck": "An agent could not be closed",
                "installing": "Installing update", "failed": "Update could not be installed", "blocked": "macOS stopped the update", "undone": "0.10.1 did not start, 0.10.0 is back", "updated": "Updated to 0.10.1"}


def update(name="update-current", **more):
    """What the app's window tells the page about new versions, as Updates.swift builds it. None: it is not the app's window."""
    if name == "update-browser":
        return None
    state = {"by-hand": "by_hand", "long": "available", "off": "current", "problem": "current"}.get(name[7:], name[7:]) if name.startswith("update-") else "current"
    why = {"by_hand": "This RookTurn was built on this Mac. Build the new version the same way.", "stopping": "Claude in Harbor Notes: Finishing #12\nCodex in Harbor Notes: Closes in a moment", "stuck": "Codex in Harbor Notes: It was asked to close but is still running",
           "failed": "The download is damaged or not what was announced, so it was not used.", "blocked": "macOS did not let RookTurn replace itself. Show in Finder has the new version: quit RookTurn, then drag it to Applications.",
           "undone": "It did not open its window within 90 seconds, so nothing was lost: this is the version from before."}
    notes = [{"version": "0.10.1", "text": "- **Updates** are found by the app itself.\n- A pause now ends sooner."}]
    if name == "update-long":
        notes = [{"version": "0.12.0", "text": "\n".join("- Change number %d, described in a sentence that is long enough to need a second line in a narrow panel." % i for i in range(1, 31))},
                 {"version": "0.11.0", "text": "- <img src=x onerror=alert(1)> and <b>tags</b> stay text.\n- [A link](https://example.com) too."}, notes[0]]
    u = {"on": name != "update-off", "version": "0.10.1" if state == "updated" else "0.10.0", "state": state, "new": "", "date": "", "text": UPDATE_TEXTS[state], "why": why.get(state, ""), "notes": [], "auto": state == "ready", "restart": "pick_up",
         "looked": time.time() - 5 * 3600, "problem": "GitHub could not be reached." if name == "update-problem" else "",
         "can": {"install": state in ("available", "ready", "failed", "stuck"), "cancel": state in ("stopping", "stuck"), "close_now": state == "stopping"}}
    if state != "current":
        u.update(new=notes[0]["version"], date="2027-01-10", notes=notes)
    return dict(u, **more)


def usage(name="usage"):
    """How much is left, worked out by the app itself from made-up readings."""
    now, H, D = time.time(), 3600, 86400
    if name == "usage-off":
        return {"on": False, "sources": {}}
    def read(session, week, days, *more, ago=60, **failed):      # what is used, and the days until the week ends
        return dict({"windows": [plans.window("session", "5 hours", session, now + 3 * H, 5 * H), plans.window("weekly", "Weekly", week, now + days * D, 7 * D), *more], "read": now - ago}, **failed)
    large, late = plans.window("model", "Weekly, Large", 25, now + 4 * D, 7 * D), {"state": "unavailable", "why": "Codex did not answer in time."}
    gone = {k: {"state": "unavailable", "why": "%s's answer was not understood." % plans.NAMES[k]} for k in plans.ASKED}
    claude, codex, gemini = {
        "usage-low": (read(40, 62, 4), read(20, 88, 5), read(70, 99.6, 2)), "usage-empty": (read(100, 42, 4, large), read(10, 100, 3), read(0, 0, 6)), "usage-old": (read(9, 42, 4, large, ago=1500), read(30, 71, 3, **late), read(5, 60, -0.1)),
        "usage-waiting": (None,) * 3, "usage-signed-out": tuple({"state": "signed_out", "why": "%s is signed out." % plans.NAMES[k]} for k in plans.ASKED), "usage-failed": tuple(gone.values())}.get(name, (read(9, 42, 4, large), read(30, 45, 4.5), read(5, 12, 6)))
    status, detail, key = {"usage-signed-out": ("none", "Not set up", None), "usage-waiting": ("checking", "Reading its models", None), "usage-old": ("offline", "OpenRouter cannot be reached", "sk-or-test"),
                           "usage-open": ("ready", "Ready", "sk-or-open"), "usage-empty": ("ready", "Ready", "sk-or-empty")}.get(name, ("ready", "Ready", "sk-or-test"))
    m = router.allowance(fake_openrouter.KEYS.get(key)) if name != "usage-failed" else {}
    m = dict(m, left=m["limit"] * 0.06, free={"limit": 1000, "left": 41}) if name == "usage-low" else m
    m = dict(m, spent_today=0.38) if name == "usage-open" else m
    out = {k: plans.view(k, r, now) for k, r in zip(plans.ASKED, (claude, codex, gemini))}
    out["grok"] = plans.entry("grok", "none", plans.SILENT % "Grok")
    out.update({k: plans.money(k, status, detail, m, now - 60 if key else 0.0, now) for k in ("openrouter", "openrouter_free")})
    return {"on": True, "sources": out}


def every_kind(state):
    """The first project gets an agent of each kind: some change their kind, and one is added."""
    p = state["projects"][0]
    new = {"codex-2": ("gemini", "gemini", "Gemini", None), "claude-3": ("grok", "grok", "Grok", None), "local-3": ("openrouter", "openrouter", "Large 5", "example/large"), "openrouter-2": ("openrouter-2", "openrouter", "Small 5", "example/small:free")}
    text = json.dumps(p)
    for old, (id, _, label, _) in new.items():
        text = text.replace('"%s"' % old, '"%s"' % id).replace({"codex-2": "Codex 2", "claude-3": "Claude 3", "local-3": "Sample 12B"}.get(old, "\0"), label)
    p = state["projects"][0] = json.loads(text)
    p["roster"].append("openrouter-2")
    p["agents"]["openrouter-2"] = dict(copy.deepcopy(p["agents"]["codex"]), id="openrouter-2", owes=[], clock=52, plans=0, pick=None)
    for id, kind, label, model in new.values():
        a = p["agents"][id]
        if a["state"] == "unavailable":
            a.update(state="listening", detail="", hidden=True)
            a["can"].update(show=True, pick_up=True), [a["why"].pop(k, None) for k in ("show", "pick_up")]
            a["why"]["use_window"] = "It can run without a window."
        a.update(kind=kind, label=label, provider=None, provider_type=None, model=model, model_label=label if model else "%s, usual model" % label, effort=None, effort_label="",
                 usage=kind if not model or ":free" not in model else "openrouter_free")
        p["names"][id] = {"label": label, "kind": kind, "provider": None, "provider_type": None, "removed": False}


def gemini_models():
    return catalog.Catalog.gemini_models("gemini-helium-high  Gemini Helium (High)\ngemini-helium-low  Gemini Helium (Low)\n")[0]


def grok_models():
    return catalog.Catalog.grok_models([{"id": "grok-4.6", "name": "Grok 4.6", "efforts": ["low", "medium", "high", "xhigh"], "effort": "high"}, {"id": "example-large", "name": "Example Large", "efforts": [], "effort": None}])


def openrouter(status="ready", detail="Ready", has=True, key="sk-or-test"):
    """(what the state says about it, its models)."""
    rows = router.offers(*(lambda user, codex: (user, {c["slug"]: c for c in codex}))(*fake_openrouter.lists())) if key else []
    return router.shown(status, detail, has, router.allowance(fake_openrouter.KEYS.get(key)), rows, 1766700000.0 if rows else 0.0), rows


def build_catalog(base, accounts, connections, r=None):
    """What can be chosen, worked out from the accounts and connections the way the server will."""
    out, had = [], {c["id"]: c for c in base}
    for a in accounts:
        ok = a["status"] in ("ready", "error")
        models = (gemini_models() if a["id"] == "gemini" else grok_models() if a["id"] == "grok" else had[a["id"]]["models"]) if ok else []
        out.append({"id": a["id"], "type": a["id"], "name": a["name"], "local": False, "available": ok, "reason": "" if ok else a["detail"], "model": None, "models": models,
                    "usual": {"label": "Your usual model", "hint": "Starts on your own %s settings" % a["name"]}})
    r = r or openrouter()[0]
    codex = next(a["status"] for a in accounts if a["id"] == "codex")
    why = "Enter your key under Settings first" if not r["has_key"] else router.NO_CODEX if codex == "missing" else "" if r["models"] else r["detail"]
    out.append({"id": "openrouter", "type": "openrouter", "name": "OpenRouter", "local": False, "available": not why, "reason": why, "model": None, "models": [], "apart": True, "usual": None})
    for c in connections:
        models = [dict(catalog.option(m["id"], m["label"], "small, clear tasks", 1, ["off", "low", "high", "xhigh"] if "Example-35B" in m["id"] else [], None, m["warning"]), context=m["context"]) for m in c["models"] if m["usable"]]
        for m in models:
            m["effort"] = "low" if m["efforts"] else None
        out.append({"id": c["id"], "type": c["type"], "name": c["name"], "local": True, "available": bool(models), "reason": "" if models else c["detail"], "model": models[0]["id"] if models else None, "models": models, "usual": None})
    return out


def refresh(state):
    """Work the catalog out again after the accounts or connections changed."""
    state["catalog"] = build_catalog(state["catalog"], state["accounts"], state["connections"], state["openrouter"])
    return state


def build(name, first=None, base=None):
    """The whole state for one sample. first: show it as the first run, or as Settings on a board in use."""
    state = copy.deepcopy(base) if base else json.loads((ROOT / "docs/state.sample.json").read_text(encoding="utf-8"))
    _, who, conns, _ = SAMPLES[name]
    first = name != "board" and not name.startswith("usage") and name not in WAITING and name not in AWAY and name not in PAUSES and name not in VAULTS and not name.startswith("update-") if first is None else first
    state.update(setup={"done": not first, "owner_name": "" if first else "Robin", "rules": "" if first else RULES}, accounts=accounts(*who), connections=conns(), connection_types=copy.deepcopy(TYPES), openrouter=openrouter(*ROUTER.get(name, ROUTER["openrouter-ready"] if not first else ROUTER["openrouter-none"]))[0])
    if first:
        state["projects"] = []
    state["usage"] = usage(name)
    state["update"] = {"projects": [p["id"] for p in state["projects"][:1]]} if name in ("update-stopping", "update-stuck", "update-browser") and not first else None
    add_hidden(state, name)
    if name.startswith("usage") and not first:
        every_kind(state)
    if name in AWAY:
        take_away(state, name)
    if (name in PAUSES or state["update"]) and not first:
        pause(state, name if name in PAUSES else "pausing")
    if name in VAULTS and not first:
        give_vault(state["projects"][0], *VAULTS[name])
    return refresh(state)
