"""Optional, isolated search ranking using a bundled Kiroku helper over stdio.

Each rank() call runs the bundled helper inside a mandatory macOS sandbox-exec
policy against a fresh private temporary directory with an explicit watcher-off
config.toml and a strict allowlisted environment. It indexes one project's
current records over stdio in standalone MCP mode, ranks them for validated
search terms, verifies every returned ID against the current input, stops any
unreaped helper process, and removes the temporary directory without following
symlinks. Any failure (including missing helper or missing sandbox-exec) returns
None with no unsandboxed fallback so the caller falls back to native search.
"""
import json
import os
import select
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import memory_text

RESOURCES = Path(__file__).resolve().parent
SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
PROTOCOL_VERSION = "2024-11-05"
MAX_RECORDS = 100
MAX_TEXT = 2000
MAX_ID = 256
MAX_TERMS = 12
MAX_TERM = 64
MAX_STDOUT = 2_000_000
MAX_STDERR = 65_536
TIMEOUT = 8.0
MAX_CONCURRENT = 4
SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT)

KIROKU_CONFIG = """\
[embedder]
backend = "none"

[reranker]
enabled = false

[watcher]
enabled = false
embed_new_turns = false

[updates]
check_enabled = false
auto_sync_harnesses = false

[http]
enabled = false

[sleep]
enabled = false

[backup]
enabled = false
"""


def helper_path(resources=None):
    """Return bundled Contents/Helpers/kiroku relative to Resources, or None."""
    base = RESOURCES if resources is None else Path(resources)
    try:
        resolved = base.resolve(strict=True)
    except OSError:
        return None
    if resolved.name != "Resources" or resolved.parent.name != "Contents":
        return None
    helpers = resolved.parent / "Helpers"
    candidate = helpers / "kiroku"
    try:
        h_st = os.lstat(helpers)
        c_st = os.lstat(candidate)
    except OSError:
        return None
    if not stat.S_ISDIR(h_st.st_mode) or not stat.S_ISREG(c_st.st_mode):
        return None
    if not (c_st.st_mode & 0o111) or not os.access(candidate, os.X_OK):
        return None
    return candidate


def _sandbox_exec_path():
    """Return /usr/bin/sandbox-exec on macOS if it is a regular executable, else None."""
    if sys.platform != "darwin":
        return None
    candidate = Path(SANDBOX_EXEC)
    try:
        st = os.lstat(candidate)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or not (st.st_mode & 0o111) or not os.access(candidate, os.X_OK):
        return None
    return candidate


def available():
    """True only when both bundled Contents/Helpers/kiroku and Mac sandbox-exec exist."""
    return helper_path() is not None and _sandbox_exec_path() is not None


def _has_surrogate(text):
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _valid_id(value):
    if not isinstance(value, str) or not value or len(value) > MAX_ID:
        return False
    for ch in value:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF or code < 0x20 or code == 0x7F:
            return False
    return True


def _validate_records(records):
    if not isinstance(records, (list, tuple)) or len(records) > MAX_RECORDS:
        return None
    valid_ids = set()
    indexed = []
    for item in records:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            return None
        rec_id, text = item
        if not _valid_id(rec_id) or rec_id in valid_ids:
            return None
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            return None
        if "\x00" in text or _has_surrogate(text):
            return None
        valid_ids.add(rec_id)
        if text.strip():
            indexed.append((rec_id, text))
    return valid_ids, indexed


def _validate_terms(terms):
    if not isinstance(terms, tuple) or len(terms) > MAX_TERMS:
        return None
    seen = set()
    for term in terms:
        if not isinstance(term, str) or not term or len(term) > MAX_TERM or term in seen:
            return None
        try:
            if memory_text.search_terms(term) != (term,):
                return None
        except ValueError:
            return None
        seen.add(term)
    return terms


