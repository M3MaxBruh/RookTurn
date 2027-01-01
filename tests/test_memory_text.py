"""Memory note and search limits, using only made-up text."""
import os
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src"))
from memory_text import clean_note, search_terms


class MemoryText(unittest.TestCase):
    def test_memory_text_rejects_non_strings(self):
        for function in (clean_note, search_terms):
            for value in (None, 0, False, b"note", ["note"], {"note": "text"}):
                with self.subTest(function=function.__name__, value=value), self.assertRaises(ValueError):
                    function(value)

    def test_memory_text_rejects_surrogates(self):
        for function in (clean_note, search_terms):
            for value in ("\ud800a", "b\udfff", "c\ud83d\ude03"):
                with self.subTest(function=function.__name__, value=value), self.assertRaises(ValueError):
                    function(value)

    def test_memory_text_rejects_controls_before_trimming(self):
        for code in (*range(9), 11, 12, *range(14, 32), 127):
            with self.subTest(code=code), self.assertRaises(ValueError):
                clean_note("word" + chr(code))

    def test_memory_text_rejects_blank_notes(self):
        for value in ("", " \t ", "\r\n\r", "\u00a0\u3000"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                clean_note(value)

    def test_memory_text_normalizes_line_endings_and_tabs(self):
        self.assertEqual(clean_note(" \tOne\tword \r\n\tTwo\t\rThree  \n"), "One word\n Two\nThree")

    def test_memory_text_keeps_blank_lines_and_indentation(self):
        self.assertEqual(clean_note("Start  \n    \n  End  here  "), "Start\n\n  End  here")

    def test_memory_text_keeps_the_original_words(self):
        text = "Straße, CAFE\u0301 — 東京! 🙂"
        self.assertEqual(clean_note(text), text)

    def test_memory_text_accepts_1000_after_cleanup(self):
        text = "🙂" * 1000
        self.assertEqual(clean_note("  " + text + "\r\n"), text)

    def test_memory_text_rejects_1001(self):
        with self.assertRaises(ValueError):
            clean_note("🙂" * 1001)

    def test_memory_text_empty_search(self):
        for query in ("", "\t \n", "… _-+***() 🙂"):
            self.assertEqual(search_terms(query), ())

    def test_memory_text_folds_and_composes(self):
        self.assertEqual(search_terms("Straße STRASSE Cafe\u0301 CAFÉ"), ("strasse", "café"))

    def test_memory_text_composes_after_folding(self):
        self.assertEqual(search_terms("ǰ ẖ"), ("ǰ", "ẖ"))

    def test_memory_text_first_occurrence_order(self):
        self.assertEqual(search_terms("Zed cat zed! DOG Cat dog"), ("zed", "cat", "dog"))

    def test_memory_text_punctuation_separates_terms(self):
        self.assertEqual(search_terms("a_b:c+d/e—f🙂g"), ("a", "b", "c", "d", "e", "f", "g"))

    def test_memory_text_letters_and_numbers(self):
        self.assertEqual(search_terms("東京 D53 0.14 Ⅳ ½"), ("東京", "d53", "0", "14", "ⅳ", "½"))

    def test_memory_text_accepts_12_distinct_terms_with_repeats(self):
        terms = tuple(str(n) for n in range(12))
        self.assertEqual(search_terms(" ".join(terms * 2)), terms)

    def test_memory_text_rejects_13_distinct_terms(self):
        with self.assertRaises(ValueError):
            search_terms(" ".join(str(n) for n in range(13)))

    def test_memory_text_accepts_a_64_character_term(self):
        self.assertEqual(search_terms("ß" * 32), ("s" * 64,))

    def test_memory_text_rejects_a_65_character_term(self):
        for query in ("字" * 65, "ß" * 32 + "a word"):
            with self.subTest(query=query), self.assertRaises(ValueError):
                search_terms(query)

    def test_memory_text_accepts_256_characters_before_folding(self):
        self.assertEqual(search_terms("ß " * 128), ("ss",))

    def test_memory_text_rejects_257_characters_before_trimming(self):
        with self.assertRaises(ValueError):
            search_terms("ß " * 128 + " ")


if __name__ == "__main__":
    unittest.main()
