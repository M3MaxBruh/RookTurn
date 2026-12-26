"""The sample setup states and the preview's answers keep to docs/CONTRACT.md."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import preview  # noqa: E402
import samples  # noqa: E402

CONTRACT = (ROOT / "docs/CONTRACT.md").read_text(encoding="utf-8")


def statuses(heading):
    """The status words in the first table under a heading of the contract."""
    part = CONTRACT.split("### " + heading)[1].split("\n### ")[0]
    return set(re.findall(r"^\| `(\w+)` \|", part[part.index("| `status` |"):].split("\n\n")[0], re.M)) - {"status"}


class Samples(unittest.TestCase):
    def test_every_status_has_a_sample_and_fields_match(self):
        accounts, connections, router = {}, {}, {}
        for name in samples.SAMPLES:
            for first in (True, False):
                s = samples.build(name, first)
                self.assertEqual((s["setup"]["done"], bool(s["projects"])), (not first, not first))
                self.assertEqual([a["id"] for a in s["accounts"]], ["claude", "codex", "gemini", "grok"])
                accounts.update({a["status"]: a for a in s["accounts"]})
                connections.update({c["status"]: c for c in s["connections"]})
                self.assertEqual([c["id"] for c in s["catalog"]], ["claude", "codex", "gemini", "grok", "openrouter"] + [c["id"] for c in s["connections"]])
                router[s["openrouter"]["status"]] = s["openrouter"]; e = next(c for c in s["catalog"] if c["id"] == "openrouter"); self.assertEqual((e["available"], e["models"], e["apart"]), (not e["reason"], [], True))
                for x in s["accounts"] + s["connections"] + [dict(s["openrouter"], id="openrouter")]:
                    self.assertEqual(set(x["why"]), {k for k, v in x["can"].items() if not v} - {"use_app_key"}, x["id"])
                for c in s["connections"]:
                    usable = [m["id"] for m in c["models"] if m["usable"]]
                    self.assertEqual(c["status"] == "ready", bool(usable)); self.assertEqual(c["has_key"], c["key_source"] is not None)
                    self.assertTrue(all(m["usable"] != bool(m["why"]) for m in c["models"])); self.assertEqual([m["id"] for e in s["catalog"] if e["id"] == c["id"] for m in e["models"]], usable)
        self.assertEqual(set(accounts), statuses("Accounts")); self.assertEqual(set(connections), statuses("Local model connections")); self.assertEqual(set(router), statuses("OpenRouter"))
        for part, shown in (("Accounts", accounts["ready"]), ("Local model connections", connections["ready"]), ("Local model connections", connections["ready"]["models"][0]), ("Local model connections", samples.TYPES[0]), ("OpenRouter", router["ready"]), ("OpenRouter", samples.openrouter()[1][0])):
            fields = [set(re.findall(r'"(\w+)":', block)) for block in re.findall(r"(?:^    .*\n)+", CONTRACT.split("### " + part)[1].split("\n### ")[0], re.M)]
            self.assertTrue(any(set(shown) <= f for f in fields), (part, sorted(shown)))

    def test_how_much_is_left(self):
        part = CONTRACT.split("### How much is left of a plan")[1].split("\n### ")[0]; fields = set(re.findall(r'"(\w+)":', "".join(re.findall(r"^    .*\n", part, re.M)))); seen = set()
        for name in [n for n in samples.SAMPLES if n.startswith("usage")] + ["board"]:
            s = samples.build(name, False); u = s["usage"]; self.assertEqual(set(u["sources"]), {"claude", "codex", "gemini", "grok", "openrouter", "openrouter_free"} if u["on"] else set())
            for x in u["sources"].values(): seen.add(x["state"]); self.assertLessEqual(set(x) | {k for w in x["windows"] for k in w}, fields); self.assertEqual(x["state"] == "ok", not x["why"]); self.assertTrue(x["level"] is None or x["state"] == "ok"); self.assertTrue(x["text"] or x["state"] != "ok")
            for p in s["projects"]:
                self.assertEqual(p["roster"], list(p["agents"])); [self.assertEqual(a["usage"] is None, a["kind"] == "local") for a in p["agents"].values()]; self.assertLessEqual({a["usage"] for a in p["agents"].values()} - {None}, {"claude", "codex", "gemini", "grok", "openrouter", "openrouter_free"})
        self.assertEqual(seen, set(re.findall(r"^\| `(\w+)` \|", part, re.M)) - {"state"}); self.assertEqual({a["usage"] for a in samples.build("usage", False)["projects"][0]["agents"].values()}, {"claude", "codex", "gemini", "grok", "openrouter", "openrouter_free", None})
        s = preview.Sample("usage"); self.assertTrue(s.state["usage"]["on"]); s.post("/api/setup/usage", {"on": False}); self.assertEqual(s.state["usage"], {"on": False, "sources": {}}); s.post("/api/setup/usage", {"on": True}); self.assertEqual(s.state["usage"]["sources"]["claude"]["text"], "58%"); self.assertRaises(preview.Refused, s.post, "/api/setup/usage", {})

    def test_updates(self):
        part = CONTRACT.split("### What the page gets")[1].split("\n### ")[0]; rows = dict(re.findall(r"^\| `(\w+)` \| ([^|]+?) \|", part, re.M)); rows.pop("state"); swift = (ROOT / "src/Updates.swift").read_text(encoding="utf-8")
        views = {n: samples.update(n) for n in samples.SAMPLES if n.startswith("update-")}; self.assertEqual({v["state"] for v in views.values() if v}, set(rows)); self.assertEqual(samples.UPDATE_TEXTS, dict(rows, current="")); self.assertIsNone(views["update-browser"])
        said = swift.split("return [\"on\": on")[1].split("]]")[0]; fields = {"on"} | set(re.findall(r'"(\w+)": ', said.split('"can"')[0])) | {"can"}; [self.assertEqual(set(v), fields) for v in views.values() if v]; self.assertLessEqual(fields, set(re.findall(r'"(\w+)":', part)))
        for text in set(rows.values()) - {"nothing", rows["undone"], rows["updated"]}: self.assertIn('"%s"' % text, swift)
        for word in ("install", "cancel", "close_now", "look", "show", "dismiss", "auto", "restart"): self.assertIn('case "%s"' % word, swift); self.assertIn(word, part)
        s = preview.Sample("update-ready", False); s.post("/preview/update", {"do": "auto", "on": False}); self.assertEqual((s.update["state"], s.update["auto"]), ("available", False)); s.post("/preview/update", {"do": "auto", "on": True}); s.post("/preview/update", {"do": "install"}); self.assertEqual((s.update["state"], s.state["update"], s.state["projects"][0]["stop"]), ("stopping", {"projects": [1]}, True)); s.post("/preview/update", {"do": "cancel"}); self.assertEqual((s.update["state"], s.state["update"], s.state["projects"][0]["stop"]), ("available", None, False))

    def test_the_built_app_gets_every_part(self):
        listed = (ROOT / "build.sh").read_text(encoding="utf-8")
        for f in (ROOT / "src").glob("*.py"): self.assertIn(f.name, listed)
        self.assertIn("--options runtime", listed); self.assertIn("codesign --verify --strict", listed)      # the build stops if the app is not signed that way

    def test_approvals(self):
        part = CONTRACT.split("### Approvals")[1].split("\n### ")[0]; kinds, seen, states = set(re.findall(r"^\| `(\w+)` \|", part, re.M)) - {"kind"}, {}, set()
        fields = set(re.findall(r'"(\w+)":', "".join(re.findall(r"^    .*\n", part, re.M))))
        for name in samples.SAMPLES:
            for p in samples.build(name, False)["projects"]:
                for x in p["approvals"]:
                    seen[x["kind"]] = x; self.assertEqual(set(x) - fields, set()); self.assertEqual("answer" in x["why"], not x["can"]["answer"]); self.assertTrue(p["agents"][x["agent"]]["attention"])
                for a in p["agents"].values():
                    states.add(a["state"]); self.assertEqual({k for k in ("show", "use_window", "reopen", "pick_up") if k in a["why"]}, {k for k in ("show", "use_window", "reopen", "pick_up") if not a["can"][k]}, a["id"])
        self.assertEqual(set(seen) | {"tool"}, kinds); self.assertTrue({"trust", "failed", "approve"} <= states)
        s = preview.Sample("approvals"); p = s.state["projects"][0]; ask = lambda num, answer, mark=None: s.answer({"project": p["id"], "num": num, "answer": answer, "mark": mark or "sample-%d" % num}); self.assertIn("just changed", ask(2, "allow", "old")["error"])
        self.assertTrue(ask(2, "allow")["ok"]); self.assertIn("no longer waiting", ask(2, "allow")["error"]); self.assertFalse(ask(4, "allow")["ok"]); self.assertFalse(ask(1, "yes")["ok"]); self.assertEqual([x["num"] for x in p["approvals"]], [1, 3, 4])
        self.assertTrue(ask(3, "deny")["ok"]); self.assertEqual(p["agents"]["codex-2"]["state"], "offline"); s.settle(p["id"], 1, "expired"); self.assertEqual([x["outcome"] for x in p["settled"]], ["expired", "denied", "allowed"])
        self.assertNotIn("messageHandlers.approval", CONTRACT.split("## What the page can send")[1])      # answers never get a web address

    def test_reconnecting(self):
        s = preview.Sample("reconnect"); team = s.state["projects"][0]["agents"]; self.assertEqual({a["state"] for p in s.state["projects"] for a in p["agents"].values()}, {"offline"}); self.assertEqual({a["why"].get("pick_up", "") for a in team.values()}, {"", *samples.NO_TALK.values()})
        with self.assertRaises(preview.Refused): s.post("/api/act/reopen", {"project": 1, "conversation": "latest"})
        pid = s.state["projects"][0]["id"]; s.post("/api/act/reopen", {"project": pid, "agent": "claude", "conversation": "pick_up"}); self.assertEqual([a["id"] for a in team.values() if a["state"] != "offline"], ["claude"]); self.assertTrue(s.state["projects"][0]["can"]["restore"])
        with self.assertRaises(preview.Refused): s.post("/api/restore-all", {"seen": [{"project": pid, "agent": "claude", "pick_up": True}]})
        s.state["projects"][0]["agents"]["codex"]["state"] = "failed"; self.assertEqual(s.post("/api/restore-all", {})["restored"], 8); self.assertFalse(any(p["can"]["restore"] for p in s.state["projects"])); self.assertFalse(any(a["can"]["pick_up"] for p in samples.build("reconnect-fresh")["projects"] for a in p["agents"].values()))

    def test_pausing(self):
        part = CONTRACT.split("### Pausing work")[1].split("\n### ")[0]; named = set(re.findall(r"^\| `(\w+)` \|", part, re.M)); seen = {}
        for name in samples.PAUSES:
            p = samples.build(name, False)["projects"][0]; self.assertTrue(p["stop"]); self.assertEqual(p["stopped"], all(a["pause"]["state"] in ("closed", "here") for a in p["agents"].values())); self.assertFalse(p["can"]["restore"] or p["can"]["refresh"]); self.assertEqual(p["refresh"], name == "refreshing")
            for a in p["agents"].values(): seen[a["pause"]["state"]] = a; self.assertEqual("reopen" in a["why"], not a["can"]["reopen"])
        self.assertEqual(set(seen) | {"opening"}, named); words = (ROOT / "src/server.py").read_text(encoding="utf-8"); self.assertIn('PAUSED = "%s"' % samples.PAUSED, words); self.assertIn('CLOSED = "%s"' % samples.CLOSED, words); self.assertIn('AGAIN = "%s"' % samples.AGAIN, words); self.assertIn('REFRESHING = "%s"' % samples.REFRESHING, words); self.assertIn('UNHEARD = "%s"' % samples.UNHEARD, words); self.assertEqual(samples.build("pausing-unheard", False)["projects"][0]["agents"]["claude"]["pause"], {"state": "finishing", "text": samples.UNHEARD}); self.assertIn('"%s"' % samples.PAUSED_ALREADY, words)
        s = preview.Sample("board"); p = s.state["projects"][0]; pid = p["id"]; go = lambda path, **d: s.post("/api/act/" + path, dict(d, project=pid)); self.assertIsNone(p["agents"]["claude"]["pause"]); go("stop", on=True); how = {a["pause"]["state"] for a in p["agents"].values()}; self.assertEqual(how, {"finishing", "closing", "closed", "here"})
        for a in p["agents"].values(): a["kind"] != "local" and s.close(p, a)
        self.assertTrue(p["stopped"]); self.assertEqual(p["todos"][2]["status"], "open"); self.assertRaises(preview.Refused, go, "reopen"); self.assertEqual(go("note", to="codex", body="Hm?"), {"ok": True}); self.assertEqual(p["agents"]["codex"]["state"], "paused"); self.assertEqual(go("note", to="codex", body="Hm?", open=True), {"opened": 1}); self.assertEqual(p["agents"]["codex"]["pause"]["state"], "opening")
        self.assertRaises(preview.Refused, go, "stop", on=False, conversation="latest"); self.assertRaises(preview.Refused, go, "stop", on=False, conversation="none"); self.assertRaises(preview.Refused, go, "refresh"); self.assertEqual(go("stop", on=False, conversation="pick_up"), {"opened": 4}); self.assertEqual({a["pause"] for a in p["agents"].values()}, {None})
        self.assertEqual(go("refresh"), {"ok": True}); self.assertTrue(p["refresh"] and p["stop"]); self.assertRaises(preview.Refused, go, "refresh"); a = p["agents"]["codex"]; s.close(p, a); self.assertEqual(a["pause"]["text"], samples.AGAIN); self.assertEqual(go("note", to="codex", body="Hm?", open=True), {"ok": True}); self.assertFalse(a["can"]["reopen"]); self.assertEqual(s.goes_on(p, "Back."), 1 + sum(x["state"] == "paused" for x in p["agents"].values() if x is not a)); self.assertEqual((p["stop"], p["refresh"], p["can"]["refresh"], p["messages"][-1]["body"]), (False, False, True, "Back."))

    def test_the_preview_makes_and_opens_a_vault(self):
        for name, (opens, there) in samples.VAULTS.items():
            s = preview.Sample(name, False); p = s.state["projects"][0]; go = lambda what, **d: s.post("/api/act/" + what, dict(d, project=p["id"])); ok = bool(there); self.assertEqual((p["can"]["vault"], p["can"]["open_vault"], "vault" in p["why"], "open_vault" in p["why"]), (not ok, ok, ok, not ok), name); self.assertEqual(p["vault"] and p["vault"]["there"], there)
            if ok: self.assertEqual(go("open-vault"), {"opened": opens, "path": p["path"] + "/Harbor Notes Vault"}); self.assertEqual(go("open-vault", **{"in": "finder"})["opened"], "finder"); self.assertRaises(preview.Refused, go, "vault")
            else: self.assertRaises(preview.Refused, go, "open-vault")
            if name == "vault-fails": self.assertRaisesRegex(preview.Refused, "could not be created", go, "vault"); self.assertIsNone(p["vault"])
            elif not ok: r = go("vault"); self.assertEqual((r["name"], r["new"], p["todos"][-1]["num"], p["todos"][-1]["owner"]), ("Harbor Notes Vault", True, r["todo"], "claude")); self.assertTrue(p["can"]["open_vault"])
        import vault, server; self.assertEqual(samples.NO_VAULT, server.NO_VAULT); self.assertEqual(vault.name_for("Tide <Tables> & Charts"), "Tide Tables & Charts Vault"); s = preview.Sample("nothing", True); s.post("/api/projects", {"vault": True}); self.assertEqual(s.state["projects"][0]["vault"]["name"], "Tide Tables & Charts Vault")

    def test_what_the_preview_answers(self):
        s = preview.Sample("nothing"); post = lambda path, **d: s.post("/api/connections/" + path, d)
        for bad in ("ftp://127.0.0.1", "http://a:b@127.0.0.1", "http://127.0.0.1/v1?key=x", "http://127.0.0.1/#k", "https://example.com", "http://127.0.0.1:x"):
            with self.assertRaises(preview.Refused, msg=bad): post("test", type="custom", url=bad)
        self.assertEqual(post("test", type="custom", url="127.0.0.1:9000/")["url"], "http://127.0.0.1:9000/v1"); self.assertEqual(s.state["connections"], [])
        far = dict(type="custom", name="Den", url="http://192.168.1.50:9000"); r = post("save", **far); self.assertTrue(r["needs_network_consent"]); self.assertEqual((r["ok"], r["host"], s.state["connections"]), (False, "192.168.1.50", []))
        self.assertEqual(post("save", allow_network=True, key="k", **far)["id"], "c1"); c = s.state["connections"][0]; self.assertEqual((c["network"], c["key_source"]), (True, "keychain")); self.assertNotIn('"k"', json.dumps(s.state))
        self.assertTrue(post("test", id="c1")["ok"]); self.assertTrue(post("test", id="c1", url="http://127.0.0.1:9001")["needs_key"]); self.assertTrue(post("test", id="c1", key="wrong")["needs_key"])
        self.assertFalse(post("save", type="custom", name="Off", url="http://127.0.0.1:1")["ok"]); self.assertEqual(post("save", type="custom", name="Off", url="http://127.0.0.1:1", anyway=True)["id"], "c2")
        post("remove", id="c2"); self.assertEqual(post("save", type="custom", name="Next", url="http://127.0.0.1:9000")["id"], "c3")      # never reused
        s.show("local-locked"); self.assertTrue(post("test", id="omlx")["needs_key"]); self.assertTrue(post("save", id="omlx", use_app_key=True)["ok"]); self.assertEqual(s.state["connections"][0]["key_source"], "app")
        s.show("board")
        with self.assertRaisesRegex(preview.Refused, "Harbor Notes"): post("remove", id="omlx")


if __name__ == "__main__":
    unittest.main()