def _sbpl_quote(path):
    """Quote a canonical path for macOS SBPL, rejecting control characters."""
    text = str(path)
    if not text or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError("Invalid path for sandbox profile.")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _build_sandbox_profile(helper_real, tmpdir_real):
    """Strict default-deny Seatbelt profile: no network, no children, temp-only R/W."""
    ancestors = []
    seen = set()
    for base in (helper_real, tmpdir_real):
        for parent in reversed(Path(base).parents):
            item = str(parent)
            if item not in seen:
                seen.add(item)
                ancestors.append(item)
    for item in ("/", "/etc", "/private", "/private/etc", "/var", "/private/var", "/tmp", "/private/tmp", "/usr", "/System", "/dev"):
        if item not in seen:
            seen.add(item)
            ancestors.append(item)

    meta_literals = "\n    ".join("(literal %s)" % _sbpl_quote(p) for p in ancestors)
    h_lit = _sbpl_quote(helper_real)
    t_sub = _sbpl_quote(tmpdir_real)
    return "\n".join([
        "(version 1)",
        "(deny default)",
        "(deny network*)",
        "(deny process-fork)",
        "(allow process-exec (literal %s))" % h_lit,
        "(allow process-info* (target self))",
        "(allow signal (target self))",
        "(allow sysctl-read)",
        "(allow file-read* file-write* (subpath %s))" % t_sub,
        "(allow file-read* (literal %s))" % h_lit,
        "(allow file-read-metadata",
        "    %s)" % meta_literals,
        "(allow file-read*",
        '    (literal "/")',
        '    (literal "/dev/null")',
        '    (literal "/dev/zero")',
        '    (literal "/dev/random")',
        '    (literal "/dev/urandom")',
        '    (literal "/etc/localtime")',
        '    (literal "/private/etc/localtime")',
        '    (subpath "/usr/lib")',
        '    (subpath "/usr/share/i18n")',
        '    (subpath "/usr/share/icu")',
        '    (subpath "/usr/share/locale")',
        '    (subpath "/usr/share/zoneinfo")',
        '    (subpath "/private/var/db/timezone")',
        '    (literal "/System/Library/CoreServices/SystemVersion.plist")',
        '    (subpath "/System/Library/Frameworks/CoreFoundation.framework")',
        '    (subpath "/System/Library/dyld")',
        '    (subpath "/System/Cryptexes/OS/System/Library/dyld")',
        '    (subpath "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld"))',
        '(allow file-write* (literal "/dev/null"))',
        "(allow file-map-executable",
        "    (literal %s)" % h_lit,
        '    (subpath "/usr/lib")',
        '    (subpath "/System/Library/Frameworks/CoreFoundation.framework")',
        '    (subpath "/System/Library/dyld")',
        '    (subpath "/System/Cryptexes/OS/System/Library/dyld")',
        '    (subpath "/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld"))',
    ])


def _write_config(data_dir):
    """Write a locked-down config.toml explicitly disabling watcher, updates, and embeddings."""
    config_path = os.path.join(data_dir, "config.toml")
    fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, KIROKU_CONFIG.encode("utf-8"))
    finally:
        os.close(fd)


def _build_env(home_dir, data_dir, work_dir):
    """Strict allowlisted environment with no inherited endpoints, keys, or paths."""
    xdg_cache = os.path.join(home_dir, ".cache")
    xdg_config = os.path.join(home_dir, ".config")
    xdg_data = os.path.join(home_dir, ".local", "share")
    xdg_state = os.path.join(home_dir, ".local", "state")
    xdg_runtime = os.path.join(home_dir, ".runtime")
    for folder in (home_dir, data_dir, work_dir, xdg_cache, xdg_config, xdg_data, xdg_state, xdg_runtime):
        os.makedirs(folder, mode=0o700, exist_ok=True)
    _write_config(data_dir)
    return {
        "HOME": home_dir,
        "TMPDIR": work_dir,
        "XDG_CACHE_HOME": xdg_cache,
        "XDG_CONFIG_HOME": xdg_config,
        "XDG_DATA_HOME": xdg_data,
        "XDG_STATE_HOME": xdg_state,
        "XDG_RUNTIME_DIR": xdg_runtime,
        "KIROKU_DATA_DIR": data_dir,
        "KIROKU_NO_UPDATE_CHECK": "1",
        "KIROKU_EMBED": "0",
        "KIROKU_EMBED_SESSIONS": "0",
        "KIROKU_OPENCODE_PLUGIN_DISABLE": "1",
        "KIROKU_PI_PLUGIN_DISABLE": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
    }


def _stop_process(proc):
    """Terminate an unreaped helper process group and reap it. Never signals after reap."""
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def _remove_entry(parent_fd, name):
    """Remove one entry inside parent_fd without ever following symlinks."""
    st = os.lstat(name, dir_fd=parent_fd)
    if not stat.S_ISDIR(st.st_mode):
        os.unlink(name, dir_fd=parent_fd)
        return
    if (st.st_mode & 0o700) != 0o700:
        os.chmod(name, 0o700, dir_fd=parent_fd, follow_symlinks=False)
    dfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    try:
        os.fchmod(dfd, 0o700)
        for child in os.listdir(dfd):
            try:
                _remove_entry(dfd, child)
            except OSError:
                pass
    finally:
        os.close(dfd)
    os.rmdir(name, dir_fd=parent_fd)


