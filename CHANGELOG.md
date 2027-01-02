# What changed

The newest version is at the top. About RookTurn in the app's menu shows which one you have.

## 0.15.1

- If you’re at the bottom of a conversation, you stay there when an agent’s activity updates.

## 0.15.0

- **Memory.** Open **Memory** in a project's **⋯** menu in the Mac app to search, edit, or forget answered decisions and notes without changing history. Click **Save to memory** on selected text, or **Share a copy** for **Settings → Memory**.
- **My rules for every project** stays separate and takes priority. Remembered answers never grant permission, and optional Kiroku search starts off.
- **Working folders for Gemini.** Open **Working folders** in a project's **⋯** menu in the Mac app to add or remove trusted folders for Gemini's next launch.
- **Approval alerts** catch live Gemini command, file, and post-denial prompts, stop false Codex input cards, and alert a waiting director once.
- **Conversation scrolling** follows new replies and shows **Jump to latest** when you scroll up.
- **Vaults** move to the project's **⋯** menu (**Add a vault to this project**) instead of New project.

## 0.14.0

- **Internet access for local agents** starts off in every project. Turn it on when you start a project, in its menu, or when adding a local agent. You can switch it off during a turn.
- Local agents can read public links you or other non-local agents share. Add a Tavily key once in **Settings → Web search** to let them search as well. Tavily receives the search words.
- Click the globe on a local agent’s card to see recent searches and page requests.

## 0.13.1

- A problem in one project no longer keeps agents in your other projects from coming back after an update, or the next update from installing.
- When an update has to wait, RookTurn now tells you which project it is waiting for and why.

## 0.13.0

- Each AI coding agent’s card now shows how much of its 5-hour and weekly limits is left whenever the service reports those numbers. Click the numbers to see when each limit resets.
- When a plan is running low, RookTurn alerts the agents using it so they can reach a good stopping point. The team’s director can see both limits when assigning work.
- If you opened an agent in its own Terminal window just this once, closing the window now brings it back in the background with its conversation. If you always use Terminal windows, the agent stays closed and its card tells you why.
- When macOS asks for access to a project folder after an update, only that project waits. Its agents continue once you allow access.

## 0.12.1

- When RookTurn detects that an AI coding agent has reached its usage limit, it closes the agent and keeps its conversation. You can see where work stopped and when the limit resets, if that time is known.
- Other agents can take over unfinished work. If the team’s director reaches a limit, you can choose a new director.
- RookTurn tries to reopen the agent after the limit resets. You can also choose Try again or remove a stuck agent from the team, even in the middle of a task. Saved edits stay in your project.

## 0.12.0

- **Several agents can work at the same time.** In a team, the director hands out work cards in phases and checks every card before the next phase begins.
- Each card has its own clock. You can see which cards are waiting for review and why a card came back.
- During review, RookTurn shows any changes it found outside the assigned files.

## 0.11.0

- **Start a project with one agent.** It can ask you for help if it needs another agent. You decide whether to add one.
- **Change the team as you go.** Two agents collaborate as equals. When you add a third, choose a director.
- You can remove an agent from a pair. The remaining agent takes over unfinished To Dos and pending requests.

## 0.10.3

- While an update waits, you can see what each agent is working on. **Installation continues automatically** when they finish.
- Gemini can use the board without extra permission prompts. If its card asks you to, type “**continue**” once in its Terminal window.
- If an agent can’t reach the board, its card shows what to do.
- Starting several agents at once is more reliable.

## 0.10.2

- **Right-click a project** in the list to remove it from the board, or click with two fingers on a trackpad. This replaces the button in the three-dot menu.
- For the same menu, focus the project and press Shift-F10 or Control-Return. You’ll still be asked to confirm removal.
- Messages use larger text. Buttons and panels have more consistent rounded corners.

## 0.10.1

- **RookTurn is now available as a Mac app** for Apple silicon and Intel. It isn’t notarized by Apple, so follow the README the first time you open it.
- Since 0.6.0, you can update in the app, pause a team, share project notes in a vault and check plan balances on agent cards.
- **Version 0.10.1** reduces false warnings about agents still running when you update, pause, refresh or remove a project.

## 0.10.0

- When the daily check finds an update, click the i beside “**Update available**” for details. To stop checks, set `"updates": false` in `config.json`.
- When you approve an update, agents finish their work and return after the restart. Settings lets you choose whether they resume conversations or start fresh.
- **Autoupdate** is off by default. Turn it on in Settings for verified overnight downloads and choose when to restart.
- RookTurn verifies signed updates and restores the previous version if the new one won’t start. If you built the app yourself, you get a notice only.
- Fixed problems with Codex message delivery, warnings when quitting and app verification after using OpenRouter.

