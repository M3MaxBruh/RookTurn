"""Local models: which servers there are, which models they offer, and how to reach them.

Ollama, LM Studio, oMLX and TensorFold are found by themselves when they are on this Mac. Others, on this Mac or
on another computer of the owner's own network, are added by address.

The rules, all kept here:
- This Mac needs no consent. A private network address needs it, for exactly that scheme, host and port. A public one is refused.
- A name is looked up once per connection. Every address it gives is checked, and only a checked address is connected to.
- No redirect is followed and no proxy is used.
- A key goes only to the scheme, host and port it was saved for. It is kept in the Mac's Keychain, or in memory for TensorFold.
  It is never part of a command, a log, an error, the page's state or the board's database.
"""
import errno
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

TYPES = [
    {"type": "ollama", "name": "Ollama", "example_url": "http://127.0.0.1:11434", "key": "none", "hint": "Found by itself when it is on this Mac.", "help_url": "https://docs.ollama.com"},
    {"type": "lmstudio", "name": "LM Studio", "example_url": "http://127.0.0.1:1234", "key": "optional", "hint": "Start its local server first.", "help_url": "https://lmstudio.ai/docs/developer"},
    {"type": "omlx", "name": "oMLX", "example_url": "http://127.0.0.1:8000", "key": "optional", "hint": "Load a model in oMLX first.", "help_url": ""},
    {"type": "tensorfold", "name": "TensorFold", "example_url": "http://127.0.0.1:8080/v1", "key": "required", "hint": "Copy its Local API connection. Each model it loads gets a new address and key.", "help_url": ""},
    {"type": "custom", "name": "Custom", "example_url": "http://127.0.0.1:8080/v1", "key": "optional", "hint": "Any server that speaks the OpenAI chat format.", "help_url": ""},
]
# What has to be switched on at another computer, since most servers only answer their own Mac at first.
SHARE = {
    "ollama": "On that computer, set OLLAMA_HOST to 0.0.0.0:11434 and restart Ollama. Ollama has no key, so everyone on your network can use it.",
    "lmstudio": "On that computer, turn on Serve on Local Network in LM Studio's server settings.",
    "omlx": "On that computer, set an API key in oMLX's settings, and then set the server's host to 0.0.0.0. Load a model.",
    "tensorfold": "TensorFold has to offer an address that other computers can reach. Each model it loads gets a new address and key.",
    "custom": "On that computer, let the server accept connections from the network, and give it a key if it can have one.",
}
TYPES = [dict(t, share=SHARE[t["type"]]) for t in TYPES]
NAMES = {t["type"]: t["name"] for t in TYPES}
EVERY = float(os.environ.get("BOARD_CHECK_EVERY", "5"))            # seconds between checks
WAIT = 3                 # seconds a server gets to answer a check
LINE = 4000              # Apple's tool splits longer lines and runs the rest as commands of their own
LOOKUP = 8               # seconds a whole check may take, name lookup included
ROOMY = 32768            # tokens; with less, a longer task may not fit
PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10", "fc00::/7", "fe80::/10")]
STOP_WORDS = re.compile(r"^(mlx|gguf|\d+bit|q\d.*|fp\d+|bf16|f16|dwq|awq|gptq|it|instruct|chat|a\d+b)$", re.I)
PUBLIC = "That address is on the public internet. Only this Mac and computers on your own network can be used."
SMALL = "Room for about %s tokens. Longer tasks may not fit. You can raise the context length in %s."
SLOW = "Not loaded yet, so its first answer can take a while."
CLOUD = "This model runs on Ollama's servers, so your project files would leave this Mac."
NO_TOOLS = "It cannot use tools, which the board needs."


class LinkError(Exception):
    """Written for the owner."""


class NeedsConsent(Exception):
    """It is another computer, and the owner has not said yes to it."""


def short_name(model):
    """Example-35B-A3B-MLX-4bit -> Example 35B"""
    parts = [p for p in re.split(r"[-_:\s]+", str(model).rstrip("/").split("/")[-1]) if p]
    keep = []
    for p in parts:
        if keep and (STOP_WORDS.match(p) or p == "latest"):
            break
        keep.append(p.upper() if re.match(r"^[\d.]+b$", p, re.I) else p)
    name = " ".join(keep) or str(model)
    return (name[0].upper() + name[1:])[:40]


def tidy_name(name):
    name = "".join(ch for ch in " ".join(str(name or "").split()) if ch.isprintable())
    if not name or len(name) > 40:
        raise LinkError("Give it a name of 1 to 40 characters.")
    return name


