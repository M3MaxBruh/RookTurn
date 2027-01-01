"""Isolated Kiroku search adapter tests using native Mach-O stand-ins and synthetic data only."""
import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.environ.get("BOARD_APP") or str(Path(__file__).resolve().parents[1] / "src"))
import kiroku_search  # noqa: E402
from memory_text import search_terms  # noqa: E402


# Compiled once per test run with Apple's C compiler against CoreFoundation, libiconv, and libsqlite3
# (matching Kiroku's system-library footprint) so every test exercises the exact unmodified Seatbelt policy.
STAND_IN_C = r'''
#include <arpa/inet.h>
#include <CoreFoundation/CoreFoundation.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <iconv.h>
#include <netinet/in.h>
#include <signal.h>
#include <sqlite3.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

extern char **environ;

static int parse_mode(const char *argv0, char *out, size_t out_sz) {
    const char *needle = "/Contents/Helpers/";
    const char *p = strstr(argv0, needle);
    if (!p) {
        snprintf(out, out_sz, "fts");
        return 0;
    }
    // Walk back past "<app_name>" to "<mode>".
    const char *app_start = p;
    while (app_start > argv0 && *(app_start - 1) != '/') app_start--;
    if (app_start == argv0) {
        snprintf(out, out_sz, "fts");
        return 0;
    }
    const char *mode_end = app_start - 1;
    const char *mode_start = mode_end;
    while (mode_start > argv0 && *(mode_start - 1) != '/') mode_start--;
    size_t n = (size_t)(mode_end - mode_start);
    if (n >= out_sz) n = out_sz - 1;
    memcpy(out, mode_start, n);
    out[n] = '\0';
    return 0;
}

static const char *find_data_dir(int argc, char **argv) {
    for (int i = 1; i + 1 < argc; i++) {
        if (strcmp(argv[i], "--data-dir") == 0) return argv[i + 1];
    }
    return NULL;
}

static int has_arg(int argc, char **argv, const char *want) {
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], want) == 0) return 1;
    }
    return 0;
}

static int json_get_int(const char *line, const char *key, long *out) {
    char pat[128];
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    const char *p = strstr(line, pat);
    if (!p) return 0;
    p += strlen(pat);
    while (*p == ' ' || *p == '\t') p++;
    if (!isdigit((unsigned char)*p) && *p != '-') return 0;
    char *end = NULL;
    long v = strtol(p, &end, 10);
    if (end == p) return 0;
    *out = v;
    return 1;
}

static char *json_get_str(const char *line, const char *key) {
    char pat[128];
    snprintf(pat, sizeof(pat), "\"%s\":\"", key);
    const char *p = strstr(line, pat);
    if (!p) return NULL;
    p += strlen(pat);
    size_t cap = strlen(p) + 16;
    char *buf = (char *)malloc(cap);
    if (!buf) return NULL;
    size_t len = 0;
    while (*p && *p != '"') {
        if (*p == '\\' && *(p + 1)) {
            p++;
            switch (*p) {
                case '"': buf[len++] = '"'; break;
                case '\\': buf[len++] = '\\'; break;
                case '/': buf[len++] = '/'; break;
                case 'n': buf[len++] = '\n'; break;
                case 'r': buf[len++] = '\r'; break;
                case 't': buf[len++] = '\t'; break;
                case 'u': {
                    if (isxdigit((unsigned char)p[1]) && isxdigit((unsigned char)p[2]) &&
                        isxdigit((unsigned char)p[3]) && isxdigit((unsigned char)p[4])) {
                        char hex[5] = {p[1], p[2], p[3], p[4], '\0'};
                        unsigned int cp = (unsigned int)strtoul(hex, NULL, 16);
                        p += 4;
                        if (cp < 0x80) {
                            buf[len++] = (char)cp;
                        } else if (cp < 0x800) {
                            buf[len++] = (char)(0xC0 | (cp >> 6));
                            buf[len++] = (char)(0x80 | (cp & 0x3F));
                        } else {
                            buf[len++] = (char)(0xE0 | (cp >> 12));
                            buf[len++] = (char)(0x80 | ((cp >> 6) & 0x3F));
                            buf[len++] = (char)(0x80 | (cp & 0x3F));
                        }
                    }
                    break;
                }
                default: buf[len++] = *p; break;
            }
            p++;
        } else {
            buf[len++] = *p++;
        }
    }
    buf[len] = '\0';
    return buf;
}

static uint64_t fnv1a(const char *a, const char *b) {
    uint64_t h = 14695981039346656037ULL;
    for (const unsigned char *p = (const unsigned char *)a; *p; p++) {
        h ^= *p;
        h *= 1099511628211ULL;
    }
    h ^= 0xFF;
    h *= 1099511628211ULL;
    for (const unsigned char *p = (const unsigned char *)b; *p; p++) {
        h ^= *p;
        h *= 1099511628211ULL;
    }
    return h;
}

static int is_blank(const char *s) {
    if (!s) return 1;
    while (*s) {
        if (!isspace((unsigned char)*s)) return 0;
        s++;
    }
    return 1;
}

static int verify_config_toml(const char *data_dir) {
    char cfg[4096];
    snprintf(cfg, sizeof(cfg), "%s/config.toml", data_dir);
    FILE *f = fopen(cfg, "rb");
    if (!f) return 0;
    char buf[4096];
    size_t n = fread(buf, 1, sizeof(buf) - 1, f);
    fclose(f);
    buf[n] = '\0';
    if (!strstr(buf, "[watcher]")) return 0;
    if (!strstr(buf, "enabled = false")) return 0;
    if (!strstr(buf, "embed_new_turns = false")) return 0;
    if (!strstr(buf, "[updates]")) return 0;
    if (!strstr(buf, "check_enabled = false")) return 0;
    if (!strstr(buf, "auto_sync_harnesses = false")) return 0;
    if (!strstr(buf, "[embedder]")) return 0;
    if (!strstr(buf, "backend = \"none\"")) return 0;
    return 1;
}

static int is_allowed_env_key(const char *key, size_t klen) {
    static const char *const allowed[] = {
        "HOME", "TMPDIR",
        "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
        "KIROKU_DATA_DIR", "KIROKU_NO_UPDATE_CHECK", "KIROKU_EMBED", "KIROKU_EMBED_SESSIONS",
        "KIROKU_OPENCODE_PLUGIN_DISABLE", "KIROKU_PI_PLUGIN_DISABLE",
        "LANG", "LC_ALL", "PATH",
        "LC_CTYPE", "__CF_USER_TEXT_ENCODING", NULL
    };
    for (int i = 0; allowed[i]; i++) {
        if (strlen(allowed[i]) == klen && memcmp(allowed[i], key, klen) == 0) return 1;
    }
    return 0;
}

static int extract_kv(const char *text, const char *key, char *out, size_t out_sz) {
    char pat[64];
    snprintf(pat, sizeof(pat), "%s=", key);
    const char *p = strstr(text, pat);
    if (!p) return 0;
    p += strlen(pat);
    size_t i = 0;
    // The synthetic paths may contain spaces. Never probe a truncated path.
    while (*p && *p != '\n') {
        if (i + 1 >= out_sz) return 0;
        out[i++] = *p++;
    }
    out[i] = '\0';
    return i > 0;
}

static int run_sandbox_probe(const char *data_dir, const char *narrative) {
    char outside_read[2048] = {0};
    char outside_write[2048] = {0};
    char port_str[64] = {0};
    char decoy_str[256] = {0};
    if (!extract_kv(narrative, "OUTSIDE_READ", outside_read, sizeof(outside_read))) return 0;
    if (!extract_kv(narrative, "OUTSIDE_WRITE", outside_write, sizeof(outside_write))) return 0;
    if (!extract_kv(narrative, "TRAP_PORT", port_str, sizeof(port_str))) return 0;
    if (!extract_kv(narrative, "DECOY_STR", decoy_str, sizeof(decoy_str))) return 0;
    int port = atoi(port_str);

    // 1. Must verify config.toml disables watcher, updates, and embeddings.
    if (!verify_config_toml(data_dir)) return 0;

    // 2. Must be able to write and read inside private data_dir.
    char inside[4096];
    snprintf(inside, sizeof(inside), "%s/inside.txt", data_dir);
    int ifd = open(inside, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (ifd < 0) return 0;
    if (write(ifd, "ok", 2) != 2) { close(ifd); return 0; }
    close(ifd);

    // 3. Reading the synthetic outside file directly or through a link MUST fail.
    errno = 0;
    int rfd = open(outside_read, O_RDONLY);
    if (rfd >= 0) { close(rfd); return 0; }
    if (errno != EPERM && errno != EACCES) return 0;

    errno = 0;
    int pfd = open("outside-link", O_RDONLY);
    if (pfd >= 0) { close(pfd); return 0; }
    if (errno != EPERM && errno != EACCES) return 0;

    // 4. Creating/writing synthetic outside file MUST be denied by sandbox.
    errno = 0;
    int wfd = open(outside_write, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (wfd >= 0) { close(wfd); return 0; }
    if (errno != EPERM && errno != EACCES) return 0;

    // 4b. Listing parent directory outside private temp dir MUST be denied by sandbox.
    char root_dir[4096];
    snprintf(root_dir, sizeof(root_dir), "%s", data_dir);
    char *slash = strrchr(root_dir, '/');
    if (!slash) return 0;
    *slash = '\0';
    char parent_dir[4096];
    snprintf(parent_dir, sizeof(parent_dir), "%s", root_dir);
    char *pslash = strrchr(parent_dir, '/');
    if (!pslash) return 0;
    *pslash = '\0';
    errno = 0;
    DIR *dp = opendir(parent_dir);
    if (dp != NULL) { closedir(dp); return 0; }
    if (errno != EPERM && errno != EACCES) return 0;

    // 5. Network socket/connect to loopback trap server MUST be denied by sandbox.
    errno = 0;
    int sock = socket(AF_INET, SOCK_STREAM, 0);
    if (sock >= 0) {
        struct sockaddr_in addr;
        memset(&addr, 0, sizeof(addr));
        addr.sin_family = AF_INET;
        addr.sin_port = htons((uint16_t)port);
        inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
        errno = 0;
        int rc = connect(sock, (struct sockaddr *)&addr, sizeof(addr));
        int cerr = errno;
        close(sock);
        if (rc == 0) return 0;
        if (cerr != EPERM && cerr != EACCES) return 0;
    } else if (errno != EPERM && errno != EACCES) {
        return 0;
    }

    // 6. Spawning helper children via fork() MUST be denied by sandbox.
    errno = 0;
    pid_t kid = fork();
    if (kid == 0) _exit(99);
    if (kid > 0) return 0;
    if (errno != EPERM && errno != EACCES) return 0;

    // 7. Strict allowlisted environment and private temp dir checks.
    char cwd[4096];
    if (!getcwd(cwd, sizeof(cwd))) return 0;
    if (strncmp(cwd, root_dir, strlen(root_dir)) != 0) return 0;
    if (strstr(cwd, decoy_str) != NULL) return 0;

    for (char **ep = environ; ep && *ep; ep++) {
        const char *eq = strchr(*ep, '=');
        if (!eq) continue;
        size_t klen = (size_t)(eq - *ep);
        const char *val = eq + 1;
        if (!is_allowed_env_key(*ep, klen)) return 0;
        if (strstr(val, decoy_str) != NULL) return 0;
    }
    const char *v_upd = getenv("KIROKU_NO_UPDATE_CHECK");
    const char *v_emb = getenv("KIROKU_EMBED");
    const char *v_path = getenv("PATH");
    const char *v_home = getenv("HOME");
    const char *v_tmp = getenv("TMPDIR");
    const char *v_data = getenv("KIROKU_DATA_DIR");
    if (!v_upd || strcmp(v_upd, "1") != 0) return 0;
    if (!v_emb || strcmp(v_emb, "0") != 0) return 0;
    if (!v_path || strcmp(v_path, "/usr/bin:/bin") != 0) return 0;
    if (!v_home || strncmp(v_home, root_dir, strlen(root_dir)) != 0) return 0;
    if (!v_tmp || strncmp(v_tmp, root_dir, strlen(root_dir)) != 0) return 0;
    if (!v_data || strcmp(v_data, data_dir) != 0) return 0;

    return 1;
}

static void emit_fts_search(sqlite3 *db, long mid, const char *query, long limit) {
    char *qcopy = strdup(query ? query : "");
    size_t mcap = strlen(qcopy) * 3 + 64;
    char *match_expr = (char *)calloc(1, mcap);
    int first = 1;
    char *tok = strtok(qcopy, " \t\r\n");
    while (tok) {
        if (!first) strcat(match_expr, " AND ");
        strcat(match_expr, "\"");
        for (const char *c = tok; *c; c++) {
            if (*c == '"') strcat(match_expr, "\"\"");
            else {
                size_t cur = strlen(match_expr);
                match_expr[cur] = *c;
                match_expr[cur + 1] = '\0';
            }
        }
        strcat(match_expr, "\"");
        first = 0;
        tok = strtok(NULL, " \t\r\n");
    }
    free(qcopy);

    char *hits_json = (char *)malloc(65536);
    size_t hcap = 65536;
    size_t hlen = 0;
    hlen += (size_t)snprintf(hits_json + hlen, hcap - hlen, "{\\\"hits\\\":[");
    int count = 0;

    if (match_expr[0]) {
        sqlite3_stmt *st = NULL;
        const char *sql =
            "SELECT id, bm25(episodes_fts) AS r FROM episodes_fts "
            "WHERE episodes_fts MATCH ? ORDER BY r ASC LIMIT ?";
        if (sqlite3_prepare_v2(db, sql, -1, &st, NULL) == SQLITE_OK) {
            sqlite3_bind_text(st, 1, match_expr, -1, SQLITE_TRANSIENT);
            sqlite3_bind_int64(st, 2, limit > 0 ? limit : 10);
            while (sqlite3_step(st) == SQLITE_ROW) {
                const char *id = (const char *)sqlite3_column_text(st, 0);
                double score = -sqlite3_column_double(st, 1);
                if (hlen + 256 >= hcap) {
                    hcap *= 2;
                    hits_json = (char *)realloc(hits_json, hcap);
                }
                hlen += (size_t)snprintf(
                    hits_json + hlen, hcap - hlen,
                    "%s{\\\"item_id\\\":\\\"%s\\\",\\\"item_type\\\":\\\"episode\\\",\\\"score\\\":%.6f}",
                    count > 0 ? "," : "", id ? id : "", score);
                count++;
            }
            sqlite3_finalize(st);
        }
    }
    free(match_expr);
    hlen += (size_t)snprintf(hits_json + hlen, hcap - hlen, "],\\\"count\\\":%d}", count);
    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"%s\"}]}}\n",
           mid, hits_json);
    fflush(stdout);
    free(hits_json);
}

int main(int argc, char **argv) {
    char mode[128];
    parse_mode(argv[0], mode, sizeof(mode));

    // Exercise CoreFoundation and libiconv inside the sandbox just like Kiroku.
    CFStringRef cf = CFStringCreateWithCString(kCFAllocatorDefault, mode, kCFStringEncodingUTF8);
    if (!cf) return 3;
    CFRelease(cf);
    iconv_t cd = iconv_open("UTF-8", "UTF-8");
    if (cd == (iconv_t)-1) return 4;
    iconv_close(cd);

    const char *data_dir = find_data_dir(argc, argv);
    if (!data_dir || !has_arg(argc, argv, "mcp") || !has_arg(argc, argv, "--standalone")) {
        return 2;
    }

    if (strcmp(mode, "sleep") == 0) {
        signal(SIGTERM, SIG_IGN);
        pid_t kid = fork();
        if (kid == 0) _exit(99);
        sleep(60);
        return 0;
    }
    if (strcmp(mode, "flood_stdout") == 0 || strcmp(mode, "flood_stdout_lines") == 0 || strcmp(mode, "flood_stderr") == 0) {
        FILE *out = strcmp(mode, "flood_stderr") == 0 ? stderr : stdout;
        const char *unit = strcmp(mode, "flood_stdout_lines") == 0 ? "{\"jsonrpc\":\"2.0\"}\n" : "xxxxxxxxxxxxxxxx";
        size_t ulen = strlen(unit);
        for (int i = 0; i < 40000; i++) {
            if (fwrite(unit, 1, ulen, out) != ulen) break;
        }
        fflush(out);
        sleep(30);
        return 0;
    }
    if (strcmp(mode, "slow") == 0) {
        usleep(350000);
    }

    if (strcmp(mode, "fts") == 0 || strcmp(mode, "readonly_fts") == 0) {
        if (!verify_config_toml(data_dir)) return 5;
    }

    sqlite3 *db = NULL;
    char db_path[4096];
    snprintf(db_path, sizeof(db_path), "%s/kiroku.db", data_dir);
    if (sqlite3_open(db_path, &db) != SQLITE_OK) return 6;
    sqlite3_exec(db, "PRAGMA journal_mode=WAL;", NULL, NULL, NULL);
    sqlite3_exec(db, "CREATE TABLE IF NOT EXISTS episodes (id TEXT PRIMARY KEY, narrative TEXT NOT NULL);", NULL, NULL, NULL);
    sqlite3_exec(db, "CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(id UNINDEXED, narrative, tokenize='porter unicode61');", NULL, NULL, NULL);

    if (strcmp(mode, "readonly_fts") == 0) {
        char ro_dir[4096], ro_file[4096];
        snprintf(ro_dir, sizeof(ro_dir), "%s/locked", data_dir);
        mkdir(ro_dir, 0700);
        snprintf(ro_file, sizeof(ro_file), "%s/note.txt", ro_dir);
        int fd = open(ro_file, O_WRONLY | O_CREAT | O_TRUNC, 0600);
        if (fd >= 0) {
            (void)write(fd, "synthetic", 9);
            close(fd);
            chmod(ro_file, 0400);
        }
        chmod(ro_dir, 0500);
    }

    char first_ep[64] = {0};
    int rec_count = 0;
    int probe_ok = 0;

    char *line = NULL;
    size_t cap = 0;
    ssize_t nread;
    while ((nread = getline(&line, &cap, stdin)) != -1) {
        if (nread <= 1) continue;
        char *method = json_get_str(line, "method");
        long mid = 0;
        int has_id = json_get_int(line, "id", &mid);
        if (!method) continue;

        if (strcmp(method, "initialize") == 0 && has_id) {
            if (strcmp(mode, "bad_json") == 0) {
                printf("not json at all\n");
                fflush(stdout);
                free(method);
                break;
            }
            printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"protocolVersion\":\"2024-11-05\"}}\n", mid);
            fflush(stdout);
        } else if (strcmp(method, "tools/call") == 0 && has_id) {
            char *tool = json_get_str(line, "name");
            if (tool && strcmp(tool, "kiroku_record") == 0) {
                char *title = json_get_str(line, "title");
                char *narrative = json_get_str(line, "narrative");
                if (strcmp(mode, "record_error") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"fail\"}]}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "bad_episode_id") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"episode_id\\\":\\\"\\\"}\"}]}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "missing_record_reply") == 0 && rec_count == 0) {
                    rec_count++;
                } else if (is_blank(title) || is_blank(narrative)) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"Error: narrative must be non-empty\"}]}}\n", mid);
                    fflush(stdout);
                } else {
                    if (strcmp(mode, "sandbox_probe") == 0 && rec_count == 0) {
                        probe_ok = run_sandbox_probe(data_dir, narrative);
                    }
                    uint64_t h = fnv1a(title, narrative);
                    char ep[64];
                    snprintf(ep, sizeof(ep), "ep-synth-%016llx", (unsigned long long)h);
                    if (!first_ep[0]) snprintf(first_ep, sizeof(first_ep), "%s", ep);
                    rec_count++;
                    sqlite3_stmt *chk = NULL;
                    int exists = 0;
                    if (sqlite3_prepare_v2(db, "SELECT 1 FROM episodes WHERE id=?", -1, &chk, NULL) == SQLITE_OK) {
                        sqlite3_bind_text(chk, 1, ep, -1, SQLITE_TRANSIENT);
                        if (sqlite3_step(chk) == SQLITE_ROW) exists = 1;
                        sqlite3_finalize(chk);
                    }
                    if (!exists) {
                        sqlite3_stmt *ins = NULL;
                        if (sqlite3_prepare_v2(db, "INSERT INTO episodes(id, narrative) VALUES(?, ?)", -1, &ins, NULL) == SQLITE_OK) {
                            sqlite3_bind_text(ins, 1, ep, -1, SQLITE_TRANSIENT);
                            sqlite3_bind_text(ins, 2, narrative, -1, SQLITE_TRANSIENT);
                            sqlite3_step(ins);
                            sqlite3_finalize(ins);
                        }
                        if (sqlite3_prepare_v2(db, "INSERT INTO episodes_fts(id, narrative) VALUES(?, ?)", -1, &ins, NULL) == SQLITE_OK) {
                            sqlite3_bind_text(ins, 1, ep, -1, SQLITE_TRANSIENT);
                            sqlite3_bind_text(ins, 2, narrative, -1, SQLITE_TRANSIENT);
                            sqlite3_step(ins);
                            sqlite3_finalize(ins);
                        }
                    }
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"episode_id\\\":\\\"%s\\\",\\\"recorded\\\":true}\"}]}}\n",
                           mid, ep);
                    fflush(stdout);
                }
                free(title);
                free(narrative);
            } else if (tool && strcmp(tool, "kiroku_search") == 0) {
                char *query = json_get_str(line, "query");
                long limit = 10;
                json_get_int(line, "limit", &limit);
                if (strcmp(mode, "sandbox_probe") == 0) {
                    if (probe_ok) {
                        printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":\\\"%s\\\",\\\"item_type\\\":\\\"episode\\\"}]}\"}]}}\n",
                               mid, first_ep);
                    } else {
                        printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"sandbox probe failed\"}]}}\n",
                               mid);
                    }
                    fflush(stdout);
                } else if (strcmp(mode, "search_error") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"search failed\"}]}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "unexpected_id") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":99999,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[]}\"}]}}\n");
                    fflush(stdout);
                } else if (strcmp(mode, "rpc_error") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"error\":{\"code\":-32000,\"message\":\"boom\"}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "unknown_only") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":\\\"ep-foreign-project\\\",\\\"item_type\\\":\\\"episode\\\"}]}\"}]}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "unknown_mixed") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":\\\"%s\\\",\\\"item_type\\\":\\\"episode\\\"},{\\\"item_id\\\":\\\"ep-foreign\\\",\\\"item_type\\\":\\\"episode\\\"}]}\"}]}}\n", mid, first_ep);
                    fflush(stdout);
                } else if (strcmp(mode, "non_string_id") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":999,\\\"item_type\\\":\\\"episode\\\"}]}\"}]}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "empty_id") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":\\\"\\\",\\\"item_type\\\":\\\"episode\\\"}]}\"}]}}\n", mid);
                    fflush(stdout);
                } else if (strcmp(mode, "wrong_type") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":\\\"%s\\\",\\\"item_type\\\":\\\"raw_index\\\"}]}\"}]}}\n", mid, first_ep);
                    fflush(stdout);
                } else if (strcmp(mode, "duplicate_valid") == 0) {
                    printf("{\"jsonrpc\":\"2.0\",\"id\":%ld,\"result\":{\"isError\":false,\"content\":[{\"type\":\"text\",\"text\":\"{\\\"hits\\\":[{\\\"item_id\\\":\\\"%s\\\",\\\"item_type\\\":\\\"episode\\\"},{\\\"item_id\\\":\\\"%s\\\",\\\"item_type\\\":\\\"episode\\\"}]}\"}]}}\n", mid, first_ep, first_ep);
                    fflush(stdout);
                } else {
                    emit_fts_search(db, mid, query, limit);
                }
                free(query);
            }
            free(tool);
        }
        free(method);
    }
    free(line);
    sqlite3_close(db);
    if (strcmp(mode, "nonzero_exit") == 0) return 1;
    return 0;
}
'''


