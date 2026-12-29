"""Recognize agent usage-limit signals.

Pure functions, standard library only. No I/O and no clock access.
A time without a zone is one of this Mac's own zone, as Claude writes it.

``until`` is absolute Unix seconds. ``None`` means no evidence of a
limit. ``{"until": None}`` means definite exhaustion with no reliable
time.
"""

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# Curly / modifier apostrophes folded to a straight one. ’ ‘ ʼ
_CURLY_APOSTROPHES = ("\u2019", "\u2018", "\u02bc")


def _normalize(text):
    """Return text with curly apostrophes folded to straight ones."""
    if not isinstance(text, str):
        return ""
    for curly in _CURLY_APOSTROPHES:
        text = text.replace(curly, "'")
    return text


def _clean_lines(lines):
    """Trim whitespace, drop blanks, normalize apostrophes."""
    cleaned = []
    if isinstance(lines, (list, tuple)):
        for raw in lines:
            if isinstance(raw, str):
                text = _normalize(raw).strip()
                if text:
                    cleaned.append(text)
    return cleaned


# --- claude event ----------------------------------------------------------

# "You've hit your session limit", "... weekly limit", "... limit", a model's or a spend limit,
# and "You've hit your team's shared budget". The fast limit only ends fast mode.
HIT = re.compile(r"You've hit your (?!fast limit)(?:[^.\u00b7\n]{0,60}\blimit\b|[^.\u00b7\n]{0,60}\bshared budget\b)")


def claude(event, now=None):
    """StopFailure fields: a billing error, or an error text that begins with the words for a used-up plan.

    A rate limit without them can be a short one of the server ("not your usage limit"), so it is None.
    """
    if not isinstance(event, dict):
        return None
    said = event.get("last_assistant_message")
    said = _normalize(said).strip() if isinstance(said, str) else ""
    if event.get("error") == "billing_error" or HIT.match(said):
        return {"until": _resets(said, now)}
    return None


# --- screen text -----------------------------------------------------------

_WAIT_RE = re.compile(r"^(?:\d+\s*[.)]\s*)?(?:Stop and wait for limit to reset|Wait here, then continue automatically\b.{0,60})$")
# The other choices of the same menu: numbered when the wait option is, else by their first words.
_NUMBERED_RE = re.compile(r"^\d+\s*[.)]\s*\S")
_OTHER_CHOICE_RE = re.compile(r"^(?:Add|Ask|Buy|Don't continue automatically|Request|Switch|Upgrade|Use)\b.{0,60}$")
# The two lines at the bottom while Claude waits by itself. "Usage limit reached \u00b7 wrapping up" is still at work.
_REACHED_RE = re.compile(r"^Usage limit reached \u00b7 limit resets\b")
_CONTINUES_RE = re.compile(r"^Continuing automatically\b")
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_CLAUDE_RESET_RE = re.compile(
    r"\bresets\s+(?:at\s+)?(?:(%s)[a-z]*,?\s+(?:at\s+)?|(%s)[a-z]*\s+(\d{1,2})(?:,|\s+at)?\s+)?"
    r"(\d{1,2})(?::(\d{2}))?\s*([ap]m)\b(?:\s*\(([^()\s]+)\))?" % ("|".join(_DAYS), "|".join(_MONTHS)),
    re.IGNORECASE,
)
_CODEX_DT_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}) UTC")
_JUST_NOW = 1800  # a time of day that passed less than this many seconds ago is not tomorrow's


def _resolve_local(naive, tz):
    """Unix seconds for a wall time, or None if skipped or repeated.

    A skipped (nonexistent, spring-forward gap) time round-trips
    through UTC to a different wall time for both folds. A repeated
    (ambiguous, fall-back) time round-trips for both folds but with
    different offsets, giving two different stamps. Only an
    unambiguous, existing time gives exactly one stamp.
    Without a zone it is this Mac's.
    """
    stamps = set()
    for fold in (0, 1):
        if tz is None:
            stamp = naive.replace(fold=fold).timestamp()
            if datetime.fromtimestamp(stamp) == naive:
                stamps.add(int(stamp))
            continue
        aware = naive.replace(tzinfo=tz, fold=fold)
        utc = aware.astimezone(timezone.utc)
        if utc.astimezone(tz).replace(tzinfo=None) == naive:
            stamps.add(int(utc.timestamp()))
    if len(stamps) != 1:
        return None
    return next(iter(stamps))


def _resets(text, now):
    """The time in "resets 3:45pm", "resets Mon 12:00am" or "resets Dec 30 at 4am (America/Chicago)", or None if it is not clear."""
    match = _CLAUDE_RESET_RE.search(text)
    if not match or now is None:
        return None
    weekday, month, date, hour, minute, half, zone = match.groups()
    hour, minute = int(hour), int(minute or 0)
    if not (1 <= hour <= 12) or not (0 <= minute <= 59):
        return None
    hour24 = hour % 12 + (12 if half.lower() == "pm" else 0)
    try:
        tz = ZoneInfo(zone) if zone else None
        today = datetime.fromtimestamp(now, tz=tz).date()
        if month:
            days = [today.replace(year=today.year + n, month=_MONTHS.index(month.lower()) + 1, day=int(date)) for n in (0, 1)]
        elif weekday:
            first = (_DAYS.index(weekday.lower()) - today.weekday()) % 7
            days = [today + timedelta(days=first + n) for n in (0, 7)]
        else:
            days = [today + timedelta(days=n) for n in (-1, 0, 1)]
        stamps = [_resolve_local(datetime(d.year, d.month, d.day, hour24, minute), tz) for d in days]
    except Exception:
        return None
    if any(stamp is not None and 0 <= now - stamp < _JUST_NOW for stamp in stamps):
        return None
    return next((stamp for stamp in stamps if stamp is not None and stamp > now), None)


