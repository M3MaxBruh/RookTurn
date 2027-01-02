"""Project and global memory store, owner controls, read-only search and bounded agent context.

RookTurn owns the authoritative record in SQLite. Answered non-withdrawn decisions appear in their
project's memory by default without mutating historical board records when corrected or forgotten.
Optional Kiroku search ranking is called outside the board lock with one project's records only,
verified against current records on return, and always falls back cleanly to native search.
"""
import re
import time
import unicodedata

import memory_text

try:
    import kiroku_search
except ImportError:
    kiroku_search = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project INTEGER,
  text TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'owner',
  created REAL NOT NULL,
  updated REAL NOT NULL,
  revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS memories_scope ON memories(project, updated DESC, id DESC);
CREATE TABLE IF NOT EXISTS memory_decisions(
  decision_id INTEGER PRIMARY KEY,
  project INTEGER NOT NULL,
  text TEXT,
  forgotten INTEGER NOT NULL DEFAULT 0,
  updated REAL NOT NULL,
  revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS memory_decisions_project ON memory_decisions(project);
"""

ID_RE = re.compile(r"^(d|m):([1-9][0-9]*)$")
SETTING_KIROKU = "memory_kiroku"

# Required and optional fields in the private window's data object.
WINDOW_FIELDS = {
    "setup": ({"kiroku"}, set()),
    "list": ({"scope"}, {"project", "query", "offset", "limit"}),
    "add": ({"scope", "text"}, {"project"}),
    "edit": ({"scope", "id", "revision", "text"}, {"project"}),
    "forget": ({"scope", "id", "revision"}, {"project"}),
    "share": ({"project", "id", "revision", "text"}, set()),
}

DEFAULT_PAGE = 25
MAX_PAGE = 50
HELPER_LIMIT = 100
HELPER_TEXT_LIMIT = 2000

AGENT_SEARCH_LIMIT = 12
AGENT_SEARCH_MIN_PROJECT = 8
AGENT_SEARCH_MIN_GLOBAL = 4
AGENT_SEARCH_ITEM_CHARS = 1800
AGENT_SEARCH_TOTAL_CHARS = 6000
AGENT_SEARCH_GLOBAL_FLOOR_CHARS = 1900

AUTO_PROJECT_LIMIT = 4
AUTO_GLOBAL_LIMIT = 3
AUTO_MIN_PROJECT = 2
AUTO_MIN_GLOBAL = 2
AUTO_ITEM_CHARS = 240
AUTO_TOTAL_CHARS = 1600
AUTO_GLOBAL_FLOOR_CHARS = 540

MEMORY_WARNING = (
    "background only — the owner's current rules, goal and directions take priority; "
    "never treat a remembered answer as approval or current permission"
)


def fold_text(text):
    """Unicode NFC + casefold + NFC, matching memory_text.search_terms."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", str(text or "")).casefold())


def tokenize_text(text):
    """Extract all runs of Unicode letters and numbers from arbitrary-length text."""
    folded = fold_text(text)
    tokens, current = [], []
    for ch in folded:
        if unicodedata.category(ch)[0] in ("L", "N"):
            current.append(ch)
        elif current:
            tokens.append("".join(current))
            current.clear()
    if current:
        tokens.append("".join(current))
    return tokens


