import os, sys, unittest
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src"))
import claims


class Claims(unittest.TestCase):

    def test_claims_clean_valid_unchanged(self):
        for name in ("a", "src/a.py", "src/", "docs/new file.md",
                     "Résumé.txt", "src/v1.2/x", "/tmp/x"):
            with self.subTest(name=name):
                self.assertEqual(claims.clean(name), name)

    def test_claims_clean_invalid(self):
        for bad in ("", ".", "..", "../x", "a/../b", "a//b", "./x",
                    "a\\b", ".git/index", "/", None, "a/.GIT/b", "a\x00b"):
            with self.subTest(bad=bad):
                self.assertIsNone(claims.clean(bad))

    def test_claims_clean_composition(self):
        self.assertEqual(claims.clean("Cafe\u0301/"), "Café/")
        self.assertEqual(claims.clean("Cafe\u0301"), "Café")

    def test_claims_clash_true(self):
        for a, b in (("a", "a"), ("Src/A", "src/a"), ("src/", "src/a"),
                     ("src/a", "src/"), ("docs/", "docs/sub/"),
                     ("a", "a/b"), ("Café", "Cafe\u0301"),
                     ("/a", "/a/b")):
            with self.subTest(a=a, b=b):
                self.assertTrue(claims.clash(a, b))
                self.assertTrue(claims.clash(b, a))

    def test_claims_clash_false(self):
        for a, b in (("src/", "src2/a"), ("a/b", "a/c"), ("doc", "docs"),
                     ("/a", "a")):
            with self.subTest(a=a, b=b):
                self.assertFalse(claims.clash(a, b))
                self.assertFalse(claims.clash(b, a))

    def test_claims_covers_true(self):
        for claim_list, path in ((["Src/"], "src/a/b"), (["a"], "A")):
            with self.subTest(claims=claim_list, path=path):
                self.assertTrue(claims.covers(claim_list, path))

    def test_claims_covers_false(self):
        for claim_list, path in ((["src"], "src/a"), (["src/"], "src"),
                                 (["src/"], "src2/a"), ([], "a"),
                                 (["a/"], "a/../b")):
            with self.subTest(claims=claim_list, path=path):
                self.assertFalse(claims.covers(claim_list, path))


if __name__ == "__main__":
    unittest.main()
