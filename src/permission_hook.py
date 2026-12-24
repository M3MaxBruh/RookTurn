#!/usr/bin/env python3
"""Claude Code and Codex run this when an agent needs permission. It asks the owner through the app and passes the answer back.

It says yes only when the app said the owner did. If the app is closed, or closes meanwhile, the answer is no.
The command line is the same for every agent, because Codex asks the owner to review each new one. The rest is in BOARD_HOOK_URL.
"""
import json
import os
import sys
import urllib.request

CLOSED = "The app that asks the owner is closed, so this was denied. Carry on without it, or wait and ask again later."


BY_HAND = """
Nothing went wrong, but there is nothing to do here. Codex and Claude Code run this by themselves when an agent needs permission.
You can close this window.

If Codex asked you to review it: click Show on the agent's card, and answer in the window that opens.
"""


def main():
    if sys.stdin.isatty():      # someone pasted the command into a terminal; the tools always hand over a request
        sys.exit(BY_HAND)
    given = sys.stdin.buffer.read()
    try:
        req = urllib.request.Request(os.environ["BOARD_HOOK_URL"], method="POST", data=given, headers={"Content-Type": "application/json", "X-Board": "1"})
        r = json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req).read())      # it takes as long as the owner does
        answer, why = r["answer"], r.get("message") or ""
    except Exception:
        answer, why = "deny", CLOSED
    if answer == "window":      # only the tool's own question can be used, so leave it to that
        return
    decision = {"behavior": "allow"} if answer == "allow" else {"behavior": "deny", "message": why or "The owner said no."}
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))


if __name__ == "__main__":
    main()
