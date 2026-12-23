#!/usr/bin/env python3
"""Codex runs this when it ends a turn, so the board can call it back if it is not listening."""
import json
import sys
import urllib.request

base, project = sys.argv[1:3]
agent, event = sys.argv[3] if len(sys.argv) > 4 else "codex", json.loads(sys.argv[-1])
if event.get("type") == "agent-turn-complete":
    req = urllib.request.Request("%s/api/hook/turn-ended?project=%s&agent=%s" % (base, project, agent), method="POST",
                                 data=json.dumps({"thread-id": event.get("thread-id")}).encode(),
                                 headers={"Content-Type": "application/json", "X-Board": "1"})
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5).read()
    except OSError:
        pass
