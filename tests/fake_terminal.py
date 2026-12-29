#!/usr/bin/env python3
"""A stand-in for Terminal and for the agents, so tests never open or close a real window.

fake_terminal.py setup DIR DATA       writes the commands and the board's config.json that put the stand-ins in place
fake_terminal.py open DIR SCRIPT      runs SCRIPT in a shell on a terminal device of its own, as Terminal does
fake_terminal.py osascript DIR ...    answers the two requests in terminals.py
fake_terminal.py agent DIR ...        connects to the board as Claude Code, Codex or agy would, and waits
fake_terminal.py shut DIR PID-AGENT   closes that agent's window as a person does, whatever runs in it: Terminal hangs up its terminal
fake_terminal.py stop DIR             ends the stand-ins that belong to DIR, and nothing else

Files in DIR change what happens: deny (macOS refuses), stubborn-AGENT (ignores requests to end), quit-AGENT (leaves by itself).
trust-AGENT holds the question it starts with, and it goes on only after Yes. pages-AGENT holds a page it shows before that, for as long as the file is there. screen-AGENT is what its terminal shows from then on.
ask-AGENT-N is a tool request (JSON): the agent runs its permission hook with it, and answer-AGENT-N gets what the hook said.
talk-AGENT is the id of the conversation it is in, and args-AGENT how it was started, one line each time. lost-AGENT: its earlier conversation cannot be opened.
With FAKE_HIDDEN=1 at setup the agents run without windows, as they normally do.
"""
import fcntl, json, os, pty, select, shlex, signal, subprocess, sys, threading, time, uuid
from pathlib import Path

what, home, rest = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
def held(f):      # what a file holds, or None. A test can take it away between a look and the reading, and the stand-in must live on
    try: return f.read_text()
    except FileNotFoundError: return None
home.mkdir(parents=True, exist_ok=True)


def running(w):      # not by device: macOS soon gives a finished window's device to a new one
    return int(not (home / ("ended-%d" % w["id"])).exists())


if what == "setup":      # then start the server with BOARD_OPEN=DIR/open and BOARD_OSASCRIPT=DIR/osascript, without BOARD_NO_TERMINAL
    data = Path(rest[0]); data.mkdir(parents=True, exist_ok=True)
    tools = home / "home/.local/bin"; tools.mkdir(parents=True, exist_ok=True)      # a home with all four tools in it, so nobody's own are used
    for name in ("open", "osascript", "agent"):
        f = home / name
        f.write_text("#!/bin/zsh -f\nexec %s %s %s %s \"$@\"\n" % tuple(shlex.quote(str(x)) for x in (sys.executable, Path(__file__).resolve(), name, home))); f.chmod(0o755)
    f = home / "grok"; f.write_text("#!/bin/zsh -f\nexec %s %s %s \"$@\"\n" % tuple(shlex.quote(str(x)) for x in (sys.executable, Path(__file__).resolve().with_name("fake_grok.py"), home))); f.chmod(0o755); (tools / "grok").unlink(missing_ok=True); (tools / "grok").symlink_to(f)
    for name in ("claude", "codex", "agy"): (tools / name).unlink(missing_ok=True); (tools / name).symlink_to(home / "agent")
    (data / "config.json").write_text(json.dumps(dict({k: str(home / "agent") for k in ("claude_command", "codex_command", "gemini_command")}, grok_command=str(home / "grok"), windows=os.environ.get("FAKE_HIDDEN") != "1")))
elif what == "open":
    if os.fork(): time.sleep(0.3); sys.exit()
    os.setsid(); (home / ("pid-%d" % os.getpid())).touch(); null = os.open(os.devnull, os.O_RDWR)
    for n in (0, 1, 2): os.dup2(null, n)
    child, fd = pty.fork()
    if not child:
        os.execv("/bin/zsh", ["-zsh", "-f", "-c", "'%s' ; exit" % rest[0]])
    n = child; tty = os.path.basename(fcntl.ioctl(fd, 0x40807453, bytes(128)).split(b"\0")[0].decode())      # TIOCPTYGNAME: the device's name
    while True:      # until the new shell has its device, or has already ended
        now = subprocess.run(["/bin/ps", "-o", "tty=,stat=", "-p", str(child)], capture_output=True, text=True).stdout.split()
        if len(now) < 2 or now[0] == tty or "Z" in now[1]: break
        time.sleep(0.05)
    (home / ("window-%d.json" % n)).write_text(json.dumps({"id": n, "tty": tty, "script": rest[0]}))
    try:
        while os.read(fd, 4096): pass
    except OSError: pass
    os.waitpid(child, 0)
    (home / ("ended-%d" % n)).touch()
elif what == "osascript":
    if (home / "deny").exists(): sys.exit("execution error: Not authorized to send Apple events to Terminal. (-1743)")
    text, args = rest[1], rest[2:]
    if args:
        f = home / ("window-%s.json" % args[0])
        if not f.exists(): print("closed")
        elif "/dev/" + json.loads(f.read_text())["tty"] != args[1]: print("changed")
        elif running(json.loads(f.read_text())): print("busy")
        else: f.unlink(); print("closed")
    else:
        for f in home.glob("window-*.json"):
            w = json.loads(f.read_text()); print("%d|/dev/%s|%d|1" % (w["id"], w["tty"], running(w)))
