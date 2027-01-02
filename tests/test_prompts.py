"""Gemini prompt detection, Codex input guards, folder-trust boundaries, Door workspaces callback, and phase director owner-hold wake."""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import unittest.mock as mock
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
APP = Path(os.environ.get("BOARD_APP") or HERE.parent / "src")
sys.path[:0] = [str(HERE), str(APP)]

import approvals as A
import limits
import server as S

RULE = "─" * 60


def gemini_command_screen(selected=1, command='print("hello")', truncated=True, footer="", persist_label="settings.json"):
    """Fictional Gemini command permission prompt (including footer-less and col-0 wrapped options)."""
    lines = [
        "Reason: This program needs permission.",
        "Requesting permission for:",
        "   python3 -c '",
        "   " + command,
    ]
    if truncated:
        lines.append("   ⋯ (71 lines hidden)")
    lines += [
        "",
        "Run this command?",
        "%s 1. Yes, run command" % (">" if selected == 1 else " "),
        "%s 2. Yes, and always allow in this conversation for commands that start with 'python3 -c '" % (">" if selected == 2 else " "),
        command,
        "...",
        "%s 3. Yes, and always allow for commands that start with 'python3 -c '" % (">" if selected == 3 else " "),
        command,
        "...' (Persist to %s)" % persist_label,
        "%s 4. No, cancel" % (">" if selected == 4 else " "),
    ]
    if footer:
        lines.append(footer)
    return lines


def gemini_file_screen(selected=1, path="outside/widget.py", body="return 'alpha'", footer=""):
    """Fictional Gemini file-creation prompt (preceded by wrapped diff + heading, no footer)."""
    lines = [
        "Create %s" % path,
        "+ def build_widget():",
        "+     %s" % body,
        "wrapped diff continuation starting at column zero for %s" % path,
        "Reason: outside workspace",
        "Allow creation of this file?",
        "%s 1. Yes, allow creation" % (">" if selected == 1 else " "),
        "%s 2. Yes, and always allow non-workspace access" % (">" if selected == 2 else " "),
        "%s 3. No, deny creation" % (">" if selected == 3 else " "),
    ]
    if footer:
        lines.append(footer)
    return lines


def codex_input_screen(footer="Enter to send", wrap_lines=("  responsible for replying.",)):
    """Fictional Codex restart input message (never a menu)."""
    lines = [
        "› You are back on the board as Codex, id codex. The app was closed in between…",
        *wrap_lines,
    ]
    if footer:
        lines.append(footer)
    return lines


def gemini_interrupted_screen(heading="Command", empty_box=False, model_bar="? for shortcuts                     auto · Gemini Neon · xhigh"):
    """Fictional Gemini post-denial interruption screen waiting for the next instruction."""
    lines = [
        heading,
        "  ⎿  User declined the tool call",
        "  ⎿  Interrupted · What should Antigravity CLI do instead?",
        RULE,
    ]
    if empty_box:
        lines += ["> ", RULE]
    lines.append(model_bar)
    return lines


class FakeHidden:
    """In-memory stand-in for Hidden: no real processes or windows."""
    def __init__(self):
        self.links = {}
        self.typed = []

    def add(self, pid, agent, shown=False):
        k = mock.Mock(over=False, shown=shown, screen=[])
        self.links[(pid, agent)] = k
        return k

    def link(self, pid, agent):
        k = self.links.get((pid, agent))
        return k if k and not k.over else None

    def type(self, pid, agent, keys, while_shown, box=None):
        self.typed.append((pid, agent, keys, list(while_shown), box))
        return True

    def finish(self, pid, agent):
        k = self.links.pop((pid, agent), None)
        if k:
            k.over = True
        return True


