"""Holds one agent's terminal without a window, so the agent keeps running when the app closes.

    keeper.py keep               started by the app, with what to run as JSON on its standard input
    keeper.py show SOCKET TICKET run in a Terminal window that the app opened: shows the agent, and passes on what is typed

Only two may connect to its socket: the program that serves the app, recognised by the port it listens on, and one viewer
for each ticket that the app hands out, recognised by the script its window runs. An agent is neither.

What the agent prints is kept in memory only: the screen as it is now, and nothing older.
"""
import fcntl
import json
import os
import pty
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
import tty

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import screen  # noqa: E402
import terminals  # noqa: E402

SEND_EVERY = 0.2         # seconds between two looks at the screen for the app
TICKET = 60              # seconds a window has to connect
FULL = 4_000_000         # bytes a reader may fall behind before it is let go


def peer(conn):
    """The process at the other end, according to macOS."""
    return int.from_bytes(conn.getsockopt(0, 2, 4), sys.byteorder)      # SOL_LOCAL, LOCAL_PEERPID


def serves(pid, port):
    """Whether this process is the one that serves the app."""
    r = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-iTCP:%d" % port, "-sTCP:LISTEN", "-t"], capture_output=True, text=True, timeout=10)
    return r.stdout.split() == [str(pid)]


def window_of(pid, script):
    """Whether this process was started by this script in a window, and not from inside an agent."""
    procs = {k: (p["ppid"], p["command"]) for k, p in terminals.processes().items()}
    up = procs.get(pid, (0, ""))[0]
    name = procs.get(up, (0, ""))[1]
    if not name.startswith("/bin/zsh -f /") or os.path.realpath(name[len("/bin/zsh -f "):].rstrip()) != os.path.realpath(script):
        return False
    while up > 1:
        up, name = procs.get(up, (0, ""))
        if name.rstrip().endswith(" %s keep" % os.path.abspath(__file__)):
            return False
    return True


def set_size(fd, rows, cols):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Conn:
    """One end of a connection, with what still has to be sent."""
    def __init__(self, sock):
        self.sock, self.got, self.out, self.kind, self.sent = sock, b"", b"", None, None
        sock.setblocking(False)

    def fileno(self):
        return self.sock.fileno()


