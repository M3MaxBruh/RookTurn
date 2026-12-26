"""OpenRouter: models of many companies, paid by use, with the owner's own key.

An agent with such a model runs in the Codex tool, which is told to ask OpenRouter instead of OpenAI. It needs no sign-in
at OpenAI for that.

The rules, all kept here:
- The key goes to openrouter.ai and nowhere else. It is kept in the Mac's Keychain, together with that address. It is never
  part of a command, a file, a log, an error, the page's state or the board's database. Codex asks this file for it: see give().
- Looking costs nothing. This reads what the key may spend and which models there are, and never asks a model anything.
- The owner's own Codex stays as it is. Its list of models, which it keeps in a file, is never replaced by OpenRouter's.
- Its instructions for a model come from OpenRouter, as its guide for Codex has it.
"""
import functools
import http.client
import json
import os
import re
import shutil
import ssl
import sys
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True      # also when it runs by itself, for a key: the app folder must stay as it was signed
import connections  # noqa: E402
import shell  # noqa: E402

ADDRESS = "https://openrouter.ai/api/v1"
ID = "openrouter"                    # what its key is filed under
PROVIDER = "rookturn_openrouter"     # what Codex calls it. A name of our own, so it never mixes with one from the owner's Codex settings
KEYS, CREDITS = "https://openrouter.ai/keys", "https://openrouter.ai/credits"
WAIT = 20                # seconds an answer may take
MOST = 40_000_000        # bytes. The longest answer has about 8 million
LISTED = 12 * 3600       # seconds a list of models is good for
EVERY, SOON = 1800, 120  # seconds between looks at the key: usually, and while an agent uses it
AGAIN = 60               # seconds until the next try after one that failed
NO_CODEX = "Its models work through the Codex tool, which is not installed on this Mac"
NOTE = "Your project files go to OpenRouter and to the company that runs the model."
FREE = "Free, within a daily number of requests, and an agent makes many. The company behind it may learn from what it is sent."
SMALL_JOB = 0.16, 0.003  # million tokens read and written for one small file, planning included, as counted once with a free model. Every step reads the whole conversation again
ORDER = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")


def address(env=os.environ):
    """Where OpenRouter is. Only a test run, which has a data folder and a Keychain name of its own, can use a stand-in."""
    return (env.get("BOARD_OPENROUTER") if env.get("BOARD_DATA") else None) or ADDRESS


def certificates():
    """Some Pythons come without a list of certificate authorities. macOS has one."""
    c = ssl.create_default_context()
    if not c.cert_store_stats()["x509_ca"] and os.path.exists("/etc/ssl/cert.pem"):
        c.load_verify_locations("/etc/ssl/cert.pem")
    return c


def fetch(base, path, key, more=None):
    """(status, json or None). Status 0: it could not be reached. Follows no redirect and uses no proxy."""
    u, c = urlsplit(base), None
    try:
        c = http.client.HTTPSConnection(u.hostname, u.port, timeout=WAIT, context=certificates()) if u.scheme == "https" else http.client.HTTPConnection(u.hostname, u.port, timeout=WAIT)
        c.request("GET", u.path + path, headers=dict({"Authorization": "Bearer " + key, "Accept": "application/json", "Accept-Encoding": "gzip", "User-Agent": "RookTurn"}, **more or {}))
        r = c.getresponse()
        raw = r.read(MOST)
        try:
            return r.status, json.loads(zlib.decompressobj(31).decompress(raw, MOST) if r.getheader("Content-Encoding") == "gzip" else raw)
        except (ValueError, zlib.error):
            return r.status, None
    except (OSError, http.client.HTTPException, UnicodeError):
        return 0, None
    finally:
        if c:
            c.close()


