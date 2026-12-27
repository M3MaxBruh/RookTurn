"""Local model connections: addresses, consent, keys and what each kind of server says, against stand-in servers."""
import atexit, errno, json, os, shutil, socket, stat, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parent.parent / "src")]
sys.dont_write_bytecode = True
if "BOARD_DATA" not in os.environ:      # never this person's own board
    os.environ["BOARD_DATA"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["BOARD_DATA"], True)
import connections as C, server as S
from local_server import LocalServer

MODEL = "Example-35B-A3B-MLX-4bit"
SECURITY = """#!/usr/bin/env python3
# Stands in for Apple's security tool: one file per item, and a list of the arguments it was started with.
import json, os, shlex, sys
d = os.path.dirname(os.path.abspath(__file__)); open(d + "/args.log", "a").write(json.dumps(sys.argv[1:]) + "\\n")
for line in sys.stdin:
    w = shlex.split(line); a = {w[i]: w[i + 1] for i in range(1, len(w) - 1) if w[i] in ("-a", "-s", "-X")}; f = d + "/item-" + a["-a"]
    if os.path.exists(d + "/refuse"): sys.stderr.write("SecKeychain refused\\n"); sys.exit(1)
    if w[0].startswith("add"): open(f, "w").write(bytes.fromhex(a["-X"]).decode())
    elif w[0].startswith("find") and os.path.exists(f): print(open(f).read())
    elif w[0].startswith("delete") and os.path.exists(f) and not os.path.exists(d + "/keep"): os.remove(f)
    else: sys.stderr.write("SecKeychainSearchCopyNext: not found\\n")
"""

class Fake:
    """Serves self.pages[path] = (needs key, body) on a free port. A body can be (status, headers, body)."""
    def __init__(self, key=None, host="127.0.0.1"):
        fake = self; self.pages, self.key, self.seen = {}, key, []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                fake.seen.append((self.path, self.headers.get("Authorization"), self.headers.get("Host"))); self.rfile.read(int(self.headers.get("Content-Length") or 0))
                locked, body = fake.pages.get(self.path, (False, None)); more = {}
                code = 401 if locked and fake.key and self.headers.get("Authorization") != "Bearer " + fake.key else 200 if body is not None else 404
                if code == 200 and isinstance(body, tuple): code, more, body = body
                data = body if isinstance(body, bytes) and code != 401 else json.dumps(body if code != 401 else {"error": "no"}).encode()
                self.send_response(code); [self.send_header(*h) for h in more.items()]; self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
            do_POST = do_GET
        class V6(LocalServer): address_family = socket.AF_INET6
        self.srv = (V6 if ":" in host else LocalServer)((host, 0), H); self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()
    def close(self): self.srv.shutdown(); self.srv.server_close()

def model(id, loaded=True, **more): return dict({"id": id, "loaded": loaded, "engine_type": "llm"}, **more)
def openai(*ids): return {"/v1/models": (True, {"data": [{"id": i} for i in ids]})}