class Keeper:
    def __init__(self, spec):
        self.spec, self.size = spec, (spec["rows"], spec["cols"])
        self.screen = screen.Screen(*self.size)
        self.app = self.view = None
        self.conns, self.tickets, self.typed, self.looked = [], {}, b"", 0.0
        self.met = False      # the app has been here
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(spec["socket"])
        os.chmod(spec["socket"], 0o600)
        spec["own"] = os.stat(spec["socket"]).st_ino
        self.srv.listen(8)
        self.srv.setblocking(False)
        self.pid, self.fd = pty.fork()
        if not self.pid:
            try:
                for s in (signal.SIGHUP, signal.SIGPIPE, signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP):      # what this process ignores, the agent must not
                    signal.signal(s, signal.SIG_DFL)
                os.chdir("/")
                os.execve("/bin/zsh", ["/bin/zsh", "-il", spec["script"]], spec["env"])
            finally:
                os._exit(127)
        set_size(self.fd, *self.size)
        os.set_blocking(self.fd, False)

    # ---------- sending ----------
    def send(self, c, data):
        c.out += data
        if len(c.out) > FULL:
            self.drop(c)
        else:
            self.flush(c)

    def flush(self, c):
        try:
            while c.out:
                c.out = c.out[c.sock.send(c.out):]
        except BlockingIOError:
            pass
        except OSError:
            self.drop(c)

    def drop(self, c):
        if c not in self.conns:
            return
        self.conns.remove(c)
        c.sock.close()
        if c is self.app:
            self.app = None
        if c is self.view:
            self.view = None
            self.resize(*self.size)
            self.tell({"shown": False})

    def tell(self, what):
        if self.app:
            self.send(self.app, json.dumps(what).encode() + b"\n")

    def resize(self, rows, cols):
        rows, cols = max(5, min(rows, 500)), max(20, min(cols, 1000))
        try:
            set_size(self.fd, rows, cols)
        except OSError:
            pass
        self.screen.resize(rows, cols)

    # ---------- what arrives ----------
    def arrived(self, c):
        try:
            data = c.sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            return self.drop(c)
        c.got += data
        if c.kind == "view":
            return self.typing(c)
        if len(c.got) > 200_000:
            return self.drop(c)
        while b"\n" in c.got and c in self.conns and c.kind != "view":
            line, c.got = c.got.split(b"\n", 1)
            try:
                d = json.loads(line)
                self.hello(c, d) if not c.kind else self.told(d)
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, terminals.TerminalError):
                return self.drop(c)
        if c.kind == "view" and c.got:
            self.typing(c)

    def hello(self, c, d):
        """Who is it? Anyone who cannot show that is let go without a word."""
        if d["as"] == "app" and serves(peer(c.sock), self.spec["port"]):
            if self.app:
                self.drop(self.app)
            c.kind, self.app, self.met = "app", c, True
            self.tell({"child": self.pid, "shown": bool(self.view)})
            self.looked = 0.0
        elif d["as"] == "view" and time.time() < self.tickets.pop(d["ticket"], 0) and window_of(peer(c.sock), self.spec["window"]):
            if self.view:
                self.drop(self.view)
            c.kind, self.view = "view", c
            self.send(c, self.screen.paint())
            self.resize(int(d["rows"]), int(d["cols"]))
            self.tell({"shown": True})
        else:
            self.drop(c)

    def told(self, d):
        if d["do"] == "ticket":
            self.tickets = {d["ticket"]: time.time() + TICKET}      # one window at a time
            self.tell({"ticket": d["ticket"]})
        elif d["do"] in ("type", "write"):      # only while the question it answers is still on the screen, or what it adds to in the place to type
            self.read()
            now = squeeze("".join(self.screen.text()))
            ok = all(squeeze(w) in now for w in d["while"]) and (d["do"] == "type" or typing_box(self.screen.text()) == squeeze("›" + d["box"]))
            if ok:
                self.typed += d["keys"].encode()
            self.tell({"typed": d["id"], "ok": ok})

    def typing(self, c):
        while len(c.got) >= 5:
            n = int.from_bytes(c.got[1:5], "big")
            if len(c.got) < 5 + n:
                return
            what, data, c.got = c.got[:1], c.got[5:5 + n], c.got[5 + n:]
            if what == b"k":
                self.typed += data
            elif what == b"s" and n == 4:
                self.resize(*struct.unpack(">HH", data))

    def read(self):
        """Take in what the agent wrote. False once its terminal is gone."""
        for _ in range(16):
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return True
            except OSError:
                return False
            if not data:
                return False
            replies = self.screen.feed(data)
            if self.view:
                self.send(self.view, data)      # its own terminal answers questions about itself
            else:
                self.typed += replies
        return True

    def look(self):
        """Send the app the screen, if it changed."""
        if self.app and time.time() - self.looked >= SEND_EVERY:
            self.looked, now = time.time(), self.screen.text()
            if now != self.app.sent:
                self.app.sent = now
                self.tell({"screen": now})

    def run(self):
        while True:
            writing = [c for c in self.conns if c.out] + ([self.fd] if self.typed else [])
            ready, free, _ = select.select([self.fd, self.srv] + self.conns, writing, [], SEND_EVERY if self.app and self.screen.text() != self.app.sent else 5)
            if self.fd in ready and not self.read():
                break
            if self.fd in free:
                try:
                    self.typed = self.typed[os.write(self.fd, self.typed[:512]):]
                except BlockingIOError:
                    pass
                except OSError:
                    break
            if self.srv in ready:
                for c in [c for c in self.conns if not c.kind][:-8]:      # those that never said who they are
                    self.drop(c)
                try:
                    self.conns.append(Conn(self.srv.accept()[0]))
                except OSError:
                    pass
            for c in list(self.conns):
                if c in free:
                    self.flush(c)
                if c in ready and c in self.conns:
                    self.arrived(c)
            self.look()
        self.end()

    def end(self):
        """The agent has ended, or macOS took its terminal away."""
        os.close(self.fd)
        until = time.time() + 10      # one that ended at once: the app is still on its way to ask, and wants to know why
        while not self.met and time.time() < until:
            for c in select.select([self.srv] + self.conns, [], [], 0.5)[0]:
                if c is self.srv:
                    self.conns.append(Conn(self.srv.accept()[0]))
                else:
                    self.arrived(c)
        code = None
        for _ in range(100):
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                code = os.waitstatus_to_exitcode(status)
                break
            time.sleep(0.05)
        self.looked = 0.0
        self.look()
        self.tell({"ended": code})
        for c in list(self.conns):      # a last chance for what is still to be sent
            c.sock.setblocking(True)
            c.sock.settimeout(2)
            try:
                c.sock.sendall(c.out)
            except OSError:
                pass
            c.sock.close()


