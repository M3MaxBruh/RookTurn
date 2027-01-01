"""Trusted working folders for Gemini: per-project storage, validation, launch isolation, native Door contract, and HTTP/agent denial."""
import json
import os
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
os.environ.setdefault("BOARD_TEST_PORT", "48410")
HERE = Path(__file__).resolve().parent
APP = Path(os.environ.get("BOARD_APP") or HERE.parent / "src")
sys.path[:0] = [str(HERE), str(APP)]
import approvals  # noqa: E402
import server as S  # noqa: E402
import test_board as B  # noqa: E402


def _make_board(tmp_root):
    """Create an isolated Board and synthetic home/data directories under tmp_root."""
    data_dir = Path(tmp_root) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    b = S.Board(data_dir / "board.db")
    b.opened = -1000
    return b, data_dir


def _add_proj(b, folder, *kinds, goal="Map the harbor"):
    choices = [{"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None} for k in kinds]
    with b.cond:
        pid = S.add_project(b, os.path.realpath(str(folder)), goal, choices, 0)
    return pid


def _extract_add_dirs(argv):
    out = []
    for i, arg in enumerate(argv):
        if arg == "--add-dir" and i + 1 < len(argv):
            out.append(argv[i + 1])
    return out


def _door_send(sock_path, expected_port, msg, wrong_once=False, via_nc=False):
    if via_nc:
        p = subprocess.Popen(["/usr/bin/nc", "-U", str(sock_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            line = p.stdout.readline()
            if not line:
                return None
            hello = json.loads(line)
            if hello.get("port") != expected_port:
                return None
            payload = dict(msg, once="wrong-once" if wrong_once else hello["once"])
            p.stdin.write(json.dumps(payload) + "\n")
            p.stdin.flush()
            out = p.stdout.readline()
            return json.loads(out) if out else None
        except (OSError, ValueError):
            return None
        finally:
            try:
                p.kill()
                p.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass
            for fh in (p.stdin, p.stdout):
                try:
                    fh.close()
                except OSError:
                    pass
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(5)
    try:
        s.connect(str(sock_path))
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(4096)
            if not chunk:
                return None
            buf += chunk
        hello = json.loads(buf.split(b"\n", 1)[0])
        if hello.get("port") != expected_port:
            return None
        payload = dict(msg, once="wrong-once" if wrong_once else hello["once"])
        s.sendall(json.dumps(payload).encode() + b"\n")
        reply = b""
        while b"\n" not in reply:
            chunk = s.recv(4096)
            if not chunk:
                return None
            reply += chunk
        return json.loads(reply.split(b"\n", 1)[0])
    except OSError:
        return None
    finally:
        s.close()


class Workspaces(unittest.TestCase):
    def test_two_projects_isolation_and_cross_project_denial(self):
        with tempfile.TemporaryDirectory(prefix="ws-two-") as tmp:
            p1_dir, p2_dir = Path(tmp) / "Proj One", Path(tmp) / "Proj Two"
            extra_a, extra_b = Path(tmp) / "Extra A", Path(tmp) / "Extra B"
            for d in (p1_dir, p2_dir, extra_a, extra_b):
                d.mkdir()
            b, data_dir = _make_board(tmp)
            with mock.patch.object(S, "DATA", data_dir):
                pid1 = _add_proj(b, p1_dir, "gemini")
                pid2 = _add_proj(b, p2_dir, "gemini")

                r1 = b.workspace_order({"workspace": "add", "project": pid1, "path": str(extra_a)})
                r2 = b.workspace_order({"workspace": "add", "project": pid2, "path": str(extra_b)})
                self.assertEqual(r1, {"project": pid1, "ok": True, "error": "", "cancelled": False})
                self.assertEqual(r2, {"project": pid2, "ok": True, "error": "", "cancelled": False})

                real_a, real_b = os.path.realpath(str(extra_a)), os.path.realpath(str(extra_b))
                with b.cond:
                    snap = {p["id"]: p for p in b.snapshot()["projects"]}
                self.assertEqual(snap[pid1]["gemini_folders"], [real_a])
                self.assertEqual(snap[pid2]["gemini_folders"], [real_b])

                # Cross-project removal must fail and leave Project 1 intact.
                bad = b.workspace_order({"workspace": "remove", "project": pid2, "path": real_a})
                self.assertFalse(bad["ok"])
                self.assertEqual(bad["project"], pid2)
                with b.cond:
                    self.assertEqual(b.gemini_folders(pid1), [real_a])
                    self.assertEqual(b.gemini_folders(pid2), [real_b])

                # Launch scripts for each project receive only their own project's folder.
                with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                    S.launch(b, b.project(pid1), ["gemini"], S.DEFAULT_CONFIG)
                    S.launch(b, b.project(pid2), ["gemini"], S.DEFAULT_CONFIG)
                s1 = (data_dir / "launch" / ("%d-gemini.command" % pid1)).read_text(encoding="utf-8")
                s2 = (data_dir / "launch" / ("%d-gemini.command" % pid2)).read_text(encoding="utf-8")
                self.assertIn(shlex.quote(real_a), s1)
                self.assertNotIn(real_b, s1)
                self.assertIn(shlex.quote(real_b), s2)
                self.assertNotIn(real_a, s2)
            b.db.close()

    def test_persistence_and_schema_upgrade(self):
        with tempfile.TemporaryDirectory(prefix="ws-persist-") as tmp:
            proj = Path(tmp) / "Proj"
            extra = Path(tmp) / "Shared Assets"
            proj.mkdir()
            extra.mkdir()
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            db_path = data_dir / "board.db"

            # Simulate an older board database without the gemini_folders table.
            con = sqlite3.connect(str(db_path))
            con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
            con.commit()
            con.close()

            with mock.patch.object(S, "DATA", data_dir):
                b1 = S.Board(db_path)
                pid = _add_proj(b1, proj, "gemini")
                res = b1.workspace_order({"workspace": "add", "project": pid, "path": str(extra)})
                self.assertTrue(res["ok"])
                real_extra = os.path.realpath(str(extra))
                b1.db.close()

                # Re-open fresh Board instance: saved path and (dev, ino) must persist.
                b2 = S.Board(db_path)
                with b2.cond:
                    rows = b2.gemini_folder_rows(pid)
                    snap = b2.snapshot()["projects"][0]
                self.assertEqual(snap["gemini_folders"], [real_extra])
                st = os.lstat(real_extra)
                self.assertEqual((rows[0]["path"], rows[0]["dev"], rows[0]["ino"]), (real_extra, st.st_dev, st.st_ino))
                b2.db.close()

    def test_launch_plan_and_script_fresh_vs_resume_model_board_args_and_spaces(self):
        with tempfile.TemporaryDirectory(prefix="ws-plan-") as tmp:
            proj = Path(tmp) / "Main App"
            extra1 = Path(tmp) / "Trusted Lib (Shared)"
            extra2 = Path(tmp) / "Second Folder With Spaces"
            for d in (proj, extra1, extra2):
                d.mkdir()
            b, data_dir = _make_board(tmp)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini", "claude", "codex", "grok")
                with b.cond:
                    b.run("UPDATE agents SET model=?, effort=? WHERE project=? AND id='gemini'", "gemini-neon", "xhigh", pid)
                r1 = b.workspace_order({"workspace": "add", "project": pid, "path": str(extra1)})
                r2 = b.workspace_order({"workspace": "add", "project": pid, "path": str(extra2)})
                self.assertTrue(r1["ok"] and r2["ok"])
                real1, real2 = os.path.realpath(str(extra1)), os.path.realpath(str(extra2))

                cfg = dict(S.DEFAULT_CONFIG, gemini_args=["--custom-flag", "val"])
                resume_id = "11111111-2222-3333-4444-555555555555"
                with b.cond:
                    p = b.project(pid)
                    gem = b.member(pid, "gemini")
                    claude = b.member(pid, "claude")
                    codex = b.member(pid, "codex")
                    grok = b.member(pid, "grok")

                # Baseline with no extra dirs: identical single --add-dir.
                base_argv, _, _ = S.launch_plan(p, gem, ["Claude"], cfg, owner="Owner", extra_dirs=())
                board_dir = str(data_dir / "launch" / ("%d-gemini" % pid))
                self.assertEqual(_extract_add_dirs(base_argv), [board_dir])

                # Fresh and resumed Gemini launch both include repeated --add-dir with preserved args.
                for resume in ("", resume_id):
                    argv, env, files = S.launch_plan(p, gem, ["Claude"], cfg, owner="Owner", resume=resume, extra_dirs=(real1, real2))
                    self.assertEqual(env, {})
                    self.assertEqual(_extract_add_dirs(argv), [board_dir, real1, real2])
                    self.assertEqual(argv[0], "agy")
                    self.assertIn("--no-server", argv)
                    s_idx = argv.index("--settings")
                    rules = json.loads(argv[s_idx + 1])
                    self.assertEqual(rules, {"useG1Credits": False, "notifications": True, "permissions": {"allow": ["mcp(board/*)"]}})
                    self.assertIn("--custom-flag", argv)
                    self.assertIn("val", argv)
                    m_idx = argv.index("--model")
                    self.assertEqual(argv[m_idx + 1], "gemini-neon-xhigh")
                    if resume:
                        c_idx = argv.index("--conversation")
                        self.assertEqual(argv[c_idx + 1], resume_id)
                    else:
                        self.assertNotIn("--conversation", argv)
                    # Trusted folder paths must NEVER leak into the prompt.
                    i_idx = argv.index("-i")
                    prompt = argv[i_idx + 1]
                    self.assertNotIn(real1, prompt)
                    self.assertNotIn(real2, prompt)
                    self.assertNotIn("Trusted Lib", prompt)
                    self.assertIn(data_dir / "launch" / ("%d-gemini" % pid) / ".agents/mcp_config.json", files)

                # Non-Gemini agents never get extra --add-dir arguments.
                for other in (claude, codex, grok):
                    o_argv, _, _ = S.launch_plan(p, other, ["Gemini"], cfg, owner="Owner", extra_dirs=(real1, real2))
                    self.assertNotIn("--add-dir", o_argv)
                    self.assertNotIn(real1, " ".join(o_argv))
                    self.assertNotIn(real2, " ".join(o_argv))

                # write_script shell-quotes paths with spaces cleanly in both resumed and fresh lines.
                script_file = S.write_script(p, gem, ["Claude"], cfg, "Owner", False, None, resume_id, extra_dirs=(real1, real2))
                text = script_file.read_text(encoding="utf-8")
                self.assertEqual(text.count("--add-dir " + shlex.quote(real1)), 2)
                self.assertEqual(text.count("--add-dir " + shlex.quote(real2)), 2)
                self.assertEqual(text.count("--add-dir " + shlex.quote(board_dir)), 2)
                # Ensure no paths leaked into board messages or web activity.
                with b.cond:
                    msgs = json.dumps(b.snapshot()["projects"][0]["messages"])
                    self.assertNotIn(real1, msgs)
                    self.assertNotIn(real2, msgs)
                    self.assertNotIn("web_activity", b.snapshot()["projects"][0])
            b.db.close()

    def test_missing_replaced_symlink_file_unreadable_skipped_and_warns_owner(self):
        with tempfile.TemporaryDirectory(prefix="ws-tamper-") as tmp:
            proj = Path(tmp) / "Proj"
            good_dir = Path(tmp) / "Good Dir"
            missing_dir = Path(tmp) / "Will Vanish"
            replaced_dir = Path(tmp) / "Will Replace"
            retarget_dir = Path(tmp) / "Will Symlink"
            retarget_other = Path(tmp) / "Other Target"
            to_file_dir = Path(tmp) / "Will Become File"
            unreadable_dir = Path(tmp) / "Will Lock"
            via_link_target = Path(tmp) / "Canonical Target"
            via_link = Path(tmp) / "Added Via Symlink"
            for d in (proj, good_dir, missing_dir, replaced_dir, retarget_dir, retarget_other, to_file_dir, unreadable_dir, via_link_target):
                d.mkdir()
            os.symlink(via_link_target, via_link)

            b, data_dir = _make_board(tmp)
            notices = []
            with mock.patch.object(S, "DATA", data_dir), mock.patch.object(S, "notify", lambda t, body, pid=None: notices.append((t, body, pid))):
                pid = _add_proj(b, proj, "gemini")
                for d in (good_dir, missing_dir, replaced_dir, retarget_dir, to_file_dir, unreadable_dir, via_link):
                    self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(d)})["ok"], str(d))

                real_good = os.path.realpath(str(good_dir))
                real_canonical = os.path.realpath(str(via_link_target))
                # Adding via symlink stored canonical target, not the symlink itself.
                with b.cond:
                    saved = b.gemini_folders(pid)
                self.assertIn(real_canonical, saved)
                self.assertNotIn(str(via_link), saved)

                # Retargeting the original symlink does NOT redirect the saved canonical target.
                via_link.unlink()
                os.symlink(retarget_other, via_link)

                # Tamper with five folders before launch:
                # 1. missing
                missing_dir.rmdir()
                # 2. replaced with brand-new directory at same path (different inode!)
                replaced_dir.rmdir()
                replaced_dir.mkdir()
                # 3. replaced with symlink to another valid directory
                retarget_dir.rmdir()
                os.symlink(retarget_other, retarget_dir)
                # 4. replaced with regular file
                to_file_dir.rmdir()
                to_file_dir.write_text("not a dir", encoding="utf-8")
                # 5. unreadable directory
                os.chmod(unreadable_dir, 0o000)

                try:
                    with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                        S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)
                    script = (data_dir / "launch" / ("%d-gemini.command" % pid)).read_text(encoding="utf-8")
                    # Only the two intact verified folders appear in the launch script.
                    self.assertIn("--add-dir " + shlex.quote(real_good), script)
                    self.assertIn("--add-dir " + shlex.quote(real_canonical), script)
                    for bad in (missing_dir, replaced_dir, retarget_dir, retarget_other, to_file_dir, unreadable_dir):
                        self.assertNotIn(os.path.realpath(str(bad)), script)
                        self.assertNotIn(str(bad), script)

                    # Owner was warned in both system message and notification, with ZERO paths leaked!
                    self.assertEqual(len(notices), 1)
                    self.assertIn("5 trusted working folders", notices[0][1])
                    with b.cond:
                        msgs = b.snapshot()["projects"][0]["messages"]
                    warn_msgs = [m["body"] for m in msgs if "Skipped 5 trusted working folders" in m["body"]]
                    self.assertEqual(len(warn_msgs), 1)
                    all_owner_text = notices[0][0] + " " + notices[0][1] + " " + warn_msgs[0]
                    for name in ("Will Vanish", "Will Replace", "Will Symlink", "Will Become File", "Will Lock", "Good Dir", "Canonical Target"):
                        self.assertNotIn(name, all_owner_text)
                finally:
                    os.chmod(unreadable_dir, 0o700)
            b.db.close()

    def test_invalid_paths_duplicates_limits_and_bad_requests_rejected(self):
        with tempfile.TemporaryDirectory(prefix="ws-invalid-") as tmp:
            proj = Path(tmp) / "Proj"
            regular_file = Path(tmp) / "file.txt"
            extra = Path(tmp) / "Valid Extra"
            dup_link = Path(tmp) / "Dup Symlink"
            proj.mkdir()
            extra.mkdir()
            regular_file.write_text("hi", encoding="utf-8")
            os.symlink(extra, dup_link)

            b, data_dir = _make_board(tmp)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini")
                home_dir = str(Path.home())
                home_parent = str(Path(os.path.realpath(home_dir)).parent)

                invalid_paths = [
                    "",
                    None,
                    123,
                    "relative/folder",
                    "./local",
                    str(Path(tmp) / "does-not-exist"),
                    str(regular_file),
                    str(extra) + "\x00bad",
                    str(extra) + "\nbad",
                    str(extra) + "\ud800",
                    "/",
                    home_dir,
                    home_parent,
                    "/tmp",
                    "/var",
                    "/etc",
                    str(proj),
                    str(data_dir),
                    str(Path(tmp)),  # contains DATA!
                ]
                for bad in invalid_paths:
                    with self.subTest(bad_path=repr(bad)[:80]):
                        r = b.workspace_order({"workspace": "add", "project": pid, "path": bad})
                        self.assertFalse(r["ok"])
                        self.assertTrue(r["error"])

                # Valid add succeeds once, then direct duplicate and symlink duplicate are both refused.
                self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(extra)})["ok"])
                self.assertFalse(b.workspace_order({"workspace": "add", "project": pid, "path": str(extra)})["ok"])
                self.assertFalse(b.workspace_order({"workspace": "add", "project": pid, "path": str(dup_link)})["ok"])

                # Bad envelopes, bad project types, unknown actions, mixed approval/update keys all refused.
                for bad_req in (
                    "not-a-dict",
                    {"workspace": "add", "project": True, "path": str(extra)},
                    {"workspace": "add", "project": 0, "path": str(extra)},
                    {"workspace": "add", "project": -1, "path": str(extra)},
                    {"workspace": "add", "project": "1", "path": str(extra)},
                    {"workspace": "add", "project": 9999, "path": str(extra)},
                    {"workspace": "clear", "project": pid, "path": str(extra)},
                    {"workspace": "add", "project": pid, "path": str(extra), "update": "begin"},
                    {"workspace": "add", "project": pid, "path": str(extra), "answer": "allow"},
                    {"workspace": "add", "project": pid, "path": str(extra), "num": 1},
                    {"workspace": "add", "project": pid, "path": str(extra), "mark": "x"},
                ):
                    with self.subTest(bad_req=repr(bad_req)[:80]):
                        self.assertFalse(b.workspace_order(bad_req)["ok"])

                # Cap at MAX_GEMINI_FOLDERS.
                for i in range(S.MAX_GEMINI_FOLDERS - 1):
                    d = Path(tmp) / ("Cap %d" % i)
                    d.mkdir()
                    self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(d)})["ok"])
                overflow = Path(tmp) / "Overflow"
                overflow.mkdir()
                r_over = b.workspace_order({"workspace": "add", "project": pid, "path": str(overflow)})
                self.assertFalse(r_over["ok"])
                self.assertIn("at most", r_over["error"])
            b.db.close()

    def test_remove_existing_missing_and_running_unchanged(self):
        with tempfile.TemporaryDirectory(prefix="ws-remove-") as tmp:
            proj = Path(tmp) / "Proj"
            f1, f2 = Path(tmp) / "Folder One", Path(tmp) / "Folder Two"
            for d in (proj, f1, f2):
                d.mkdir()
            b, data_dir = _make_board(tmp)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini")
                with b.cond:
                    b.beat(pid, "gemini")
                    v0 = b.version
                    self.assertNotIn("gemini_folders", b.snapshot()["projects"][0])

                self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(f1)})["ok"])
                self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(f2)})["ok"])
                real1, real2 = os.path.realpath(str(f1)), os.path.realpath(str(f2))
                with b.cond:
                    self.assertGreater(b.version, v0)
                    self.assertEqual(b.snapshot()["projects"][0]["gemini_folders"], [real1, real2])
                    # Running Gemini is not disconnected or restarted when folders change.
                    self.assertTrue(b.connected(pid, "gemini"))

                # Remove f1 while it exists.
                self.assertTrue(b.workspace_order({"workspace": "remove", "project": pid, "path": real1})["ok"])
                # Remove f2 even AFTER deleting f2 from disk (stale cleanup must still succeed!).
                f2.rmdir()
                self.assertTrue(b.workspace_order({"workspace": "remove", "project": pid, "path": real2})["ok"])
                with b.cond:
                    self.assertNotIn("gemini_folders", b.snapshot()["projects"][0])
                    self.assertTrue(b.connected(pid, "gemini"))
                # Removing again fails cleanly.
                self.assertFalse(b.workspace_order({"workspace": "remove", "project": pid, "path": real2})["ok"])
            b.db.close()

    def test_disabled_when_empty_and_door_contract_callback(self):
        # Keep the Unix socket path short even when the runner nests TMPDIR.
        with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="ws-door-") as tmp:
            proj = Path(tmp) / "Proj"
            extra = Path(tmp) / "Extra"
            proj.mkdir()
            extra.mkdir()
            b, data_dir = _make_board(tmp)
            self.addCleanup(b.db.close)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini")
                # Disabled / empty: omitted from snapshot and zero extra --add-dir.
                with b.cond:
                    p = b.project(pid)
                    gem = b.member(pid, "gemini")
                    self.assertNotIn("gemini_folders", b.snapshot()["projects"][0])
                argv, _, _ = S.launch_plan(p, gem, [], S.DEFAULT_CONFIG)
                self.assertEqual(_extract_add_dirs(argv), [str(data_dir / "launch" / ("%d-gemini" % pid))])

                port = 48412
                sock_ok = Path(tmp) / "ok.sock"
                sock_off = Path(tmp) / "off.sock"
                sock_wrong_prog = Path(tmp) / "wrong.sock"
                answer_calls = []

                d_ok = approvals.Door(sock_ok, "/usr/bin/nc", port, lambda *a: (answer_calls.append(a) or True, ""), update=lambda d: {"ok": True}, workspaces=b.workspace_order)
                d_off = approvals.Door(sock_off, "/usr/bin/nc", port, lambda *a: (True, ""), update=lambda d: {"ok": True}, workspaces=None)
                d_wrong = approvals.Door(sock_wrong_prog, "/bin/sh", port, lambda *a: (True, ""), workspaces=b.workspace_order)
                for door in (d_ok, d_off, d_wrong):
                    threading.Thread(target=door.serve, daemon=True).start()
                    self.addCleanup(door.srv.close)

                # Valid peer (/usr/bin/nc) + once dispatches to b.workspace_order.
                r = _door_send(sock_ok, port, {"workspace": "add", "project": pid, "path": str(extra)}, via_nc=True)
                self.assertEqual(r, {"project": pid, "ok": True, "error": "", "cancelled": False})
                # Direct Python client (wrong peer program) is rejected even on sock_ok.
                self.assertIsNone(_door_send(sock_ok, port, {"workspace": "remove", "project": pid, "path": os.path.realpath(str(extra))}, via_nc=False))
                # Wrong once rejected.
                self.assertIsNone(_door_send(sock_ok, port, {"workspace": "remove", "project": pid, "path": os.path.realpath(str(extra))}, wrong_once=True, via_nc=True))
                # Mixed with approval or update keys rejected without calling answer().
                for mixed in (
                    {"workspace": "add", "project": pid, "path": str(extra), "update": "begin"},
                    {"workspace": "add", "project": pid, "path": str(extra), "answer": "allow", "num": 1},
                ):
                    mres = _door_send(sock_ok, port, mixed, via_nc=True)
                    self.assertTrue(mres is None or mres.get("ok") is False, mres)
                self.assertEqual(answer_calls, [])
                # Disabled Door (workspaces=None) rejects workspace commands.
                off_res = _door_send(sock_off, port, {"workspace": "remove", "project": pid, "path": os.path.realpath(str(extra))}, via_nc=True)
                self.assertTrue(off_res is None or off_res.get("ok") is False, off_res)
                # Unauthenticated peer program rejected.
                self.assertIsNone(_door_send(sock_wrong_prog, port, {"workspace": "remove", "project": pid, "path": os.path.realpath(str(extra))}, via_nc=True))
                # Valid remove over authenticated Door succeeds.
                r_rem = _door_send(sock_ok, port, {"workspace": "remove", "project": pid, "path": os.path.realpath(str(extra))}, via_nc=True)
                self.assertEqual(r_rem, {"project": pid, "ok": True, "error": "", "cancelled": False})

    def test_non_blocking_io_and_timeout_skips_unverified(self):
        with tempfile.TemporaryDirectory(prefix="ws-nonblock-") as tmp:
            proj = Path(tmp) / "Proj"
            extra = Path(tmp) / "Extra"
            proj.mkdir()
            extra.mkdir()
            b, data_dir = _make_board(tmp)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini")

                # 1. workspace_order("add") must not hold b.cond while running filesystem inspection.
                entered = threading.Event()
                release = threading.Event()
                orig_inspect = S._inspect_workspace

                def slow_inspect(path, proj_path):
                    entered.set()
                    release.wait(3.0)
                    return orig_inspect(path, proj_path)

                out = []
                with mock.patch.object(S, "_inspect_workspace", side_effect=slow_inspect):
                    th = threading.Thread(target=lambda: out.append(b.workspace_order({"workspace": "add", "project": pid, "path": str(extra)})))
                    th.start()
                    self.assertTrue(entered.wait(2.0))
                    # Another thread acquires b.cond immediately without blocking!
                    acquired = b.cond.acquire(timeout=0.5)
                    self.assertTrue(acquired)
                    if acquired:
                        b.cond.release()
                    release.set()
                    th.join(timeout=3.0)
                self.assertEqual(len(out), 1)
                self.assertTrue(out[0]["ok"])

                # 2. Launch verification releases b.cond while checking folders, and on timeout skips unverified folders safely.
                stalled = threading.Event()
                unblock = threading.Event()

                def slow_verify(row, proj_path):
                    stalled.set()
                    unblock.wait(3.0)
                    return True

                notices = []
                with mock.patch.object(S, "_verify_workspace_row", side_effect=slow_verify), \
                        mock.patch.object(S, "WORKSPACE_WAIT", 0.25), \
                        mock.patch.object(S, "notify", lambda t, body, p=None: notices.append((t, body, p))):
                    probe_ok = []

                    def locker():
                        if stalled.wait(2.0):
                            got = b.cond.acquire(timeout=0.5)
                            probe_ok.append(got)
                            if got:
                                b.cond.release()

                    lt = threading.Thread(target=locker)
                    lt.start()
                    with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                        S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)
                    lt.join(timeout=3.0)
                    unblock.set()
                self.assertEqual(probe_ok, [True])
                script = (data_dir / "launch" / ("%d-gemini.command" % pid)).read_text(encoding="utf-8")
                self.assertNotIn(os.path.realpath(str(extra)), script)
                self.assertEqual(len(notices), 1)
                self.assertIn("1 trusted working folder", notices[0][1])

                # 3. If all grants are removed before timeout expires, no spurious skip warning is emitted.
                stalled2 = threading.Event()
                unblock2 = threading.Event()

                def slow_verify2(row, proj_path):
                    stalled2.set()
                    unblock2.wait(3.0)
                    return True

                notices2 = []
                real_extra = os.path.realpath(str(extra))

                def remove_while_waiting():
                    if stalled2.wait(2.0):
                        b.workspace_order({"workspace": "remove", "project": pid, "path": real_extra})

                with mock.patch.object(S, "_verify_workspace_row", side_effect=slow_verify2), \
                        mock.patch.object(S, "WORKSPACE_WAIT", 0.25), \
                        mock.patch.object(S, "notify", lambda t, body, p=None: notices2.append((t, body, p))):
                    rt = threading.Thread(target=remove_while_waiting)
                    rt.start()
                    with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                        S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)
                    rt.join(timeout=3.0)
                    unblock2.set()
                self.assertEqual(notices2, [])
            b.db.close()

    def test_symlink_to_control_character_dir_rejected_on_add(self):
        with tempfile.TemporaryDirectory(prefix="ws-ctrl-") as tmp:
            proj = Path(tmp) / "Proj"
            proj.mkdir()
            b, data_dir = _make_board(tmp)
            self.addCleanup(b.db.close)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini")
                for idx, bad_name in enumerate(("ctrl\x07dir", "ctrl\ndir", "ctrl\x7fdir")):
                    bad_dir = Path(tmp) / bad_name
                    bad_dir.mkdir()
                    clean_link = Path(tmp) / ("clean-link-%d" % idx)
                    os.symlink(bad_dir, clean_link)
                    res = b.workspace_order({"workspace": "add", "project": pid, "path": str(clean_link)})
                    self.assertFalse(res["ok"], bad_name)
                with b.cond:
                    self.assertEqual(b.gemini_folders(pid), [])

    def test_concurrent_removal_and_readd_during_blocked_verification(self):
        with tempfile.TemporaryDirectory(prefix="ws-race-remove-") as tmp:
            proj = Path(tmp) / "Proj"
            dir_a, dir_b, dir_c = Path(tmp) / "Folder A", Path(tmp) / "Folder B", Path(tmp) / "Folder C"
            for d in (proj, dir_a, dir_b, dir_c):
                d.mkdir()
            b, data_dir = _make_board(tmp)
            self.addCleanup(b.db.close)
            notices = []
            with mock.patch.object(S, "DATA", data_dir), \
                    mock.patch.object(S, "notify", lambda t, body, p=None: notices.append((t, body, p))):
                pid = _add_proj(b, proj, "gemini")
                for d in (dir_a, dir_b, dir_c):
                    self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(d)})["ok"])
                real_a, real_b, real_c = (os.path.realpath(str(d)) for d in (dir_a, dir_b, dir_c))
                with b.cond:
                    old_b_id = next(r["id"] for r in b.gemini_folder_rows(pid) if r["path"] == real_b)

                entered = threading.Event()
                release = threading.Event()

                def blocked_verify(row, proj_path):
                    entered.set()
                    release.wait(5.0)
                    return True

                launch_err = []

                def do_launch():
                    try:
                        with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                            S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)
                    except Exception as exc:
                        launch_err.append(exc)

                with mock.patch.object(S, "_verify_workspace_row", side_effect=blocked_verify):
                    lt = threading.Thread(target=do_launch)
                    lt.start()
                    self.assertTrue(entered.wait(3.0))

                    # Continued responsiveness while verifier is blocked: snapshot and concurrent mutations proceed immediately.
                    with b.cond:
                        snap = b.snapshot()["projects"][0]
                        self.assertEqual(snap["agents"]["gemini"]["state"], "starting")
                    # Remove Folder A completely.
                    self.assertTrue(b.workspace_order({"workspace": "remove", "project": pid, "path": real_a})["ok"])
                    # Remove AND re-add Folder B (new grant row ID != old_b_id!).
                    self.assertTrue(b.workspace_order({"workspace": "remove", "project": pid, "path": real_b})["ok"])
                    self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(dir_b)})["ok"])
                    with b.cond:
                        new_b_id = next(r["id"] for r in b.gemini_folder_rows(pid) if r["path"] == real_b)
                    self.assertNotEqual(new_b_id, old_b_id)

                    release.set()
                    lt.join(timeout=5.0)

                self.assertEqual(launch_err, [])
                self.assertEqual(notices, [])
                script = (data_dir / "launch" / ("%d-gemini.command" % pid)).read_text(encoding="utf-8")
                # Only Folder C (unchanged grant identity) may be passed; withdrawn A and removed/readded B must NOT be passed.
                self.assertIn("--add-dir " + shlex.quote(real_c), script)
                self.assertNotIn(real_a, script)
                self.assertNotIn(real_b, script)

    def test_launch_cancellation_and_duplicate_guard_while_verifier_blocked(self):
        scenarios = ("archived", "paused", "removed", "reconnected", "duplicate")
        for scenario in scenarios:
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory(prefix="ws-cancel-") as tmp:
                proj = Path(tmp) / "Proj"
                extra = Path(tmp) / "Extra Folder"
                proj.mkdir()
                extra.mkdir()
                b, data_dir = _make_board(tmp)
                self.addCleanup(b.db.close)
                notices = []
                with mock.patch.object(S, "DATA", data_dir), \
                        mock.patch.object(S, "notify", lambda t, body, p=None: notices.append((t, body, p))):
                    pid = _add_proj(b, proj, "gemini", "claude")
                    self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(extra)})["ok"])
                    with b.cond:
                        msgs_before = len(b.q("SELECT id FROM messages WHERE project=?", pid))

                    entered = threading.Event()
                    release = threading.Event()

                    def blocked_verify(row, proj_path):
                        entered.set()
                        release.wait(5.0)
                        return scenario == "duplicate"  # return False on cancel cases to prove no skip notice leaks!

                    outcome = []

                    def do_launch():
                        try:
                            with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                                outcome.append(("ok", S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)))
                        except Exception as exc:
                            outcome.append(("err", exc))

                    with mock.patch.object(S, "_verify_workspace_row", side_effect=blocked_verify):
                        t1 = threading.Thread(target=do_launch)
                        t1.start()
                        self.assertTrue(entered.wait(3.0))

                        if scenario == "archived":
                            with b.cond:
                                b.run("UPDATE projects SET archived=1 WHERE id=?", pid)
                        elif scenario == "paused":
                            with b.cond:
                                b.stop_work(pid, True)
                        elif scenario == "removed":
                            with b.cond:
                                b.remove_agent(pid, "gemini")
                        elif scenario == "reconnected":
                            with b.cond:
                                b.beat(pid, "gemini")
                        elif scenario == "duplicate":
                            dup_err = []
                            with b.cond, mock.patch.dict(os.environ, {"BOARD_NO_TERMINAL": "1"}):
                                try:
                                    S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)
                                except S.BoardError as exc:
                                    dup_err.append(str(exc))
                            self.assertEqual(len(dup_err), 1)
                            self.assertIn("already starting", dup_err[0])

                        release.set()
                        t1.join(timeout=5.0)

                    script_path = data_dir / "launch" / ("%d-gemini.command" % pid)
                    if scenario == "duplicate":
                        self.assertEqual(outcome, [("ok", 1)])
                        self.assertTrue(script_path.exists())
                        self.assertEqual(notices, [])
                    else:
                        self.assertEqual(len(outcome), 1)
                        self.assertEqual(outcome[0][0], "err")
                        self.assertIsInstance(outcome[0][1], S.BoardError)
                        self.assertFalse(script_path.exists())
                        self.assertEqual(notices, [])
                        with b.cond:
                            self.assertEqual(b.launching, {})
                            if scenario == "archived":
                                self.assertEqual(len(b.q("SELECT id FROM messages WHERE project=?", pid)), msgs_before)
                            elif scenario in ("paused", "reconnected"):
                                self.assertEqual(b.facts(pid, "gemini")["launched"], 0.0)

    def test_launch_refuses_to_release_open_transaction(self):
        with tempfile.TemporaryDirectory(prefix="ws-tx-") as tmp:
            proj = Path(tmp) / "Proj"
            extra = Path(tmp) / "Extra"
            proj.mkdir()
            extra.mkdir()
            b, data_dir = _make_board(tmp)
            self.addCleanup(b.db.close)
            with mock.patch.object(S, "DATA", data_dir):
                pid = _add_proj(b, proj, "gemini")
                self.assertTrue(b.workspace_order({"workspace": "add", "project": pid, "path": str(extra)})["ok"])
                with b.cond:
                    b.run("BEGIN")
                    try:
                        self.assertTrue(b.db.in_transaction)
                        with self.assertRaises(S.BoardError):
                            S._resolve_launch_gemini_folders(b, b.project(pid))
                        self.assertTrue(b.db.in_transaction)
                        with self.assertRaises(S.BoardError):
                            S.launch(b, b.project(pid), ["gemini"], S.DEFAULT_CONFIG)
                        self.assertTrue(b.db.in_transaction)
                    finally:
                        if b.db.in_transaction:
                            b.run("ROLLBACK")

    def test_owner_only_http_and_agent_denial(self):
        # Keep the Unix socket path short even when the runner nests TMPDIR.
        with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="ws-http-") as tmp:
            port = int(os.environ.get("BOARD_TEST_PORT", "48410"))
            proj = Path(tmp) / "Proj"
            extra = Path(tmp) / "Extra"
            proj.mkdir()
            extra.mkdir()
            home = B.home(tmp, "claude", "agy")
            agy_bin = Path(home) / ".local/bin/agy"
            agy_bin.write_text("#!/bin/sh\n[ \"$1\" = models ] && echo 'gemini-helium-high  Gemini Helium (High)'\nexit 0\n", encoding="utf-8")
            agy_bin.chmod(0o755)
            env = dict(os.environ, BOARD_PORT=str(port), BOARD_DATA=tmp + "/data", BOARD_NO_TERMINAL="1",
                       BOARD_NO_LOCAL_AGENTS="1", BOARD_HOME=home, HOME=home, BOARD_WINDOW="/usr/bin/nc")
            srv = subprocess.Popen([sys.executable, str(APP / "server.py")], env=env, cwd=tmp)
            self.addCleanup(lambda: (srv.kill(), srv.wait()))

            end = time.time() + 30
            while True:
                if srv.poll() is not None:
                    self.fail("server did not start on port %d" % port)
                try:
                    if B.get("/api/health").get("pid") == srv.pid:
                        break
                except Exception:
                    pass
                if time.time() > end:
                    self.fail("server timed out")
                time.sleep(0.05)
            for _ in range(200):
                if "gemini-helium" in json.dumps(B.everything()["catalog"][2]):
                    break
                time.sleep(0.05)

            # POST /api/projects ignores any attempted gemini_folders payload.
            created = B.post("/api/projects", path=str(proj), agents=[{"kind": "gemini"}], gemini_folders=[str(extra)])
            self.assertIn("id", created, created)
            pid = created["id"]
            self.assertNotIn("gemini_folders", B.state())

            # No HTTP path can add or remove trusted folders.
            for endpoint in ("/api/act/workspace", "/api/act/workspaces", "/api/act/gemini-folders", "/api/workspaces", "/api/workspace"):
                res = B.post(endpoint, project=pid, workspace="add", path=str(extra))
                self.assertIn("error", res, endpoint)

            # No agent board tool can add, remove, or read trusted folders.
            for tool in ("workspace", "add_folder", "gemini_folders", "workspaces"):
                res = B.post("/api/agent/" + tool, project=pid, agent="gemini", args={"path": str(extra)})
                self.assertIn("Unknown board tool", res.get("error", ""), tool)

            # Unauthenticated Unix socket client (Python, not BOARD_WINDOW=/usr/bin/nc) is rejected.
            sock_path = Path(tmp) / "data/run/answers.sock"
            self.assertTrue(sock_path.exists())
            self.assertIsNone(_door_send(sock_path, port, {"workspace": "add", "project": pid, "path": str(extra)}, via_nc=False))
            self.assertNotIn("gemini_folders", B.state())

            # Authenticated native peer (/usr/bin/nc) adds and removes through real approvals.Door -> b.workspace_order.
            real_extra = os.path.realpath(str(extra))
            r_add = _door_send(sock_path, port, {"workspace": "add", "project": pid, "path": str(extra)}, via_nc=True)
            self.assertEqual(r_add, {"project": pid, "ok": True, "error": "", "cancelled": False})
            self.assertEqual(B.state()["gemini_folders"], [real_extra])
            r_rem = _door_send(sock_path, port, {"workspace": "remove", "project": pid, "path": real_extra}, via_nc=True)
            self.assertEqual(r_rem, {"project": pid, "ok": True, "error": "", "cancelled": False})
            self.assertNotIn("gemini_folders", B.state())

    def test_dashboard_swift_native_contract(self):
        swift_path = APP / "Dashboard.swift"
        if not swift_path.exists():
            self.skipTest("Dashboard.swift is not in BOARD_APP")
        text = swift_path.read_text(encoding="utf-8")
        self.assertIn('body["workspace"]', text)
        self.assertIn("NSOpenPanel()", text)
        self.assertIn("window.workspaceAnswered?.(", text)
        self.assertIn("message.frameInfo.isMainFrame", text)
        self.assertIn("JSONSerialization.data(withJSONObject: payload)", text)
        self.assertIn('deliver(["workspace": "add", "project": project, "path": path])', text)
        self.assertIn('deliver(["workspace": "remove", "project": project, "path": path])', text)
        # Ensure "add" branch never reads path from JavaScript body.
        add_part = text.split('if action == "add"')[1].split('if action == "remove"')[0]
        self.assertNotIn('body["path"]', add_part)
        self.assertIn("read, edit, and load project settings or tools", add_part)


if __name__ == "__main__":
    unittest.main()
