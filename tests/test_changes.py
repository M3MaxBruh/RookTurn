import os, sys, unittest
from pathlib import Path
from unittest import mock
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src"))
import changes

class Changes(unittest.TestCase):

    def test_changes_exact_list_nested_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "empty"
            empty.mkdir()
            self.assertEqual(changes.take(str(empty), []), {})
            sub = root / "sub"
            sub.mkdir()
            target = sub / "a.txt"
            target.write_bytes(b"hello")
            snap = changes.take(root, [])
            self.assertEqual(list(snap), ["sub/a.txt"])
            value = snap["sub/a.txt"]
            self.assertEqual(value, [5, target.stat().st_mtime_ns])
            self.assertIsInstance(value[0], int)
            self.assertIsInstance(value[1], int)

    def test_changes_compare_added_changed_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keep = root / "keep.txt"
            keep.write_bytes(b"ab")
            grow = root / "grow.txt"
            grow.write_bytes(b"a")
            removed = root / "removed.txt"
            removed.write_bytes(b"x")
            renamed_from = root / "old.txt"
            renamed_from.write_bytes(b"rn")
            before = changes.take(root, [])
            keep_stat = keep.stat()
            grow.write_bytes(b"abc")
            removed.unlink()
            renamed_to = root / "new.txt"
            renamed_from.rename(renamed_to)
            (root / "z.txt").write_bytes(b"z")
            (root / "a.txt").write_bytes(b"a")
            after = changes.take(root, [])
            self.assertEqual(
                changes.compare(before, after),
                (["a.txt", "new.txt", "z.txt"], ["grow.txt"], ["old.txt", "removed.txt"]),
            )
            self.assertEqual(before["keep.txt"], [2, keep_stat.st_mtime_ns])
            synthetic_before = {"x": [1, 100], "y": [2, 200]}
            synthetic_after = {"x": [1, 101], "y": [2, 200]}
            self.assertEqual(
                changes.compare(synthetic_before, synthetic_after),
                ([], ["x"], []),
            )
            self.assertEqual(
                changes.compare(synthetic_before, synthetic_after),
                changes.compare(dict(synthetic_before), dict(synthetic_after)),
            )

    def test_changes_symlinks_and_special_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real.txt"
            real.write_bytes(b"r")
            sub = root / "sub"
            sub.mkdir()
            (sub / "inner.txt").write_bytes(b"i")
            (root / ".DS_Store").write_bytes(b"ds")
            (sub / ".DS_Store").write_bytes(b"ds")
            git = root / ".git"
            git.mkdir()
            (git / "config").write_bytes(b"g")
            os.symlink("real.txt", root / "file-link")
            os.symlink("sub", root / "dir-link")
            os.symlink(".", root / "loop")
            snap = changes.take(root, [])
            self.assertEqual(sorted(snap), ["real.txt", "sub/inner.txt"])

    def test_changes_skip_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            vault.mkdir()
            (vault / "secret.txt").write_bytes(b"s")
            vault2 = root / "vault2"
            vault2.mkdir()
            (vault2 / "keep.txt").write_bytes(b"k")
            (root / "top.txt").write_bytes(b"t")
            snap = changes.take(root, ["vault/"])
            self.assertEqual(sorted(snap), ["top.txt", "vault2/keep.txt"])
            abs_snap = changes.take(root, [str(vault)])
            self.assertEqual(sorted(abs_snap), ["top.txt", "vault2/keep.txt"])

    def test_changes_most_limit_and_none_compare(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "one.txt").write_bytes(b"1")
            (root / "two.txt").write_bytes(b"2")
            self.assertIsNotNone(changes.take(root, [], most=2))
            self.assertIsNone(changes.take(root, [], most=1))
            self.assertIsNone(changes.compare(None, {}))
            self.assertIsNone(changes.compare({}, None))
            self.assertIsNone(changes.compare(None, None))

    def test_changes_unreadable_nested_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            locked = root / "locked"
            locked.mkdir()
            (locked / "inside.txt").write_bytes(b"i")
            (root / "open.txt").write_bytes(b"o")
            real_scandir = os.scandir

            def fake_scandir(path):
                if os.path.basename(str(path)) == "locked":
                    raise PermissionError("locked")
                return real_scandir(path)

            with mock.patch("changes.os.scandir", side_effect=fake_scandir):
                self.assertIsNone(changes.take(root, []))


    def test_changes_git_file_and_link_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            real.mkdir()
            (real / ".git").write_bytes(b"g")
            (real / "a").write_bytes(b"a")
            link = root / "link"
            os.symlink(real, link)
            self.assertEqual(sorted(changes.take(real, [])), ['a'])
            self.assertIsNone(changes.take(str(link) + '/', []))
            self.assertIsNone(changes.take(link, []))

    def test_changes_dependency_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ("node_modules", ".venv", "venv", "__pycache__")
            for name in names:
                pkg = root / name / "pkg"
                pkg.mkdir(parents=True, exist_ok=True)
                (pkg / "file.txt").write_bytes(b"x")
                pkg2 = root / "sub" / name / "pkg"
                pkg2.mkdir(parents=True, exist_ok=True)
                (pkg2 / "file.txt").write_bytes(b"x")
                (root / "files" / name).parent.mkdir(parents=True, exist_ok=True)
                (root / "files" / name).write_bytes(b"x")
            (root / "sub" / "venv2").mkdir(parents=True, exist_ok=True)
            (root / "sub" / "venv2" / "keep").write_bytes(b"x")
            expected = sorted(
                ["files/" + name for name in names] + ["sub/venv2/keep"]
            )
            self.assertEqual(sorted(changes.take(root, [], most=5)), expected)
            self.assertIsNone(changes.take(root, [], most=4))


if __name__ == "__main__":
    unittest.main()