# ---------- what it says about the key ----------
def number(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def allowance(d):
    """What this key may spend and has spent, in dollars. Its label, which holds a part of the key, is left out."""
    d = d if isinstance(d, dict) else {}
    free = d.get("free_model_daily_requests")
    free = {k: number(free.get(k)) for k in ("limit", "remaining")} if isinstance(free, dict) else {}
    left = number(d.get("limit_remaining"))
    return {"limit": number(d.get("limit")), "left": None if left is None else max(left, 0.0),      # below 0 once a limit is lowered under what the key has spent. That is no debt, so it must not look like one
            "resets": d.get("limit_reset") if d.get("limit_reset") in ("daily", "weekly", "monthly") else None,
            "spent_today": number(d.get("usage_daily")), "free": {"limit": int(free["limit"]), "left": int(free["remaining"])} if None not in (free.get("limit"), free.get("remaining")) else None}


# ---------- its models ----------
def dollars(text):
    """The price of a million tokens. OpenRouter gives that of one, as text."""
    try:
        x = float(text) * 1e6
    except (TypeError, ValueError):
        return None
    return round(x, 4) if 0 <= x < 1e6 else None      # below 0 means that it varies


def choice(m, raw):
    """One model as the page shows it, or None if an agent cannot use it or its price is not fixed."""
    id, price = str(m.get("id") or ""), m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
    cost, room = {"in": dollars(price.get("prompt")), "out": dollars(price.get("completion"))}, m.get("context_length")
    if not re.fullmatch(r"[a-z0-9][\w.-]*/[\w.:-]+", id) or None in cost.values() or "tools" not in (m.get("supported_parameters") or []) or not isinstance(room, int) or room < connections.ROOMY:
        return None      # one that begins with ~ leads to another model from time to time, at another price
    maker, _, label = " ".join(str(m.get("name") or id).split())[:120].partition(": ")
    if not label:
        maker, label = id.split("/")[0], maker
    free, levels = not any(cost.values()), [x.get("effort") for x in raw.get("supported_reasoning_levels") or [] if isinstance(x, dict)]
    efforts, usual = [e for e in ORDER if e in levels], raw.get("default_reasoning_level")
    if "medium" in efforts:
        usual = "medium"
    elif usual not in efforts or usual in ("xhigh", "max", "ultra"):      # its own usual level can be the dearest
        usual = "high" if "high" in efforts else efforts[0] if efforts else None
    dearer = [x["min_prompt_tokens"] for x in price.get("overrides") or [] if isinstance(x, dict) and isinstance(x.get("min_prompt_tokens"), int)]
    ends = str(m.get("expiration_date") or "")[:10]
    return {"id": id, "label": label.replace(" (free)", ""), "maker": maker, "free": free, "price": cost, "small_job": round(cost["in"] * SMALL_JOB[0] + cost["out"] * SMALL_JOB[1], 2), "dearer_from": min(dearer) if dearer else None, "context": room, "efforts": efforts, "effort": usual,
            "warning": " ".join(([FREE] if free else []) + (["OpenRouter stops offering it on %s." % ends] if re.fullmatch(r"\d{4}-\d\d-\d\d", ends) else []))}


def tidy(raw):
    """OpenRouter's description of a model for Codex, without what could cost extra or ask something at the start."""
    return dict(raw, **{k: v for k, v in {"upgrade": None, "availability_nux": None, "service_tiers": [], "additional_speed_tiers": [], "default_service_tier": None}.items() if k in raw})


def size(m):
    """From 1, the leanest, to 5. It only orders a director's list, and nothing but the price tells hundreds of models apart."""
    out = m["price"]["out"] if m else 3
    return 5 if out >= 20 else 4 if out >= 8 else 3 if out >= 1.5 or m and m["free"] else 2


# ---------- Codex ----------
def settings(base, service, python, about):
    """What Codex is told, for -c. Each part is there because of something the real Codex did in a trial."""
    at = "model_providers.%s." % PROVIDER
    return {"model_provider": PROVIDER, at + "name": "OpenRouter", at + "base_url": base, at + "wire_api": "responses",
            at + "auth.command": python, at + "auth.args": [str(Path(__file__).resolve()), "key", service, origin(base)], at + "auth.timeout_ms": 20000,
            "web_search": "disabled",      # OpenRouter bills each search
            "features.memories": False,      # it can read the owner's other conversations, and they are not OpenRouter's business
            "model_catalog_json": str(about)}      # this one model. Without it Codex would look for a list at every start, and keep it where its own belongs


def origin(base):
    u = urlsplit(base)
    return "%s://%s" % (u.scheme, u.netloc)


@functools.lru_cache(maxsize=1)
def read_list(f, at):
    return json.loads(Path(f).read_text(encoding="utf-8"))


def description(folder, model):
    """What Codex has to know about this model, or None if OpenRouter does not offer it."""
    f = Path(folder) / "models.json"
    try:
        return read_list(str(f), f.stat().st_mtime_ns)["codex"].get(model)
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def give(service, where, env=os.environ):
    """Codex asks for the key with this file, at its start and from time to time. It is printed only if it was saved for this address."""
    kept = connections.Keychain(service, env).get(ID)
    if not kept or kept[0] != where:
        return 1
    print(kept[1])
    return 0


def shown(status, detail, has, money, rows, listed):
    """What the page gets about the key. The models themselves are asked for apart."""
    can = {"save": True, "remove": has, "check": has and status != "checking"}
    return dict({"limit": None, "left": None, "resets": None, "spent_today": None, "free": None}, **money, status=status, detail=detail, has_key=has, key_url=KEYS, credit_url=CREDITS, note=NOTE, models=len(rows), free_models=sum(r["free"] for r in rows),
                listed=listed, can=can, why={k: "There is no key yet." if not has else "It is being checked now." for k in can if not can[k]})


def offers(user, known):
    """What can be chosen: the models of the owner's list that Codex can use, by maker and name."""
    rows = [choice(m, known[m["id"]]) for m in user if isinstance(m, dict) and m.get("id") in known]
    return sorted((r for r in rows if r), key=lambda r: (r["maker"].lower(), r["label"].lower(), not r["free"]))


class OpenRouter:
    def __init__(self, board, service, config, folder, on_change=lambda: None, no_codex=lambda: False, busy=lambda: False, env=os.environ, keychain=None):
        self.b, self.service, self.config, self.folder, self.on_change, self.no_codex, self.busy, self.env = board, service, config, Path(folder), on_change, no_codex, busy, env
        self.keychain, self.base = keychain or connections.Keychain(service, env), address(env)
        self.lock, self.saving, self.wake = threading.RLock(), threading.Lock(), threading.Event()
        self.turn = 0                 # goes up with every new or removed key, so that an older look can no longer say anything
        self.rows, self.listed = [], 0.0
        self.read = 0.0               # when it last said what the key may spend
        with self.b.cond:
            self.has = self.b.setting(ID) == "1"
        self.status, self.detail, self.money = ("checking", "Checking", {}) if self.has else ("none", "Not set up", {})
        if self.has:
            self.load()

    # ---------- what the page gets ----------
    def snapshot(self):
        with self.lock:
            return shown(self.status, self.detail, self.has, self.money, self.rows, self.listed)

    def models(self):
        with self.lock:
            return {"listed": self.listed, "note": NOTE, "models": self.rows}

    def problem(self):
        """Why no agent can join with it, or ""."""
        with self.lock:
            return "Enter your key under Settings first" if not self.has else NO_CODEX if self.no_codex() else self.detail if self.status == "refused" else "" if self.rows else self.detail

    def find(self, model):
        with self.lock:
            return next((r for r in self.rows if r["id"] == model), None)

    # ---------- looking ----------
    def load(self):
        """The list from last time, so that agents can start at once."""
        f = self.folder / "models.json"
        try:
            d = read_list(str(f), f.stat().st_mtime_ns)
            self.rows, self.listed = list(d["rows"]), float(d["listed"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def about(self, key):
        """(status, detail, what the key may spend)."""
        code, d = fetch(self.base, "/key", key)
        if code == 200 and isinstance(d, dict) and isinstance(d.get("data"), dict):
            return "ready", "Ready", allowance(d["data"])
        if code in (401, 403):
            return "refused", "OpenRouter does not accept this key", {}
        return ("offline", "OpenRouter cannot be reached", {}) if not code else ("error", "OpenRouter answered with error %d" % code if code != 200 else "OpenRouter gave an answer this app does not know", {})

    def for_codex(self, key):
        """What Codex has to know about each model: {model: description}. OpenRouter writes that in Codex's own form, for one version of it.

        Codex could fetch this itself, but it takes only 1 MB, and this is 8.
        """
        found, code, said = shell.run([self.config().get("codex_command") or "codex", "--version"], 20, keep=True, env=self.env)
        version = re.search(r"\d+\.\d+\.\d+", said) if found and code == 0 else None
        code, d = fetch(self.base, "/models?client_version=" + version[0], key, {"originator": "codex_cli_rs"}) if version else (0, None)
        try:
            return {m["slug"]: tidy(m) for m in d["models"]} if code == 200 else {}
        except (KeyError, TypeError):
            return {}

    def read_models(self, key, turn):
        """Read the models again. Returns what went wrong, or ""."""
        code, d = fetch(self.base, "/models/user", key)      # only those that the owner's own settings at OpenRouter allow
        if code != 200 or not isinstance(d, dict) or not isinstance(d.get("data"), list):
            return "OpenRouter did not send its list of models"
        known = self.for_codex(key)
        rows = offers(d["data"], known)
        if not rows:
            return NO_CODEX if self.no_codex() else "OpenRouter has no models for the Codex on this Mac. Update Codex, then check again"
        now = time.time()
        with self.lock:
            if turn != self.turn:
                return ""
            self.folder.mkdir(parents=True, exist_ok=True)
            part = self.folder / "models.part"
            part.write_text(json.dumps({"listed": now, "rows": rows, "codex": {r["id"]: known[r["id"]] for r in rows}}), encoding="utf-8")
            part.replace(self.folder / "models.json")
            self.rows, self.listed = rows, now
        return ""

    def look(self):
        """Look at the key, and at the models if the list is old. Says so if anything changed."""
        with self.lock:
            turn, has, before = self.turn, self.has, (self.status, self.detail, self.money, self.listed)
        if not has:
            return
        kept = self.keychain.get(ID)
        status, detail, money = self.about(kept[1]) if kept and kept[0] == origin(self.base) else ("refused", "Its key is no longer in this Mac's Keychain. Enter it again", {})
        if status == "ready" and (time.time() - self.listed > LISTED or not self.rows):
            wrong = self.read_models(kept[1], turn)
            if wrong and not self.rows:
                status, detail = "error", wrong
        with self.lock:
            if turn != self.turn:
                return
            self.status, self.detail, self.money = status, detail, money or ({} if status == "refused" else self.money)
            self.read = time.time() if money else self.read
            changed = before != (self.status, self.detail, self.money, self.listed)
        if changed:
            self.on_change()

    def watch(self):
        while True:
            self.wake.clear()
            self.look()
            with self.lock:
                calm = not self.has or self.status in ("ready", "refused")
            self.wake.wait(AGAIN if not calm else SOON if self.busy() else EVERY)

    # ---------- what the page asks for ----------
    def save(self, d):
        """Try a key, and keep it if OpenRouter accepts it."""
        key = connections.tidy_key(d.get("key"))
        if not key:
            raise connections.LinkError("Paste your OpenRouter key.")
        if not key.startswith("sk-or-"):
            raise connections.LinkError("An OpenRouter key starts with sk-or-. This is another one, so it was not sent anywhere.")
        with self.saving:
            status, detail, money = self.about(key)
            if status != "ready":
                raise connections.LinkError(detail + ". Nothing was saved.")
            self.keychain.put(ID, origin(self.base), key)
            with self.b.cond:
                self.b.set_setting(ID, "1")
            with self.lock:
                self.turn += 1
                self.has, self.listed, self.money, self.read = True, 0.0, money, time.time()      # another key can have other models
                self.status, self.detail = "checking", "Reading its models"
        self.wake.set()
        return {"ok": True}

    def check(self, d=None):
        with self.lock:
            if not self.has:
                raise connections.LinkError("There is no key yet.")
            self.listed, self.status, self.detail = 0.0, "checking", "Checking"
        self.wake.set()
        return {"ok": True}

    def remove(self, d=None):
        with self.saving:
            with self.b.cond:
                used = self.b.one("SELECT p.name, a.label FROM agents a JOIN projects p ON p.id=a.project WHERE a.kind=? AND a.removed IS NULL AND p.archived=0", ID)
                if used:
                    raise connections.LinkError("%s in %s uses it. Remove that agent first." % (used["label"], used["name"]))
                self.b.set_setting(ID, "")
                with self.lock:      # still under the board's lock, so no agent can choose it any more
                    self.turn += 1
                    self.has, self.rows, self.listed, self.money = False, [], 0.0, {}
                    self.status, self.detail = "none", "Not set up"
            self.keychain.drop(ID)
            shutil.rmtree(self.folder, ignore_errors=True)
            if self.keychain.get(ID):
                raise connections.LinkError("This app no longer uses the key, but the Keychain would not delete it. You can delete it in Keychain Access.")
        return {"ok": True}


if __name__ == "__main__" and sys.argv[1:2] == ["key"] and len(sys.argv) == 4:
    sys.exit(give(sys.argv[2], sys.argv[3]))
