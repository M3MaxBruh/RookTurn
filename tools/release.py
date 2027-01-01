#!/usr/bin/env python3
"""For the maintainer: makes, signs, checks and publishes a finished version. Nothing here goes online except publish.

    python3 tools/release.py key       builds "RookTurn Release Key", which makes the two keys. Open it by hand, once
    python3 tools/release.py make      builds this version for both processor types, asks for the signature, and checks the result
    python3 tools/release.py window    builds "Make RookTurn VERSION" for the commit that is here now: the same with a button, for a person to open
    python3 tools/release.py show      what was made, and whether it is still exactly that
    python3 tools/release.py publish   puts exactly those files on GitHub, and reads them back. Only after someone has installed and approved them

Everything is in the folder "RookTurn Release" beside this repository: the keys, and one folder for each version. RELEASE_FOLDER names another one.
To include Kiroku from the Make window, stage both pinned archives in "Kiroku VERSION" there before making that version. Finder does not inherit shell settings.
A version is made once. What was installed and approved is what goes online, so nothing is ever built again in between.
make can be given the commit it is meant for, and then makes no other. make --reserve signs with the reserve key, for the day the main key is gone.
"""
import base64
import datetime
import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PLACE = Path(os.environ.get("RELEASE_FOLDER") or ROOT.parent / "RookTurn Release")
KEYS = PLACE / "RookTurn Release Key.app"
TESTS = ["-D", "TESTING"] if os.environ.get("RELEASE_TEST_KEYS") else []      # keys that ask nobody, and no window
MOST = 20_000      # characters of notes


def stop(why):
    sys.exit("Stopped: " + why)


def run(*command, **more):
    r = subprocess.run([str(x) for x in command], capture_output=True, text=True, **more)
    if r.returncode:
        stop("%s\n%s" % (" ".join(str(x) for x in command[:3]), (r.stderr or r.stdout).strip()[-1500:]))
    return r.stdout.strip()


def about():
    return json.loads((ROOT / "src/app.json").read_text(encoding="utf-8"))


def digest(f):
    return hashlib.sha256(Path(f).read_bytes()).hexdigest()


def changes():
    """[(version, text)] from CHANGELOG.md, newest first."""
    parts = re.split(r"^## (\d+\.\d+\.\d+)\s*$", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), flags=re.M)
    return [(v, t.strip()) for v, t in zip(parts[1::2], parts[2::2])]


def notes():
    out, left = [], MOST
    for version, text in changes():
        left -= len(text) + 40
        if left < 0:
            break
        out.append({"version": version, "text": text})
    return out


def small_app(at, name, source, plist, **files):
    """An app of one Swift file or more, signed like RookTurn itself."""
    (at / "Contents/MacOS").mkdir(parents=True)
    (at / "Contents/Resources").mkdir()
    for f, text in files.items():
        (at / "Contents/Resources" / f.replace("_json", ".json")).write_text(text, encoding="utf-8")
    (at / "Contents/Info.plist").write_bytes(plistlib.dumps(dict({"CFBundleName": name, "CFBundleExecutable": name, "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "CFBundleShortVersionString": "1.0.0", "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True}, **plist)))
    with tempfile.TemporaryDirectory() as t:
        run("/usr/bin/xcrun", "swiftc", "-O", "-swift-version", "5", *source, "-Xlinker", "-S", "-Xlinker", "-x", "-file-prefix-map", "%s=." % ROOT, "-o", at / "Contents/MacOS" / name, env=dict(os.environ, TMPDIR=t))
    run("/usr/bin/codesign", "--force", "--sign", "-", "--identifier", plist["CFBundleIdentifier"], "--options", "runtime", at)


# ---------- the steps ----------
def key():
    if KEYS.exists():
        stop("%s is there already." % KEYS)
    PLACE.mkdir(mode=0o700, exist_ok=True)
    small_app(KEYS, "RookTurn Release Key", [*TESTS, ROOT / "tools/release_key.swift"], {"CFBundleIdentifier": "local.rookturn.release-key", "NSFaceIDUsageDescription": "To sign a new version."})
    print("Built %s. Open it by double-click to make the keys." % KEYS)


def sign(text, spare):
    """The signature, from the program that has the key. It asks the person, with version, build and checksum from this very text."""
    r = subprocess.run([str(KEYS / "Contents/MacOS/RookTurn Release Key"), "sign-reserve" if spare else "sign", str(text)], stdout=subprocess.PIPE, text=True)
    if r.returncode:
        stop("it was not signed, so there is no release.")
    return json.loads(r.stdout)


