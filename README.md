# RookTurn

RookTurn is a Mac app that lets you work with one to eight AI coding agents on a project. Agents can collaborate one after another or side by side on separate files. You watch the board, write notes, and answer what the agents ask you.

![The board: five agents and their clocks, the To Dos, the conversation with an answered, a read and a waiting message, and what waits for you](docs/images/board.png)

The agents can be any mix of:

- **Claude**, through Claude Code
- **Codex**, through the Codex CLI
- **Gemini**, through Google's Antigravity CLI
- **Grok**, through SpaceXSI's Grok Build
- **models of many companies**, through OpenRouter, with your own key
- **local models**, through Ollama, LM Studio, oMLX, TensorFold, or another server that speaks the OpenAI chat format

One agent works independently and can ask you to add help. Two agents work as equals. With three or more, you choose a director, who plans, hands out the work and reviews it. The others do it. A project can have up to 8 agents.

RookTurn is an independent project. It is not made, endorsed or sponsored by Anthropic, OpenAI, Google, SpaceXSI, OpenRouter or the makers of the local model apps. Their product names belong to them.

## What you need

- A Mac with macOS 13 or later.
- Apple's command line tools. They include the Python that RookTurn needs, 3.9 or later, and the compiler, if you build it yourself. Type `xcode-select --install` in Terminal if you do not have them.
- At least one of the accounts below, an OpenRouter key, or a local model. You can use one account for several agents.

## Install it

You can download the finished app or build it yourself. The download keeps itself up to date. It contains the app for both kinds of Mac, and a Mac with an Apple chip uses the Apple part.

### Download it