# ---------- addresses ----------
class Address:
    """A server's address in one tidy form."""
    def __init__(self, text):
        text = str(text or "").strip()
        if not text:
            raise LinkError("Enter the server's address.")
        if len(text) > 300 or not text.isascii() or re.search(r"[\s\\\x00-\x1f\x7f]", text):
            raise LinkError("That is not an address.")
        try:
            u = urlsplit(text if "//" in text else "http://" + text)
            host, port = (u.hostname or "").rstrip("."), u.port
        except ValueError:
            raise LinkError("That is not an address.")
        if u.scheme not in ("http", "https"):
            raise LinkError("Use an address that starts with http:// or https://.")
        if "@" in u.netloc or "?" in text or "#" in text:
            raise LinkError("Leave out any user name, password, ? or # part. A key goes in its own field.")
        path = re.sub(r"/+", "/", u.path).rstrip("/") or "/v1"
        if not host or port == 0 or "%" in host or not re.match(r"^[a-z0-9._:-]+$", host) or not re.match(r"^[\w./~-]+$", path) or ".." in path:
            raise LinkError("That is not an address.")
        try:
            host = str(ipaddress.ip_address(host))
        except ValueError:
            if ":" in host:
                raise LinkError("That is not an address.")
        self.scheme, self.host, self.port, self.path = u.scheme, host, port or (443 if u.scheme == "https" else 80), path
        shown = "[%s]" % host if ":" in host else host
        self.origin = "%s://%s:%d" % (u.scheme, shown, self.port)
        self.url = "%s://%s%s%s" % (u.scheme, shown, ":%d" % port if port else "", path)
        self.root = path[:-3] if path.endswith("/v1") else path      # where a server keeps its own, non-OpenAI pages


def where(ip):
    """"mac", "network" or "public". Anything not known to be near is public, IPv6 forms that carry an IPv4 address included."""
    v = ipaddress.ip_address(str(ip).split("%")[0])
    v = getattr(v, "ipv4_mapped", None) or v      # ::ffff:10.0.0.1 really is 10.0.0.1; other wrappings go somewhere else
    if v.is_loopback:
        return "mac"
    return "network" if any(v in n for n in PRIVATE if n.version == v.version) else "public"


def resolve(at):
    """("mac" or "network", the checked addresses). One public address among them is enough to refuse the name."""
    found = socket.getaddrinfo(at.host, at.port, 0, socket.SOCK_STREAM)
    kinds = {where(f[4][0]) for f in found}
    if "public" in kinds:
        raise LinkError(PUBLIC if len(kinds) == 1 else "%s has a public internet address as well as a private one. Use its private address instead, such as 192.168.x.x." % at.host)
    return "network" if "network" in kinds else "mac", [(f[0], f[4]) for f in found]


class Link(http.client.HTTPConnection):
    """A connection to addresses that were already checked. The name is not looked up again."""
    def __init__(self, at, spots, timeout):
        super().__init__(at.host, at.port, timeout=timeout)
        self.at, self.spots = at, spots

    def connect(self):
        error = OSError("no address")
        for family, spot in self.spots:
            s = socket.socket(family, socket.SOCK_STREAM)
            try:
                s.settimeout(min(self.timeout, WAIT))
                s.connect(spot)
                if self.at.scheme == "https":
                    s = ssl.create_default_context().wrap_socket(s, server_hostname=self.at.host)
                s.settimeout(self.timeout)
                self.sock = s
                return
            except OSError as e:
                error = e
                s.close()
        raise error


def link(at, consent, timeout):
    """(a connection that is ready to use, "mac" or "network")."""
    kind, spots = resolve(at)
    if kind == "network" and consent != at.origin:
        raise NeedsConsent(at.host)
    return Link(at, spots, timeout), kind


# ---------- keys ----------
def tidy_key(key):
    key = str(key or "").strip()
    if key and (len(key) > 4096 or not key.isascii() or not key.isprintable() or " " in key):
        raise LinkError("That does not look like a key. Copy it again, without spaces or line breaks.")
    return key or None


def leaks(text, key):
    """Whether this text repeats the key, or any six characters of it in a row."""
    text, n = str(text).lower(), 6
    for k in {key.lower(), quote(key, safe="").lower()} if key else ():
        if k in text or any(k[i:i + n] in text for i in range(len(k) - n + 1)):
            return True
    return False


class Keychain:
    """The Mac's own Keychain, through Apple's security tool.

    Commands go in through its standard input and keys come back through a pipe, so a key is never an argument that
    other programs could see. Each key is stored together with the scheme, host and port it belongs to.
    """
    def __init__(self, service, env=os.environ):
        self.service, self.tool, self.file = service, env.get("BOARD_SECURITY") or "/usr/bin/security", env.get("BOARD_KEYCHAIN") or ""
        self.off = bool(env.get("BOARD_HOME")) and not env.get("BOARD_SECURITY") and not self.file      # tests never open the person's own

    def ask(self, line):
        if self.off:
            return 1, ""
        try:
            r = subprocess.run([self.tool, "-i"], input=line + (' "%s"' % self.file if self.file else "") + "\n", capture_output=True, text=True, timeout=60)
            return r.returncode or (1 if "SecKeychain" in r.stderr or "error" in r.stderr.lower() else 0), r.stdout
        except (OSError, subprocess.SubprocessError, ValueError):
            return 1, ""

    def item(self, id):
        return '-a "%s" -s "%s"' % (id, self.service)

    def get(self, id):
        code, out = self.ask("find-generic-password %s -w" % self.item(id))
        try:
            d = json.loads(out)
            return (str(d["origin"]), str(d["key"])) if not code else None
        except (ValueError, KeyError, TypeError):
            return None

    def put(self, id, origin, key):
        secret = json.dumps({"origin": origin, "key": key}).encode().hex()
        line = "add-generic-password -U %s -X %s" % (self.item(id), secret)
        if len(line) + len(self.file) > LINE:
            raise LinkError("That key is too long for this Mac's Keychain. Nothing was changed.")
        self.ask(line)
        if self.get(id) != (origin, key):
            raise LinkError("The key could not be saved in this Mac's Keychain. Nothing was changed.")

    def drop(self, id):
        self.ask("delete-generic-password %s" % self.item(id))