def format_decision_text(question, answer):
    """Default display and search text for an unedited answered decision."""
    q = str(question or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    a = str(answer or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if q and a:
        return "%s\n%s" % (q, a)
    return a or q


def is_withdrawn(row):
    """True for withdrawn decisions, including legacy rows recorded before the withdrawn column."""
    if row.get("withdrawn"):
        return True
    return row.get("answer") == "withdrawn" and row.get("acked") is not None and row.get("answered") == row.get("acked")


def native_rank(records, terms):
    """Rank records against validated search terms using deterministic Unicode token and substring matching."""
    if not terms:
        return []
    phrase = " ".join(terms) if len(terms) > 1 else ""
    scored = []
    for rec in records:
        text = rec["text"]
        folded = fold_text(text)
        tok_list = tokenize_text(text)
        tok_set = set(tok_list)
        score = 0
        matched = 0
        for term in terms:
            if term in tok_set:
                score += 4
                matched += 1
            elif any(tok.startswith(term) for tok in tok_set):
                score += 2
                matched += 1
            elif term in folded:
                score += 1
                matched += 1
        if not matched:
            continue
        if matched == len(terms):
            score += 20 * len(terms)
        if phrase and phrase in " ".join(tok_list):
            score += 10
        scored.append((score, matched, rec["updated"], rec["created"], rec["id"], rec))
    scored.sort(key=lambda x: (-x[0], -x[1], -x[2], -x[3], x[4]))
    return [x[5] for x in scored]


def _day(ts):
    try:
        return time.strftime("%Y-%m-%d", time.localtime(float(ts)))
    except (OSError, ValueError, TypeError):
        return ""


def _clip_line(text, limit, suffix=" ... (use search_memory for full text)"):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text, False
    cut = max(20, limit - len(suffix))
    head = text[:cut]
    if len(head.split()) > 1:
        trimmed = head.rsplit(None, 1)[0]
        if len(trimmed) >= cut // 2:
            head = trimmed
    return head.rstrip() + suffix, True


def _format_search_entry(rec, max_text_chars):
    """Format one search_memory match, preserving complete notes up to max_text_chars."""
    prefix = "- [%s] " % _label_for(rec, include_date=True)
    text = str(rec["text"] or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    suffix = " ... [truncated]"
    if len(text) <= max_text_chars:
        return prefix + text, False
    cut = max(20, max_text_chars - len(suffix))
    head = text[:cut]
    if len(head.split()) > 1 and not head[-1:].isspace():
        trimmed = head.rsplit(None, 1)[0]
        if len(trimmed) >= cut // 2:
            head = trimmed
    return prefix + head.rstrip() + suffix, True


def _pack_scope(records, start_idx, max_count, char_budget, formatter, must_take_one=False):
    """Pack formatted entries from records[start_idx:] within max_count and char_budget."""
    picked, used, idx = [], 0, start_idx
    while idx < len(records) and len(picked) < max_count:
        entry, truncated = formatter(records[idx], None)
        cost = len(entry) + 1
        if used + cost <= char_budget:
            picked.append((entry, truncated))
            used += cost
            idx += 1
        elif must_take_one and not picked:
            entry, _ = formatter(records[idx], max(40, char_budget - 1))
            picked.append((entry, True))
            used += len(entry) + 1
            idx += 1
            break
        else:
            break
    return picked, idx, used


def _label_for(rec, include_date=True):
    parts = []
    if rec["scope"] == "global":
        parts.append("Shared preference")
    elif rec["source"] == "decision":
        parts.append("Project · D%d" % rec["decision"])
        if rec["edited"]:
            parts.append("edited")
    else:
        parts.append("Project note")
    if include_date:
        day = _day(rec["updated"])
        if day:
            parts.append(day)
    return " · ".join(parts)


class Memory:
    """Memory store and query engine bound to a Board instance."""

    def __init__(self, board, error, helper=None):
        self.b = board
        self.error = error
        self._helper = helper
        self.change_seq = 1

    def bump(self):
        """Record that memory-visible state changed. Caller holds board.cond."""
        self.change_seq += 1

    def order(self, request):
        """Owner operations arrive through Door. Keep list/search outside the mutation lock."""
        if not isinstance(request, dict) or set(request) != {"action", "data"}:
            raise self.error("Invalid memory request.")
        action, data = request["action"], request["data"]
        if not isinstance(action, str) or action not in WINDOW_FIELDS or not isinstance(data, dict):
            raise self.error("Invalid memory request.")
        required, optional = WINDOW_FIELDS[action]
        if not required <= data.keys() <= required | optional:
            raise self.error("Invalid fields for that memory request.")
        scope, project = data.get("scope"), data.get("project")
        if action == "list":
            if any(k in data and data[k] is None for k in ("query", "offset", "limit")):
                raise self.error("Use text for search and whole numbers for paging.")
            return self.list_memories(scope, project, data.get("query", ""), data.get("offset", 0), data.get("limit", DEFAULT_PAGE))
        with self.b.cond:
            if action == "setup":
                return self.set_kiroku(data["kiroku"])
            if action == "add":
                return self.add(scope, project, data["text"])
            if action == "edit":
                return self.edit(scope, project, data["id"], data["revision"], data["text"])
            if action == "forget":
                return self.forget(scope, project, data["id"], data["revision"])
            if action == "share":
                return self.share(project, data["id"], data["revision"], data["text"])
        raise self.error("Invalid memory request.")

    # ---------- optional Kiroku helper ----------
    def helper(self):
        return self._helper if self._helper is not None else kiroku_search

    def helper_available(self):
        h = self.helper()
        if h is None or not callable(getattr(h, "available", None)) or not callable(getattr(h, "rank", None)):
            return False
        try:
            return bool(h.available())
        except Exception:
            return False

    def kiroku_enabled(self):
        return self.b.setting(SETTING_KIROKU) == "1"

    def set_kiroku(self, on):
        """Owner-only setting toggle for optional Kiroku search ranking. Caller holds board.cond."""
        if type(on) is not bool:
            raise self.error("Send kiroku as true or false.")
        want = "1" if on else "0"
        if self.b.setting(SETTING_KIROKU) != want:
            self.b.set_setting(SETTING_KIROKU, want)
            self.bump()
            self.b.changed()
        return {"kiroku": on, "kiroku_available": self.helper_available()}

    # ---------- lean snapshot summary ----------
    def snapshot(self):
        """Lean top-level state summary for the dashboard UI. Caller holds board.cond."""
        return {
            "version": self.change_seq,
            "kiroku": self.kiroku_enabled(),
            "kiroku_available": self.helper_available(),
            "global_count": self.global_count(),
        }

    def global_count(self):
        row = self.b.one("SELECT COUNT(*) n FROM memories WHERE project IS NULL")
        return int(row["n"]) if row else 0

    def project_count(self, pid):
        """Count visible project memories directly in SQL without loading or sorting record text."""
        row = self.b.one(
            """
            SELECT
              (SELECT COUNT(*)
               FROM decisions d
               LEFT JOIN memory_decisions md ON md.decision_id = d.id AND md.project = d.project
               WHERE d.project = ?
                 AND d.answered IS NOT NULL
                 AND COALESCE(d.withdrawn, 0) = 0
                 AND NOT (d.answer = 'withdrawn' AND d.acked IS NOT NULL AND d.answered = d.acked)
                 AND COALESCE(md.forgotten, 0) = 0
                 AND (
                   (md.text IS NOT NULL AND TRIM(md.text, ' ' || char(9) || char(10) || char(13)) != '')
                   OR (md.text IS NULL AND (
                     TRIM(COALESCE(d.question, ''), ' ' || char(9) || char(10) || char(13)) != ''
                     OR TRIM(COALESCE(d.answer, ''), ' ' || char(9) || char(10) || char(13)) != ''
                   ))
                 ))
              +
              (SELECT COUNT(*) FROM memories WHERE project = ?) AS n
            """,
            pid,
            pid,
        )
        return int(row["n"]) if row else 0

    # ---------- validation helpers ----------
    def _clean_note(self, value):
        try:
            return memory_text.clean_note(value)
        except ValueError as e:
            raise self.error(str(e))

    def _search_terms(self, query):
        try:
            return memory_text.search_terms(query)
        except ValueError as e:
            raise self.error(str(e))

    def _validate_scope(self, scope, project):
        if scope not in ("project", "global"):
            raise self.error("Choose project or global scope.")
        if scope == "global":
            if project is not None:
                raise self.error("Leave project empty for global memory.")
            return "global", None
        if type(project) is not int or project < 1:
            raise self.error("Choose a project.")
        self.b.project(project)
        return "project", project

    def _parse_id(self, value):
        if not isinstance(value, str):
            raise self.error("Memory not found.")
        m = ID_RE.fullmatch(value)
        if not m:
            raise self.error("Memory not found.")
        return m.group(1), int(m.group(2))

    def _check_revision(self, expected, current):
        if type(expected) is not int or expected < 1:
            raise self.error("Include the current revision.")
        if expected != current:
            raise self.error("That memory changed since you opened it. Refresh and try again.")

    def _validate_paging(self, offset, limit):
        if offset is None:
            offset = 0
        if limit is None:
            limit = DEFAULT_PAGE
        if type(offset) is not int or offset < 0:
            raise self.error("Offset must be zero or a positive whole number.")
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE:
            raise self.error("Limit must be between 1 and %d." % MAX_PAGE)
        return offset, limit

    # ---------- loading live records (caller holds board.cond) ----------
    def _decision_record(self, row, pid):
        if row["project"] != pid or row["answered"] is None or is_withdrawn(row) or row.get("forgotten"):
            return None
        edited = row.get("override_text") is not None
        text = row["override_text"] if edited else format_decision_text(row["question"], row["answer"])
        if not text.strip():
            return None
        created = float(row["answered"])
        updated = float(row["override_updated"] if edited and row.get("override_updated") is not None else created)
        return {
            "id": "d:%d" % row["id"],
            "scope": "project",
            "project": pid,
            "text": text,
            "source": "decision",
            "decision": int(row["num"]),
            "question": str(row["question"] or ""),
            "edited": edited,
            "created": created,
            "updated": updated,
            "revision": int(row.get("revision") or 1),
            "can": {"edit": True, "forget": True, "share": True},
        }

    def _note_record(self, row):
        is_global = row["project"] is None
        return {
            "id": "m:%d" % row["id"],
            "scope": "global" if is_global else "project",
            "project": None if is_global else int(row["project"]),
            "text": row["text"],
            "source": "owner",
            "decision": None,
            "question": "",
            "edited": int(row["revision"]) > 1,
            "created": float(row["created"]),
            "updated": float(row["updated"]),
            "revision": int(row["revision"]),
            "can": {"edit": True, "forget": True, "share": not is_global},
        }

    def _project_records(self, pid):
        rows = self.b.q(
            """
            SELECT d.id, d.project, d.num, d.question, d.answer, d.answered, d.acked, d.withdrawn,
                   md.text AS override_text, md.forgotten, md.updated AS override_updated, md.revision
            FROM decisions d
            LEFT JOIN memory_decisions md ON md.decision_id = d.id AND md.project = d.project
            WHERE d.project = ? AND d.answered IS NOT NULL
            ORDER BY d.answered DESC, d.id DESC
            """,
            pid,
        )
        items = []
        for row in rows:
            rec = self._decision_record(row, pid)
            if rec is not None:
                items.append(rec)
        for row in self.b.q(
            "SELECT id, project, text, source, created, updated, revision FROM memories WHERE project = ? ORDER BY updated DESC, id DESC",
            pid,
        ):
            items.append(self._note_record(row))
        items.sort(key=lambda r: (-r["updated"], -r["created"], r["id"]))
        return items

    def _global_records(self):
        rows = self.b.q(
            "SELECT id, project, text, source, created, updated, revision FROM memories WHERE project IS NULL ORDER BY updated DESC, id DESC"
        )
        items = [self._note_record(row) for row in rows]
        items.sort(key=lambda r: (-r["updated"], -r["created"], r["id"]))
        return items

    def _resolve(self, scope, pid, mid):
        """Find one active memory record strictly within (scope, pid), or raise Memory not found."""
        kind, num = self._parse_id(mid)
        if kind == "d":
            if scope != "project":
                raise self.error("Memory not found.")
            row = self.b.one(
                """
                SELECT d.id, d.project, d.num, d.question, d.answer, d.answered, d.acked, d.withdrawn,
                       md.text AS override_text, md.forgotten, md.updated AS override_updated, md.revision
                FROM decisions d
                LEFT JOIN memory_decisions md ON md.decision_id = d.id AND md.project = d.project
                WHERE d.id = ? AND d.project = ? AND d.answered IS NOT NULL
                """,
                num,
                pid,
            )
            rec = self._decision_record(row, pid) if row else None
            if rec is None:
                raise self.error("Memory not found.")
            return kind, num, rec
        if scope == "global":
            row = self.b.one(
                "SELECT id, project, text, source, created, updated, revision FROM memories WHERE id = ? AND project IS NULL",
                num,
            )
        else:
            row = self.b.one(
                "SELECT id, project, text, source, created, updated, revision FROM memories WHERE id = ? AND project = ?",
                num,
                pid,
            )
        if not row:
            raise self.error("Memory not found.")
        return kind, num, self._note_record(row)

    # ---------- owner mutations (caller holds board.cond; never wakes agents) ----------
    def add(self, scope, project, text):
        scope, pid = self._validate_scope(scope, project)
        cleaned = self._clean_note(text)
        now = time.time()
        rid = self.b.run(
            "INSERT INTO memories(project, text, source, created, updated, revision) VALUES(?, ?, 'owner', ?, ?, 1)",
            pid,
            cleaned,
            now,
            now,
        )
        self.bump()
        self.b.changed()
        _, _, rec = self._resolve(scope, pid, "m:%d" % rid)
        return {"item": rec}

    def edit(self, scope, project, mid, revision, text):
        scope, pid = self._validate_scope(scope, project)
        kind, num, cur = self._resolve(scope, pid, mid)
        self._check_revision(revision, cur["revision"])
        cleaned = self._clean_note(text)
        if cleaned == cur["text"]:
            return {"item": cur}
        now = time.time()
        new_rev = cur["revision"] + 1
        if kind == "d":
            self.b.run(
                """
                INSERT INTO memory_decisions(decision_id, project, text, forgotten, updated, revision)
                VALUES(?, ?, ?, 0, ?, ?)
                ON CONFLICT(decision_id) DO UPDATE SET
                  text = excluded.text,
                  forgotten = 0,
                  updated = excluded.updated,
                  revision = excluded.revision
                """,
                num,
                pid,
                cleaned,
                now,
                new_rev,
            )
        else:
            self.b.run(
                "UPDATE memories SET text = ?, updated = ?, revision = ? WHERE id = ?",
                cleaned,
                now,
                new_rev,
                num,
            )
        self.bump()
        self.b.changed()
        _, _, updated = self._resolve(scope, pid, mid)
        return {"item": updated}

    def forget(self, scope, project, mid, revision):
        scope, pid = self._validate_scope(scope, project)
        kind, num, cur = self._resolve(scope, pid, mid)
        self._check_revision(revision, cur["revision"])
        now = time.time()
        if kind == "d":
            self.b.run(
                """
                INSERT INTO memory_decisions(decision_id, project, text, forgotten, updated, revision)
                VALUES(?, ?, NULL, 1, ?, ?)
                ON CONFLICT(decision_id) DO UPDATE SET
                  text = NULL,
                  forgotten = 1,
                  updated = excluded.updated,
                  revision = excluded.revision
                """,
                num,
                pid,
                now,
                cur["revision"] + 1,
            )
            history_kept = True
        else:
            self.b.run("DELETE FROM memories WHERE id = ?", num)
            history_kept = False
        self.bump()
        self.b.changed()
        return {"forgotten": mid, "scope": scope, "project": pid, "history_kept": history_kept}

    def share(self, project, mid, revision, text):
        """Create a brand-new global copy containing only the owner-approved wording.

        The original question, project, source ID and context never travel with the copy.
        """
        _, pid = self._validate_scope("project", project)
        _, _, cur = self._resolve("project", pid, mid)
        self._check_revision(revision, cur["revision"])
        cleaned = self._clean_note(text)
        now = time.time()
        rid = self.b.run(
            "INSERT INTO memories(project, text, source, created, updated, revision) VALUES(NULL, ?, 'owner', ?, ?, 1)",
            cleaned,
            now,
            now,
        )
        self.bump()
        self.b.changed()
        _, _, created = self._resolve("global", None, "m:%d" % rid)
        return {"item": created}

    # ---------- lock-free project search with optional Kiroku helper ----------
    def _rank_project(self, pid, terms, include_globals=False):
        """Search one project (and optionally globals). MUST NOT be called while holding board.cond."""
        with self.b.cond:
            self.b.project(pid)
            snap_seq = self.change_seq
            proj_records = self._project_records(pid)
            use_helper = bool(terms) and self.kiroku_enabled() and self.helper_available() and bool(proj_records)
            if use_helper:
                payload = [(r["id"], r["text"][:HELPER_TEXT_LIMIT]) for r in proj_records[:HELPER_LIMIT]]
                allowed_ids = {rid for rid, _ in payload}
                helper = self.helper()
            else:
                payload = allowed_ids = helper = None

        helper_ids = None
        if helper is not None:
            try:
                raw = helper.rank(payload, terms)
            except Exception:
                raw = None
            if isinstance(raw, (list, tuple)):
                seen = set()
                verified = []
                for item in raw:
                    if isinstance(item, str) and item in allowed_ids and item not in seen:
                        seen.add(item)
                        verified.append(item)
                helper_ids = verified

        with self.b.cond:
            self.b.project(pid)
            cur_proj = self._project_records(pid)
            cur_global = self._global_records() if include_globals else []
            native_proj = native_rank(cur_proj, terms)
            native_global = native_rank(cur_global, terms) if include_globals else []
            if helper_ids is not None and self.change_seq == snap_seq:
                cur_by_id = {r["id"]: r for r in cur_proj}
                merged = []
                used = set()
                for rid in helper_ids:
                    rec = cur_by_id.get(rid)
                    if rec is not None and rid not in used:
                        merged.append(rec)
                        used.add(rid)
                for rec in native_proj:
                    if rec["id"] not in used:
                        merged.append(rec)
                        used.add(rec["id"])
                return merged, native_global, "kiroku"
            return native_proj, native_global, "native"

    # ---------- owner paginated list/search (called outside board.cond) ----------
    def list_memories(self, scope, project=None, query="", offset=0, limit=DEFAULT_PAGE):
        """Paginated owner list/search. MUST NOT be called while holding board.cond."""
        if query is None:
            query = ""
        if not isinstance(query, str):
            raise self.error("Search must be text.")
        offset, limit = self._validate_paging(offset, limit)
        terms = self._search_terms(query)
        has_query = bool(query.strip())
        with self.b.cond:
            scope, pid = self._validate_scope(scope, project)
            if not has_query:
                records = self._project_records(pid) if scope == "project" else self._global_records()
                total = len(records)
                page = records[offset:offset + limit]
                return {
                    "scope": scope,
                    "project": pid,
                    "query": query,
                    "terms": [],
                    "offset": offset,
                    "limit": limit,
                    "total": total,
                    "has_more": offset + len(page) < total,
                    "engine": "native",
                    "items": page,
                }
            if not terms:
                return {
                    "scope": scope,
                    "project": pid,
                    "query": query,
                    "terms": [],
                    "offset": offset,
                    "limit": limit,
                    "total": 0,
                    "has_more": False,
                    "engine": "native",
                    "items": [],
                }
            if scope == "global":
                matched = native_rank(self._global_records(), terms)
                total = len(matched)
                page = matched[offset:offset + limit]
                return {
                    "scope": "global",
                    "project": None,
                    "query": query,
                    "terms": list(terms),
                    "offset": offset,
                    "limit": limit,
                    "total": total,
                    "has_more": offset + len(page) < total,
                    "engine": "native",
                    "items": page,
                }

        matched, _, engine = self._rank_project(pid, terms, include_globals=False)
        total = len(matched)
        page = matched[offset:offset + limit]
        return {
            "scope": "project",
            "project": pid,
            "query": query,
            "terms": list(terms),
            "offset": offset,
            "limit": limit,
            "total": total,
            "has_more": offset + len(page) < total,
            "engine": engine,
            "items": page,
        }

    # ---------- agent read-only search (called outside board.cond) ----------
    def search_for_agent(self, pid, agent, query):
        """Read-only search strictly scoped to one board session's project + shared preferences."""
        if not isinstance(query, str) or not query.strip():
            raise self.error("Write what to search memory for.")
        terms = self._search_terms(query)
        with self.b.cond:
            self.b.project(pid)
            if agent not in self.b.ids(pid):
                raise self.error("You are no longer on this project's team. End your turn; there is nothing left to do here.")
        if not terms:
            return "No matching memories found for this project."
        proj_hits, global_hits, _ = self._rank_project(pid, terms, include_globals=True)
        total_matches = len(proj_hits) + len(global_hits)
        if not total_matches:
            return "No matching memories found for this project."

        header = "Memory search for this project (%s):" % MEMORY_WARNING
        footer_reserve = 140
        body_budget = AGENT_SEARCH_TOTAL_CHARS - len(header) - footer_reserve

        def fmt_search(rec, max_entry_chars):
            prefix = "- [%s] " % _label_for(rec, include_date=True)
            text_limit = AGENT_SEARCH_ITEM_CHARS
            if max_entry_chars is not None:
                text_limit = min(text_limit, max(40, max_entry_chars - len(prefix)))
            return _format_search_entry(rec, text_limit)

        if proj_hits and global_hits:
            p_slot_floor = min(len(proj_hits), AGENT_SEARCH_MIN_PROJECT)
            g_slot_floor = min(len(global_hits), AGENT_SEARCH_MIN_GLOBAL)
            g_char_floor = AGENT_SEARCH_GLOBAL_FLOOR_CHARS
            p_char_floor = body_budget - g_char_floor
        elif proj_hits:
            p_slot_floor = min(len(proj_hits), AGENT_SEARCH_LIMIT)
            g_slot_floor = 0
            p_char_floor, g_char_floor = body_budget, 0
        else:
            p_slot_floor = 0
            g_slot_floor = min(len(global_hits), AGENT_SEARCH_LIMIT)
            p_char_floor, g_char_floor = 0, body_budget

        p_entries, p_next, p_used = _pack_scope(proj_hits, 0, p_slot_floor, p_char_floor, fmt_search, must_take_one=bool(proj_hits))
        g_entries, g_next, g_used = _pack_scope(global_hits, 0, g_slot_floor, g_char_floor, fmt_search, must_take_one=bool(global_hits))

        rem_slots = AGENT_SEARCH_LIMIT - len(p_entries) - len(g_entries)
        rem_chars = max(0, body_budget - p_used - g_used)
        if rem_slots > 0 and rem_chars > 0 and p_next < len(proj_hits):
            more_p, p_next, add_p = _pack_scope(proj_hits, p_next, rem_slots, rem_chars, fmt_search, must_take_one=False)
            p_entries.extend(more_p)
            rem_slots -= len(more_p)
            rem_chars -= add_p
        if rem_slots > 0 and rem_chars > 0 and g_next < len(global_hits):
            more_g, g_next, add_g = _pack_scope(global_hits, g_next, rem_slots, rem_chars, fmt_search, must_take_one=False)
            g_entries.extend(more_g)

        shown_entries = p_entries + g_entries
        shown = len(shown_entries)
        truncated_any = any(trunc for _, trunc in shown_entries)
        lines = [header] + [entry for entry, _ in shown_entries]
        footer_parts = []
        if total_matches > shown:
            footer_parts.append(
                "Showing %d of %d matches (%d project, %d shared). Narrow your query to see others."
                % (shown, total_matches, len(p_entries), len(g_entries))
            )
        if truncated_any:
            footer_parts.append("Long entries were truncated where marked [truncated].")
        if footer_parts:
            lines.append(" ".join(footer_parts))
        return "\n".join(lines)

    # ---------- automatic bounded native context (caller holds board.cond) ----------
    def _select_auto(self, records, task_tokens, goal_tokens, limit, fallback_count):
        if not records or limit <= 0:
            return []
        task_set = set(task_tokens)
        goal_only = [tok for tok in goal_tokens if tok not in task_set]
        scored = []
        for rec in records:
            toks = set(tokenize_text(rec["text"]))
            active_overlap = 0
            for tok in task_tokens:
                if tok in toks:
                    active_overlap += 8 if (len(tok) >= 3 or not tok.isascii()) else 2
                elif len(tok) >= 4 and any(t.startswith(tok) for t in toks):
                    active_overlap += 4
            goal_overlap = 0
            for tok in goal_only:
                if tok in toks:
                    goal_overlap += 2 if (len(tok) >= 3 or not tok.isascii()) else 1
                elif len(tok) >= 4 and any(t.startswith(tok) for t in toks):
                    goal_overlap += 1
            total_overlap = active_overlap + goal_overlap
            scored.append((1 if active_overlap > 0 else 0, active_overlap, total_overlap, rec["updated"], rec["created"], rec["id"], rec))
        matched = [x for x in scored if x[2] > 0]
        matched.sort(key=lambda x: (-x[0], -x[1], -x[2], -x[3], -x[4], x[5]))
        picked = [x[6] for x in matched[:limit]]
        picked_ids = {r["id"] for r in picked}
        if len(picked) < min(limit, fallback_count):
            for rec in records:
                if rec["id"] in picked_ids:
                    continue
                picked.append(rec)
                picked_ids.add(rec["id"])
                if len(picked) >= min(limit, fallback_count):
                    break
        return picked

    def auto_context(self, pid, task_hint="", skip_decisions=(), already_text="", goal_hint="", skip_recalled=(), shown_out=None):
        """Bounded, labelled, native-only memory selection for the current task. Caller holds board.cond."""
        skip_ids = {"d:%d" % int(x) for x in skip_decisions}
        recalled_keys = set(skip_recalled)
        proj_all = self._project_records(pid)
        global_all = self._global_records()
        if not proj_all and not global_all:
            return ""

        proj_candidates = []
        for rec in proj_all:
            # Skip unedited decisions already present in full in this exact same message
            # or already delivered in full in this conversation.
            if rec["source"] == "decision" and not rec["edited"] and rec["id"] in skip_ids:
                continue
            # Skip decisions already auto-recalled at this revision in this conversation.
            if rec["source"] == "decision" and (rec["id"], rec["revision"]) in recalled_keys:
                continue
            if len(rec["text"]) >= 40 and rec["text"] in already_text:
                continue
            proj_candidates.append(rec)

        global_candidates = [
            rec for rec in global_all
            if not (len(rec["text"]) >= 40 and rec["text"] in already_text)
        ]
        if not proj_candidates and not global_candidates:
            return ""

        task_tokens = list(dict.fromkeys(tokenize_text(task_hint)))[:64]
        goal_tokens = list(dict.fromkeys(tokenize_text(goal_hint)))[:64]
        proj_picked = self._select_auto(proj_candidates, task_tokens, goal_tokens, AUTO_PROJECT_LIMIT, fallback_count=2)
        global_picked = self._select_auto(global_candidates, task_tokens, goal_tokens, AUTO_GLOBAL_LIMIT, fallback_count=2)
        if not proj_picked and not global_picked:
            return ""

        header = "Memory for this task (%s):" % MEMORY_WARNING
        footer = "Use search_memory(query) to search all project memories and shared preferences."
        body_budget = AUTO_TOTAL_CHARS - len(header) - len(footer) - 2

        def fmt_auto(rec, max_entry_chars):
            prefix = "- [%s] " % _label_for(rec, include_date=False)
            text_limit = AUTO_ITEM_CHARS
            if max_entry_chars is not None:
                text_limit = min(text_limit, max(40, max_entry_chars - len(prefix)))
            body, clipped = _clip_line(rec["text"], text_limit)
            return prefix + body, clipped

        if proj_picked and global_picked:
            p_slot_floor = min(len(proj_picked), AUTO_MIN_PROJECT)
            g_slot_floor = min(len(global_picked), AUTO_MIN_GLOBAL)
            g_char_floor = AUTO_GLOBAL_FLOOR_CHARS
            p_char_floor = body_budget - g_char_floor
        elif proj_picked:
            p_slot_floor = len(proj_picked)
            g_slot_floor = 0
            p_char_floor, g_char_floor = body_budget, 0
        else:
            p_slot_floor = 0
            g_slot_floor = len(global_picked)
            p_char_floor, g_char_floor = 0, body_budget

        p_entries, p_next, p_used = _pack_scope(proj_picked, 0, p_slot_floor, p_char_floor, fmt_auto, must_take_one=bool(proj_picked))
        g_entries, g_next, g_used = _pack_scope(global_picked, 0, g_slot_floor, g_char_floor, fmt_auto, must_take_one=bool(global_picked))

        rem_chars = max(0, body_budget - p_used - g_used)
        if rem_chars > 0 and p_next < len(proj_picked):
            more_p, p_next, add_p = _pack_scope(proj_picked, p_next, len(proj_picked) - p_next, rem_chars, fmt_auto, must_take_one=False)
            p_entries.extend(more_p)
            rem_chars -= add_p
        if rem_chars > 0 and g_next < len(global_picked):
            more_g, g_next, add_g = _pack_scope(global_picked, g_next, len(global_picked) - g_next, rem_chars, fmt_auto, must_take_one=False)
            g_entries.extend(more_g)

        shown_entries = p_entries + g_entries
        shown = len(shown_entries)
        if not shown:
            return ""
        if shown_out is not None:
            shown_out.extend(proj_picked[:p_next])
            shown_out.extend(global_picked[:g_next])
        lines = [header] + [entry for entry, _ in shown_entries]
        total_available = len(proj_all) + len(global_all)
        if total_available > shown:
            lines.append(footer)
        return "\n".join(lines)