def _compile_stand_in(out_dir):
    src = Path(out_dir) / "standin.c"
    exe = Path(out_dir) / "standin"
    src.write_text(STAND_IN_C, encoding="utf-8")
    res = subprocess.run(
        ["/usr/bin/cc", "-O2", "-Wall", "-Wextra", str(src), "-o", str(exe),
         "-framework", "CoreFoundation", "-liconv", "-lsqlite3"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError("Failed to compile stand-in helper: " + res.stderr)
    os.chmod(exe, 0o755)
    return exe


def _make_bundle(root, mode, stand_in_bin=None, app_name="Synthetic.app"):
    """Create <root>/<mode>/<app_name>/Contents/{Resources,Helpers/kiroku}."""
    contents = Path(root) / mode / app_name / "Contents"
    resources = contents / "Resources"
    helpers = contents / "Helpers"
    resources.mkdir(parents=True, exist_ok=True)
    helpers.mkdir(parents=True, exist_ok=True)
    helper = helpers / "kiroku"
    if stand_in_bin is not None:
        shutil.copy2(stand_in_bin, helper)
        os.chmod(helper, 0o755)
    return resources, helper


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _rookturn_temp_dirs(base_tmp):
    return sorted(p.name for p in Path(base_tmp).glob("rookturn-kiroku-*"))


class KirokuSearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._build_tmp = tempfile.TemporaryDirectory(prefix="ks-build-")
        cls.stand_in = _compile_stand_in(cls._build_tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._build_tmp.cleanup()

    def test_missing_helper_and_no_path_discovery(self):
        with tempfile.TemporaryDirectory(prefix="ks-missing-") as tmp:
            if Path(kiroku_search.__file__).resolve().parent.name != "Resources":
                self.assertFalse(kiroku_search.available())
                self.assertIsNone(kiroku_search.rank([("m1", "harbor lantern")], search_terms("harbor")))

            resources, _ = _make_bundle(tmp, "missing", stand_in_bin=None)
            decoy_bin_dir = Path(tmp) / "decoy-path"
            decoy_bin_dir.mkdir()
            decoy_marker = Path(tmp) / "decoy-ran.txt"
            decoy_kiroku = decoy_bin_dir / "kiroku"
            decoy_kiroku.write_text(
                "#!/bin/sh\necho ran > %s\n" % decoy_marker,
                encoding="utf-8",
            )
            os.chmod(decoy_kiroku, 0o755)

            poisoned = {
                "PATH": str(decoy_bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                "KIROKU_BIN": str(decoy_kiroku),
            }
            with mock.patch.object(kiroku_search, "RESOURCES", resources), mock.patch.dict(os.environ, poisoned):
                self.assertFalse(kiroku_search.available())
                self.assertIsNone(kiroku_search.rank([("m1", "harbor lantern")], search_terms("harbor")))
            self.assertFalse(decoy_marker.exists())

    def test_sandbox_unavailable_fails_back_to_native_without_unsandboxed_fallback(self):
        with tempfile.TemporaryDirectory(prefix="ks-nosb-") as tmp:
            resources, _ = _make_bundle(tmp, "fts", self.stand_in)
            missing_sb = Path(tmp) / "missing-sandbox-exec"
            real_popen = subprocess.Popen
            spawned = []

            def spy_popen(*args, **kwargs):
                p = real_popen(*args, **kwargs)
                spawned.append(args[0])
                return p

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch.object(kiroku_search, "SANDBOX_EXEC", missing_sb), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                self.assertFalse(kiroku_search.available())
                self.assertIsNone(kiroku_search.rank([("m1", "harbor lantern")], search_terms("harbor")))
            self.assertEqual(spawned, [])

    def test_helper_path_rejects_symlinks_dirs_and_non_executable(self):
        with tempfile.TemporaryDirectory(prefix="ks-path-") as tmp:
            bad_res = Path(tmp) / "Other" / "Resources"
            bad_helpers = Path(tmp) / "Other" / "Helpers"
            bad_res.mkdir(parents=True)
            bad_helpers.mkdir(parents=True)
            shutil.copy2(self.stand_in, bad_helpers / "kiroku")
            os.chmod(bad_helpers / "kiroku", 0o755)
            with mock.patch.object(kiroku_search, "RESOURCES", bad_res):
                self.assertFalse(kiroku_search.available())

            resources, helper = _make_bundle(tmp, "fts", self.stand_in)
            os.chmod(helper, 0o644)
            with mock.patch.object(kiroku_search, "RESOURCES", resources):
                self.assertFalse(kiroku_search.available())
                self.assertIsNone(kiroku_search.rank([("m1", "harbor")], search_terms("harbor")))

            helper.unlink()
            helper.mkdir()
            with mock.patch.object(kiroku_search, "RESOURCES", resources):
                self.assertFalse(kiroku_search.available())
            helper.rmdir()

            target = Path(tmp) / "real-target"
            shutil.copy2(self.stand_in, target)
            os.chmod(target, 0o755)
            os.symlink(target, helper)
            with mock.patch.object(kiroku_search, "RESOURCES", resources):
                self.assertFalse(kiroku_search.available())
            helper.unlink()

            helpers_dir = resources.parent / "Helpers"
            helpers_dir.rmdir()
            real_helpers = Path(tmp) / "elsewhere-helpers"
            real_helpers.mkdir()
            shutil.copy2(self.stand_in, real_helpers / "kiroku")
            os.chmod(real_helpers / "kiroku", 0o755)
            os.symlink(real_helpers, helpers_dir)
            with mock.patch.object(kiroku_search, "RESOURCES", resources):
                self.assertFalse(kiroku_search.available())
            helpers_dir.unlink()

            helpers_dir.mkdir()
            shutil.copy2(self.stand_in, helper)
            os.chmod(helper, 0o755)
            with mock.patch.object(kiroku_search, "RESOURCES", resources):
                self.assertTrue(kiroku_search.available())

    def test_cleanup_dir_never_follows_or_chmods_outside_symlinks(self):
        with tempfile.TemporaryDirectory(prefix="ks-clean-") as tmp:
            outside_file = Path(tmp) / "outside-file.txt"
            outside_file.write_text("do-not-touch", encoding="utf-8")
            os.chmod(outside_file, 0o444)

            outside_dir = Path(tmp) / "outside-dir"
            outside_dir.mkdir(mode=0o700)
            outside_inner = outside_dir / "inner.txt"
            outside_inner.write_text("still-here", encoding="utf-8")
            os.chmod(outside_inner, 0o444)
            os.chmod(outside_dir, 0o555)

            victim = Path(tmp) / "rookturn-kiroku-victim"
            victim.mkdir(mode=0o700)
            locked = victim / "locked-sub"
            locked.mkdir(mode=0o700)
            ro_file = locked / "ro.txt"
            ro_file.write_text("inside", encoding="utf-8")
            os.chmod(ro_file, 0o400)
            os.symlink(outside_file, locked / "link-file")
            os.symlink(outside_dir, locked / "link-dir")
            os.symlink(outside_file, victim / "top-link")
            os.chmod(locked, 0o500)
            os.chmod(victim, 0o500)

            try:
                kiroku_search._cleanup_dir(str(victim))
                self.assertFalse(victim.exists())
                self.assertTrue(outside_file.exists())
                self.assertEqual(outside_file.read_text(encoding="utf-8"), "do-not-touch")
                self.assertEqual(stat.S_IMODE(os.lstat(outside_file).st_mode), 0o444)
                self.assertTrue(outside_dir.exists())
                self.assertEqual(stat.S_IMODE(os.lstat(outside_dir).st_mode), 0o555)
                self.assertTrue(outside_inner.exists())
                self.assertEqual(outside_inner.read_text(encoding="utf-8"), "still-here")
                self.assertEqual(stat.S_IMODE(os.lstat(outside_inner).st_mode), 0o444)
            finally:
                os.chmod(outside_dir, 0o700)
                os.chmod(outside_inner, 0o600)
                os.chmod(outside_file, 0o600)

    def test_two_projects_same_ids_opposite_text_isolated(self):
        with tempfile.TemporaryDirectory(prefix="ks-iso-") as tmp:
            work_tmp = Path(tmp) / "tmp"
            work_tmp.mkdir()
            resources, _ = _make_bundle(tmp, "fts", self.stand_in)

            project_a = [
                ("shared-1", "amber harbor beacon guides evening ferries"),
                ("shared-2", "basalt desert trail requires extra canteens"),
            ]
            project_b = [
                ("shared-1", "basalt desert trail requires extra canteens"),
                ("shared-2", "amber harbor beacon guides evening ferries"),
            ]

            data_dirs = []
            real_popen = subprocess.Popen

            def spy_popen(argv, *args, **kwargs):
                if "--data-dir" in argv:
                    data_dirs.append(argv[argv.index("--data-dir") + 1])
                return real_popen(argv, *args, **kwargs)

            results = {}
            errors = []

            def run_query(label, recs, query):
                try:
                    results[label] = kiroku_search.rank(recs, search_terms(query))
                except Exception as exc:
                    errors.append(exc)

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch.object(tempfile, "tempdir", str(work_tmp)), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                self.assertEqual(kiroku_search.rank(project_a, search_terms("amber harbor")), ["shared-1"])
                self.assertEqual(kiroku_search.rank(project_b, search_terms("amber harbor")), ["shared-2"])
                self.assertEqual(kiroku_search.rank(project_a, search_terms("desert canteens")), ["shared-2"])
                self.assertEqual(kiroku_search.rank(project_b, search_terms("desert canteens")), ["shared-1"])

                threads = [
                    threading.Thread(target=run_query, args=("a1", project_a, "ferries")),
                    threading.Thread(target=run_query, args=("b1", project_b, "ferries")),
                    threading.Thread(target=run_query, args=("a2", project_a, "basalt")),
                    threading.Thread(target=run_query, args=("b2", project_b, "basalt")),
                ]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join(timeout=15)

            self.assertEqual(errors, [])
            self.assertEqual(results, {"a1": ["shared-1"], "b1": ["shared-2"], "a2": ["shared-2"], "b2": ["shared-1"]})
            self.assertEqual(len(data_dirs), 8)
            self.assertEqual(len(set(data_dirs)), 8)
            for d in data_dirs:
                self.assertFalse(os.path.exists(d))
            self.assertEqual(_rookturn_temp_dirs(work_tmp), [])

    def test_edits_forget_and_repeat_cleanup(self):
        with tempfile.TemporaryDirectory(prefix="ks-edit-") as tmp:
            work_tmp = Path(tmp) / "tmp"
            work_tmp.mkdir()
            resources, _ = _make_bundle(tmp, "readonly_fts", self.stand_in)

            data_dirs = []
            real_popen = subprocess.Popen

            def spy_popen(argv, *args, **kwargs):
                if "--data-dir" in argv:
                    data_dirs.append(argv[argv.index("--data-dir") + 1])
                return real_popen(argv, *args, **kwargs)

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch.object(tempfile, "tempdir", str(work_tmp)), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                initial = [("rec-1", "amber harbor beacon"), ("rec-2", "silver compass bearing")]
                self.assertEqual(kiroku_search.rank(initial, search_terms("amber")), ["rec-1"])

                edited = [("rec-1", "cobalt glacier bridge"), ("rec-2", "silver compass bearing")]
                self.assertEqual(kiroku_search.rank(edited, search_terms("amber")), [])
                self.assertEqual(kiroku_search.rank(edited, search_terms("cobalt")), ["rec-1"])

                after_forget = [("rec-2", "silver compass bearing")]
                self.assertEqual(kiroku_search.rank(after_forget, search_terms("cobalt")), [])
                self.assertEqual(kiroku_search.rank(after_forget, search_terms("silver")), ["rec-2"])

                for _ in range(3):
                    self.assertEqual(kiroku_search.rank(after_forget, search_terms("compass")), ["rec-2"])

            self.assertEqual(len(data_dirs), 8)
            self.assertEqual(len(set(data_dirs)), 8)
            self.assertEqual(_rookturn_temp_dirs(work_tmp), [])

    def test_ranking_order_dedup_blank_and_empty(self):
        with tempfile.TemporaryDirectory(prefix="ks-order-") as tmp:
            resources, _ = _make_bundle(tmp, "fts", self.stand_in)
            spawns = []
            real_popen = subprocess.Popen

            def spy_popen(*args, **kwargs):
                spawns.append(1)
                return real_popen(*args, **kwargs)

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                records = [
                    ("weak", "harbor notes mention several unrelated sailing logistics and port clocks"),
                    ("strong", "harbor lantern harbor lantern harbor lantern"),
                    ("blank", "   \n\t  "),
                ]
                self.assertEqual(kiroku_search.rank(records, search_terms("harbor")), ["strong", "weak"])

                dups = [
                    ("first-id", "identical emerald lighthouse rule"),
                    ("second-id", "identical emerald lighthouse rule"),
                ]
                self.assertEqual(kiroku_search.rank(dups, search_terms("emerald lighthouse")), ["first-id", "second-id"])

                before = len(spawns)
                self.assertEqual(kiroku_search.rank([], search_terms("harbor")), [])
                self.assertEqual(kiroku_search.rank([("b1", " \n ")], search_terms("harbor")), [])
                self.assertEqual(kiroku_search.rank(records, ()), [])
                self.assertEqual(len(spawns), before)

    def test_input_validation_rejects_bad_records_and_terms(self):
        with tempfile.TemporaryDirectory(prefix="ks-valid-") as tmp:
            resources, _ = _make_bundle(tmp, "fts", self.stand_in)
            spawns = []
            real_popen = subprocess.Popen

            def spy_popen(*args, **kwargs):
                spawns.append(1)
                return real_popen(*args, **kwargs)

            valid_records = [("m1", "harbor lantern")]
            valid_terms = search_terms("harbor")
            too_many_records = [("id-%d" % i, "harbor") for i in range(101)]

            bad_records_cases = [
                None,
                "not-a-list",
                {"m1": "harbor"},
                too_many_records,
                [("m1", "a" * 2001)],
                [("", "harbor")],
                [(123, "harbor")],
                [("m1\n", "harbor")],
                [("m1\x7f", "harbor")],
                [("m1\ud800", "harbor")],
                [("x" * 257, "harbor")],
                [("m1", "harbor"), ("m1", "other")],
                [("m1", 42)],
                [("m1", "bad\x00null")],
                [("m1", "bad\udfff")],
                [("m1",)],
                [("m1", "a", "extra")],
            ]
            bad_terms_cases = [
                None,
                "harbor",
                ["harbor"],
                ("",),
                (123,),
                ("Harbor",),
                ("a b",),
                ("a-b",),
                ("harbor", "harbor"),
                ("a" * 65,),
                tuple("t%d" % i for i in range(13)),
            ]

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                for bad in bad_records_cases:
                    with self.subTest(bad_records=repr(bad)[:60]):
                        self.assertIsNone(kiroku_search.rank(bad, valid_terms))
                for bad in bad_terms_cases:
                    with self.subTest(bad_terms=repr(bad)[:60]):
                        self.assertIsNone(kiroku_search.rank(valid_records, bad))
            self.assertEqual(spawns, [])

    def test_mcp_preserves_unicode_breaks_inside_record_text(self):
        def reply(mid, data):
            body = json.dumps(data, ensure_ascii=False)
            result = {"content": [{"type": "text", "text": body}]}
            return json.dumps({"id": mid, "result": result}, ensure_ascii=False)

        for separator in ("\u0085", "\u2028", "\u2029"):
            with self.subTest(separator=separator):
                messages = [
                    '{"id":1,"result":{}}',
                    reply(2, {"episode_id": "e1"}),
                    reply(3, {"hits": [{"item_id": "e1", "item_type": "episode",
                                        "snippet": "sea" + separator + "lantern"}]}),
                ]
                output = ("\r\n".join(messages) + "\n").encode()
                self.assertEqual(kiroku_search._parse_ranking(output, {2: "row"}, 3, {"row"}), ["row"])

    def test_invalid_helper_ids_and_protocol_errors_fail_closed(self):
        fail_modes = (
            "unknown_only",
            "unknown_mixed",
            "non_string_id",
            "empty_id",
            "wrong_type",
            "record_error",
            "bad_episode_id",
            "search_error",
            "unexpected_id",
            "rpc_error",
            "bad_json",
            "nonzero_exit",
            "missing_record_reply",
        )
        with tempfile.TemporaryDirectory(prefix="ks-badid-") as tmp:
            for mode in fail_modes:
                with self.subTest(mode=mode):
                    resources, _ = _make_bundle(tmp, mode, self.stand_in)
                    with mock.patch.object(kiroku_search, "RESOURCES", resources):
                        self.assertIsNone(kiroku_search.rank([("m1", "harbor"), ("m2", "lantern")], search_terms("harbor")))

            resources, _ = _make_bundle(tmp, "duplicate_valid", self.stand_in)
            with mock.patch.object(kiroku_search, "RESOURCES", resources):
                self.assertEqual(kiroku_search.rank([("m1", "harbor")], search_terms("harbor")), ["m1"])

    def test_excessive_stdout_and_stderr_aborted_and_cleaned(self):
        with tempfile.TemporaryDirectory(prefix="ks-flood-") as tmp:
            work_tmp = Path(tmp) / "tmp"
            work_tmp.mkdir()
            for mode in ("flood_stdout", "flood_stdout_lines", "flood_stderr"):
                with self.subTest(mode=mode):
                    resources, _ = _make_bundle(tmp, mode, self.stand_in)
                    pids = []
                    real_popen = subprocess.Popen

                    def spy_popen(*args, **kwargs):
                        p = real_popen(*args, **kwargs)
                        pids.append(p.pid)
                        return p

                    with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                            mock.patch.object(kiroku_search, "MAX_STDOUT", 32768), \
                            mock.patch.object(kiroku_search, "MAX_STDERR", 16384), \
                            mock.patch.object(kiroku_search, "TIMEOUT", 3.0), \
                            mock.patch.object(tempfile, "tempdir", str(work_tmp)), \
                            mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                        t0 = time.monotonic()
                        res = kiroku_search.rank([("m1", "harbor")], search_terms("harbor"))
                        dt = time.monotonic() - t0
                    self.assertIsNone(res)
                    self.assertLess(dt, 2.5)
                    self.assertEqual(len(pids), 1)
                    self.assertFalse(_pid_alive(pids[0]))
                    self.assertFalse(_pid_alive(-pids[0]))  # the helper's process group
                    self.assertEqual(_rookturn_temp_dirs(work_tmp), [])

    def test_sleeping_helper_timeout_kills_process_and_cleans_up(self):
        with tempfile.TemporaryDirectory(prefix="ks-sleep-") as tmp:
            work_tmp = Path(tmp) / "tmp"
            work_tmp.mkdir()
            resources, _ = _make_bundle(tmp, "sleep", self.stand_in)
            pids = []
            real_popen = subprocess.Popen

            def spy_popen(*args, **kwargs):
                p = real_popen(*args, **kwargs)
                pids.append(p.pid)
                return p

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch.object(kiroku_search, "TIMEOUT", 0.4), \
                    mock.patch.object(tempfile, "tempdir", str(work_tmp)), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                t0 = time.monotonic()
                res = kiroku_search.rank([("m1", "harbor")], search_terms("harbor"))
                dt = time.monotonic() - t0
            self.assertIsNone(res)
            self.assertLess(dt, 3.0)
            self.assertEqual(len(pids), 1)
            self.assertFalse(_pid_alive(pids[0]))
            self.assertFalse(_pid_alive(-pids[0]))
            self.assertEqual(_rookturn_temp_dirs(work_tmp), [])

    def test_stop_process_never_signals_already_reaped_process(self):
        with mock.patch("kiroku_search.os.killpg") as killpg_mock:
            fake_proc = mock.Mock()
            fake_proc.pid = 999999
            fake_proc.poll.return_value = 0
            kiroku_search._stop_process(fake_proc)
            killpg_mock.assert_not_called()
            fake_proc.kill.assert_not_called()
            fake_proc.wait.assert_not_called()

    def test_sandbox_policy_denies_outside_files_network_fork_and_env_redirect(self):
        requests_seen = []

        class TrapHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests_seen.append(("GET", self.path))
                self.send_response(200)
                self.end_headers()

            def do_POST(self):
                requests_seen.append(("POST", self.path))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), TrapHandler)
        port = server.server_address[1]
        self.assertNotIn(port, range(47000, 48000))  # Keep the trap outside the dashboard port range.
        srv_thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        srv_thread.start()

        try:
            with tempfile.TemporaryDirectory(prefix="ks sandbox ") as tmp:
                real_tmp = Path(os.path.realpath(tmp))
                work_tmp = real_tmp / "tmp"
                decoy_home = real_tmp / "decoy-home"
                decoy_data = real_tmp / "decoy-data"
                decoy_xdg = real_tmp / "decoy-xdg"
                decoy_path = real_tmp / "decoy-path"
                for folder in (work_tmp, decoy_home, decoy_data, decoy_xdg, decoy_path):
                    folder.mkdir()

                outside_read = real_tmp / "outside-synthetic-secret.txt"
                outside_read.write_text("synthetic-outside-only", encoding="utf-8")
                outside_write = real_tmp / "outside-must-not-be-created.txt"

                decoy_marker = real_tmp / "decoy-ran.txt"
                decoy_bin = decoy_path / "kiroku"
                decoy_bin.write_text("#!/bin/sh\necho ran > %s\n" % decoy_marker, encoding="utf-8")
                os.chmod(decoy_bin, 0o755)

                resources, helper = _make_bundle(real_tmp, "sandbox_probe", self.stand_in, app_name="Synthetic App.app")
                invocations = []
                real_popen = subprocess.Popen

                def spy_popen(argv, *args, **kwargs):
                    invocations.append((list(argv), dict(kwargs.get("env") or {})))
                    (Path(kwargs["cwd"]) / "outside-link").symlink_to(outside_read)
                    return real_popen(argv, *args, **kwargs)

                poisoned = {
                    "HOME": str(decoy_home),
                    "XDG_DATA_HOME": str(decoy_xdg),
                    "XDG_CONFIG_HOME": str(decoy_xdg),
                    "XDG_CACHE_HOME": str(decoy_xdg),
                    "XDG_STATE_HOME": str(decoy_xdg),
                    "XDG_RUNTIME_DIR": str(decoy_xdg),
                    "PATH": str(decoy_path) + os.pathsep + os.environ.get("PATH", ""),
                    "KIROKU_DATA_DIR": str(decoy_data),
                    "KIROKU_REMOTE_URL": "http://127.0.0.1:%d/mcp" % port,
                    "KIROKU_REMOTE_TOKEN": "synthetic-decoy-token",
                    "KIROKU_HTTP_URL": "http://127.0.0.1:%d/http" % port,
                    "KIROKU_HTTP_TOKEN": "synthetic-decoy-http",
                    "KIROKU_BIN": str(decoy_bin),
                    "KIROKU_EMBEDDER": "http",
                    "KIROKU_VAULT_DIR": str(decoy_data),
                    "KIROKU_INTEGRITY_KEY": "synthetic-decoy-key",
                    "HTTP_PROXY": "http://127.0.0.1:%d" % port,
                    "HTTPS_PROXY": "http://127.0.0.1:%d" % port,
                    "BOARD_TEST_SECRET": "synthetic-decoy-secret",
                    "OPENAI_API_KEY": "sk-synthetic-decoy-key",
                }
                probe_text = (
                    "OUTSIDE_READ=%s\nOUTSIDE_WRITE=%s\nTRAP_PORT=%d\nDECOY_STR=decoy"
                    % (outside_read, outside_write, port)
                )
                with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                        mock.patch.object(tempfile, "tempdir", str(work_tmp)), \
                        mock.patch.dict(os.environ, poisoned), \
                        mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                    # A normal FTS result must never pass for a successful probe.
                    ranked = kiroku_search.rank([("sandbox_verified", probe_text)], search_terms("probeonly"))

                self.assertEqual(ranked, ["sandbox_verified"])
                self.assertEqual(requests_seen, [])
                self.assertFalse(outside_write.exists())
                self.assertEqual(outside_read.read_text(encoding="utf-8"), "synthetic-outside-only")
                self.assertFalse(decoy_marker.exists())
                for decoy in (decoy_home, decoy_data, decoy_xdg):
                    self.assertEqual(list(decoy.iterdir()), [])

                self.assertEqual(len(invocations), 1)
                argv, child_env = invocations[0]
                self.assertEqual(argv[0], "/usr/bin/sandbox-exec")
                self.assertEqual(argv[1], "-p")
                self.assertIn("(deny default)", argv[2])
                self.assertIn("(deny network*)", argv[2])
                self.assertIn("(deny process-fork)", argv[2])
                self.assertEqual(argv[3], os.path.realpath(str(helper)))
                self.assertEqual(argv[4], "--data-dir")
                self.assertEqual(argv[6:], ["mcp", "--standalone"])
                self.assertEqual(Path(argv[5]).parent.parent, work_tmp)
                self.assertEqual(child_env["HOME"], str(Path(argv[5]).parent / "home"))
                self.assertEqual(child_env["KIROKU_DATA_DIR"], argv[5])
                self.assertFalse(set(child_env).intersection({"KIROKU_REMOTE_URL", "KIROKU_SOCKET", "HTTP_PROXY", "HTTPS_PROXY"}))
                self.assertFalse(os.path.exists(argv[5]))
                self.assertEqual(child_env["KIROKU_NO_UPDATE_CHECK"], "1")
                self.assertEqual(child_env["KIROKU_EMBED"], "0")
                self.assertEqual(child_env["PATH"], "/usr/bin:/bin")
                self.assertEqual(_rookturn_temp_dirs(work_tmp), [])
        finally:
            server.shutdown()
            server.server_close()

    def test_concurrency_limit_enforced(self):
        with tempfile.TemporaryDirectory(prefix="ks-conc-") as tmp:
            resources, _ = _make_bundle(tmp, "slow", self.stand_in)
            started = threading.Event()
            spawns = []
            real_popen = subprocess.Popen

            def spy_popen(*args, **kwargs):
                p = real_popen(*args, **kwargs)
                spawns.append(p.pid)
                started.set()
                return p

            first_out = []

            def run_first():
                first_out.append(kiroku_search.rank([("m1", "harbor beacon")], search_terms("harbor")))

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch.object(kiroku_search, "SLOTS", threading.BoundedSemaphore(1)), \
                    mock.patch("kiroku_search.subprocess.Popen", side_effect=spy_popen):
                t1 = threading.Thread(target=run_first)
                t1.start()
                self.assertTrue(started.wait(timeout=3.0))

                second = kiroku_search.rank([("m1", "harbor beacon")], search_terms("harbor"))
                self.assertIsNone(second)
                self.assertEqual(len(spawns), 1)

                t1.join(timeout=5.0)
                self.assertEqual(first_out, [["m1"]])

                third = kiroku_search.rank([("m1", "harbor beacon")], search_terms("harbor"))
                self.assertEqual(third, ["m1"])

    def test_synthetic_10_and_100_records_stand_in(self):
        with tempfile.TemporaryDirectory(prefix="ks-scale-") as tmp:
            work_tmp = Path(tmp) / "tmp"
            work_tmp.mkdir()
            resources, _ = _make_bundle(tmp, "fts", self.stand_in)

            recs_10 = [
                ("n-%02d" % i, "synthetic harbor note %d %s" % (i, "amber beacon " * (4 if i == 7 else 1)))
                for i in range(10)
            ]
            filler = "routine ledger entry " * 90
            recs_100 = [
                ("b-%03d" % i, ("synthetic harbor note %d " % i + ("cobalt lantern " * (5 if i == 42 else 1)) + filler)[:2000])
                for i in range(100)
            ]
            self.assertTrue(all(len(text) <= 2000 for _, text in recs_100))

            with mock.patch.object(kiroku_search, "RESOURCES", resources), \
                    mock.patch.object(tempfile, "tempdir", str(work_tmp)):
                r10 = kiroku_search.rank(recs_10, search_terms("amber beacon"))
                r100 = kiroku_search.rank(recs_100, search_terms("cobalt lantern"))

            self.assertIsNotNone(r10)
            self.assertEqual(len(r10), 10)
            self.assertEqual(r10[0], "n-07")

            self.assertIsNotNone(r100)
            self.assertEqual(len(r100), 100)
            self.assertEqual(r100[0], "b-042")
            self.assertEqual(_rookturn_temp_dirs(work_tmp), [])


if __name__ == "__main__":
    unittest.main()
