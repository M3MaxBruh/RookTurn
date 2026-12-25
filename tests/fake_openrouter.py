#!/usr/bin/env python3
"""A stand-in for OpenRouter with a few hundred made-up models, for trying the page: fake_openrouter.py PORT

The key decides what it says: sk-or-test has a limit, sk-or-open has none, sk-or-empty has nothing left. Every other key is refused.
It answers what the board asks (what a key may spend, which models there are) and no more, so no agent can work with it.
"""
import json, sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

FREE = {"used": 45, "limit": 1000, "remaining": 955}
KEYS = {"sk-or-test": {"limit": 5, "limit_remaining": 4.25, "limit_reset": "monthly", "usage_daily": 0.38, "free_model_daily_requests": FREE},
        "sk-or-open": {"limit": None, "limit_remaining": None, "limit_reset": None, "usage_daily": 0, "free_model_daily_requests": FREE},
        "sk-or-empty": {"limit": 5, "limit_remaining": 0, "limit_reset": None, "usage_daily": 5, "free_model_daily_requests": {"used": 50, "limit": 50, "remaining": 0}}}
MAKERS = ("Northwind", "Bluefin", "Copper Labs", "Driftwood AI", "Ember & Oak", "Fieldstone", "Glasshouse", "Highwater", "Ironbark Research", "Juniper", "Kestrel", "Lantern")
NAMES = ("Harbor", "Meadow", "Quarry", "Summit", "Willow", "Orchard")
SIZES = (("Nano", 0.05, 0.2, 131072), ("Flash", 0.3, 1.2, 1048576), ("Pro", 2, 10, 262144), ("Ultra Reasoning Preview", 15, 75, 1000000))
EFFORTS = {"Nano": [], "Flash": ["low", "medium", "high"], "Pro": ["low", "medium", "high", "xhigh", "max"], "Ultra Reasoning Preview": ["high", "max"]}


def lists():
    """(what OpenRouter lists, the same for Codex)."""
    user, codex = [], []
    for i, maker in enumerate(MAKERS):
        for j, name in enumerate(NAMES):
            for size, a, b, room in SIZES:
                free = size == "Flash" and (i + j) % 6 == 0
                id = "-".join(("%s/%s %d %s" % (maker.replace("&", "and"), name, j + 1, size)).lower().split())
                price = {"prompt": str(a * (1 + i / 10) / 1e6), "completion": str(b * (1 + i / 10) / 1e6)}
                if size == "Pro": price["overrides"] = [{"min_prompt_tokens": 200000, "prompt": str(2 * a / 1e6)}]
                for free in (False, True) if free else (False,):
                    m = {"id": id + (":free" if free else ""), "name": "%s: %s %d %s%s" % (maker, name, j + 1, size, " (free)" if free else ""), "context_length": room, "supported_parameters": ["tools"],
                         "pricing": {"prompt": "0", "completion": "0"} if free else price, "expiration_date": "2027-03-01" if i == j else None}
                    user.append(m); codex.append({"slug": m["id"], "display_name": m["name"], "supported_reasoning_levels": [{"effort": e} for e in EFFORTS[size]], "default_reasoning_level": "max" if size == "Pro" else None, "base_instructions": ""})
    return user, codex


class Router(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        money, (user, codex) = KEYS.get((self.headers.get("Authorization") or "")[7:]), lists(); end = self.path.split("?")[0].split("/v1")[-1]
        code, d = (401, {"error": {"code": 401}}) if not money else (200, {"data": money}) if end == "/key" else (200, {"data": user}) if end == "/models/user" else (200, {"models": codex}) if end == "/models" else (404, {})
        data = json.dumps(d).encode(); self.send_response(code); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src")); from local_server import LocalServer
    LocalServer(("127.0.0.1", int(sys.argv[1])), Router).serve_forever()
