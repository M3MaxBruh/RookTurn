# What changed

The newest version is at the top. About RookTurn in the app's menu shows which one you have.

## 0.10.3

- **Gemini has its board tools from the first question on.** Google's program loads them a moment after its first turn begins, and that whole turn went without them. Gemini then reached the board with commands, and Google's tool asked you about each one. Now such a turn ends before anything is sent, and a second one begins by itself. If you gave Gemini a Terminal window of its own, type `continue` there once.
- **An agent without the board's tools says so.** Its card shows it in plain words, with what to do. The board no longer takes calls that an agent makes with a command.
- **No lost calls when many agents start at once.** The board had room for only five waiting connections, and macOS cut some of the others off.
- **A clearer window while an update waits.** It shows who is still at work and on what, how many are closed, and that the update goes on by itself.

## 0.10.2

- **Remove a project with a right-click.** Click a project in the list with the right button, or with two fingers on a trackpad, and choose **Remove project from board**. It works for every project, also one that is not open, and it still asks first. With the keyboard it is Control-Return or Shift-F10. The button in the project's three dots is gone.
- **A calmer look.** Corners and text sizes now follow one small set everywhere, messages are a little larger, and the leftover purple is gone. Only Codex keeps its violet.

## 0.10.1

The first version on GitHub since 0.6.0, and the first that you can download as a finished app. New since then:

- RookTurn finds its own updates, and a click installs them.
- Pause work really closes the agents, and Refresh all agents gives each an empty context.
- A project can have a vault of notes that its agents keep.
- Directors plan and review, the other agents do the work.
- Each agent's card shows how much is left of its plan.

The entries from 0.10.0 down to 0.7.0 have the details. Only this is new since 0.10.0:

- Fixed: on a slow or very busy Mac, an update could stop with "An agent could not be closed" although the agent was about to end. RookTurn now looks again, and goes on by itself once the agent has ended.
- The same for Pause work, Refresh all agents and removing a project: an agent that has just ended by itself no longer counts as one that could not be closed.

## 0.10.0

- **You can download the finished app**, for Macs with Apple silicon and with Intel. It is not notarized by Apple, so macOS stops it the first time. The README shows what to click.
- **RookTurn finds its own updates.** Once a day it reads one small signed file on GitHub. If there is a newer version, **Update available** appears in the lower left corner, with what is new behind the i.
- A click asks first. Then the agents finish and close as with Pause work, the new version is put in place, and the agents come back, with their conversations or fresh, as you choose in Settings.
- **Autoupdate** in Settings, off at first, downloads and checks a new version at night and then waits for you to restart.
- Each download has to carry our signature and is tried before it is used. If the new version does not start, the one before comes back by itself.
- `"updates": false` in config.json ends every look.
- An app that you built yourself is never replaced. It only tells you about the new version.
- Fixed: the notice about your message that RookTurn types into a working Codex could stay unsent, if someone took its text out of Codex's window or this Mac was very slow at that moment. It is now sent or typed again.
- Fixed: quitting could say that an agent was not closed, although it had just ended by itself.
- Fixed: with an OpenRouter agent, Python saved helper files inside the app, which broke its signature. The app folder now stays as it was signed.

## 0.9.0

- **How much is left of your plan, next to each agent.** For Claude, Codex and Gemini it is the percentage of the weekly limit, in green, yellow or red. The color goes by pace: whether what is left lasts until the limit is reset. If the 5-hour limit is used up, the card shows that.
- For models through OpenRouter it is the dollars left on your key, or what was spent today if the key has no limit. For free models it is the requests left today.
- Grok's tool does not say how much is left, and local models use no plan.
- The numbers come from your own signed-in tools. Asking them uses no tokens. **Show how much is left of your plans** in Settings switches it off.

## 0.8.1

- **Pause work and Refresh all agents reach an agent in the middle of its work.** Every agent hears of it after the step it is on, also Codex, OpenRouter models, Grok and local models. Before, a busy Codex without a To Do in progress could work on for a long time.
- Until an agent has heard of the pause, its card says so. A Codex in a Terminal window of its own hears of it only when it next uses the board. **Close now** ends it without waiting.

## 0.8.0

- **Create a vault for this project**: a folder of notes inside the project's own folder. Agents look there before they search the internet, and write down what the next one needs, so a fresh agent knows its way soon. Choose it for a new project, or add it later with **Add a vault to this project**: then the agents first fill it with what the project has taught so far.
- The notes are ordinary Markdown files. **Open vault** shows them in Obsidian if you have it, or in Finder. Git leaves the folder out unless you want it in.
- Projects without a vault stay as they are, and their agents are told nothing about it.
- If an agent is removed before it answers you, the one that answers instead can now look up your whole message.

## 0.7.0

- **Pause work closes the agents.** An agent that works finishes its current To Do first. One that only waits closes after five seconds, so a click by mistake can be taken back. Before, they stayed open and read their long conversations again each time the app was reopened. This was called Stop work.
- Each card shows how far its agent is. **Close now** does not wait for it.
- **Resume work** opens the agents again, with their earlier conversations or fresh.
- **Refresh all agents**, in a project's menu, gives every agent an empty context: each finishes its current To Do, closes and comes back by itself. The board stays as it is.
- You can write to a closed agent. Your note waits until you resume, or you open just that agent: it answers and closes again.
- Reconnect all agents leaves paused projects alone.
- Quitting while an agent is just opening no longer warns that it is still running and that Terminal could not be asked.
- **A director plans and reviews; the other agents do the work.** Before, it was told to do its own To Dos first. If it takes one that a member could do, the board reminds it. If the plan needs another agent, it asks you for one.
- Tried with the real Codex and a stand-in for its model, and with stand-ins for the other tools. They are closed and reopened the same way as when you quit the app.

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
