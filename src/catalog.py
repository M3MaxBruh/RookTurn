"""Which models and effort levels can be chosen for each kind of agent, and what each one suits.

Claude: the names Claude Code accepts. Codex: the list Codex itself keeps on this Mac. Gemini: Google's agy tool. Grok: Grok itself.
OpenRouter: hundreds, so the page asks for them apart from the state, see openrouter.py.
Local: the usable models of each connection, with the effort levels the server or the model's own template names.

Nothing here signs in, spends money or changes a setting.
"""
import json
import os
import re
import sys
import threading
from pathlib import Path

import accounts
import connections
import openrouter
import shell

ORDER = ("off", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
WORDS = {"off": "Off", "xhigh": "Extra high"}
NAMES = dict({k: m[0] for k, m in accounts.MAKERS.items()}, openrouter="OpenRouter")
TOOL = {"openrouter": "codex"}      # kinds that run in another kind's tool

# size: 1 is the leanest, 5 the most powerful. It orders a director's list; it is not a price.
CLAUDE = (
    ("fable", "Claude Fable", 5, "long and difficult work", "Fable can use paid usage credits on some plans. Claude asks in its Terminal window before it does."),
    ("opus", "Claude Opus", 4, "complex work", ""),
    ("sonnet", "Claude Sonnet", 3, "everyday work", ""),
    ("haiku", "Claude Haiku", 2, "quick, simple tasks", ""),
)
CODEX = (("astra", 4, "complex work"), ("terra", 3, "everyday work"), ("sol", 3, "everyday work"), ("luna", 2, "quick, simple tasks"))      # by a word in the model's name; others are "general work"
LOCAL = (1, "small, clear tasks and file edits. Runs on hardware you choose, but cannot run commands")
GEMINI = (("hydrogen", 2, "quick, simple tasks"), ("helium", 3, "everyday work"), ("", 4, "complex work"))
GROK = (("mini", 2, "quick, simple tasks"), ("fast", 2, "quick, simple tasks"), ("grok-", 4, "complex work"), ("", 3, "general work"))
OTHERS = "This is not a Grok model. Grok may bill it separately."
EVERY = 1800                # seconds between looks at what Google and Grok offer this account


class ChoiceError(Exception):
    """Written for the owner."""


def effort_name(e):
    return WORDS.get(e, e.capitalize()) if e else ""


def template_efforts(text):
    """The effort words a chat template accepts, read from the lines about effort."""
    found = set()
    for line in text.splitlines():
        if "effort" in line:
            found.update(re.findall(r"['\"](off|minimal|low|medium|high|xhigh|max)['\"]", line))
    return [e for e in ORDER if e in found]


def option(id, label, hint, size, efforts, effort, warning=""):
    return {"id": id, "label": label, "hint": hint[:1].upper() + hint[1:], "size": size, "warning": warning,
            "efforts": [{"id": e, "label": effort_name(e)} for e in efforts], "effort": effort}


class Catalog:
    def __init__(self, models, config, env=os.environ, who=None):
        self.models, self.config, self.who = models, config, who          # config(): the app's settings, read when needed; who: the accounts
        self.home = Path(env.get("BOARD_HOME") or Path.home())
        self.env = env
        self.gemini = (None, "Gemini is being checked")      # (models, why not), filled in by check_gemini
        self.grok = (None, "Grok is being checked")          # the same, filled in by check_grok
        self.wakes = {"gemini": threading.Event(), "grok": threading.Event()}
        self.router = None       # openrouter.py, once the app gives it
        self.seen = {}           # file -> (when it changed, what it said)

    def read(self, f, parse):
        """A file's meaning, read again only when the file changes. None if it cannot be read."""
        try:
            at = f.stat().st_mtime_ns
            if self.seen.get(f, (None,))[0] != at:
                self.seen[f] = (at, parse(f.read_text(encoding="utf-8")))
            return self.seen[f][1]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    # ---------- each kind ----------
    def claude(self):
        """(the model the person's own settings name, or None; what can be chosen)."""
        every = ("low", "medium", "high", "xhigh", "max")
        own = self.read(self.home / ".claude/settings.json", lambda t: str(json.loads(t).get("model") or ""))
        return own if own in [c[0] for c in CLAUDE] else None, [option(i, label, hint, size, every, "medium", warn) for i, label, size, hint, warn in CLAUDE]

    def codex(self):
        def parse(text):
            out = []
            for m in json.loads(text)["models"]:
                if m.get("visibility") == "list" and re.match(r"^[\w.:-]+$", m["slug"]):
                    # "persistent" keeps working past the end of a turn, which would never hand the board over
                    has = [x["effort"] for x in m.get("supported_reasoning_levels") or []]
                    out.append((m["slug"], m.get("display_name") or m["slug"], [e for e in ORDER if e in has], m.get("default_reasoning_level")))
            return out
        rows = self.read(self.home / ".codex/models_cache.json", parse) or []
        own = self.read(self.home / ".codex/config.toml", lambda t: dict(re.findall(r'^(model|model_reasoning_effort)\s*=\s*"([^"]+)"', t.split("\n[")[0], re.M))) or {}
        args = list(self.config().get("codex_args") or [])
        first = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-m", "--model")), own.get("model"))
        out = []
        for slug, label, efforts, usual in rows:
            size, hint = next(((s, h) for w, s, h in CODEX if w in slug), (3, "general work"))
            mine = own.get("model_reasoning_effort") if slug == own.get("model") else usual
            out.append(option(slug, label.replace("-", " ").replace("GPT ", "GPT-"), hint, size, efforts, mine if mine in efforts else efforts[0] if efforts else None))
        return first if first in [o["id"] for o in out] else None, out

    def ask_agy(self, *args):
        """What Google's own command prints, or None. Nothing is typed into it, so it cannot sign in or accept anything."""
        found, code, out = shell.run([self.config().get("gemini_command") or "agy", *args], 40, keep=True, env=self.env)
        return out if found and code is not None else None

    def check_gemini(self):
        """Ask agy which models this account offers, once it is signed in. Returns True if the answer changed."""
        before = self.gemini
        try:
            if self.who and self.who.problem("gemini"):
                self.gemini = None, ""      # the account says why
            else:
                said = self.ask_agy("models")
                if said is None:
                    raise OSError
                self.gemini = self.gemini_models(said)
        except OSError:
            self.gemini = before[0], "" if before[0] else "Google's agy command did not answer"      # offline for a moment: keep what was known
        return self.gemini != before

    def check_grok(self):
        """The same for Grok. It names its models when it starts, before anyone asks it for work."""
        before = self.grok
        try:
            if self.who and self.who.problem("grok"):
                self.grok = None, ""
            else:
                found, code, said = shell.run([sys.executable or "/usr/bin/python3", accounts.GO_BETWEEN, "models", self.config().get("grok_command") or "grok"], 40, keep=True, env=self.env)
                if not found or code:
                    raise OSError
                self.grok = self.grok_models(json.loads(said)), ""
        except (OSError, ValueError):
            self.grok = before[0], "" if before[0] else "Grok did not answer"
        return self.grok != before

    def wake(self):
        """An account changed: look again now."""
        for w in self.wakes.values():
            w.set()

    def watch(self, kind, on_change):
        """Keep an eye on what Gemini or Grok offers."""
        while True:
            if getattr(self, "check_" + kind)():
                on_change()
            self.wakes[kind].wait(EVERY if getattr(self, kind)[0] is not None or self.who and self.who.problem(kind) else 30)
            self.wakes[kind].clear()

    @staticmethod
    def grok_models(rows):
        """What grok_agent.py read from Grok, as choices. An empty list is fine: the person's usual model is always there."""
        out = []
        for m in rows:
            id, own = str(m.get("id") or ""), str(m.get("id") or "").startswith("grok")
            if not re.match(r"^[\w][\w.:/-]*$", id) or id == "default":      # default is what "Your usual model" means
                continue
            size, hint = next((s, h) for w, s, h in GROK if w in id)
            has = [e for e in ORDER if e in (m.get("efforts") or [])]
            out.append(option(id, str(m.get("name") or id), hint, size, has, m.get("effort") if m.get("effort") in has else "medium" if "medium" in has else has[0] if has else None, "" if own else OTHERS))
        return out

    @staticmethod
    def gemini_models(text):
        """agy lists each effort as a model of its own: gemini-helium-high, gemini-helium-low. Put them back together."""
        found = {}
        for line in text.splitlines():
            m = re.match(r"^(gemini-[\w.-]+?)(?:-(low|medium|high|xhigh|max))?\s+(\S.*?)(?:\s*\([^()]*\))?\s*$", line)
            if m:
                found.setdefault(m[1], (m[3], []))[1].append(m[2])
        out = []
        for id, (label, efforts) in found.items():
            size, hint = next((s, h) for w, s, h in GEMINI if w in id)
            has = [e for e in ORDER if e in efforts]
            usual = next((e for e in (("high",) if "helium" in id else ()) + ("medium", "high") if e in has), has[0] if has else None)
            out.append(option(id, label, hint, size, has, usual))
        return (out, "") if out else (None, "Google's agy command listed no Gemini models for this account")

    def local(self, c):
        """The usable models of one connection."""
        out = []
        for m in c["models"]:
            d = self.models.details(c["id"], m["id"]) if m["usable"] else None
            if d:
                efforts = self.local_efforts(c["type"], d)
                out.append(dict(option(m["id"], m["label"], LOCAL[1], LOCAL[0], efforts, "low" if "low" in efforts else efforts[0] if efforts else None, m["warning"]), context=m["context"]))
        return out

    def local_efforts(self, type, d):
        if type == "omlx" and not d["efforts"]:      # an older oMLX does not say, but the model's folder on this Mac does
            return (self.read(Path(d["folder"]) / "chat_template.jinja", template_efforts) or []) if d["near"] and isinstance(d["folder"], str) else []
        return [e for e in d["efforts"] if re.match(r"^[\w-]{1,20}$", e)]

    # ---------- what the page and the board use ----------
    def snapshot(self):
        out = []
        for kind in accounts.MAKERS:
            name = NAMES[kind]
            reason = self.who.problem(kind) if self.who else ""
            asked = getattr(self, kind) if kind in self.wakes else None      # (models, why not)
            first, models = (None, asked[0] or []) if asked else self.claude() if kind == "claude" else self.codex()
            reason = reason or (asked[1] if asked else "")
            out.append({"id": kind, "type": kind, "name": name, "local": False, "available": not reason, "reason": reason, "model": None if reason else first, "models": [] if reason else models,
                        "usual": {"label": "Your usual model", "hint": "Starts on your own %s settings" % name}})
        if self.router:
            reason = self.router.problem()
            out.append({"id": openrouter.ID, "type": openrouter.ID, "name": NAMES[openrouter.ID], "local": False, "available": not reason, "reason": reason, "model": None, "models": [], "apart": True, "usual": None})
        for c in self.models.snapshot() if self.models else []:
            models = self.local(c)
            out.append({"id": c["id"], "type": c["type"], "name": c["name"], "local": True, "available": bool(models), "reason": "" if models else c["detail"], "model": models[0]["id"] if models else None, "models": models, "usual": None})
        return out

    def describe(self, a, internet=False):
        """An agent already on a team, loaded or not: its size, its model in plain words, and what it is best for."""
        kind, model = a["kind"], a["model"]
        if kind == "local":
            return {"size": LOCAL[0], "model": connections.short_name(model), "hint": LOCAL[1] + ("" if internet else " or go online")}
        if kind == "gemini":
            size, hint = next((s, h) for w, s, h in GEMINI if w in (model or "helium"))
            known = next((m["label"] for m in self.gemini[0] or [] if m["id"] == model), None)
            return {"size": size, "model": known or " ".join(p.capitalize() for p in model.split("-")) if model else "Gemini, usual model", "hint": hint}
        if kind == "grok":
            size, hint = next((s, h) for w, s, h in GROK if w in (model or "grok-"))
            known = next((m["label"] for m in self.grok[0] or [] if m["id"] == model), None)
            return {"size": size, "model": known or model or "Grok, usual model", "hint": hint}
        if kind == openrouter.ID:
            m = self.router.find(model) if self.router else None
            return {"size": openrouter.size(m), "model": m["label"] if m else connections.short_name(model), "hint": "general work" + (". It is free, but only for a number of requests a day" if m and m["free"] else ". The owner pays for each use")}
        usual, models = self.claude() if kind == "claude" else self.codex()
        m = next((m for m in models if m["id"] == (model or usual)), None)
        name = m["label"] if model and m else model or "%s, usual model" % NAMES[kind]
        return {"size": m["size"] if m else 3, "model": name, "hint": (m["hint"][:1].lower() + m["hint"][1:]) if m else "general work"}

    def check(self, kind, model, effort):
        """A model and effort the owner picked, checked. Left out means the usual one, chosen by the program itself."""
        k = next((k for k in self.snapshot() if k["id"] == kind), None)
        if not k:
            raise ChoiceError("Choose Claude, Codex, Gemini, Grok, OpenRouter or a local model.")
        if not k["available"]:
            raise ChoiceError("%s cannot join: %s." % (k["name"], k["reason"].rstrip(".")))
        model, effort = str(model or "") or None, str(effort or "") or None
        if not model:
            if not k["usual"]:
                raise ChoiceError("Choose which model to use in %s." % k["name"])
            if effort:
                raise ChoiceError("Choose a model before choosing its effort.")
            return None, None
        m = self.router.find(model) if kind == openrouter.ID else next((m for m in k["models"] if m["id"] == model), None)
        if m and kind == openrouter.ID:
            m = option(m["id"], m["label"], "", 3, m["efforts"], m["effort"])
        if not m:
            raise ChoiceError("%s does not offer the model %s." % (k["name"], model[:80]))
        if effort and effort not in [e["id"] for e in m["efforts"]]:
            can = ", ".join(e["label"] for e in m["efforts"])
            raise ChoiceError("%s does not offer %s effort. %s" % (m["label"], effort_name(effort[:20]), "Choose from: %s." % can if can else "It has no effort setting."))
        return model, effort or m["effort"]
