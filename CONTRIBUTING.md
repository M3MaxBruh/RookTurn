# Contributing

Thank you for helping. Small, focused changes are the easiest to review. For a big one, open an issue first.

## Build and test

You need a Mac with Apple's command line tools and Python 3.9 or later. There is nothing else to install.

```sh
./build.sh                      # builds dist/RookTurn.app offline (built-in search only)
./build.sh --universal          # local build for Apple silicon and Intel, without release metadata
tools/test.sh                   # runs every test, usually in under a minute
tools/test.sh test_show         # only the tests with this in their name
TEST_TIMES=1 tools/test.sh      # also shows each one as it ends, and how long it took
```

The default build downloads nothing and omits the optional Kiroku helper. To opt in locally to the pinned Kiroku v1.4.13 light helper, place both macOS archives listed in `tools/kiroku.py` in a private folder outside the repository and run:

```sh
ROOKTURN_KIROKU_ARCHIVES="/absolute/path/to/folder" ./build.sh
```

The public 0.15.1 ZIP includes Kiroku for explicit project searches. It is off by default. For `tools/release.py`, staging both archives in `Kiroku VERSION` inside the release folder opts that version in. An inherited `ROOKTURN_KIROKU_ARCHIVES` takes precedence. To omit the helper, leave the variable unset and the version folder absent.

Keep archives and binaries out of Git and keep builds offline. When the helper changes, verify both Mac archives against the upstream release. Review the pinned source, lockfile, native code and Rust runtime for both targets. Update `tools/kiroku-license.txt`, `tools/kiroku-notices.txt`, the archive and notice hashes in `tools/kiroku.py` and the expected notice hash in `tests/test_kiroku_package.py` together. Include required attributions, license texts and source access for the new versions.

With `ROOKTURN_KIROKU_ARCHIVES` set, run `tools/test.sh test_kiroku_package` to check both real slices and the packaging safeguards. Before distributing a bundled build, verify that the final ZIP contains `Contents/Helpers/kiroku` and both `kiroku-license.txt` and `kiroku-notices.txt` in `Contents/Resources`.

Always run tests through `tools/test.sh`. Each test gets its own port and data folder. The tests use stand-ins for the agents and the models, so they need no account and spend nothing. They never use your real board.

The tests that open and close windows (`test_terminals.py`, `test_hidden.py`, `test_window.py`) can fail now and then on a busy Mac. Run that one again by itself. If it still fails, open an issue with its whole output, your macOS and Python versions, and what else was running. When a window does not close, the output lists each process that was left; take out anything personal, such as your user name in a path.

To see the page with made-up data, run `python3 tools/preview.py`. It needs no agents and changes nothing. The sample omits Memory and web search state. The browser preview cannot exercise private Mac controls such as the Gemini folder picker.

To try the whole app, also next to one you are using, build it and open a test copy:

```sh
./build.sh
python3 tools/try.py 3
```

It opens a window called RookTurn TEST with two made-up projects, two approvals and a To Do in progress. Its agents are stand-ins, so nothing you allow is run. It has its own home folder, data and port, and does not use your accounts, models or Keychain. Quit it, or let the three minutes pass, and it removes everything it made. Leave out the number for no limit.

## Where things are

| file | what it does |
| --- | --- |
| `src/server.py`, `src/local_server.py` | the board: its rules, its database, the web server, and how agents are started |
| `src/board_mcp.py` | the `board` tools that all agents except local models use |
| `src/grok_agent.py` | runs Grok: speaks its protocol, and asks you before it acts |
| `src/openrouter.py` | OpenRouter: the key, its models and their prices, and what Codex is told to use them |
| `src/index.html` | the whole interface, in one file |
| `src/Dashboard.swift` | the Mac window |
| `src/hidden.py`, `src/keeper.py`, `src/screen.py` | agents without windows |
| `src/approvals.py`, `src/permission_hook.py` | approvals, screen prompt/interruption detection, and the private Mac window socket (`Door`) for approvals, updates, memory and Gemini working folders |
| `src/memory.py`, `src/memory_text.py`, `src/kiroku_search.py` | project and global memory store, text validation, built-in search and optional sandboxed Kiroku ranking |
| `src/phases.py`, `src/changes.py`, `src/claims.py` | parallel phases, file claims and review comparison |
| `src/vault.py` | optional per-project Markdown vault |
| `tools/kiroku.py`, `tools/kiroku-license.txt`, `tools/kiroku-notices.txt` | offline verification and packaging of the pinned Kiroku light helper and its notices |
| `src/terminals.py` | finding and ending exactly the right processes |
| `src/connections.py`, `src/local_agent.py`, `src/web.py` | local models and per-project internet access |
| `src/accounts.py`, `src/catalog.py` | sign-in checks, and the models and effort levels to choose from |
| `src/AGENTS.template.md` | the rules every agent gets |
| `src/app.json` | the app's name, id, version and port. `build.sh` sets the build number in the finished app |
| `CHANGELOG.md` | what changed for the people who use it, version by version |
| `docs/CONTRACT.md` | what the server and the page promise each other. Change it together with the code |

`tools/make_sample.py` makes the sample data for the page again. Run it when you change what the page receives.

## Please keep to these

- Python's standard library only, and no packages for the page.
- Write for people. Say what happened and what to do next, in plain words.
- An agent must never be able to approve its own request. No answer means no. Owner memory actions, approvals, updates and Gemini working-folder changes belong on the authenticated Mac window connection (`Door`), never on HTTP routes or agent tools.
- Never put a key in a command, a log, an error, the page or the database. Tests use made-up keys.
- Do not edit anyone's own Claude, Codex, Gemini or Grok settings.
- End only programs that the app itself started, and check that it is really them.
- New behaviour gets a test. A fix gets a test that failed before.
- A change that people will notice gets a line in `CHANGELOG.md` and a new version in `src/app.json`: the last number for a repair, the middle one for something new. The build number rises by itself with every commit.
- No real names, addresses, keys, paths or private projects in code, tests, pictures or issues.
- Do not use the logos of other companies.

By contributing, you agree that your work is under the [MIT license](LICENSE).
