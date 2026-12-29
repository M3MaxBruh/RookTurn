"""How a usage limit is recognized: the words and fields that count, and the ones that must not."""
import os
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src"))
import limits  # noqa: E402

now = 1798480800


class TestLimits(unittest.TestCase):
    def setUp(self):
        zone = os.environ.get("TZ")
        self.addCleanup(self.live_in, zone)
        self.live_in("America/New_York")

    def live_in(self, zone):
        os.environ.pop("TZ", None)
        if zone:
            os.environ["TZ"] = zone
        time.tzset()

    def claude(self, text, error="rate_limit"):
        return limits.claude({"error": error, "last_assistant_message": text}, now)

    def test_claude_rate(self):
        self.assertIsNone(limits.claude({"error": "rate_limit"}))

    def test_claude_busy_server(self):
        for text in (
            "API Error: Server is temporarily limiting requests (not your usage limit) · Rate limited",
            "API Error: Request rejected (429) · this may be a temporary capacity issue",
            "You've hit your fast limit · resets in 5m",
            "The file says: You've hit your session limit",
            "",
            None,
        ):
            self.assertIsNone(self.claude(text), text)

    def test_claude_words(self):
        for what in ("limit", "5-hour limit", "session limit", "weekly limit", "Opus limit", "monthly spend limit", "org's monthly spend limit", "team's shared budget"):
            self.assertEqual(self.claude("You’ve hit your %s · resets 9pm" % what), {"until": 1798509600}, what)
        self.assertEqual(self.claude("You've hit your team's shared budget. Ask your admin.", "unknown"), {"until": None})

    def test_claude_times(self):
        for text, until in (
            ("3:45pm", 1798490700),
            ("9pm (America/Chicago)", 1798513200),
            ("8am", 1798549200),
            ("Mon 12:00am", 1799038800),
            ("Tue 12:00am", 1798520400),
            ("Dec 30 at 4am (UTC)", 1798603200),
            ("Jan 2, 4:30am", 1798882200),
            ("12:50pm", None),
            ("13pm", None),
            ("Dec 40 at 4am", None),
            ("9pm (Nowhere/None)", None),
            ("in a while", None),
        ):
            self.assertEqual(self.claude("You've hit your session limit · resets " + text), {"until": until}, text)

    def test_claude_waits_by_itself(self):
        see = lambda *lines: limits.screen("claude", list(lines), now)
        self.assertEqual(see("Usage limit reached · limit resets 3:45pm", "Continuing automatically at 3:45pm"), {"until": 1798490700})
        self.assertEqual(see("You've hit your session limit · resets 3:45pm", "1. Wait here, then continue automatically at 3:45pm", "2. Stop and wait for limit to reset", "3. Switch models"), {"until": 1798490700})
        self.assertEqual(see("You've hit your weekly limit", "Wait here, then continue automatically when the limit resets", "Don’t continue automatically"), {"until": None})
        for lines in (
            ("Usage limit reached · wrapping up",),
            ("Usage limit reached · wrapping up", "Continuing automatically at 3:45pm"),
            ("Usage limit reached · limit resets 3:45pm", "Working"),
            ("Usage limit reached · limit resets 3:45pm",),
            ("Continuing automatically at 3:45pm",),
            ("Usage limit reached · limit resets 3:45pm", "Continuing automatically at 3:45pm", "Working"),
        ):
            self.assertIsNone(see(*lines), lines)

    def test_claude_billing(self):
        self.assertEqual(limits.claude({"error": "billing_error"}), {"until": None})

    def test_claude_login(self):
        self.assertIsNone(limits.claude({"error": "authentication_failed"}))

    def test_claude_message(self):
        self.assertIsNone(
            limits.claude({"error": "api_error", "message": "You've hit your usage limit"})
        )

    def test_claude_empty(self):
        self.assertIsNone(limits.claude({}))

    def test_claude_zone(self):
        self.assertEqual(
            limits.screen(
                "claude",
                [
                    "You've hit your limit · resets 9pm (America/New_York)",
                    "1. Stop and wait for limit to reset",
                ],
                now,
            ),
            {"until": 1798509600},
        )

    def test_claude_no_zone(self):
        self.assertEqual(
            limits.screen(
                "claude",
                [
                    "You've hit your limit · resets 9pm",
                    "Stop and wait for limit to reset",
                ],
                now,
            ),
            {"until": 1798509600},
        )

    def test_claude_old(self):
        self.assertIsNone(
            limits.screen(
                "claude",
                [
                    "You've hit your limit · resets 9pm (America/New_York)",
                    "Stop and wait for limit to reset",
                    "Working",
                ],
                now,
            )
        )

    def test_claude_other_choices(self):
        for menu in (
            ["1. Stop and wait for limit to reset", "2. Add funds to continue", "3. Upgrade your plan"],
            ["Stop and wait for limit to reset", "Add funds to continue", "Upgrade your plan"],
        ):
            self.assertEqual(
                limits.screen("claude", ["You've hit your limit · resets 9pm (America/New_York)"] + menu, now),
                {"until": 1798509600},
            )

    def test_claude_menu_that_is_gone(self):
        for menu in (
            ["1. Stop and wait for limit to reset", "2. Upgrade your plan", "Working"],
            ["1. Stop and wait for limit to reset", "Upgrade your plan"],
            ["Stop and wait for limit to reset", "Upgrade your plan", "2. Fix the map"],
            ["Stop and wait for limit to reset", "Upgraded the map"],
        ):
            self.assertIsNone(
                limits.screen("claude", ["You've hit your limit · resets 9pm (America/New_York)"] + menu, now)
            )

    def test_claude_quote(self):
        self.assertIsNone(
            limits.screen(
                "claude",
                ["> You've hit your limit · resets 9pm (America/New_York)"],
                now,
            )
        )

    def test_codex_utc(self):
        self.assertEqual(
            limits.screen(
                "codex",
                ["■ You've hit your usage limit. Try again at 2026-12-28 21:00 UTC.", ""],
                now,
            ),
            {"until": 1798491600},
        )

    def test_codex_later(self):
        self.assertEqual(
            limits.screen(
                "codex",
                ["■ You’ve hit your usage limit. Try again later."],
                now,
            ),
            {"until": None},
        )

    def test_codex_ambiguous(self):
        self.assertEqual(
            limits.screen(
                "codex",
                ["■ You've hit your usage limit. Try again at 3:00 PM."],
                now,
            ),
            {"until": None},
        )

    def test_codex_warning(self):
        self.assertIsNone(limits.screen("codex", ["Approaching rate limits"], now))

    def test_codex_old(self):
        self.assertIsNone(
            limits.screen(
                "codex",
                [
                    "■ You've hit your usage limit. Try again later.",
                    "Working",
                ],
                now,
            )
        )

    def test_codex_file(self):
        self.assertIsNone(
            limits.screen(
                "codex",
                ["notes.md: ■ You've hit your usage limit. Try again later."],
                now,
            )
        )

    def test_codex_empty(self):
        self.assertIsNone(limits.screen("codex", [], now))

    def test_gemini_duration(self):
        self.assertEqual(
            limits.gemini(
                {
                    "terminationReason": "ERROR",
                    "error": "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 2h3m43s.",
                },
                now,
            ),
            {"until": 1798488223},
        )

    def test_gemini_unknown(self):
        self.assertEqual(
            limits.gemini(
                {"terminationReason": "ERROR", "error": "Individual quota reached."},
                now,
            ),
            {"until": None},
        )

    def test_gemini_network(self):
        self.assertIsNone(
            limits.gemini(
                {"terminationReason": "ERROR", "error": "Network timeout"},
                now,
            )
        )

    def test_gemini_cancel(self):
        self.assertIsNone(
            limits.gemini(
                {"terminationReason": "USER_CANCELED", "error": "Individual quota reached."},
                now,
            )
        )

    def test_gemini_early(self):
        self.assertIsNone(limits.gemini({"terminationReason": "STOP"}, now))

    def test_grok_owner(self):
        self.assertEqual(
            limits.grok(
                -32003,
                429,
                "You've hit your usage limit: Premium gives you more Agent usage, plus Grok Bot, Grok, and X.",
            ),
            "limit",
        )

    def test_grok_wait(self):
        self.assertEqual(limits.grok(-32003, 429, "Rate limited"), "wait")

    def test_grok_payment(self):
        self.assertEqual(limits.grok(None, 402, "Payment required"), "limit")

    def test_grok_retry(self):
        self.assertIsNone(limits.grok(-32003, 429, "Rate limited, 2 tries left"))

    def test_grok_auth(self):
        self.assertIsNone(limits.grok(None, 401, "Sign in"))

    def test_grok_quote(self):
        self.assertIsNone(limits.grok(None, None, "File says: You've hit your usage limit"))

    def test_grok_http(self):
        self.assertIsNone(limits.grok(None, 429, "Too many requests"))


if __name__ == "__main__":
    unittest.main()
