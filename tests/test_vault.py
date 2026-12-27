"""A project's vault: notes inside the project's folder. Nothing that was there is overwritten, nothing leaves the folder, and agents hear of it only where there is one."""
import json, os, re, shutil, stat, subprocess, sys, tempfile, unittest
import unittest.mock as mock
from pathlib import Path
from urllib.parse import unquote
sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src")]
import test_context as C
import local_agent, vault
S, PAIR = C.S, C.PAIR
TWO, CFG = [{"kind": "claude"}, {"kind": "codex"}], dict(S.DEFAULT_CONFIG)


class Vault(unittest.TestCase):
    def setUp(self):
        C.Context.setUp(self); self.tmp = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True); self.started = []
        for name, new in (("launch", lambda b, p, ids, cfg, pick_up=False: self.started.append(ids)), ("too_wide", lambda f: False)): p = mock.patch.object(S, name, new); p.start(); self.addCleanup(p.stop)
        os.environ["BOARD_OBSIDIAN"] = self.tmp + "/Obsidian.app"; self.addCleanup(os.environ.pop, "BOARD_OBSIDIAN", None)      # never the real one
    board = C.Context.board
    def folder(self, name="Harbor Notes"): d = Path(self.tmp) / name; d.mkdir(); return d
    def new(self, name="Harbor Notes", notes=True, goal="Map the harbor"):
        b, _ = self.board(); d = self.folder(name); b.check_choice = lambda c: dict(dict.fromkeys(("provider", "provider_type", "model", "effort", "label")), kind=c["kind"]); b.run("DELETE FROM projects")
        return b, S.start_project(b, str(d), goal, TWO, None, notes)["id"], d
    def view(self, b, pid): p = next(p for p in b.snapshot()["projects"] if p["id"] == pid); return p["vault"], p["can"], p["why"]
    def refused(self, go, *a, **k):
        with self.assertRaises(S.BoardError) as e: go(*a, **k)
        return str(e.exception)
    def says(self, d): return (d / "AGENTS.md").read_text(encoding="utf-8")
    def files(self, d): return {str(f.relative_to(d)): f.read_bytes() for f in sorted(d.rglob("*")) if f.is_file()}

    # ---------- making it
    def test_solo_vault_assignment(self):
        b, pid, folder = self.new(notes=False)
        b.remove_agent(pid, "codex")
        self.assertEqual(S.add_vault(b, pid)["todo"], 1)
        task, = b.todos(pid)
        self.assertEqual(task["owner"], "claude")
        self.assertTrue(task["title"].startswith("Fill "))
        self.assertTrue((folder / "Harbor Notes Vault" / "Start here.md").exists())

    def test_with_a_new_project(self):
        b, pid, d = self.new(); v = d / "Harbor Notes Vault"; self.assertEqual(sorted(os.listdir(v)), [".gitignore", ".ignore", "Start here.md"]); page = (v / "Start here.md").read_text(encoding="utf-8")
        for x in ("# Harbor Notes\n", "Map the harbor", "`[[name]]`", "None yet."): self.assertIn(x, page)
        self.assertEqual(sorted(os.listdir(d)), ["AGENTS.md", "Harbor Notes Vault"]); t = self.says(d); self.assertEqual((t.count("## The vault"), t.count("`Harbor Notes Vault`"), t.count("{{")), (1, 1, 0)); self.assertLess(t.index("## The vault"), t.index("## The owner\n"))
        self.assertLessEqual(len(vault.about("Harbor Notes Vault").split()), 105); notes, can, why = self.view(b, pid); self.assertEqual(notes, {"name": "Harbor Notes Vault", "there": True, "opens": "finder"}); self.assertEqual((can["vault"], can["open_vault"]), (False, True)); self.assertIn("has a vault", why["vault"])
        self.assertIn("has a vault", self.refused(S.add_vault, b, pid)); self.assertTrue(S.already_loaded(str(d), "claude")); self.assertTrue(S.already_loaded(str(d), "gemini"))

    def test_without_one_nothing_is_different(self):
        b, pid, d = self.new(notes=False); self.assertEqual(os.listdir(d), ["AGENTS.md"]); t = self.says(d); self.assertNotIn("vault", t.lower()); self.assertNotIn("{{", t); self.assertNotIn("\n\n\n", t); notes, can, why = self.view(b, pid)
        self.assertEqual((notes, can["vault"], can["open_vault"], why["open_vault"]), (None, True, False, "This project has no vault yet.")); self.assertIn("no vault yet", self.refused(S.open_vault, b.project(pid))); self.assertNotIn("vault", " ".join(S.launch_plan(b.project(pid), b.member(pid, "claude"), ["Codex"], CFG)[0]).lower())
        self.assertNotIn("vault", (b.brief(pid, "claude") + b.closes(pid)).lower())

    def test_names(self):
        for name, want in (("Harbor Notes", "Harbor Notes"), ("a/b\\c:d*?\"<x>|#^[1]`", "a b c d x 1"), ("  .hidden. ", "hidden"), ("...", "Project"), ("\n\t\x07", "Project"), ("Über – Café 地図", "Über – Café 地図"), ("<!-- rookturn:end -->", "!-- rookturn end --")): self.assertEqual(vault.name_for(name), want + " Vault")
        for long in ("x" * 400, "地" * 300, "a . " * 100): n = vault.name_for(long); self.assertLess(len(n.encode()), 240); self.assertRegex(n, r"[^ .] Vault$")
        b, pid, d = self.new("Harbor #1 [new]` & 'co' {{GOAL}} @[x]"); name = b.project(pid)["vault"]; self.assertTrue((d / name / "Start here.md").is_file()); t = self.says(d); self.assertEqual(t.count("Map the harbor"), 1); self.assertIn("`%s`" % name, t); self.assertTrue(S.already_loaded(str(d), "gemini"))

    def test_later(self):
        b, pid, d = self.new(notes=False); (d / "AGENTS.md").write_text("# Mine\n\n" + self.says(d), encoding="utf-8"); b.enroll(pid, {"kind": "local", "provider": "omlx", "provider_type": "omlx", "model": "m", "effort": None, "label": "Local"}); b.appoint(pid, "claude"); self.assertEqual(b.ids(pid)[2], "local-1"); [b.drain(pid, a) for a in b.ids(pid)]; b.version = 1
        self.assertEqual(S.add_vault(b, pid), {"name": "Harbor Notes Vault", "new": True, "todo": 1}); self.assertGreater(b.version, 1); t = self.says(d); self.assertTrue(t.startswith("# Mine\n\n")); self.assertIn("## The vault", t); said = {a: str(b.drain(pid, a)) for a in b.ids(pid)}
        for a in ("claude", "codex"): self.assertIn("The owner created a vault for this project.", said[a])
        self.assertNotIn("## The vault", said["local-1"]); self.assertIn("created a vault", b.q("SELECT * FROM messages")[-1]["body"]); agent = local_agent.LocalAgent.__new__(local_agent.LocalAgent); agent.b, agent.pid, agent.id = b, pid, "local-1"; said = agent.rules(local_agent.Files(str(d)), None)
        self.assertEqual((said.count("## The vault"), "# Mine" in said), (1, True))      # a local model gets it with its instructions
        self.assertEqual(self.says(d), t); S.write_agents_md(str(d), "Map the harbor", b.owner(), b.rules(), b.vault(b.project(pid))); self.assertEqual(self.says(d), t)      # and it stays with the next start

    def test_the_agents_fill_it(self):
        extra = {"kind": "gemini", "provider": None, "provider_type": None, "model": None, "effort": None, "label": None}
        for team, turn in ((False, "codex"), (True, "codex"), (True, "open"), (False, "open")):
            b, pid, d = self.new("P %s %s" % (team, turn), notes=False); team and (b.enroll(pid, extra), b.appoint(pid, "claude")); b.run("UPDATE projects SET phase='working', turn=? WHERE id=?", turn, pid); [b.facts(pid, a).update(seen=S.time.time(), met=True, launched=0.0) for a in b.ids(pid)]; [b.drain(pid, a) for a in b.ids(pid)]
            r = S.add_vault(b, pid); t = b.q("SELECT * FROM todos WHERE project=?", pid); who = "claude" if team or turn == "open" else "codex"; self.assertEqual([(x["num"], x["owner"], x["status"], x["created_by"]) for x in t], [(r["todo"], who, "open", "owner")]); self.assertEqual([a for a in b.ids(pid) if b.has_mail(pid, a)], [who])      # one is woken
            self.assertEqual(t[0]["title"].startswith("Agree with "), not team); told = {a: str(b.drain(pid, a)) for a in b.ids(pid)}; self.assertTrue(all("created a vault" in t and S.FILL not in t for t in told.values())); self.assertIn("#1 is to fill it", b.q("SELECT * FROM messages")[-1]["body"])
            b.run("UPDATE projects SET turn=? WHERE id=?", who, pid); said = b.start_todo(pid, who, 1); self.assertNotIn(S.YOU_DIRECT, said); self.assertTrue(said.endswith(S.FILL))      # the owner wants the director to do this one
            if team: b.add_todos(pid, who, ["More"]); b.edit_todo(pid, who, 1, status="open"); said = b.start_todo(pid, who, 2); self.assertIn(S.YOU_DIRECT, said); self.assertNotIn(S.FILL, said)
            else: b.edit_todo(pid, who, 1, status="open"); b.edit_todo(pid, who, 1, owner=b.partner(pid, who)); self.assertEqual(b.todos(pid, b.partner(pid, who), "open")[0]["num"], 1); b.run("UPDATE projects SET turn=? WHERE id=?", b.partner(pid, who), pid); self.assertTrue(b.start_todo(pid, b.partner(pid, who), 1).endswith(S.FILL))      # and whoever takes it hears how

    def test_a_pause_or_a_refresh_right_after(self):
        for act in ("pause", "refresh"):
            for busy in (False, True):
                b, pid, d = self.new("%s %s" % (act, busy), notes=False); b.run("UPDATE projects SET phase='working', turn='claude' WHERE id=?", pid); [b.facts(pid, a).update(seen=S.time.time(), met=True, launched=0.0) for a in b.ids(pid)]; [b.drain(pid, a) for a in b.ids(pid)]; S.add_vault(b, pid); busy and b.start_todo(pid, "claude", 1)
                b.refresh(pid) if act == "refresh" else b.stop_work(pid, True); b.paused_at[pid] -= 60; [b.facts(pid, a).update(waiting=1, since=S.time.time() - 60) for a in b.ids(pid) if a == "codex" or not busy]; self.assertEqual(sorted(b.to_close()[pid]), ["codex"] if busy else ["claude", "codex"])      # who fills it finishes first
                if busy: said = b.status(pid, "claude"); self.assertIn("Finish #1 and nothing else", said); self.assertEqual("into the vault, %s" % b.project(pid)["vault"] in said, act == "refresh"); b.finish_todo(pid, "claude", 1, "Filled"); b.facts(pid, "claude").update(waiting=1, since=S.time.time() - 60); self.assertEqual(b.to_close()[pid], ["claude"])
                [b.closed(pid, a) for a in b.ids(pid)]; self.assertEqual(b.to_reopen(), [pid] if act == "refresh" else []); b.stop_work(pid, False); self.assertEqual(b.todos(pid)[0]["status"], "done" if busy else "open")
                [b.forget(pid, a) for a in b.ids(pid)]; [b.facts(pid, a).update(seen=S.time.time(), met=True) for a in b.ids(pid)]; t = b.wait(pid, "claude", 0.01) or ""; self.assertTrue(busy or "Fill" in t or "fills the vault" in t, t)
                if not busy: self.assertTrue(b.start_todo(pid, "claude", 1).endswith(S.FILL))      # one with an empty context hears it all

    def test_one_with_notes_is_not_filled_again(self):
        b, pid, d = self.new(notes=False); v = d / "Harbor Notes Vault"; v.mkdir(); (v / "Start here.md").write_text("# Old"); (v / "Tides.md").write_text("x"); [b.drain(pid, a) for a in b.ids(pid)]; self.assertEqual(S.add_vault(b, pid), {"name": "Harbor Notes Vault", "new": False, "todo": None}); self.assertEqual(b.todos(pid), []); self.assertNotIn("To Do", str(b.drain(pid, "claude"))); self.assertFalse(b.has_mail(pid, "codex"))
        b, pid, d = self.new("Paused", notes=False); b.run("UPDATE projects SET phase='working', turn='open'"); b.stop_work(pid, True); S.add_vault(b, pid); self.assertIsNone(b.wake_reason(b.project(pid), "claude")); b, pid, d = self.new("Fresh"); self.assertEqual(b.todos(pid), [])      # a pause stays one, and a project that starts with a vault has nothing to fill in yet

    # ---------- what was there before
    def test_a_folder_that_was_there(self):
        d = self.folder(); mine = d / "Harbor Notes Vault"; mine.mkdir(); (mine / "Diary.md").write_text("mine"); before = self.files(d); name, new, undo = vault.create(str(d), "Harbor Notes", ""); self.assertEqual((name, new), ("Harbor Notes Vault 2", True)); self.assertEqual({k: v for k, v in self.files(d).items() if k in before}, before)
        self.assertIn("not written down yet", (d / name / "Start here.md").read_text()); undo(); self.assertEqual(self.files(d), before); self.assertEqual(os.listdir(d), ["Harbor Notes Vault"])
        (mine / "Start here.md").write_text("# Old"); before = self.files(d); name, new, undo = vault.create(str(d), "Harbor Notes", ""); undo(); self.assertEqual((name, new, self.files(d)), ("Harbor Notes Vault", False, before))      # ours, from an earlier time

    def test_a_link_or_a_file_in_its_place(self):
        d, far = self.folder(), self.folder("Elsewhere"); (far / "Start here.md").write_text("private"); (d / "Harbor Notes Vault").symlink_to(far); (d / "Harbor Notes Vault 2").write_text("a file"); (d / "Harbor Notes Vault 3").symlink_to(self.tmp + "/nowhere"); before = self.files(far)
        own = d / "Harbor Notes Vault 4"; own.mkdir(); (own / "Start here.md").symlink_to(far / "Start here.md"); self.assertEqual(vault.create(str(d), "Harbor Notes", "")[0], "Harbor Notes Vault 5"); self.assertEqual(self.files(far), before); self.assertFalse(vault.there(str(d), "Harbor Notes Vault"))
        for wrong in ("../Elsewhere", "", None, "..", ".", "a\0b", self.tmp): self.assertFalse(vault.there(str(d), wrong), wrong)

    def test_a_vault_that_is_replaced_by_a_link_or_gone(self):
        b, pid, d = self.new(); v = d / "Harbor Notes Vault"; away = Path(self.tmp) / "away"; v.rename(away)
        for put in (lambda: None, lambda: v.symlink_to(away)):
            put(); notes, can, why = self.view(b, pid); self.assertEqual((notes["there"], can["vault"], can["open_vault"]), (False, True, False)); self.assertIn("no longer in the project's folder", why["open_vault"]); self.assertIn("no longer", self.refused(S.open_vault, b.project(pid))); self.assertEqual(b.vault(b.project(pid)), "")
        S.write_agents_md(str(d), "", "", "", b.vault(b.project(pid))); self.assertNotIn("## The vault", self.says(d)); self.assertEqual(S.add_vault(b, pid), {"name": "Harbor Notes Vault 2", "new": True, "todo": 1}); v.unlink(); (d / "Harbor Notes Vault 2").rename(d / "Moved"); S.add_vault(b, pid); self.assertEqual(str(b.drain(pid, "codex")).count("## The vault"), 1); self.assertEqual(len(self.files(away)), 3)

    # ---------- nothing half done
    @unittest.skipIf(os.geteuid() == 0, "root may write anywhere")
    def test_a_folder_that_cannot_be_written_to(self):
        b, pid, d = self.new(notes=False); before = self.files(d); os.chmod(d, 0o555); self.addCleanup(os.chmod, d, 0o755); self.assertIn("The vault could not be created", self.refused(S.add_vault, b, pid)); self.assertIsNone(b.project(pid)["vault"]); self.assertEqual(self.files(d), before); self.assertFalse(b.db.in_transaction)
        d2 = self.folder("Locked"); os.chmod(d2, 0o555); self.addCleanup(os.chmod, d2, 0o755); self.assertIn("could not be created", self.refused(S.start_project, b, str(d2), "", TWO, None, True)); self.assertEqual((os.listdir(d2), len(b.q("SELECT id FROM projects"))), ([], 1))

    def test_all_or_nothing(self):
        b, pid, d = self.new(notes=False); outside = Path(self.tmp) / "rules.md"; outside.write_text("far"); (d / "AGENTS.md").unlink(); (d / "AGENTS.md").symlink_to(outside); [b.drain(pid, a) for a in b.ids(pid)]
        self.assertIn("link to a file outside", self.refused(S.add_vault, b, pid)); self.assertEqual((os.listdir(d), b.project(pid)["vault"], outside.read_text()), (["AGENTS.md"], None, "far")); self.assertFalse(b.drain(pid, "claude"))
        d2 = self.folder("Second"); (d2 / "AGENTS.md").symlink_to(outside); self.assertIn("link to a file outside", self.refused(S.start_project, b, str(d2), "", TWO, None, True)); self.assertEqual((os.listdir(d2), len(b.q("SELECT id FROM projects"))), (["AGENTS.md"], 1))
        real = open; full = lambda f, mode="r", **k: (_ for _ in ()).throw(OSError(28, "No space left on device")) if str(f).endswith(vault.START) else real(f, mode, **k); d3 = self.folder("Third")
        with mock.patch.object(vault, "open", full, create=True): self.assertIn("No space left", self.refused(S.start_project, b, str(d3), "", TWO, None, True))
        self.assertEqual(os.listdir(d3), [])

    # ---------- who hears what
    def test_a_fresh_agent_is_sent_there_once_there_are_notes(self):
        b, pid, d = self.new(); first = lambda resume="": " ".join(S.launch_plan(b.project(pid), b.member(pid, "claude"), ["Codex"], CFG, resume=resume)[0]); self.assertNotIn("Vault", first()); note = d / "Harbor Notes Vault/Tides.md"; note.write_text("High at noon"); self.assertIn('read "Harbor Notes Vault/Start here.md"', first()); self.assertNotIn("Vault", first("0123-abc"))
        note.unlink(); self.assertNotIn("Vault", first())

    def test_a_refresh_and_a_pause(self):
        b, pid, d = self.new(); b.run("UPDATE projects SET phase='working', turn='claude'"); b.add_todos(pid, "claude", ["Map"]); b.start_todo(pid, "claude", 1); b.refresh(pid); said = b.status(pid, "claude"); self.assertIn("put what you will need into the vault, Harbor Notes Vault.", said); self.assertNotIn("result or the project", said); self.assertFalse(b.has_mail(pid, "codex"))      # who only listens is not woken for it
        b.stop_work(pid, False); b.stop_work(pid, True); self.assertIn(S.CLOSES, b.status(pid, "claude")); self.assertNotIn("into the vault", b.status(pid, "claude")); self.assertIn("the vault, %s.", S.INTO_VAULT)

    def test_boards_from_before_and_back(self):
        b, pid = self.board(*PAIR); b.db.execute("ALTER TABLE projects DROP COLUMN vault"); b.add_columns(); self.assertIsNone(self.view(b, pid)[0]); b.run("UPDATE projects SET vault='X Vault'"); self.assertFalse(self.view(b, pid)[0]["there"])
        self.assertEqual(b.project(b.run("INSERT INTO projects(name,path,goal,created) VALUES('Old','/tmp','',1)"))["vault"], None)      # as 0.7.0 writes one

    # ---------- finding and opening
    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_git_leaves_it_out(self):
        b, pid, d = self.new(); git = lambda *a: subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": self.tmp}).stdout; git("init", "-q"); self.assertEqual(git("status", "--short", "-uall"), "?? AGENTS.md\n"); self.assertEqual((d / "Harbor Notes Vault/.ignore").read_text(), "!*\n")      # and searches do not

    def test_opening(self):
        b, pid, d = self.new(); v = d / "Harbor Notes Vault"; said = Path(self.tmp) / "opened"; stand_in = Path(self.tmp) / "open"; stand_in.write_text("#!/bin/sh\nprintf '%%s\\n' \"$@\" >> '%s'\n" % said); stand_in.chmod(0o755); p = b.project(pid)
        with mock.patch.dict(os.environ, BOARD_OPEN_VAULT=str(stand_in)):
            go = lambda *a: (S.open_vault(p, *a), said.read_text().splitlines()[-1]); self.assertEqual(go(), ({"opened": "finder", "path": str(v)}, str(v))); os.mkdir(self.tmp + "/Obsidian.app"); self.assertEqual(go(), ({"opened": "obsidian_first", "path": str(v)}, "obsidian://choose-vault")); self.assertEqual(self.view(b, pid)[0]["opens"], "obsidian_first"); (v / ".obsidian").mkdir()
            r, url = go(); self.assertEqual(r["opened"], "obsidian"); self.assertRegex(url, r"^obsidian://open\?path=[\w%.~-]+$"); self.assertEqual(unquote(url.split("=", 1)[1]), str(v / "Start here.md")); self.assertEqual(go("finder")[1], str(v)); self.assertIn("Choose finder", self.refused(S.open_vault, p, "/etc")); (v / "Start here.md").rename(v / "Tides.md"); self.assertTrue(go()[1].endswith("Tides.md"))
            stand_in.write_text("#!/bin/sh\necho nothing here >&2; exit 1\n"); self.assertIn("did not open: nothing here", self.refused(S.open_vault, p))


if __name__ == "__main__":
    unittest.main()
