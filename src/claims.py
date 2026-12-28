"""Compare planned file names for clashes and coverage.

No filesystem access. Comparisons ignore case and accent composition;
returned names keep their original case, spaces and slashes.
"""

import unicodedata


def _fold(text):
    """Fold a string for comparison: case-insensitive, NFC-composed."""
    return unicodedata.normalize("NFC", text.casefold())


def clean(path):
    """Return the NFC-normalized path, or None when it is not a usable name.

    One leading slash is allowed and one trailing slash marks a directory.
    Components equal to ".", ".." or ".git" (any case) are rejected, as are
    empty or whitespace-only names, NUL, backslashes and "//".
    """
    if not isinstance(path, str):
        return None
    if not path.strip():
        return None
    if "\x00" in path or "\\" in path or "//" in path:
        return None
    parts = path.split("/")
    if path.startswith("/"):
        parts = parts[1:]
    if path.endswith("/"):
        parts = parts[:-1]
    if not parts:
        return None
    for part in parts:
        if not part or part.casefold() in (".", "..", ".git"):
            return None
    return unicodedata.normalize("NFC", path)


def _key(cleaned):
    """Comparison key for a cleaned path: root flag plus folded components."""
    return (cleaned.startswith("/"),
            tuple(_fold(part) for part in cleaned.split("/") if part))


def clash(a, b):
    """True when two names collide, ignoring case and accent composition.

    Equal names (ignoring a final slash) clash, and so does a whole-component
    ancestor of the other, even when the ancestor looks like a file.
    """
    a_clean = clean(a)
    b_clean = clean(b)
    if a_clean is None or b_clean is None:
        return False
    a_key = _key(a_clean)
    b_key = _key(b_clean)
    if a_key == b_key:
        return True
    if a_key[0] != b_key[0]:
        return False
    short, long = (a_key, b_key) if len(a_key[1]) <= len(b_key[1]) else (b_key, a_key)
    return len(short[1]) < len(long[1]) and long[1][:len(short[1])] == short[1]


def covers(claims, path):
    """True when a claim grants the file.

    An exact file claim must match the file; a slash-ended folder claim must
    contain it. A file claim does not grant anything below it, and a folder
    claim does not grant the folder itself. Invalid claims are ignored.
    """
    target = clean(path)
    if target is None or target.endswith("/"):
        return False
    if claims is None:
        return False
    target_key = _key(target)
    for claim in claims:
        claim_clean = clean(claim)
        if claim_clean is None:
            continue
        claim_key = _key(claim_clean)
        if claim_key[0] != target_key[0]:
            continue
        if claim_clean.endswith("/"):
            if len(claim_key[1]) < len(target_key[1]) and \
                    target_key[1][:len(claim_key[1])] == claim_key[1]:
                return True
        elif claim_key == target_key:
            return True
    return False
