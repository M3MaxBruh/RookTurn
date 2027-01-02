# What the page gets and what it can send

This is the agreement between `server.py` and `index.html`. A test compares the server's fields with
`docs/state.sample.json`, which `tools/make_sample.py` writes. To change something, change it here first.

"The owner" is the person whose project it is: the one looking at the page.

Try the page without a running board or any account:

    python3 tools/preview.py          # http://127.0.0.1:47720, made-up states; setup actions work, everything else is accepted and does nothing
    python3 tools/preview.py --list   # every setup screen it can show; http://127.0.0.1:47720/samples switches while it runs
    tools/dev.sh                      # http://127.0.0.1:47730, the real server with throwaway data and no Terminal windows

The app's name is in `src/app.json` and nowhere else. The page writes `{{name}}`, which the server fills in, or uses `state.app.name`.

## Transport

- `GET /api/events` is server-sent events. Each message is the whole state as JSON.
- `GET /api/state` is the same thing once.
- Every change is a `POST` with JSON and the header `X-Board: 1`. Success is 200. A refusal is
  400 with `{"error": "..."}`, written for the owner, so show it as it is.
- A request whose sender has gone is dropped if the board was not free for it yet. Only `/api/quit` and `/api/end-all` count anyway.
- Inside the Mac app, `window.webkit.messageHandlers.dashboard.postMessage("choose-folder")`
  opens the folder picker, which calls the global `folderChosen(path)`. `path` is `""` on cancel.
- Text for the board has a limit: 4,000 characters for a message or task, 8,000 for a report, 300 for a title, 600 for a question, 2,000 for its context or for a
  result, 3,000 for details. Longer text is refused with the limit in `error`, never cut, so keep the draft.
- Keep the page in one self-contained file. Nothing is loaded from the network.

## Agents

| id | what it is | default label |
| --- | --- | --- |
| `claude` | the first Claude chosen, if any | Claude |
| `codex` | the first Codex chosen, if any | Codex |
| `gemini` | the first Gemini chosen, if any | Gemini |
| `grok` | the first Grok chosen, if any | Grok |
| `openrouter` | the first model through OpenRouter, if any | that model's name, such as Large 5 |
| `claude-2`, `codex-2`, `gemini-2`, `grok-2`, `openrouter-2` ... | another of the same kind | Claude 2 |
| `local-1`, `local-2` ... | a model served by oMLX or TensorFold | short model name, such as Example 35B |

Treat ids as opaque: use `kind` for looks and `label` for text. An id is never reused in a
project, and no id is guaranteed to be there: a project can be two Codexes or two local models.
Repeats on the team get a number, such as Example 35B 2, and lose it when no one else shares the name. A name the owner chose stays as written. Labels are at most 40 characters and can contain anything, so escape them.

`project.roster` is the ordered list of ids now on the project. `project.agents[id]` is:

| field | meaning |
| --- | --- |
| `id`, `label` | as above |
| `kind` | `claude`, `codex`, `gemini`, `grok`, `openrouter` or `local` |
| `provider` | `omlx` or `tensorfold` for local agents, else `null` |
| `model` | full model id, or `null` for the usual one of a Claude, Codex, Gemini or Grok |
| `role` | `solo` when alone, `peer` in pair mode; `director` or `member` in director mode |
| `state` | see below |
| `detail` | one plain sentence about the state, or `""`. Always safe to show |
| `activity` | what a local agent is doing right now, such as `Reading server.py`, or `""`. Set while `working` or `looking` |
| `attention` | `true` when the owner has to do something. This is what the Dock badge counts |
| `doing` | number of the To Do in progress, or `null` |
| `owes` | ids of the owner's messages that it still has to answer, oldest first |
| `clock`, `running` | seconds in control so far, and whether it is counting now |
| `quiet` | seconds since its last board call, 0 while listening |
| `plans`, `pick` | planning messages sent, and who it wants to go first |
| `usage` | which entry of the state's `usage.sources` says how much is left of its plan, or `null` for a local model. See How much is left of a plan |
| `can`, `why` | what the owner may do to it now; see Permissions |

`state` is one of:

| state | meaning | attention |
| --- | --- | --- |
| `starting` | just added or reopened, not connected yet | no |
| `listening` | connected and waiting for its turn | no |
| `working` | connected and busy | no |
| `looking` | looking into something for whoever has control, without changing anything. `detail` says what | no |
| `approve` | needs approval, or an answer in its own window. See Approvals | yes |
| `idle` | stopped without handing over; type continue in its Terminal window | yes |
| `offline` | terminal closed, or never connected | no |
| `paused` | closed because work is paused. See Pausing work | no |
| `unavailable` | local agents only: its model or its app has gone away | no |
| `limit` | its plan is used up. See Usage limits | no, but the Dock badge counts it |

A local agent is never `approve`. It goes `unavailable` when its app stops or its model is
unloaded, and `detail` says which. It comes back by itself when the model does. If it had
control, then after a minute control goes to the director, or to the other agent of a pair, and
its To Do is open again. A director also gets control back from a member whose terminal closed.
A pair waits for a closed terminal. A solo agent retains control if disconnected. Do not downgrade a board with a solo project to 0.10.3, whose watcher assumes there is a partner.

## Modes, the director and planning

- `project.mode` is `solo` with one agent, `pair` with two agents of any kind, and `director` with three or more.
- `project.director` is an agent id, or `null` with one or two agents. The owner always chooses it, and any agent can
  direct. Nothing is picked for them, so the page must ask in three places:
  1. New project with three or more agents.
  2. Adding the third agent to a pair.
  3. Removing the director while three or more others stay.
  They can also change it at any time with `set-director`. Back at two agents it is a pair again.
  Each change is announced in the conversation by a system message.
- In a team, the director hands control to any member and a member always hands back. Only the
  director or the owner opens the board. One agent has control at a time in all modes.
- A solo project starts in `working` with the sole agent in control and `planners: []`. It uses `tell_owner` for results and `ask_owner` to request help. Only the owner adds agents. There is no handoff or peer review. The agent can use `open_board` once its work is done or blocked on the owner. A message, decision or completed owner To Do wakes it.
- Adding a second agent keeps current work and control without a planning round. Removing one of two ends planning if necessary, clears the planners and gives the survivor control and outstanding work. A draft for a removed agent must be explicitly readdressed. Solo messages target the actual agent id.
- During planning, `project.planners` holds the two ids who plan, in speaking order. In a pair it is both, in the
  order they were picked. In a team it is the director and the first of the others. They are chosen again if the director
  changes during planning. Everyone else
  waits, and the director takes control when planning ends. In a pair the second planner's last
  pick settles who goes first. Use `planners`, never fixed names, for planning displays.
- `project.turn` is an agent id or `open`.

### What an agent is sent

In a pair both see the last 12 messages. In a team a member gets the last 6 that are to it, from it or to everyone, and only its own To Dos when its turn begins. The director gets the last 12 of all that is
sent to it, by it or to everyone, and what the owner writes to a member or a member to the owner. If others wrote in between, one line says how many. `status` shows an agent every To Do. The page itself always shows everything.

**Status.** An agent's first `status` is complete. It is complete again after the agent has reconnected, started another conversation or, for Claude, had its conversation compacted (the `SessionStart` hook). Otherwise older messages between
agents keep 300 characters and the results of finished To Dos 160, but only those that the agent wrote itself or was given in full earlier in the same conversation. Each says that it is shortened and where the rest is. Never shortened: the
goal, all open To Dos, everything from the owner, open questions, the latest three messages, the latest handover and the latest other message to this agent, and every message or result that names something open, such as #12, D3, Y4 or R5.
The latest handover and the owner's latest six notes to the agent are always among the messages, however old they are. News for the owner takes no other message's place. If earlier messages were meant for the agent, a line says how many.

`full` shortens nothing. `show` gives single items, such as `["D4", "#41", "R2", "M231"]`, or the lists `messages`, `todos` and `owner`. `M` and a number is a message's `id`. A list of messages has 100; `messages before M231` goes on from
there. The director can look up every message, other agents those that were meant for them and any news for the owner.

**The owner's answers** go in full, once, to the agent that asked, the director, and every agent with an open To Do that waited for the answer or names it. An agent that gets such a To Do later gets the answer with it, unless it already has
all of it. In a pair both get answers in full. The others of a team get answers of up to 600 characters in full, and of longer ones the beginning, which says so; the agent that asked and the director are told who got only that. Only the
agent that asked and the director are woken. Until an answer is acknowledged, reminders name it and say how to see it again. A local model has no memory between turns, so it is told everything at each one, and again when a text was too long
for it.

**News for the owner.** With `tell_owner` any agent can write to the owner, with or without control. That is a message of kind `tell` to `owner`, with a notification. It wakes no agent, and it is neither a question nor an approval. The
director gets the first 300 characters at its next turn.

**The owner's messages.** Each one is for one agent to answer: the agent it is sent to. Of a message to everyone it is the director, connected or not, or in a pair whoever has control. The others get it too, with the name of the one that
answers.
- It wakes that agent from `wait`, whoever has control, also while the board is open or work is paused, as long as it is running. One that a pause closed gets it when it is opened. See Pausing work. Without control it is told to read and answer only, and to change no files and no To Dos. `get_reports` returns early for it.
- An agent that is working gets it after the step it is on. Claude reads it beside the result of that step (its `PostToolUse` hook), Gemini before its next thought (`PreInvocation`), and a local model between two steps, also while it looks into
  something. Codex and OpenRouter's models are told in their hidden terminal that there is a message, and read it on the board. What the owner wrote is never typed there. A key is pressed only while the place to type holds nothing, or exactly
  that notice (there is one for a message and one for a pause), so it cannot answer a question or send what someone else is typing. Grok takes a message only after a turn, so its turn is ended when a step is done and goes on with the message.
- A Codex or OpenRouter agent in a Terminal window of its own gets it with its next board call. A Claude or Gemini that is `idle`, or that the owner stopped with Escape, gets it when it goes on. Until then the message stays `waiting`.
- It stays open until the agent answers with `tell_owner`. What it said within a second of being given the message does not count, because that was on its way already. Until then every board answer repeats that the owner waits, and `done` and
  `open_board` are refused. An agent that calls them, or `wait`, a fourth time without an answer may go on, so that a weak model cannot stop everyone, and the conversation says so.
- If the agent is removed, the messages it did not answer go to the director, or without one to the first agent on the list.

**The board's tools** are there before an agent's first question. Codex doesn't start without them (`required`). Claude waits up to five seconds for a server with `alwaysLoad`, and gets tools that come later in the middle of its turn. Grok is given them when its session is made. Gemini's program lists the tools when a turn begins, starts the board's server only then, and that whole turn goes without them. So `board_mcp.py` tells the board once its tools were fetched. If the first turn after a start began before that, Gemini's `PreInvocation` hook ends it before the model is asked, which uses nothing, and a second turn begins. Without a window the app types `continue` for that, only into an empty line, and the `state` is `starting` until then. In a Terminal window of its own, Gemini's screen and the card say to type it.

An agent that has no board tools is told to say so and stop. A call to `/api/agent/...` from `curl` or `wget` is refused and changes nothing. Its `state` is then `idle`, and `detail` says that it doesn't see the board's tools and what to do. The same shows after six reminders without a single board call. The next real board call clears it.

**AGENTS.md** ends its marked part with `Version of this file:` and eight characters that stand for the whole file. The first message still tells every agent to read the file. Claude, Codex and Gemini may skip that, but only if their instructions already
hold that exact line and the end of the file. Without a version, after a change from outside, above 24,000 bytes, with other HTML comments in the file (Claude Code takes them out), and with an end too short or too common to prove anything there is no such exception. For Gemini there is none either if the file begins with a `---` block, which its tool takes out, or includes other files with `@[name](path)`. Grok is always told to read it, because it does so by itself only in a folder it trusts.

