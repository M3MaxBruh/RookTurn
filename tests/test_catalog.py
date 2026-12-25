"""Models and effort levels: what can be chosen, how it is launched, and what a director is told."""
import atexit, json, os, shutil, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parent.parent / "src"))
sys.dont_write_bytecode = True
if "BOARD_DATA" not in os.environ:
    os.environ["BOARD_DATA"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["BOARD_DATA"], True)
import catalog as C, server as S

MODEL = "Example-35B-A3B-MLX-4bit"
CACHE = {"models": [dict(slug=s, display_name=n, visibility=v, default_reasoning_level="low", supported_reasoning_levels=[{"effort": e} for e in ls]) for s, n, v, ls in (
    ("gpt-6.3-astra", "GPT-6.3-Astra", "list", ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"]), ("gpt-6-luna", "GPT-6-Luna", "list", ["low", "max"]), ("secret", "Secret", "hide", ["low"]), ("bad slug;rm", "Bad", "list", ["low"]))]}

class Models:
    folders = {}
    says = ()
    def details(self, id, m): return {"efforts": list(self.says), "folder": self.folders.get(m), "near": True}
    def snapshot(self): return [{"id": "omlx", "type": "omlx", "name": "oMLX", "detail": "1 model loaded", "models": [{"id": MODEL, "label": "Example 35B", "usable": True, "warning": "", "context": 32768}, {"id": "Off-7B", "label": "Off 7B", "usable": False}]},
                                {"id": "c1", "type": "tensorfold", "name": "Fold", "detail": "It has no model loaded.", "models": []}]
class Who:
    says = {"gemini": "Checking"}
    def problem(self, kind): return self.says.get(kind, "")

class Choose(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.home = Path(t.name); (self.home / ".codex").mkdir()
        (self.home / ".codex/models_cache.json").write_text(json.dumps(CACHE)); (self.home / ".codex/config.toml").write_text('model = "gpt-6.3-astra"\nmodel_reasoning_effort = "ultra"\n[other]\nmodel = "nope"\n')
        self.m = Models(); self.m.folders = {MODEL: str(self.home)}; (self.home / "chat_template.jinja").write_text("{%- if reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}\n{{ 'medium' }}")
        self.cfg = dict(S.DEFAULT_CONFIG); self.who = Who(); self.who.says = {"gemini": "Checking"}; self.c = C.Catalog(self.m, lambda: self.cfg, {"BOARD_HOME": t.name, "PATH": "/nowhere"}, self.who)
    def kind(self, k): return next(x for x in self.c.snapshot() if x["id"] == k)
    def efforts(self, k, i=0): return [e["id"] for e in self.kind(k)["models"][i]["efforts"]]

    def test_lists(self):
        a = self.kind("codex"); self.assertEqual([m["id"] for m in a["models"]], ["gpt-6.3-astra", "gpt-6-luna"]); self.assertEqual((a["model"], a["models"][0]["effort"], self.efforts("codex")[-1]), ("gpt-6.3-astra", "ultra", "ultra"))
        self.assertEqual(self.efforts("omlx"), ["off", "low", "high", "xhigh"]); self.assertEqual([m["id"] for m in self.kind("omlx")["models"]], [MODEL]); self.assertIn("usage credits", self.kind("claude")["models"][0]["warning"])
        self.assertEqual((self.kind("c1")["available"], self.kind("c1")["reason"]), (False, "It has no model loaded.")); self.assertFalse(self.kind("gemini")["available"])
        (self.home / ".codex/models_cache.json").write_text("broken"); os.utime(self.home / ".codex/models_cache.json", (1, 1)); self.assertEqual((self.kind("codex")["model"], self.kind("codex")["available"]), (None, True)); self.assertEqual(self.c.check("codex", None, None), (None, None))
        self.m.says = ["low", "medium"]; self.assertEqual(self.efforts("omlx"), ["low", "medium"]); self.m.says = ()      # what oMLX says itself comes first
        (self.home / "chat_template.jinja").unlink(); self.assertEqual(self.efforts("omlx"), []); self.assertEqual(self.c.check("omlx", MODEL, ""), (MODEL, None))

    def test_check(self):
        for args, out in ((("claude", "fable", "max"), ("fable", "max")), (("codex", "gpt-6.3-astra", None), ("gpt-6.3-astra", "ultra")), (("omlx", MODEL, "xhigh"), (MODEL, "xhigh")), (("claude", None, None), (None, None))): self.assertEqual(self.c.check(*args), out)
        for args, why in ((("omlx", MODEL, "medium"), "does not offer Medium effort. Choose from: Off, Low"), (("claude", "opus", "ultra"), "does not offer Ultra"), (("codex", "secret", "low"), "does not offer the model"), (("claude", "--dangerously-skip-permissions", None), "does not offer the model"),
                          (("claude", None, "max"), "Choose a model before"), (("gemini", None, None), "cannot join: Checking"), (("gpt", None, None), "Choose Claude, Codex")):
            with self.assertRaises(C.ChoiceError) as e: self.c.check(*args)
            self.assertIn(why, str(e.exception))

    def test_launch(self):
        p = {"id": 1, "name": "P", "path": "/tmp"}; row = lambda k, m=None, e=None: {"id": k, "kind": k, "label": k, "provider": None, "model": m, "effort": e}
        go = lambda r, **cfg: S.launch_plan(p, r, ["x"], dict(S.DEFAULT_CONFIG, **cfg))[0]
        a = go(row("claude", "opus", "medium"), claude_args=["--model", "haiku", "--effort=low", "--verbose"]); self.assertEqual(a[-5:], ["--verbose", "--model", "opus", "--effort", "medium"]); self.assertNotIn("haiku", a)
        a = go(row("codex", "gpt-6-luna", "max"), codex_args=["-m", "gpt-6.3-astra", "--search"]); self.assertEqual(a.count("-m"), 1); self.assertEqual(a[-4:-1], ["--search", "-m", "gpt-6-luna"]); self.assertIn('model_reasoning_effort="max"', a)
        self.assertNotIn("--model", go(row("claude"))); a = go(row("codex")); self.assertNotIn("-m", a); self.assertFalse([x for x in a if x.startswith("model_reasoning_effort")])       # with no choice made, the person's own defaults apply

    def agy(self, script):
        f = self.home / ".local/bin/agy"; f.parent.mkdir(parents=True, exist_ok=True); f.write_text("#!/bin/sh\n" + script); f.chmod(0o755)
    def test_gemini(self):
        why = lambda: (self.c.check_gemini(), self.kind("gemini"))[1]
        self.assertEqual(why()["reason"], "Checking"); self.who.says = {}; self.agy("echo hi"); self.assertIn("listed no Gemini", why()["reason"])
        rows = "".join("gemini-%s-%s\tGemini %s (%s)\n" % (m, e, n, e.title()) for m, n in (("4-hydrogen", "Hydrogen"), ("helium", "Helium")) for e in ("high", "xhigh", "medium", "low")) + "gemini-old  Gemini Old\nclaude-x-high\tClaude X (High)\n"
        self.agy("[ $1 = models ] && printf 'Fetching available models...\\n%s'\nexit 0" % rows.replace("\n", "\\n").replace("\t", "\\t")); g = why()
        self.assertEqual([(m["id"], m["label"], [e["id"] for e in m["efforts"]], m["effort"]) for m in g["models"]], [("gemini-4-hydrogen", "Gemini Hydrogen", ["low", "medium", "high", "xhigh"], "medium"), ("gemini-helium", "Gemini Helium", ["low", "medium", "high", "xhigh"], "high"), ("gemini-old", "Gemini Old", [], None)])
        self.assertEqual((g["available"], g["model"]), (True, None)); self.assertFalse(self.c.check_gemini()); self.assertEqual(self.c.check("gemini", "gemini-4-hydrogen", "xhigh"), ("gemini-4-hydrogen", "xhigh"))
        with self.assertRaises(C.ChoiceError): self.c.check("gemini", "gemini-helium", "max")
        row = {"id": "gemini-2", "kind": "gemini", "label": "Gemini 2", "provider": None, "model": "gemini-helium", "effort": "low"}; a, env, files = S.launch_plan({"id": 7, "name": "P", "path": "/tmp"}, row, ["x"], dict(S.DEFAULT_CONFIG))
        self.assertEqual(a[a.index("--model") + 1], "gemini-helium-low"); self.assertEqual(a[-2], "-i"); self.assertIs(json.loads(a[a.index("--settings") + 1])["useG1Credits"], False); self.assertEqual({f.name for f in files}, {"mcp_config.json", "hooks.json"})
        self.assertTrue(all(str(f).startswith(str(S.DATA)) and "7-gemini-2" in str(f) for f in files)); self.assertIn("gemini-2", files[next(f for f in files if f.name == "mcp_config.json")]); self.assertEqual(self.c.describe(row)["model"], "Gemini Helium")

    def test_what_a_director_is_told(self):
        b = S.Board(self.home / "b.db"); b.catalog = self.c; b.models = self.m; self.m.problem = lambda *a: None
        pid = b.run("INSERT INTO projects(name,path,goal,created,phase,turn) VALUES('P','/tmp','',1,'working','codex')")
        for c in ({"kind": "claude", "model": "fable", "effort": "max"}, {"kind": "codex"}, {"kind": "omlx", "model": MODEL, "effort": "high"}, {"kind": "claude", "model": "haiku", "effort": "low"}): b.enroll(pid, b.check_choice(c))
        b.appoint(pid, "codex"); t = b.brief(pid, "codex")
        self.assertNotIn("leanest member that can do it", t)      # that rule is in AGENTS.md, which a local model does not get
        for x in ("claude (Claude): not connected, Claude Fable on max effort, suited to long and difficult work", "local-1 (Example 35B): not connected, Example 35B on high effort, suited to small, clear tasks", "Leanest first: local-1, claude-2, codex, claude."): self.assertIn(x, t)
        b.appoint(pid, "local-1"); self.assertNotIn("leanest member", b.brief(pid, "codex")); b.run("UPDATE projects SET turn='local-1'"); self.assertIn("leanest member", b.brief(pid, "local-1"))       # any kind can direct, and a new director is told too
        v = b.snapshot(); a = v["projects"][0]["agents"]; self.assertEqual((a["claude"]["model_label"], a["claude"]["effort"], a["claude"]["effort_label"], a["codex"]["model_label"], a["codex"]["effort"]), ("Claude Fable", "max", "Max", "Codex, usual model", None)); self.assertEqual(len(v["catalog"]), 5); self.assertEqual(self.kind("claude")["usual"]["label"], "Your usual model")

    def test_own_model_is_offered_first(self):
        self.assertIsNone(self.kind("claude")["model"]); f = self.home / ".claude/settings.json"; f.parent.mkdir()
        for text, want in (('{"model": "sonnet"}', "sonnet"), ('{"model": "something-new"}', None), ("[]", None), ("broken", None)): f.write_text(text); os.utime(f, (len(text), len(text))); self.assertEqual(self.kind("claude")["model"], want)

if __name__ == "__main__": unittest.main()
