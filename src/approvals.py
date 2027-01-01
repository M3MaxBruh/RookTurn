"""What agents need the owner's permission for: commands and changes their tools ask about, and questions read from their screens.

Requests arrive in two ways. Claude Code and Codex run permission_hook.py, which waits here for the answer. Everything else is
read from the hidden terminal: whether to trust a folder, Claude's own warning and countdown, and questions that only the
agent's window can answer.

Answers arrive in one way only: through Door, a private socket that takes them from the app's own window and from nothing else.
There is no web address for them, because agents can run commands and could call it.

No answer means no.
"""
import collections
import ctypes
import hashlib
import json
import os
import re
import secrets
import shlex
import socket
import struct
import threading
import time
import unicodedata

import limits

DAY = 86400              # seconds an ordinary request waits
HOOK_LIMIT = DAY + 60    # what the tools are told, so that the app's own no always comes first
LONGEST = 200_000        # characters of a request the page can show whole; a longer one is left to the agent's own window
MOST = 20                # requests one agent can have waiting
STEADY = 3               # seconds a question stays on a screen before it counts as one for the window
GONE = 1                 # seconds a question is away from the screen before it counts as answered there
READ = 3                 # seconds an Allow waits for the tool's own question, which may carry a warning
STEPS = ("Click Show. Codex's window says \"Hooks need review\". Press Return.",
         "Mark PermissionRequest with the arrow keys, if it isn't marked already, and press Return. Do not press T in this list: it trusts everything.",
         "Find the hook whose command is the same as the one below. If there are several, the arrow keys show each.",
         "Press T only on that one. If none is the same, trust nothing.", "Press Esc twice. Then you can close the window.")
OWN = {"AskUserQuestion", "ExitPlanMode", "EnterPlanMode"}      # these ask more than yes or no

NO = "The owner of this project said no. Do not do it another way. If it matters, ask with ask_owner."
LATE = "Nobody answered in time, so this was denied. If it matters, ask with ask_owner."
MANY = "Too many of your requests are waiting already, so this was denied. Wait for the owner to answer those."
OVER = "That request is no longer waiting. Nothing was allowed."
CHANGED = "That request has just changed, so nothing was allowed. Look at it again."


# ---------- showing a request exactly as it is ----------
BLANK = set("\u00ad\u034f\u115f\u1160\u17b4\u17b5\u180e\u2800\u3164\uffa0") | {chr(c) for c in (*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0))}


