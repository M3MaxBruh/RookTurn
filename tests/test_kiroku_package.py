"""Offline checks for helper packaging. No helper or app is launched."""
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import kiroku
import release

NOTICES_SHA256 = "a74f7e48654574ada693fee42640ca840ad7e46d57e71c3834bb56c2780e0e0e"


class Package(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.contents = self.folder / "Contents"
        (self.contents / "Resources").mkdir(parents=True)
        self.archive = self.folder / kiroku.ARCHIVES["arm64"][0]
        self.notices = self.contents / "Resources/kiroku-notices.txt"

    def check_notice_changes(self, path, check):
        original = path.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), NOTICES_SHA256)
        target = self.folder / "target.txt"
        target.write_bytes(original)
        with mock.patch.object(kiroku.subprocess, "run") as run:
            for change in ("one byte", "missing", "symlink"):
                with self.subTest(change=change):
                    if change == "one byte":
                        path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                    elif change == "missing":
                        path.unlink()
                    else:
                        path.symlink_to(target)
                    with self.assertRaisesRegex(ValueError, "notice"):
                        check()
                    run.assert_not_called()
        path.unlink()
        target.unlink()
        path.write_bytes(original)

    def test_kiroku_package_rejects_bad_notice_source_before_assembly(self):
        source = self.folder / "source.txt"
        source.write_bytes(kiroku.NOTICES.read_bytes())
        with mock.patch.object(kiroku, "NOTICES", source):
            self.check_notice_changes(source, lambda: kiroku.assemble(self.folder, self.contents))
        self.assertEqual(list((self.contents / "Resources").iterdir()), [])

    def test_kiroku_package_never_follows_a_linked_notice_destination(self):
        target = self.folder / "target.txt"
        target.write_bytes(b"untouched")
        self.notices.symlink_to(target)
        with mock.patch.object(kiroku.subprocess, "run") as run, self.assertRaisesRegex(ValueError, "notice"):
            kiroku.assemble(self.folder, self.contents)
        run.assert_not_called()
        self.assertEqual(target.read_bytes(), b"untouched")

    def make_archive(self, *members, license_text=None):
        prefix = self.archive.name.removesuffix(".tar.gz") + "/"
        with tarfile.open(self.archive, "w:gz") as package:
            def add(leaf, data, kind):
                item = tarfile.TarInfo(prefix + leaf)
                item.type = kind
                item.size = len(data)
                package.addfile(item, io.BytesIO(data))

            add("LICENSE-MIT", kiroku.LICENSE.read_bytes() if license_text is None else license_text, tarfile.REGTYPE)
            for leaf, kind in members:
                add(leaf, b"example" if kind == tarfile.REGTYPE else b"", kind)

    def read_fixture(self):
        # Pin only these test bytes so malformed archives reach the parser.
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        with mock.patch.dict(kiroku.ARCHIVES, arm64=(self.archive.name, digest)):
            return kiroku.binary(self.folder, "arm64")

    def test_kiroku_package_missing(self):
        with self.assertRaisesRegex(ValueError, "Missing regular"), mock.patch.object(kiroku, "run") as run:
            kiroku.assemble(self.folder, self.contents)
        run.assert_not_called()
        self.assertFalse((self.contents / "Helpers").exists())

    def test_kiroku_package_rejects_relative_or_empty_folder(self):
        for folder in ("", "input"):
            with self.assertRaisesRegex(ValueError, "absolute"):
                kiroku.assemble(Path(folder), self.contents)

    def test_kiroku_package_rejects_linked_archive(self):
        self.archive.symlink_to(kiroku.LICENSE)
        with self.assertRaisesRegex(ValueError, "Missing regular"):
            kiroku.binary(self.folder, "arm64")

    def test_kiroku_package_wrong_digest_before_parsing(self):
        self.make_archive(("kiroku", tarfile.REGTYPE))
        with mock.patch.object(tarfile, "open") as parse, self.assertRaisesRegex(ValueError, "SHA-256"):
            kiroku.binary(self.folder, "arm64")
        parse.assert_not_called()

    def test_kiroku_package_invalid_gzip(self):
        self.archive.write_bytes(b"invalid")
        with self.assertRaises(tarfile.ReadError):
            self.read_fixture()

    def test_kiroku_package_only_expected_regular_helper(self):
        helper = ("kiroku", tarfile.REGTYPE)
        for members in ((), (helper, helper), (("../kiroku", tarfile.REGTYPE),),
                        (("kiroku", tarfile.SYMTYPE),), (("kiroku", tarfile.LNKTYPE),)):
            self.make_archive(*members)
            with self.subTest(members=members), self.assertRaisesRegex(ValueError, "one regular file"):
                self.read_fixture()
        self.make_archive(helper, ("../../outside", tarfile.REGTYPE))
        self.assertEqual(self.read_fixture(), b"example")
        self.assertEqual(set(self.folder.iterdir()), {self.contents, self.archive})

    def test_kiroku_package_license_mismatch(self):
        self.make_archive(("kiroku", tarfile.REGTYPE), license_text=b"other license")
        with self.assertRaisesRegex(ValueError, "license"):
            self.read_fixture()

    def test_kiroku_package_wrong_architecture(self):
        with mock.patch.object(kiroku, "run", return_value="x86_64\n"):
            for expected in (["arm64"], ["arm64", "x86_64"]):
                with self.assertRaisesRegex(ValueError, "processor"):
                    kiroku.check_archs(self.archive, expected)

    def test_kiroku_package_release_opt_in_is_for_one_version(self):
        key = "ROOKTURN_KIROKU_ARCHIVES"
        with mock.patch.object(release, "PLACE", self.folder), mock.patch.dict(os.environ, {}, clear=True):
            self.assertNotIn(key, release.build_environment("1.0.0"))
            archives = self.folder / "Kiroku 1.0.0"
            archives.mkdir()
            self.assertEqual(release.build_environment("1.0.0")[key], str(archives))
            self.assertNotIn(key, release.build_environment("1.0.1"))
            os.environ[key] = str(self.folder)
            self.assertEqual(release.build_environment("1.0.0")[key], str(self.folder))

    def test_kiroku_package_signs_after_joining_both_slices(self):
        calls = []

        def run(tool, *args):
            calls.append((tool, *args))
            if "-archs" in args:
                return "arm64 x86_64" if args[-1].name == "kiroku" else args[-1].name
            if "-create" in args:
                args[-1].write_bytes(b"two slices")
            if "--display" in args:
                return "Identifier=local.rookturn.kiroku\nCodeDirectory v=20500 flags=0x10002(adhoc,runtime)"

        with mock.patch.object(kiroku, "binary", return_value=b"slice"), mock.patch.object(kiroku, "run", run):
            kiroku.assemble(self.folder, self.contents)
        self.assertEqual([call[1] for call in calls], ["-archs", "-archs", "-create", "--force", "-archs",
                                                      "--verify", "--display", "--display"])
        self.assertIn("runtime", calls[3])
        self.assertIn("--strict", calls[5])
        self.assertIn("--all-architectures", calls[5])
        self.assertEqual({c[3] for c in calls[-2:]}, {"arm64", "x86_64"})
        self.assertEqual(self.notices.read_bytes(), kiroku.NOTICES.read_bytes())
        self.check_notice_changes(self.notices, lambda: kiroku.verify(self.contents))
        with mock.patch.object(kiroku, "run", run):
            kiroku.verify(self.contents)
        notice = self.contents / "Resources/kiroku-license.txt"
        self.assertIn(b"Copyright (c) 2026 Kiroku Contributors", notice.read_bytes())
        self.assertTrue(notice.read_bytes().endswith(kiroku.LICENSE.read_bytes()))
        notice.write_text("incomplete")
        with self.assertRaisesRegex(ValueError, "notice"):
            kiroku.verify(self.contents)

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("ROOKTURN_KIROKU_ARCHIVES"),
                         "needs the two pinned local Mac archives")
    def test_kiroku_package_real_slices_and_signature(self):
        subprocess.run([sys.executable, "-I", "-B", str(ROOT / "tools/kiroku.py"),
                        os.environ["ROOKTURN_KIROKU_ARCHIVES"], str(self.contents)], check=True)
        kiroku.verify(self.contents)
        helper = self.contents / "Helpers/kiroku"
        self.assertEqual(set(self.contents.rglob("*")), {helper, helper.parent, self.contents / "Resources",
                                                        self.contents / "Resources/kiroku-license.txt", self.notices})
        self.assertEqual(self.notices.read_bytes(), kiroku.NOTICES.read_bytes())
        self.check_notice_changes(self.notices, lambda: kiroku.verify(self.contents))
        kiroku.verify(self.contents)
        with helper.open("r+b") as f:
            f.seek(1_000_000)
            byte = f.read(1)[0]
            f.seek(-1, 1)
            f.write(bytes([byte ^ 1]))
        with self.assertRaisesRegex(ValueError, "codesign"):
            kiroku.verify(self.contents)


if __name__ == "__main__":
    unittest.main()