def typing_box(lines):
    """What stands in Codex's place to type, from its mark to the line below. A question has the mark at its options instead, and what was said earlier stands further up."""
    at = max((i for i, x in enumerate(lines) if x.startswith("›")), default=None)
    if at is None:
        return None
    end = next((i for i in range(at + 1, len(lines)) if len(lines[i].strip()) > 10 and set(lines[i].strip()) == {"─"}), None)
    return squeeze("".join(lines[at:end])) if end else None


def squeeze(text):
    """Without spaces and line ends, so that a line broken somewhere else still counts as the same."""
    return "".join(text.split())


def keep():
    spec = json.load(sys.stdin)
    if os.fork():      # nobody's child, so nobody has to wait for it
        os._exit(0)
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for n in (0, 1, 2):
        os.dup2(null, n)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    os.umask(0o077)
    try:
        Keeper(spec).run()
    finally:
        try:
            if os.stat(spec["socket"]).st_ino == spec.get("own"):      # the next one may already be here, in the same place
                os.unlink(spec["socket"])
        except OSError:
            pass


# ---------- the window onto it ----------
def show(path, ticket):
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(path)
        size = os.get_terminal_size(0)
        s.sendall(json.dumps({"as": "view", "ticket": ticket, "rows": size.lines, "cols": size.columns}).encode() + b"\n")
    except OSError:
        return print("It is not running any more.")
    before = termios.tcgetattr(0)
    wake, bell = os.pipe()
    os.set_blocking(bell, False)
    signal.signal(signal.SIGWINCH, lambda *a: None)
    signal.set_wakeup_fd(bell)

    def frame(what, data):
        s.sendall(what + len(data).to_bytes(4, "big") + data)
    got = False
    try:
        tty.setraw(0)
        while True:
            ready = select.select([0, s, wake], [], [])[0]
            if wake in ready:
                os.read(wake, 64)
                size = os.get_terminal_size(0)
                frame(b"s", struct.pack(">HH", size.lines, size.columns))
            if s in ready:
                data = s.recv(65536)
                if not data:
                    break
                got = True
                while data:
                    data = data[os.write(1, data):]
            if 0 in ready:
                data = os.read(0, 4096)
                if not data:
                    break
                frame(b"k", data)
    except OSError:
        pass
    finally:
        try:
            termios.tcsetattr(0, termios.TCSADRAIN, before)
        except termios.error:
            pass
    os.write(1, b"\x1b[?1049l\x1b[?1000;1002;1003;1004;1006;2004l\x1b[?1l\x1b[?25h\x1b[0m\r\n")
    print("It has ended, or this window is no longer connected to it." if got else "This window was not let in. Close it and click Show again.")


if __name__ == "__main__":
    if sys.argv[1:] == ["keep"]:
        keep()
    elif len(sys.argv) == 4 and sys.argv[1] == "show":
        show(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