def _screen_claude(lines, now):
    # At the bottom, while it waits by itself.
    if len(lines) > 1 and _REACHED_RE.match(lines[-2]) and _CONTINUES_RE.match(lines[-1]):
        return {"until": _resets(lines[-2], now)}
    # Its menu: the limit, and right after it only choices, one of them to wait.
    at = max((i for i, line in enumerate(lines) if HIT.match(line)), default=None)
    if at is None:
        return None
    choices = lines[at + 1:]
    waits = [line for line in choices if _WAIT_RE.match(line)]
    if not waits:
        return None
    numbered = bool(_NUMBERED_RE.match(waits[0]))
    if not all(_NUMBERED_RE.match(x) if numbered else _WAIT_RE.match(x) or _OTHER_CHOICE_RE.match(x) for x in choices):
        return None
    return {"until": _resets(lines[at], now)}


def _screen_codex(lines, now):
    if not lines:
        return None
    last = lines[-1]
    if not last.startswith("\u25a0"):  # leading ■
        return None
    rest = last[1:].lstrip()
    if not rest.startswith("You've hit your usage limit"):
        return None
    # Definite exhaustion; only an explicit future UTC datetime is
    # a reliable time.
    match = _CODEX_DT_RE.search(last)
    if not match:
        return {"until": None}
    try:
        dt = datetime(
            int(match.group(1)), int(match.group(2)), int(match.group(3)),
            int(match.group(4)), int(match.group(5)),
            tzinfo=timezone.utc,
        )
        stamp = int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        return {"until": None}
    try:
        if stamp > now:
            return {"until": stamp}
    except TypeError:
        pass
    return {"until": None}


def screen(kind, lines, now):
    """Screen-text detection. Only the final error counts."""
    try:
        if not isinstance(kind, str):
            return None
        cleaned = _clean_lines(lines)
        kind = kind.strip().lower()
        if kind == "claude":
            return _screen_claude(cleaned, now)
        if kind == "codex":
            return _screen_codex(cleaned, now)
        return None
    except Exception:
        return None


# --- gemini event ----------------------------------------------------------

_DURATION_RE = re.compile(r"Resets in\s+(\S+)", re.IGNORECASE)
_DURATION_TOKEN_RE = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
_LEADING_JUNK = " \t\r\n\u26a0\ufe0f"  # whitespace, ⚠, variation selector


def gemini(event, now):
    """Quota reached: add a positive, fully parsed duration to now."""
    if not isinstance(event, dict):
        return None
    if event.get("terminationReason") != "ERROR":
        return None
    error = event.get("error")
    if not isinstance(error, str):
        return None
    text = error.lstrip(_LEADING_JUNK)
    if not text.startswith("Individual quota reached"):
        return None
    # Definite exhaustion; a reliable duration gives the reset time.
    match = _DURATION_RE.search(text)
    if not match:
        return {"until": None}
    token = match.group(1)
    if token.endswith("."):  # sentence punctuation, not part of the duration
        token = token[:-1]
    parsed = _DURATION_TOKEN_RE.fullmatch(token)
    if not parsed or not any(parsed.groups()):
        return {"until": None}
    seconds = (
        int(parsed.group(1) or 0) * 3600
        + int(parsed.group(2) or 0) * 60
        + int(parsed.group(3) or 0)
    )
    if seconds <= 0:
        return {"until": None}
    try:
        return {"until": int(now) + seconds}
    except (TypeError, ValueError):
        return {"until": None}


# --- grok error ------------------------------------------------------------

_SIGNIN_RE = re.compile(r"\bsign[\s\-]?in\b", re.IGNORECASE)
_REMAINING_RETRIES_RE = re.compile(
    r"\b\d+\s+(?:tries?|attempts?|retries?)\s+left\b", re.IGNORECASE
)
_LEADING_LIMIT_PHRASES = (
    "You've hit your usage limit",
    "You've hit the rate limit for your plan",
)


def grok(code, status, text):
    """Return "limit", "wait", or None for a Grok error."""
    body = _normalize(text).strip() if isinstance(text, str) else ""
    # Sign-in and remaining retries take priority.
    if _SIGNIN_RE.search(body):
        return None
    if _REMAINING_RETRIES_RE.search(body):
        return None
    if status == 402:
        return "limit"
    for phrase in _LEADING_LIMIT_PHRASES:
        if body.startswith(phrase):
            return "limit"
    if code == -32003:
        return "wait"
    return None