## Removed agents

A removed agent leaves `roster` and `agents`. Its messages and finished To Dos stay, with its id
as `sender` or `owner`. Its unfinished To Dos go to the director, or to the agent left in a pair. `project.names` has
every agent the project ever had, so always look names up there:

    "names": {"local-1": {"label": "Example 35B", "kind": "local", "provider": "omlx", "removed": true}, ...}

`names` does not hold `owner` or `system`.

## Permissions

`can` holds booleans. For each `false` there is a sentence in `why` under the same key.

- `agent.can`: `give_control`, `remove`, `reopen` (only when it is `offline`, or while work is paused `paused` or `failed` with a message of the owner to answer), `direct` (can be made
  director: it is a team, and this agent is not the director already)
- `agent.can.pick_up`: there is an earlier conversation to go on with. `why.pick_up` says why not. It does not depend on the state. See Reconnecting
- `project.can`: `open_board`, `add_agent`, `restore` (at least one agent is offline and can be brought back, and work is not paused)
- `project.closing` is true while its Terminal windows are being closed. Adding, restoring and removing are refused meanwhile.

For the first 10 seconds after the board opens, an agent it has not heard from is `offline` but cannot be reopened yet: its
Terminal window may still be open, and then it reconnects by itself. Show that as checking, not as a missing button.

Any agent can be removed, as long as at least one remains. One in the middle of a To Do is closed first, so the answer can take some seconds. If it cannot be closed, it stays, and the error says why.

## Usage limits

A limit is a pause for one agent. It is closed, keeps its conversation, and is opened again a minute after the limit ends. Without a known end that is after 5 minutes, then every hour. Its To Do is open again at once, and control goes to the director or the other of a pair. Nothing opens while work is paused.

These fields are only there when they say something. Without a limit, and with nothing in progress, the state looks as before:

- `agent.limit`: `{until, again, todo, to}`. When it ends, when the app tries again (seconds since 1970, or `null`), the To Do it stopped on, and who has that now if it is someone else. `again` is `null` while it is being tried, while work is paused, and when only the owner can start the next try; `why.try_again` tells the first two apart.
- `agent.can.try_again`, `why.try_again`: only beside `limit`. `POST /api/try-again` with `project` and `agent` tries now.
- `agent.leaves`: `{todos, to, phase}`. What it is in the middle of, and who takes over if it is removed. `to` is `null` if a director has to be chosen first.
- `agent.leaving`: `true` for one that was removed from a team of three during a phase. It is closed, and leaves the list when the other's card is in.

## What a local model can do

`local_agents`, top level next to `projects`, explains what a local model can do. Show it where one is chosen:

    "local_agents": {"can": "Read, search and write files in the project folder, and use the board.",
                     "cannot": "Run commands, open other apps or read files outside the project folder. Internet access is off unless you allow it for this project."}

## Setup: accounts and local models

Four top-level fields, next to `projects`:

    "setup": {"done": false, "owner_name": "", "rules": ""},
    "accounts": [...], "connections": [...], "connection_types": [...]

### First run

Show setup while `setup.done` is false, and let it be opened again later. Every step can be skipped:

1. **Name**, optional. Agents and AGENTS.md use it. Empty means the page says "You" and agents read "the owner".
2. **Accounts.** One is enough, and none is fine with a local model.
3. **Local models.** What was found on this Mac, and two ways to add a connection: to this Mac or to another computer.
4. **First project.** It needs at least one agent. The same kind or local model can appear more than once.

`POST /api/setup/owner` with `name` (40 characters at most, `""` clears it). `POST /api/setup/done` with `{}`.

### My rules for every project

`setup.rules` is the owner's own text, `""` for none. It can have line breaks. Every agent in every project gets it as the owner's rules, such as who should do which work.

`POST /api/setup/rules` with `rules`, a string of 1,000 characters at most (`[...text].length`, since an emoji counts as one). `""` clears it. Spaces at the ends of lines and
characters that cannot be shown are taken out, so show `setup.rules` after saving. A text that is too long is refused with `{"error": "..."}`, never cut. None of the agents' board tools can change it.

When it takes effect, to say next to the field: agents hear about a change the next time they use the board, and nobody is interrupted for it. No file changes at that moment. The rules part of AGENTS.md has the
new text the next time a project starts or its agents reconnect. Local models have it from their next turn. A director also sees it at each of its turns, when it gives out work.

Links to other sites are ordinary `https` links with `target="_blank"`. The Mac window opens them in the default browser.

### Accounts

Each person signs in with the maker's own command-line tool. This app starts that tool and asks it whether it is signed in, in the
same login shell that agents start in, so what a person's own shell setup adds counts here too. It never sees
a password, a key or an email address, so there is none to show.

    {"id": "claude", "name": "Claude", "maker": "Anthropic", "status": "ready", "detail": "Signed in",
     "install_url": "https://...", "install_command": "...", "can": {"sign_in": true, "check": true}, "why": {}}

Always four, in this order: `claude`, `codex`, `gemini`, `grok`. An account's `id` is also the agent `kind`.

| `status` | meaning | what helps |
| --- | --- | --- |
| `checking` | the first look is still running, a few seconds | wait |
| `missing` | the tool is not installed | the link, and `install_command` to copy. The app never runs an installer |
| `signed_out` | installed, not signed in | Sign in |
| `signing_in` | its sign-in is open in Terminal; checked every few seconds, for ten minutes at most | finish there |
| `ready` | signed in | |
| `error` | the tool did not answer; `detail` says so | Check again |

- `POST /api/accounts/sign-in` with `id` opens Terminal at that tool's own sign-in. The account becomes `signing_in`, then `ready` by itself.
- `POST /api/accounts/check` with `id` looks again now. The answer is `{"ok": true}`; the result arrives in the state.
- `install_command` can be `""` when the maker offers only a download. Then show just the link.
- An account that is `missing` or `signed_out` is unavailable in `catalog`, with the reason. One in `error` stays available, because the
  tool may still work.

### Internet for local agents

Internet access defaults to off per project. A URL in Memory alone does not authorize a page request. When enabled, each local agent can make up to 10 searches and open up to 20 pages per turn.

The owner can send `internet: true` with `POST /api/projects` or `POST /api/act/add-agent` (local agents only). The latter leaves the project as it is when the field is absent. Use `POST /api/act/internet` with `{project, on}` to switch an existing project on or off. Only a boolean counts. Board tools cannot change the switch.

A project includes `internet: true` when enabled. It may include `web_activity`, up to 20 entries, newest first, in memory until the app quits. Text is for display only. A request can fail.

    {"agent": "local-1", "kind": "page", "text": "https://example.org/", "time": 1770000000}
    {"agent": "local-1", "kind": "search", "text": "public query", "time": 1769999998}