1. Get `RookTurn-VERSION.zip` from the [newest release](https://github.com/M3MaxBruh/RookTurn/releases/latest) and unpack it by double-click.
2. Drag RookTurn to your Applications folder. Do this before you open it: from the downloads folder, macOS may run it in a temporary place, and there it cannot update itself.
3. Open it. macOS stops it, because the app is not notarized: nobody at Apple has checked it. Close the warning. Do not choose Move to Trash.
4. Open **System Settings**, then **Privacy & Security**, scroll down to Security and click **Open Anyway**. The button is there for about an hour after you tried to open the app. Confirm with your Mac's password.

macOS asks this once. Only do it if you trust where the app came from. Apple describes it in [Safely open apps on your Mac](https://support.apple.com/en-us/102445).

### Build it yourself

Download or clone this repository. In Terminal, go to its folder and type:

```sh
./build.sh
open dist/RookTurn.app
```

You can drag `dist/RookTurn.app` to your Applications folder. macOS does not stop an app that was built on the same Mac. Ordinary builds stay completely offline and use built-in search.

**Optional Kiroku search helper.** Built-in search works on its own with nothing extra to download. To bundle the optional Kiroku v1.4.13 light helper in a local build, place both pinned macOS archives named in `tools/kiroku.py` in a private folder outside this repository and run:

```sh
ROOKTURN_KIROKU_ARCHIVES="/absolute/path/to/folder" ./build.sh
```

`tools/kiroku.py` checks each archive's SHA-256 digest and MIT license before packaging `Contents/Helpers/kiroku`. Kiroku is MIT-licensed (`tools/kiroku-license.txt`), and its prebuilt light binary statically links third-party dependencies. Audit and include all required third-party license notices before redistributing any build that includes Kiroku.

### The first time

The first time, the app asks for your name (optional), checks your accounts, looks for local models and helps you start a project.

![The welcome screen, with your display name and the setup steps](docs/images/first-run.png)

It starts dark. Choose Light or Match my Mac under Appearance in Settings.

**My rules for every project**, also in Settings, is for what all your agents should follow, such as which kind of agent does which work.

### Update it

Once a day RookTurn reads one small file on GitHub. If there is a newer version, **Update available** appears in the lower left corner, and the i beside it shows what is new. A click asks first. Then your agents finish what they are on and close, the new version is put in place, RookTurn opens again, and the agents come back. Projects you had paused stay paused.

In Settings you choose:

- **Autoupdate**, off at first. It downloads and checks a new version in the night, and then waits for you to restart.
- Whether agents come back with their earlier conversations or fresh.

Every download must carry our signature, and it is tried before it is used. If the new version does not start, the one before comes back by itself. GitHub sees your internet address when RookTurn looks, as with any visit, and nothing else about you. `"updates": false` in the [settings file](#settings-file) ends every look.

**If you built it yourself**, RookTurn only tells you about a new version, because yours may contain your own changes. Choose **Quit RookTurn**, then type this in the repository's folder:

```sh
git pull
./build.sh
```

If you keep the app in Applications, replace it there with the new `dist/RookTurn.app`. Open it and click **Reconnect all agents**.

Your projects and settings are stored outside the app, so they stay either way. **About RookTurn** in the menu shows the version you have. [What changed](CHANGELOG.md) lists what is new in each.

## Add your accounts

RookTurn has no accounts or sign-in of its own. It starts each maker's own command-line tool, and you sign in with that tool. Your password and sign-in never pass through RookTurn.

| | Install | Sign in | More |
| --- | --- | --- | --- |
| Claude | `curl -fsSL https://claude.ai/install.sh \| bash` | `claude auth login` | [Claude Code setup](https://code.claude.com/docs/en/setup) |
| Codex | `curl -fsSL https://chatgpt.com/codex/install.sh \| sh` | `codex login` | [Codex on GitHub](https://github.com/openai/codex) |
| Gemini | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` | `agy login` | [Antigravity CLI](https://antigravity.google/docs/getting-started/?tab=cli) |
| Grok | `curl -fsSL https://x.ai/cli/unified/install.sh \| bash` | `grok login` | [Grok Build](https://docs.grok.com/build/overview) |

Settings shows which ones are ready. Its Sign in button opens the right command for you.

**How much is left.** Each agent’s card shows the 5-hour and weekly percentages its service reports, even during a phase. Hover over the numbers for the pace and reset times, or click for details. Green means you’re on pace, yellow means you’re behind and red means you’re well behind or out of usage. Grey marks an old reading. When a plan is running low, RookTurn alerts the agents using it and their director so they can find a good stopping point.

For OpenRouter, the card shows your key’s remaining balance, today’s spending if the key has no limit, or the number of free requests left. Grok does not report a balance.

RookTurn asks each maker's own tool: Claude and Codex every five minutes, or every two when less than 30% of their 5-hour limit is left, Gemini after it has worked and at most every 15 minutes, and only while such an agent is open in a project that is not paused. That uses no tokens. RookTurn keeps only the numbers. To switch it off, turn off **Show how much is left of your plans** in Settings.

**Check your plan's terms.** Each maker decides how its plans may be used, and can change that. When we looked in December 2026:

- **Anthropic** says its plan sign-in is for "ordinary use of Claude Code and other native Anthropic applications". Other developers may not offer Claude.ai login or route requests through plan credentials for their users. It also says these rules do not prevent you from signing in to the unmodified Claude Code program with your own subscription. It does not describe an app like this one, which starts Claude Code on your own Mac. [Read it](https://code.claude.com/docs/en/legal-and-compliance).
- **OpenAI** describes signing in to Codex with a ChatGPT plan, and recommends an API key for programmatic use such as CI jobs. We found nothing about another app starting Codex on your own Mac. [Read it](https://learn.chatgpt.com/docs/auth).
- **Google** does not allow Antigravity sign-ins to be used directly inside other software. It does allow running the unmodified Antigravity tool through its supported interfaces, and gives calling it from another tool as an example. [Read it](https://antigravity.google/terms).
- **SpaceXSI** says in its announcement that Grok Build has "full ACP support to build your own bots and agent orchestration apps", and RookTurn uses that way in. Its acceptable use policy forbids "unauthorized automated or non-human means" of access, and does not say how the two fit together. It also forbids using Grok to develop products that compete with SpaceXSI's. Read [the announcement](https://grok.com/news/grok-build-cli) and [the terms](https://spacexsi.com/legal).

This is a summary, not legal advice, and it does not promise that your use is allowed. If you are unsure, ask the maker, or sign in to its tool with an API key.

Long sessions can use a lot of your plan or credit. In a project with a director, the message box starts on the director. Choose Everyone to send a note to the whole team. After you send it, the box switches back to the director. With a director, each member is sent only the messages meant for it. Agents can write to you directly, without waking another agent, and the board does not repeat what an agent was already told. This saves tokens. Most of an agent's use is still its own work and rereading its conversation, above all after a long break. Treat notes as shared project information because agents on your Mac can still read the board.

## Use models through OpenRouter

[OpenRouter](https://openrouter.ai) offers the models of many companies with one key. You pay it for what your agents use, and some models are free. Its agents run in the Codex tool, so Codex has to be installed. You don't need to sign in to Codex for this, and your own Codex agents stay as they are.

1. Make a **new** key at [openrouter.ai/keys](https://openrouter.ai/keys) and give it a spending limit. RookTurn does not stop an agent when it gets expensive; the limit does. A limit counts everything a key has ever spent, so on an older key a low one can be used up at once.
2. In RookTurn, open Settings, then OpenRouter. Paste the key and click Save. RookTurn tries it first, then keeps it in your Mac's Keychain.
3. In New project or Add agent, choose OpenRouter. Search for a model, compare the prices, and choose one.

**What it costs.** An agent reads its whole conversation again with every step, so it uses far more than a chat does. The price for a small job comes from one job we counted: planning, writing and checking one small file took about 160,000 tokens. Longer jobs cost many times that.

**Free models** have a daily number of requests: 50, or 1,000 if you have ever bought 10 credits, when we looked in December 2026. Many people share them, so they are often busy. RookTurn then tries again by itself for a few minutes.

**Your files.** What an agent reads goes to OpenRouter and to the company that runs the model. Some free models may learn from it. You can restrict that in [your privacy settings](https://openrouter.ai/settings/privacy) at OpenRouter.

RookTurn keeps the paid web search of these models off, and leaves out models that cannot use tools or have too little context.

## Add local models

Start the server in Ollama, LM Studio or oMLX. RookTurn finds it if it runs on this Mac at its usual address. For anything else, open Settings, then Local models, and choose This Mac or Another computer:

| | Usual address | Key |
| --- | --- | --- |
| [Ollama](https://docs.ollama.com) | `http://127.0.0.1:11434` | none |
| [LM Studio](https://lmstudio.ai/docs/developer) | `http://127.0.0.1:1234` | only if you turned that on |
| [oMLX](https://github.com/jundot/omlx) | `http://127.0.0.1:8000` | only if you set one |
| TensorFold | copy it from the app | copy it from the app |
| Custom | any server with OpenAI-style chat completions and tool calls | if it needs one |

- The model must support tool calls.
- Give it plenty of context. Ollama starts with 4k tokens on Macs with less memory, which is too short for this work. See [how to change it](https://docs.ollama.com/context-length).
- Local agents can read, search and write files in the project folder. They cannot run commands. Internet access starts off for each project.
- Tick **Allow local agents internet access** when you create a project, in its menu or when adding a local agent. This lets local agents read public web links from you, non-local agents, search results and links on pages they read. They can read text, HTML, JSON and XML. They cannot sign in or download files through these tools.
- For search, add a [Tavily API key](https://app.tavily.com/) once in **Settings → Web search**. RookTurn stores it in this Mac’s Keychain. This enables [basic search](https://docs.tavily.com/documentation/api-reference/endpoint/search) in every project where you allow internet access. Use a free account with paid usage disabled to avoid charges. **Tavily receives and may retain search words.** Keep private information out of searches. A model can make mistakes. Leave internet access off for sensitive work.
- The globe on a local agent’s card shows its recent requests. The project menu shows the last 20 across the team since the app opened. These tools limit what RookTurn requests for a local agent. They cannot control other software, model servers or the internet access of other kinds of agents.

Saved keys go in your Mac's Keychain. TensorFold's keys change with every model, so they are only kept in memory.

### Use a model on another computer

A second Mac or a server at home can run a model for your projects. It joins a team like any other local model: it works on the project folder on this Mac, and RookTurn sends it what it needs.

**1. On the other computer,** load the model and let other computers use it. Most servers only answer their own computer at first:

| | What to switch on there | Usual port |
| --- | --- | --- |
| [oMLX](https://github.com/jundot/omlx) | Set an API key in its settings, then set the server's host to `0.0.0.0` | 8000 |
| [LM Studio](https://lmstudio.ai/docs/developer/core/server/serve-on-network) | Turn on Serve on Local Network in its server settings | 1234 |
| [Ollama](https://docs.ollama.com/faq#how-can-i-expose-ollama-on-my-network) | Set `OLLAMA_HOST` to `0.0.0.0:11434` and restart it. On a Mac: `launchctl setenv OLLAMA_HOST "0.0.0.0:11434"` | 11434 |

Ollama has no key, so everyone on your network can then use it. On a Mac, the computer's name is at the bottom of System Settings, General, Sharing. It ends in `.local`.

**2. On this Mac,** open Settings, then Local models, and choose Another computer. Add agent offers Connect another computer too. Choose the server, enter an address such as `http://mac-mini.local:8000`, add the key if there is one, and click Test. RookTurn asks before it connects, because your project's files are sent there. When the test works, paste the key again and save.

**3. If macOS asks** whether RookTurn may find devices on your local network, choose Allow and test again.

Then choose the model in Add agent, where each server shows the computer it runs on. If that computer is asleep or off, its agent shows as unavailable and comes back by itself; its open work goes back to the team.

RookTurn needs the address of the model server itself. That you can use the model in another app does not mean this Mac can reach it: some apps log in to the other computer and use the model there.

| It says | Look at |
| --- | --- |
| Check network access | System Settings, Privacy & Security, Local Network: RookTurn has to be on. Is the other computer on, and in the same network? |
| Check the computer name | The spelling, and the same setting. The computer's number, such as `192.168.1.20`, works as well |
| Check server sharing | The computer answers, the model server does not. Is it running, with the port you entered, and open to other computers? |
| May be asleep | Wake it. To keep a Mac available, turn off automatic sleep in its settings |

With `http`, others on the network could read what is sent, so use it only on a network you trust, or give the server a certificate and use `https`. Public internet addresses are refused.

## Start a project

1. Click New project and choose a folder. Use one with a backup or under version control: agents change real files.
2. Choose one or more agents. With three or more, choose a director.
3. Say what they should work on.

RookTurn adds its rules to a marked part of `AGENTS.md` in that folder, and leaves the rest of the file alone. A single agent starts work right away. It creates its own To Dos and checks its work. A local model can edit files but cannot run commands or tests. With two or more agents, the project starts with a short planning discussion.

In a team, the director can start a **phase** when several jobs can proceed independently. Each agent works on one card at a time. The clocks show who is working. A submitted card waits for the director to check it. The director can send it back with a reason. If a card needs your answer, other agents finish their current cards and then wait. New To Dos you add wait for the next phase.

Work on the same file belongs on one card. RookTurn limits local agents to the files on their cards. Agents with shell access can write elsewhere. At review, RookTurn lists changes outside the cards that it found in the project folder. It cannot say who made them. It compares file sizes and modification times, so an edit that preserves both can go unnoticed.

The comparison leaves out the vault, symbolic links, `.git`, `.DS_Store` and folders named `node_modules`, `.venv`, `venv` or `__pycache__`. More than 20,000 included files or an unreadable folder can prevent a comparison. Files outside the project folder are not compared.

Go back to an older version only **between phases**. An older version can show submitted cards as open work.

Use **Add agent** to bring in help. Adding a second agent keeps work in progress. When a pair becomes one agent, unfinished To Dos and pending requests pass to the remaining agent. If your draft was addressed to someone who left, choose a recipient before sending.

Keep version 0.11.0 or newer if you use a single agent. Opening a board with a single-agent project in 0.10.3 can stop automatic recovery for other projects on that board.

All agents except local models start in the background. Click Show on an agent’s card to see its session in Terminal. Closing that view leaves the agent running. If you started an agent in its own Terminal window just this once, closing it returns the agent to the background with its conversation. Local models work through the board and have no Terminal window.

Closing the board window hides it. Click RookTurn in the Dock to bring it back.

To remove a project, right-click its name in **Projects** (or click with two fingers on a trackpad) and choose **Remove project from board**. In a narrow window, open **Projects** first. With the keyboard, focus the project and press Control-Return or Shift-F10. Review the project name and affected agents before confirming. Your files stay in place.

### Write to your agents

Your message reaches an agent after the step it is on, or at once if it is waiting. A long step, such as a test run of several minutes, ends first. Under your message you see whether it is waiting, read or answered. An agent has to answer before it can hand over or open the board. If you write to everyone, the director answers, or in a pair the agent that has control.

A Codex agent in a Terminal window of its own gets your message when it next uses the board.

**Conversation scrolling** follows new replies automatically from the start, including across long replies and window resizes. Scrolling up holds your place and shows **Jump to latest** in the Conversation header. Click it or scroll back to the bottom to resume following.

### When an agent runs out of usage

When RookTurn detects a usage limit, it closes the agent, keeps its conversation and tells you in **For you**. Its unfinished To Do reopens. In a phase, the director can reassign the stuck card. If the director reaches a limit, you can choose another director.

RookTurn tries to reopen the agent shortly after its limit resets. If the reset time is unknown, it tries after five minutes and then once an hour. In that case, agents with their own Terminal windows wait for you to click **Try again**. If an OpenRouter key runs out of money, click **Try again** once it has credit. Automatic retries wait while work is paused. When the agent returns, it waits for a turn.

You can remove an agent even in the middle of a task, as long as one agent remains. Saved edits stay in the project. Check them before continuing.

Some limits may go undetected. We tested Claude, Codex and Gemini with examples and haven’t yet confirmed detection at a real limit for those tools. If an agent stops without a notice, check its window. RookTurn won’t agree to pay more or switch models for you.

### Pause and resume

Click **Pause work** when you want a project to rest. An agent that works finishes its current To Do, then closes. One that only waits closes after five seconds; until then, **Resume work** takes the click back. Agents hear of it after the step they are on, and each card shows how far its agent is. **Close now** doesn’t wait: an unfinished To Do reopens and may be partly done.

A closed agent uses nothing. You can still read the board, add To Dos and write notes. A note to a closed agent waits until you resume. If you tick **Open it to answer**, just that agent opens, answers and closes again. Local models have nothing to close and stay.

![Harbor Notes is paused. Claude and Grok are closed, and the local model is standing by. Grok’s card offers Open to answer for a waiting note. Resume work is at the top right.](docs/images/paused.png)

**Resume work** opens the agents again. RookTurn asks whether they pick up their earlier conversations or start fresh. An agent that picks up a long conversation has to read it again, so a pause of a few minutes saves little. **Reconnect all agents** leaves paused projects alone.

### Refresh all agents

Long conversations fill up an agent’s context and use more of your plan. **Refresh all agents**, in the project’s **⋯** menu, gives the whole team a new start: every agent finishes its current To Do, closes and comes back by itself with an empty context. To Dos, messages and decisions stay on the board, and the agents read there what was done so far. What an agent only knew from its conversation is lost, so RookTurn asks once before it starts.

### Memory

RookTurn keeps a project memory for each active project and optional shared preferences for all projects. Viewing, searching, adding, editing, sharing, forgetting memories and switching Kiroku work only inside RookTurn's Mac app window over its private connection, not in a plain browser or over local HTTP.

- **Project memory.** Open a project's **⋯** menu and choose **Memory** to browse, search, add, edit or forget memories for that project. Answered board decisions appear here automatically, including after acknowledgement. Pending decisions, withdrawn decisions, approvals, personal To Dos and chats stay out.
- **Forgetting vs. history.** Editing or forgetting a decision-backed memory changes only what agents remember. Historical decisions stay intact on the board.
- **Save a selection.** Select text on a project's board and click **Save to memory** to save it as a note for that project.
- **Shared preferences and separate rules.** **Settings → Memory** lists shared preferences available across every project. Clicking **Share a copy** on a project memory asks you to write and review only the wording you want every project to see. The original project, question, decision number and context never travel with the copy, and the original stays in its project. **My rules for every project** (`Settings → My rules`) stays separate and takes priority over memories.
- **What agents receive.** Workers, local models, phase-card workers, report readers and directors receive a small, bounded, labelled background selection for their current task, scoped to their own project plus shared preferences. They can also call read-only `search_memory` for more. Your current rules, goal and project directions take priority, and a remembered answer never counts as approval or current permission. Memory text given to an agent is sent to its model provider or remote local-model server, so keep secrets out of memories.
- **Built-in search and optional Kiroku.** Built-in native search runs by default and always handles automatic context and shared-preference search. If your local build includes the optional Kiroku v1.4.13 light helper, turn on **Use Kiroku for project searches** in **Settings → Memory** (off by default). Each explicit project search then runs Kiroku inside a strict macOS sandbox that can read required system libraries and write only inside its disposable temporary folder, indexing at most 100 current records from that project. Any helper error, timeout or concurrent edit falls back cleanly to built-in search.

### Working folders for Gemini

In a project's **⋯** menu in the Mac app, choose **Working folders** to add or remove extra **Trusted folders for Gemini** for that project only.

- Click **Add a folder…** to pick an existing folder through macOS's folder picker (**Trust Folder**). Whole volumes, your home folder, system or temporary roots, the project's own folder and RookTurn's data folder are refused.
- Gemini may read, edit and load project settings or tools from any folder you trust. Only choose folders you trust. Other projects and other agent kinds are not affected.
- Changes take effect the next time Gemini starts or reconnects, whether ordinary or resumed. Removing a folder does not revoke access for a Gemini process that is already running, does not restart agents automatically and never deletes files. Before each launch, RookTurn checks each folder's identity and skips missing or replaced folders with a warning.

### Give a project a vault

A vault is a folder of notes inside the project's own folder. Agents look there before they search the internet, and before they hand over they write down what the next one needs: a decision and why, how something works, what didn't work. An agent that starts with an empty context then knows its way much sooner.

Choose **Add a vault to this project** in the project's **⋯** menu. Existing vaults stay untouched, and RookTurn does not automatically import vault notes into Memory. When you add a vault with no notes yet, the agents fill it with what the project has taught so far, which uses some of your plan. A single agent fills its own vault. In a pair, the two agree on who does it. In a larger team the director gets this To Do. **Open vault** shows it in Obsidian if you have it, or in Finder. The first time, choose **Open folder as vault** in Obsidian and pick the folder.

The notes are ordinary Markdown files, and you can write some yourself. Git leaves the folder out; if you want the notes in Git, delete the hidden files `.gitignore` and `.ignore` in it. Removing the project from RookTurn leaves the vault where it is.

### Quit and reconnect

Choose **Quit RookTurn** to end the agents in all projects and close their Terminal windows. If agents are running, RookTurn lists them and any work in progress. Choose **Cancel** to keep working, or **Quit and end agents** to continue. Pending approvals are denied. Interrupted To Dos reopen and may be partly finished.

If an agent won’t stop, RookTurn names it. **Quit anyway** can leave that agent running. **Cancel** keeps the board open so you can check it. Agents that already stopped stay offline.

Your projects and board history stay on this Mac. After a normal quit, click **Reconnect all agents** when you’re ready. With multiple projects, look in the Projects sidebar. Use **Reconnect agents** at the top of a project to bring back just its team.

To reconnect just one agent, click its card and choose **Reconnect agent**. If anyone can resume an earlier conversation, RookTurn asks once for the group you selected.

- **Pick up** keeps what each agent worked out. Long chats can use more of your plan.
- **Start fresh** uses less of your plan. Agents read `AGENTS.md` and the board again. RookTurn won’t offer their earlier chats again.

Agents without a saved conversation start fresh either way. Local models read the board each turn. If no one can resume, RookTurn skips the question. If a saved chat can’t be opened, the agent starts fresh and the board tells you. Claude normally deletes conversations after 30 days.

After a crash or update, sessions that survived can reconnect automatically.

## Approvals

When Claude, Codex, Grok or a model through OpenRouter wants to do something that needs your permission, the request appears in For you.

![An approval, with the whole command, Deny and Allow once](docs/images/approval.png)

- You see the whole command, with invisible characters spelled out.
- Allow once counts for that one request.
- A command or edit sent to the app for approval is denied when you quit RookTurn, after a day, or sooner if the tool has a shorter countdown. Folder trust and prompts handled in Terminal follow the tool’s own rules.
- Only the app's own window can answer, so an agent cannot approve its own request through RookTurn.
- What needs permission at all is decided by each tool and its own settings. If yours lets the agent decide by itself, few requests will appear.
- The first time, Codex asks you to review its link to this app, and again if the command it runs changes. The card in For you lists the few keys to press in Codex's window. You don't need to run the command it shows.
- Grok ends its turn after a no. RookTurn then tells it why, and it carries on with the rest. If its sign-in ends, follow the instructions in For you.
- A model through OpenRouter asks the way Codex does, and needs the same review the first time. If OpenRouter refuses to go on, check For you for the reason and what to do next.
- For background Gemini sessions managed by RookTurn, RookTurn recognizes current command-permission prompts, file-creation prompts and post-denial interruptions (when Gemini stops after you decline a tool call and waits for your next instruction). It alerts you in **For you** and with a Mac notification. A background agent opened with **Show** can sit behind other Mac windows, so those alerts still fire once and **Show** brings that window forward. Review and answer in Gemini's own window. RookTurn never auto-types, retries a declined action or grants blanket approval for Gemini prompts.
- Folder-trust prompts match only explicit folder-trust wording and choices before an agent joins, never a command or file path.
- During a phase, when an active worker waits on your approval or window input, RookTurn wakes the waiting director once with a safe member and card summary, never the raw command or screen text. No agent can decide for you.
- Screen-based prompt alerts work only for background sessions managed by RookTurn. Agents launched in standalone Terminal windows (`"windows": true` or **Start in Terminal**) cannot be monitored. Prompt recognition follows current CLI layouts rather than every possible future layout. For unusually long requests or anything the app can't answer directly, click **Show** and review the request in the agent's own window.

Approvals are not a sandbox. Read [SECURITY.md](SECURITY.md) before you give agents work that matters.

## Known limits

- **Not notarized.** That needs a paid Apple developer account. So macOS stops the downloaded app at its first opening, see [Download it](#download-it). Building it yourself avoids that.
- **After an update, macOS may ask again** whether RookTurn may use a folder, Terminal or your local network. To macOS each version of an app without a paid certificate is a new app. An agent may wait for your answer.
- **Updates** have been tried from version to version with test copies. The app replaces itself only where you may change its folder, and only on the same disk as your home folder. Otherwise it only tells you about the new version.
- **Tried with the real thing:** Claude, from start to finish. Codex's own tool too, but its approvals only with a stand-in for its model. oMLX was found and asked for its key, but no oMLX model has done work in this version yet.
- **Grok has been tried briefly with one account.** Signing in worked, and it worked in a project. That account offered only Auto, where Grok picks the model itself. Approvals, effort and picking up a conversation were tried with its own tool, versions 2.0.25 and 1.0.116, and a stand-in for its model. We’ve seen a usage limit on one account. Other plans may report it differently.
- **OpenRouter has only been tried with free models.** One did a small job from start to finish. Smaller ones can mix up the board's tools. Paid models, and running out of credit, have only been tried with a stand-in.
- **Only tried against stand-ins:** Ollama, LM Studio, custom servers, TensorFold with a model loaded, Gemini's prompt alerts and extra working folders. The folder picker and live Gemini launches still need an owner trial. Optional Kiroku light search was tried only with synthetic records in a locked-down sandbox. They follow the makers' documents, but expect surprises, and please report them.
- **Screen-based prompt alerts** wait a few seconds for a prompt to settle and recognize current CLI layouts rather than every possible layout. A tool update can change how prompts appear. Gemini prompts stay Show-only, and agents launched in standalone Terminal windows (`"windows": true` or **Start in Terminal**) cannot be monitored.
- **Messages in the middle of work** have been tried with the real tools of Claude, Codex and Grok and stand-ins for their models, and since then with a real Claude, which answered in the middle of its work. A real Gemini did too, in one short trial, which also went through its folder question, Pause work, and Resume work with the same conversation.
- **Pausing an agent in the middle of its work** has been tried with Codex's own tool and a stand-in for its model: it heard of the pause as soon as the command it was on had ended. For Grok it has only been tried with a stand-in.
- **How much is left of a plan** was compared with another app's readings for Claude and Codex, and agreed. Gemini's was only looked at once. A new version of a tool could word its answer differently. The card then shows no current number.
- An approval that waits a whole day has not been tried. Eleven minutes has.
- Some of Claude's warnings and countdowns are read from its screen. A new version of Claude Code could word them differently. The request itself would still appear.
- It is for one person on one Mac, and in English only.

## Settings file

Most things are in Settings. A few are in `~/Library/Application Support/RookTurn/config.json`, which you can create:

```json
{
  "claude_command": "claude",
  "claude_args": [],
  "codex_command": "codex",
  "codex_args": [],
  "gemini_command": "agy",
  "gemini_args": [],
  "grok_command": "grok",
  "grok_args": [],
  "windows": false,
  "updates": true
}
```

The `_args` lists are added to the command that starts each agent. Those for Codex count for models through OpenRouter too. With `"windows": true`, new sessions of all agents except local models open in ordinary Terminal windows. Answer their approvals there. Closing one of those windows leaves the agent closed until you reconnect it. Restart RookTurn after changing this setting.

## Remove it

Quit the app and check that all agents have ended. Delete the app and `~/Library/Application Support/RookTurn`. If you saved keys, search for `rookturn` in Keychain Access and delete them. The marked part of `AGENTS.md` in each project is yours to keep or delete.

## Help improve it

```sh
tools/test.sh
```

runs every test with stand-ins for the agents. It needs no account and no model. [CONTRIBUTING.md](CONTRIBUTING.md) explains how the parts fit together.

RookTurn is under the [MIT license](LICENSE).