elif what == "shut":
    f, w = next((f, w) for f in home.glob("window-*.json") for w in [json.loads(f.read_text())] if w["script"].endswith("/%s.command" % rest[0]) and running(w))
    holder = int(subprocess.run(["/bin/ps", "-o", "ppid=", "-p", str(w["id"])], capture_output=True, text=True).stdout); assert (home / ("pid-%d" % holder)).exists()
    os.kill(holder, signal.SIGKILL); (home / ("ended-%d" % w["id"])).touch(); f.unlink()      # its end of the terminal goes with it
elif what == "stop":      # by the ids they left here, and only if that id is still a stand-in of this folder
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src")); import terminals
    ids = [int(f.name[4:]) for f in home.glob("pid-*")]; now = terminals.processes(ids); mine = [i for i in ids if i in now and str(Path(__file__).resolve().parent) in now[i]["command"] and str(home) in now[i]["command"]]
    mine += [k for i in mine for k in terminals.below(now, i) if k not in mine]      # the shell in between too: zsh can hang for good if its window goes while it prints
    for i in mine:
        try: os.kill(i, signal.SIGKILL)
        except ProcessLookupError: pass
elif what == "agent" and rest[-1:] in (["status"], ["--status"]): pass      # signed in
elif what == "agent" and rest == ["--version"]: print("codex-cli 0.179.0")
elif what == "agent" and rest == ["models"]: print("gemini-helium-high  Gemini Helium (High)")
elif what == "agent":
    (home / ("pid-%d" % os.getpid())).touch()
    where = next((json.loads(Path(rest[i + 1] + ("/.agents/mcp_config.json" if a == "--add-dir" else "")).read_text())["mcpServers"]["board"] for i, a in enumerate(rest) if a in ("--mcp-config", "--add-dir")), None)
    args = where["args"] if where else json.loads(next(a for a in rest if a.startswith("mcp_servers.board.args=")).split("=", 1)[1])
    me = args[args.index("--agent") + 1]
    with open(home / ("args-" + me), "a") as f: f.write(json.dumps(rest) + "\n")
    kind = "claude" if "--mcp-config" in rest else "gemini" if "--add-dir" in rest else "codex"; talk = rest[-2] if rest[0] == "resume" else next((rest[i + 1] for i, a in enumerate(rest) if a in ("--resume", "--conversation")), "")
    if talk and (home / ("lost-" + me)).exists():      # Gemini goes on in a new one, the others stop
        print("No conversation found")
        if kind != "gemini": sys.exit(1)
        talk = ""
    talk = talk or str(uuid.uuid4()); (home / ("talk-" + me)).write_text(talk); kept = home / (talk + ".jsonl")
    if kind == "claude": kept.touch()
    (home / ("hangs-up-" + me)).write_text("yes" if signal.getsignal(signal.SIGHUP) == signal.SIG_DFL else "no")
    if (home / ("stubborn-" + me)).exists():
        for s in (signal.SIGHUP, signal.SIGTERM): signal.signal(s, signal.SIG_IGN)
    pages, seen = home / ("pages-" + me), None      # what it shows before it starts, until the file is gone
    while pages.exists():
        try: now = pages.read_text()
        except FileNotFoundError: break
        if now != seen: seen = now; print("\x1b[H\x1b[2J" + now, end="", flush=True)
        time.sleep(0.05)
    if (home / ("trust-" + me)).exists():      # as the real ones do: arrow keys move, Enter chooses
        import tty, termios
        before, text = termios.tcgetattr(0), (home / ("trust-" + me)).read_text(); tty.setraw(0); lines = text.split("\n"); at = [i for i, x in enumerate(lines) if x[:3].strip() in ("❯", "›", ">")][0]; mark = lines[at].strip()[0]; other = next(i for i in (at + 1, at - 1) if lines[i].startswith("   "))
        while True:
            os.write(1, ("\x1b[H\x1b[2J" + "\r\n".join(lines)).encode()); key = os.read(0, 16)
            with open(home / ("keys-" + me), "ab") as f: f.write(key + b"|")
            if key == (b"\x1b[B" if other > at else b"\x1b[A"): lines[at], lines[other] = "   " + lines[at][3:], " " + mark + " " + lines[other][3:]; at, other = other, at
            elif key == b"\r": break
        termios.tcsetattr(0, termios.TCSANOW, before); os.write(1, b"\x1b[H\x1b[2J")
        if "Yes" not in lines[at]: sys.exit(1)
    def serve():
        global p; time.sleep(float(held(home / ("late-" + me)) or 0)); p = subprocess.Popen([sys.executable] + args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n" + json.dumps({"jsonrpc": "2.0", "id": 0, "method": "tools/list"}) + "\n"); p.stdin.flush(); (home / ("tools-" + me)).write_text(repr(time.time()))
    loads = threading.Thread(target=serve, daemon=True); loads.start()
    if kind != "gemini": loads.join()      # Gemini's program loads its tools beside the first question
    if kind != "codex":      # its own tool names the conversation before each question to the model, so before it can call the board
        says = {"session_id": talk, "transcript_path": str(kept)} if kind == "claude" else {"conversationId": talk, "rootConversationId": talk, "invocationNum": 0}
        own = json.loads(Path(rest[rest.index("--settings") + 1]).read_text())["hooks"]["UserPromptSubmit"][0]["hooks"] if kind == "claude" else json.loads((Path(rest[rest.index("--add-dir") + 1]) / ".agents/hooks.json").read_text())["board"]["PreInvocation"]
        asks = lambda: subprocess.run(own[0]["command"], shell=True, input=json.dumps(says), capture_output=True, text=True).stdout; begun = time.time(); said = asks()
        if kind == "gemini" and "terminate" in said:      # its turn is over before its model was asked. The next one begins with what is typed
            with open(home / "early", "a") as f: f.write(said + "\n")
            print("\x1b[H\x1b[2J? for shortcuts\n> ", end="", flush=True); line = sys.stdin.readline(); print("\x1b[H\x1b[2JWorking", flush=True)
            with open(home / ("begins-" + me), "a") as f: f.write(line)
            begun = time.time(); asks()
        (home / ("thinks-" + me)).write_text(repr(begun))
    loads.join()
    if not (home / ("blind-" + me)).exists(): p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": dict({"name": "wait", "arguments": {}}, **{"_meta": {"sessionId": talk, "threadId": talk}} if kind == "codex" else {})}) + "\n"); p.stdin.flush()
    print("I am", me, flush=True)
    def typed():      # what the owner types in its window, and how large that is
        if kind == "codex" and (home / ("box-" + me)).exists():      # with a place to type like the real one's, which a question on the screen replaces
            import tty; tty.setraw(0); text, line, ask = "", "─" * 60, home / ("asks-" + me)
            while True:
                asked = held(ask); os.write(1, ("\x1b[H\x1b[2J• Working\r\n" + (asked.replace("\n", "\r\n") if asked is not None else "%s\r\n› %s\r\n%s\r\n  gpt" % (line, text or "Ask Codex to do anything", line))).encode()); key = b""
                if select.select([0], [], [], 0.1)[0]: key = os.read(0, 4096)
                while key.startswith(b"\x1b[200~") and not key.endswith(b"\x1b[201~"): key += os.read(0, 4096)      # a paste can come in pieces
                with open(home / ("keys-" + me), "ab") as f: f.write(key)
                if ask.exists(): continue
                if key.startswith(b"\x1b[200~"): text += key[6:-6].decode()
                elif key == b"\r":
                    with open(home / ("typed-" + me), "a") as f: f.write(text + "\n")
                    text = ""
                elif set(key) == {127}: text = text[:-len(key)]
        for line in sys.stdin:
            with open(home / ("typed-" + me), "a") as f: f.write("%s %dx%d\n" % (line.strip(), *os.get_terminal_size(1)))
            print("You said", line.strip(), flush=True)
    threading.Thread(target=typed, daemon=True).start()
    # Gemini gets its settings as text, not as a file
    settings = next((json.loads(Path(rest[i + 1]).read_text())["hooks"] for i, a in enumerate(rest) if a == "--settings" and rest[i + 1].startswith("/")), {}); hook = settings["PermissionRequest"][0]["hooks"][0]["command"] if "PermissionRequest" in settings else next((json.loads(a.split("command=", 1)[1].rsplit("}]}]", 1)[0]) for a in rest if a.startswith("hooks.PermissionRequest=")), None)
    def asks(f):
        r = subprocess.run(hook, shell=True, input=f.with_name("doing-" + f.name).read_text(), capture_output=True, text=True); done = home / ("part-" + f.name); done.write_text(r.stdout + r.stderr); done.rename(home / f.name.replace("ask-", "answer-"))
    shown = None
    while not (home / ("quit-" + me)).exists():
        time.sleep(0.1)
        for f in home.glob("ask-%s-*" % me): f.rename(f.with_name("doing-" + f.name)); threading.Thread(target=asks, args=(f,), daemon=True).start()
        look = held(home / ("screen-" + me))
        if look != shown: shown = look; print("\x1b[H\x1b[2J" + (look or ""), end="", flush=True)
        if (home / ("run-" + me)).exists():      # something the agent runs in a terminal of its own
            what = (home / ("run-" + me)).read_text(); (home / ("run-" + me)).unlink(); child, fd = pty.fork(); got = b""
            if not child: os.execv("/bin/zsh", ["-zsh", "-f", "-c", "'%s' ; exit" % what])
            try:
                while True:
                    more = os.read(fd, 4096)
                    if not more: break      # macOS says the end this way, or with an error
                    got += more
            except OSError: pass
            os.waitpid(child, 0); (home / "ran").write_bytes(got); (home / "ran").rename(home / ("ran-" + me))
    p.stdin.close(); p.wait()      # it says goodbye to the board