def check(folder):
    """The app's own code reads update.json and accepts the zip, as an app does that has the same keys and an older version."""
    with tempfile.TemporaryDirectory(dir=PLACE) as t:
        app, a = Path(t) / "RookTurn.app", about()
        small_app(app, "RookTurn", ["-parse-as-library", "-D", "NOMAIN", ROOT / "src/Dashboard.swift", ROOT / "src/Updates.swift", ROOT / "tools/release_check.swift"], {"CFBundleIdentifier": a["id"]}, app_json=json.dumps(dict(a, version="0.0.0", build=0, release=True)))
        r = subprocess.run([str(app / "Contents/MacOS/RookTurn"), str(folder)], capture_output=True, text=True, env=dict(os.environ, BOARD_DATA=t + "/data"))
        if r.returncode or not r.stdout.startswith("accepted "):
            stop("the app would not accept this release. " + (r.stdout + r.stderr).strip())
        return r.stdout.strip()


def window():
    version, commit, app = about()["version"], ready(), PLACE / ("Make RookTurn %s.app" % about()["version"])
    shutil.rmtree(app, ignore_errors=True)      # an earlier one was for another commit
    small_app(app, "Make RookTurn", [*TESTS, ROOT / "tools/release_make.swift"], {"CFBundleIdentifier": "local.rookturn.release-make"}, what_json=json.dumps({"tool": str(ROOT / "tools/release.py"), "commit": commit, "version": version, "folder": str(PLACE)}))
    print("Built %s, for commit %s. The person who has the key opens it." % (app, commit))


def ready(spare=False):
    """The commit that is here now, if a version can be made from it."""
    a = about()
    version = a["version"]
    if run("git", "-C", ROOT, "status", "--porcelain"):
        stop("there are changes that are not committed.")
    if not changes() or changes()[0][0] != version:
        stop("the newest entry of CHANGELOG.md is not %s." % version)
    if not KEYS.exists() or not (PLACE / "public.json").exists():
        stop("there are no keys yet. Start with: python3 tools/release.py key")
    mine = json.loads((PLACE / "public.json").read_text(encoding="utf-8"))
    if not spare and a.get("update_keys") != mine:
        stop("update_keys in src/app.json are not the two keys in public.json.")
    if (PLACE / version).exists():
        stop("%s was already made, and a version is made only once. If nobody has it yet, put its folder in the Trash first." % version)
    return run("git", "-C", ROOT, "rev-parse", "HEAD")


def build_environment(version):
    """A version-specific folder opts the Finder build in without a shell setting."""
    env = os.environ.copy()
    archives = PLACE / ("Kiroku " + version)
    if os.path.lexists(archives):
        env.setdefault("ROOKTURN_KIROKU_ARCHIVES", str(archives.absolute()))
    return env


