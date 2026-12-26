"""OpenRouter: the owner's key, its models and their price, and an agent that runs through Codex. Stand-ins for OpenRouter and for Codex; everything else is real."""
import io, json, os, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from pathlib import Path
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_board as B
from test_board import post
from test_terminals import every, until
from test_hidden import Hidden
from test_connections import Fake, SECURITY
import approvals as A, catalog as C, connections, openrouter as O

KEY, OTHER = "sk-or-v1-made-up-01", "sk-or-v1-another-98"
def user(id, name, cost=("0.0000003", "0.0000012"), room=262144, tools=("tools",), **more): return dict({"id": id, "name": name, "context_length": room, "supported_parameters": list(tools), "pricing": {"prompt": cost[0], "completion": cost[1]}}, **more)
def codex(id, *efforts, usual=None, **more): return dict({"slug": id, "display_name": id, "supported_reasoning_levels": [{"effort": e} for e in efforts], "default_reasoning_level": usual, "base_instructions": "Work well."}, **more)
USER = [user("example/large", "Example: Large 5", ("0.000008", "0.00004")), user("example/tiny:free", "Example: Tiny (free)", ("0", "0")), user("~example/latest", "Example: Latest"), user("example/chat", "Example: Chat", tools=()), user("example/auto", "Auto", ("-1", "-1")), user("example/small", "Small room", room=8192),
        user("example/unknown", "Codex does not know it")]
CODEX = [codex("example/large", "low", "medium", "high", "max", "persistent", usual="max", upgrade={"model": "x"}, availability_nux={"message": "New!"}, service_tiers=[{"id": "priority"}], default_service_tier="priority"), codex("example/tiny:free"), codex("~example/latest"), codex("example/chat"), codex("example/auto"), codex("example/small"), codex("gpt-own")]
MONEY = {"label": "sk-or-v1-mad...789", "limit": 5, "limit_remaining": 4.25, "limit_reset": "monthly", "usage_daily": 0.75, "free_model_daily_requests": {"used": 10, "limit": 1000, "remaining": 990}}
RULE = "─" * 90
def screen(*said, typing="Ask Codex to do anything"): return ["  >_ OpenAI Codex (v0.179.0)", "", *said, "", RULE, "› " + typing, RULE, "  Example · ~/P"]
NO = "■ unexpected status %s: made-up trouble, url: https://openrouter.ai/api/v1/responses"