def _cleanup_dir(path):
    """Safely remove a private temporary directory without ever following symlinks."""
    if not path:
        return
    try:
        st = os.lstat(path)
    except OSError:
        return
    if not stat.S_ISDIR(st.st_mode):
        return
    try:
        if (st.st_mode & 0o700) != 0o700:
            os.chmod(path, 0o700, follow_symlinks=False)
        dfd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchmod(dfd, 0o700)
            for child in os.listdir(dfd):
                try:
                    _remove_entry(dfd, child)
                except OSError:
                    pass
        finally:
            os.close(dfd)
        os.rmdir(path)
    except OSError:
        pass


def _build_requests(indexed, terms):
    """Build newline-delimited JSON-RPC 2.0 MCP payload and request id tables."""
    reqs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "rookturn", "version": "1"},
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        },
    ]
    record_req_ids = {}
    rid = 2
    for opaque_id, text in indexed:
        record_req_ids[rid] = opaque_id
        reqs.append({
            "jsonrpc": "2.0",
            "id": rid,
            "method": "tools/call",
            "params": {
                "name": "kiroku_record",
                "arguments": {"title": "-", "narrative": text},
            },
        })
        rid += 1
    search_id = rid
    reqs.append({
        "jsonrpc": "2.0",
        "id": search_id,
        "method": "tools/call",
        "params": {
            "name": "kiroku_search",
            "arguments": {
                "query": " ".join(terms),
                "mode": "fts",
                "scopes": ["episodes"],
                "limit": len(indexed),
            },
        },
    })
    payload = "".join(json.dumps(req, separators=(",", ":")) + "\n" for req in reqs).encode("utf-8")
    return payload, record_req_ids, search_id


def _communicate_bounded(proc, payload, deadline, max_stdout, max_stderr):
    """Exchange stdin/stdout/stderr without pipe deadlocks, enforcing time and byte caps."""
    poller = select.poll()
    stdin_stream, stdout_stream, stderr_stream = proc.stdin, proc.stdout, proc.stderr
    in_fd = stdin_stream.fileno()
    out_fd = stdout_stream.fileno()
    err_fd = stderr_stream.fileno()
    os.set_blocking(in_fd, False)
    os.set_blocking(out_fd, False)
    os.set_blocking(err_fd, False)

    stdin_open = True
    stdout_open = True
    stderr_open = True
    poller.register(in_fd, select.POLLOUT)
    poller.register(out_fd, select.POLLIN)
    poller.register(err_fd, select.POLLIN)

    view = memoryview(payload)
    written = 0
    stdout_chunks = []
    stdout_total = 0
    stderr_total = 0
    aborted = False

    def close_stdin():
        nonlocal stdin_open
        if stdin_open:
            try:
                poller.unregister(in_fd)
            except KeyError:
                pass
            try:
                stdin_stream.close()
            except OSError:
                pass
            stdin_open = False

    def close_stdout():
        nonlocal stdout_open
        if stdout_open:
            try:
                poller.unregister(out_fd)
            except KeyError:
                pass
            try:
                stdout_stream.close()
            except OSError:
                pass
            stdout_open = False

    def close_stderr():
        nonlocal stderr_open
        if stderr_open:
            try:
                poller.unregister(err_fd)
            except KeyError:
                pass
            try:
                stderr_stream.close()
            except OSError:
                pass
            stderr_open = False

    try:
        while not aborted and (stdin_open or stdout_open or stderr_open):
            if not stdout_open and not stderr_open:
                if stdin_open:
                    aborted = True
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                aborted = True
                break
            events = poller.poll(max(1, int(min(remaining, 0.25) * 1000)))
            for fd, ev in events:
                if fd == in_fd and stdin_open:
                    if ev & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
                        close_stdin()
                        aborted = True
                        break
                    if ev & select.POLLOUT:
                        try:
                            n = os.write(in_fd, view[written:written + 65536])
                            if n > 0:
                                written += n
                        except BlockingIOError:
                            pass
                        except OSError:
                            close_stdin()
                            aborted = True
                            break
                        if written >= len(view):
                            close_stdin()
                elif fd == out_fd and stdout_open:
                    if ev & select.POLLNVAL:
                        close_stdout()
                        aborted = True
                        break
                    if ev & (select.POLLIN | select.POLLHUP | select.POLLERR):
                        try:
                            chunk = os.read(out_fd, 65536)
                        except BlockingIOError:
                            continue
                        except OSError:
                            close_stdout()
                            aborted = True
                            break
                        if not chunk:
                            close_stdout()
                        else:
                            stdout_total += len(chunk)
                            if stdout_total > max_stdout:
                                aborted = True
                                break
                            stdout_chunks.append(chunk)
                elif fd == err_fd and stderr_open:
                    if ev & select.POLLNVAL:
                        close_stderr()
                        aborted = True
                        break
                    if ev & (select.POLLIN | select.POLLHUP | select.POLLERR):
                        try:
                            chunk = os.read(err_fd, 65536)
                        except BlockingIOError:
                            continue
                        except OSError:
                            close_stderr()
                            aborted = True
                            break
                        if not chunk:
                            close_stderr()
                        else:
                            stderr_total += len(chunk)
                            if stderr_total > max_stderr:
                                aborted = True
                                break
    finally:
        close_stdin()
        close_stdout()
        close_stderr()

    if aborted or written < len(view):
        return None
    return b"".join(stdout_chunks)