The top-level `web_search` describes the shared Tavily connection. `left` is an estimate of credits left using the smaller reported account and key limits, or null when unknown. `detail` can report a missing or rejected key, rate limit or exhausted allowance. Save or replace a key with `POST /api/tavily/save` and `{key}`. Send an empty object to `POST /api/tavily/check` to refresh [usage](https://docs.tavily.com/documentation/api-reference/endpoint/usage) or `POST /api/tavily/remove` to stop searching and remove the key from Keychain. The key never comes back in state. Removing it leaves page access alone.

    {"web_search": {"has_key": true, "left": 980, "detail": ""}}

### OpenRouter

Models of many companies, paid by use, with the owner's own key. They are neither an account nor a local model, so they have a part of their own in the state:

    "openrouter": {"status": "ready", "detail": "Ready", "has_key": true, "limit": 5.0, "left": 4.25, "resets": "monthly", "spent_today": 0.38,
                   "free": {"limit": 1000, "left": 955}, "models": 301, "free_models": 13, "listed": 1798235052.7,
                   "note": "Your project files go to OpenRouter and to the company that runs the model.",
                   "key_url": "https://openrouter.ai/keys", "credit_url": "https://openrouter.ai/credits",
                   "can": {"save": true, "remove": true, "check": true}, "why": {}}

| `status` | meaning | what helps |
| --- | --- | --- |
| `none` | no key yet | the link to `key_url`, and a field for the key |
| `checking` | the key is being checked, or its models read, a few seconds | wait |
| `ready` | works | |
| `refused` | OpenRouter does not accept the key, or it is gone from the Keychain; `detail` says which | another key |
| `offline` | it cannot be reached. Agents can still be added if its models are known | Check again |
| `error` | something else; `detail` says what | Check again |

- `POST /api/openrouter/save` with `key` tries the key and keeps it only if OpenRouter accepts it. That takes a moment. An error has the reason, and nothing was saved.
  A saved key is never sent back, so the field is always empty. A new key replaces the old one.
- `POST /api/openrouter/check` looks again now. `POST /api/openrouter/remove` forgets the key. It is refused while an agent uses it.
- `limit` and `left` are dollars for this key, `null` when the key has no limit of its own. Then suggest one: OpenRouter lets the owner set it at `key_url`, and nothing else stops
  an agent from using up their credit. A limit that never resets counts everything the key has spent since it was made, so for an old key a low limit is used up at once: suggest a **new** key with a limit.
  `left` is 0 then, never less, and it says nothing about the credit on the account. `resets` is `daily`, `weekly`, `monthly` or `null`. What is left on the whole account is only at `credit_url`.
- `spent_today` counts everything done with this key, in this app or elsewhere. `free` is the number of requests to free models for today, `null` if unknown. Both days begin at midnight UTC.
- Show `note` before the owner adds such an agent.
- OpenRouter's models run in the Codex tool. It has to be installed, but not signed in. The owner's own Codex agents are not changed by this.

There are hundreds of models, so they are not in the state. `GET /api/openrouter/models` gives `{"listed": ..., "note": "...", "models": [...]}`, by maker and name. Ask again when `listed` in the state has changed.

    {"id": "example/large", "label": "Large 5", "maker": "Example", "free": false, "price": {"in": 8.0, "out": 40.0}, "small_job": 1.4, "dearer_from": 272000,
     "context": 262144, "efforts": ["low", "medium", "high"], "effort": "medium", "warning": ""}

- `price` is dollars for a million tokens, read and written. `dearer_from` is the number of tokens in one conversation from which it costs more, or `null`.
- `small_job` is a rough figure in dollars for one small file, planning included. It comes from one job that was counted, so say "about". A longer job costs many times that.
- A free model has 0 for all three. `warning` then says what is different about it. A paid one can have a `warning` too, such as a day on which it ends.
- `efforts` is a list of ids here, with the same words as in `catalog`. Empty means no effort setting.
- `maker` and `label` were written by others. Show them as text.

### How much is left of a plan

All agents that use one plan share what is left of it, so the numbers are in the state once, by source. `agent.usage` is the key of the source that counts for that agent.

    "usage": {"on": true, "sources": {
      "claude": {"id": "claude", "name": "Claude", "unit": "percent", "state": "ok", "text": "58%", "left": 58, "limit": null, "spent_today": null, "level": "green",
                 "window": "weekly", "resets": 1766900000.0, "read": 1766700000.0, "why": "",
                 "windows": [{"id": "session", "label": "5-hour", "left": 91, "text": "91%", "resets": 1766710000.0, "level": "green"},
                             {"id": "weekly", "label": "Weekly", "left": 58, "text": "58%", "resets": 1766900000.0, "level": "green"},
                             {"id": "model", "label": "Weekly, Large", "left": 75, "text": "75%", "resets": 1766900000.0, "level": "green"}]}}}

The sources are always `claude`, `codex`, `gemini`, `grok`, `openrouter` and `openrouter_free`, which is for agents with a free model. With `on: false` there are none, and a card shows nothing.

| `state` | meaning | what to show |
| --- | --- | --- |
| `ok` | a current reading | `text`, in the color of `level` |
| `old` | the last reading is no longer current: a try failed, it is too long ago, or the limit has been reset since | `text` in grey, or nothing if it is `""`. `why` says which |
| `waiting` | nothing was read yet | nothing, or a quiet placeholder |
| `signed_out` | its tool is signed out, or OpenRouter has no key that works | nothing. `why` for the details |
| `unavailable` | it was asked, and gave no numbers | nothing. `why` for the details |
| `none` | this maker's tool does not say it, which is so for Grok | nothing. `why` for the details |

- `text` is ready to show: `58%`, `<1%`, `$4.25`, `955 requests`, or for an OpenRouter key without a limit of its own `$0.38 today`. That last one is what was **spent**, so say so: `left` is `null` then.
- `unit` is `percent`, `dollars` or `requests`. `left`, `limit` and `spent_today` are plain numbers in that unit, `null` when unknown.
- `level` is `green`, `yellow`, `red` or `null` for no color. For a plan it goes by pace: the share that is left, divided by the share of the time until the reset that is left. From 0.9 it is green, from 0.55 yellow,
  below that red, and red when nothing is left. So 20% on the last day can be green, and 60% on the second day yellow. OpenRouter has no pace: red when nothing is left, yellow below a tenth of the limit, otherwise `null`. Never show color alone.
- The percentage on the card is that of the weekly limit, or of the longest one there is. When the 5-hour limit is used up, it is that one instead, with 0% in red, because nothing goes until its reset. `window` says which one is shown.
- `windows` is for the details, in the tool's order. `id` is `session`, `weekly`, `model` or `other`, and more than one can be `model`: a limit for one model only, which is never on the card. `left` is `null` once its `resets` has passed. OpenRouter has none.
- `read` and `resets` are seconds since 1970, or `null`. `label` and `why` are this app's own words, except for the name of a model.

To show the 5-hour and the weekly limit side by side, take the entries of `windows` with the ids `session` and `weekly`. Each has its own `text`, `level` and `resets`. Either can be missing: then there is only the other one. When the source is `old`, their `level` is `null`, too.

Each maker's own tool is asked every five minutes, and only while an agent of that kind is open in a project that is not paused. While less than 30% of the 5 hours is left, Claude and Codex are asked every two minutes. That uses no tokens. Gemini is asked only after one of its agents worked, and at most every 15 minutes.
OpenRouter's numbers are those that its settings show. What a tool answers can hold account details. Only numbers, times and this app's own words leave `usage.py`.

`POST /api/setup/usage` with `on`, `true` or `false`: "Show how much is left of your plans". It is on at first. Off means that no tool is asked, what was read is forgotten, and the agents hear nothing of it either.

**What the agents hear of it.** Nothing here is a field of the state. The director, both of a pair and an agent that works alone see it in their team list: "5-hour 62% left, week 41%". A limit is low when 15% or less of the 5 hours is left, or 5% or less of the week,
and its `level` is not green, so it will not last until the reset. Then each agent on that plan hears once to bring its work to a point where someone else can go on, and the director hears who shares the plan, so that it gives them nothing big. They read it with
the next answer of the board, or beside the result of a step. It wakes nobody, and an old reading says nothing.

### Local model connections

    {"id": "ollama", "type": "ollama", "name": "Ollama", "url": "http://127.0.0.1:11434/v1", "found": true, "network": false,
     "status": "ready", "detail": "1 model loaded", "trouble": "", "has_key": false, "key_source": null,
     "can": {"edit": true, "remove": false, "use_app_key": false}, "why": {"remove": "Found on this Mac, so it is always listed."},
     "models": [...]}

- `type` is `ollama`, `lmstudio`, `omlx`, `tensorfold` or `custom`. Use it for looks. Use `id` for everything you send.
- An app found on this Mac has its type as `id` and `found: true`. It is listed when it is installed or running. Added ones are `c1`, `c2` and
  so on, never reused. The list can be empty.
- `url` is the tidy address, ending in `/v1` unless another path was given. It is `""` when an app is not running and its address is unknown.
- `network` is true when it is another computer. Say so wherever its models are chosen, since project files are sent there.
- `key_source` is `null`, `keychain` (saved in the Mac's Keychain), `memory` (TensorFold: gone when the app or the model restarts), or `app`
  (oMLX's own key file, read each time it is needed). The key itself is never sent to the page.

| `status` | meaning |
| --- | --- |
| `checking` | not looked at yet |
| `ready` | at least one model can be used now |
| `empty` | it answers, but has no usable model. `detail` says why |
| `locked` | it wants a key, or did not accept the saved one. `has_key` tells which |
| `off` | nothing answers there |
| `error` | something answers, but not in a way this app understands |

`trouble` is `""`, or why another computer cannot be reached. `detail` then says it in full, with what to do. It is always `""` for this Mac.

| `trouble` | meaning |
| --- | --- |
| `blocked` | this Mac cannot reach it. macOS may be blocking the app, which it does not say, so the text covers that and a computer that is off |
| `not_found` | its name is not found. The same two reasons |
| `not_shared` | it is on, but nothing answers at that port: the server is not running, or only answers its own Mac |
| `asleep` | it does not answer in time |

The first attempt to reach another computer makes macOS ask the owner about the local network, and that attempt can fail while the question is open.

Each model:

    {"id": "example-30b", "label": "Example 30b", "loaded": true, "usable": true, "why": "", "warning": "", "context": 32768}

- `usable` decides whether it can be chosen. When false, `why` is the reason: list it, but do not let it be picked.
- `loaded` is `true`, `false`, or `null` when the server does not say. Ollama loads a model on first use, and so does LM Studio unless that is
  turned off, so there a model can be usable and not loaded. oMLX and TensorFold models are usable only when loaded.
- `warning` can be set on a usable model: show it before it is chosen. Examples: a small context, tool use not confirmed, a slow first answer.
- `context` is how many tokens fit in one conversation, or `null` when unknown.

`connection_types` is what Add connection offers, in order:

    {"type": "ollama", "name": "Ollama", "example_url": "http://127.0.0.1:11434", "key": "none", "hint": "...", "help_url": "https://...",
     "share": "..."}

`key` is `none`, `optional` or `required`. It says whether to show the field at first, not whether one is accepted: a server behind a proxy may want one.
`help_url` can be `""`; then show no link. `hint` is about a server on this Mac. `share` says what to switch on at another computer.

### Testing and saving a connection

- `POST /api/connections/test` with `id`, or `type` and `url`, and `key` if one was typed. Nothing is saved.
- `POST /api/connections/save` with the same, plus `name`. Without `id` it adds one and returns its `id`. An unknown `id` is refused.
- `POST /api/connections/remove` with `id`. Refused, naming the project, while an agent uses it.

Both `test` and `save` answer 200 with `ok`, `detail`, `trouble` and the tidy `url`. `test` adds `models`. **Look at `ok`, not at the status code.**
When `ok` is false nothing was saved, and one of these can be true:

| field | meaning | next |
| --- | --- | --- |
| `needs_key` | the server wants a key, or the address changed so the saved one was not sent | ask for the key |
| `needs_network_consent` | it is another computer, named in `host`. It has not been contacted | explain, and only after a clear yes send the same again with `allow_network: true` |

A name that cannot be found right now may belong to another computer, so it asks for consent as well. A yes is remembered only when it is saved.

Neither is set when nothing answered, or the answer was not understood. `save` with `anyway: true` then keeps the address all the same, for a server that
is off right now.

A malformed address, a public internet address, a missing name or a name longer than 40 characters is a refusal: status 400 and `error`.

Rules the page can rely on:

- **Address.** `http` or `https`, with or without `/v1`. One with a user name, password, query or `#` part is refused.
- **Public addresses.** A name is refused if any of its addresses is public, also when that happens later: the connection then becomes `error`.
- **Key.** Leaving `key` out or empty keeps the saved one. `clear_key: true` without a new key always removes it and answers `ok: true`,
  whatever the server says and even when it is off. A server that wants a key then shows as `locked`. Use a password field and clear it after sending.
  Up to about 1,800 characters fit in the Keychain. A longer one is refused, and nothing is saved.
- **Saved key.** `{id}` alone tests the saved address with the saved key. `{id, url}` uses that key only if scheme, host and port are the same.
  Otherwise nothing is sent, and the answer has `needs_key`. Saving another scheme, host or port without a key drops the old key.
- **oMLX.** When it is `locked` and `can.use_app_key` is true, offer to read the key from oMLX's own file. Send `id` and `use_app_key: true`. The file is not
  opened before that. `clear_key: true` stops it.
- **TensorFold.** Each model it loads gets a new address and key. When it is `locked`, ask for both, which TensorFold offers to copy as its Local API connection.
- **Consent.** This Mac needs none. For another computer it is remembered for exactly that scheme, host and port. Warn that project files are sent there, and
  that with `http` others on the network could read them. Redirects are never followed and proxies are never used.

### Choosing models

`catalog` has `claude`, `codex`, `gemini`, `grok` and `openrouter`, then one entry per connection, with the connection's id as `id` and its `type`. To add a local agent, send that
id as `kind`. The agent then has `kind: "local"`, `provider` (the connection id) and `provider_type`. So has its entry in `names`.

- Models in a local entry are only the usable ones. Those that are not usable are in `connections`.
- `usual` is set for Claude, Codex, Gemini and Grok: `{"label": "Your usual model", "hint": "..."}`. Offer it as the first choice. It means sending no `model`
  and no `effort`, so the tool starts on the person's own settings.
- `model` is what to select first. `null` means `usual`. It is a model's id only when the person's own settings name that model.

- The entry for OpenRouter has `apart: true`, no `models` and no `usual`: its models come from `/api/openrouter/models`, and one has to be chosen. Send `kind: "openrouter"` with that model's id
  as `model`, and an `effort` if it has any.

### Later additions

New states, fields and actions can appear. Show an agent, account or connection whose state you do not know with its `detail`, and offer only what `can` allows.

## Agents without windows, and approvals

### Hidden agents

Claude, Codex, Gemini, Grok and OpenRouter's models run in a terminal that nobody sees. Each agent has these fields too:

| field | meaning |
| --- | --- |
| `hidden` | it runs without a window. False for a local model, which has no terminal, and for an agent opened in an ordinary window |
| `shown` | a window onto it is open right now |
| `can.show` | Show is possible |
| `can.use_window` | it can be started in an ordinary Terminal window instead |

- `POST /api/act/show` with `agent` opens a Terminal window onto the running agent, or brings the open one forward. Closing that window leaves the agent running.
- `POST /api/act/use-window` with `agent` starts it again in an ordinary Terminal window. Offer it when the state is `failed`. That counts for this one start: the next one is hidden again.
- With `"windows": true` in `config.json`, every agent gets an ordinary Terminal window at every start. Its approvals are then answered there.
- **The owner closes an agent's own window** (not one from Show). What runs in it ends with it, so the board opens the agent once more, hidden and with its conversation, and says so in the conversation of the project. Not if the app itself
  ended it (a pause, a limit, a removal, an update, quitting), not if it had left by itself before, and never a second time by itself. If it cannot start, its state is `failed`; if it ends within a minute, `offline`. With `"windows": true` it is not
  opened again. In all three cases `detail` begins with "Its Terminal window was closed". Its To Do or card follows the same rules as for any agent that is not connected.
- `reopen`, `restore` and `restore-all` also try agents that are `failed` again.
- Agents keep running after a crash, a forced quit or an update of the app, and reconnect. A proper quit ends them (see Quitting). Removing a project ends its own agents, shown or not. In the removal plan, `windows` counts only
  windows that are open, and an entry has `hidden: true` when it has none.

Two more values of `state`:

| state | meaning | attention |
| --- | --- | --- |
| `trust` | waiting for an answer about the folder. There is an approval for it | yes |
| `failed` | it could not start without a window. `detail` says why | yes |

### Approvals

`project.approvals` is what waits for the owner, oldest first. Show them as A1, A2 and so on, first in For you.

    {"num": 1, "agent": "claude-2", "kind": "command", "title": "Run a command", "text": "rm -rf build", "odd": false,
     "said": "Remove the build folder", "warning": "", "steps": [], "folder": "/Users/you/Projects/Harbor Notes",
     "created": 1700000000.0, "expires": 1700086400.0, "mark": "9f2c0a17be", "can": {"answer": true, "show": true}, "why": {}}

| `kind` | what is asked | `text` |
| --- | --- | --- |
| `command` | run a shell command | the whole command |
| `edit` | change a file | the file and the change |
| `tool` | use another tool | its name and everything it was given |
| `trust` | trust this folder | the folder |
| `setup` | Codex wants its approval link to this app reviewed. Once on this Mac, and again if that command changes, in its own window. It stays while the review is on the agent's screen, also when the agent is on the board by then | the command to compare. `steps` says what to do |
| `other` | something only the agent's own window can answer, or an agent that takes long to start | what is known about it |

- **`text` is always whole.** Show all of it in a fixed-width font, with scrolling if it is long. Never shorten it, and do not hide its end behind a "more" button.
- `odd` is true when it held invisible or misleading characters. They are spelled out in `text`, such as `[U+202E]`. Point that out.
- `steps` is empty, except for `setup`: what the owner does in the agent's window, one line each. Show them as a numbered list above `text`, and say that `text` is only for comparing, because it
  looks like something to run.
- `said` is the agent's own explanation. Label it as the agent's words, because it can be wrong.
- `warning` is the tool's own warning. Show it prominently. It can arrive a moment after the request.
- `expires` is when the request is denied by itself, in seconds since 1970. It is the real limit: the tool's own countdown when it has one, or else a day, so
  that an agent waits for someone who is away, as it would in its own window. Show a countdown only in the last 10 minutes. It can change. `null`
  means no limit: the agent just waits, as with `trust`.
- `mark` stands for what the request says right now, its warning included. Send back the one that was on show when the owner clicked. An Allow with another one
  is refused, because the owner had not seen the change.
- `can.answer: false` means that only the agent's own window can answer. Show `why.answer` and the Show button.

A request leaves the list when it is answered here or in the agent's window, when time runs out, or when the agent ends. `project.settled` has the last 10:
`{num, agent, title, outcome, at}`, where `outcome` is `allowed`, `denied`, `expired` (no answer, so denied), `window` (answered in the agent's window) or `gone` (the agent ended). This list is kept in memory, so it starts empty when the app opens. The numbers go on.

No answer means deny, wherever the tool allows it. That includes the app closing, and requests made while it is closed. Allow counts for that one request. There is no "always allow".

### Answering

**There is no web address for answers.** Agents can run commands, so they could call one. Only the app's own window can answer:

    if (window.webkit?.messageHandlers?.approval)
      window.webkit.messageHandlers.approval.postMessage({project: 1, num: 1, answer: "allow", mark: "9f2c0a17be"})      // or "deny"

The window calls the global `approvalAnswered({project, num, ok, error})` back. When `ok` is false nothing was allowed: show `error`. A late answer is one such case. If the tool still asks after an Allow, a new request says so.

- In a plain browser that handler does not exist. Show the request without Allow and Deny, say that the app's window can answer it, and offer Show.
- For `trust`, `allow` means trust this folder, and `deny` means the agent ends.
- Keep Allow and Deny off for the first second after a request appears or moves, so a click meant for something else cannot land on it. No keyboard shortcut for Allow, and never
  give it the focus by itself.

How it works: the window passes the answer over a private connection on this Mac, not over the web server. The server asks macOS which program is at the other end, before and after the
answer, and accepts only the app's own. That program is signed so that others cannot load code into it. It sends an answer only if the page came from the server at the other end.

The page is sent with a strict Content-Security-Policy: only its own script and style run, known by their hashes, and nothing loads from or goes anywhere else. So keep one
`<script>` and one `<style>` block, without attributes, and no `on...` or `style` attributes. Setting `element.style` from the script is fine.

What that does not protect against: agents run as the same macOS user as the app. A program that sets out to do harm could change the app's files, the tools' settings or its own
terminal, or control the screen if macOS lets it. This stops an agent from approving its own request by calling this app. It is not a sandbox.

### What each tool allows

| | answered in the app | only in its own window |
| --- | --- | --- |
| Claude | permission requests, its warning about dangerous removals, folder trust | network requests from a sandboxed command, questions, signing in again |
| Codex | permission requests, once its link to this app has been reviewed; folder trust if it asks | that review; everything, if it was declined |
| Gemini | folder trust | permission requests |
| Grok | permission requests | a very long request, and what to do when its plan's limit is reached or its sign-in has ended |

Grok has no hook that can say yes for the owner. It asks over the Agent Client Protocol instead, so `grok_agent.py` runs in its terminal and starts Grok from there. It passes each request on and takes back exactly one answer: allow once, or no. It never
uses Grok's ways to allow more than that. After a no Grok ends its turn, so it is told why and carries on. Whatever Grok writes on its screen is never read as a question. When its limit is
reached, its sign-in has ended or its maker's server fails, the request has the kind `other` and a title that says so. It goes on when the owner types `continue` in its window.

A model of OpenRouter asks through Codex's hook, as Codex does. When OpenRouter refuses, the agent stops, and For you has a card of kind `other` with the reason: no credit, a key that does not
work, a limit, or a model that is gone. If its model was only busy, the agent tries again by itself a few times first; until then its state is `working`, with a `detail` that says so.

## Models and effort

The state has a top-level `catalog`: what the owner can choose, one entry per kind, always in the same order.

    {"id": "claude", "type": "claude", "name": "Claude", "local": false, "available": true, "reason": "", "model": null,
     "usual": {"label": "Your usual model", "hint": "..."},
     "models": [{"id": "opus", "label": "Claude Opus", "hint": "Complex work", "size": 4, "warning": "",
                 "efforts": [{"id": "low", "label": "Low"}, ...], "effort": "medium"}]}

- `id` is the `kind` to send: `claude`, `codex`, `gemini`, `grok`, `openrouter`, or a connection's id. See Choosing models.
- `models` can be empty while `available` is true: Codex keeps its list of models on this Mac, and before its first use there is none. The agent then
  joins with no `model`, on its own usual settings.
- `available: false` comes with a `reason` to show, and usually no models. For a local entry,
  `connections` has the rest, such as `locked`.
- `model` is the one to select first, `null` for the usual one. Each model's own `effort` is the level to select first for it.
- `efforts` differs by model. Reset the effort when the model changes.
  An empty list means the model has no effort setting, so hide the control.
- `warning` is not empty when a choice may cost extra. Show it before the owner confirms.
- `size` runs from 1, the leanest, to 5, the most powerful. It is not a price.
- The list can change at any time, for instance when a local model is unloaded. Keep the owner's choice while it is still offered.

Gemini's models come from Google's `agy` command, asked once its account is `ready` and every half hour after that. Until the answer, `models` is empty.
Google asks once per folder whether you trust it, so a `starting` Gemini has that as its `detail`. Google AI credits are off for every session, so a Gemini stops when the plan's own quota is used up.

Grok's models come from Grok itself, as often as Gemini's. One that is not Grok's own has a `warning`, because it may be billed separately.

Every agent has `model_label` and `effort_label` to show, next to `model` and `effort`. An agent
added without a choice has `effort: null` and a label such as `Codex, usual model`.

`lean` at the top level is the rule every director is given, for the page to show or link beside the director choice: it plans and reviews, and the members do the work. If it starts a To Do
of its own while a member that is not a local model could take it, the answer reminds it of that, and refuses nothing. Each
director also gets the model, effort and size of every member, and the team's order from leanest to most powerful.

## Other project fields

- `id`, `name`, `path`, `goal`, `phase` (`planning` or `working`), `stop` (the owner paused work), `stopped` (and nobody is running any more, except those that stay), `refresh` (it is paused only until all agents have started again), `closes_at` (`null`, or when the first agents are closed after the click). See Pausing work.
- `vault`: `null`, or the project's folder of notes. See The vault.
- `todos[]`: `num`, `owner`, `title`, `status` (`open`, `doing`, `blocked`, `done`), `note`.
- `looks[]`: questions that are out now: `num`, `asker`, `agent`, `task`, `created`, `started`. Show them as
  R1, R2 and so on. Each leaves the list when its report is in. Several agents can be `looking` at once,
  but still only `turn` has control. Only agents can ask; the owner has no action for it.
- `batch`: only there while a phase runs. See Phases.
- `decisions[]`, shown as D1, D2 and so on: `num`, `asker`, `question`, `context`, `options[]`, `todo`, `answer`, `answered`.
- `errands[]`, shown as Y1, Y2 and so on: `num`, `asker`, `title`, `details`, `todo`, `result`, `finished`.
- `messages[]`: `id`, `sender`, `recipient`, `body`, `kind` (`plan`, `work`, `note`, `system`, `ask`,
  `report`, `tell`), `round` (the plan number, or the R number for `ask` and `report`), `pick`, `created`. `sender` is an agent id, `owner` or `system`. `recipient` is an
  agent id, `all`, `owner` for `tell`, or `""`. `reply` is `null`, or for a message from the owner:

    "reply": {"by": "claude", "state": "read", "seen": 1782300000.0, "answered": null, "message": null}

  `by` is the agent that has to answer. `state` is `waiting` (it has not had it yet), `read`, `answered`, or `none`: it went on without an answer, after three reminders. `message` is the id of its answer, of kind `tell`.
  Older messages have no `reply`.

### Phases

In a team several members can work at the same time, in phases. The director hands out all cards of a phase at once with the board tool `start_phase` and gives its verdict on each with `check_cards`.
A phase is over when every card is accepted or dropped. Only then can the next one begin. One agent and a pair have no phases. The code is in `src/phases.py`.

    "batch": {"number": 2, "name": "Offline", "stage": "working", "waiting": ["D4"], "outside": [], "incomplete": false,
              "cards": [{"number": 12, "owner": "codex", "state": "running", "seconds": 40, "since": 1782300000.0, "attempt": 1, "reason": ""}]}

- `stage`: `working`, `revising` (at least one returned card is out again) or `review` (all cards are in or stuck, and the director decides).
- `waiting`: the owner's items that hold the phase. Members finish the card they are on, then nothing new begins until all are answered.
- `cards[]`: `number` is the To Do's `num`; its title and result are in `todos[]`. `state`:

  | state | meaning | the To Do's `status` |
  | --- | --- | --- |
  | `queued` | not begun | `open` |
  | `running` | its member is on it | `doing` |
  | `blocked` | waits for the owner | `blocked` |
  | `stuck` | its member said so, is gone, was removed or is at its limit. `reason` says which | `open` |
  | `submitted` | handed in, not checked yet. The result is in the To Do's `note` | `open` |
  | `returned` | to be done again. It goes out when the director has decided on every card | `open` |
  | `accepted`, `dropped` | decided | `done`; dropped ones leave `todos[]` |

- `reason`: why it is stuck, was returned or was dropped. `attempt`: 1, and one more each time it goes out again.
- `seconds` is the time worked so far without the part that runs now. `since` is when that part began, or `null` while the clock stands. The clock on the page is `seconds` plus the time since `since`.
- `outside`: up to 30 files that changed but are on no card, and then perhaps `and 12 more`. A deleted one ends with ` (deleted)`. Known once the director reviews. `incomplete`: the folder could not be compared. Neither says who changed a file.

During a phase `turn` is the director. Several agents can have `running: true`, each with its own `clock` and `doing`. The director's clock runs only while it checks or answers.
`can.give_control`, `can.open_board` and, for one with an unfinished card, `can.direct` are false, with the reason in `why`. The owner can rename a card's To Do, but not move or drop it. A To Do the owner adds waits for the next phase.
Going back to a version without phases is possible: it shows a director in control and members with open To Dos. Do it between two phases, because that version lets no one check what was handed in.

## What the page can send

All of these take `project` (the project id) as well.

| POST | body | notes |
| --- | --- | --- |
| `/api/act/add-agent` | `kind`: an `id` from `catalog`; `model` and `effort` from the same entry; `label` optional; `director`: an agent id, or `new` for the one being added | `director` is required when this makes three, optional later. Returns `{"id": "local-1"}`. A Claude, Codex or Gemini opens a Terminal window |
| `/api/act/set-director` | `agent` | teams only |
| `/api/act/rename-agent` | `agent`, `label` | 1 to 40 characters, not used by another agent on the team. The id never changes |
| `/api/act/remove-agent` | `agent`; `director`: an agent id | `director` is required when removing the director leaves three or more. The page should ask for a second click first |
| `/api/act/reopen` | `agent` optional; `conversation`: `pick_up` or `fresh`; `seen` | without `agent`, every offline agent. This is Reconnect agents. Without `conversation`, fresh. See Reconnecting |
| `/api/act/control` | `to`: agent id or `open` | |
| `/api/act/note` | `to`: agent id or `all`; `body`; `open` optional | in a team the director also sees notes to members. `open`: see Pausing work |
| `/api/act/todo` | `owner`, `title` | |
| `/api/act/edit-todo` | `num`, and any of `owner`, `title`, `status` (`open` or `dropped`) | refused once the To Do is in progress or finished |
| `/api/act/stop` | `on`; to resume also `conversation` and `seen` | Pause work and Resume work. See Pausing work |
| `/api/act/refresh` | | Refresh all agents: each starts again with an empty context. For as long as `can.refresh` is true, otherwise `why.refresh` says why not. See Pausing work |
| `/api/act/vault` | | Add a vault to this project, and have the agents fill it, as long as `can.vault` is true. See The vault |
| `/api/act/open-vault` | `in`: `finder` optional | Open vault, as long as `can.open_vault` is true. See The vault |
| `/api/act/close-now` | `agent` optional | while work is paused: closes this agent, or all of them, without waiting until they are done |
| `/api/act/decide` | `num`, `answer` | |
| `/api/act/complete` | `num`, `done`, `result` | |
| `/api/act/removal-plan` | | changes nothing. See Removing a project |
| `/api/act/remove` | `close`, `token` optional | takes the project off the board. See Removing a project |

`POST /api/projects` takes `path`, `goal` and `agents`. For three or more agents, include `director`, the zero-based index of the agent who will direct the team. The optional booleans `internet` and `vault` both default to false. It returns the new project ID, for example `{"id": 3}`.

`/api/restore-all`, with `conversation` and `seen` as for `reopen`, brings back every offline or failed agent in every project that is not paused and returns `{"restored": 4, "problems": []}`;
`/api/setup/...`, `/api/accounts/...` and `/api/connections/...`: see Setup;
`/api/choose-folder` returns `{"path": "..."}`.

### Pausing work

`/api/act/stop` with `on: true` pauses a project, and then its agents are closed. An agent that is open but only listens uses nothing, but each restart of the app reopens it, and then it reads its whole conversation again.

- One that only listens is closed without being woken, `BOARD_PAUSE_AFTER` (5) seconds after the click. Until `closes_at` a click on Resume changes nothing at all.
- One that works finishes the To Do or the report it has in progress and is closed after that. It is told with its next board call, and in the middle of its work after the step it is on, by the same ways as a message of the owner: Claude beside the result of that step, Gemini before its next thought, a local model and Grok between two steps, Codex and OpenRouter's models by a fixed notice typed into their hidden terminal that sends them to the board. That notice comes once, only while the agent's screen is moving, and not if a message is waiting for it, because what it reads then says it too. Until it has heard, `text` says "Has not heard of the pause yet". A Codex or OpenRouter agent in a Terminal window of its own hears only with its next board call; `close-now` helps then. It also stays until it has answered the owner's messages, and until its request for approval is settled.
- An agent that stopped by itself is closed too: at once if it has nothing in progress, otherwise after two minutes without a sign of life. A sign of life is a board call, a step it reports, or any change on its hidden screen. One that nobody saw stop goes after five minutes without one.
  A limit that was reached, or a sign-in that ran out, does not hold it. In a Terminal window of its own, and for Grok, only `close-now` helps then.
- A report that was asked for but not begun is called off.
- `close-now` does not wait. What the agent had in progress is `open` again, and the conversation says so. The page should ask for a second click for an agent that is `finishing`.
- Agents are closed the way quitting closes them: asked, never forced, and only in terminals that are certainly theirs. What they started in the background ends with them. One that cannot be closed stays and stands by. It says `closing` for five more seconds first, because often it ends a moment later. Without a window it is tried again after 15 seconds and then each minute, and one that has ended meanwhile counts as closed.
- On a busy Mac macOS's list of programs can lack one for a moment. So while an agent is connected and its session is not seen, the app looks again, up to five seconds, before it says that it cannot be closed. A session that looks different from before is looked at again for two seconds, then looked for once more. A program that macOS marks as ending counts as ended, even while it is still in the list.
- Local agents stay. They have no program of their own and use nothing while they listen.
- Conversations are kept. The board stays as it is and can be read and written to. Reconnect agents and Reconnect all agents leave it alone, also after the app was opened again.

`agent.pause` is `null` while work goes on. While it is paused it says how far this agent is:

    "pause": {"state": "finishing", "text": "Finishing #3, Sync when the network returns"}

| state | meaning |
| --- | --- |
| `finishing` | not done yet. `text` says with what: a To Do, an answer to the owner, an approval. Or that it has not heard of the pause yet |
| `closing` | done, and closed in a moment |
| `closed` | closed. `agent.state` is `paused`, or `failed` if it could not start |
| `opening` | started again to answer the owner |
| `here` | it stays open: a local agent, or one that could not be closed. `text` says why |

`stopped` is true once every agent is `closed` or `here`.

**Resume work** is the same call with `on: false`. Offer what Reconnect agents offers, for the agents that are not running (`state` `paused` or `failed`): `conversation` is `pick_up` (also if it is left out) or `fresh`, and `seen` is as under
Reconnecting. Work never goes on without its agents, so there is no way to leave them closed. If none has to be opened, there is nothing to ask. Answer: `{"opened": 3}`. If they cannot be opened, the error says why, nothing is started, and work stays paused. While agents are just being closed it waits for that, up to 20 seconds. One that ended its turn while work was paused is closed and opened again, because nothing else can wake it.

**Writing to an agent that is closed.** A note to it stays `waiting` until work goes on. With `open: true` that one agent is opened with its earlier conversation, answers, and is closed again: `{"opened": 1}`. If that fails, the note is on the board all the same,
and the answer is `{"opened": 0, "why": "..."}`. If it is still running, it gets the note there: `{"opened": 0}`. An agent that already has a note waiting can be opened later with `/api/act/reopen` and its `agent`, for as long as `can.reopen` is true.

**Refresh all agents** (`/api/act/refresh`) is a pause that ends by itself. `stop` and `refresh` are true, every agent finishes and closes as in any pause, with the same `pause` states and `close-now`, and when all are `closed` or `here` they are opened with an empty context and work goes on.
To Dos, messages and decisions stay. What an agent only knew from its conversation is lost; one that works is told so beforehand, one that only listens is not woken for it. The page should ask once before it starts. Notes wait until the agents are back, also with `open`.
A click on Resume work stops the refresh and brings back those that are closed already, as usual. Pause work (`stop` with `on: true`) leaves them closed instead. One that cannot be closed keeps its conversation, and the message at the end names it. If the agents cannot be opened again, or the app is closed in between, work stays paused and a message says why.

An agent added while work is paused joins at once and opens when work goes on. Control can be given to an agent that is closed; it has it when it is opened again.

### The vault

A vault is a folder of Markdown notes inside the project's own folder. The agents look there before they search the internet, and write down what the next one needs, so that a fresh agent knows its way soon.
It can be opened in Obsidian, but needs nothing from it. The owner chooses it when a project is created, or adds it later. It is never made unasked.

    "vault": {"name": "Harbor Notes Vault", "there": true, "opens": "obsidian_first"}

- `name` is the folder's name: the project's, without characters that files or links can't have, and "Vault". `there` is false if that folder is gone, was renamed, or is a link now. Then the agents hear nothing of it, and a new one can be created.
- `opens` says what Open vault will do: `obsidian`, `obsidian_first` (Obsidian is on this Mac but has not opened this folder yet) or `finder` (there is no Obsidian).
- `can.vault` and `can.open_vault`, with the reason in `why.vault` and `why.open_vault`, to show as it is.

**Creating.** The Mac app offers **Add a vault to this project** in the project’s **⋯** menu after creation. You can use `/api/act/vault` while agents are working or paused. The New project form omits `vault`. The API still accepts `vault: true` at creation to create the project, AGENTS.md and vault together. The answer to `/api/act/vault` is
`{"name": "Harbor Notes Vault", "new": true, "todo": 12}`. `new` is false if the folder was there already, with its `Start here.md`: then it is used as it is. A folder of that name without that file is left alone, and the vault is called "Harbor Notes Vault 2". Nothing is ever overwritten.
An error says why, and leaves nothing half done. An agent that is open already hears of a new vault with its next board call.

**Filling.** A vault that is added to a project later and has no notes yet gets a To Do from the owner, `todo` in the answer: to fill it with what the project has taught so far. A solo agent gets it directly. With a director it is the director's. In a pair one of them gets it, to agree with the other on who does it.
It wakes that agent, unless work is paused; then it waits. `todo` is `null` if the vault had notes already. A project that starts with a vault gets no such To Do: its agents write as they go. The page should say beforehand that the agents fill it, which uses some of the owner's plan.

**Opening.** The answer to `/api/act/open-vault` is `{"opened": "obsidian", "path": "/Users/you/Projects/Harbor Notes/Harbor Notes Vault"}`, with the same three words as `opens`. After `obsidian_first`, Obsidian shows its list of vaults. The page then says what to do, once: choose
"Open folder as vault" and pick the folder at `path`, which the page should let the owner copy. Obsidian then keeps a folder `.obsidian` in the vault, which is how the app knows. If the project was moved or copied since, Obsidian may not know the folder all the same, and the owner opens it there once more; so keep those steps within reach. `in: "finder"` always opens it in Finder.

**What is in it.** `Start here.md`: the project's name and goal, how notes are kept, and the list of notes. Two hidden files keep it out of Git and let the agents' searches find it all the same. Whoever wants the notes in Git deletes both. Removing a project leaves the vault where it is.

**What agents are told.** AGENTS.md has a short part about it, only in projects with a vault. Local models get the same words with their instructions. A fresh agent is told to read `Start here.md` first, once there are notes. When the owner refreshes the agents, one that works is told to
put what the next one needs into the vault. Only the agent with control writes there, as with all files.

### Reconnecting

`reopen` and `restore-all` take one choice for all the agents they bring back:

- `pick_up`: each agent whose `can.pick_up` is true goes on with its earlier conversation. The others start fresh, for the reason in `why.pick_up`.
- `fresh`, or nothing: all start fresh. Their earlier conversations are not offered again.

Send `seen` too: the agents the owner saw when they chose, as `[{"project": 1, "agent": "claude", "pick_up": true}, ...]`. If those are not exactly the agents that would come back now, with the
same `can.pick_up`, nothing starts and the error says that they changed.

If no agent that comes back has `can.pick_up`, there is nothing to ask. A local model keeps no conversation between turns: each turn it gets what it needs from the board.

If a conversation cannot be opened after all, that agent starts fresh, once, and a system message says so. An agent that reconnects by itself after a crash or an update never stopped, so nothing is asked.
Claude may ask in its own window how to go on with a long, old conversation. That arrives as an approval of the kind `window`.

The page never gets a conversation's id. The board learns it from the agent's own tool: Claude and Gemini name it to their hooks, Codex with each call to the board or at the end of a turn, and Grok when it starts one. It is always
opened by that id, never as the most recent one, which could be the owner's own.

### Quitting

The Mac app does this itself. A plain browser uses the same three:

- `/api/quit-plan` returns `{"count": 3, "title": "Quit RookTurn and end 3 agents?", "text": "..."}`. Ask with those words. With `count` 0 there is nothing to ask.
- `/api/end-all` ends every agent this app started and closes their windows. It takes some seconds, so show that. It returns `{"stuck": [...]}`: a sentence for each one that did
  not end. If there are any, offer to quit anyway or to stay. To Dos in progress are open again.
- `/api/quit` stops the board and nothing else. An update of the app uses only this one, so agents keep running through it.

After a proper quit every agent is `offline`, local ones too, and can be reconnected at once. Nothing starts by itself.

`agents` is the team in the order the owner chose it, 1 to 8 entries, each the same shape as the body of
`add-agent`. Repeats are fine:

    "agents": [{"kind": "claude", "model": "opus", "effort": "medium"}, {"kind": "omlx", "model": "Example-35B-A3B-MLX-4bit", "effort": "xhigh"}]

`model` is required for a local model. Always send it for the others too: without it they start on their own usual settings.
`effort` without `model` is refused, and so is a level the model does not offer.

`director` is required with three or more: the position of the director in `agents`, counting from 0. A
position is used because the agents have no ids yet.

A local agent can read and write text files in the project folder. Hidden files, likely keys and passwords, and the agents' rule files are off limits.

The server checks that each model is still loaded. If anything is refused, no project is made and the
folder is not touched.

## Removing a project

Open **Remove project from board** from the project row’s shortcut menu (right-click, Control-Return or Shift-F10). While it is open, the list stands still: swallow the wheel, and put back what leftover momentum moves. Close it only if the row has really moved. Keep the current selection while checking another project. Use the target row’s project ID for both requests, even across state updates. Disable removal while that project is closing. If the current project disappears, show the first remaining project or the empty board.

Ask for the plan when the dialog opens, and show what it says rather than working it out from the state.

`/api/act/removal-plan` returns `{project: {id, name}, agents, windows, can: {close, remove}, why: {close, remove}, token}`. It takes
about a tenth of a second. `windows` is how many would close. Each entry in `agents` has `id`, `label`, `kind`, `on_team` (false for one
removed earlier whose window is still open), `state`, `detail`, `running`, `windows`, `doing` (`{num, title}` or null), `why`
(one sentence to show as it is, can be empty) and `action`:

| `action` | Meaning |
| --- | --- |
| `close` | its window was found and will be closed. `why` says if this interrupts a To Do, leaves an approval unanswered, or it has already left |
| `stop` | a local model, without a window. It stops with the project |
| `leave` | the agent has left and the owner runs something else in that window, so it stays open |
| `none` | no window was found |
| `blocked` | it is still opening, has just left, or is connected from a window the app cannot recognise. Nothing can be removed until that changes |

- `can.remove`: nothing is running, so plain removal works: `/api/act/remove` with only `project`. Windows of agents that left stay open.
- `can.close`: offer to close the windows: `/api/act/remove` with `close: true` and the plan's `token`. Send it only after the owner
  confirms the list they see. Both can be true, when only windows of agents that already left are open.
- Neither: show `why.close` and a way to look again.

The token stands for exactly that list. If an agent, a window or a To Do in progress changed since, nothing is closed and the answer has
`changed: true` and a new `plan`: show it and let them confirm again. Never send the new token by yourself.

Every answer that is not a refusal has `removed`, `changed`, `results` and `error`, with status 200, so check `removed`. When it is false
there is also a new `plan`. Each result has `id`, `label`, `detail` (a sentence, can be empty) and `result`:

| `result` | Meaning |
| --- | --- |
| `closed` | the agent ended and its window is gone. Also one that had just ended by itself |
| `window_left` | the agent ended, but the window is still there. This does not stop the removal |
| `in_use` | something else began in the window, so it was left open. This does not stop the removal |
| `still_open` | it could not be matched with certainty, or did not end. The project stays on the board; the ones that closed can be restored |

A refusal has status 400 and `error`, as everywhere, and nothing was closed. The first time, macOS asks whether the app may
control Terminal, and the request waits up to 90 seconds for an answer. If it was no, the error says where to allow it. Closing
usually takes 2 to 4 seconds, and up to about 15 when an agent does not end. Keep showing that it is busy, and keep the request's
project id: the owner may look at another project meanwhile.

The app finds a window by the launch script its shell runs, never by title. It never forces a program to end.

`tools/try.py` opens the built app with made-up projects and stand-in agents. `tools/dev.sh --agents` runs all of this with invisible stand-in windows and agents.

## Updates

It puts code on other people's Macs, so everything that is not clearly right ends with the app that is there now. `src/Updates.swift` is the window's part, `src/updates.py` the server's. An app whose `app.json` has no keys never looks and says nothing.

In short: once a day the app reads one small signed file on GitHub. A new version is only named, unless **Autoupdate** is on; then it is also downloaded and checked. Nothing is put in place while an agent runs. The person clicks, work stops as with Pause work, the app
exchanges itself in one step, opens again, and the agents come back. If the new version does not start, the one before comes back by itself.

**Who does what.** The Mac window does all of it: it looks, downloads, checks and exchanges. The server only stops the work and starts it again, and takes that from the window alone, over the private socket that approvals use. There is no HTTP path for any of it and no board tool.

### Finding a new version

- One address, in `app.json` as `updates`: `https://github.com/ACCOUNT/REPOSITORY/releases`. The window reads `ADDRESS/latest/download/update.json`, GitHub's permanent link to a file of the newest release. That is a web link, not GitHub's API, whose limit is 60 requests an hour for each internet address.
- One rule for opening, midnight and wake: **if there was no successful look today, look.** It is asked when the app opens, when the Mac wakes, and every few minutes. After midnight it waits 1 to 10 minutes, so that not every Mac asks in the same second. Opening the app twice a day looks once.
- No network, no release, a limit, or an answer that is not understood: try again in an hour. The corner stays quiet; Settings says when it last worked. With Autoupdate, a download that failed is also tried again after an hour, and one that was not accepted only a day later.
- The request says `User-Agent: RookTurn` and nothing else about the app or the Mac: no version, no id, no cookies, `*` as its language. GitHub sees the internet address, as with any visit. `https` only, also after a redirect, and at most 64 KB. Where GitHub sends a download is not documented, so the host is not checked. The signature protects, not the host.

### What a release is

Two files. `update.json`, one file so that it cannot be half old and half new:

    {"signed": "<base64 of the text below>", "signatures": [{"key": "main", "signature": "<base64>"}]}

    {"format": 1, "app": "local.rookturn.app", "version": "0.10.1", "build": 90, "macos": "13.0", "date": "2027-01-10",
     "file": "RookTurn-0.10.1.zip", "size": 2600000, "sha256": "...", "notes": [{"version": "0.10.1", "text": "..."}]}

- `RookTurn-0.10.1.zip` holds the app for both processor types. It is read from `ADDRESS/download/v0.10.1/`, never from an address named in the file.
- `notes` are the parts of CHANGELOG.md for this and earlier versions, as many as fit in 20,000 characters, so someone who skipped two versions can read all three. They are plain text. Show them as text, never as HTML.
- The signature is ECDSA with P-256 and SHA-256, over the line `RookTurn update 1` followed by the signed text. CryptoKit checks it in the window. P-256, because it is what the Secure Enclave of a Mac can sign with.
- `app.json` has two public keys in `update_keys`, `main` and `reserve`, each as base64 of its 65 bytes (X9.63). One valid signature is enough. A release can bring new keys for the ones after it.
- `app.json` also says `"release": true`, which only the release tool writes. An app without it was built by its user, perhaps from changed source, and is never replaced.

### The private keys

- **main** is made in the Secure Enclave of the maintainer's Mac and cannot be read out, not even by its owner. Each signature asks for Touch ID or the Mac's password. What is on the disk is a block that only that Mac can use.
- A program can ask for a signature, and only a person can give it. So the maintainer touches only when they have just started a release themselves, and the release tool first shows version, build and SHA-256.
- **reserve** is for the day the Mac is lost, broken or erased, because main is gone then. It is made once, put into a file with a strong password, kept away from the Mac, and never used otherwise. It signs one release, which brings a new pair.
- Both lost: nobody can be updated. People download the next version by hand. One key stolen: the thief also needs the GitHub account. The other key then signs a release without the stolen one.
- GitHub's own lock is used too: immutable releases, whose files and tag cannot be changed after publishing.

### How a release is made

`tools/release.py`, for the maintainer. Keys and finished versions are in the folder `RookTurn Release` beside the repository, never in it.

| | |
| --- | --- |
| `key` | builds **RookTurn Release Key**. Opened by double-click, it makes both keys once, tries both, and keeps them only if both work. The reserve key is a file, AES-256-GCM with a key from the password (PBKDF2, 2,000,000 rounds). The password is typed twice in that window, and no other program sees it. `public.json` has the two public keys for `src/app.json` |
| `make` | only from a committed state whose newest entry in CHANGELOG.md is this version. Builds for both processor types with `build.sh --release`, makes the zip and `update.json`, shows version, build, commit and SHA-256, and asks for the signature. The program with the key reads the same facts from the very text it signs, and macOS shows them when it asks for the touch. Then an app with the same keys and `src/Updates.swift` accepts the result, or there is no release. A version is made once |
| `window` | builds **Make RookTurn VERSION** for the commit that is here now: `make` with a button. So the question for a finger only follows a click by the person who has the key, and an agent never has to start `make`. If the source has changed since, it makes nothing and says so |
| `show` | whether every byte is still as it was made |
| `publish` | the only step that goes online, and only after someone has installed and approved exactly these files. It checks them again, wants their commit on `main`, uploads a draft, makes it public in one step, because an immutable release cannot be changed later, and reads both files back |
| `make --reserve` | signs with the reserve key: a window asks for the password and the file |

### What is accepted

In this order, and the first thing that is wrong ends it:

1. The signature is valid, `format` is known, `app` is our bundle id.
2. `version` and `build` are both higher than here. An old signed release can never be put in place. The macOS here is new enough.
3. The download has exactly `size` bytes, else it is stopped, and exactly that SHA-256.
4. It is unpacked into a new folder that only this person can open. In it is one app and nothing else: plain files and folders, no links. The window program is there for this Mac's processor.
5. `Info.plist` and `app.json` name the same id, version and build, and `release` is true. `codesign --verify --strict` passes, with the hardened runtime.
6. **It is tried before anything is touched.** The new app is started twice with `--try`, without a window, a port or an agent: its window program says that it runs here, and its server opens a copy of the board and builds the page's state from it.

Downloaded files wait in the data folder, where any program of this person can write. So what waits there is the zip and `update.json`, and all six steps are done again at the moment of the exchange.

### Putting it in place

1. **The question**, on the page: `Pause all workers and install update?` After the yes it is first downloaded and checked, and only then is anyone stopped, so a bad download costs no work. One that already waits is checked again here too. A file that is refused is deleted at once, and fetched anew.
2. **Work stops.** The window tells the server `begin`. It writes down which projects have an agent running and are not paused, and the choice of conversations, in one step with pausing them. Agents finish as with Pause work, and `close-now` does not wait. Projects that were paused stay paused, also afterwards. While a project is being refreshed or removed, or its agents are still coming back from the update before, the update waits: the answer has `wait` and, in `error`, one sentence for the owner with that project and the reason. A project whose folder macOS asks about comes first, because only the owner can answer that. Resume work and Reconnect are refused meanwhile, with the words `An update is stopping the agents. Click Not now in the corner to call it off.`; `cancel` calls it off, and everything it paused goes on.
3. **When all are closed**, the window ends what is left with `end-all`. If an agent cannot be closed, nothing is exchanged: the page names it and offers to try again or to call it off. Meanwhile the window keeps asking the board every two seconds, and goes on by itself once the agent has ended. Nothing is forced.
4. The server saves a copy of the board and stops.
5. **The exchange** is one step: `renamex_np` with `RENAME_SWAP` puts the new app in place and the old one where the new one was. There is no moment without an app, also if the power goes. Where a disk cannot do that, the app is not replaced.
6. The old app's program, from where it is now, waits until the window is gone and opens the new app. If that does not say within 90 seconds that its window shows the board, it is asked to quit, and ended if it does not within 10 seconds, the two are exchanged back, and the old app opens. Ending it is safe: it has shown nothing, and agents are not part of it.
   The 90 seconds count only while the Mac is awake: a closed lid must not undo a good update. And before it exchanges back, it looks whether the new version's window runs and its board answers. If both do, it is only slow, and nothing is undone. A board alone is not enough: it goes on without a window.
7. **The agents come back** once the window has said `started`: exactly the projects that were written down, with the choice from Settings. A conversation that cannot be opened starts fresh, as always. This also holds if the old app came back. Each project comes back on its own: an error is tried again for 40 seconds, then that project stays paused with a message, and the others go on. When none is left, what was written down is cleared. If that failed, the server's clock does it, or the next `begin`, and a project that is still paused by the update is told to resume work. A return that waits for the owner's answer to macOS is never cleared.

- If the Mac goes down in between, what was written down is in the board. The next opening within an hour of the last sign of the update brings the agents back. Later nothing starts by itself: the projects are paused, and a message says why. **Resume work** brings them back.
- What is tried is exactly what is published: a release is built and signed once, installed by hand by the person who decides, and after their yes the same files go up. Nothing is built again in between.
- The version before stays in the data folder until the next update. There is no button for it. The board's copy is only for help by hand: putting it back would lose what was written since. Every version has to be able to open the board of the one after it, which is tried before each release.
- A version that did not start is not offered by Autoupdate again. A click can try it once more.

**With Autoupdate on**, steps 1 to 6 of the checks are done quietly in the night. Then the corner says `Restart to update`, and one alert says so once for each version. Nothing opens by itself and nothing is repeated. If a still newer version appears, it takes the place of the one that waits, but never while an update is under way: an answer that comes in then is thrown away, and the app looks again afterwards; a click never installs one that is known to be outdated. If the app is quit first, the new version is put in place at the next opening, before any agent runs, and
without a question: nobody is at work then. If agents are still running, as after a crash, it asks.

**Not replaced, only named, with a link to the release:** an app without `release`; one whose folder this person cannot write to; one that runs from a temporary place, as macOS does with an app that was never moved after its download; another disk format.

### What macOS allows

| | what is known | from |
| --- | --- | --- |
| **App Management** (macOS 13 and later) | Apps of the same Team ID may change each other. For anything else macOS "will block the modification and notify the user". Our app is signed ad hoc and has no Team ID, and whether such an app may replace itself is not documented. **Tried on macOS 27.3: it may.** A small app signed like ours, dragged to Applications and opened in Finder, exchanged itself twice, and macOS showed nothing. It had been built on that Mac. **One with the mark of a browser may too,** once the person had allowed it with Open Anyway: it went from one version to the next in Applications | Apple: WWDC22 session 10096, NSUpdateSecurityPolicy; our own trial, December 2026 |
| Quarantine, Gatekeeper | An app that is not sandboxed and does not ask for it gets no quarantine mark on what it downloads, so Gatekeeper does not look at an update. The first download with a browser has the mark, and macOS warns about it, as it does today | reports, not Apple |
| Permissions | macOS cannot tell that a new build of an ad hoc signed app is the same app. So it may ask again for folders, Terminal and the local network, as after each update by hand. An agent may wait for that | Apple's developer forum, 795739 |
| Secure Enclave without a certificate | CryptoKit needs no entitlement for it, and a public tool, age-plugin-se, works that way. **Tried:** an ad hoc signed app signed after a touch. A second program with the same key file, told to ask nobody, was refused at once, before and right after the touch, while it could use a key that needs no one | age-plugin-se, forum 786171; our own trial, December 2026 |
| A certificate made by ourselves | It would give all builds one identity, and Apple's older documents say that this works on Macs that do not know the certificate, because only "the designated requirement" is checked. Whether folder permissions then last is written nowhere, and the same page says "Do not ship apps signed by self-signed certificates". `codesign` wants the key in a keychain on the person's search list, so it cannot be done without touching that. **Not used** | Apple: Code Signing Guide, TN2206, TN3127, `man codesign` |

**macOS holds whoever opens a folder until its question is answered,** and at night nobody answers. So a project's folder is first opened by a thread of its own, without the board's lock (`folder_opens` in `server.py`).
Only that project waits, however long it takes, and after three seconds a message in its conversation says why. Then its agents come back by themselves. What the owner does in such a project meanwhile is refused after 20 seconds, with the reason in `error`.

**If App Management refuses the exchange**, nothing has changed: the old app opens the board again, the agents come back, and the page says `macOS did not let RookTurn replace itself`, with **Show in Finder** for the new app, to drag it by hand. Allowing it in System Settings is not suggested as a cure: that permission would probably be gone with the next build.

### What the page gets

Only in the app's window. A browser is never told and shows nothing. The window calls `updateChanged(u)` when the page has loaded and at each change:

    {"on": true, "version": "0.10.0", "state": "available", "new": "0.10.1", "date": "2027-01-10", "text": "Update available", "why": "", "notes": [{"version": "0.10.1", "text": "..."}],
     "auto": false, "restart": "pick_up", "looked": 1799000000.0, "problem": "", "can": {"install": true, "cancel": false, "close_now": false}}

| `state` | `text`, in the corner above Local models | what a click does |
| --- | --- | --- |
| `current` | nothing | |
| `available` | Update available | asks, then downloads and goes on |
| `by_hand` | Update available | opens the release in the browser. `why` says why it cannot be installed from here |
| `downloading` | Downloading update | |
| `ready` | Restart to update | asks |
| `stopping` | Waiting for agents | shows who is not done, with Close now and Not now |
| `stuck` | An agent could not be closed | `why` names it. Try again or Not now |
| `installing` | Installing update | the app closes in a moment |
| `failed` | Update could not be installed | `why`, and Try again |
| `blocked` | macOS stopped the update | `why`, and Show in Finder |
| `undone` | 0.10.1 did not start, 0.10.0 is back | `why`, and Dismiss. Then it is `available` again |
| `updated` | Updated to 0.10.1 | the notes, and Dismiss |

- The circled i beside it shows `notes`. The question is `Pause all workers and install update?`, or `Install update?` when nobody runs, with **Not now** beside it.
- While it is `stopping`, `state.update` of the board says how far it is, for the page and for a browser: `{"projects": [1, 4]}`, else `null`. Each agent's own `pause` has the rest.
- `why` can have several lines. While it is `stopping`, there is one for each agent that is not done, and it changes.
- `can` says which of the three buttons work now. `install` is also Try again.
- `looked` is the last look that worked, 0 for never, `problem` why the last one did not. Both are for Settings only.
- `on` is false if config.json ends every look, or the app has no keys. Then Settings says that this copy does not look for updates.
- `notes` holds only what is newer than the version that runs, and after an update what is newer than the one before.

The page sends one message at a time to `window.webkit.messageHandlers.update`, and the window takes it only from the board's page:
`{"do": "install"}`, `"cancel"`, `"close_now"`, `"look"`, `"show"` (the release, or the new app in Finder), `"dismiss"`, `{"do": "auto", "on": true}`, `{"do": "restart", "with": "pick_up"}` or `"fresh"`.

**Settings:** **Autoupdate**, off at first. **Updates restart by loading previous conversations** or **Updates restart by loading fresh workers**, the first one at first. The day of the last look, with **Look now**. They are kept by the window in `update/settings.json` in the data folder, not in the board, because everything in the board can be changed over HTTP.
`"updates": false` in config.json ends every look, also the daily one. Then the corner stays empty.

**Samples:** one for each state, `update-available` and so on, `update-long` with notes of three versions, and `update-browser`, which gets nothing.

### Agents and updates

- No tool, no HTTP path and no file of the board starts an update, changes a setting of it or names an address. The server takes `begin`, `close-now`, `cancel` and `started` only from the window's program, checked as for approvals. What an agent writes cannot press a button on the page.
- The address and the keys are part of the app. For tests they can be replaced only in a program that was compiled for tests; no variable or argument does it in a real one.
- **What this does not stop:** a program that runs as this person can already change the app in Applications, or the window's settings, and could after this. Through the update itself it could at worst bring in a newer version that we signed.

### What the documents have to say

- **README:** what the switch does; that without it the app still looks once a day; what GitHub sees and how to end it; that macOS may ask for permissions again; where the version before is. Installing a finished version, beside building it.
- **SECURITY.md:** a part about updates: what is signed, what is checked, what happens if a key or the account is stolen, and the limits above.
- **The welcome screen:** one line, before the first look: "RookTurn looks on GitHub once a day for a new version."

### How it is tested

- A stand-in for GitHub on a port of this Mac, and keys made in memory for each run. The programs are compiled for tests, with an id of their own, in a folder of the test's own as their "Applications". Never the real address, `/Applications`, or the port of an app in use. A test first proves that its program refuses to touch anything outside its folder.
- Finding: no network, no release, half an answer, too much, a redirect to `http`, midnight, wake, a clock set back, what the request reveals.
- Accepting: each of the six steps with exactly one thing wrong, an older signed release, the other app's file, a link in the zip, a file changed while it waits.
- Exchanging: no right to write, macOS refusing, the power gone while agents stop and right after the exchange, a new version that ends at once, one that hangs, one whose board answers but whose window is slow, and back.
- Not tried: a disk without that step, and a Mac that sleeps in between.
- Agents: finishing, Close now, one that cannot be closed, paused before, called off, both choices, a conversation that is gone, after more than an hour.
- Doors: each of the messages over HTTP, from a page elsewhere, from another program on the socket, from a browser.
- No window opens for these. The whole way with the real window, from one version to the next and back, is tried once before the first release, as a copy marked TEST.

### Left out on purpose

Updates of parts only, choosing older versions, test versions, asking for a password, counting users, installing while the app is quitting (the next opening does it), installing for all users of a Mac, and Sparkle: it would be a framework inside a window that lets no other code in.
A certificate of Apple's would end the warning at the first download and perhaps the repeated permissions. It costs money each year and shows a person's name to everyone.

## Memory

RookTurn owns the memory store in SQLite (`board.db`). Answered, non-withdrawn decisions appear in their project's memory by default, including after acknowledgement. Pending decisions, withdrawn decisions, approvals, owner To Dos (`Y#`) and chats stay out. Owner-added project notes and shared global preferences live in separate memory rows. Existing `setup.rules` ("My rules for every project") stay separate and authoritative.

Memory changes never wake agents, never bypass Pause, never write private text into `AGENTS.md`, never count as approval or current permission, and never grant links to local web tools.

### State fields (lean snapshots)

The memory fields in `/api/state` and `/api/events` carry only counts, settings and a version number. Existing board history can still show the original decision questions and answers, even after a memory is edited or forgotten.

- Top-level `state.memory`:

      "memory": {"version": 1, "kiroku": false, "kiroku_available": false, "global_count": 0}

  - `version`: integer that rises whenever any memory, decision answer/withdrawal or memory setting changes. Refresh open Memory panels when it changes.
  - `kiroku`: boolean for the optional Kiroku search ranking switch in Settings (`false` by default).
  - `kiroku_available`: boolean saying whether the bundled Kiroku helper (`Contents/Helpers/kiroku`) is available on this Mac.
  - `global_count`: number of active shared preferences across all projects.

- Per-project `project.memory_count`: integer count of active project memories (non-withdrawn, non-forgotten answered decisions plus owner-added project notes).

### Memory record shape

The Mac window receives the same record shape in list results and in replies to add, edit and share.

    {"id": "d:4", "scope": "project", "project": 1, "text": "Dark or light theme?\nDark mode by default.",
     "source": "decision", "decision": 1, "question": "Dark or light theme?", "edited": false,
     "created": 1798303640.0, "updated": 1798303640.0, "revision": 1,
     "can": {"edit": true, "forget": true, "share": true}}

| field | meaning |
| --- | --- |
| `id` | opaque string (`d:<row_id>` for a decision-backed memory, `m:<row_id>` for an owner note or shared preference). Treat as opaque and always pass it back with `scope`, `project` and `revision` |
| `scope` | `"project"` or `"global"` |
| `project` | integer project id for `"project"`, `null` for `"global"` |
| `text` | current memory wording (always escape as plain text). For an unedited decision this combines its question and answer; once edited it holds only the owner's corrected wording |
| `source` | `"decision"` (backed by an answered board decision) or `"owner"` (owner-added project note or shared preference) |
| `decision` | decision number (`1` for `D1`) when `source` is `"decision"`, else `null` |
| `question` | original decision question for provenance when `source` is `"decision"`, else `""`. Never travels with a shared global copy |
| `edited` | `true` once corrected by the owner, `false` otherwise |
| `created`, `updated` | seconds since 1970 |
| `revision` | positive integer, bumped on every edit. Required on `edit`, `forget` and `share` to block stale changes |
| `can` | `{edit, forget, share}`. `share` is `true` for project memories and `false` for global preferences |

### Owner memory controls in the Mac window

The page calls `await window.webkit.messageHandlers.memory.postMessage({action, data})`. The Mac window checks the main frame and board origin. Off the main thread it connects to `run/answers.sock`, checks the port in Door's greeting and echoes the one-time value in a single JSON line.

    {"once":"…","memory":{"action":"list","data":{"scope":"global"}}}

`approvals.Door(..., memory=b.memory_order)` checks the Mac peer before and after receiving the request and verifies `once`. A failed peer or one-time check closes the connection. The envelope must contain exactly `once` and `memory`, and the memory object exactly `action` and `data`. Mixing in approvals, workspace changes or updates is refused. Only the fields of the selected action are accepted in `data`.

On success the Promise returns the action's response object directly. Failures use `{"ok":false,"error":"…"}` with a user-facing message. A memory reply over 4 MiB (UTF-8 including the final line feed) returns an error instead of partial data. Other Door clients keep their existing reply limits.

There is no HTTP fallback. `GET` and `POST` to `/api/setup/memory` and `/api/memory/*` return 403 even with `X-Board: 1`. This protects access to these six owner actions. Other processes running as the owner can still read ordinary board history or call agent routes, including memory search.

- **`setup`** takes `{"kiroku": true}` or `{"kiroku": false}` to switch optional Kiroku search ranking on or off (default off). Returns `{"kiroku": bool, "kiroku_available": bool}`.

- **`list`** browses or searches one scope. Optional Kiroku ranking runs outside the board lock. For example, this requests the first 25 project memories.

      {"scope": "project", "project": 1, "query": "", "offset": 0, "limit": 25}

  - `scope`: `"project"` or `"global"`. `project` is required (active project id) for `"project"`, and must be omitted or `null` for `"global"`.
  - `query`: optional string (default `""`). Validated with `memory_text.search_terms`: at most 256 characters, at most 12 distinct folded terms of up to 64 characters each, no surrogates. Empty/whitespace returns newest-first browse results without invoking Kiroku. Punctuation-only non-empty queries return 0 hits without invoking Kiroku.
  - `offset`: non-negative integer (default `0`). `limit`: integer from `1` to `50` (default `25`).
  - Response:

        {"scope": "project", "project": 1, "query": "", "terms": [], "offset": 0, "limit": 25,
         "total": 2, "has_more": false, "engine": "native", "items": [...]}

    `engine` is `"kiroku"` when Kiroku ranked the result without error or concurrent change, else `"native"`.

- **`add`** saves a project note or shared preference. Pass `{"scope": "project", "project": 1, "text": "..."}` or `{"scope": "global", "text": "..."}`.
  `text` is normalized and validated with `memory_text.clean_note` (1 to 1,000 characters after trimming, line breaks preserved, tabs to spaces, no control or surrogate characters).
  Response: `{"item": {...}}`.

- **`edit`** corrects a project memory or global preference. Pass `{"scope": "project", "project": 1, "id": "d:4", "revision": 1, "text": "..."}` (omit `project` or pass `null` when `scope` is `"global"`).
  Guards against wrong scope, wrong project, missing/forgotten item (`"Memory not found."`) and stale `revision` (`"That memory changed since you opened it. Refresh and try again."`). Correcting a decision memory saves a separate override and never alters the historical board decision.
  Response: `{"item": {...}}`.

- **`forget`** removes a memory without deleting board history. Pass `{"scope": "project", "project": 1, "id": "d:4", "revision": 2}` (omit `project` or pass `null` when `scope` is `"global"`).
  Guards against wrong scope, wrong project and stale `revision`. For a decision memory, records a persistent tombstone so the decision never resurrects on restart or acknowledgement while the historical board decision remains intact (`history_kept: true`). For an owner note or global preference, removes the row and never reuses its id (`history_kept: false`).
  Response: `{"forgotten": "d:4", "scope": "project", "project": 1, "history_kept": true}`.
  Make the distinction between forgetting a memory and deleting board history clear in the UI.

- **`share`** creates a new global copy with the wording approved by the owner. Pass `{"project": 1, "id": "d:4", "revision": 1, "text": "Owner-approved wording only"}`.
  Verifies that `id` is an active project memory in `project` with matching `revision`, then creates a brand-new global preference containing only `clean_note(text)`. The original project, question, decision number, source id and context never travel with the global copy, and the original project memory stays intact.
  Response: `{"item": {...}}` (with `scope: "global"`, `project: null`, `source: "owner"`, `decision: null`, `question: ""`, `can.share: false`).

### What agents receive

- **Automatic context (always native).** Workers, local models, phase-card workers, report readers (`ask_members`) and directors receive a small, bounded, labelled memory selection for their current task when memories exist. Ranking prioritizes the agent's immediate active task and owed owner directions ahead of the broader project goal, and reserves space for both project memories and shared preferences within the total character cap. It is labelled as background only (the owner's current rules, goal and project directions take priority, and remembered answers are never approval or current permission). Unedited decisions already printed in the same brief or status are skipped to avoid duplicate long text. For persistent agents, ordinary turns also skip unchanged decisions already delivered in full or already recalled at the same revision in the current conversation (tracked separately from normal delivery and acknowledgement so background recall never marks an answer delivered). Edits surface once per revision, current project notes and shared preferences remain eligible, and fresh or cleared contexts, explicit `status`, `search_memory` and stateless local agents still receive them.
- **Read-only search (`search_memory`).** All board agents (MCP tools, Grok and local models — including solo, phase cards, report readers and note replies) have a read-only `search_memory(query)` tool. Project scope comes strictly from the board session; passing `project` or any argument other than `query` is refused. Space is protected for both project memories and shared preferences so a crowded scope cannot mask matching entries in the other; complete owner notes (up to 1,000 characters) are returned intact within the total cap, and any oversized entry or omitted overflow is clearly marked (`[truncated]` / match count). No agent tool can add, edit, forget or share memories.
- **Optional Kiroku helper.** On explicit nonblank project searches when `kiroku` is on and `kiroku_search.available()` is true, the server calls `kiroku_search.rank(records, terms)` outside the board lock with at most 100 records (each text at most 2,000 characters) from that one project only. Returned ids are filtered to the submitted set, re-checked against current records under the lock, and merged with native project hits and (for agents) native global preferences. On helper error, timeout, missing helper or any concurrent memory change, the server uses the latest native result.

## Trusted working folders for Gemini

Each project can keep a list of extra trusted working folders for Gemini only, chosen deliberately by the owner in the Mac window. If no folders are chosen, launch and state behavior are unchanged.

- **State:** each project carries `gemini_folders` as a list of canonical absolute folder path strings (omitted when empty; treat omitted as `[]`).
- **Mac window only:** adding and removing are enabled only inside the Mac app, never in a plain browser, over HTTP, or from any agent tool.
  - Add: `window.webkit.messageHandlers.dashboard.postMessage({workspace: "add", project: p.id})`. The Mac app opens `NSOpenPanel` for one existing folder, explains that Gemini may read, edit and load project settings or tools from the folder, ignores any path from JavaScript, lets the owner cancel, and stays usable if the selected project changes while choosing.
  - Remove: `window.webkit.messageHandlers.dashboard.postMessage({workspace: "remove", project: p.id, path: chosen})`.
  - Reply: the Mac app calls `window.workspaceAnswered({project, ok, error, cancelled})` using JSON-safe encoding with main-frame and origin checks, and the board pushes the updated `gemini_folders` over `/api/events`.
- **Private native socket:** `Dashboard.swift` sends `{workspace, project, path}` over `answers.sock` (`approvals.Door`, callback `workspaces=b.workspace_order`) with the same macOS peer and one-time checks used for approvals and updates. Mixing workspace keys with approval, update or memory keys is refused.
- **Validation and launch:** folders are normalized via `realpath`, must be existing absolute directories, and reject the home folder, whole volumes, system/temp roots, the project's own folder, and RookTurn's own data directory. Device and inode numbers are stored and re-verified off the board lock before every Gemini launch or reconnect (ordinary and resumed). Missing, symlink-retargeted, replaced or unavailable folders are skipped without widening access, and the owner is warned without placing folder paths into launch prompts, model messages, web activity or logs.
- **Scope:** validated folders are passed only to Gemini agents as repeated separate `--add-dir` arguments after the board's own `--add-dir`, preserving selected model, effort, board settings and existing permissions. Changes take effect on next launch or reconnect; removing a folder does not revoke access for processes already running and never restarts agents automatically.

## The window's theme

The page posts `{theme: "dark" | "light" | "auto"}` to `window.webkit.messageHandlers.dashboard` when it loads and when the choice changes. The title bar and
the app's own panels follow it. The window starts dark, before the page has said anything.

## Alerts

The Mac window posts every alert itself, so macOS shows it under the app's name and a click brings the app forward on that project.
`GET /api/badge` starts with `app` and `build`, as `/api/health` does, so that the window believes only its own board. It carries the last 50 as `notices`: `[{id, title, body, project}]`. Ids are times in milliseconds and only rise. The window
skips anything from before it opened, and reading does not use them up. A click calls the page's `selectProject(id)`, so keep that function.