class Router(B.Flow):
    up, open, tearDown, show, shut, opened, read = (Hidden.__dict__[n] for n in ("up", "open", "tearDown", "show", "shut", "opened", "read"))
    def setUp(self): self.net = Fake(KEY); self.addCleanup(self.net.close); self.serve(MONEY, USER); Hidden.setUp(self)
    def stop(self): Hidden.stop(self)
    def serve(self, money, rows): self.net.pages.update({"/api/v1/key": (True, {"data": money}), "/api/v1/models/user": (True, {"data": rows}), "/api/v1/models?client_version=0.179.0": (True, {"models": CODEX})})
    def boot(self):
        self.safe = Path(self.tmp) / "safe"
        if not self.safe.exists(): self.safe.mkdir(); (self.safe / "security").write_text(SECURITY); (self.safe / "security").chmod(0o755)
        self.env.update(BOARD_SECURITY=str(self.safe / "security"), BOARD_OPENROUTER="http://127.0.0.1:%d/api/v1" % self.net.port, BOARD_AGAIN="0.2,0.2"); B.Flow.boot(self)
    def its(self): return B.everything()["openrouter"]
    def entry(self): return next(c for c in B.everything()["catalog"] if c["id"] == "openrouter")
    def ready(self): self.assertEqual(post("/api/openrouter/save", key=" %s\n" % KEY), {"ok": True}); self.assertTrue(until(lambda: self.its()["status"] == "ready"), self.its())
    def team(self, **choice):
        d = Path(self.tmp) / "P"; d.mkdir(exist_ok=True); r = post("/api/projects", path=str(d), agents=[{"kind": "claude"}, dict({"kind": "openrouter", "model": "example/large"}, **choice)], director=0)
        if "id" in r: self.assertTrue(until(lambda: self.agent(r["id"])["state"] == "listening"), self.agent(r["id"]))
        return r
    def agent(self, pid): return every()[pid]["agents"]["openrouter"]
    def asks(self, pid): return [r for r in every()[pid]["approvals"] if r["agent"] == "openrouter"]
    def paint(self, lines): (self.term / "part").write_text("\x1b[2J\x1b[H" + "\r\n".join(lines)); (self.term / "part").rename(self.term / "screen-openrouter")

    def test_the_key(self):
        """It is tried before it is kept, goes only to OpenRouter, and is seen nowhere."""
        s = self.its(); self.assertEqual((s["status"], s["has_key"], s["can"], self.entry()["available"]), ("none", False, {"save": True, "remove": False, "check": False}, False)); self.assertIn("Enter your key", self.entry()["reason"])
        for bad, says in (("", "Paste"), ("sk-proj-of-someone", "not sent anywhere"), ("sk-or-v1 with spaces", "without spaces"), (OTHER, "does not accept this key. Nothing was saved")): self.assertIn(says, post("/api/openrouter/save", key=bad)["error"])
        self.assertEqual({x[1] for x in self.net.seen}, {"Bearer " + OTHER}); self.assertEqual(list(self.safe.glob("item-*")), []); self.ready(); s = self.its()
        self.assertEqual({k: s[k] for k in ("limit", "left", "resets", "spent_today", "free", "models", "free_models", "has_key")}, {"limit": 5.0, "left": 4.25, "resets": "monthly", "spent_today": 0.75, "free": {"limit": 1000, "left": 990}, "models": 2, "free_models": 1, "has_key": True})
        self.assertEqual({x[2] for x in self.net.seen}, {"127.0.0.1:%d" % self.net.port}); self.assertEqual(json.loads((self.safe / "item-openrouter").read_text()), {"origin": "http://127.0.0.1:%d" % self.net.port, "key": KEY})
        pid = self.team()["id"]; self.assertIn("Large 5 in P uses it", post("/api/openrouter/remove")["error"]); seen = json.dumps(B.everything()) + json.dumps(B.get("/api/openrouter/models")) + (self.safe / "args.log").read_text()
        for f in [f for d in (self.data, self.term) for f in d.rglob("*") if f.is_file()]: seen += f.read_text(errors="replace")
        self.assertFalse(connections.leaks(seen.replace("sk-or-", ""), KEY.replace("sk-or-", ""))); self.assertEqual(post("/api/act/add-agent", project=pid, kind="claude", director="claude"), {"id": "claude-2"}); post("/api/act/remove-agent", project=pid, agent="openrouter"); self.assertTrue(until(lambda: every()[pid]["agents"]["claude-2"]["state"] == "listening"))      # one that is still opening would outlive the test
        self.assertEqual(post("/api/openrouter/remove"), {"ok": True}); self.assertEqual((self.its()["status"], self.its()["has_key"], self.its()["left"], self.its()["models"], self.entry()["available"]), ("none", False, None, 0, False)); self.assertEqual((list(self.safe.glob("item-*")), (self.data / "openrouter").exists()), ([], False))

    def test_a_key_that_stops_working(self):
        self.ready(); self.net.key = OTHER; self.assertEqual(post("/api/openrouter/check"), {"ok": True}); self.assertTrue(until(lambda: self.its()["status"] == "refused"), self.its()); self.assertIn("does not accept this key", self.entry()["reason"]); self.assertIsNone(self.its()["left"])
        self.assertIn("OpenRouter cannot join", self.team()["error"]); self.assertEqual(post("/api/openrouter/save", key=OTHER), {"ok": True}); self.assertTrue(until(lambda: self.its()["status"] == "ready")); self.net.close(); post("/api/openrouter/check"); self.assertTrue(until(lambda: self.its()["status"] == "offline"), self.its())
        self.assertEqual((self.its()["left"], self.entry()["available"]), (4.25, True)); self.srv.kill(); self.srv.wait(); self.boot(); self.assertEqual((self.its()["has_key"], self.its()["models"]), (True, 2))      # what was known is still there after a restart, also without a network

    def test_an_agent_runs_through_codex(self):
        self.ready(); e = self.entry(); self.assertEqual((e["available"], e["apart"], e["models"], e["usual"]), (True, True, [], None)); d = Path(self.tmp) / "P"; d.mkdir()
        for choice, says in (({"model": None}, "Choose which model"), ({"model": "example/chat"}, "does not offer the model"), ({"effort": "ultra"}, "does not offer Ultra effort")): self.assertIn(says, self.team(**choice)["error"])
        self.assertEqual(list(d.iterdir()), []); pid = self.team()["id"]; a = self.agent(pid); self.assertEqual([a[k] for k in ("label", "kind", "provider", "model", "model_label", "effort", "hidden")], ["Large 5", "openrouter", None, "example/large", "Large 5", "medium", True])
        args = json.loads((self.term / "args-openrouter").read_text().splitlines()[-1]); given = dict(args[i + 1].split("=", 1) for i, x in enumerate(args) if x == "-c"); at = "model_providers.rookturn_openrouter."; self.assertEqual(args[args.index("-m") + 1], "example/large")
        self.assertEqual([json.loads(given[k]) for k in ("model_provider", at + "base_url", "model_reasoning_effort", "web_search", "features.memories")], ["rookturn_openrouter", "http://127.0.0.1:%d/api/v1" % self.net.port, "medium", "disabled", False])
        about = json.loads(Path(json.loads(given["model_catalog_json"])).read_text())["models"]; self.assertEqual([(m["slug"], m["upgrade"], m["availability_nux"], m["service_tiers"], m["default_service_tier"], m["base_instructions"]) for m in about], [("example/large", None, None, [], None, "Work well.")])
        self.assertEqual(self.agent(pid)["can"]["pick_up"], True); self.assertIn("openrouter", (d / "AGENTS.md").read_text().lower()); self.assertEqual(json.loads((self.term / "args-openrouter").read_text().splitlines()[-1])[-1].count("AGENTS.md"), 1)

    def test_when_openrouter_refuses(self):
        self.ready(); pid = self.team()["id"]; self.paint(screen("› Go on", NO % "402 Payment Required")); self.assertTrue(until(lambda: self.asks(pid)), self.agent(pid)); r = self.asks(pid)[0]
        self.assertEqual((r["title"], r["can"]["answer"], r["why"]["answer"], self.agent(pid)["state"]), (A.ROUTER["402"][0], False, A.GO_ON, "approve")); self.assertIn("openrouter.ai/credits", r["text"]); self.paint(screen("› continue", "• Working")); self.assertTrue(until(lambda: not self.asks(pid)))
        self.paint(screen("› Go on", NO % "429 Too Many Requests")); self.assertTrue(until(lambda: "tries again" in self.agent(pid)["detail"]), self.agent(pid)); self.assertEqual((self.agent(pid)["state"], self.asks(pid)), ("working", []))      # nothing for the owner to do yet
        self.assertTrue(until(lambda: self.asks(pid))); self.assertEqual(self.asks(pid)[0]["title"], A.ROUTER["429"][0]); self.paint(screen("› continue")); self.assertTrue(until(lambda: not self.asks(pid)))
        self.serve(dict(MONEY, free_model_daily_requests={"used": 1000, "limit": 1000, "remaining": 0}), USER); post("/api/openrouter/check"); self.assertTrue(until(lambda: self.its()["free"]["left"] == 0)); self.paint(screen("› Go on", NO % "429 Too Many Requests")); self.assertTrue(until(lambda: self.asks(pid)), self.agent(pid)); self.assertEqual(self.asks(pid)[0]["title"], A.ROUTER["day"][0])

    def test_what_counts_as_a_refusal(self):
        for said, code in ((["› Hi", NO % "401 Unauthorized"], "401"), (["■ exceeded retry limit, last status: 429 Too Many Requests."], "429"), (["■ provider auth command `/usr/bin/python3` exited with status exit status: 1"], "401"), (["■ stream disconnected before completion: error sending request"], "500"), (["■ Something new"], "0"),
                           (["■ Conversation interrupted - tell the model what to do differently."], None), ([NO % "402", "› continue"], None), ([NO % "402", "◦ Working (3s • esc to interrupt)"], None), (["• I read this:", "  " + NO % "402"], None), (["• " + NO % "402"], None), (["› " + NO % "402"], None), ([], None)):
            self.assertEqual(A.refusal(screen(*said)), code, said)
        self.assertIsNone(A.refusal([NO % "402"])); self.assertIsNone(A.refusal(screen("› Hi", typing=NO % "402")))      # nothing below it, or only typed by the owner
        self.assertTrue(all(A.BUSY.fullmatch(x) for x in ("429", "408", "500", "503"))); self.assertFalse(any(A.BUSY.fullmatch(x) for x in ("401", "402", "403", "404", "0")))

    def test_models_and_prices(self):
        rows = {m["id"]: O.choice(m, {c["slug"]: c for c in CODEX}.get(m["id"], {})) for m in USER}; self.assertEqual([k for k, v in rows.items() if v], ["example/large", "example/tiny:free", "example/unknown"]); large, tiny = rows["example/large"], rows["example/tiny:free"]
        self.assertEqual((large["label"], large["maker"], large["price"], large["small_job"], large["free"], large["efforts"], large["effort"], large["warning"]), ("Large 5", "Example", {"in": 8.0, "out": 40.0}, 1.4, False, ["low", "medium", "high", "max"], "medium", ""))      # its own usual effort is the dearest one
        self.assertEqual((tiny["label"], tiny["free"], tiny["small_job"], tiny["efforts"], tiny["effort"], tiny["warning"]), ("Tiny", True, 0, [], None, O.FREE)); usual = lambda *e, u=None: O.choice(USER[0], codex("x", *e, usual=u))["effort"]
        self.assertEqual([usual("low", "high", "max", u="max"), usual("low", "max", u="max"), usual("low", "high", u="low"), usual("minimal", u="nonsense")], ["high", "low", "low", "minimal"]); ends = O.choice(dict(USER[0], expiration_date="2027-01-19", pricing=dict(USER[0]["pricing"], overrides=[{"min_prompt_tokens": 272000, "prompt": "0.000016"}])), {})
        self.assertEqual((ends["warning"], ends["dearer_from"]), ("OpenRouter stops offering it on 2027-01-19.", 272000)); self.assertEqual([O.size(m) for m in (large, tiny, None, dict(large, price={"in": 1, "out": 1}))], [5, 3, 3, 2])
        for odd in ({}, {"id": "a/b"}, {"id": "a/b;rm -r", "name": "x"}, dict(USER[0], pricing={"prompt": "x", "completion": None}), dict(USER[0], pricing=None), dict(USER[0], context_length=None)): self.assertIsNone(O.choice(odd, {}), odd)
        self.assertEqual(O.allowance({"limit": None, "limit_remaining": True, "usage_daily": "1", "free_model_daily_requests": [], "label": KEY}), {"limit": None, "left": None, "resets": None, "spent_today": None, "free": None}); self.assertNotIn("sk-or", json.dumps(O.allowance(MONEY))); self.assertEqual(O.allowance(dict(MONEY, limit=1, limit_remaining=-29.77))["left"], 0)

    def test_who_gets_the_key(self):
        """Only Codex asks for it, by a command that names no key, and only for the address it was saved for."""
        t = Path(tempfile.mkdtemp(dir=self.tmp)); (t / "security").write_text(SECURITY); (t / "security").chmod(0o755); env = {"BOARD_SECURITY": str(t / "security")}; connections.Keychain("test", env).put(O.ID, "https://openrouter.ai", KEY)
        def give(where):
            with redirect_stdout(io.StringIO()) as out: return O.give("test", where, env), out.getvalue()
        self.assertEqual((give("https://openrouter.ai"), give("https://openrouter.ai.example"), give("http://openrouter.ai")), ((0, KEY + "\n"), (1, ""), (1, ""))); self.assertEqual((O.address({}), O.address({"BOARD_OPENROUTER": "http://x"}), O.address({"BOARD_OPENROUTER": "http://x", "BOARD_DATA": "/t"})), (O.ADDRESS, O.ADDRESS, "http://x"))
        S = B.server(self.tmp); row = {"id": "openrouter", "kind": "openrouter", "label": "Large", "provider": None, "model": "example/large", "effort": None}; p = {"id": 7, "name": "P", "path": "/tmp"}; cfg = dict(S.DEFAULT_CONFIG, codex_args=["-m", "theirs", "-c", 'model_provider="theirs"', "--search"])
        with self.assertRaisesRegex(S.BoardError, "no longer offers example/large"): S.launch_plan(p, row, ["Claude"], cfg)
        (S.DATA / "openrouter").mkdir(parents=True, exist_ok=True); (S.DATA / "openrouter/models.json").write_text(json.dumps({"listed": 1, "rows": [], "codex": {"example/large": CODEX[0]}})); a, _, files = S.launch_plan(p, row, ["Claude"], cfg, resume="11111111-2222-4333-8444-555555555555")
        last = [x for x in a if x.startswith("model_provider=")][-1]; self.assertEqual((last, a.count("-m"), a[a.index("-m") + 1], a[-2], len(files)), ('model_provider="rookturn_openrouter"', 1, "example/large", "11111111-2222-4333-8444-555555555555", 1)); self.assertNotIn("theirs", a[a.index("-m") + 1])
        own, _, more = S.launch_plan(p, dict(row, id="codex", kind="codex", model=None), ["Claude"], S.DEFAULT_CONFIG); self.assertNotIn("openrouter", json.dumps([own, [str(f) for f in more]]).lower())      # the owner's own Codex is as it was


if __name__ == "__main__": unittest.main()
