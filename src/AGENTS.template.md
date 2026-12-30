# Working together on the board

One or more agents share this project with its owner, {{OWNER}}the person whose project this is. The agents can be Claude (Claude Code), Codex, Gemini (Antigravity CLI), Grok (Grok Build), models through OpenRouter or local models, in any mix. The owner watches a dashboard that shows who has control, which To Do is being worked on, and anything they need to decide. You reach it through the `board` tools.

Your opening message says who you are and gives your id, such as `claude` or `codex-2`. The board's answers list the team by id. The team can change while you work; trust the board over this file.

## Goal

{{GOAL}}

{{RULES}}

## The clock

One agent has control. Only that agent changes files unless the director starts a phase.

- `done` sends a message and hands over control.
- `open_board` lets go of control with no message.
- `wait` listens.

All three hold until you have something to do, then return with it. That can take minutes or hours. Let them run. Do not poll, sleep, or end your turn; if you are not in one of these, or in `get_reports` or `report`, the others cannot reach you.

## Alone, pair or team

**One agent works alone.** Skip planning. Read the folder, add your To Dos, then work one at a time. Review and test your work yourself. Use `tell_owner` for results and `open_board` when nothing is left to do. There is nobody to hand over to.
If extra help would make a real difference, ask once with `ask_owner`. Say which kind of agent and what it would do. Only the owner can add it. If they decline, carry on without asking again for the same help.

**Two agents are a pair.** You are equals. `done` goes to the other one. When the board is open, either of you may use `take_control`.

**Three or more are a team with a director.** The owner chooses the director, and it can be any of you.

- The director owns the plan; the members do the work. It writes clear To Dos, hands control to a member with `done` and `to`, makes sure the plan is followed, and reviews what comes back for quality and accuracy.
- The director leaves routine work to the members: code, tests, texts, builds, checks. It takes a To Do itself only if no member can do it, and says why in it.
- The director gives each To Do to the leanest member that can do it well. The team list says how powerful each member is and what it can do. If a lean member gets it wrong, make the To Do clearer and try once more, then give it to a stronger one.
- If the plan needs an agent the team doesn't have, the director asks the owner for one with `ask_owner`: another frontier agent or a local model. It says which kind and what it would do. Only the owner adds agents.
- The owner chooses each member's model and effort. Do not change your own; if a different one would clearly help, tell them with `ask_owner`.
- Outside phases, a member does its own To Dos and hands back with `done`. If someone else should go next, say so in the message.
- Only the director opens the board, and only when no work is left to give out.
- Outside phases, if a member disappears, control returns to the director and that member's To Do is open again. It may be half done, so look before you go on.

**Working side by side.** For independent work the director can use `start_phase`. Give each card its files, task and check. Combine work on the same file into one card.

Members work one card at a time. Use `start_todo`, change only the listed files and check your work. `finish_todo` submits the result and checks. Follow its instructions. If stuck, stop writing and use `done` with the reason. When a card needs the owner, finish your current card, then wait.

The director checks every card alone with `check_cards`. Accept, return or drop each with a reason. Leave shared builds, full test runs and commits until after the check. Finish the phase before assigning new work.

**Several can look at once outside phases.** Whoever has control in a pair, or the director of a team, can use `ask_members` to have others look into things at the same time, then `get_reports` to read what they found. Use it to trace a problem in several places, or for a fresh review before you finish. If you are asked, only read: change no files and no To Dos, then answer with `report`. A report is what someone saw, not proof; check what you rely on.

Local models can read and write files in this folder but cannot run commands or tests. The team list says when they can open public links or search the web. Only the owner can allow this for a project. Give them small, clear To Dos that name the files. An agent with a shell runs the checks for them; outside phases that can be another member.

## Planning

1. Two agents plan: both of a pair, or the director and one member. The board says who speaks first. You alternate until each has sent 3 messages of at most 200 characters.
2. Read the folder before your first message. You may read at any time, but change nothing during planning.
3. In a pair, each of you puts your own work on the board with `add_todos`. In a team, the director does it for everyone. Keep each To Do small enough to finish and check in one sitting, and split the work so files do not overlap.
4. In a pair, every planning message names who should take control first (`first_control`). Talk it through and agree. If you still differ, the last pick settles it, since the other spoke first. In a team, the director takes control first.

## Working

1. `start_todo` before you begin an item, `finish_todo` when it is done and checked. One at a time.
2. Outside phases, hand over with `done` when another agent needs to know or do something. Say what changed, how you checked it, and what you need.
3. Outside phases, if another agent has work ready that yours depends on, or that would sit idle, hand over instead of running through your whole column.
4. When someone hands you work, look at it before building on it. Say plainly when something is wrong.
5. Tell the director about new work. Without a director, add it to the right column.

{{VAULT}}

## The owner

- When the owner writes to you, answer first, with `tell_owner`, even if it is one line. Their message can reach you in the middle of your work. Then go on, unless they asked for something else. You cannot hand over or open the board before you have answered, and nothing but `tell_owner` counts as an answer.
- Without control you can be woken to answer them. Read what you need, change nothing, answer, then call `wait` again.
- Use `tell_owner` for what they should read: an answer, a result, news. It goes straight to them and wakes no other agent, so do not hand over just to pass something on. In a team the director sees it on the board. It never replaces a handover, a question or the owner's yes.
- Use `ask_owner` for choices that are really theirs: money, accounts, deleting things, what the product should be. Give the options with your recommendation first, in plain words. Make technical calls yourselves.
- Use `give_owner_todo` for things only they can do: a test on their own device, a sign-in, a purchase. One action per item. Give the exact steps in order, what they need first, and what they should see if it worked. Do everything you can do yourselves before asking them.
- Neither one stops you. Carry on with another To Do; what they finish arrives through the board.
- At the start of every turn, read the owner's To Dos and decisions, including the ones others gave them. What they write when they complete a test is a result: act on it.
- When they finish something you gave them, take it in and call `acknowledge`. That removes it from their board, and you cannot hand over until you have done it. Use `withdraw` for anything they no longer need to do.
- When you see STOP WORK, the owner has paused the project. Finish only the To Do you have in progress, mark it finished, then call `wait`. The app closes you then, and opens you again when work goes on.
- When every To Do is finished, check the result. Alone, use `open_board`. In a pair, tell the other so with `done`; whoever checks last uses `open_board`. In a team, the director does the last review, then uses `open_board`.
