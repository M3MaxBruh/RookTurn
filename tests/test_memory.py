"""Memory store, owner controls, read-only search, isolation, helper fallback and concurrency."""
import ctypes
import http.client
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock as mock
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
APP = Path(os.environ.get("BOARD_APP") or HERE.parent / "src")
sys.path[:0] = [str(HERE), str(APP)]

import local_agent as L
import local_server
import memory
import test_board as B
import test_local
import web

PORT = int(os.environ.get("BOARD_TEST_PORT", "48250"))


def http_json(port, method, path, body=None, headers=None):
    url = "http://127.0.0.1:%d%s" % (port, path)
    h = {"X-Board": "1"}
    data = None
    if body is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, method=method, data=data, headers=h)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class Memory(unittest.TestCase):
    """Memory store, owner controls, read-only search, isolation, helper fallback and concurrency."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.S = B.server(self.tmp)
        p = mock.patch.object(self.S, "notify", lambda *a: None)
        p.start()
        self.addCleanup(p.stop)
        self.db_path = Path(self.tmp) / "board.db"
        self.b = self._open_board(self.db_path)

    def _open_board(self, path):
        b = self.S.Board(path)
        self.addCleanup(b.db.close)
        b.opened = 0
        return b

    def _make_project(self, b, name, goal="Build it", kinds=("claude", "codex", "claude")):
        folder = Path(self.tmp) / name
        folder.mkdir(exist_ok=True)
        with b.cond:
            pid = b.run(
                "INSERT INTO projects(name,path,goal,created,phase,turn) VALUES(?,?,?,1,'working','claude')",
                name,
                str(folder),
                goal,
            )
            for kind in kinds:
                choice = {"kind": kind, "provider": "omlx" if kind == "local" else None,
                          "provider_type": "omlx" if kind == "local" else None,
                          "model": test_local.MODEL if kind == "local" else None, "effort": None, "label": None}
                b.enroll(pid, choice)
            if len(kinds) > 2:
                b.appoint(pid, b.ids(pid)[0])
            for aid in b.ids(pid):
                b.facts(pid, aid).update(seen=time.time(), met=True)
                b.drain(pid, aid)
        return pid, folder

    def _decide(self, b, pid, asker, question, answer, ack=True, context="", options=()):
        with b.cond:
            b.ask_owner(pid, asker, question, list(options), context)
            num = b.one("SELECT MAX(num) n FROM decisions WHERE project=?", pid)["n"]
            b.decide(pid, num, answer)
            if ack:
                b.acknowledge(pid, asker, ["D%d" % num])
            row = b.one("SELECT * FROM decisions WHERE project=? AND num=?", pid, num)
        return num, "d:%d" % row["id"], row

    def _call(self, b, action, payload):
        return b.memory.order({"action": action, "data": payload})

    def _door(self, b):
        """Use real peer checks against this test process, never a running app."""
        root = tempfile.TemporaryDirectory(dir="/tmp", prefix="memory-")
        self.addCleanup(root.cleanup)
        path = Path(root.name) / "answers.sock"
        program = ctypes.create_string_buffer(4096)
        self.assertGreater(ctypes.CDLL(None).proc_pidpath(os.getpid(), program, len(program)), 0)
        door = self.S.approvals.Door(path, os.fsdecode(program.value), PORT, self.fail, memory=b.memory_order)
        thread = threading.Thread(target=door.serve, daemon=True)
        thread.start()
        self.addCleanup(door.srv.close)

        def send(action, **data):
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(12)
                client.connect(str(path))
                with client.makefile("rb") as reader:
                    hello = json.loads(reader.readline())
                    self.assertEqual(hello["port"], PORT)
                    request = {"once": hello["once"], "memory": {"action": action, "data": data}}
                    client.sendall(json.dumps(request, ensure_ascii=False).encode() + b"\n")
                    line = reader.readline(4 * 1024 * 1024 + 1)
                    self.assertLessEqual(len(line), 4 * 1024 * 1024)
                    self.assertTrue(line.endswith(b"\n"))
                    return json.loads(line)
        return send

    def test_memory_door_all_actions_and_strict_fields(self):
        b = self.b
        pid, _ = self._make_project(b, "Garden")
        send = self._door(b)
        project = {"scope": "project", "project": pid}
        self.assertTrue(send("setup", kiroku=True)["kiroku"])
        item = send("add", **project, text="Seedlings")["item"]
        key = dict(id=item["id"], revision=1)
        edited = send("edit", **project, **key, text="Sow in June")["item"]
        self.assertEqual(edited["revision"], 2)
        stale = send("forget", **project, **key)
        self.assertFalse(stale["ok"])
        self.assertIn("changed since", stale["error"])
        key["revision"] = 2
        before = b.memory.change_seq
        for action, fields in (
            ("setup", {"kiroku": False, "project": pid}),
            ("setup", {"kiroku": 1}),
            ("add", dict(project, text="x", update="check")),
            ("add", dict(project, text="x", revision=1)),
            ("edit", dict(project, **key, text="x", workspace="remove")),
            ("share", dict(project, **key, text="x")),
            ("share", dict(project=pid, **key)),
            ("forget", dict(project, **key, answer="allow")),
            ("list", dict(project, query=None)),
            ("list", dict(project, agent="claude")),
            ("list", {"scope": "global", "project": pid}),
        ):
            refusal = send(action, **fields)
            self.assertEqual(set(refusal), {"ok", "error"}, action)
            self.assertIs(refusal["ok"], False)
        self.assertEqual(b.memory.change_seq, before)
        shared = send("share", project=pid, **key, text="Check the calendar")["item"]
        self.assertEqual(send("list", scope="global", project=None)["items"], [shared])
        self.assertEqual(send("list", **project)["items"], [edited])
        self.assertEqual(send("forget", **project, **key)["forgotten"], item["id"])
        self.assertEqual(send("list", **project)["items"], [])

    def test_memory_door_multilingual_page_reply_limit_and_safe_errors(self):
        b = self.b
        send = self._door(b)
        text = "東京🙂é" * 250
        for _ in range(50):
            self._call(b, "add", {"scope": "global", "text": text})
        page = send("list", scope="global", limit=50)
        self.assertEqual([r["text"] for r in page["items"]], [text] * 50)
        cap = 4 * 1024 * 1024
        overhead = len(b'{"items":""}\n')
        with mock.patch.object(b.memory, "list_memories", return_value={"items": "a" * (cap - overhead)}):
            self.assertEqual(len(send("list", scope="global")["items"]), cap - overhead)
        with mock.patch.object(b.memory, "list_memories", return_value={"items": "🙂" * (cap // 4)}):
            answer = send("list", scope="global")
            self.assertFalse(answer["ok"])
            self.assertIn("too large", answer["error"])
        with mock.patch.object(b.memory, "list_memories", side_effect=RuntimeError("private database detail")):
            failure = send("list", scope="global")
            self.assertIs(failure["ok"], False)
            self.assertEqual(set(failure), {"ok", "error"})
            self.assertNotIn("private", failure["error"])
        self.assertEqual(send("list", scope="global")["total"], 50)

    def test_memory_http_denies_owner_actions_even_with_dashboard_headers(self):
        S, b = self.S, self.b
        S.parts(b)
        pid, _ = self._make_project(b, "Harbor")
        project = dict(scope="project", project=pid)
        note = self._call(b, "add", dict(project, text="Harbor atlas"))["item"]
        key = dict(id=note["id"], revision=1)
        before = b.memory.change_seq
        srv = local_server.LocalServer(("127.0.0.1", PORT), S.Handler)
        with mock.patch.object(S.Handler, "board", b), mock.patch.object(S, "PORT", PORT):
            threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True).start()
            self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
            headers = {"Origin": "http://127.0.0.1:%d" % PORT, "X-Board": "1"}
            for path, body in (
                ("/api/setup/memory", {"kiroku": True}),
                ("/api/memory/list", project),
                ("/api/memory/add", dict(scope="global", text="x")),
                ("/api/memory/edit", dict(project, **key, text="x")),
                ("/api/memory/share", dict(project=pid, **key, text="x")),
                ("/api/memory/forget", dict(project, **key)),
            ):
                for method in ("GET", "POST"):
                    self.assertEqual(http_json(PORT, method, path, body, headers), (403, {"error": "Not allowed."}))
            for action in ("memory", "memory_order", "add_memory", "edit_memory", "share_memory", "forget_memory", "set_memory"):
                request = {"project": pid, "agent": "claude", "args": {"action": action, "text": "x"}}
                status, reply = http_json(PORT, "POST", "/api/agent/" + action, request, headers)
                self.assertEqual(status, 400)
                self.assertIn("Unknown board tool", reply["error"])
            request["args"] = {"query": "atlas", "action": "add", "text": "x"}
            self.assertEqual(http_json(PORT, "POST", "/api/agent/search_memory", request, headers)[0], 400)
            request["args"] = {"query": "atlas"}
            self.assertIn("Harbor atlas", http_json(PORT, "POST", "/api/agent/search_memory", request, headers)[1]["text"])
        self.assertEqual(b.memory.change_seq, before)
        self.assertEqual(self._call(b, "list", project)["items"], [note])
        self.assertEqual(b.memory.global_count(), 0)
        self.assertFalse(b.memory.kiroku_enabled())

    def test_two_projects_same_numbers_opposite_words_and_shared_preference(self):
        b = self.b
        p1, _ = self._make_project(b, "Harbor", "Map the harbor")
        p2, _ = self._make_project(b, "Mesa", "Chart the mesa")
        _, d1_p1, _ = self._decide(b, p1, "claude", "Storage engine?", "Use cobalt archive", ack=True)
        _, d2_p1, _ = self._decide(b, p1, "claude", "Deploy day?", "Ship on Tuesday", ack=True)
        _, d1_p2, _ = self._decide(b, p2, "claude", "Storage engine?", "Use amber cache", ack=True)
        _, d2_p2, _ = self._decide(b, p2, "claude", "Deploy day?", "Ship on Friday", ack=True)
        n1 = self._call(b, "add", {"scope": "project", "project": p1, "text": "Harbor pier rule: never use orange"})["item"]
        n2 = self._call(b, "add", {"scope": "project", "project": p2, "text": "Mesa canyon rule: always use orange"})["item"]
        g1 = self._call(b, "add", {"scope": "global", "text": "Write concise plain summaries"})["item"]

        # Owner project listing and search stay strictly within one project.
        l1 = self._call(b, "list", {"scope": "project", "project": p1})
        l2 = self._call(b, "list", {"scope": "project", "project": p2})
        lg = self._call(b, "list", {"scope": "global"})
        self.assertEqual({x["id"] for x in l1["items"]}, {d1_p1, d2_p1, n1["id"]})
        self.assertEqual({x["id"] for x in l2["items"]}, {d1_p2, d2_p2, n2["id"]})
        self.assertEqual([x["id"] for x in lg["items"]], [g1["id"]])

        self.assertEqual(self._call(b, "list", {"scope": "project", "project": p1, "query": "amber"})["items"], [])
        self.assertEqual(self._call(b, "list", {"scope": "project", "project": p1, "query": "Friday"})["items"], [])
        self.assertEqual([x["id"] for x in self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})["items"]], [d1_p1])
        self.assertEqual([x["id"] for x in self._call(b, "list", {"scope": "project", "project": p2, "query": "amber"})["items"]], [d1_p2])
        self.assertEqual([x["id"] for x in self._call(b, "list", {"scope": "project", "project": p1, "query": "Storage"})["items"]], [d1_p1])
        self.assertEqual([x["id"] for x in self._call(b, "list", {"scope": "project", "project": p2, "query": "Storage"})["items"]], [d1_p2])

        # Agent search is strictly scoped by board session and merges global shared preferences.
        a1_cobalt = b.search_memory(p1, "codex", {"query": "cobalt"})
        self.assertIn("Use cobalt archive", a1_cobalt)
        self.assertNotIn("amber", a1_cobalt)
        a1_amber = b.search_memory(p1, "codex", {"query": "amber"})
        self.assertIn("No matching memories", a1_amber)
        a1_shared = b.search_memory(p1, "codex", {"query": "concise"})
        self.assertIn("Shared preference", a1_shared)
        self.assertIn("Write concise plain summaries", a1_shared)
        a2_orange = b.search_memory(p2, "codex", {"query": "orange"})
        self.assertIn("Mesa canyon rule", a2_orange)
        self.assertNotIn("Harbor pier rule", a2_orange)
        a1_storage = b.search_memory(p1, "claude", {"query": "Storage"})
        self.assertIn("cobalt archive", a1_storage)
        self.assertNotIn("amber cache", a1_storage)

        # Automatic context for director and worker never crosses projects.
        # On a continuing conversation where D1/D2 were already delivered in mail, unchanged decisions do not repeat,
        # while project notes and shared preferences still appear strictly within scope.
        with b.cond:
            b.add_todos(p1, "claude", [{"title": "Review storage engine and deploy day", "owner": "codex"}])
            b.add_todos(p2, "claude", [{"title": "Review storage engine and deploy day", "owner": "codex"}])
            b1_cont = b.brief(p1, "claude")
            self.assertIn("Memory for this task", b1_cont)
            self.assertNotIn("cobalt archive", b1_cont)
            self.assertIn("Harbor pier rule: never use orange", b1_cont)
            self.assertIn("Write concise plain summaries", b1_cont)
            self.assertNotIn("amber", b1_cont)
            self.assertNotIn("Mesa canyon", b1_cont)

            # On a fresh/cleared conversation, first recall surfaces matching project decisions strictly within scope.
            for pid in (p1, p2):
                for aid in ("claude", "codex"):
                    b.drain(pid, aid)
                    b.forget(pid, aid)
            b1_dir = b.brief(p1, "claude")
            b2_dir = b.brief(p2, "claude")
            b.run("UPDATE projects SET turn='codex' WHERE id IN (?,?)", p1, p2)
            b1_work = b.brief(p1, "codex")
            b2_work = b.brief(p2, "codex")
        for text in (b1_dir, b1_work):
            self.assertIn("Memory for this task", text)
            self.assertIn("cobalt archive", text)
            self.assertIn("Write concise plain summaries", text)
            self.assertNotIn("amber", text)
            self.assertNotIn("Friday", text)
            self.assertNotIn("Mesa canyon", text)
        for text in (b2_dir, b2_work):
            self.assertIn("Memory for this task", text)
            self.assertIn("amber cache", text)
            self.assertIn("Write concise plain summaries", text)
            self.assertNotIn("cobalt", text)
            self.assertNotIn("Tuesday", text)
            self.assertNotIn("Harbor pier", text)

        # Cross-project and cross-scope ID guesses are refused uniformly as not found.
        bad_ops = [
            ("edit", {"scope": "project", "project": p1, "id": d1_p2, "revision": 1, "text": "hijack"}),
            ("edit", {"scope": "project", "project": p1, "id": n2["id"], "revision": 1, "text": "hijack"}),
            ("edit", {"scope": "project", "project": p1, "id": g1["id"], "revision": 1, "text": "hijack"}),
            ("edit", {"scope": "global", "id": n1["id"], "revision": 1, "text": "hijack"}),
            ("edit", {"scope": "global", "id": d1_p1, "revision": 1, "text": "hijack"}),
            ("forget", {"scope": "project", "project": p1, "id": d1_p2, "revision": 1}),
            ("forget", {"scope": "project", "project": p1, "id": n2["id"], "revision": 1}),
            ("forget", {"scope": "project", "project": p1, "id": g1["id"], "revision": 1}),
            ("forget", {"scope": "global", "id": n1["id"], "revision": 1}),
            ("share", {"project": p1, "id": d1_p2, "revision": 1, "text": "Copy"}),
            ("share", {"project": p1, "id": g1["id"], "revision": 1, "text": "Copy"}),
            ("edit", {"scope": "project", "project": p1, "id": "D1", "revision": 1, "text": "x"}),
            ("edit", {"scope": "project", "project": p1, "id": "d:99999", "revision": 1, "text": "x"}),
            ("edit", {"scope": "project", "project": p1, "id": "m:99999", "revision": 1, "text": "x"}),
        ]
        for path, payload in bad_ops:
            with self.assertRaisesRegex(self.S.BoardError, "Memory not found"):
                self._call(b, path, payload)
        with self.assertRaisesRegex(self.S.BoardError, "Leave project empty"):
            self._call(b, "list", {"scope": "global", "project": p1})
        with self.assertRaisesRegex(self.S.BoardError, "Choose a project"):
            self._call(b, "list", {"scope": "project"})

    def test_excludes_pending_withdrawn_approvals_errands_chats_and_archived(self):
        b = self.b
        pid, _ = self._make_project(b, "Harbor")
        _, d_ans, _ = self._decide(b, pid, "claude", "Use WAL?", "Yes, enable WAL", ack=True)
        with b.cond:
            b.ask_owner(pid, "claude", "Pending question?", ["A", "B"])
            b.ask_owner(pid, "claude", "Will withdraw?", ["A", "B"])
            b.withdraw(pid, "claude", "D3", "Not needed")
            # Legacy 0.14.0-style withdrawn decision (withdrawn=0, answer='withdrawn', answered=acked).
            b.run(
                "INSERT INTO decisions(project,num,asker,question,context,options,todo,answer,created,answered,acked,shown,withdrawn) "
                "VALUES(?,4,'claude','Legacy withdrawn?','','[]',NULL,'withdrawn',10,20,20,0,0)",
                pid,
            )
            b.give_owner_todo(pid, "claude", "Owner errand secret token")
            b.complete(pid, 1, True, "Errand completed secret token")
            b.approvals.add(pid, "claude", source="hook", kind="command", title="Run cmd", text="echo approval_secret")
            b.say(pid, "claude", "Chat message secret token", "codex", "work")
            b.note(pid, "claude", "Owner note secret token")
            b.tell_owner(pid, "claude", "Tell owner secret token")

        listed = self._call(b, "list", {"scope": "project", "project": pid})
        self.assertEqual([x["id"] for x in listed["items"]], [d_ans])
        for term in ("Pending", "withdraw", "Legacy", "errand", "approval_secret", "Chat", "Owner note", "Tell owner"):
            self.assertEqual(self._call(b, "list", {"scope": "project", "project": pid, "query": term})["items"], [], term)
            self.assertIn("No matching memories", b.search_memory(pid, "claude", {"query": term}))

        # Archiving a project blocks all memory operations on it while global memory keeps working.
        self._call(b, "add", {"scope": "global", "text": "Keep diffs small"})
        with b.cond:
            b.run("UPDATE projects SET archived=1 WHERE id=?", pid)
        for path, payload in (
            ("list", {"scope": "project", "project": pid}),
            ("add", {"scope": "project", "project": pid, "text": "Note"}),
            ("edit", {"scope": "project", "project": pid, "id": d_ans, "revision": 1, "text": "Edit"}),
            ("forget", {"scope": "project", "project": pid, "id": d_ans, "revision": 1}),
            ("share", {"project": pid, "id": d_ans, "revision": 1, "text": "Share"}),
        ):
            with self.assertRaisesRegex(self.S.BoardError, "no longer on the board"):
                self._call(b, path, payload)
        self.assertEqual(len(self._call(b, "list", {"scope": "global"})["items"]), 1)

    def test_correction_preserves_board_history_and_stale_guards(self):
        b = self.b
        pid, _ = self._make_project(b, "Harbor")
        _, did, row = self._decide(b, pid, "claude", "Tabs or spaces?", "Use tabs everywhere", ack=True)

        initial = self._call(b, "list", {"scope": "project", "project": pid})["items"][0]
        self.assertEqual(initial["id"], did)
        self.assertEqual(initial["source"], "decision")
        self.assertEqual(initial["decision"], 1)
        self.assertEqual(initial["question"], "Tabs or spaces?")
        self.assertFalse(initial["edited"])
        self.assertEqual(initial["revision"], 1)
        self.assertEqual(initial["created"], row["answered"])

        # Correct the memory wording without mutating the historical board decision.
        edited = self._call(
            b,
            "edit",
            {"scope": "project", "project": pid, "id": did, "revision": 1, "text": "Use 2 spaces for indentation"},
        )["item"]
        self.assertEqual(edited["text"], "Use 2 spaces for indentation")
        self.assertTrue(edited["edited"])
        self.assertEqual(edited["revision"], 2)
        self.assertEqual(edited["decision"], 1)
        with b.cond:
            hist = b.one("SELECT question, answer FROM decisions WHERE id=?", row["id"])
            status_d1 = b.status(pid, "claude", show=["D1"])
        self.assertEqual(hist["answer"], "Use tabs everywhere")
        self.assertIn("Use tabs everywhere", status_d1)

        # Old wrong word no longer matches Memory; corrected wording does.
        self.assertEqual(self._call(b, "list", {"scope": "project", "project": pid, "query": "tabs"})["items"], [])
        self.assertEqual([x["id"] for x in self._call(b, "list", {"scope": "project", "project": pid, "query": "spaces"})["items"]], [did])

        # Stale revisions and malformed inputs are refused.
        for path, payload in (
            ("edit", {"scope": "project", "project": pid, "id": did, "revision": 1, "text": "Stale"}),
            ("forget", {"scope": "project", "project": pid, "id": did, "revision": 1}),
            ("share", {"project": pid, "id": did, "revision": 1, "text": "Stale"}),
        ):
            with self.assertRaisesRegex(self.S.BoardError, "changed since you opened it"):
                self._call(b, path, payload)
        for bad_rev in (None, True, False, "2", 0, -1):
            with self.assertRaisesRegex(self.S.BoardError, "current revision"):
                self._call(b, "edit", {"scope": "project", "project": pid, "id": did, "revision": bad_rev, "text": "Ok"})
        for bad_text in ("", "   ", "a" * 1001, "bad\x00char", "\ud800", 123):
            with self.assertRaises(self.S.BoardError):
                self._call(b, "add", {"scope": "project", "project": pid, "text": bad_text})
        for bad_query in ("a" * 257, " ".join("w%d" % i for i in range(13)), "z" * 65, 123):
            with self.assertRaises(self.S.BoardError):
                self._call(b, "list", {"scope": "project", "project": pid, "query": bad_query})

        # Unicode NFC + casefold search works.
        self._call(b, "add", {"scope": "project", "project": pid, "text": "Straße Café 東京"})
        for q in ("STRASSE", "Cafe\u0301", "東京"):
            self.assertEqual(len(self._call(b, "list", {"scope": "project", "project": pid, "query": q})["items"]), 1, q)

    def test_forget_no_resurrection_and_restart_persistence(self):
        b = self.b
        pid, _ = self._make_project(b, "Harbor")
        _, d1_id, d1_row = self._decide(b, pid, "claude", "Keep logs?", "No verbose logs", ack=False)
        _, d2_id, d2_row = self._decide(b, pid, "claude", "Chart scale?", "Use 1:5000", ack=True)
        n1 = self._call(b, "add", {"scope": "project", "project": pid, "text": "Temporary note"})["item"]
        g1 = self._call(b, "add", {"scope": "global", "text": "Use metric units"})["item"]

        self._call(b, "edit", {"scope": "project", "project": pid, "id": d2_id, "revision": 1, "text": "Use 1:10000 scale"})
        res_d1 = self._call(b, "forget", {"scope": "project", "project": pid, "id": d1_id, "revision": 1})
        self.assertEqual(res_d1, {"forgotten": d1_id, "scope": "project", "project": pid, "history_kept": True})

        # Acknowledging a forgotten decision later never resurrects it, and board history remains intact.
        with b.cond:
            b.acknowledge(pid, "claude", ["D1"])
            self.assertEqual(b.one("SELECT answer FROM decisions WHERE id=?", d1_row["id"])["answer"], "No verbose logs")
        self.assertNotIn(d1_id, [x["id"] for x in self._call(b, "list", {"scope": "project", "project": pid})["items"]])

        res_n1 = self._call(b, "forget", {"scope": "project", "project": pid, "id": n1["id"], "revision": 1})
        self.assertEqual(res_n1, {"forgotten": n1["id"], "scope": "project", "project": pid, "history_kept": False})
        n2 = self._call(b, "add", {"scope": "project", "project": pid, "text": "Fresh note"})["item"]
        self.assertNotEqual(n2["id"], n1["id"])  # AUTOINCREMENT never reuses forgotten IDs.

        self._call(b, "setup", {"kiroku": True})

        # Restart Board against the same SQLite database file.
        b.db.close()
        b2 = self._open_board(self.db_path)
        snap = b2.snapshot()
        self.assertTrue(snap["memory"]["kiroku"])
        self.assertEqual(snap["memory"]["global_count"], 1)
        items = self._call(b2, "list", {"scope": "project", "project": pid})["items"]
        by_id = {x["id"]: x for x in items}
        self.assertNotIn(d1_id, by_id)
        self.assertNotIn(n1["id"], by_id)
        self.assertEqual(by_id[d2_id]["text"], "Use 1:10000 scale")
        self.assertTrue(by_id[d2_id]["edited"])
        self.assertEqual(by_id[d2_id]["revision"], 2)
        self.assertIn(n2["id"], by_id)
        self.assertEqual([x["id"] for x in self._call(b2, "list", {"scope": "global"})["items"]], [g1["id"]])
        with b2.cond:
            self.assertEqual(b2.one("SELECT answer FROM decisions WHERE id=?", d2_row["id"])["answer"], "Use 1:5000")
            self.assertEqual(b2.one("SELECT answer FROM decisions WHERE id=?", d1_row["id"])["answer"], "No verbose logs")
        with self.assertRaisesRegex(self.S.BoardError, "Memory not found"):
            self._call(b2, "edit", {"scope": "project", "project": pid, "id": d1_id, "revision": 2, "text": "Revive"})

        # Upgrading a 0.14.0 database (no withdrawn column, no memory tables) works cleanly.
        legacy_path = Path(self.tmp) / "legacy.db"
        conn = sqlite3.connect(str(legacy_path))
        conn.executescript(
            """
            CREATE TABLE projects(id INTEGER PRIMARY KEY, name TEXT, path TEXT, goal TEXT, created REAL, phase TEXT DEFAULT 'working', turn TEXT DEFAULT 'open', archived INTEGER DEFAULT 0, refresh INTEGER DEFAULT 0);
            CREATE TABLE decisions(id INTEGER PRIMARY KEY, project INTEGER, num INTEGER, asker TEXT, question TEXT, context TEXT, options TEXT, todo INTEGER, answer TEXT, created REAL, answered REAL, acked REAL, shown INTEGER DEFAULT 0);
            INSERT INTO projects(id,name,path,goal,created) VALUES(1,'Legacy','/tmp','Goal',1);
            INSERT INTO decisions(id,project,num,asker,question,context,options,todo,answer,created,answered,acked,shown) VALUES(1,1,1,'claude','Keep old?','','[]',NULL,'Yes keep',10,20,30,1);
            INSERT INTO decisions(id,project,num,asker,question,context,options,todo,answer,created,answered,acked,shown) VALUES(2,1,2,'claude','Old withdrawn?','','[]',NULL,'withdrawn',10,40,40,0);
            """
        )
        conn.commit()
        conn.close()
        b3 = self._open_board(legacy_path)
        legacy_items = self._call(b3, "list", {"scope": "project", "project": 1})["items"]
        self.assertEqual([x["id"] for x in legacy_items], ["d:1"])
        self.assertIn("Yes keep", legacy_items[0]["text"])
        with mock.patch.object(b3.memory, "_project_records", side_effect=AssertionError("snapshot must not load memory records")):
            with b3.cond:
                self.assertEqual(b3.snapshot()["projects"][0]["memory_count"], 1)

    def test_sharing_approved_wording_only_strips_all_provenance(self):
        b = self.b
        p1, _ = self._make_project(b, "Secret Harbor")
        p2, _ = self._make_project(b, "Public Mesa")
        _, d1_id, _ = self._decide(
            b, p1, "claude", "Secret codename Cobalt9?", "Use plain error messages for Secret Harbor", ack=True, context="Confidential context XYZ789"
        )

        # Must provide approved wording explicitly.
        with self.assertRaises(self.S.BoardError):
            self._call(b, "share", {"project": p1, "id": d1_id, "revision": 1, "text": ""})

        shared = self._call(
            b,
            "share",
            {"project": p1, "id": d1_id, "revision": 1, "text": "Write plain-English error messages."},
        )["item"]
        self.assertEqual(shared["scope"], "global")
        self.assertIsNone(shared["project"])
        self.assertEqual(shared["source"], "owner")
        self.assertIsNone(shared["decision"])
        self.assertEqual(shared["question"], "")
        self.assertFalse(shared["edited"])
        self.assertFalse(shared["can"]["share"])
        self.assertEqual(shared["text"], "Write plain-English error messages.")

        # Raw database row and JSON contain zero trace of source project, question, context or ID.
        raw_row = b.one("SELECT * FROM memories WHERE id=?", int(shared["id"].split(":")[1]))
        dump = json.dumps({"row": raw_row, "item": shared})
        for leak in ("Secret Harbor", "Cobalt9", "XYZ789", d1_id, "D1"):
            self.assertNotIn(leak, dump)

        # Original project memory stays intact, and Project 2 sees only the approved global wording.
        self.assertEqual(len(self._call(b, "list", {"scope": "project", "project": p1})["items"]), 1)
        p2_hit = b.search_memory(p2, "claude", {"query": "plain English"})
        self.assertIn("Write plain-English error messages.", p2_hit)
        for leak in ("Secret Harbor", "Cobalt9", "XYZ789"):
            self.assertNotIn(leak, p2_hit)

    def test_no_agent_writes_no_wakes_pause_web_and_agents_md_isolation(self):
        b = self.b
        pid, folder = self._make_project(b, "Harbor")
        with b.cond:
            b.run("UPDATE projects SET turn='open' WHERE id=?", pid)
            b.facts(pid, "claude")["epoch_seen"] = b.project(pid)["epoch"]
            b.facts(pid, "codex")["epoch_seen"] = b.project(pid)["epoch"]

        # No agent write tools exist on the board, and search_memory rejects extra project/scope args.
        for bad_tool in ("add_memory", "edit_memory", "forget_memory", "share_memory", "set_memory"):
            with self.assertRaisesRegex(self.S.BoardError, "Unknown board tool"):
                with b.cond:
                    b.use(bad_tool, pid, "claude", {"text": "hack"})
        for bad_args in ({"query": "x", "project": 2}, {"query": "x", "scope": "global"}, {"project": 2}):
            with self.assertRaisesRegex(self.S.BoardError, "only query"):
                b.search_memory(pid, "claude", bad_args)

        # Owner memory edits never wake waiting agents or unpause Pause.
        note = self._call(b, "add", {"scope": "project", "project": pid, "text": "Private URL https://example.org/secret-memory"})["item"]
        self._call(b, "edit", {"scope": "project", "project": pid, "id": note["id"], "revision": 1, "text": "Updated https://example.org/secret-memory-2"})
        self._call(b, "share", {"project": pid, "id": note["id"], "revision": 2, "text": "Global https://example.org/secret-global"})
        self._call(b, "setup", {"kiroku": True})
        self.assertIsNone(b.wait(pid, "claude", 0.02))
        self.assertIsNone(b.wait(pid, "codex", 0.02))

        with b.cond:
            b.stop_work(pid, True)
        self._call(b, "add", {"scope": "project", "project": pid, "text": "While paused note"})
        with b.cond:
            self.assertEqual(b.project(pid)["stop"], 1)
        self.assertIsNone(b.wait(pid, "claude", 0.02))

        # Snapshots stay lean (no memory bodies in state) and AGENTS.md never receives private memory text.
        with b.cond:
            snap_text = json.dumps(b.snapshot())
        for secret in ("secret-memory", "secret-global", "While paused note"):
            self.assertNotIn(secret, snap_text)
        self.S.write_agents_md(str(folder), "Map the harbor", "Owner", "Global rule only")
        agents_md = (folder / "AGENTS.md").read_text(encoding="utf-8")
        for secret in ("secret-memory", "secret-global", "While paused note"):
            self.assertNotIn(secret, agents_md)
        self.assertIn("Global rule only", agents_md)

        # Memory never grants links to web tools.
        with b.cond:
            b.stop_work(pid, False)
            b.set_internet(pid, True)
            turn = web.Turn(b, pid, "claude", lambda: True, "")
            self.assertFalse(turn.allowed("https://example.org/secret-memory-2"))
            self.assertFalse(turn.allowed("https://example.org/secret-global"))

    def test_pagination_and_browse_vs_search(self):
        b = self.b
        pid, _ = self._make_project(b, "Harbor")
        for i in range(30):
            self._call(b, "add", {"scope": "project", "project": pid, "text": "Entry number %02d" % i})
        p0 = self._call(b, "list", {"scope": "project", "project": pid, "offset": 0, "limit": 10})
        p1 = self._call(b, "list", {"scope": "project", "project": pid, "offset": 10, "limit": 10})
        p2 = self._call(b, "list", {"scope": "project", "project": pid, "offset": 20, "limit": 10})
        self.assertEqual((p0["total"], len(p0["items"]), p0["has_more"]), (30, 10, True))
        self.assertEqual((p1["total"], len(p1["items"]), p1["has_more"]), (30, 10, True))
        self.assertEqual((p2["total"], len(p2["items"]), p2["has_more"]), (30, 10, False))
        self.assertEqual(len({x["id"] for page in (p0, p1, p2) for x in page["items"]}), 30)

        # Punctuation-only query returns 0 hits cleanly.
        empty_q = self._call(b, "list", {"scope": "project", "project": pid, "query": "!!! — ()"})
        self.assertEqual((empty_q["items"], empty_q["total"], empty_q["engine"]), ([], 0, "native"))
        for bad in ({"offset": -1}, {"offset": True}, {"limit": 0}, {"limit": 51}, {"limit": False}):
            with self.assertRaises(self.S.BoardError):
                self._call(b, "list", dict({"scope": "project", "project": pid}, **bad))

    def test_kiroku_helper_interface_missing_failed_rogue_and_limits(self):
        b = self.b
        p1, _ = self._make_project(b, "Harbor")
        p2, _ = self._make_project(b, "Mesa")
        calls = []

        class FakeHelper:
            def __init__(self):
                self.ok = True
                self.mode = "normal"

            def available(self):
                return self.ok

            def rank(self, records, terms):
                calls.append((list(records), terms))
                if self.mode == "none":
                    return None
                if self.mode == "raise":
                    raise RuntimeError("helper crashed")
                if self.mode == "badtype":
                    return "d:1"
                if self.mode == "rogue":
                    # Inject foreign project id, global id, bogus id, duplicates and non-strings.
                    return [p2_id, g_id, "d:99999", 123, n1["id"], n1["id"]]
                return [n1["id"]]

        helper = FakeHelper()
        b.memory._helper = helper
        _, d1_id, _ = self._decide(b, p1, "claude", "Primary color?", "Use cobalt blue", ack=True)
        n1 = self._call(b, "add", {"scope": "project", "project": p1, "text": "Semantic harbor landmark"})["item"]
        p2_id = self._call(b, "add", {"scope": "project", "project": p2, "text": "Mesa private item"})["item"]["id"]
        g_id = self._call(b, "add", {"scope": "global", "text": "Cobalt global preference"})["item"]["id"]

        # Default kiroku setting is off, so helper is not called.
        self.assertFalse(b.snapshot()["memory"]["kiroku"])
        self.assertTrue(b.snapshot()["memory"]["kiroku_available"])
        res_off = self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})
        self.assertEqual((res_off["engine"], calls), ("native", []))

        # Turn Kiroku on: automatic context is still always native.
        self._call(b, "setup", {"kiroku": True})
        with b.cond:
            auto = b.brief(p1, "claude")
        self.assertIn("Memory for this task", auto)
        self.assertEqual(calls, [])

        # Browse (blank query) and punctuation-only query do not invoke Kiroku.
        self._call(b, "list", {"scope": "project", "project": p1, "query": ""})
        self._call(b, "list", {"scope": "project", "project": p1, "query": "   "})
        self._call(b, "list", {"scope": "project", "project": p1, "query": "..."})
        self.assertEqual(calls, [])

        # Explicit nonblank project search invokes helper with one project's records only and merges native hits.
        res_on = self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})
        self.assertEqual(res_on["engine"], "kiroku")
        self.assertEqual(len(calls), 1)
        sent_records, sent_terms = calls[0]
        self.assertEqual(sent_terms, ("cobalt",))
        self.assertEqual({rid for rid, _ in sent_records}, {d1_id, n1["id"]})
        self.assertNotIn(p2_id, {rid for rid, _ in sent_records})
        self.assertNotIn(g_id, {rid for rid, _ in sent_records})
        # Verified helper hit first, merged with native project hit.
        self.assertEqual([x["id"] for x in res_on["items"]], [n1["id"], d1_id])

        # Rogue helper returning foreign, global, bogus and duplicate IDs is strictly neutralized.
        helper.mode = "rogue"
        res_rogue = self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})
        self.assertEqual(res_rogue["engine"], "kiroku")
        returned_ids = [x["id"] for x in res_rogue["items"]]
        self.assertEqual(len(returned_ids), len(set(returned_ids)))
        self.assertNotIn(p2_id, returned_ids)
        self.assertNotIn(g_id, returned_ids)
        self.assertNotIn("d:99999", returned_ids)

        # Agent search merges verified helper hits with native project hits and globals.
        agent_out = b.search_memory(p1, "claude", {"query": "cobalt"})
        self.assertIn("cobalt blue", agent_out)
        self.assertIn("Cobalt global preference", agent_out)
        self.assertNotIn("Mesa private item", agent_out)

        # Failure modes fall back cleanly to native.
        for mode in ("none", "raise", "badtype"):
            helper.mode = mode
            res = self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})
            self.assertEqual(res["engine"], "native", mode)
            self.assertEqual([x["id"] for x in res["items"]], [d1_id], mode)

        # Unavailable or missing helper falls back cleanly.
        helper.mode = "normal"
        helper.ok = False
        self.assertFalse(b.snapshot()["memory"]["kiroku_available"])
        self.assertEqual(self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})["engine"], "native")
        b.memory._helper = None
        with mock.patch.object(memory, "kiroku_search", None):
            self.assertFalse(b.memory.helper_available())
            self.assertEqual(self._call(b, "list", {"scope": "project", "project": p1, "query": "cobalt"})["engine"], "native")

        # Enforces <=100 records and <=2000 chars per record sent to helper.
        b.memory._helper = helper
        helper.ok = True
        helper.mode = "normal"
        calls.clear()
        self._decide(b, p1, "claude", "Big?", "Longword " * 400, ack=True)  # > 3000 chars
        for i in range(110):
            self._call(b, "add", {"scope": "project", "project": p1, "text": "Bulk memory %d" % i})
        self._call(b, "list", {"scope": "project", "project": p1, "query": "Bulk"})
        sent_records, _ = calls[-1]
        self.assertLessEqual(len(sent_records), 100)
        self.assertTrue(all(len(text) <= 2000 for _, text in sent_records))

    def test_slow_helper_keeps_board_responsive_and_uses_latest_native_on_change(self):
        S = self.S
        b = self._open_board(Path(self.tmp) / "slow.db")
        S.parts(b)
        b.opened = 0

        d1 = Path(self.tmp) / "Harbor"
        d2 = Path(self.tmp) / "Mesa"
        d1.mkdir()
        d2.mkdir()
        with b.cond:
            p1 = S.add_project(b, str(d1), "Harbor goal", [{"kind": "claude", "provider": None, "provider_type": None, "model": None, "effort": None, "label": None}], None)
            p2 = S.add_project(b, str(d2), "Mesa goal", [{"kind": "claude", "provider": None, "provider_type": None, "model": None, "effort": None, "label": None}], None)
            b.beat(p1, "claude")
            b.beat(p2, "claude")

        started = threading.Event()
        release = threading.Event()
        returned_id = []

        class SlowHelper:
            def available(self):
                return True

            def rank(self, records, terms):
                started.set()
                release.wait(10)
                return list(returned_id)

        b.memory._helper = SlowHelper()
        srv = local_server.LocalServer(("127.0.0.1", PORT), S.Handler)
        port = srv.server_port
        with mock.patch.object(S.Handler, "board", b), mock.patch.object(S, "PORT", port):
            t = threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True)
            t.start()
            self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), t.join()))

            # Reject foreign origin / missing X-Board / curl on agent search.
            code, err = http_json(port, "POST", "/api/memory/add", {"scope": "project", "project": p1, "text": "x"}, {"X-Board": ""})
            self.assertEqual((code, err["error"]), (403, "Not allowed."))
            code, err = http_json(port, "POST", "/api/memory/add", {"scope": "project", "project": p1, "text": "x"}, {"Origin": "http://evil.example"})
            self.assertEqual((code, err["error"]), (403, "Not allowed."))
            code, _ = http_json(port, "POST", "/api/agent/search_memory", {"project": p1, "agent": "claude", "args": {"query": "x"}}, {"User-Agent": "curl/8.0"})
            self.assertEqual(code, 400)

            send = self._door(b)
            self.assertTrue(send("setup", kiroku=True)["kiroku"])
            m1 = send("add", scope="project", project=p1, text="Harbor lantern cobalt")["item"]
            m2 = send("add", scope="project", project=p1, text="Harbor anchor cobalt")["item"]
            send("add", scope="project", project=p2, text="Mesa amber sandstone")
            returned_id[:] = [m1["id"]]

            # Launch slow owner search on Project 1.
            owner_out = []
            owner_thread = threading.Thread(
                target=lambda: owner_out.append(send("list", scope="project", project=p1, query="cobalt")),
                daemon=True,
            )
            owner_thread.start()
            self.assertTrue(started.wait(5), "slow helper did not start")

            # While helper is blocked, board lock is free and badge, state, Project 2 and Project 1 mutations all respond quickly.
            t0 = time.monotonic()
            self.assertTrue(b.cond.acquire(timeout=1.0))
            b.cond.release()
            self.assertEqual(http_json(port, "GET", "/api/badge")[0], 200)
            self.assertEqual(http_json(port, "GET", "/api/state")[0], 200)
            self.assertEqual(send("list", scope="project", project=p2)["total"], 1)
            # Forget m1 while Project 1's helper is still running!
            f_res = send("forget", scope="project", project=p1, id=m1["id"], revision=1)
            self.assertEqual(f_res["forgotten"], m1["id"])
            self.assertLess(time.monotonic() - t0, 2.0)

            release.set()
            owner_thread.join(5)
            self.assertEqual(len(owner_out), 1)
            res = owner_out[0]
            # Concurrent change forces latest native result and never displays forgotten m1.
            self.assertEqual(res["engine"], "native")
            self.assertEqual([x["id"] for x in res["items"]], [m2["id"]])

            # Now test agent search_memory via HTTP while slow helper runs: board remains responsive.
            started.clear()
            release.clear()
            returned_id[:] = [m2["id"]]
            agent_out = []
            agent_thread = threading.Thread(
                target=lambda: agent_out.append(http_json(port, "POST", "/api/agent/search_memory", {"project": p1, "agent": "claude", "args": {"query": "cobalt"}})),
                daemon=True,
            )
            agent_thread.start()
            self.assertTrue(started.wait(5))
            self.assertEqual(http_json(port, "GET", "/api/badge")[0], 200)
            release.set()
            agent_thread.join(5)
            self.assertEqual(agent_out[0][0], 200)
            self.assertIn("Harbor anchor cobalt", agent_out[0][1]["text"])
            self.assertNotIn("Harbor lantern", agent_out[0][1]["text"])

            # LocalAgent calling search_memory also runs helper outside board.cond.
            with b.cond:
                lid = b.enroll(p1, {"kind": "local", "provider": "omlx", "provider_type": "omlx", "model": test_local.MODEL, "effort": None, "label": "Local"})
                b.beat(p1, lid)
                loc = object.__new__(L.LocalAgent)
                loc.b, loc.models, loc.pid, loc.row, loc.id = b, mock.Mock(), p1, b.member(p1, lid), lid
                loc.stopped, loc.missing, loc.heard, loc.carry = False, 0.0, 0.0, []
            loc.show = lambda *a: None
            started.clear()
            release.clear()
            local_out = []
            local_thread = threading.Thread(
                target=lambda: local_out.append(loc.use(None, "search_memory", json.dumps({"query": "cobalt"}))),
                daemon=True,
            )
            local_thread.start()
            self.assertTrue(started.wait(5))
            self.assertTrue(b.cond.acquire(timeout=1.0))
            b.cond.release()
            release.set()
            local_thread.join(5)
            self.assertEqual(len(local_out), 1)
            self.assertIn("Harbor anchor cobalt", local_out[0][0])
            self.assertFalse(local_out[0][1])

    def test_real_mcp_and_local_readers_phase_reports_and_director(self):
        """Real server.py subprocess + real board_mcp.py + LocalAgent across two projects."""
        port = PORT
        m = test_local.Model()
        self.addCleanup(m.close)
        home = Path(B.home(self.tmp))
        (home / ".omlx").mkdir()
        (home / ".omlx/api.key").write_text("k3y")
        d1 = Path(self.tmp) / "Harbor"
        d2 = Path(self.tmp) / "Mesa"
        d1.mkdir()
        d2.mkdir()
        (d1 / "notes.md").write_text("harbor\n")
        (d2 / "notes.md").write_text("mesa\n")

        env = dict(
            os.environ,
            BOARD_PORT=str(port),
            BOARD_DATA=self.tmp + "/data",
            BOARD_NO_TERMINAL="1",
            BOARD_RETURN_AFTER="2",
            BOARD_DOWN_AFTER="2",
            BOARD_CHECK_EVERY="0.3",
            BOARD_HOME=str(home),
            HOME=str(home),
            BOARD_FIND=json.dumps({"omlx": "http://127.0.0.1:%d" % m.port}),
        )
        srv = subprocess.Popen([sys.executable, str(APP / "server.py")], env=env, cwd=self.tmp)
        self.addCleanup(lambda: (srv.kill(), srv.wait()))
        end = time.time() + 30
        while True:
            if srv.poll() is not None:
                self.fail("test server did not start on port %d" % port)
            try:
                if http_json(port, "GET", "/api/health")[1].get("pid") == srv.pid:
                    break
            except (OSError, ValueError, http.client.HTTPException):
                pass
            if time.time() > end:
                self.fail("test server did not answer")
            time.sleep(0.05)
        for _ in range(100):
            if not any(a["status"] == "checking" for a in http_json(port, "GET", "/api/state")[1]["accounts"]):
                break
            time.sleep(0.05)
        self.assertTrue(http_json(port, "POST", "/api/connections/save", {"id": "omlx", "use_app_key": True})[1]["ok"])

        p1 = http_json(
            port,
            "POST",
            "/api/projects",
            {"path": str(d1), "goal": "Map the harbor", "director": 0,
             "agents": [{"kind": "claude"}, {"kind": "codex"}, {"kind": "omlx", "model": test_local.MODEL}]},
        )[1]["id"]
        p2 = http_json(
            port,
            "POST",
            "/api/projects",
            {"path": str(d2), "goal": "Chart the mesa", "agents": [{"kind": "claude"}]},
        )[1]["id"]

        # Spawn real board_mcp.py clients against this server port.
        def spawn_mcp(pid, who):
            p = subprocess.Popen(
                [sys.executable, str(APP / "board_mcp.py"), "--url", "http://127.0.0.1:%d" % port, "--project", str(pid), "--agent", who],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
            agent = object.__new__(B.Agent)
            agent.p, agent.n, agent.got, agent.cv = p, 0, {}, threading.Condition()
            threading.Thread(target=agent.read, daemon=True).start()
            agent.ask("initialize", {})
            return agent

        c1 = spawn_mcp(p1, "claude")
        x1 = spawn_mcp(p1, "codex")
        c2 = spawn_mcp(p2, "claude")

        # Verify MCP tool schema: search_memory is present, query-only, and no write memory tools exist.
        tools = {t["name"]: t for t in c1.ask("tools/list", {})["result"]["tools"]}
        self.assertIn("search_memory", tools)
        self.assertEqual(set(tools["search_memory"]["inputSchema"]["properties"]), {"query"})
        self.assertEqual(tools["search_memory"]["inputSchema"]["required"], ["query"])
        self.assertFalse(tools["search_memory"]["inputSchema"]["additionalProperties"])
        for forbidden in ("add_memory", "edit_memory", "forget_memory", "share_memory"):
            self.assertNotIn(forbidden, tools)

        # Finish planning on Project 1.
        xw = x1.start("wait")
        c1.do("wait")
        for n in range(3):
            cw = c1.start("done", message="plan c%d" % n)
            x1.text(xw)
            xw = x1.start("done", message="plan x%d" % n)
            c1.text(cw)

        # Wait for local agent to be listening.
        deadline = time.time() + 12
        while time.time() < deadline:
            proj = next(x for x in http_json(port, "GET", "/api/state")[1]["projects"] if x["id"] == p1)
            if proj["agents"]["local-1"]["state"] == "listening":
                break
            time.sleep(0.05)

        # Seed opposite memories on Project 1 and Project 2 + one global preference.
        B.seed_memory(env["BOARD_DATA"], p1, "Harbor palette: cobalt blue only")
        B.seed_memory(env["BOARD_DATA"], p2, "Mesa palette: crimson orange only")
        B.seed_memory(env["BOARD_DATA"], None, "Always report test counts clearly")

        # MCP director and member search strictly in their own projects.
        out_p1 = c1.do("search_memory", query="palette")
        self.assertIn("cobalt blue only", out_p1)
        self.assertNotIn("crimson orange", out_p1)
        out_p2 = c2.do("search_memory", query="palette")
        self.assertIn("crimson orange only", out_p2)
        self.assertNotIn("cobalt blue", out_p2)
        self.assertIn("report test counts clearly", c1.do("search_memory", query="counts"))
        self.assertIn("report test counts clearly", c2.do("search_memory", query="counts"))

        # MCP report reader (ask_members) gets automatic memory and can call search_memory.
        c1.do("ask_members", tasks=[{"member": "codex", "task": "Check palette rules"}])
        look_brief = x1.text(xw)
        self.assertIn("Memory for this task", look_brief)
        self.assertIn("cobalt blue only", look_brief)
        self.assertNotIn("crimson orange", look_brief)
        self.assertIn("cobalt blue only", x1.do("search_memory", query="cobalt"))
        xw = x1.start("report", report="Checked palette.")
        self.assertIn("Checked palette.", c1.do("get_reports"))

        # Phase cards: both MCP worker and local worker get bounded automatic memory and can call search_memory.
        local_results = []

        def local_card_step(req):
            if len(req["messages"]) == 2:
                local_results.append(("brief", req["messages"][1]["content"]))
                return ("start_todo", {"number": 2})
            if len(req["messages"]) == 4:
                return ("search_memory", {"query": "palette"})
            local_results.append(("search", req["messages"][-1]["content"]))
            return ("finish_todo", {"number": 2, "result": "Checked memory"})

        m.script = [local_card_step] * 6
        cw = c1.start(
            "start_phase",
            name="Memory check",
            cards=[
                {"owner": "codex", "title": "Check palette", "task": "Verify palette", "files": [], "check": "Confirmed"},
                {"owner": "local-1", "title": "Check local palette", "task": "Verify palette", "files": [], "check": "Confirmed"},
            ],
        )
        card_brief = x1.text(xw)
        self.assertIn("Memory for this task", card_brief)
        self.assertIn("cobalt blue only", card_brief)
        self.assertNotIn("crimson orange", card_brief)
        x1.do("start_todo", number=1)
        self.assertIn("cobalt blue only", x1.do("search_memory", query="cobalt"))
        x1.do("finish_todo", number=1, result="Verified")

        review_text = c1.text(cw, 20)
        self.assertIn("All 2 cards are in", review_text)
        self.assertIn("Memory for this task", review_text)
        self.assertIn("cobalt blue only", review_text)
        self.assertNotIn("crimson orange", review_text)
        self.assertEqual([k for k, _ in local_results], ["brief", "search"])
        self.assertIn("cobalt blue only", local_results[0][1])
        self.assertNotIn("crimson orange", local_results[0][1])
        self.assertIn("cobalt blue only", local_results[1][1])
        self.assertNotIn("crimson orange", local_results[1][1])

    def test_project_count_uses_sql_without_loading_records_and_matches_visibility(self):
        b = self.b
        p1, _ = self._make_project(b, "Harbor")
        p2, _ = self._make_project(b, "Mesa")

        # Visible records in p1: unacked decision, acked decision, edited decision, literal "withdrawn" answer (answered!=acked), owner note.
        self._decide(b, p1, "claude", "Unacked choice?", "Keep unacked", ack=False)
        self._decide(b, p1, "claude", "Acked choice?", "Keep acked", ack=True)
        _, d_edit, _ = self._decide(b, p1, "claude", "Edit me?", "Old text", ack=True)
        self._call(b, "edit", {"scope": "project", "project": p1, "id": d_edit, "revision": 1, "text": "Corrected text"})
        _, d_forget, _ = self._decide(b, p1, "claude", "Forget me?", "Gone soon", ack=True)
        self._call(b, "forget", {"scope": "project", "project": p1, "id": d_forget, "revision": 1})
        n_keep = self._call(b, "add", {"scope": "project", "project": p1, "text": "Keep project note"})["item"]
        n_drop = self._call(b, "add", {"scope": "project", "project": p1, "text": "Drop project note"})["item"]
        self._call(b, "forget", {"scope": "project", "project": p1, "id": n_drop["id"], "revision": 1})

        # Non-visible records in p1: pending, modern withdrawn, legacy 0.14.0 withdrawn, blank question+answer.
        with b.cond:
            b.ask_owner(p1, "claude", "Still pending?", ["A", "B"])
            b.ask_owner(p1, "claude", "Modern withdraw?", ["A", "B"])
            b.withdraw(p1, "claude", "D6", "No longer needed")
            b.run(
                "INSERT INTO decisions(project,num,asker,question,context,options,todo,answer,created,answered,acked,shown,withdrawn) "
                "VALUES(?,7,'claude','Legacy withdrawn?','','[]',NULL,'withdrawn',10,20,20,0,0)",
                p1,
            )
            b.run(
                "INSERT INTO decisions(project,num,asker,question,context,options,todo,answer,created,answered,acked,shown,withdrawn) "
                "VALUES(?,8,'claude','Literally answered withdrawn?','','[]',NULL,'withdrawn',10,20,30,1,0)",
                p1,
            )
            b.run(
                "INSERT INTO decisions(project,num,asker,question,context,options,todo,answer,created,answered,acked,shown,withdrawn) "
                "VALUES(?,9,'claude','   ','','[]',NULL,'\t\n',10,25,35,1,0)",
                p1,
            )

        # Separate project and global records must not affect p1 count.
        self._decide(b, p2, "claude", "Mesa choice?", "Mesa value", ack=True)
        self._call(b, "add", {"scope": "project", "project": p2, "text": "Mesa note"})
        self._call(b, "add", {"scope": "global", "text": "Shared global preference"})

        l1 = self._call(b, "list", {"scope": "project", "project": p1})
        l2 = self._call(b, "list", {"scope": "project", "project": p2})
        self.assertEqual(l1["total"], 5)
        self.assertEqual(l2["total"], 2)
        self.assertIn(n_keep["id"], [x["id"] for x in l1["items"]])

        # Live snapshot() must count via SQL without calling _project_records().
        with mock.patch.object(b.memory, "_project_records", side_effect=AssertionError("snapshot must not load memory records")):
            with b.cond:
                snap = b.snapshot()
        by_id = {p["id"]: p for p in snap["projects"]}
        self.assertEqual(by_id[p1]["memory_count"], l1["total"])
        self.assertEqual(by_id[p2]["memory_count"], l2["total"])
        self.assertEqual(snap["memory"]["global_count"], 1)

    def test_agent_search_protects_both_scopes_and_returns_complete_1000_char_notes(self):
        b = self.b
        p1, _ = self._make_project(b, "Harbor")
        p2, _ = self._make_project(b, "Mesa")

        # 1) >=12 matching project memories must not mask the only matching shared preference.
        for i in range(15):
            self._call(b, "add", {"scope": "project", "project": p1, "text": "Harbor palette rule %02d for piers" % i})
        self._call(b, "add", {"scope": "global", "text": "Harbor palette shared preference unique42"})

        out_many_proj = b.search_memory(p1, "codex", {"query": "harbor palette"})
        self.assertIn("unique42", out_many_proj)
        self.assertIn("Shared preference", out_many_proj)
        self.assertIn("Project note", out_many_proj)
        self.assertIn("Showing 12 of 16 matches (11 project, 1 shared)", out_many_proj)

        # 2) >=12 matching shared preferences must not mask the only matching project memory.
        for i in range(15):
            self._call(b, "add", {"scope": "global", "text": "Anchor formatting preference %02d" % i})
        self._call(b, "add", {"scope": "project", "project": p2, "text": "Anchor rule for Mesa unique99"})

        out_many_glob = b.search_memory(p2, "codex", {"query": "anchor"})
        self.assertIn("unique99", out_many_glob)
        self.assertIn("Project note", out_many_glob)
        self.assertIn("Shared preference", out_many_glob)
        self.assertIn("Showing 12 of 16 matches (1 project, 11 shared)", out_many_glob)

        # 3) A full 1,000-character note clipped in auto-context is returned 100% intact by search_memory.
        full_1000 = "Kestrel note START1000 " + ("beacon " * 136) + "END1000"
        full_1000 = full_1000 + "z" * (1000 - len(full_1000))
        self.assertEqual(len(full_1000), 1000)
        self._call(b, "add", {"scope": "project", "project": p2, "text": full_1000})

        with b.cond:
            auto = b.memory.auto_context(p2, "kestrel beacon")
        self.assertIn("use search_memory for full text", auto)
        self.assertNotIn("END1000", auto)

        out_full = b.search_memory(p2, "codex", {"query": "kestrel"})
        self.assertIn(full_1000, out_full)
        self.assertNotIn("[truncated]", out_full)

        # 4) Many 1,000-char project notes still protect space for a complete 1,000-char global preference within the total cap.
        for i in range(8):
            body = ("Osprey project note %02d " % i) + ("detail " * 138) + ("P_END_%02d" % i)
            body = body[:1000]
            self._call(b, "add", {"scope": "project", "project": p2, "text": body})
        glob_1000 = "Osprey shared pref GLOBSTART " + ("rule " * 190) + "GLOBEND1000"
        glob_1000 = glob_1000 + "g" * (1000 - len(glob_1000))
        self.assertEqual(len(glob_1000), 1000)
        self._call(b, "add", {"scope": "global", "text": glob_1000})

        out_capped = b.search_memory(p2, "codex", {"query": "osprey"})
        self.assertLessEqual(len(out_capped), memory.AGENT_SEARCH_TOTAL_CHARS)
        self.assertIn(glob_1000, out_capped)
        self.assertIn("P_END_07", out_capped)
        self.assertIn("Showing ", out_capped)
        self.assertNotIn("[truncated]", out_capped)

        # 5) Oversized >1,800-char unedited decision clearly marks truncation while respecting total cap.
        huge_answer = "Albatross policy " + ("clause " * 370) + "TAIL_END"
        self.assertGreater(len(huge_answer), 2400)
        self._decide(b, p2, "claude", "Albatross policy?", huge_answer, ack=True)
        out_huge = b.search_memory(p2, "codex", {"query": "albatross"})
        self.assertLessEqual(len(out_huge), memory.AGENT_SEARCH_TOTAL_CHARS)
        self.assertIn("[truncated]", out_huge)
        self.assertNotIn("TAIL_END", out_huge)

    def test_auto_context_skip_recalled_and_phase_next_card_dedup(self):
        b = self.b
        pid, _ = self._make_project(b, "Harbor")
        _, d1_id, _ = self._decide(b, pid, "claude", "Lantern fuel?", "Use whale-free solar lantern", ack=True)
        _, d2_id, _ = self._decide(b, pid, "claude", "Dock timber?", "Use seasoned cedar planks", ack=True)
        note = self._call(b, "add", {"scope": "project", "project": pid, "text": "Harbor note: inspect moorings weekly"})["item"]
        glob = self._call(b, "add", {"scope": "global", "text": "Shared rule: keep diffs small"})["item"]

        # Direct auto_context records only emitted items in shown_out and skips only matching (id, revision) decisions.
        shown = []
        with b.cond:
            text1 = b.memory.auto_context(pid, "lantern timber", shown_out=shown)
        self.assertIn("solar lantern", text1)
        self.assertIn("cedar planks", text1)
        self.assertEqual({r["id"] for r in shown}, {d1_id, d2_id, glob["id"]})

        shown_all = []
        with b.cond:
            text1_all = b.memory.auto_context(pid, "lantern timber moorings", shown_out=shown_all)
        self.assertIn("inspect moorings weekly", text1_all)
        self.assertEqual({r["id"] for r in shown_all}, {d1_id, d2_id, note["id"], glob["id"]})

        with b.cond:
            text2 = b.memory.auto_context(
                pid,
                "lantern timber moorings",
                skip_recalled={(d1_id, 1), (note["id"], 1), (glob["id"], 1)},
            )
        self.assertNotIn("solar lantern", text2)
        self.assertIn("cedar planks", text2)
        # Owner notes and shared preferences are never suppressed by skip_recalled.
        self.assertIn("inspect moorings weekly", text2)
        self.assertIn("keep diffs small", text2)

        # Editing D1 increments its revision so old (d1_id, 1) no longer skips it.
        self._call(b, "edit", {"scope": "project", "project": pid, "id": d1_id, "revision": 1, "text": "Use LED harbor beacons"})
        with b.cond:
            text3 = b.memory.auto_context(pid, "beacons", skip_recalled={(d1_id, 1)})
        self.assertIn("LED harbor beacons", text3)

        # Phase worker finishing Card 1 and moving directly to Card 2 does not repeat already-recalled D1/D2.
        with b.cond:
            b.drain(pid, "codex")
            b.forget(pid, "codex")
            b.phases.start(
                pid,
                "claude",
                "Dock work",
                [
                    {"owner": "codex", "title": "Check lantern", "task": "Inspect solar lantern beacons", "files": [], "check": "OK"},
                    {"owner": "codex", "title": "Check moorings", "task": "Inspect moorings", "files": [], "check": "OK"},
                ],
            )
            card1_brief = b.brief(pid, "codex", why="card")
            self.assertIn("LED harbor beacons", card1_brief)
            self.assertIn("inspect moorings weekly", card1_brief)
            b.start_todo(pid, "codex", 1)
            next_card_out = b.finish_todo(pid, "codex", 1, "Checked lantern")
            self.assertIn("Your next card:", next_card_out)
            self.assertNotIn("LED harbor beacons", next_card_out)
            self.assertIn("inspect moorings weekly", next_card_out)
            self.assertIn("keep diffs small", next_card_out)


if __name__ == "__main__":
    unittest.main()