def _tool_json(result):
    """Extract and parse the JSON text payload from an MCP tools/call result."""
    if not isinstance(result, dict) or result.get("isError"):
        return None
    content = result.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
            try:
                parsed = json.loads(item["text"])
            except (ValueError, RecursionError):
                return None
            return parsed if isinstance(parsed, dict) else None
    return None


def _parse_ranking(raw_stdout, record_req_ids, search_id, valid_ids):
    """Parse MCP responses and return verified best-first opaque IDs, or None."""
    try:
        text = raw_stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None

    init_ok = False
    answered_records = set()
    ep_to_opaque = {}
    search_hits = None

    # Only LF frames stdio messages. Unicode line separators are legal JSON string data.
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(msg, dict):
            return None
        if "method" in msg and "id" not in msg:
            continue
        if "id" not in msg or "error" in msg:
            return None
        mid = msg["id"]
        if mid == 1:
            if init_ok or not isinstance(msg.get("result"), dict):
                return None
            init_ok = True
        elif mid in record_req_ids:
            if mid in answered_records:
                return None
            payload = _tool_json(msg.get("result"))
            if not payload:
                return None
            ep_id = payload.get("episode_id")
            if not _valid_id(ep_id):
                return None
            ep_to_opaque.setdefault(ep_id, []).append(record_req_ids[mid])
            answered_records.add(mid)
        elif mid == search_id:
            if search_hits is not None:
                return None
            payload = _tool_json(msg.get("result"))
            if not payload:
                return None
            hits = payload.get("hits")
            if not isinstance(hits, list):
                return None
            search_hits = hits
        else:
            return None

    if not init_ok or len(answered_records) != len(record_req_ids) or search_hits is None:
        return None

    ranked = []
    seen = set()
    for hit in search_hits:
        if not isinstance(hit, dict):
            return None
        item_type = hit.get("item_type")
        if item_type is not None and item_type != "episode":
            return None
        item_id = hit.get("item_id")
        if not isinstance(item_id, str) or item_id not in ep_to_opaque:
            return None
        for opaque_id in ep_to_opaque[item_id]:
            if opaque_id not in valid_ids:
                return None
            if opaque_id not in seen:
                seen.add(opaque_id)
                ranked.append(opaque_id)
    return ranked


def rank(records, terms):
    """Rank one project's records for validated search terms via sandboxed bundled Kiroku.

    records: list/tuple of (opaque_str_id, text) with <=100 entries, each text <=2000 chars.
    terms: tuple validated with memory_text.search_terms.
    Returns a best-first list of verified opaque IDs, or None on any failure.
    """
    helper = helper_path()
    sandbox = _sandbox_exec_path()
    if helper is None or sandbox is None:
        return None
    validated = _validate_records(records)
    if validated is None:
        return None
    valid_ids, indexed = validated
    if _validate_terms(terms) is None:
        return None
    if not indexed or not terms:
        return []

    if not SLOTS.acquire(blocking=False):
        return None

    tmpdir_real = None
    proc = None
    try:
        tmpdir_real = os.path.realpath(tempfile.mkdtemp(prefix="rookturn-kiroku-"))
        os.chmod(tmpdir_real, 0o700, follow_symlinks=False)
        helper_real = os.path.realpath(str(helper))
        home_dir = os.path.join(tmpdir_real, "home")
        data_dir = os.path.join(tmpdir_real, "data")
        work_dir = os.path.join(tmpdir_real, "work")
        env = _build_env(home_dir, data_dir, work_dir)
        profile = _build_sandbox_profile(helper_real, tmpdir_real)
        payload, record_req_ids, search_id = _build_requests(indexed, terms)

        deadline = time.monotonic() + TIMEOUT
        proc = subprocess.Popen(
            [str(sandbox), "-p", profile, helper_real, "--data-dir", data_dir, "mcp", "--standalone"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=work_dir,
            start_new_session=True,
            close_fds=True,
        )
        raw_stdout = _communicate_bounded(proc, payload, deadline, MAX_STDOUT, MAX_STDERR)
        if raw_stdout is None:
            return None

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            rc = proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            return None
        if rc != 0:
            return None

        return _parse_ranking(raw_stdout, record_req_ids, search_id, valid_ids)
    except Exception:
        return None
    finally:
        try:
            _stop_process(proc)
        finally:
            _cleanup_dir(tmpdir_real)
            SLOTS.release()