# ---------- asking servers ----------
class Asker:
    """Asks one server a few questions over checked connections, with its key."""
    def __init__(self, at, consent, key):      # key(kind): the key for this address, once it is known where that is
        self.at, self.consent, self.find_key, self.key, self.error = at, consent, key, None, None

    def __call__(self, path, body=None, with_key=True):
        """(status, json or None). Status 0: nothing answered. -1: its certificate could not be checked."""
        c = None
        try:
            c, kind = link(self.at, self.consent, WAIT)
            self.key = self.find_key(kind)
            head = {"Authorization": "Bearer " + self.key} if self.key and with_key else {}
            data = json.dumps(body).encode() if body is not None else None
            c.request("POST" if data else "GET", path, data, dict(head, **({"Content-Type": "application/json"} if data else {})))
            r = c.getresponse()
            raw = r.read(4_000_000)
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, None
        except ssl.SSLError:
            return -1, None
        except (OSError, http.client.HTTPException, UnicodeError) as e:
            self.error = e
            return 0, None
        finally:
            if c:
                c.close()


ALLOW = "If macOS asks about your local network, choose Allow and try again. You find that choice in System Settings, Privacy & Security, Local Network."


def trouble(at, error):
    """Why another computer could not be reached: (one word for the page, what the owner reads). macOS does not say when it blocks an app, so that stays a guess."""
    if isinstance(error, (socket.gaierror, UnicodeError)):
        return "not_found", "No computer called %s was found. It may be off or asleep. %s" % (at.host, ALLOW)
    if isinstance(error, ConnectionRefusedError):
        return "not_shared", "%s is on, but nothing answers at port %d. Start the server there, and let other computers use it." % (at.host, at.port)
    if isinstance(error, (TimeoutError, socket.timeout)) or getattr(error, "errno", None) == errno.ETIMEDOUT:
        return "asleep", "%s does not answer. It may be asleep, off or behind a firewall." % at.host
    if getattr(error, "errno", None) in (errno.EHOSTUNREACH, errno.EHOSTDOWN, errno.ENETUNREACH, errno.EPERM, errno.EACCES):
        return "blocked", "This Mac cannot reach %s. %s Otherwise that computer may be off or on another network." % (at.host, ALLOW)
    return "", "Nothing answers at this address."


class Odd(Exception):
    """The server's answer decides the status: (status, detail)."""


def answer(got, shape):
    """The JSON of a good answer, or the status that a bad one means."""
    code, d = got
    if code == 200 and isinstance(d, dict) and isinstance(d.get(shape), list):
        return d
    if code in (401, 403):
        raise Odd("locked", "")
    if code <= 0:
        raise Odd(*(("off", "Nothing answers at this address.") if not code else ("error", "Its security certificate could not be verified.")))
    if 300 <= code < 400:
        raise Odd("error", "It sends visitors on to another address, which is never followed. Enter the final address.")
    raise Odd("error", "Something answered, but not in the format of this kind of server.")


def model(id, label=None, loaded=True, usable=True, why="", warning="", context=None, efforts=(), folder=None):
    context = context if isinstance(context, int) and not isinstance(context, bool) and context > 0 else None
    return {"id": id, "label": str(label or short_name(id))[:60], "loaded": loaded, "usable": usable, "why": "" if usable else why, "warning": warning if usable else "", "context": context, "efforts": list(efforts), "folder": folder}


def small(context, app):
    return SMALL % (format(context, ","), app) if isinstance(context, int) and 0 < context < ROOMY else ""


def ask_ollama(ask, known):
    root, out = ask.at.root, []
    tags = answer(ask(root + "/api/tags"), "models")["models"]
    code, d = ask(root + "/api/ps")
    running = {m.get("model") or m.get("name"): m for m in (d or {}).get("models") or [] if isinstance(m, dict)} if code == 200 else {}
    for m in tags:
        id = m.get("model") or m.get("name")
        if m.get("remote_host") or m.get("remote_model") or re.search(r"[:-]cloud$", id):
            out.append(model(id, loaded=False, usable=False, why=CLOUD))
            continue
        mark = (ask.at.origin, id, m.get("digest"))
        if mark not in known:      # asked once per model and version, not every few seconds
            code, show = ask(root + "/api/show", {"model": id})
            if code == 200 and isinstance(show, dict):
                known[mark] = show.get("capabilities"), ((show.get("thinking") or {}).get("values") or []), bool(show.get("remote_host") or show.get("remote_model"))
        can, levels, far = known.get(mark, (None, [], False))
        now = running.get(id)
        context = now.get("context_length") if now else None
        if far:
            out.append(model(id, loaded=False, usable=False, why=CLOUD))
        elif can is not None and "tools" not in can:
            out.append(model(id, loaded=bool(now), usable=False, why=NO_TOOLS))
        else:
            words = [v for v in levels if isinstance(v, str)]
            warn = small(context, "Ollama") or ("" if now else SLOW) if can is not None else "Ollama did not say whether it can use tools, which the board needs."
            out.append(model(id, loaded=bool(now), warning=warn, context=context, efforts=(["off"] if False in levels and words and "off" not in words else []) + words))
    return out