class Links(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name); (self.tmp / "security").write_text(SECURITY); (self.tmp / "security").chmod(0o755)
        self.env = {"BOARD_HOME": t.name, "BOARD_SECURITY": str(self.tmp / "security")}; self.board = S.Board(self.tmp / "b.db"); self.board.catalog = S.catalog.Catalog(None, lambda: dict(S.DEFAULT_CONFIG), self.env); self.c = self.start()
        real = socket.getaddrinfo; self.names, self.asked = {}, []
        def look(host, port, *a, **k):
            self.asked.append(host)
            if host not in self.names: return real(host, port, *a, **k)
            ips = self.names[host]; ips = ips.pop(0) if isinstance(ips[0], list) and len(ips) > 1 else ips[0] if isinstance(ips[0], list) else ips
            return [f for ip in ips for f in real(ip, port, *a, **k)]
        socket.getaddrinfo = look; self.addCleanup(setattr, socket, "getaddrinfo", real)
    def start(self, **find): return C.Connections(self.board, "test", dict(self.env, BOARD_FIND=json.dumps(find)) if find else self.env)
    def fake(self, *a, **k): f = Fake(*a, **k); self.addCleanup(f.close); return f
    def refused(self, go, *a):
        with self.assertRaises(C.LinkError) as e: go(*a)
        return str(e.exception)
    def everything_written(self):
        """All the app keeps or shows, except the Keychain itself."""
        return json.dumps(self.c.snapshot()) + "".join(self.board.db.iterdump()) + ((self.tmp / "args.log").read_text() if (self.tmp / "args.log").exists() else "")

    # ---------- addresses ----------
    def test_many_calls_at_the_same_moment_all_arrive(self):
        class Hello(BaseHTTPRequestHandler):
            def do_GET(self): self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
            def log_message(self, *a): pass
        srv = LocalServer(("127.0.0.1", 0), Hello); srv.handle_error = lambda *a: None; threading.Thread(target=srv.serve_forever, daemon=True).start(); self.addCleanup(lambda: (srv.shutdown(), srv.server_close())); lost = []
        def call():
            try:
                start.wait()
                with socket.create_connection(srv.server_address, 10) as c:
                    c.sendall(b"GET / HTTP/1.0\r\n\r\n"); self.assertTrue(c.recv(99))
            except Exception as e: lost.append(repr(e))
        for _ in range(8):
            start = threading.Barrier(40); all_ = [threading.Thread(target=call) for _ in range(40)]; [t.start() for t in all_]; [t.join() for t in all_]
        self.assertEqual(lost, [])

    def test_addresses(self):
        for text, url, origin in (("127.0.0.1:9000", "http://127.0.0.1:9000/v1", "http://127.0.0.1:9000"), ("HTTP://LocalHost:9000/v1/", "http://localhost:9000/v1", "http://localhost:9000"), ("https://box.local", "https://box.local/v1", "https://box.local:443"),
                                  ("http://[::1]:9000//api/", "http://[::1]:9000/api", "http://[::1]:9000"), ("http://[0:0:0:0:0:0:0:1]:9", "http://[::1]:9/v1", "http://[::1]:9"), ("box.local.:80", "http://box.local:80/v1", "http://box.local:80")):
            a = C.Address(text); self.assertEqual((a.url, a.origin), (url, origin))
        for bad in ("", "ftp://127.0.0.1", "file:///etc/passwd", "http://a:b@127.0.0.1", "http://@127.0.0.1", "http://127.0.0.1/v1?key=x", "http://127.0.0.1/?", "http://127.0.0.1/#k", "http://127.0.0.1:x", "http://127.0.0.1:99999", "http://127.0.0.1:0", "http://", "http://127.0.0.1/a b",
                    "http://127.0.0.1\\@example.com", "http://127.0.0.1/../x", "http://exämple.local", "http://[fe80::1%25en0]:80", "http://a\n.local", "x" * 400): self.refused(C.Address, bad)

    def test_where_an_address_is(self):
        for ip, kind in {"127.0.0.1": "mac", "127.8.8.8": "mac", "::1": "mac", "::ffff:127.0.0.1": "mac", "10.1.2.3": "network", "172.16.0.1": "network", "192.168.1.5": "network", "169.254.1.1": "network", "100.64.0.1": "network", "fd00::1": "network", "fe80::1%en0": "network",
                         "::ffff:192.168.1.5": "network", "172.32.0.1": "public", "100.128.0.1": "public", "8.8.8.8": "public", "0.0.0.0": "public", "::": "public", "224.0.0.1": "public", "255.255.255.255": "public", "2606:4700::1": "public", "::ffff:8.8.8.8": "public",
                         "64:ff9b::7f00:1": "public", "64:ff9b::a00:1": "public", "2002:7f00:1::": "public", "2002:c0a8:105::1": "public", "::10.0.0.1": "public", "::127.0.0.1": "public", "2001:0:7f00:1::": "public"}.items(): self.assertEqual(C.where(ip), kind, ip)

    def test_this_mac_in_other_spellings(self):
        f = self.fake(); f.pages = openai("m-1"); six = self.fake(host="::1"); six.pages = openai("m-6")
        for host, port, id in (("localhost", f.port, "m-1"), ("[::ffff:127.0.0.1]", f.port, "m-1"), ("127.1", f.port, "m-1"), ("[::1]", six.port, "m-6")):
            r = self.c.test({"type": "custom", "url": "http://%s:%d" % (host, port)}); self.assertEqual((r["ok"], [m["id"] for m in r.get("models", [])]), (True, [id]), host)
        for host in ("[::ffff:192.168.1.5]", "[fd00::5]"): self.assertTrue(self.c.test({"type": "custom", "url": "http://%s:9" % host})["needs_network_consent"])
        for host in ("[::ffff:8.8.8.8]", "[64:ff9b::a00:1]", "0.0.0.0", "134744072"): self.assertIn("public internet", self.refused(self.c.test, {"type": "custom", "url": "http://%s:9" % host}))

    def test_a_name_with_a_public_address_is_refused(self):
        f = self.fake(); f.pages = openai("m"); self.names["two.local"] = ["127.0.0.1", "8.8.8.8"]
        self.assertIn("as well as a private one", self.refused(self.c.test, {"type": "custom", "url": "http://two.local:%d" % f.port, "allow_network": True})); self.assertEqual(f.seen, [])

    def test_a_name_that_changes(self):
        f = self.fake("k-123456"); f.pages = openai("m"); url = "http://box.local:%d" % f.port
        # The check and the connection use one lookup: what comes back later is never connected to unchecked.
        self.names["box.local"] = [["127.0.0.1"], ["127.0.0.1"], ["8.8.8.8"]]; self.assertTrue(self.c.save({"type": "custom", "name": "Box", "url": url, "key": "k-123456"})["ok"]); f.seen.clear()
        self.names["box.local"] = ["8.8.8.8"]; self.c.check(); e = self.c.snapshot()[0]; self.assertEqual(e["status"], "error"); self.assertIn("public internet", e["detail"]); self.assertEqual(f.seen, [])
        self.assertRaises(C.LinkError, self.c.route, "c1", "m")
        self.names["box.local"] = ["127.0.0.1"]; self.c.check(); way = self.c.route("c1", "m")      # it changes between the choice and the conversation
        self.names["box.local"] = ["192.168.1.9"]; self.assertIn("another computer now", self.refused(way.open, 1)); self.assertIsNone(way.key)
        self.c.check(); self.assertIn("another computer now", self.c.snapshot()[0]["detail"]); self.assertTrue(self.c.test({"id": "c1"})["needs_network_consent"])
        self.names["box.local"] = [["127.0.0.1"], ["8.8.8.8"]]; self.asked.clear(); at = C.Address(url); con, kind = C.link(at, None, 1); con.request("GET", "/v1/models"); con.getresponse().read(); con.close(); self.assertEqual((self.asked, kind), (["box.local"], "mac"))

    def test_no_redirect_is_followed(self):
        far = self.fake(); far.pages = openai("elsewhere"); f = self.fake("k-123456"); f.pages = {"/v1/models": (True, (302, {"Location": "http://127.0.0.1:%d/v1/models" % far.port}, {}))}
        r = self.c.test({"type": "custom", "url": "http://127.0.0.1:%d" % f.port, "key": "k-123456"}); self.assertFalse(r["ok"]); self.assertIn("never followed", r["detail"]); self.assertEqual(far.seen, [])

    def test_no_proxy_is_used(self):
        f, proxy = self.fake(), self.fake(); f.pages = openai("m"); old = dict(os.environ); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(http_proxy="http://127.0.0.1:%d" % proxy.port, HTTP_PROXY="http://127.0.0.1:%d" % proxy.port, ALL_PROXY="http://127.0.0.1:%d" % proxy.port)
        self.assertTrue(self.c.test({"type": "custom", "url": "http://127.0.0.1:%d" % f.port})["ok"]); self.assertEqual(proxy.seen, [])

    # ---------- consent ----------
    def test_consent(self):
        f = self.fake(); f.pages = openai("m"); near = C.PRIVATE; self.addCleanup(setattr, C, "PRIVATE", near); real = C.where
        C.where = lambda ip: "network" if str(ip) == "127.0.0.1" else real(ip); self.addCleanup(setattr, C, "where", real)      # this Mac plays the other computer
        d = {"type": "custom", "name": "Den", "url": "http://127.0.0.1:%d" % f.port}
        for go in (self.c.test, self.c.save): r = go(d); self.assertEqual((r["ok"], r["needs_network_consent"], r["host"]), (False, True, "127.0.0.1")); self.assertIn("without https", r["detail"])
        self.assertEqual((f.seen, self.c.snapshot()), ([], [])); self.assertTrue(self.c.save(dict(d, anyway=True))["needs_network_consent"])
        self.assertTrue(self.c.test(dict(d, allow_network=True))["ok"]); self.assertTrue(self.c.test(d)["needs_network_consent"])      # a test does not remember
        self.assertEqual(self.c.save(dict(d, allow_network=True))["id"], "c1"); self.assertTrue(self.c.snapshot()[0]["network"]); self.assertTrue(self.c.test({"id": "c1"})["ok"]); f.seen.clear()
        other = self.fake(); other.pages = openai("m"); self.assertTrue(self.c.test({"id": "c1", "url": "http://127.0.0.1:%d" % other.port})["needs_network_consent"]); self.assertEqual(other.seen, [])      # another port needs its own
        again = self.start(); again.check(); self.assertEqual(again.snapshot()[0]["status"], "ready")

    def test_why_another_computer_cannot_be_reached(self):
        """This Mac plays the other computer, and its answers are made up: a real attempt would make macOS ask about the local network."""
        f = self.fake(); f.pages = openai("m"); real = C.where; C.where = lambda ip: "network" if str(ip) == "127.0.0.1" else real(ip); self.addCleanup(setattr, C, "where", real)
        self.names["den.local"] = ["127.0.0.1"]; d = {"type": "custom", "name": "Den", "url": "http://den.local:%d" % f.port, "allow_network": True}; self.assertEqual(self.c.save(d)["id"], "c1"); way = self.c.route("c1", "m")
        connect, look = C.Link.connect, C.resolve; self.addCleanup(setattr, C.Link, "connect", connect); self.addCleanup(setattr, C, "resolve", look)
        def fail(e):
            def go(*a): raise e
            C.Link.connect, C.resolve = (connect, go) if isinstance(e, socket.gaierror) else (go, look)
        for e, word, say in ((ConnectionRefusedError(errno.ECONNREFUSED, ""), "not_shared", "is on, but nothing answers at port %d" % f.port), (TimeoutError(), "asleep", "may be asleep"), (socket.timeout(), "asleep", "may be asleep"),
                             (OSError(errno.EHOSTUNREACH, ""), "blocked", "Privacy & Security, Local Network"), (OSError(errno.EPERM, ""), "blocked", "choose Allow"), (socket.gaierror(8, ""), "not_found", "No computer called den.local")):
            fail(e)
            for go in (self.c.test, self.c.save): r = go(d); self.assertEqual((r["ok"], r["trouble"]), (False, word)); self.assertIn(say, r["detail"])
            self.c.check(); s = self.c.snapshot()[0]; self.assertEqual((s["status"], s["trouble"], s["models"]), ("off", word, [])); self.assertIn(say, s["detail"]); self.assertIn(say, self.c.problem("c1", "m"))
            if word != "not_found": self.assertIn(say, self.refused(way.open, 1))      # and in the middle of its work
        fail(OSError(errno.EIO, "")); r = self.c.test(d); self.assertEqual((r["trouble"], r["detail"]), ("", "Nothing answers at this address."))      # no guess where there is no reason
        C.Link.connect, C.resolve = connect, look; self.c.check(); s = self.c.snapshot()[0]; self.assertEqual((s["status"], s["trouble"]), ("ready", ""))      # and it comes back by itself
        C.where = real; self.names["here.local"] = ["127.0.0.1"]; fail(ConnectionRefusedError())
        r = self.c.test({"type": "custom", "url": "http://here.local:%d" % f.port}); self.assertEqual((r["trouble"], r["detail"]), ("", "Nothing answers at this address."))      # this Mac needs no such words

    def test_a_slow_computer_does_not_hold_up_the_rest(self):
        f = self.fake(); f.pages = openai("m"); self.c.save({"type": "custom", "name": "Near", "url": "http://127.0.0.1:%d" % f.port}); real, wait = C.where, C.LOOKUP; self.addCleanup(setattr, C, "where", real); self.addCleanup(setattr, C, "LOOKUP", wait)
        C.where = lambda ip: "network" if str(ip) == "127.0.0.1" else real(ip); self.names["den.local"] = ["127.0.0.1"]; self.c.save({"type": "custom", "name": "Den", "url": "http://den.local:%d" % f.port, "allow_network": True}); C.where = real
        see, held = self.c.see, threading.Event(); self.addCleanup(held.set); self.c.see = lambda r: held.wait(20) and None if r["id"] == "c2" else see(r); C.LOOKUP = 0.3; self.c.check()
        near, den = self.c.snapshot(); self.assertEqual((near["status"], near["trouble"]), ("ready", "")); self.assertEqual((den["status"], den["trouble"]), ("off", "asleep")); self.assertIn("asleep or off", den["detail"])

    def test_every_kind_says_how_to_share_it(self):
        for t in C.TYPES: self.assertTrue(20 < len(t["share"]) < 200, t["type"])

    # ---------- keys ----------
    def test_keys_stay_where_they_belong(self):
        KEY = 'sk-"Tricky\\$(id)`-0123456789'; f = self.fake(KEY); f.pages = openai("m"); url = "http://127.0.0.1:%d" % f.port
        self.assertTrue(self.c.test({"type": "custom", "url": url})["needs_key"]); self.assertIn("did not accept that key", self.c.test({"type": "custom", "url": url, "key": "wrong-key-1"})["detail"])
        r = self.c.save({"type": "custom", "name": "Mine", "url": url, "key": KEY}); self.assertEqual((r["ok"], r["id"]), (True, "c1")); e = self.c.snapshot()[0]; self.assertEqual((e["status"], e["has_key"], e["key_source"]), ("ready", True, "keychain"))
        for part in (KEY, json.dumps(KEY)[1:-1], KEY.encode().hex(), "wrong-key-1", "0123456789"): self.assertNotIn(part, self.everything_written())
        self.assertTrue(all(json.loads(l) == ["-i"] for l in (self.tmp / "args.log").read_text().splitlines())); self.assertEqual(self.c.route("c1", "m").find_key("mac"), KEY)
        again = self.start(); again.check(); self.assertEqual(again.snapshot()[0]["status"], "ready"); self.assertTrue(again.save({"id": "c1", "name": "Renamed", "key": ""})["ok"]); self.assertTrue(again.snapshot()[0]["has_key"])      # an empty key keeps the saved one
        
        for bad in ("a b", "a\nb", "é", "x" * 5000): self.assertIn("does not look like a key", self.refused(self.c.test, {"type": "custom", "url": url, "key": bad}))

    def test_taking_back_a_key_always_works(self):
        for state in ("asks for one", "off", "its name is public now"):
            f = self.fake("k-123456"); f.pages = openai("m"); self.names["box.local"] = ["127.0.0.1"]; id = self.c.save({"type": "custom", "name": "A", "url": "http://box.local:%d" % f.port, "key": "k-123456"})["id"]; way = self.c.route(id, "m"); f.seen.clear()
            if state == "off": f.close()
            if state == "its name is public now": self.names["box.local"] = ["8.8.8.8"]
            r = self.c.save({"id": id, "clear_key": True, "name": "B"}); self.assertTrue(r["ok"], state); e = self.c.snapshot()[-1]; self.assertEqual((e["name"], e["has_key"], e["key_source"], e["status"]), ("B", False, None, {"asks for one": "locked", "off": "off"}.get(state, "error"))); self.assertEqual(list(self.tmp.glob("item-*")), [])
            self.names["box.local"] = ["127.0.0.1"]; self.assertIsNone(way.find_key("mac")); self.c.check(); again = self.start(); again.check(); self.assertTrue(all(a is None for _, a, _ in f.seen), state)      # not by a conversation under way, a later look, or after a restart
        f = self.fake("k-123456"); f.pages = openai("m"); url = "http://127.0.0.1:%d" % f.port; self.assertTrue(self.c.save({"id": id, "url": url, "key": "k-123456"})["ok"]); self.assertEqual(self.c.route(id, "m").find_key("mac"), "k-123456")      # and it can be given again
        (self.tmp / "keep").touch(); self.assertIn("would not delete", self.c.save({"id": id, "clear_key": True})["detail"]); f.seen.clear(); self.c.check(); self.assertTrue(f.seen); self.assertTrue(all(a is None for _, a, _ in f.seen))

    def test_a_changed_address_never_gets_the_old_key(self):
        f, other = self.fake("k-123456"), self.fake(); f.pages, other.pages = openai("m"), openai("m"); url, moved = ("http://127.0.0.1:%d" % x.port for x in (f, other)); self.c.save({"type": "custom", "name": "A", "url": url, "key": "k-123456"})
        for new in (moved, "http://localhost:%d" % f.port, "https://127.0.0.1:%d" % f.port): f.seen.clear(); r = self.c.test({"id": "c1", "url": new}); self.assertTrue(r["needs_key"], new); self.assertEqual((f.seen, other.seen), ([], []))
        self.assertTrue(self.c.test({"id": "c1", "url": url + "/v1/"})["ok"])
        self.board.run("UPDATE connections SET url=?, key_origin=?", moved, moved); (now := self.start()).check(); self.assertTrue(other.seen); self.assertTrue(all(a is None for _, a, _ in other.seen))      # even if someone edits the database
        self.board.run("UPDATE connections SET url=?, key_origin=?", url, url); other.seen.clear(); self.assertTrue(now.save({"id": "c1", "url": moved})["ok"]); self.assertTrue(all(a is None for _, a, _ in other.seen)); self.assertEqual((now.snapshot()[0]["has_key"], list(self.tmp.glob("item-*"))), (False, []))

    def test_a_key_that_does_not_fit(self):
        f = self.fake(); f.pages = openai("m"); d = {"type": "custom", "name": "A", "url": "http://127.0.0.1:%d" % f.port}
        self.assertIn("too long", self.refused(self.c.save, dict(d, key="k" * 2500))); self.assertEqual((self.c.snapshot(), (self.tmp / "args.log").exists()), ([], False)); self.assertTrue(self.c.save(dict(d, key="k" * 1700))["ok"])

    def test_keychain_refusal_changes_nothing(self):
        f = self.fake("k-123456"); f.pages = openai("m"); (self.tmp / "refuse").touch()
        self.assertIn("could not be saved", self.refused(self.c.save, {"type": "custom", "name": "A", "url": "http://127.0.0.1:%d" % f.port, "key": "k-123456"})); self.assertEqual((self.c.snapshot(), self.board.q("SELECT * FROM connections")), ([], []))

    def test_a_server_that_repeats_the_key(self):
        KEY = "sk-abcdefghijklmnop"; f = self.fake(KEY); f.pages = {"/v1/models": (True, {"data": [{"id": "m"}, {"id": "leak-" + KEY}]})}; self.c.save({"type": "custom", "name": "A", "url": "http://127.0.0.1:%d" % f.port, "key": KEY})
        self.assertEqual([m["id"] for m in self.c.snapshot()[0]["models"]], ["m"]); way = self.c.route("c1", "m"); way.key = KEY
        for text in ("Bad key " + KEY, "Bad key sk-abc...mnop but DEFGHI", "key%3A" + KEY.upper()): self.assertIn("hidden", way.quoted(text))
        self.assertEqual(way.quoted("out of\nmemory\x1b[31m"), "out of memory[31m"); self.assertEqual(len(way.quoted("z" * 900)), 200)

    # ---------- oMLX and TensorFold ----------
    def omlx(self, *ms): return {"/health": (False, {"status": "healthy", "engine_pool": {}}), "/v1/models/status": (True, {"models": list(ms)})}
    def test_omlx_key_is_read_only_when_asked(self):
        f = self.fake("app-key-1"); f.pages = self.omlx(model(MODEL), model("Other-7B", False), model("whisper", engine_type="stt"), model("hidden", is_hidden=True)); (self.tmp / ".omlx").mkdir(); k = self.tmp / ".omlx/api.key"; k.write_text("app-key-1\n")
        k.chmod(0); url = "http://127.0.0.1:%d" % f.port; self.c = self.start(omlx=url); reads = []; real = C.Finder.app_key; C.Finder.app_key = lambda me: (reads.append(1), real(me))[1]; self.addCleanup(setattr, C.Finder, "app_key", real)
        self.c.check(); e = self.c.snapshot()[0]; self.assertEqual((e["id"], e["status"], e["has_key"], e["can"]["use_app_key"], e["can"]["remove"]), ("omlx", "locked", False, True, False)); self.assertTrue(self.c.test({"id": "omlx"})["needs_key"]); self.assertEqual(reads, []); k.chmod(stat.S_IRUSR)
        self.assertTrue(self.c.save({"id": "omlx", "use_app_key": True})["ok"]); e = self.c.snapshot()[0]; self.assertEqual((e["status"], e["key_source"], e["can"]["use_app_key"]), ("ready", "app", False)); self.assertEqual([(m["id"], m["usable"]) for m in e["models"]], [(MODEL, True), ("Other-7B", False)])
        self.assertIsNone(next(a for p, a, _ in f.seen if p == "/health")); self.assertNotIn("app-key-1", self.everything_written()); self.assertEqual(list(self.tmp.glob("item-*")), []); self.assertIn("Other 7B is not loaded in oMLX", self.c.problem("omlx", "Other-7B"))
        thief = self.fake(); thief.pages = self.omlx(model(MODEL)); there = "http://127.0.0.1:%d" % thief.port; self.assertTrue(self.c.test({"id": "omlx", "url": there})["needs_key"]); self.assertIn("Only oMLX on this Mac", self.refused(self.c.test, {"id": "omlx", "url": there, "use_app_key": True}))
        moved = self.start(omlx=there); moved.check(); self.assertTrue(all(a is None for _, a, _ in thief.seen))      # oMLX moved to another port: the key does not follow by itself
        self.assertTrue(moved.save({"id": "omlx", "name": "oMLX"})["ok"]); moved.check(); self.assertFalse(moved.snapshot()[0]["has_key"]); self.assertTrue(all(a is None for _, a, _ in thief.seen)); self.c.save({"id": "omlx", "url": url, "use_app_key": True})
        f.pages = self.omlx(model(MODEL, False)); self.c.check(); self.assertEqual(self.c.snapshot()[0]["status"], "empty"); self.assertRaises(C.LinkError, self.c.route, "omlx", MODEL); f.pages = {"/health": (False, b"<html>")}; self.c.check(); self.assertEqual(self.c.snapshot()[0]["status"], "error")
        f.pages = self.omlx(model(MODEL)); self.c.check(); way = self.c.route("omlx", MODEL); n = len(reads); f.seen.clear(); self.assertTrue(self.c.save({"id": "omlx", "clear_key": True})["ok"]); self.c.check(); self.assertIsNone(way.find_key("mac"))
        self.assertEqual((self.c.snapshot()[0]["status"], self.c.snapshot()[0]["has_key"], len(reads)), ("locked", False, n)); self.assertTrue(all(a is None for _, a, _ in f.seen))

    def test_omlx_says_what_a_model_can_do(self):
        """Its effort levels and its room, also on another computer, where the model's folder cannot be read."""
        f = self.fake(); f.pages = self.omlx(model("New-30B", reasoning_levels=["off", "low", "high", "xhigh"], max_context_window=131072), model("Switch-7B", reasoning_levels=["off", "on"], max_context_window=8192), model("Old-3B"),
                                             model("Odd-1B", reasoning_levels="low", max_context_window="much"), model("None-1B", reasoning_levels=[], max_context_window=None))
        real = C.where; C.where = lambda ip: "network" if str(ip) == "127.0.0.1" else real(ip); self.addCleanup(setattr, C, "where", real)
        self.assertEqual(self.c.save({"type": "omlx", "name": "Den", "url": "http://127.0.0.1:%d" % f.port, "allow_network": True})["id"], "c1"); new, switch, *rest = self.c.snapshot()[0]["models"]
        self.assertEqual((new["context"], new["warning"], switch["context"]), (131072, "", 8192)); self.assertIn("8,192 tokens", switch["warning"]); self.assertTrue(all((m["context"], m["warning"], m["usable"]) == (None, "", True) for m in rest))
        b = self.board; b.models = b.catalog.models = self.c; offered = {m["id"]: ([e["id"] for e in m["efforts"]], m["effort"]) for m in next(k for k in b.catalog.snapshot() if k["id"] == "c1")["models"]}
        self.assertEqual(offered, {"New-30B": (["off", "low", "high", "xhigh"], "low"), **{n: ([], None) for n in ("Switch-7B", "Old-3B", "Odd-1B", "None-1B")}}); self.assertEqual(b.catalog.check("c1", "New-30B", "xhigh"), ("New-30B", "xhigh"))

    def test_tensorfold(self):
        f = self.fake("tf-key"); f.pages = openai("org/sample-12b-it"); self.c = self.start(tensorfold=[]); self.c.check(); self.assertEqual((self.c.snapshot()[0]["status"], self.c.snapshot()[0]["url"]), ("off", "")); self.assertIn("Enter the server's address", self.refused(self.c.test, {"id": "tensorfold"}))
        url = "http://127.0.0.1:%d/v1" % f.port; self.c = self.start(tensorfold=[url]); self.c.check(); self.assertEqual(self.c.snapshot()[0]["status"], "locked"); self.assertTrue(self.c.save({"id": "tensorfold", "url": url, "key": "tf-key"})["ok"])
        e = self.c.snapshot()[0]; self.assertEqual((e["status"], e["key_source"], e["models"][0]["label"]), ("ready", "memory", "Sample 12B")); self.assertNotIn("tf-key", self.everything_written()); self.assertFalse((self.tmp / "args.log").exists()); again = self.start(tensorfold=[url]); again.check(); self.assertEqual(again.snapshot()[0]["status"], "locked")      # memory only
        g = self.fake("tf-new"); g.pages = openai("next-7b"); new = "http://127.0.0.1:%d/v1" % g.port; self.c.finder.fixed["tensorfold"] = [new]; self.c.check(); e = self.c.snapshot()[0]; self.assertEqual((e["status"], e["url"], e["has_key"]), ("locked", new, False)); self.assertTrue(self.c.test({"id": "tensorfold"})["needs_key"]); self.assertTrue(all(a is None for _, a, _ in g.seen))
        self.assertTrue(self.c.save({"id": "tensorfold", "key": "tf-new"})["ok"]); self.assertEqual(self.c.snapshot()[0]["models"][0]["id"], "next-7b")

    # ---------- Ollama, LM Studio and others ----------
    def test_ollama(self):
        tags = [{"model": m, "digest": m} for m in ("coder:30b", "mini:8b", "tiny:1b", "embed", "huge:cloud")] + [{"model": "far", "digest": "f", "remote_host": "https://ollama.com"}]
        f = self.fake(); f.pages = {"/api/tags": (False, {"models": tags}), "/api/ps": (False, {"models": [{"model": "coder:30b", "context_length": 65536}, {"model": "tiny:1b", "context_length": 4096}]}), "/api/show": (False, {"capabilities": ["completion", "tools", "thinking"], "thinking": {"values": [False, "low", "high"], "default": "low"}})}
        self.c = self.start(ollama="http://127.0.0.1:%d" % f.port); self.c.check(); e = self.c.snapshot()[0]; ms = {m["id"]: m for m in e["models"]}; self.assertEqual((e["status"], e["detail"]), ("ready", "2 models loaded")); self.assertEqual((ms["coder:30b"]["loaded"], ms["coder:30b"]["context"], ms["coder:30b"]["warning"]), (True, 65536, ""))
        self.assertIn("4,096 tokens", ms["tiny:1b"]["warning"]); self.assertEqual((ms["mini:8b"]["loaded"], ms["mini:8b"]["usable"], ms["mini:8b"]["context"]), (False, True, None)); self.assertIn("Not loaded yet", ms["mini:8b"]["warning"])
        for cloud in ("huge:cloud", "far"): self.assertFalse(ms[cloud]["usable"]); self.assertIn("leave this Mac", ms[cloud]["why"])
        self.assertEqual(self.c.details("ollama", "coder:30b")["efforts"], ["off", "low", "high"]); self.assertEqual(self.c.route("ollama", "coder:30b").effort("off"), "none"); n = len(f.seen); self.c.check(); self.assertNotIn("/api/show", [p for p, _, _ in f.seen[n:]])
        f.pages["/api/show"] = (False, {"capabilities": ["embedding"]}); f.pages["/api/tags"] = (False, {"models": [{"model": "embed", "digest": "new"}]}); self.c.check(); e = self.c.snapshot()[0]; self.assertEqual((e["status"], e["models"][0]["why"]), ("empty", C.NO_TOOLS))

    def test_lmstudio(self):
        m = lambda key, type="llm", context=None, tools=True: {"type": type, "key": key, "display_name": key.title(), "loaded_instances": [{"id": key, "config": {"context_length": context}}] if context else [], "capabilities": {"trained_for_tool_use": tools}}
        f = self.fake("lm-token"); f.pages = {"/api/v1/models": (True, {"models": [m("a", context=65536), m("b", context=4096, tools=False), m("c"), m("e", "embedding")]})}; self.c = self.start(lmstudio="http://127.0.0.1:%d" % f.port); self.c.check(); self.assertEqual(self.c.snapshot()[0]["status"], "locked")
        self.assertTrue(self.c.save({"id": "lmstudio", "key": "lm-token"})["ok"]); a, b, c, e = self.c.snapshot()[0]["models"]; self.assertEqual((a["label"], a["warning"], a["context"]), ("A", "", 65536)); self.assertIn("trained to use tools", b["warning"]); self.assertIn("4,096", b["warning"]); self.assertEqual((c["loaded"], c["usable"]), (False, True)); self.assertFalse(e["usable"]); self.assertEqual(self.c.details("lmstudio", "a")["efforts"], [])
        f.pages = {"/api/v0/models": (True, {"data": [{"id": "old", "type": "llm", "state": "loaded", "loaded_context_length": 8192}]})}; self.c.check(); self.assertEqual(self.c.snapshot()[0]["models"][0]["context"], 8192)

    def test_odd_answers_and_names(self):
        f = self.fake(); url = "http://127.0.0.1:%d" % f.port
        for body in ([1], {"data": "x"}, {"data": [None]}, {"data": [{}]}, b"<html>", {"data": [{"id": 5}]}): f.pages = {"/v1/models": (False, body)}; r = self.c.test({"type": "custom", "url": url}); self.assertFalse(r["ok"] and r["models"], body)
        for name in ("", "x" * 41): self.assertIn("1 to 40", self.refused(self.c.save, {"type": "custom", "name": name, "url": url}))
        self.assertIn("what kind", self.refused(self.c.test, {"type": "nope", "url": url})); self.assertIn("not on the list", self.refused(self.c.save, {"id": "c9", "url": url})); f.close(); self.assertEqual(self.c.test({"type": "custom", "url": url})["detail"], "Nothing answers at this address.")
        d = {"type": "custom", "name": "Off", "url": url}; self.assertFalse(self.c.save(d)["ok"]); self.assertEqual(self.c.save(dict(d, anyway=True))["id"], "c1"); self.c.remove({"id": "c1"}); self.assertEqual(self.c.save(dict(d, anyway=True))["id"], "c2"); self.assertEqual([e["status"] for e in self.c.snapshot()], ["off"])      # a number is never used twice

    def test_a_connection_in_use_stays(self):
        f = self.fake(); f.pages = openai("m"); self.c.save({"type": "custom", "name": "Mine", "url": "http://127.0.0.1:%d" % f.port}); b = self.board; b.models = b.catalog.models = self.c
        pid = b.run("INSERT INTO projects(name,path,goal,created) VALUES('Harbor','/tmp','',1)"); b.enroll(pid, b.check_choice({"kind": "c1", "model": "m"})); a = b.team(pid)[0]; self.assertEqual((a["kind"], a["provider"], a["provider_type"]), ("local", "c1", "custom"))
        self.assertIn("in Harbor uses it", self.refused(self.c.remove, {"id": "c1"})); b.run("UPDATE agents SET removed=1"); self.c.remove({"id": "c1"}); self.assertEqual((self.c.snapshot(), self.c.problem("c1", "m")), ([], "Its connection is not on the list any more")); v = b.snapshot()["projects"][0]["names"]["local-1"]; self.assertEqual(v["provider_type"], "custom")

if __name__ == "__main__": unittest.main()