class Prompts(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="rtprompt-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.notices = []
        p1 = mock.patch.object(S, "notify", lambda title, body, pid=None: self.notices.append((title, body, pid)))
        p2 = mock.patch.object(S, "TOO_SOON", 0)
        p3 = mock.patch.object(S, "PAUSE_AFTER", 0)
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

    def make_board(self, *kinds, name="Harbor"):
        folder = Path(self.tmp) / name
        folder.mkdir(exist_ok=True)
        b = S.Board(":memory:")
        self.addCleanup(b.db.close)
        b.opened = 0
        b.hidden = FakeHidden()
        b.approvals.notify = lambda title, body, pid=None: self.notices.append((title, body, pid))
        with b.cond:
            pid = S.add_project(
                b,
                str(folder),
                "Map the harbor",
                [{"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None} for k in kinds],
                0 if len(kinds) > 2 else None,
            )
            b.run("UPDATE projects SET phase='working', planners='[]' WHERE id=?", pid)
            for aid in b.ids(pid):
                b.hidden.add(pid, aid)
                b.beat(pid, aid)
                b.facts(pid, aid)["reached"] = True
                b.drain(pid, aid)
        return b, pid, folder

    def add_project(self, b, *kinds, name="Mesa"):
        folder = Path(self.tmp) / name
        folder.mkdir(exist_ok=True)
        with b.cond:
            pid = S.add_project(
                b,
                str(folder),
                "Chart the mesa",
                [{"kind": k, "provider": None, "provider_type": None, "model": None, "effort": None, "label": None} for k in kinds],
                0 if len(kinds) > 2 else None,
            )
            b.run("UPDATE projects SET phase='working', planners='[]' WHERE id=?", pid)
            for aid in b.ids(pid):
                b.hidden.add(pid, aid)
                b.beat(pid, aid)
                b.facts(pid, aid)["reached"] = True
                b.drain(pid, aid)
        return pid, folder

    def feed(self, b, pid, agent, lines, now_box):
        with mock.patch.object(A.time, "time", lambda: now_box[0]):
            b.hidden.links[(pid, agent)].screen = list(lines)
            b.approvals.screen(pid, agent, list(lines))

    def tick(self, b, now_box):
        with mock.patch.object(A.time, "time", lambda: now_box[0]):
            b.approvals.tick()

    def test_gemini_command_prompt_shapes_redraws_hash_and_clear(self):
        # Parser accepts no-footer, keyboard hints, status bar, truncated and full commands, and every selection 1..4.
        ids = []
        for sel in (1, 2, 3, 4):
            m = A.menu(gemini_command_screen(selected=sel))
            self.assertIsNotNone(m, "selection %d not parsed" % sel)
            self.assertEqual(len(m.options), 4)
            self.assertEqual(m.chosen, sel - 1)
            ids.append(m.id)
        self.assertEqual(len(set(ids)), 1, "selection change on same prompt must keep identical Menu.id")

        m_full = A.menu(gemini_command_screen(selected=1, truncated=False))
        self.assertIsNotNone(m_full)
        self.assertEqual(len(m_full.options), 4)

        m_hint = A.menu(gemini_command_screen(selected=2, footer="enter to confirm · esc to cancel"))
        self.assertIsNotNone(m_hint)
        self.assertEqual(m_hint.id, ids[0])

        m_bar = A.menu(gemini_command_screen(selected=1, footer="? for shortcuts   auto · Gemini Neon · xhigh") + [""] * 25)
        self.assertIsNotNone(m_bar)
        self.assertEqual(m_bar.id, ids[0])

        # Wrapped command containing hint-like words still parses all 4 options across selections.
        m_tricky = A.menu(gemini_command_screen(selected=3, command='print("esc to cancel • done")'))
        self.assertIsNotNone(m_tricky)
        self.assertEqual(len(m_tricky.options), 4)
        self.assertEqual(m_tricky.chosen, 2)

        # Changing the command text or an option changes Menu.id (hash / choice change).
        m_other_cmd = A.menu(gemini_command_screen(selected=1, command='print("different")'))
        self.assertIsNotNone(m_other_cmd)
        self.assertNotEqual(m_other_cmd.id, ids[0])

        m_other_choice = A.menu(gemini_command_screen(selected=1, persist_label="project.json"))
        self.assertIsNotNone(m_other_choice)
        self.assertNotEqual(m_other_choice.id, ids[0])

        # Live Approvals flow: For you card, badge, OS notice (no raw command), no auto-answer/auto-typing, redraw dedupe, clear.
        b, pid, _ = self.make_board("claude", "codex", "gemini")
        now = [1000.0]
        secret_cmd = 'print("SECRET_CMD_42")'
        self.feed(b, pid, "gemini", gemini_command_screen(selected=1, command=secret_cmd), now)
        with b.cond:
            self.assertEqual(b.approvals.of(pid, "gemini"), [])

        # Redraw with cursor moving from 1 -> 2 -> 3 across STEADY still produces exactly ONE card.
        now[0] += 1.5
        self.feed(b, pid, "gemini", gemini_command_screen(selected=2, command=secret_cmd), now)
        now[0] += 2.0
        self.feed(b, pid, "gemini", gemini_command_screen(selected=3, command=secret_cmd), now)
        with b.cond:
            waits, _ = b.approvals.view(pid)
            self.assertEqual(len(waits), 1)
            card1 = waits[0]
            self.assertEqual((card1["agent"], card1["kind"], card1["can"]), ("gemini", "other", {"answer": False, "show": True}))
            self.assertEqual(b.badge()["waiting"], 1)
            self.assertEqual(b.mood(pid, b.member(pid, "gemini")), ("approve", "Needs an answer in its window. Click Show"))

        # OS notice must never leak the raw command.
        self.assertEqual(len(self.notices), 1)
        self.assertNotIn("SECRET_CMD_42", self.notices[0][0] + " " + self.notices[0][1])
        self.assertNotIn("python3", self.notices[0][0] + " " + self.notices[0][1])

        # No hidden consent, auto-answer or key typing is ever allowed on this card.
        self.assertFalse(b.approvals.answer(pid, card1["num"], "allow", card1["mark"])[0])
        self.assertFalse(b.approvals.answer(pid, card1["num"], "deny", card1["mark"])[0])
        self.assertEqual(b.hidden.typed, [])

        # More redraws and selection moves create zero duplicates.
        now[0] += 5.0
        self.feed(b, pid, "gemini", gemini_command_screen(selected=4, command=secret_cmd), now)
        self.tick(b, now)
        with b.cond:
            self.assertEqual(len(b.approvals.of(pid, "gemini")), 1)
        self.assertEqual(len(self.notices), 1)

        # Changing the command updates to a fresh card with a new mark after GONE + STEADY.
        now[0] += 1.0
        self.feed(b, pid, "gemini", gemini_command_screen(selected=1, command='print("SECOND_CMD_99")'), now)
        now[0] += A.GONE + 0.2
        self.tick(b, now)
        now[0] += A.STEADY
        self.tick(b, now)
        with b.cond:
            waits, settled = b.approvals.view(pid)
            self.assertEqual(len(waits), 1)
            card2 = waits[0]
            self.assertNotEqual(card2["num"], card1["num"])
            self.assertNotEqual(card2["mark"], card1["mark"])
            self.assertEqual(settled[0]["num"], card1["num"])

        # Clearing the screen removes the card after GONE.
        now[0] += 1.0
        self.feed(b, pid, "gemini", ["Working on next step...", RULE, "? for shortcuts"], now)
        now[0] += A.GONE + 0.2
        self.tick(b, now)
        with b.cond:
            self.assertEqual(b.approvals.of(pid, "gemini"), [])
            self.assertEqual(b.badge()["waiting"], 0)

    def test_gemini_file_creation_prompt_diff_hash_and_clear(self):
        ids = []
        for sel in (1, 2, 3):
            m = A.menu(gemini_file_screen(selected=sel))
            self.assertIsNotNone(m, "file creation selection %d not parsed" % sel)
            self.assertEqual(len(m.options), 3)
            self.assertEqual(m.chosen, sel - 1)
            ids.append(m.id)
        self.assertEqual(len(set(ids)), 1)

        # Changing the filename/diff above the identical question & options (even 12 lines up) must change Menu.id.
        long_a = ["Create outside/alpha.py"] + ["+ line %d" % i for i in range(12)] + ["Reason: outside workspace", "Allow creation of this file?", "> 1. Yes, allow creation", "  2. Yes, and always allow non-workspace access", "  3. No, deny creation"]
        long_b = ["Create outside/beta.py"] + ["+ line %d" % i for i in range(12)] + ["Reason: outside workspace", "Allow creation of this file?", "> 1. Yes, allow creation", "  2. Yes, and always allow non-workspace access", "  3. No, deny creation"]
        self.assertNotEqual(A.menu(long_a).id, A.menu(long_b).id)
        m_other_file = A.menu(gemini_file_screen(selected=1, path="outside/other_file.py", body="return 'beta'"))
        self.assertIsNotNone(m_other_file)
        self.assertNotEqual(m_other_file.id, ids[0])

        # Live Approvals flow: Show-only card, no path leak in OS notice, redraw dedupe, clear after answer.
        b, pid, _ = self.make_board("claude", "codex", "gemini")
        now = [2000.0]
        self.feed(b, pid, "gemini", gemini_file_screen(selected=1, path="private_folder/secret_plan.py"), now)
        now[0] += A.STEADY + 0.2
        self.tick(b, now)
        with b.cond:
            waits, _ = b.approvals.view(pid)
            self.assertEqual(len(waits), 1)
            c = waits[0]
            self.assertEqual((c["kind"], c["can"]), ("other", {"answer": False, "show": True}))
            self.assertIn("Allow creation of this file?", c["text"])
        self.assertEqual(len(self.notices), 1)
        self.assertNotIn("secret_plan.py", self.notices[0][0] + " " + self.notices[0][1])
        self.assertFalse(b.approvals.answer(pid, c["num"], "allow", c["mark"])[0])
        self.assertEqual(b.hidden.typed, [])

        # Redraw with different selection creates no duplicate; clearing screen settles it cleanly.
        now[0] += 2.0
        self.feed(b, pid, "gemini", gemini_file_screen(selected=3, path="private_folder/secret_plan.py"), now)
        self.assertEqual(len(self.notices), 1)
        now[0] += 1.0
        self.feed(b, pid, "gemini", ["File created."], now)
        now[0] += A.GONE + 0.2
        self.tick(b, now)
        with b.cond:
            self.assertEqual(b.approvals.of(pid, "gemini"), [])

    def test_gemini_pending_edit_outside_workspace_in_shown_window(self):
        lines = [
            "Pending edit", "diff --git a/outside/tides.py b/outside/tides.py",
            "- depth = 3", "+ depth = 5", "Reason: outside workspace",
            "Accept this file edit?", "> 1. Yes, accept this change",
            "  2. Yes, and always allow non-workspace access", "  3. No, reject this change",
        ]
        for reached in (False, True):
            with self.subTest(reached=reached):
                b, pid, _ = self.make_board("gemini")
                b.hidden.link(pid, "gemini").shown = True
                with b.cond:
                    b.facts(pid, "gemini")["reached"] = reached
                now = [2500.0]
                before = len(self.notices)
                self.feed(b, pid, "gemini", lines, now)
                now[0] += A.STEADY + 0.2
                self.tick(b, now)
                self.feed(b, pid, "gemini", lines, now)
                with b.cond:
                    waits, _ = b.approvals.view(pid)
                    self.assertEqual(len(waits), 1)
                    card = waits[0]
                    self.assertEqual((card["kind"], card["can"]), ("other", {"answer": False, "show": True}))
                    self.assertIn("Accept this file edit?", card["text"])
                self.assertEqual(len(self.notices), before + 1)
                for answer in ("allow", "deny"):
                    self.assertFalse(b.approvals.answer(pid, card["num"], answer, card["mark"])[0])
                self.assertEqual(b.hidden.typed, [])

    def test_codex_input_never_triggers_false_card_and_real_prompts_still_work(self):
        # Codex input with Enter to send, Esc to cancel, both, none, wrapped lowercase & uppercase, numbered input.
        false_screens = [
            codex_input_screen("Enter to send"),
            codex_input_screen("Esc to cancel"),
            codex_input_screen("Enter to send · Esc to cancel"),
            codex_input_screen(""),
            codex_input_screen("Enter to send", ("  this folder first, then call wait.", "  responsible for replying.")),
            codex_input_screen("Esc to cancel", ("  Read AGENTS.md first.", "  Call wait when ready.")),
            ["› 1. First draft line", "  2. Second draft line", "Enter to send"],
            ["› 1. First draft line", "  2. Second draft line", "Esc to cancel"],
            # Transcript quoting a real command menu followed by Codex working / input box.
            gemini_command_screen(selected=1) + ["", "• Working (8s • esc to interrupt)", RULE, "› Ask Codex to do anything", RULE],
            # Transcript quoting a real file-creation menu with prose after it.
            gemini_file_screen(selected=1, footer="enter to confirm · esc to cancel") + ["", "That prompt appeared in an earlier run."],
            # Transcript quoting Claude folder trust with an input prompt below.
            [RULE, " Trust this folder?", " /tmp/demo", " ❯ No, exit", "   Yes, I trust this folder", " enter to confirm · esc to cancel", "", "› Ask Codex to do anything"],
        ]
        for lines in false_screens:
            self.assertIsNone(A.menu(lines), "falsely parsed as menu:\n%s" % "\n".join(lines))

        # Live Approvals flow: Codex input steady, gap, redrawn -> ZERO false cards; real prompt afterward DOES alert.
        b, pid, _ = self.make_board("claude", "codex", "gemini")
        now = [3000.0]
        for screen in (codex_input_screen("Enter to send"), [""], codex_input_screen("Esc to cancel")):
            self.feed(b, pid, "codex", screen, now)
            now[0] += A.STEADY + 2.0
            self.tick(b, now)
            with b.cond:
                self.assertEqual(b.approvals.of(pid, "codex"), [])
        self.assertEqual(self.notices, [])

        # Real Codex command prompt after joining IS still detected cleanly.
        real_codex = [
            "  Would you like to run the following command?",
            "",
            "  $ make test",
            "",
            "› 1. Yes, proceed (y)",
            "  2. No, and tell Codex what to do differently (esc)",
            "",
            "  Press enter to confirm or esc to cancel",
        ]
        self.feed(b, pid, "codex", real_codex, now)
        now[0] += A.STEADY + 0.5
        self.tick(b, now)
        with b.cond:
            waits, _ = b.approvals.view(pid)
            self.assertEqual(len(waits), 1)
            self.assertEqual((waits[0]["agent"], waits[0]["kind"], waits[0]["can"]), ("codex", "other", {"answer": False, "show": True}))
            self.assertIn("make test", waits[0]["text"])

    def test_gemini_declined_interruption_notice_and_old_transcript_guard(self):
        # Live post-denial interruption (plain and with empty prompt box) detected; old transcripts rejected.
        self.assertIsNotNone(A.interrupted(gemini_interrupted_screen()))
        self.assertIsNotNone(A.interrupted(gemini_interrupted_screen(empty_box=True)))
        self.assertEqual(
            A.interrupted(gemini_interrupted_screen()),
            A.interrupted(gemini_interrupted_screen(model_bar="? for shortcuts  auto · Gemini Carbon · high")),
        )

        old_transcripts = [
            # User already gave next instruction and Gemini replied.
            [
                "Command",
                "  ⎿  User declined the tool call",
                "  ⎿  Interrupted · What should Antigravity CLI do instead?",
                "> Use the read-only command instead.",
                "Sure, running the read-only check now.",
                RULE,
                "? for shortcuts                     auto · Gemini Neon · xhigh",
            ],
            # Agent quoted the interruption inside prose/explanation.
            [
                "Command",
                "  ⎿  User declined the tool call",
                "  ⎿  Interrupted · What should Antigravity CLI do instead?",
                "Above is the fixture we are testing.",
                RULE,
                "? for shortcuts                     auto · Gemini Neon · xhigh",
            ],
            # Actively working right now (esc to interrupt).
            [
                "Command",
                "  ⎿  User declined the tool call",
                "  ⎿  Interrupted · What should Antigravity CLI do instead?",
                RULE,
                "Working... (esc to interrupt)",
            ],
        ]
        for lines in old_transcripts:
            self.assertIsNone(A.interrupted(lines), "false positive on old transcript:\n%s" % "\n".join(lines))

        # Live Approvals flow on Gemini: clear Show-only notice, no retry/auto-answer, no duplicates, clears on move-on or went_ahead.
        b, pid, _ = self.make_board("claude", "codex", "gemini")
        now = [4000.0]
        # Same interruption text on Codex must NOT trigger a Gemini interruption card.
        self.feed(b, pid, "codex", gemini_interrupted_screen(), now)
        now[0] += A.STEADY + 1.0
        self.tick(b, now)
        with b.cond:
            self.assertEqual(b.approvals.of(pid, "codex"), [])

        # On Gemini it DOES trigger one Show-only card after STEADY.
        self.feed(b, pid, "gemini", gemini_interrupted_screen(), now)
        now[0] += A.STEADY + 0.5
        self.tick(b, now)
        with b.cond:
            waits, _ = b.approvals.view(pid)
            self.assertEqual(len(waits), 1)
            c = waits[0]
            self.assertEqual((c["agent"], c["kind"], c["can"]), ("gemini", "other", {"answer": False, "show": True}))
            self.assertIn("next instruction", c["text"].lower())
            self.assertNotIn("retry", c["text"].lower())
            self.assertEqual(b.badge()["waiting"], 1)
        self.assertEqual(len(self.notices), 1)
        self.assertFalse(b.approvals.answer(pid, c["num"], "allow", c["mark"])[0])
        self.assertEqual(b.hidden.typed, [])

        # Redraw with different status bar produces zero duplicates.
        now[0] += 3.0
        self.feed(b, pid, "gemini", gemini_interrupted_screen(empty_box=True, model_bar="? for shortcuts   auto · Gemini Neon · medium"), now)
        self.tick(b, now)
        with b.cond:
            self.assertEqual(len(b.approvals.of(pid, "gemini")), 1)
        self.assertEqual(len(self.notices), 1)

        # Clears cleanly when Gemini calls the board (went_ahead) and does NOT resurrect on later ticks.
        with b.cond:
            b.approvals.went_ahead(pid, "gemini")
            self.assertEqual(b.approvals.of(pid, "gemini"), [])
        now[0] += A.STEADY + 2.0
        self.tick(b, now)
        with b.cond:
            self.assertEqual(b.approvals.of(pid, "gemini"), [])

        # Also clears cleanly after GONE when screen moves on without went_ahead.
        now[0] += 1.0
        self.feed(b, pid, "gemini", gemini_interrupted_screen(heading="WriteFile"), now)
        now[0] += A.STEADY + 0.5
        self.tick(b, now)
        with b.cond:
            self.assertEqual(len(b.approvals.of(pid, "gemini")), 1)
        now[0] += 1.0
        self.feed(b, pid, "gemini", old_transcripts[0], now)
        now[0] += A.GONE + 0.2
        self.tick(b, now)
        with b.cond:
            self.assertEqual(b.approvals.of(pid, "gemini"), [])

    def test_command_or_file_prompt_in_trust_named_folder_is_never_folder_trust(self):
        b, pid, folder = self.make_board("claude", "codex", "gemini", name="trust-project")
        folder_s = str(folder)
        now = [4500.0]

        non_trust_prompts = [
            # Exact 2-option command prompt referencing a folder whose name contains "trust".
            [
                "Reason: This program needs permission.",
                "Requesting permission for:",
                "cat %s/code" % folder_s,
                "Run this command?",
                "> 1. Yes, run command",
                "  2. No, cancel",
            ],
            # Same command prompt even with a strong keyboard footer.
            [
                "Reason: This program needs permission.",
                "Requesting permission for:",
                "cat %s/code" % folder_s,
                "Run this command?",
                "> 1. Yes, run command",
                "  2. No, cancel",
                "enter to confirm · esc to cancel",
            ],
            # 2-option file-creation prompt inside a trust-named folder.
            [
                "Create %s/new_file.py" % folder_s,
                "+ Trust this folder?",
                "+ %s" % folder_s,
                "Reason: outside workspace",
                "Allow creation of this file?",
                "> 1. Yes, allow creation",
                "  2. No, deny creation",
            ],
            # 3-option file-creation prompt inside a trust-named folder.
            gemini_file_screen(selected=1, path="%s/widget.py" % folder_s, footer="enter to confirm · esc to cancel"),
            # Bash command prompt referencing the folder path itself with bare 1. Yes / 2. No choices.
            [
                RULE,
                " Bash command",
                " Trust this folder?",
                " " + folder_s,
                " Do you want to proceed?",
                " ❯ 1. Yes",
                "   2. No",
                " enter to confirm · esc to cancel",
            ],
        ]

        for lines in non_trust_prompts:
            m = A.menu(lines)
            self.assertIsNotNone(m, "prompt not parsed:\n%s" % "\n".join(lines))
            with b.cond:
                for reached in (False, True):
                    for agent in ("gemini", "claude", "codex"):
                        what = b.approvals.sort(pid, agent, m, reached)
                        self.assertEqual(what["kind"], "other", (agent, reached, what, lines))
                        self.assertTrue(what.get("why"), (agent, reached, what))

        # Live Approvals flow (pre-join AND post-join): Show-only, never trust, answer refused, zero keys typed.
        for reached in (False, True):
            with b.cond:
                b.facts(pid, "gemini")["reached"] = reached
            for lines in (non_trust_prompts[0], non_trust_prompts[2]):
                self.feed(b, pid, "gemini", lines, now)
                now[0] += A.STEADY + 0.5
                self.tick(b, now)
                with b.cond:
                    waits, _ = b.approvals.view(pid)
                    self.assertEqual(len(waits), 1)
                    card = waits[0]
                    self.assertEqual((card["kind"], card["can"]), ("other", {"answer": False, "show": True}), (reached, card))
                self.assertFalse(b.approvals.answer(pid, card["num"], "allow", card["mark"])[0])
                self.assertFalse(b.approvals.answer(pid, card["num"], "deny", card["mark"])[0])
                self.assertEqual(b.hidden.typed, [])
                now[0] += 1.0
                self.feed(b, pid, "gemini", ["Idle"], now)
                now[0] += A.GONE + 0.2
                self.tick(b, now)

        # Real Claude and Codex folder-trust dialogs for the SAME trust-named folder still work pre-join (and not post-join).
        real_claude_trust = [
            RULE,
            " Trust this folder?",
            " " + folder_s,
            " Files here can run code without asking.",
            " ❯ No, exit",
            "   Yes, I trust this folder",
            " enter to confirm · esc to cancel",
        ]
        # Also verify a wrapped folder path across 3 lines still matches explicit folder trust.
        part = max(1, len(folder_s) // 3)
        real_codex_trust_wrapped = [
            " You are in " + folder_s[:part],
            " " + folder_s[part:2 * part],
            " " + folder_s[2 * part:],
            " Do you trust the contents of this directory?",
            " › 1. Yes, continue",
            "   2. No, quit",
            " enter to continue · esc to quit",
        ]
        for agent, lines in (("claude", real_claude_trust), ("codex", real_codex_trust_wrapped)):
            m = A.menu(lines)
            self.assertIsNotNone(m)
            with b.cond:
                pre = b.approvals.sort(pid, agent, m, False)
                post = b.approvals.sort(pid, agent, m, True)
            self.assertEqual(pre["kind"], "trust", (agent, pre))
            self.assertFalse(pre.get("why"))
            self.assertEqual(post["kind"], "other", (agent, post))
            self.assertTrue(post.get("why"))

            with b.cond:
                b.facts(pid, agent)["reached"] = False
            self.feed(b, pid, agent, lines, now)
            now[0] += 0.8
            self.tick(b, now)
            with b.cond:
                waits = [w for w in b.approvals.view(pid)[0] if w["agent"] == agent]
                self.assertEqual([(w["kind"], w["can"]["answer"]) for w in waits], [("trust", True)])
                b.approvals.settle(pid, b.approvals.of(pid, agent)[0], "window")

    def test_genuine_gemini_alerts_still_fire_once_when_window_shown_and_wake_director(self):
        b, pid, _ = self.make_board("claude", "codex", "gemini")
        now = [4800.0]
        # Simulate shown Terminal windows sitting behind other macOS windows.
        b.hidden.links[(pid, "gemini")].shown = True
        b.hidden.links[(pid, "codex")].shown = True

        with b.cond:
            b.use(
                "start_phase",
                pid,
                "claude",
                {
                    "name": "ShownWindow",
                    "cards": [
                        {"owner": "codex", "title": "Review docs", "task": "Review docs", "files": ["a.md"], "check": "Passes"},
                        {"owner": "gemini", "title": "Run checks", "task": "Run checks", "files": ["b.py"], "check": "Passes"},
                    ],
                },
            )
            b.use("start_todo", pid, "codex", {"number": 1})
            b.use("finish_todo", pid, "codex", {"number": 1, "result": "Docs reviewed"})
            b.use("start_todo", pid, "gemini", {"number": 2})
            self.assertIsNone(b.wait(pid, "claude", 0))

        # Ambiguous non-permission menus stay suppressed when the window is already shown (not broadened).
        ambiguous_menus = [
            ("gemini", ["Choose layout?", "> 1. Compact", "  2. Wide", "enter to confirm · esc to cancel"]),
            ("gemini", ["Use compact view?", "> 1. Yes", "  2. No", "enter to confirm · esc to cancel"]),
            ("codex", ["Choose layout?", "› 1. Compact", "  2. Wide", "enter to confirm · esc to cancel"]),
        ]
        for agent, lines in ambiguous_menus:
            self.assertIsNotNone(A.menu(lines))
            self.feed(b, pid, agent, lines, now)
            now[0] += A.STEADY + 1.0
            self.tick(b, now)
            with b.cond:
                self.assertEqual(b.approvals.of(pid, agent), [], (agent, lines))
            self.assertIsNone(b.wait(pid, "claude", 0))
            now[0] += 1.0
            self.feed(b, pid, agent, ["Idle"], now)
            now[0] += A.GONE + 0.2
            self.tick(b, now)
        self.assertEqual(self.notices, [])

        # Genuine Gemini command prompt, file-creation prompt, and post-denial interruption MUST each alert once
        # and wake the waiting phase director once even while link.shown is True.
        cases = [
            (
                "command",
                gemini_command_screen(selected=1, command='print("SHOWN_SECRET_CMD")'),
                gemini_command_screen(selected=2, command='print("SHOWN_SECRET_CMD")'),
                "SHOWN_SECRET_CMD",
            ),
            (
                "file",
                gemini_file_screen(selected=1, path="outside/shown_secret_file.py"),
                gemini_file_screen(selected=2, path="outside/shown_secret_file.py"),
                "shown_secret_file.py",
            ),
            (
                "interrupted",
                gemini_interrupted_screen(heading="Command"),
                gemini_interrupted_screen(heading="Command", empty_box=True, model_bar="? for shortcuts  auto · Gemini Carbon · high"),
                "Antigravity CLI",
            ),
        ]
        expected_notices = 0
        for label, first_frame, redraw_frame, forbidden_leak in cases:
            self.feed(b, pid, "gemini", first_frame, now)
            now[0] += A.STEADY + 0.5
            self.tick(b, now)
            expected_notices += 1

            with b.cond:
                waits, _ = b.approvals.view(pid)
                self.assertEqual(len(waits), 1, label)
                card = waits[0]
                self.assertEqual((card["agent"], card["kind"], card["can"]), ("gemini", "other", {"answer": False, "show": True}), label)
                self.assertEqual(b.badge()["waiting"], 1, label)
            self.assertEqual(len(self.notices), expected_notices, label)
            self.assertNotIn(forbidden_leak, self.notices[-1][0] + " " + self.notices[-1][1], label)
            self.assertFalse(b.approvals.answer(pid, card["num"], "allow", card["mark"])[0], label)
            self.assertEqual(b.hidden.typed, [], label)

            woke = b.wait(pid, "claude", 0)
            self.assertIsNotNone(woke, "waiting director was not woken while shown for %s" % label)
            self.assertIn("#2", woke)
            self.assertIn("Gemini", woke)
            self.assertIn("Run checks", woke)
            self.assertNotIn(forbidden_leak, woke)
            self.assertIsNone(b.wait(pid, "claude", 0))

            # Redraws produce zero duplicates and zero extra director wakes.
            now[0] += 3.0
            self.feed(b, pid, "gemini", redraw_frame, now)
            self.tick(b, now)
            with b.cond:
                self.assertEqual(len(b.approvals.of(pid, "gemini")), 1, label)
            self.assertEqual(len(self.notices), expected_notices, label)
            self.assertIsNone(b.wait(pid, "claude", 0))

            # Clear before next case.
            now[0] += 1.0
            self.feed(b, pid, "gemini", ["Working on next step...", RULE, "? for shortcuts"], now)
            now[0] += A.GONE + 0.2
            self.tick(b, now)
            with b.cond:
                self.assertEqual(b.approvals.of(pid, "gemini"), [], label)
                states = {c["num"]: c["state"] for c in b.phases.cards(b.phases.on(pid))}
                self.assertEqual(states, {1: "submitted", 2: "running"})

    def test_real_permission_trust_setup_limits_and_per_project_isolation(self):
        b, p1, f1 = self.make_board("claude", "codex", "gemini", name="Harbor")
        p2, _ = self.add_project(b, "claude", "codex", "gemini", name="Mesa")
        now = [5000.0]

        # 1) Folder trust before reached -> kind="trust", can.answer=True; after reached -> kind="other", can.answer=False.
        with b.cond:
            b.facts(p1, "claude")["reached"] = False
        trust_screen = [RULE, " Trust this folder?", " " + str(f1), " Files here can run code without asking.", " ❯ No, exit", "   Yes, I trust this folder", " enter to confirm · esc to cancel"]
        self.feed(b, p1, "claude", trust_screen, now)
        now[0] += 0.8
        self.tick(b, now)
        with b.cond:
            w1, _ = b.approvals.view(p1)
            w2, _ = b.approvals.view(p2)
            self.assertEqual([(x["agent"], x["kind"], x["can"]["answer"]) for x in w1], [("claude", "trust", True)])
            self.assertEqual(w2, [])  # strictly per-project!
            self.assertEqual(b.mood(p2, b.member(p2, "claude"))[0], "working")

        # After reaching board, same trust screen cannot auto-approve.
        with b.cond:
            b.approvals.settle(p1, b.approvals.of(p1, "claude")[0], "window")
            b.facts(p1, "claude")["reached"] = True
        now[0] += 1.0
        self.feed(b, p1, "claude", ["Working"], now)
        now[0] += 1.0
        self.feed(b, p1, "claude", trust_screen, now)
        now[0] += A.STEADY + 0.5
        self.tick(b, now)
        with b.cond:
            w1, _ = b.approvals.view(p1)
            self.assertEqual([(x["agent"], x["kind"], x["can"]["answer"]) for x in w1], [("claude", "other", False)])

        # 2) Codex hook setup review before reached -> kind="setup", can.answer=False.
        with b.cond:
            b.facts(p1, "codex")["reached"] = False
        review_first = ["  Hooks need review", "  1 hook is new or changed.", "", "› 1. Review hooks", "  2. Trust all and continue", "  3. Continue without trusting (hooks won't run)", "", "  enter confirm · esc skip"]
        self.feed(b, p1, "codex", review_first, now)
        now[0] += 0.8
        self.tick(b, now)
        with b.cond:
            self.assertEqual([r.kind for r in b.approvals.of(p1, "codex")], ["setup"])

        # 3) Claude numbered AND unnumbered usage-limit menus still parsed for limits.screen().
        for limit_lines in (
            [
                "You've hit your session limit · resets 3:45pm",
                "❯ 1. Wait here, then continue automatically at 3:45pm",
                "  2. Stop and wait for limit to reset",
                "  3. Switch models",
                "  enter to confirm",
            ],
            [
                "You've hit your limit · resets 9pm (America/New_York)",
                "❯ Stop and wait for limit to reset",
                "  Add funds to continue",
                "  Upgrade your plan",
                "  enter to confirm",
            ],
        ):
            lm = A.menu(limit_lines)
            self.assertIsNotNone(lm, limit_lines)
            self.assertIsNotNone(limits.screen("claude", A.last_words("claude", limit_lines, lm), 1798480800))

        # 4) Grok screen never parses screen menus or interruptions.
        p3, _ = self.add_project(b, "claude", "grok", name="Cove")
        self.feed(b, p3, "grok", gemini_command_screen(), now)
        now[0] += A.STEADY + 1.0
        self.tick(b, now)
        self.feed(b, p3, "grok", gemini_interrupted_screen(), now)
        now[0] += A.STEADY + 1.0
        self.tick(b, now)
        with b.cond:
            self.assertEqual(b.approvals.of(p3, "grok"), [])

    def test_door_private_workspaces_callback_and_security(self):
        sock_path = Path(self.tmp) / "answers.sock"
        prog = "/bin/echo"  # existing real binary path for os.path.samefile check
        calls = {"answer": [], "update": [], "workspaces": [], "memory": []}

        def fake_answer(pid, num, ans, mark):
            calls["answer"].append((pid, num, ans, mark))
            return True, ""

        def fake_update(d):
            calls["update"].append(d)
            return {"ok": True, "kind": "update"}

        def fake_workspaces(d):
            calls["workspaces"].append(d)
            return {"ok": True, "workspace": d["workspace"], "project": d.get("project")}

        def fake_memory(d):
            calls["memory"].append(d)
            return {"items": []}

        def send_over(door, payload, peer_seq=((123, 1, prog), (123, 1, prog)), duplicate=None):
            seq = list(peer_seq)
            with mock.patch.object(A, "peer", lambda conn: seq.pop(0) if seq else (123, 1, prog)):
                s = socket.socket(socket.AF_UNIX)
                s.settimeout(5)
                s.connect(str(door.path))
                try:
                    raw_hello = b""
                    while b"\n" not in raw_hello:
                        chunk = s.recv(4096)
                        if not chunk:
                            return None
                        raw_hello += chunk
                    hello = json.loads(raw_hello)
                    body = dict(payload)
                    if body.get("once") == "__USE_HELLO__":
                        body["once"] = hello["once"]
                    wire = json.dumps(body)
                    if duplicate:
                        # An ordinary JSON decoder would discard the conflicting first field.
                        key = json.dumps(duplicate) + ":"
                        self.assertIn(key, wire)
                        wire = wire.replace(key, key + " null, " + key, 1)
                    s.sendall(wire.encode() + b"\n")
                    raw_reply = b""
                    while b"\n" not in raw_reply:
                        chunk = s.recv(4096)
                        if not chunk:
                            return None
                        raw_reply += chunk
                    return json.loads(raw_reply)
                finally:
                    s.close()

        # Door WITH workspaces callback.
        door = A.Door(sock_path, prog, 48255, fake_answer, update=fake_update, workspaces=fake_workspaces, memory=fake_memory)
        self.addCleanup(door.srv.close)
        self.assertEqual(oct(os.stat(sock_path).st_mode & 0o777), "0o600")
        threading.Thread(target=door.serve, daemon=True).start()

        # Valid workspace request (including project and path) dispatches full dict to workspaces callback.
        r = send_over(door, {"once": "__USE_HELLO__", "workspace": "add", "project": 3, "path": "/tmp/demo"})
        self.assertEqual(r, {"ok": True, "workspace": "add", "project": 3})
        self.assertEqual(len(calls["workspaces"]), 1)
        self.assertEqual(calls["workspaces"][0]["path"], "/tmp/demo")
        self.assertEqual(calls["answer"], [])
        self.assertEqual(calls["update"], [])

        # Mixed with update or approval keys is rejected without calling any callback.
        for bad in (
            {"once": "__USE_HELLO__", "workspace": "add", "update": "status"},
            {"once": "__USE_HELLO__", "workspace": "add", "project": 1, "answer": "allow"},
            {"once": "__USE_HELLO__", "workspace": "add", "project": 1, "num": 1},
            {"once": "__USE_HELLO__", "workspace": "add", "project": 1, "mark": "abc"},
            {"once": "__USE_HELLO__", "update": "status", "answer": "allow"},
            {"once": "__USE_HELLO__", "update": "status", "num": 1},
        ):
            r = send_over(door, bad)
            self.assertEqual(r, {"ok": False, "error": "Not allowed."}, bad)
        self.assertEqual((len(calls["workspaces"]), len(calls["update"]), len(calls["answer"])), (1, 0, 0))

        # Untrusted peer, changed peer, and wrong once are silently dropped.
        self.assertIsNone(send_over(door, {"once": "__USE_HELLO__", "workspace": "add"}, peer_seq=((999, 1, "/bin/ls"),)))
        self.assertIsNone(send_over(door, {"once": "__USE_HELLO__", "workspace": "add"}, peer_seq=((123, 1, prog), (123, 2, prog))))
        self.assertIsNone(send_over(door, {"once": "wrong", "workspace": "add"}))
        self.assertEqual(len(calls["workspaces"]), 1)

        order = {"action": "list", "data": {"scope": "global"}}
        ask = {"once": "__USE_HELLO__", "memory": order}
        self.assertIsNone(send_over(door, ask, peer_seq=((999, 1, "/bin/ls"),)))
        self.assertIsNone(send_over(door, ask, peer_seq=((123, 1, prog), (123, 2, prog))))
        self.assertIsNone(send_over(door, dict(ask, once="wrong")))
        for field in ("once", "memory", "action", "data", "scope"):
            self.assertIsNone(send_over(door, ask, duplicate=field))
        for field in ("workspace", "update", "num", "answer", "mark", "project", "extra"):
            self.assertEqual(send_over(door, dict(ask, **{field: 1})), {"ok": False, "error": "Not allowed."})
        for bad in (None, "list", {}, {"action": "list"}, dict(order, action="unknown"),
                    dict(order, data=[]), dict(order, update="status"), dict(order, workspace="add")):
            self.assertEqual(send_over(door, dict(ask, memory=bad)), {"ok": False, "error": "Not allowed."})
        self.assertEqual(calls["memory"], [])
        self.assertEqual(send_over(door, ask), {"items": []})
        self.assertEqual(calls["memory"], [order])
        self.assertEqual((len(calls["workspaces"]), len(calls["update"]), len(calls["answer"])), (1, 0, 0))

        # Normal update and normal approval continue to work identically.
        self.assertEqual(send_over(door, {"once": "__USE_HELLO__", "update": "status"}), {"ok": True, "kind": "update"})
        self.assertEqual(
            send_over(door, {"once": "__USE_HELLO__", "project": 2, "num": 5, "answer": "allow", "mark": "m1"}),
            {"project": 2, "num": 5, "ok": True, "error": ""},
        )
        self.assertEqual((len(calls["update"]), len(calls["answer"])), (1, 1))

        # Door WITHOUT workspaces callback rejects workspace requests and never calls answer.
        sock_path2 = Path(self.tmp) / "answers2.sock"
        door2 = A.Door(sock_path2, prog, 48256, fake_answer, update=fake_update)
        self.addCleanup(door2.srv.close)
        threading.Thread(target=door2.serve, daemon=True).start()
        self.assertEqual(send_over(door2, ask), {"ok": False, "error": "Not allowed."})
        self.assertEqual(send_over(door2, {"once": "__USE_HELLO__", "workspace": "add", "project": 1}), {"ok": False, "error": "Not allowed."})
        self.assertEqual(len(calls["answer"]), 1)

    def test_phase_director_wakes_once_for_worker_owner_prompt_safely(self):
        b, pid, _ = self.make_board("claude", "codex", "gemini")
        now = [6000.0]

        with b.cond:
            b.use(
                "start_phase",
                pid,
                "claude",
                {
                    "name": "Prompts",
                    "cards": [
                        {"owner": "codex", "title": "Check parser", "task": "Check parser", "files": ["a.py"], "check": "Passes"},
                        {"owner": "gemini", "title": "Run verifier", "task": "Run verifier", "files": ["b.py"], "check": "Passes"},
                    ],
                },
            )
            # Codex finishes and submits #1; Gemini starts #2.
            b.use("start_todo", pid, "codex", {"number": 1})
            b.use("finish_todo", pid, "codex", {"number": 1, "result": "Parser verified"})
            b.use("start_todo", pid, "gemini", {"number": 2})
            self.assertIsNone(b.wait(pid, "claude", 0))

        # Gemini hits a live command prompt with a secret command string.
        secret_cmd = 'print("TOP_SECRET_COMMAND_999")'
        self.feed(b, pid, "gemini", gemini_command_screen(selected=1, command=secret_cmd), now)
        now[0] += A.STEADY + 0.5
        self.tick(b, now)

        # Director wakes ONCE with a safe member/card summary and next step to wait.
        woke = b.wait(pid, "claude", 0)
        self.assertIsNotNone(woke, "waiting phase director was not woken for worker owner prompt")
        self.assertIn("#2", woke)
        self.assertIn("Gemini", woke)
        self.assertIn("Run verifier", woke)
        self.assertIn("owner", woke.lower())
        self.assertIn("wait", woke.lower())
        # Never expose raw command or untrusted screen text to director.
        self.assertNotIn("TOP_SECRET_COMMAND_999", woke)
        self.assertNotIn("python3", woke)
        self.assertNotIn("Persist to", woke)

        # Calling wait again does NOT loop, even after prompt redraws or watch() ticks.
        self.assertIsNone(b.wait(pid, "claude", 0))
        now[0] += 3.0
        self.feed(b, pid, "gemini", gemini_command_screen(selected=2, command=secret_cmd), now)
        with b.cond:
            b.phases.watch(b.project(pid), S.RETURN_AFTER)
        self.assertIsNone(b.wait(pid, "claude", 0))

        # Submitted card #1 is NEVER lost and #2 stays running (not falsely stuck).
        with b.cond:
            states = {c["num"]: c["state"] for c in b.phases.cards(b.phases.on(pid))}
            self.assertEqual(states, {1: "submitted", 2: "running"})

        # Owner denies in Gemini's window -> post-denial interruption appears -> wakes director ONCE for the new request.
        now[0] += 1.0
        self.feed(b, pid, "gemini", gemini_interrupted_screen(), now)
        now[0] += A.GONE + 0.2
        self.tick(b, now)
        now[0] += A.STEADY
        self.tick(b, now)

        woke2 = b.wait(pid, "claude", 0)
        self.assertIsNotNone(woke2, "director should hear once about the new post-denial interruption")
        self.assertIn("#2", woke2)
        self.assertIn("Gemini", woke2)
        self.assertNotIn("Antigravity CLI", woke2)
        self.assertIsNone(b.wait(pid, "claude", 0))

        # STOP WORK must NEVER wake a paused director or team even if a new worker prompt arrives.
        with b.cond:
            b.stop_work(pid, True)
            b.approvals.add(pid, "gemini", source="hook", kind="command", title="Run a command", text="echo secret_paused")
        self.assertIsNone(b.wait(pid, "claude", 0))

        # Resume, clear approvals, Gemini submits #2 -> director wakes for normal review of BOTH #1 and #2.
        with b.cond:
            b.stop_work(pid, False)
            for r in list(b.approvals.of(pid, "gemini")):
                b.approvals.settle(pid, r, "window")
            b.use("finish_todo", pid, "gemini", {"number": 2, "result": "Verifier done"})
        review = b.wait(pid, "claude", 0)
        self.assertIsNotNone(review)
        self.assertIn("All 2 cards are in", review)
        self.assertIn("Parser verified", review)
        self.assertIn("Verifier done", review)


if __name__ == "__main__":
    unittest.main()