def ask_lmstudio(ask, known):
    out = []
    got = ask(ask.at.root + "/api/v1/models")
    if got[0] == 404:      # an older version, which says less
        for m in answer(ask(ask.at.root + "/api/v0/models"), "data")["data"]:
            fit, on = m.get("type") in ("llm", "vlm"), m.get("state") == "loaded"
            out.append(model(m["id"], loaded=on, usable=fit, why=NO_TOOLS, context=m.get("loaded_context_length") if on else None, warning="This version of LM Studio does not say whether it was trained to use tools."))
        return out
    for m in answer(got, "models")["models"]:
        on = [i for i in m.get("loaded_instances") or [] if isinstance(i, dict)]
        context = ((on[0].get("config") or {}).get("context_length")) if on else None
        trained = (m.get("capabilities") or {}).get("trained_for_tool_use")
        warn = " ".join(w for w in ("" if trained else "LM Studio does not list it as trained to use tools, so it may do poorly here.", small(context, "LM Studio") or ("" if on else SLOW)) if w)
        out.append(model(m["key"], m.get("display_name"), loaded=bool(on), usable=m.get("type") == "llm", why=NO_TOOLS, warning=warn, context=context))
    return out


def ask_omlx(ask, known):
    code, health = ask(ask.at.root + "/health", with_key=False)      # no key where none is needed
    if not code or not isinstance(health, dict) or "engine_pool" not in health:
        raise Odd(*(("off", "oMLX is not running.") if code == 0 else ("error", "Something answered, but it is not oMLX.")))
    if health.get("status") == "loading":
        raise Odd("error", "oMLX is still starting.")
    def levels(m):      # newer versions say this. "on" is a switch and not an effort, and next to it "off" would be the only choice
        said = m.get("reasoning_levels")
        return [e for e in said if isinstance(e, str)] if isinstance(said, list) and "on" not in said else []
    return [model(m["id"], loaded=bool(m.get("loaded")), usable=bool(m.get("loaded")), why="Load it in oMLX first.", folder=m.get("model_path"), efforts=levels(m),
                  context=m.get("max_context_window"), warning=small(m.get("max_context_window"), "oMLX"))
            for m in answer(ask(ask.at.root + "/v1/models/status"), "models")["models"]
            if m.get("engine_type") in ("llm", "vlm", None) and not m.get("is_hidden") and not m.get("is_helper")]


def ask_tensorfold(ask, known):
    return [model(m["id"], efforts=("low", "medium", "high", "max")) for m in answer(ask(ask.at.path + "/models"), "data")["data"]]


def ask_custom(ask, known):
    return [model(m["id"], loaded=None, warning="This server does not say whether the model can use tools, which the board needs.") for m in answer(ask(ask.at.path + "/models"), "data")["data"]]


ASK = {"ollama": ask_ollama, "lmstudio": ask_lmstudio, "omlx": ask_omlx, "tensorfold": ask_tensorfold, "custom": ask_custom}


def probe(type, at, consent, key, known):
    """One look at a server: (status, detail, models, the key it was sent, what is wrong with another computer or ""). NeedsConsent and refusals pass through."""
    ask = Asker(at, consent, key)
    try:
        models = [m for m in ASK[type](ask, known) if isinstance(m["id"], str) and 0 < len(m["id"]) <= 200 and m["id"].isprintable() and not (len(ask.key or "") > 7 and ask.key in m["id"] + " " + m["label"])]
        n, on = sum(m["usable"] for m in models), sum(m["loaded"] is True for m in models)
        if not n:
            why = "No model is loaded. Load one in %s." % NAMES[type] if type in ("omlx", "tensorfold") or not models else "It has no model that can work on the board."
            return "empty", why, models, ask.key, ""
        return "ready", "%d model%s %s" % ((on, "" if on == 1 else "s", "loaded") if on else (n, "" if n == 1 else "s", "ready to use")), models, ask.key, ""
    except Odd as e:
        what, why = trouble(at, ask.error) if e.args[0] == "off" and consent == at.origin and ask.error else ("", e.args[1])
        return e.args[0], why, [], ask.key, what
    except (AttributeError, KeyError, TypeError, ValueError):
        return "error", "Something answered, but not in the format of this kind of server.", [], ask.key, ""


class Route:
    """The way to one model, for local_agent.py. The key is looked up only once the address has been checked."""
    def __init__(self, at, consent, key, type):
        self.at, self.consent, self.find_key, self.type, self.key = at, consent, key, type, None

    def open(self, timeout):
        """A connection to the model's server. If another computer cannot be reached, a LinkError says why."""
        try:
            c, kind = link(self.at, self.consent, timeout)
            self.key = self.find_key(kind)
            c.connect()
        except NeedsConsent:
            raise LinkError("%s is another computer now. Test the connection again in Settings" % self.at.host)
        except (OSError, UnicodeError) as e:
            what, why = trouble(self.at, e) if self.consent == self.at.origin else ("", "")
            if not what:
                raise
            raise LinkError(why.rstrip("."))
        return c

    def path(self, end):
        return self.at.path + end

    def head(self):
        return {"Content-Type": "application/json", **({"Authorization": "Bearer " + self.key} if self.key else {})}

    def effort(self, word):
        return "none" if word == "off" and self.type == "ollama" else word

    def quoted(self, text):
        """A server's own words, fit to show: short, on one line, and never with the key in them."""
        text = " ".join(str(text).split())
        return "(its message is hidden, because it repeats the key)" if leaks(text, self.key) else "".join(ch for ch in text if ch.isprintable())[:200]