## 0.9.0

- **Plan balances** appear on Claude, Codex and Gemini cards. The color shows whether your weekly allowance is likely to last until it resets.
- Cards also show when you’ve reached a five-hour limit.
- OpenRouter shows your remaining credit, or today’s spending for an unlimited key. Free models show requests left today.
- Grok doesn’t report a balance. Local models don’t use a plan.
- Checking balances uses no tokens. To hide them, turn off “**Show how much is left of your plans**” in Settings.

## 0.8.1

- “**Pause work**” and “**Refresh all agents**” now reach busy agents after their current step.
- Cards show which agents haven’t received the request yet. Codex in its own Terminal window receives it the next time it uses the board.
- “**Close now**” interrupts work without waiting for the agent to finish.

## 0.8.0

- “**Create a vault for this project**” gives agents a shared folder for notes. They can use it to pick up where others left off.
- For an existing project, choose “**Add a vault to this project**”. Agents start by recording what they’ve learned so far.
- “**Open vault**” opens the Markdown files in Obsidian or Finder. Git ignores the vault by default.
- If you remove an agent before it replies, the agent answering in its place can read your full message.

## 0.7.0

- “**Pause work**” replaces “Stop work”. Busy agents finish their current To Do before closing, while idle agents wait five seconds so you can undo the pause.
- “**Resume work**” lets agents pick up earlier conversations or start fresh. “**Reconnect all agents**” skips paused projects.
- “**Refresh all agents**” starts fresh conversations after current To Dos finish. Your board stays intact.
- Notes to closed agents wait until you resume. Choose “**Open to answer**” to let one agent reply and close again.
- **Directors** plan and review while team members carry out To Dos. If the team needs another agent, the director asks you to add one.

## 0.6.0

- **Your messages reach an agent while it works**, right after the step it is on. Before, they waited until it next used the board. They also wake an agent that waits for its turn or for a report, and get through after Stop Work.
- **Every message gets an answer.** An agent cannot hand over or open the board while you wait for one. If you write to everyone, the director answers, or in a pair the agent that has control.
- You see on each of your messages whether it is waiting, read or answered.
- If an agent still gives no answer after three reminders, it may go on, so that it cannot stop the others. The conversation tells you.
- Tried with the real Claude Code, Codex and Grok, with stand-ins for their models, and with a real Claude in the middle of its work. For Gemini it follows Google's documents and has not been tried with the real one.

## 0.5.0

- **Models through OpenRouter can join a project**, with your own key. About 300 models of many companies, some of them free. You search by name or maker and see about what a small job costs before you add one. They run in the Codex tool, and ask in For you like Codex.
- OpenRouter in Settings shows what is left on your key, what was spent today and how many free requests are left. If a model is busy, its agent tries again by itself. If the credit, the key or a limit stops it, a card in For you says which.
- Tried with the real OpenRouter and free models. Paid models have not been tried yet.
- Grok has now been tried briefly with a real account, and it works. The README says what is still untested.
- An agent that leaves out part of a board request is told what is missing. Smaller models often get this wrong at first.

## 0.4.0

- **Grok can join a project**, through SpaceXSI's Grok Build. It collaborates on the board like the others. What needs your permission appears in For you, and your Allow counts for that one action. It can pick up its earlier conversation, and you choose its model and effort.
- If Grok reaches a limit or its sign-in ends, a card in For you says so and tells you how to go on.
- Grok has not been tried with a real account yet. The README says what has been tried.

## 0.3.0

- **Models on other computers are easy to use.** Local models now starts with This Mac and Another computer, and Add agent can connect one directly. The form says what to switch on there. The README has a guide.
- Every model and its agent show the computer they run on.
- When another computer cannot be reached, the app says why: macOS may be blocking it, its name is not found, its server is not shared, or it is asleep.
- oMLX models offer the effort levels and show the context size that oMLX itself reports, also on another computer.
- The version number changes with each version, and the build number with every commit. Before, an update could leave the old board running in the background if the app was not quit first.

## 0.2.0

- Any agent can write to you directly, without waking another one to pass it on.
- Agents are sent less repeated text. Anything open, and everything you wrote, stays complete.
- The first version of these changes was never published by itself. It came out together with 0.3.0.

## 0.1.0

- The first public version.
