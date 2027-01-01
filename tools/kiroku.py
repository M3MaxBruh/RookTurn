"""Package the optional Kiroku helper without installing or running it.

Get the two light archives named below from the pinned release. Keep them in
a private folder outside the repository, then build with
ROOKTURN_KIROKU_ARCHIVES="/absolute/path/to/folder" ./build.sh
Without that setting, a normal build needs neither archive.
"""
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

VERSION = "1.4.13"
SOURCE = "https://github.com/GBMilady/kiroku/releases/tag/v" + VERSION
# SHA-256 of the complete light archives, checked before reading any member.
ARCHIVES = {
    "arm64": ("kiroku-v1.4.13-aarch64-apple-darwin.tar.gz", "448e5b0c596904c45b3a4382843638a5f93442f74fab0f5fda48c9e33f8554de"),
    "x86_64": ("kiroku-v1.4.13-x86_64-apple-darwin.tar.gz", "a26e88d30070db499b1802c6d02142cde4fe0c0cc9583bf52a00c0ef34cfc73c"),
}
LICENSE = Path(__file__).with_name("kiroku-license.txt")
IDENTIFIER = "local.rookturn.kiroku"


def notice():
    return ("Kiroku %s\n%s\n\n" % (VERSION, SOURCE)).encode() + LICENSE.read_bytes()


def binary(folder, arch):
    name, digest = ARCHIVES[arch]
    archive = folder / name
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("Missing regular Kiroku archive: " + name)
    with archive.open("rb") as f:
        data = f.read(10_000_001)
    if len(data) > 10_000_000 or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Wrong SHA-256 for " + name)
    # Read the same bytes we hashed. No archive path ever becomes a destination.
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
        def member(leaf, limit):
            wanted = name.removesuffix(".tar.gz") + "/" + leaf
            found = [m for m in package if m.name == wanted]
            if len(found) != 1 or not found[0].isreg() or not 0 < found[0].size <= limit:
                raise ValueError("Expected one regular file at " + wanted)
            return package.extractfile(found[0]).read()

        if member("LICENSE-MIT", 4096) != LICENSE.read_bytes():
            raise ValueError("The Kiroku license does not match " + name)
        return member("kiroku", 20_000_000)


def run(*args):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.returncode:
        raise ValueError("%s failed. %s" % (args[0], result.stdout.strip()[-500:]))
    return result.stdout


def check_archs(path, expected):
    if set(run("/usr/bin/lipo", "-archs", path).split()) != set(expected):
        raise ValueError("Unexpected processor types in " + path.name)


def verify(contents):
    helper = contents / "Helpers/kiroku"
    license_file = contents / "Resources/kiroku-license.txt"
    if helper.is_symlink() or not helper.is_file() or not os.access(helper, os.X_OK):
        raise ValueError("Missing executable Kiroku helper.")
    if license_file.is_symlink() or not license_file.is_file() or license_file.read_bytes() != notice():
        raise ValueError("Missing or incorrect Kiroku notice.")
    check_archs(helper, ARCHIVES)
    run("/usr/bin/codesign", "--verify", "--strict", "--all-architectures", helper)
    for arch in ARCHIVES:
        info = run("/usr/bin/codesign", "--display", "--arch", arch, "--verbose=2", helper)
        hardened = any(line.startswith("CodeDirectory ") and "runtime" in line for line in info.splitlines())
        if "Identifier=" + IDENTIFIER not in info.splitlines() or not hardened:
            raise ValueError("Unexpected Kiroku signature for " + arch)


def assemble(folder, contents):
    if not folder.is_absolute():
        raise ValueError("Set ROOKTURN_KIROKU_ARCHIVES to an absolute folder path.")
    with tempfile.TemporaryDirectory(dir=contents) as temp:
        slices = []
        for arch in ARCHIVES:
            path = Path(temp) / arch
            path.write_bytes(binary(folder, arch))
            check_archs(path, [arch])
            slices.append(path)
        helper = Path(temp) / "kiroku"
        run("/usr/bin/lipo", "-create", *slices, "-output", helper)
        helper.chmod(0o755)
        run("/usr/bin/codesign", "--force", "--sign", "-", "--identifier", IDENTIFIER, "--options", "runtime", helper)
        (contents / "Helpers").mkdir()
        with (contents / "Resources/kiroku-license.txt").open("xb") as f:
            f.write(notice())
        helper.rename(contents / "Helpers/kiroku")
    verify(contents)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: kiroku.py ARCHIVE_FOLDER CONTENTS")
    try:
        assemble(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, OSError, EOFError, tarfile.TarError) as error:
        sys.exit("Could not package Kiroku. " + str(error))