# ---------- what is installed on this Mac ----------
class Finder:
    """Which of the known apps are on this Mac, and where they answer. BOARD_FIND replaces the search in tests."""
    def __init__(self, env=os.environ):
        self.home, self.env = Path(env.get("BOARD_HOME") or Path.home()), env
        self.fixed = json.loads(env["BOARD_FIND"]) if env.get("BOARD_FIND") else {} if env.get("BOARD_HOME") else None

    def app(self, name, command=None, folder=None):
        return any((d / (name + ".app")).exists() for d in (Path("/Applications"), self.home / "Applications")) or bool(folder and (self.home / folder).exists()) or bool(
            command and shutil.which(command, path=self.env.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin"))

    def __call__(self):
        """{type: [addresses]}. No address: installed, but it is not known where it would answer."""
        if self.fixed is not None:
            return {t: [u for u in ([us] if isinstance(us, str) else us) if u] for t, us in self.fixed.items()}
        out = {}
        if self.app("Ollama", "ollama"):
            out["ollama"] = ["http://127.0.0.1:11434"]
        if self.app("LM Studio", "lms", ".lmstudio"):
            out["lmstudio"] = ["http://127.0.0.1:1234"]
        if self.app("oMLX", "omlx", ".omlx"):
            out["omlx"] = ["http://127.0.0.1:%d" % self.omlx_port()]
        folds = self.tensorfold()
        if folds or self.app("TensorFold"):
            out["tensorfold"] = folds
        return out

    def omlx_port(self):
        try:
            return int(json.loads((self.home / ".omlx/settings.json").read_text(encoding="utf-8"))["server"]["port"])
        except (OSError, ValueError, KeyError, TypeError):
            return 8000

    def tensorfold(self):
        """A model it loads runs as a process of its own, on a port of its own."""
        try:
            ps = subprocess.run(["/bin/ps", "-axo", "pid=,comm="], capture_output=True, text=True, timeout=5).stdout
            pids = [line.split(None, 1)[0] for line in ps.splitlines() if line.rstrip().endswith("tensorfold-native")]
            if not pids:
                return []
            out = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", ",".join(pids), "-iTCP", "-sTCP:LISTEN", "-Fn"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        return ["http://127.0.0.1:%d/v1" % p for p in sorted({int(x) for x in re.findall(r"^n\S*:(\d+)$", out, re.M)})]

    @property
    def app_key_file(self):
        return self.home / ".omlx/api.key"

    def app_key(self):
        """oMLX's own key. Read only after the owner chose that."""
        try:
            return tidy_key(self.app_key_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, LinkError):
            return None


# ---------- the list ----------
class Connections:
    """Lock order: the board's lock first, then self.lock. Never the other way round."""
    def __init__(self, board, service, env=os.environ, finder=None, keychain=None):
        self.b, self.finder, self.keychain = board, finder or Finder(env), keychain or Keychain(service, env)
        self.lock, self.saving = threading.RLock(), threading.Lock()
        self.taken_back = set()               # connections whose key the owner took back: nothing under way may use it any more
        self.memory, self.cache = {}, {}      # id -> {origin: key}, for TensorFold; and keys read from the Keychain
        self.known, self.state, self.ways, self.turn = {}, [], {}, 0
        self.places = {}                      # type -> addresses found on this Mac

    # ---------- saved rows ----------
    def rows(self):
        with self.b.cond:
            return {r["id"]: r for r in self.b.q("SELECT * FROM connections ORDER BY seq")}

    def listed(self):
        """Every connection to show: found ones in a fixed order, then added ones."""
        rows, out = self.rows(), []
        self.places = places = self.finder()
        taken = set()
        for r in rows.values():
            if r["id"] not in NAMES and r["url"]:
                taken.add(Address(r["url"]).origin)
        for t in NAMES:
            r, urls = rows.get(t), places.get(t)
            if urls is None and not r or t == "custom":
                continue
            if not r and urls and all(Address(u).origin in taken for u in urls):
                continue      # the owner added the same server by hand
            pinned = [r["url"]] if r and r["url"] else []
            urls = list(dict.fromkeys((urls or []) + pinned)) if t == "tensorfold" else pinned or urls or []      # each model TensorFold loads has an address of its own
            out.append(dict(r or {"id": t, "type": t, "name": NAMES[t], "key_source": None, "key_origin": None, "consent": None}, found=t in places, urls=urls))
        return out + [dict(r, found=False, urls=[r["url"]]) for r in rows.values() if r["id"] not in NAMES]

    def key(self, row, at, kind):
        """The saved key for this address, if it was saved for exactly this address."""
        source = row["key_source"]
        with self.lock:
            if row["id"] in self.taken_back:
                return None
            if at.origin in self.memory.get(row["id"], {}):
                return self.memory[row["id"]][at.origin]
            kept = self.cache.get(row["id"])
        if source == "app":
            return self.finder.app_key() if kind == "mac" and row["key_origin"] == at.origin else None
        if source != "keychain":
            return None
        if not kept:
            kept = self.keychain.get(row["id"]) or ("", "")      # a refusal is remembered too, so macOS does not ask every few seconds
            with self.lock:
                self.cache[row["id"]] = kept
        return kept[1] if kept and kept[0] == at.origin else None

    # ---------- looking ----------
    def see(self, row):
        """Look at one connection: (what the page shows, {model: way to it})."""
        with self.lock:
            has = bool(row["key_source"] or set(self.memory.get(row["id"], {})) & {Address(u).origin for u in row["urls"]})
            source = row["key_source"] or ("memory" if has else None)
        near = row["type"] == "omlx" and row["urls"] and where_literal(Address(row["urls"][0]).host) == "mac"
        e = {"id": row["id"], "type": row["type"], "name": row["name"], "url": Address(row["urls"][0]).url if row["urls"] else "", "found": row["found"], "network": bool(row["consent"]), "status": "off",
             "detail": "%s is not running." % row["name"] if row["found"] else "Nothing answers at this address.", "has_key": has, "key_source": source,
             "can": {"edit": True, "remove": not row["found"], "use_app_key": bool(near and source != "app" and self.finder.app_key_file.exists())},
             "why": {"remove": "Found on this Mac, so it is always listed."} if row["found"] else {}, "models": [], "trouble": ""}
        if row["type"] == "tensorfold" and row["found"] and not row["urls"]:
            e["detail"] = "TensorFold has no model loaded."
        best, ways = None, {}
        for url in row["urls"]:
            at = Address(url)
            try:
                status, detail, models, _, wrong = probe(row["type"], at, row["consent"], lambda kind: self.key(row, at, kind), self.known)
            except NeedsConsent:
                status, detail, models, wrong = "error", "%s is another computer now. Test it again to allow that." % at.host, [], ""
            except LinkError as x:
                status, detail, models, wrong = "error", str(x), [], ""
            if status == "locked":
                held = bool(self.key(row, at, "mac"))
                detail = ("It did not accept %s key." % ("oMLX's own" if source == "app" else "the saved")) if held else "A model is running. Copy its Local API connection in TensorFold and paste it here." if row["type"] == "tensorfold" else "It wants a key."
            for m in models:
                if m["usable"] and m["id"] not in ways:
                    ways[m["id"]] = (at, m)
            e["models"] += [m for m in models if m["id"] not in [x["id"] for x in e["models"]]]
            rank = ("ready", "locked", "empty", "error", "off").index(status)
            if best is None or rank < best:
                best, e["status"], e["url"], e["trouble"] = rank, status, at.url, wrong
                e["detail"] = "%s is not running." % row["name"] if status == "off" and row["found"] and not wrong else detail
        return e, {k: (row, at, m) for k, (at, m) in ways.items()}

    def check(self, only=None):
        """Look again now, at everything or at one connection. True if anything changed."""
        for _ in range(3):
            with self.lock:
                turn = self.turn
            rows = [r for r in self.listed() if only in (None, r["id"])]
            seen, threads = {}, []
            for r in rows:
                def look(r=r):
                    try:
                        seen[r["id"]] = self.see(r)
                    except Exception as x:      # one odd answer must not hide the others
                        seen[r["id"]] = self.blank(r, "error", "It could not be checked (%s)." % type(x).__name__), {}
                threads.append(threading.Thread(target=look, daemon=True))
                threads[-1].start()
            end = time.time() + LOOKUP
            for t in threads:
                t.join(max(0, end - time.time()))
            with self.lock:
                if turn != self.turn:
                    continue      # something was saved meanwhile, so this is already old
                old = {e["id"]: e for e in self.state}
                fresh = []
                for r in rows:
                    if r["id"] in seen:
                        fresh.append(seen[r["id"]][0])
                    elif r["id"] in old:      # still busy: it answers too slowly to be used now
                        far = bool(r["consent"])
                        fresh.append(dict(old[r["id"]], status="off", detail="It takes too long to answer." + (" That computer may be asleep or off." if far else ""), models=[], trouble="asleep" if far else ""))
                state = fresh if only is None else [next((f for f in fresh if f["id"] == e["id"]), e) for e in self.state] + [f for f in fresh if f["id"] not in old]
                changed, self.state = state != self.state, state
                self.ways = {**({} if only is None else {k: v for k, v in self.ways.items() if k[0] != only}), **{(id, m): w for id, (_, ways) in seen.items() for m, w in ways.items()}}
                return changed
        return True

    def blank(self, row, status, detail):
        """What the page shows for a connection that has not been looked at, or could not be."""
        return {"id": row["id"], "type": row["type"], "name": row["name"], "url": Address(row["urls"][0]).url if row["urls"] else "", "found": row["found"], "network": bool(row["consent"]), "status": status, "detail": detail,
                "has_key": bool(row["key_source"]), "key_source": row["key_source"], "can": {"edit": True, "remove": not row["found"], "use_app_key": False}, "why": {"remove": "Found on this Mac, so it is always listed."} if row["found"] else {}, "models": [], "trouble": ""}

    def watch(self, on_change):
        rows = self.listed()
        with self.lock:
            self.state = self.state or [self.blank(r, "checking", "Checking") for r in rows]
        on_change()
        while True:
            if self.check():
                on_change()
            time.sleep(EVERY)

    def snapshot(self):
        with self.lock:
            return [dict(e, can=dict(e["can"]), why=dict(e["why"]), models=[{k: m[k] for k in ("id", "label", "loaded", "usable", "why", "warning", "context")} for m in e["models"]]) for e in self.state]

    def details(self, id, name):
        """One usable model with what only the app needs: its effort levels, and its folder if it is on this Mac."""
        with self.lock:
            way = self.ways.get((id, name))
        return dict(way[2], near=not way[0]["consent"]) if way else None

    def problem(self, id, name):
        """Why this model cannot be used right now, or None if it can."""
        with self.lock:
            e = next((e for e in self.state if e["id"] == id), None)
            if (id, name) in self.ways:
                return None
        if not e:
            return "Its connection is not on the list any more"
        m = next((m for m in e["models"] if m["id"] == name), None)
        if m or e["status"] in ("ready", "empty"):
            return "%s cannot be used in %s: %s" % (short_name(name), e["name"], m["why"].rstrip(".").lower()) if m and m["why"] and e["type"] not in ("omlx", "tensorfold") else "%s is not loaded in %s" % (short_name(name), e["name"])
        return "%s: %s" % (e["name"], e["detail"].rstrip("."))

    def route(self, id, name):
        with self.lock:
            way = self.ways.get((id, name))
        if not way:
            raise LinkError(self.problem(id, name) or "That model is not available")
        row, at, _ = way
        return Route(at, row["consent"], lambda kind: self.key(row, at, kind), row["type"])

    # ---------- what the owner does ----------
    def one(self, id):
        row = next((r for r in self.listed() if r["id"] == id), None)
        if not row:
            raise LinkError("That connection is not on the list any more.")
        return row

    def attempt(self, d, saving):
        """What test and save both do first: (the answer for the page, and what a save would keep)."""
        row = self.one(str(d["id"])) if d.get("id") else None
        type = row["type"] if row else d.get("type")
        if type not in NAMES:
            raise LinkError("Choose what kind of server it is.")
        with self.lock:
            shown = next((e["url"] for e in self.state if row and e["id"] == row["id"]), "")
        old = Address(shown or row["urls"][0]) if row and row["urls"] else None
        if row:
            with self.lock:
                self.cache.pop(row["id"], None)      # the owner is trying again, so ask the Keychain again
        at = Address(d.get("url") or (old and old.url))
        typed, app = tidy_key(d.get("key")), d.get("use_app_key") is True
        with self.lock:
            same = bool(row) and at.origin in ([row["key_origin"]] if row["key_source"] else self.memory.get(row["id"], {}))      # the saved key belongs to exactly this address
        saved = row and (row["key_source"] or self.memory.get(row["id"])) and d.get("clear_key") is not True
        if app and not (type == "omlx" and row and at.origin in [Address(u).origin for u in self.places.get("omlx", [])] and where_literal(at.host) == "mac"):
            raise LinkError("Only oMLX on this Mac can use oMLX's own key.")
        keep = {"row": row, "type": type, "at": at, "key": typed, "source": None, "consent": None}
        no = {"ok": False, "url": at.url, "trouble": ""}
        consent = at.origin if d.get("allow_network") is True else row["consent"] if row else None
        try:
            kind = resolve(at)[0]
            if kind == "network":
                if consent != at.origin:
                    raise NeedsConsent
                keep["consent"] = at.origin
        except NeedsConsent:
            return dict(no, needs_network_consent=True, host=at.host, detail="%s is another computer. Files from your projects would be sent to it%s." % (
                at.host, "" if at.scheme == "https" else ", and without https others on the network could read them")), keep
        except (OSError, UnicodeError):
            if where_literal(at.host) is None and at.host != "localhost":      # it cannot be looked up, so ask as for another computer
                if consent != at.origin:
                    return dict(no, needs_network_consent=True, host=at.host, detail="%s could not be found right now, so it may be another computer. Files from your projects would be sent to it." % at.host), keep
                keep["consent"] = at.origin
            what, why = trouble(at, socket.gaierror()) if keep["consent"] else ("", "No computer called %s was found." % at.host)
            return dict(no, detail=why, trouble=what), keep
        if saved and not typed and not app and not same and not saving:
            return dict(no, needs_key=True, detail="The address changed, so the saved key was not sent. Paste the key for the new one."), keep
        if typed or app:
            keep["source"] = "app" if app else "memory" if type == "tensorfold" else "keychain"
            use = lambda kind: typed or (self.finder.app_key() if kind == "mac" else None)
        elif saved and same:
            keep["source"] = row["key_source"] or "memory"
            use = lambda kind: self.key(row, at, kind)
        else:
            use = lambda kind: None
        try:
            status, detail, models, sent, wrong = probe(type, at, keep["consent"], use, self.known)
        except NeedsConsent:      # the name began to point somewhere else between the two looks
            return dict(no, needs_network_consent=True, host=at.host, detail="%s is another computer. Files from your projects would be sent to it." % at.host), keep
        if status == "locked":
            what = "that" if typed else "oMLX's own" if app else "the saved"
            return dict(no, needs_key=True, detail="It did not accept %s key." % what if sent else "It wants a key."), keep
        shown = [{k: m[k] for k in ("id", "label", "loaded", "usable", "why", "warning", "context")} for m in models]
        return dict({"ok": status in ("ready", "empty"), "url": at.url, "detail": detail, "trouble": wrong}, models=shown), keep

    def test(self, d):
        return self.attempt(d, False)[0]

    def take_back(self, row):
        """Forget this connection's key and never send it again, whatever its server says. Returns a sentence if the Keychain would not delete it."""
        with self.b.cond:
            self.b.run("UPDATE connections SET key_source=NULL, key_origin=NULL WHERE id=?", row["id"])
            with self.lock:
                self.turn += 1
                self.taken_back.add(row["id"])
                self.memory.pop(row["id"], None)
                self.cache.pop(row["id"], None)
        if row["key_source"] == "keychain":
            self.keychain.drop(row["id"])
            if self.keychain.get(row["id"]):
                return " This app no longer uses the key, but the Keychain would not delete it."
        return ""

    def renamed(self, row, name, note):
        """What is left of a save when only the key was taken back: a new name perhaps, and a fresh look."""
        name = tidy_name(name or row["name"])
        if name != row["name"]:
            with self.b.cond:
                self.b.run("INSERT INTO connections(id,type,name,url) VALUES(?,?,?,'') ON CONFLICT(id) DO UPDATE SET name=excluded.name", row["id"], row["type"], name)
        self.check(row["id"])
        with self.lock:
            e = next((e for e in self.state if e["id"] == row["id"]), {"url": "", "detail": ""})
        return {"ok": True, "id": row["id"], "url": e["url"], "detail": e["detail"] + note}

    def save(self, d):
        with self.saving:
            left = ""
            if d.get("clear_key") is True and not str(d.get("key") or "").strip() and d.get("use_app_key") is not True and d.get("id"):
                row = self.one(str(d["id"]))
                left = self.take_back(row)      # first and always, so that nothing below can stop it
                if not d.get("url") or Address(d["url"]).url in [Address(u).url for u in row["urls"]]:
                    return self.renamed(row, d.get("name"), left)
            r, k = self.attempt(d, True)
            row, at = k["row"], k["at"]
            name = tidy_name(d.get("name") or (row or {}).get("name"))
            if not r["ok"] and (d.get("anyway") is not True or r.get("needs_key") or r.get("needs_network_consent")):
                return {x: v for x, v in r.items() if x != "models"}
            with self.b.cond:
                id = row["id"] if row else "c%d" % (int(self.b.setting("connections_made") or 0) + 1)
            source = k["source"]
            if source == "keychain" and k["key"]:
                self.keychain.put(id, at.origin, k["key"])      # first, so that nothing is saved if this fails
            url = at.url
            if row and row["found"] and at.origin in [Address(u).origin for u in self.places.get(row["type"], [])] and at.path == "/v1":
                url = ""      # follow the app if its own settings change
            with self.b.cond:
                if not row:
                    self.b.set_setting("connections_made", id[1:])
                self.b.run("INSERT INTO connections(id,type,name,url,key_source,key_origin,consent) VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, url=excluded.url, "
                           "key_source=excluded.key_source, key_origin=excluded.key_origin, consent=excluded.consent", id, k["type"], name, url, source if source != "memory" else None, at.origin if source else None, k["consent"])
            with self.lock:
                self.turn += 1
                self.cache.pop(id, None)
                if source:
                    self.taken_back.discard(id)
                if source == "memory" and k["key"]:
                    self.memory[id] = {at.origin: k["key"]}
                elif source != "memory":
                    self.memory.pop(id, None)
            if row and row["key_source"] == "keychain" and source != "keychain":
                self.keychain.drop(id)
            self.check(id)
            return {"ok": True, "id": id, "url": at.url, "detail": r["detail"] + left}

    def remove(self, d):
        with self.saving:
            row = self.one(str(d.get("id") or ""))
            if row["found"]:
                raise LinkError("Found on this Mac, so it is always listed.")
            with self.b.cond:
                used = self.b.one("SELECT p.name, a.label FROM agents a JOIN projects p ON p.id=a.project WHERE a.provider=? AND a.removed IS NULL AND p.archived=0", row["id"])
                if used:
                    raise LinkError("%s in %s uses it. Remove that agent first." % (used["label"], used["name"]))
                self.b.run("DELETE FROM connections WHERE id=?", row["id"])
                with self.lock:      # still under the board's lock, so no agent can choose it any more
                    self.turn += 1
                    self.taken_back.add(row["id"])
                    self.memory.pop(row["id"], None)
                    self.cache.pop(row["id"], None)
                    self.state = [e for e in self.state if e["id"] != row["id"]]
                    self.ways = {k: v for k, v in self.ways.items() if k[0] != row["id"]}
            if row["key_source"] == "keychain":
                self.keychain.drop(row["id"])


def where_literal(host):
    """Like where(), for a host that is written as an address. None for a name."""
    try:
        return where(host)
    except ValueError:
        return None