def make(wanted=None, spare=False):
    commit = ready(spare)
    if wanted and commit != wanted:
        stop("the source has changed since this was prepared. It was meant for %s, and here is %s now." % (wanted[:7], commit[:7]))
    a = about()
    version, at = a["version"], PLACE / a["version"]
    env = build_environment(version)
    run(ROOT / "build.sh", "--release", cwd=ROOT, env=env)
    app = ROOT / "dist" / (a["name"] + ".app")
    if set(run("/usr/bin/lipo", "-archs", app / "Contents/MacOS" / a["name"]).split()) != {"arm64", "x86_64"}:
        stop("the app is not for both processor types.")
    if "ROOKTURN_KIROKU_ARCHIVES" in env:
        import kiroku
        try:
            kiroku.verify(app / "Contents")
        except (OSError, ValueError) as error:
            stop("Kiroku did not pass the release check. " + str(error))
    build = json.loads((app / "Contents/Resources/app.json").read_text(encoding="utf-8"))["build"]
    work = Path(tempfile.mkdtemp(prefix=".making-", dir=PLACE))
    try:
        zipped = work / ("%s-%s.zip" % (a["name"], version))
        run("/usr/bin/ditto", "-c", "-k", "--norsrc", "--noextattr", "--keepParent", app, zipped, env=dict(os.environ, TZ="UTC"))      # a zip holds local times
        said = {"format": 1, "app": a["id"], "version": version, "build": build, "macos": plistlib.loads((app / "Contents/Info.plist").read_bytes())["LSMinimumSystemVersion"], "date": datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
                "file": zipped.name, "size": zipped.stat().st_size, "sha256": digest(zipped), "notes": notes()}
        text = work / "to-sign.json"
        text.write_text(json.dumps(said, ensure_ascii=False), encoding="utf-8")
        print("Version   %s\nBuild     %d\nCommit    %s\nFile      %s, %d bytes\nSHA-256   %s\n\nmacOS asks for the signature now. Only confirm it if you have just started this." % (version, build, commit, zipped.name, said["size"], said["sha256"]), flush=True)
        (work / "update.json").write_text(json.dumps({"signed": base64.b64encode(text.read_bytes()).decode(), "signatures": [sign(text, spare)]}), encoding="utf-8")
        if (work / "update.json").stat().st_size > 65_536:
            stop("update.json is too large for the app.")
        print(check(work))
        text.unlink()
        (work / "notes.md").write_text("%s\n\nHow to install it, and what macOS asks at the first opening, is in the [README](https://github.com/M3MaxBruh/RookTurn#download-it). Earlier versions are in [What changed](https://github.com/M3MaxBruh/RookTurn/blob/main/CHANGELOG.md).\n" % changes()[0][1], encoding="utf-8")
        (work / "made.json").write_text(json.dumps({"version": version, "build": build, "commit": commit, "files": {f: digest(work / f) for f in (zipped.name, "update.json", "notes.md")}}, indent=1), encoding="utf-8")
        work.rename(at)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("Made %s. Install the app from the zip there and try it. Then: python3 tools/release.py publish" % at)


def show():
    """The made version, if every byte is still as it was."""
    version = about()["version"]
    at = PLACE / version
    if not (at / "made.json").exists():
        stop("%s has not been made." % version)
    made = json.loads((at / "made.json").read_text(encoding="utf-8"))
    for f, sha in made["files"].items():
        if not (at / f).is_file() or digest(at / f) != sha:
            stop("%s is not what was made and tried." % f)
    print("%s, build %d, commit %s" % (made["version"], made["build"], made["commit"]))
    print("\n".join("%s  %s" % (sha, f) for f, sha in made["files"].items()))
    return at, made


def publish():
    at, made = show()
    tag, address, commit = "v" + made["version"], about()["updates"], made["commit"]
    repo, zipped = "/".join(urllib.parse.urlsplit(address).path.strip("/").split("/")[:2]), next(f for f in made["files"] if f.endswith(".zip"))
    print(check(at))
    gh = lambda *a: run("gh", *a)
    if json.loads(gh("api", "repos/%s/compare/%s...main" % (repo, commit)))["status"] not in ("ahead", "identical"):
        stop("the source of this version is not on GitHub's main branch yet. Push it first.")
    # as a draft first: once it is public, nothing about it can be changed any more
    gh("release", "create", tag, "--repo", repo, "--draft", "--target", commit, "--title", "RookTurn " + made["version"], "--notes-file", at / "notes.md", at / zipped, at / "update.json")
    gh("release", "edit", tag, "--repo", repo, "--draft=false", "--latest")
    web = os.environ.get("RELEASE_TEST_ADDRESS") or address      # only for the tests
    for f, url in ((zipped, "%s/download/%s/%s" % (web, tag, urllib.parse.quote(zipped))), ("update.json", web + "/latest/download/update.json")):
        for n in range(12):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "RookTurn"}), timeout=60) as r:
                    if hashlib.sha256(r.read()).hexdigest() == made["files"][f]:
                        break
            except OSError:
                pass
            time.sleep(float(os.environ.get("RELEASE_TEST_WAIT", "5")))
        else:
            stop("it is public, but %s cannot be read back as it was made. Look at %s now." % (f, address))
    print("%s is public, and what GitHub gives out is exactly what was made." % tag)


if __name__ == "__main__":
    words = sys.argv[1:]
    do = {("key",): key, ("window",): window, ("make",): make, ("make", "--reserve"): lambda: make(spare=True), ("show",): show, ("publish",): publish}.get(tuple(words))
    if not do and len(words) == 2 and words[0] == "make" and re.fullmatch("[0-9a-f]{40}", words[1]):
        do = lambda: make(words[1])
    do() if do else sys.exit(__doc__)