def hides(ch):
    return ch not in "\n\t" and (ch in BLANK or unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") or unicodedata.category(ch) == "Zs" and ch != " ")


def lookalikes(word):
    """Letters of another alphabet inside a word that also has Latin ones, such as a Cyrillic a in cat."""
    if word.isascii() or not re.search("[A-Za-z]", word):
        return word
    return "".join("[U+%04X]" % ord(ch) if not ch.isascii() and unicodedata.name(ch, "").split(" ")[0] in ("CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC", "FULLWIDTH", "MATHEMATICAL") else ch for ch in word)


def plain(text, command=False):
    """(the text with everything invisible or misleading spelled out, whether there was any)"""
    out = "".join("[U+%04X]" % ord(ch) if hides(ch) else ch for ch in str(text))
    if command:
        out = re.sub(r"\w+", lambda m: lookalikes(m[0]), out)
        out = re.sub(r" {40,}(?=\S)", lambda m: " [%d spaces] " % len(m[0]), out)      # what follows would be far off to the right, or far down
        out = re.sub(r"\n(?:[ \t]*\n){6,}(?=[ \t]*\S)", lambda m: "\n[%d empty lines]\n" % (m[0].count("\n") - 1), out)
    return out, out != str(text)


def describe(d):
    """What a tool's hook says it wants, in the page's terms. None if only its own window should ask."""
    tool, given = str(d.get("tool_name") or "a tool"), d.get("tool_input")
    given = dict(given) if isinstance(given, dict) else {"input": given}
    if tool in OWN:
        return None
    said, path = "", str(given.get("file_path") or given.get("notebook_path") or "")
    minus, plus = (lambda t: "\n".join("- " + x for x in str(t).split("\n"))), (lambda t: "\n".join("+ " + x for x in str(t).split("\n")))
    if tool in ("Bash", "apply_patch") and given.get("command"):
        text = given.pop("command")
        text = text if isinstance(text, str) else shlex.join(map(str, text)) if isinstance(text, list) else json.dumps(text)
        said, key = str(given.pop("description", None) or ""), text
        if tool == "Bash":
            free = given.pop("dangerouslyDisableSandbox", None) is True or given.get("sandbox_permissions") == "require_escalated"
            if free:
                given.pop("sandbox_permissions", None)
            kind, title = "command", "Run a command" + (" outside the sandbox" if free else "") + (" in the background" if given.pop("run_in_background", None) is True else "")
        else:
            kind, title = "edit", "Change files"
        given.pop("timeout", None)
    elif tool in ("Edit", "MultiEdit", "Write") and path:
        parts, key = [path], path
        if tool == "Write":
            parts.append(plus(given.pop("content", "")))
        for e in given.pop("edits", None) or ([given] if tool == "Edit" else []):
            parts.append(minus(e.get("old_string", "")) + "\n" + plus(e.get("new_string", "")))
            if e.get("replace_all"):
                parts.append("[everywhere in the file]")
        kind, title, text = "edit", "Write a whole file" if tool == "Write" else "Change a file", "\n\n".join(parts)
        given = {k: v for k, v in given.items() if k not in ("file_path", "old_string", "new_string", "replace_all")}
    else:
        kind, title, text, key = "tool", "Use another tool", tool + "\n\n" + json.dumps(given, indent=2, ensure_ascii=False), tool.split("__")[-1]
        given = {}
    more = {k: v for k, v in given.items() if v not in (None, False, "", [], {})}
    if more:      # nothing it was given stays unsaid
        text += "\n\n" + "\n".join("[%s: %s]" % (k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in more.items())
    if len(text) > LONGEST:
        return None
    text, odd = plain(text, kind == "command")
    said = plain(said)[0]
    return {"kind": kind, "title": title, "text": text, "odd": odd, "said": said if len(said) <= 2000 else said[:2000] + " (shortened)", "key": squeeze(key)}


# ---------- reading a question from a screen ----------
MARK = re.compile(r"^([\s│|]*)([❯›>])(\s+)(\S.*?)\s*$")
OPT_NUM = re.compile(r"^(\d+)[.)]\s+(\S.*)$")
SEND_HINT = re.compile(r"\benter(?: to)? send\b|[↵⏎]\s*send\b", re.I)
MENU_HINT = re.compile(
    r"\b(enter(?: to)? (?:confirm|continue|select|submit|choose|review|details)|"
    r"enter (?:confirm|review|details)|"
    r"tab to amend|navigate|↑/↓|↓/↑|"
    r"esc(?: to)? (?:cancel|quit|skip|close|back))\b",
    re.I,
)
STRONG_MENU_HINT = re.compile(
    r"\b(enter(?: to)? (?:confirm|continue|select|submit|choose|review|details)|"
    r"enter (?:confirm|review|details)|"
    r"tab to amend|navigate|↑/↓|↓/↑|"
    r"esc(?: to)? (?:quit|skip|close|back))\b",
    re.I,
)
STATUS_BAR = re.compile(
    r"^(?:\?\s*for shortcuts\b|shift\+tab\b|ctrl\+|auto\s*·|.*·\s*gemini\b|.*context left\b|↑|↓)",
    re.I,
)
WORKING_LINE = re.compile(r"\besc to interrupt\b|^[•⏺■⎿✗]", re.I)
PERM_YES = re.compile(r"^(?:\d+[.)]\s*)?(yes|allow|approve|run|proceed|continue|trust|accept|confirm|wait here)\b", re.I)
PERM_NO = re.compile(r"^(?:\d+[.)]\s*)?(no|deny|cancel|reject|exit|quit|skip|decline|abort|don['’]t|stop and wait)\b", re.I)
PERM_ASK = re.compile(r"(\?\s*$|requesting permission\b|needs permission\b|^reason:|allow\b|run this\b|do you want\b|would you like\b|trust\b)", re.I)
GEMINI_PERM_ASK = re.compile(
    r"(?:^reason:|requesting permission\b|needs permission\b|run this command\??$|"
    r"allow (?:creation|editing|modification|deletion|writing|reading|changes|access|execution|running|this (?:command|file|action|tool))\b)",
    re.I,
)
REQUESTING_PERM = re.compile(
    r"(?:^reason:|^bash command$|\b(?:requesting permission|needs permission|run this command|run command|allow creation|deny creation|allow edit|allow write|"
    r"would you like to run|do you want to proceed|allow this host|always allow|persist to)\b)",
    re.I,
)
TRUST_ASK = re.compile(
    r"^(?:trust this (?:folder|directory|workspace)\??|"
    r"do you trust (?:the (?:contents|files) of )?this (?:folder|directory|workspace)\??|"
    r"quick safety check:.*\btrust\b.*\??)$",
    re.I,
)
TRUST_YES = re.compile(
    r"^(?:\d+[.)]\s*)?yes,\s*(?:i trust this (?:folder|directory|workspace)|trust this (?:folder|directory|workspace)|continue|proceed)\.?$",
    re.I,
)
TRUST_NO = re.compile(
    r"^(?:\d+[.)]\s*)?no,\s*(?:exit|quit|don['’]t trust.*)\.?$",
    re.I,
)
LIMIT = re.compile(r"automatically (?:block|deny|reject|cancel)\b.*?\bin (\d+):(\d\d)", re.I)
DECLINED_LINE = re.compile(r"^\s*⎿\s+User (?:declined|cancelled|canceled|rejected)\b", re.I)
INTERRUPTED_LINE = re.compile(r"^\s*⎿\s+Interrupted\s*[·•\-—]\s*What should\b.*\bdo instead\?\s*$", re.I)
EMPTY_PROMPT = re.compile(r"^\s*[>❯›]\s*(?:Type your message.*)?$", re.I)


def squeeze(text):
    """Without spaces, line ends and the bar beside a quoted text, so that a line broken somewhere else still counts as the same."""
    return re.sub(r"[\s│]", "", text)


def ruled(line, what="─"):
    return len(line.strip()) > 10 and set(line.strip()) <= set(what)


class Menu:
    """A choice between lines, one of them marked: how all three tools ask."""
    def __init__(self, above, options, chosen, line, numbered=False, strong_hint=False):
        self.above, self.options, self.chosen, self.line = above, options, chosen, line      # line: the marked one as it is on the screen
        self.numbered, self.strong_hint = numbered, strong_hint
        self.at = time.time()      # a countdown counts from when it was read
        self.ask = next((x.strip() for x in reversed(above) if x.strip()), "")
        body = [x.strip(" │|") for x in above if x.strip(" │|") and not ruled(x, "─╌") and not LIMIT.search(x)][-20:]
        self.body_hash = hashlib.sha256(squeeze("".join(body)).encode()).hexdigest()[:16]
        self.id = (self.ask if not LIMIT.search(self.ask) else "", tuple(options), self.body_hash)
        self.text = squeeze("".join(above))

    def option(self, word):
        """The place of the only option that begins with this word, or None."""
        found = [i for i, x in enumerate(self.options) if re.match(r"(?:\d+[.)]\s*)?%s\b" % word, x, re.I)]
        return found[0] if len(found) == 1 else None


def _trust_places(above, folder):
    """Folder paths appearing as the explicit subject of a folder-trust dialog (never inside commands or subpaths)."""
    raw_lines = [x.strip(" │|") for x in above if x.strip(" │|") and not ruled(x, "─╌")]
    found = []
    for target in dict.fromkeys((folder, os.path.realpath(folder))):
        sq = squeeze(target)
        if not sq:
            continue
        for i, line in enumerate(raw_lines):
            cleaned = re.sub(r"^(?:you are in|folder:|directory:|workspace:)\s+", "", line, flags=re.I)
            if any(squeeze(cleaned + "".join(raw_lines[i + 1:i + k])) == sq for k in range(1, min(5, len(raw_lines) - i + 1))):
                found.append(target)
                break
    return found


def _is_folder_trust(m, folder):
    """True only for an explicit, known folder-trust prompt for this project folder (never commands or file edits)."""
    if not isinstance(m, Menu) or not m.strong_hint:
        return []
    yes, no = m.option("yes"), m.option("no")
    if yes is None or no is None or len(m.options) > 3:
        return []
    if not (TRUST_YES.match(m.options[yes]) and TRUST_NO.match(m.options[no])):
        return []
    raw_above = [x.strip(" │|") for x in m.above if x.strip(" │|") and not ruled(x, "─╌")]
    if any(REQUESTING_PERM.search(x) for x in raw_above) or any(REQUESTING_PERM.search(x) for x in m.options):
        return []
    places = _trust_places(m.above, folder)
    if not places:
        return []
    if not any(TRUST_ASK.match(x) for x in raw_above):
        return []
    return places


def _is_gemini_permission(m):
    """True for a genuine Gemini command or file permission menu (not an ambiguous generic menu)."""
    if not isinstance(m, Menu) or not m.numbered:
        return False
    has_perm_pair = any(PERM_YES.match(x) for x in m.options) and any(PERM_NO.match(x) for x in m.options)
    if not has_perm_pair:
        return False
    above_tail = [x.strip(" │|") for x in m.above if x.strip(" │|") and not ruled(x, "─╌")][-6:]
    return any(GEMINI_PERM_ASK.search(x) for x in above_tail)


class Interrupted:
    """Gemini stopped after the owner declined a tool call and waits at its idle prompt for the next instruction."""
    def __init__(self, key_id):
        self.id = key_id
        self.above, self.options, self.chosen, self.line, self.ask, self.text = (), (), 0, "", "", ""
        self.at = time.time()


def _footer_info(lines_after):
    """Inspect lines below a candidate menu: (is_live_at_bottom, has_menu_hint, has_strong_hint)."""
    non_empty = []
    for raw in lines_after:
        s = raw.strip(" │|")
        if not s or ruled(raw, "─╌╰╯╭╮"):
            continue
        if SEND_HINT.search(s) or WORKING_LINE.search(s) or MARK.match(raw):
            return False, False, False
        non_empty.append(s)
    if len(non_empty) > 4:
        return False, False, False
    has_hint = False
    has_strong = False
    for s in non_empty:
        if MENU_HINT.search(s):
            has_hint = True
            if STRONG_MENU_HINT.search(s):
                has_strong = True
        elif STATUS_BAR.match(s):
            continue
        else:
            return False, False, False
    return True, has_hint, has_strong


def _above_block(lines, first_opt):
    above = []
    for x in reversed(lines[max(0, first_opt - 45):first_opt]):
        if ruled(x):
            break
        above.insert(0, x)
    return above


def _parse_numbered(lines, at, m, left, num_m):
    """Parse consecutive numbered options (1., 2., ...) around line at, supporting column-zero wrapped continuations."""
    at_num = int(num_m[1])

    def at_opt(i):
        if not (0 <= i < len(lines)):
            return None
        x = lines[i]
        if i == at:
            return at_num, m[4]
        if x[:left].strip(" │|") != "" or ruled(x, "─╌"):
            return None
        rest = x[left:].rstrip()
        nm = OPT_NUM.match(rest)
        return (int(nm[1]), rest) if nm else None

    opt_starts = [(at, at_num, m[4])]
    want, cur = at_num - 1, at - 1
    while want >= 1 and cur >= 0:
        found, blanks = None, 0
        for j in range(cur, max(-1, cur - 20), -1):
            raw = lines[j]
            s = raw.strip(" │|")
            if ruled(raw, "─╌") or (j != at and MARK.match(raw)):
                break
            if not s:
                blanks += 1
                if blanks > 1:
                    break
                continue
            got = at_opt(j)
            if got:
                if got[0] == want:
                    found = (j, got[0], got[1])
                break
        if not found:
            break
        opt_starts.insert(0, found)
        cur = found[0] - 1
        want -= 1

    want, cur = at_num + 1, at + 1
    while cur < len(lines):
        found, blanks = None, 0
        for j in range(cur, min(len(lines), cur + 20)):
            raw = lines[j]
            s = raw.strip(" │|")
            if ruled(raw, "─╌") or MARK.match(raw):
                break
            if not s:
                blanks += 1
                if blanks > 1:
                    break
                continue
            got = at_opt(j)
            if got:
                if got[0] == want:
                    found = (j, got[0], got[1])
                break
        if not found:
            break
        opt_starts.append(found)
        cur = found[0] + 1
        want += 1

    if len(opt_starts) < 2 or opt_starts[0][1] != 1:
        return None

    last = opt_starts[-1][0]
    had_col0_wrap = any(
        any(lines[k].strip(" │|") and lines[k][:left].strip(" │|") != "" for k in range(opt_starts[p][0] + 1, opt_starts[p + 1][0]))
        for p in range(len(opt_starts) - 1)
    )
    j = last + 1
    while j < len(lines) and j <= opt_starts[-1][0] + 6:
        raw = lines[j]
        s = raw.strip(" │|")
        if not s or ruled(raw, "─╌╰╯╭╮") or MARK.match(raw) or SEND_HINT.search(s) or WORKING_LINE.search(s) or MENU_HINT.search(s) or STATUS_BAR.match(s):
            break
        if raw[:left].strip(" │|") == "" and raw[left:].startswith(" "):
            last = j
            j += 1
            continue
        if had_col0_wrap and _footer_info(lines[j + 1:])[0]:
            last = j
            j += 1
            continue
        break

    live, has_hint, has_strong = _footer_info(lines[last + 1:])
    if not live:
        return None

    options = []
    for idx, (start_i, _, first_text) in enumerate(opt_starts):
        end_i = opt_starts[idx + 1][0] if idx + 1 < len(opt_starts) else last + 1
        parts = [first_text]
        for k in range(start_i + 1, end_i):
            seg = lines[k].strip(" │|")
            if seg:
                parts.append(seg)
        options.append((start_i, " ".join(parts)))

    above = _above_block(lines, options[0][0])
    above_tail = [x.strip(" │|") for x in above if x.strip(" │|") and not ruled(x, "─╌")][-4:]
    has_perm_pair = any(PERM_YES.match(x) for _, x in options) and any(PERM_NO.match(x) for _, x in options)
    has_ask = any(PERM_ASK.search(x) for x in above_tail)
    if not (has_strong or (has_hint and (has_perm_pair or has_ask)) or (not has_hint and has_perm_pair and has_ask)):
        return None
    chosen = next(i for i, (row_i, _) in enumerate(options) if row_i == at)
    return Menu(above, [x for _, x in options], chosen, lines[at].strip(" │|"), numbered=True, strong_hint=has_strong)


def menu(lines):
    """The live question at the bottom of this screen, or None. Input boxes and quoted transcript menus never count."""
    for at in range(len(lines) - 1, -1, -1):
        m = MARK.match(lines[at])
        if not m:
            continue
        left = len(m[1]) + len(m[2]) + len(m[3])      # where the text of every option begins
        num_m = OPT_NUM.match(m[4])
        if num_m:
            parsed = _parse_numbered(lines, at, m, left, num_m)
            if parsed:
                return parsed
            continue

        def text(i):
            x = lines[i] if 0 <= i < len(lines) else ""
            if x[:left].strip(" │|") != "" or not x[left:].strip() or ruled(x, "─╌"):
                return None
            s = x.strip(" │|")
            if i != at and (SEND_HINT.search(s) or MENU_HINT.search(s) or STATUS_BAR.match(s) or WORKING_LINE.search(s) or MARK.match(x)):
                return None
            return x[left:].rstrip()

        first, last = at, at
        while text(first - 1):
            first -= 1
        while text(last + 1):
            last += 1
        rows = [m[4] if i == at else text(i) for i in range(first, last + 1)]
        options = [(i, x) for i, x in enumerate(rows, first) if not x.startswith(" ")]      # further in: the rest of the option above it
        if any(OPT_NUM.match(x) for _, x in options):
            continue
        if len(options) < 2 or not any(i == at for i, _ in options):
            continue
        live, has_hint, has_strong = _footer_info(lines[last + 1:])
        if not (live and has_hint):
            continue
        above = _above_block(lines, options[0][0])
        above_tail = [x.strip(" │|") for x in above if x.strip(" │|") and not ruled(x, "─╌")][-4:]
        all_start_cap = all(x[:1].isupper() or x[:1] == "[" for _, x in options)
        is_hook_rows = all(ROWS.match(x) for _, x in options)
        is_limit_menu = any(re.search("wait for limit to reset|wait here, then continue", x, re.I) for _, x in options)
        has_perm_pair = any(PERM_YES.match(x) for _, x in options) and any(PERM_NO.match(x) for _, x in options)
        has_ask = any(PERM_ASK.search(x) for x in above_tail)
        if not (all_start_cap and (is_hook_rows or is_limit_menu or (has_perm_pair and (has_strong or has_ask)) or (has_strong and has_ask and all(len(x) <= 80 for _, x in options)))):
            continue
        return Menu(above, [x for _, x in options], [i for i, _ in options].index(at), lines[at].strip(" │|"), numbered=False, strong_hint=has_strong)
    return None


def interrupted(lines):
    """Live Gemini post-denial interruption waiting at its idle prompt for the next instruction, or None."""
    i = len(lines) - 1
    saw_chrome = False
    saw_empty_prompt = False
    chrome_lines = 0
    while i >= 0:
        raw = lines[i]
        s = raw.strip(" │|")
        if not s:
            i -= 1
            continue
        if WORKING_LINE.search(s) and not INTERRUPTED_LINE.match(raw) and not DECLINED_LINE.match(raw):
            return None
        if ruled(raw, "─╌"):
            saw_chrome = True
            chrome_lines += 1
            i -= 1
            continue
        if STATUS_BAR.match(s) and chrome_lines < 6:
            saw_chrome = True
            chrome_lines += 1
            i -= 1
            continue
        if not saw_empty_prompt and EMPTY_PROMPT.match(raw) and chrome_lines < 6:
            saw_empty_prompt = True
            saw_chrome = True
            chrome_lines += 1
            i -= 1
            continue
        break
    if not saw_chrome or i < 1 or not INTERRUPTED_LINE.match(lines[i]):
        return None
    above = []
    found_declined = False
    for j in range(i - 1, max(-1, i - 6), -1):
        s = lines[j].strip(" │|")
        if not s:
            if found_declined:
                break
            continue
        if ruled(lines[j], "─╌"):
            break
        above.insert(0, s)
        if DECLINED_LINE.match(lines[j]):
            found_declined = True
        elif found_declined:
            break
    if not found_declined:
        return None
    key_hash = hashlib.sha256(squeeze("".join(above + [lines[i].strip()])).encode()).hexdigest()[:16]
    return ("interrupted", key_hash)


HEADS = re.compile(r"hooks need review$|lifecycle hooks from\b", re.I)      # the first page on which Codex has its hooks reviewed, and the list
KEYS = re.compile(r"\besc \w+$", re.I)      # the last line of each of these pages, such as: t trust · esc back
ROWS = re.compile(r"\w+ +\d|\[.\] ")      # in the list: an event and how many hooks it has. On its page: a hook and whether it is on


def reviewing(lines):
    """Whether Codex's review of hooks is on this screen: its first page, the list, or the hooks of one event, where there is no menu.

    Only the page that is showing counts. What is left above another question does not.
    """
    rows = [(i, x.strip()) for i, x in enumerate(lines) if x.strip()]
    if not rows or not KEYS.search(rows[-1][1]):
        return False
    for n in range(len(rows) - 2, -1, -1):
        at, row = rows[n]
        if KEYS.search(row):      # another page ends here, so anything above is older
            return False
        if HEADS.match(row) or re.match(r"\w+ hooks$", row) and re.match(r"\d+ hooks? needs? review|turn hooks on or off", rows[n + 1][1], re.I):
            m = menu(lines[at:])
            return not m or all(ROWS.match(x) for x in m.options) or any("review hooks" in x.lower() for x in m.options)
    return False


def warning(m, key):
    """(the tool's own warning about this request, seconds left on its countdown or None). Both stand below the request itself."""
    lines = [x for x in m.above[:-1] if x.strip() and not ruled(x, "─╌")]
    ends = [i + 1 for i in range(len(lines)) for j in range(i, -1, -1) if squeeze("".join(lines[j:i + 1])) == key]
    tail = key[-60:]
    ends = ends[-1:] or [i + 1 for i in range(len(lines)) if squeeze("".join(lines[:i + 1])).endswith(tail)][:1]
    if not ends:
        return "", None
    said, left = [], None
    for x in lines[ends[0]:]:
        x = x.strip(" │|")
        t = LIMIT.search(x)
        if t:
            left = int(t[1]) * 60 + int(t[2])
        else:
            said.append(x)
    return plain(" ".join(said))[0].strip(), left


# ---------- the requests ----------
class Request:
    def __init__(self, num, agent, kind, title, text, source, odd=False, said="", key="", expires=None, why="", id=None, steps=()):
        self.num, self.agent, self.kind, self.title, self.text, self.odd, self.said, self.key = num, agent, kind, title, text, odd, said, key
        self.source, self.expires, self.why, self.id = source, expires, why, id      # source: hook, screen, notice or slow
        self.warning, self.created, self.seen, self.missing = "", time.time(), False, 0.0
        self.last = expires      # when it ends if the tool has no countdown of its own
        self.choice = self.outcome = None
        self.given, self.busy, self.places, self.steps = None, False, (), steps      # steps: what the owner does in its window

    def mark(self):
        """Stands for what the page shows. An Allow counts only for this."""
        return hashlib.sha256(json.dumps([self.num, self.agent, self.kind, self.title, self.text, self.odd, self.said, self.warning]).encode()).hexdigest()[:24]


class Approvals:
    """Everything here is under the board's own lock."""
    def __init__(self, board, notify, slow_after=90):
        self.board, self.notify, self.slow_after = board, notify, slow_after
        self.waiting, self.settled = collections.defaultdict(list), collections.defaultdict(lambda: collections.deque(maxlen=10))
        self.screens = {}      # (project, agent) -> [menu, since when]
        self.refused = {}      # (project, agent) -> [what OpenRouter answered or None, since when]
        self.hits = {}         # (project, agent) -> [what limits.py found on its screen, since when]
        self.tries = collections.Counter()      # (project, agent) -> how often it was let try again

    # ---------- keeping the list ----------
    def of(self, pid, agent, source=None):
        return [r for r in self.waiting[pid] if r.agent == agent and source in (None, r.source)]

    def add(self, pid, agent, **what):
        b = self.board
        b.run("UPDATE projects SET asked=asked+1 WHERE id=?", pid)
        r = Request(b.one("SELECT asked FROM projects WHERE id=?", pid)["asked"], agent, **what)
        self.waiting[pid].append(r)
        self.notify("%s needs your approval" % b.name(pid, agent), "%s: %s" % (b.project(pid)["name"], r.title), pid)
        b.changed()
        return r

    def settle(self, pid, r, outcome=None):
        """Take it off the list. Without an outcome it was only a hint, and leaves no trace."""
        if r not in self.waiting[pid]:
            return
        self.waiting[pid].remove(r)
        r.outcome = outcome or "window"
        if outcome:
            self.settled[pid].appendleft({"num": r.num, "agent": r.agent, "title": r.title, "outcome": outcome, "at": time.time(), "key": r.key})
        key = (pid, r.agent)
        if key in self.screens:
            self.screens[key][1] = time.time()      # if the same question is still there, it has to be steady again
        self.board.changed()

    def view(self, pid):
        """(what waits, what was settled), as the contract has it."""
        out = []
        for r in self.waiting[pid]:
            why = dict({"answer": r.why} if r.why else {}, **({} if self.board.runs_hidden(pid, r.agent) else {"show": "It is not running."}))
            out.append({"num": r.num, "agent": r.agent, "kind": r.kind, "title": r.title, "text": r.text, "odd": r.odd, "said": r.said, "warning": r.warning, "steps": list(r.steps), "folder": self.board.project(pid)["path"],
                        "created": r.created, "expires": r.expires, "mark": r.mark(), "can": {"answer": not r.why, "show": "show" not in why}, "why": why})
        return out, [{k: v for k, v in s.items() if k != "key"} for s in self.settled[pid]]

    def mood(self, pid, agent):
        """(state, detail) for an agent that waits for the owner, or None."""
        mine = self.of(pid, agent)
        if not mine:
            return None
        if any(r.kind == "trust" for r in mine):
            return "trust", "Asks whether you trust this folder"
        return "approve", "Needs your approval" if any(not r.why for r in mine) else "Needs an answer in its window. Click Show"

    def ended(self, pid, agent):
        for r in self.of(pid, agent):
            self.settle(pid, r, "gone" if r.source in ("hook", "screen") else None)
        self.screens.pop((pid, agent), None)
        self.refused.pop((pid, agent), None)
        self.hits.pop((pid, agent), None)

    # ---------- from the tools ----------
    def ask(self, pid, agent, d, hung_up):
        """Hold a tool's request until there is an answer: {"answer": "allow", "deny" or "window", "message"}."""
        b, what = self.board, describe(d)
        with b.cond:
            if not what or agent not in b.ids(pid) or b.window_of(b.member(pid, agent)):
                return {"answer": "window"}
            if len(self.of(pid, agent)) >= MOST:
                return {"answer": "deny", "message": MANY}
            r = self.add(pid, agent, source="hook", expires=time.time() + DAY, **what)
            r.given = (d.get("tool_name"), d.get("tool_input"))
            while not r.outcome:
                b.cond.wait(0.5)
                if r.outcome:
                    break
                if hung_up():      # nobody would hear the answer any more
                    b.cond.wait(0.5)
                    self.settle(pid, r, "window" if b.runs_hidden(pid, agent) else "gone")
                elif not b.one("SELECT 1 x FROM projects WHERE id=? AND archived=0", pid) or agent not in b.ids(pid):
                    self.settle(pid, r, "gone")
                elif time.time() >= r.expires:
                    self.settle(pid, r, "expired")
                elif r.choice:
                    self.settle(pid, r, "allowed" if r.choice == "allow" else "denied")
            return {"allowed": {"answer": "allow"}, "denied": {"answer": "deny", "message": NO}, "expired": {"answer": "deny", "message": LATE}, "window": {"answer": "window"}}.get(r.outcome, {"answer": "deny", "message": NO})

    def went_ahead(self, pid, agent, d=None):
        """The agent used a tool or called the board, so what it was asked in its window is answered."""
        self.tries.pop((pid, agent), None)
        for r in self.of(pid, agent, "notice"):
            self.settle(pid, r)
        for r in self.of(pid, agent, "screen"):
            if isinstance(r.id, tuple) and r.id[:1] == ("interrupted",):
                self.settle(pid, r, "window")
        had_screen = self.screens.get((pid, agent))
        if had_screen and isinstance(had_screen[0], Interrupted):
            had_screen[0] = None
        for r in self.of(pid, agent, "hook") if d else ():
            if r.given == (d.get("tool_name"), d.get("tool_input")):
                self.settle(pid, r, "window")
                break

    def noticed(self, pid, agent, text, paused=None):
        """An agent says that it waits for something. Its own hook did not ask, so only its window can answer. paused: a reason in PAUSED."""
        if not self.of(pid, agent):
            self.add(pid, agent, source="notice", **dict(only_window(plain(text)[0]), **({"title": PAUSED[paused], "why": GO_ON} if paused in PAUSED else {})))

    # ---------- from the screens ----------
    def screen(self, pid, agent, lines):
        m, page = menu(lines), reviewing(lines)
        with self.board.cond:
            if agent in self.board.ids(pid) and self.board.member(pid, agent)["kind"] == "openrouter":
                no = refusal(lines)
                if no != self.refused.get((pid, agent), (None,))[0]:
                    self.refused[(pid, agent)] = [no, time.time()]
                    if no:
                        self.board.asks_openrouter()
                    self.board.changed()
            if agent in self.board.ids(pid) and self.board.member(pid, agent)["kind"] in ("claude", "codex"):
                kind = self.board.member(pid, agent)["kind"]
                hit, had = limits.screen(kind, last_words(kind, lines, m), int(time.time())), self.hits.get((pid, agent))
                if not hit:
                    self.hits.pop((pid, agent), None)
                elif not had:
                    self.hits[(pid, agent)] = [hit, time.time()]
            if agent in self.board.ids(pid) and self.board.member(pid, agent)["kind"] == "grok":      # it asks through grok_agent.py. A menu on its screen is only something it wrote
                m, page = None, False
            elif m is None and agent in self.board.ids(pid) and self.board.member(pid, agent)["kind"] == "gemini":
                halt = interrupted(lines)
                if halt:
                    m = Interrupted(halt)
            had = self.screens.get((pid, agent))
            if had and m and had[0] and had[0].id == m.id:
                had[0] = m
            else:
                had = self.screens[(pid, agent)] = [m, time.time(), had[2] if had else 0.0]
            had[2] = (had[2] or time.time()) if page else 0.0      # since when Codex's review is on the screen, on any of its pages
            self.look(pid, agent)

    def look(self, pid, agent):
        b, now = self.board, time.time()
        if agent not in b.ids(pid):
            return self.ended(pid, agent)
        if self.at_limit(pid, agent, now):
            return
        m, since, review = self.screens.get((pid, agent), (None, now, 0.0))
        kind, asked = b.member(pid, agent)["kind"], self.of(pid, agent, "hook")
        mine = next((r for r in asked if self.belongs(r, m)), None)
        if m and not mine and kind == "claude":      # worded in a way this does not know, but it can only be this one
            mine = next((r for r in asked if not r.seen and r.created < now - 0.5), None)
        for r in asked:
            if r is mine:
                r.seen, r.missing = True, 0.0
                said, left = warning(m, r.key)
                until = min(r.last, m.at + left) if left is not None else r.last
                if said != r.warning or abs(until - r.expires) > 1.5:
                    r.warning, r.expires = said, until
                    b.changed()
            elif r.seen and not r.choice:
                r.missing = r.missing or now
                if now - r.missing >= GONE:
                    self.settle(pid, r, "expired" if r.expires < r.last and now >= r.expires - 3 else "window")
        # Codex starts working while its review is still open, so a card that is there stays. A new one is only for an agent that
        # is not on the board yet: later it could have written this on its screen itself.
        if kind == "openrouter":
            self.stuck(pid, agent, now)
        if review and kind in ("codex", "openrouter") and (not b.facts(pid, agent)["reached"] or any(r.kind == "setup" for r in self.of(pid, agent, "screen"))):
            self.review(pid, agent, review, now)
        else:
            self.question(pid, agent, None if mine else m, since, now)

    def at_limit(self, pid, agent, now):
        """Whether its screen says that its plan is used up, or this is known already. Then there is nothing to ask the owner."""
        b, (hit, since), (no, refused) = self.board, self.hits.get((pid, agent), (None, now)), self.refused.get((pid, agent), (None, now))
        trying = (b.limit(pid, agent) or {}).get("trying")
        steady = AFTER_A_TRY if trying else GONE      # one that was just opened again shows its earlier conversation first, with the old limit in it
        if hit and now - since >= steady:
            b.reached_limit(pid, agent, hit["until"])
        elif no and now - refused >= steady:
            spent = b.spent(pid, agent, no)
            if spent:
                b.reached_limit(pid, agent, **spent)
        limit = b.limit(pid, agent)
        return bool(limit and not limit["trying"])

    def stuck(self, pid, agent, now):
        """OpenRouter refused, so Codex stopped and waits. The card goes when its window goes on."""
        no, since = self.refused.get((pid, agent), (None, now))
        had = next((r for r in self.of(pid, agent, "notice") if r.key), None)
        if had and had.key != no:
            self.settle(pid, had)
        elif self.resting(pid, agent):
            if now - since >= AGAIN[self.tries[(pid, agent)]]:
                self.refused[(pid, agent)][1] = now
                self.tries[(pid, agent)] += 1
                self.board.try_again(pid, agent, TRY_AGAIN)
        elif no and not had and now - since >= GONE and not self.of(pid, agent):
            title, text = ROUTER.get("day" if no == "429" and self.board.no_free_requests() else no, ROUTER[""])
            self.add(pid, agent, source="notice", key=no, **dict(only_window(text), title=title, why=GO_ON))

    def resting(self, pid, agent):
        """Whether its model could only not answer for a moment, so that it tries again by itself."""
        no = self.refused.get((pid, agent), (None,))[0]
        return bool(no and BUSY.fullmatch(no) and self.tries[(pid, agent)] < len(AGAIN) and not (no == "429" and self.board.no_free_requests()))

    def belongs(self, r, m):
        return bool(m and r.key) and (r.key[-60:] in m.text or r.kind == "edit" and squeeze(os.path.basename(r.key)) in m.text)

    def review(self, pid, agent, since, now):
        """Codex wants its hook reviewed. The card with the steps stays while any page of that is showing, however long someone reads."""
        had = next(iter(self.of(pid, agent, "screen")), None)
        if had and had.kind == "setup":
            had.missing = 0.0
        elif not (had and had.busy) and now - since >= 0.5:
            if had:
                self.settle(pid, had, "window")
            for r in self.of(pid, agent, "slow") + self.of(pid, agent, "notice"):
                self.settle(pid, r)
            self.add(pid, agent, source="screen", kind="setup", title="Review Codex's link to this app", text=self.board.hook_command, steps=STEPS,
                     why="Codex asks this once on this Mac, and again if this command changes. Only its own window can answer.")

    def question(self, pid, agent, m, since, now):
        """A question that came without a request: about the folder, or something only its window can answer."""
        b = self.board
        had, reached = next(iter(self.of(pid, agent, "screen")), None), b.facts(pid, agent)["reached"]
        if had and not (m and m.id == had.id):
            had.missing = had.missing or now
            if now - had.missing < (self.slow_after if had.kind == "setup" and not reached and not m else GONE) or had.busy:      # after the review, its steps stay until the agent is on the board
                return
            self.settle(pid, had, "window")
            if (pid, agent) in self.screens:
                self.screens[(pid, agent)][1] = since      # this one is another question, and has been steady all the while
            had = None
        if had:
            had.missing = 0.0
        slow = self.of(pid, agent, "slow")
        if m and not had:
            what = self.sort(pid, agent, m, reached)
            link = b.hidden.link(pid, agent)
            kind = b.member(pid, agent)["kind"]
            always_alert = kind == "gemini" and (isinstance(m, Interrupted) or _is_gemini_permission(m))
            if now - since >= (0.5 if what["kind"] != "other" else STEADY) and not (what["kind"] == "other" and not always_alert and link and link.shown):      # whoever has the window open sees ambiguous notices there; genuine Gemini prompts still alert once
                for r in slow + self.of(pid, agent, "notice"):
                    self.settle(pid, r)
                places = what.pop("places", ())
                self.add(pid, agent, source="screen", id=m.id, **what).places = places
        elif not reached and not self.of(pid, agent) and b.runs_hidden(pid, agent) and now - max(b.facts(pid, agent)["launched"], b.opened) > self.slow_after:
            self.add(pid, agent, source="slow", **dict(only_window("It is running, but it has not reached the board yet. It may be waiting for something, such as signing in."), title="Is taking long to start"))
        elif reached:
            for r in slow:
                self.settle(pid, r)

    def sort(self, pid, agent, m, reached):
        """What this question is about."""
        if isinstance(m, Interrupted):
            return {
                "kind": "other",
                "title": "Stopped after a declined action",
                "text": "Gemini stopped after you declined a tool call and is waiting for your next instruction.\nClick Show and tell it what to do instead.",
                "why": "Click Show and tell it what to do instead.",
            }
        folder = self.board.project(pid)["path"]
        # Only before it is on the board, and only for explicit known folder-trust wording and choices.
        places = _is_folder_trust(m, folder) if not reached else []
        if places:
            text, odd = plain(folder, True)
            return {"kind": "trust", "title": "Trust this folder?", "text": text, "odd": odd, "places": places[:1]}
        last = next(iter(self.settled[pid]), None)
        shown = [x.strip(" │|") for x in m.above if x.strip() and not ruled(x, "─╌")][-6:] + m.options
        out = only_window(plain("\n".join(shown))[0])
        if last and last["agent"] == agent and last["outcome"] in ("allowed", "denied") and time.time() - last["at"] < 20 and last["key"] and last["key"][-60:] in m.text:
            out.update(title="Is still asking, although you answered", why="Your answer reached the tool, but it did not take it. Answer in its own window.")
        return out

    def tick(self):
        """What changes by itself."""
        with self.board.cond:
            for pid, agent in set(self.screens) | set(self.board.hidden.links):
                if self.board.hidden.link(pid, agent) and self.board.one("SELECT 1 x FROM projects WHERE id=? AND archived=0", pid):
                    self.look(pid, agent)
                else:
                    self.screens.pop((pid, agent), None)
                    self.refused.pop((pid, agent), None)
                    self.hits.pop((pid, agent), None)

    # ---------- the owner's answer ----------
    def answer(self, pid, num, choice, mark):
        """From Door only. (whether it counted, why not)"""
        b = self.board
        with b.cond:
            r = next((r for r in self.waiting.get(pid, ()) if r.num == num), None)
            if choice not in ("allow", "deny"):
                return False, "Choose Allow or Deny."
            if not r or r.choice or r.busy:
                return False, OVER
            if r.why:
                return False, r.why
            if choice == "allow":
                if r.source == "hook" and b.member(pid, r.agent)["kind"] == "claude":
                    b.cond.wait_for(lambda: r.seen or r.outcome, max(0, r.created + READ - time.time()))      # its warning may still be on its way
                if r.outcome or r.choice:
                    return False, OVER
                if mark != r.mark():
                    return False, CHANGED
                if r.expires and time.time() >= r.expires:
                    return False, OVER
            if r.source == "hook":
                r.choice = choice
                b.cond.notify_all()
                b.cond.wait_for(lambda: r.outcome, 5)
                return (True, "") if r.outcome == {"allow": "allowed", "deny": "denied"}[choice] else (False, OVER)
            if choice == "deny":
                self.settle(pid, r, "denied")
                b.facts(pid, r.agent)["launched"] = 0.0
                threading.Thread(target=b.hidden.finish, args=(pid, r.agent), daemon=True).start()
                return True, ""
            r.busy = True
        ok = False
        try:
            ok = self.press(pid, r)
        finally:
            with b.cond:
                r.busy = False
                if ok:
                    self.settle(pid, r, "allowed")
        return (True, "") if ok else (False, "It could not be answered from here. Click Show and answer in its window.")

    def press(self, pid, r):
        """Choose Yes on the agent's own screen. Each key is pressed only while exactly the line it is meant for is marked."""
        hidden, end, tried = self.board.hidden, time.time() + 6, None
        while time.time() < end:
            k = hidden.link(pid, r.agent)
            m = menu(k.screen) if k else None
            if not m or m.id != r.id:
                return False
            yes = m.option("yes")
            if tried == m.line:      # the last key has not arrived yet
                time.sleep(0.05)
                continue
            if not hidden.type(pid, r.agent, "\r" if m.chosen == yes else "\x1b[B" if m.chosen < yes else "\x1b[A", [m.line, *r.places]):
                return False
            tried = m.line
            if m.chosen == yes:
                while time.time() < end:
                    k = hidden.link(pid, r.agent)
                    now = menu(k.screen) if k else None
                    if not now or now.id != r.id:
                        return bool(k)
                    time.sleep(0.05)
        return False


# What Codex writes when OpenRouter refuses: a square in the first column, where nothing of the model's own can stand.
REFUSED = re.compile(r"■ (?!Conversation interrupted)(?:.*?\bstatus:? (\d{3})\b)?")
ROUTER = {
    "401": ("OpenRouter does not accept your key", "Enter a key that works under Settings."),
    "402": ("OpenRouter says there is not enough credit", "Your key may have reached its limit (openrouter.ai/keys), or your account has no credit left (openrouter.ai/credits). You can also give this work to another agent."),
    "403": ("OpenRouter refused this", "Often your key has reached its spending limit. That is no debt: you can raise the limit, or make a new key, at openrouter.ai/keys."),
    "404": ("OpenRouter cannot offer this model now", "The company behind it may have stopped, or your privacy settings at OpenRouter leave it out. Remove this agent and choose another model."),
    "429": ("This model is too busy", "It was tried again several times. Free models are shared by many people, so this can last. Wait a while, or choose another model."),
    "day": ("Your free requests for today are used up", "They start again at midnight UTC. Until then, use a model that is paid for, or another agent."),
    "": ("Could not go on", "Its window says why. The company behind the model may have a problem, or this Mac is offline."),
}
SAID = "■•◦›✗⚠"      # what stands before each thing that is said on Codex's screen
BUSY = re.compile("429|408|5..")      # what often passes by itself
AGAIN = tuple(float(x) for x in os.environ.get("BOARD_AGAIN", "20,60,120,300").split(","))      # seconds before each new try, with no call to the board in between
TRY_AGAIN = "The model could not answer for a moment. Go on where you stopped."
# Why a Grok pauses, in words of our own: grok_agent.py only names the reason.
PAUSED = {"limit": "Grok has reached its limit", "sign_in": "Grok needs you to sign in again", "declined": "Grok declined to go on", "error": "Grok could not go on"}
GO_ON = "To go on, type continue in its window and press Return."


def refusal(lines):
    """The number OpenRouter answered with, if that is the last thing on this Codex screen above the place to type."""
    rules = [i for i, x in enumerate(lines) if ruled(x)]
    said = [x for x in (lines[:rules[-2]] if len(rules) > 1 else []) if x[:1] in SAID and x.strip()]
    m = REFUSED.match(said[-1]) if said else None
    if not m:
        return None
    if "provider auth command" in said[-1]:      # its command for the key found none
        return "401"
    return m[1] or ("500" if re.search("disconnected|sending request|timed out", said[-1]) else "0")


AFTER_A_TRY = float(os.environ.get("BOARD_AFTER_A_TRY", "20"))      # seconds an old limit may still stand on the screen of an agent that was opened again


def last_words(kind, lines, m):
    """What limits.py looks at: Claude's limit with the choices of its menu, or the two lines that say it waits by itself, or the last thing Codex wrote, each without its frame and in one line."""
    if kind == "claude":
        bare = lambda x: x.strip(" │|⎿╭╮╰╯")
        if m and any(re.search("wait for limit to reset|wait here, then continue", x, re.I) for x in m.options):
            said = [bare(x) for x in m.above if limits.HIT.match(bare(x).replace("’", "'"))]
            return said[-1:] + m.options if said else []
        rules, text = [i for i, x in enumerate(lines) if ruled(x)], lambda part: [bare(x) for x in part if bare(x)]      # two lines around the place to type
        below, above = (text(lines[rules[-1] + 1:]), text(lines[:rules[-2]])) if len(rules) > 1 else ([], text(lines))
        pairs = list(zip(below, below[1:])) + [tuple(above[-2:])]      # what it says about itself is below, or right above. Further up it can be a quote
        return next((list(p) for p in pairs if len(p) == 2 and p[1].startswith("Continuing automatically")), [])
    rules = [i for i, x in enumerate(lines) if ruled(x)]
    above = lines[:rules[-2]] if len(rules) > 1 else []
    at = max((i for i, x in enumerate(above) if x[:1] in SAID and x.strip()), default=None)
    return [" ".join(x.strip() for x in above[at:] if x.strip())] if at is not None else []


def only_window(text):
    return {"kind": "other", "title": "Needs an answer in its window", "text": text, "why": "Only its own window can answer this."}


# ---------- the way in for answers ----------
LIBC = ctypes.CDLL(None, use_errno=True)


def peer(conn):
    """(process, its version, its program) at the other end, according to macOS. The version changes when a process becomes another program."""
    token = conn.getsockopt(0, 6, 32)      # SOL_LOCAL, LOCAL_PEERTOKEN: an audit_token_t
    path = ctypes.create_string_buffer(4096)
    if len(token) != 32 or LIBC.proc_pidpath_audittoken(ctypes.create_string_buffer(token, 32), path, 4096) <= 0:
        return None
    n = struct.unpack("8I", token)
    return n[5], n[7], os.fsdecode(path.value)


MEMORY_REPLY_LIMIT = 4 * 1024 * 1024


def distinct_keys(pairs):
    """A repeated field must not change which order the window sent."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated field.")
    return result


class Door:
    """Takes answers, updates, workspace and memory requests from the app's own window.

    macOS says which program is at the other end. It is asked again after the answer, so that nobody can connect, answer and
    then turn into the app. The window is told the port, and answers only if that is where its page came from, so that it
    cannot be pointed at a page of someone else's.
    """
    def __init__(self, path, program, port, answer, update=None, workspaces=None, memory=None):
        self.path, self.program, self.port, self.answer, self.update, self.workspaces = str(path), program, port, answer, update, workspaces
        self.memory = memory
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        os.chmod(os.path.dirname(self.path), 0o700)
        if os.path.exists(self.path):
            os.unlink(self.path)
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(self.path)
        os.chmod(self.path, 0o600)
        self.srv.listen(8)

    def serve(self):
        while True:
            try:
                c = self.srv.accept()[0]
            except OSError:
                return
            threading.Thread(target=self.one, args=(c,), daemon=True).start()

    def known(self, who):
        try:
            return bool(who and self.program) and os.path.samefile(who[2], self.program)
        except OSError:
            return False

    def memory_reply(self, d):
        """One private request, one bounded UTF-8 reply. Never send exception details."""
        request = d["memory"]
        if (not callable(self.memory) or set(d) != {"once", "memory"} or not isinstance(request, dict)
                or set(request) != {"action", "data"} or not isinstance(request["data"], dict)
                or request["action"] not in ("list", "add", "edit", "share", "forget", "setup")):
            return b'{"ok":false,"error":"Not allowed."}\n'
        try:
            result = self.memory(request)
            if isinstance(result, dict):
                line = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode() + b"\n"
                if len(line) <= MEMORY_REPLY_LIMIT:
                    return line
                return b'{"ok":false,"error":"That memory reply is too large. Try a narrower search."}\n'
        except Exception:
            pass
        return b'{"ok":false,"error":"The board could not complete that memory request."}\n'

    def one(self, c):
        try:
            with c:
                c.settimeout(10)
                who, once = peer(c), secrets.token_hex(16)
                if not self.known(who):
                    return
                c.sendall(json.dumps({"port": self.port, "once": once}).encode() + b"\n")
                got = b""
                while b"\n" not in got and len(got) < 10_000:
                    more = c.recv(4096)
                    if not more:
                        return
                    got += more
                d = json.loads(got, object_pairs_hook=distinct_keys)
                if not isinstance(d, dict) or d.get("once") != once or peer(c) != who:
                    return
                if "memory" in d:
                    return c.sendall(self.memory_reply(d))
                has_workspace = "workspace" in d
                has_update = "update" in d
                has_approval = any(k in d for k in ("num", "answer", "mark"))
                if has_workspace:
                    if not callable(self.workspaces) or has_update or has_approval:
                        return c.sendall(json.dumps({"ok": False, "error": "Not allowed."}).encode() + b"\n")
                    return c.sendall(json.dumps(self.workspaces(d)).encode() + b"\n")
                if has_update:      # an update of the app, see updates.py
                    if not callable(self.update) or has_approval:
                        return c.sendall(json.dumps({"ok": False, "error": "Not allowed."}).encode() + b"\n")
                    return c.sendall(json.dumps(self.update(d)).encode() + b"\n")
                pid, num = int(d["project"]), int(d["num"])
                ok, error = self.answer(pid, num, d.get("answer"), d.get("mark"))
                c.sendall(json.dumps({"project": pid, "num": num, "ok": ok, "error": error}).encode() + b"\n")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
