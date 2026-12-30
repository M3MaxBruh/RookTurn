# Security

## Report a problem

Please report it privately: on this repository's page on GitHub, open the Security tab and choose Report a vulnerability. Do not open a public issue for it. Leave out keys, account details and private project files.

Maintainers: this needs private vulnerability reporting, which is a setting of the repository. See [GitHub's page](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository).

There are no older versions to support yet. Fixes go into the newest one.

## What RookTurn trusts

RookTurn starts AI agents that run as you, on your Mac. What they may do is decided by each agent's own tool, its settings and your answers. RookTurn is not a sandbox. A program that runs as you and means harm can change the app, the tools' settings or your files. Use a folder with a backup, and do not work on things you cannot afford to lose.

## What is protected

- **Approvals.** An agent cannot approve its own request by calling RookTurn. Answers are only taken from the app's own window, over a private connection. macOS tells the board which program is at the other end, and the app is signed so that others cannot load code into it. An answer counts once, for the request exactly as it was shown. If the app is not running or something fails, the request is denied. Quitting the app ends its agents. If you choose Quit anyway, the ones it named can keep running, but nothing they ask through the app is allowed.
- **What you see.** The whole command is shown, with invisible and misleading characters spelled out. The page runs only its own script, so text from an agent cannot press a button.
- **Accounts.** You sign in with each maker's own tool. RookTurn only looks at whether its status command succeeds, and throws away what it prints. Grok has no such command, so RookTurn starts it for a moment and takes from it only whether you are signed in and which models it offers.
- **Saved keys.** They are in your Mac's Keychain. A key is sent only to the scheme, host and port it was saved for. It is not put in commands, logs, errors or the board's data.
- **Your OpenRouter key.** It goes only to openrouter.ai. The Codex tool gets it from the Keychain when it needs it, through a command that does not contain it. Neither your OpenAI sign-in nor any other key is sent to OpenRouter.
- **Connections to local model servers.** RookTurn refuses public addresses for the server itself, follows no redirects to another server and asks before connecting to another computer on your network. Local agents cannot run commands or read files outside the project through RookTurn’s tools.
- **Internet access for local agents.** The project switch starts off. When enabled, RookTurn can read public web links it recognizes and send queries to Tavily if you saved a search key. The key goes only to Tavily. A local agent has no board tool to change this setting.
- **Updates.** RookTurn replaces itself only with a file that carries our signature, is newer than what you have and has exactly the announced checksum. The key for it is not on GitHub, so someone who takes over the GitHub account still cannot send you an app. It is in the security chip of the maintainer's Mac, and each signature needs a person at that Mac. A second key, for the day that Mac is lost, is kept away from it. Agents cannot start an update: only a click in the app's own window can. If you built the app yourself, it is never replaced.
- **The board's address.** It listens on this Mac only, not on the network, and refuses requests from other websites.

## What is not protected

- **The project switch, from programs with shell access.** A program or agent that can run commands as you can operate the dashboard, including turning this switch on or off.
- **Private information in searches and link choices.** Tavily may keep search words. A site sees which links an agent visits. Even when an agent can only follow links on a page, a hostile page could ask it to use different links for different letters of a secret. Treat information passed on from the web as untrusted, including in other agents’ messages and files.
- **A model server’s own tools.** The switch controls web requests RookTurn makes for a local agent. A separate model server might reach the internet on its own. Check its settings too.

- **Saved keys, from programs that run as you.** Any of them can ask the Keychain for a key that RookTurn saved, and macOS will not ask you first. That includes agents that can run commands. Give an OpenRouter key a spending limit, so that nobody can spend more than that with it.
- **The board, from programs on this Mac.** Its web address (`127.0.0.1`, port 47715) has no password. An agent that can run commands could use it to read any project's board, write as you, end other agents, change or add a local connection, or agree to another computer on your network. Other people who are signed in to the same Mac can reach it too. Only the answers to approvals are kept from them.
- **A program that takes the board's place.** Approval requests go to whatever holds that port. If the app crashes, agents keep running, and another program could take the port and answer in its place.
- **The first download.** Nothing has checked it for you: the app is not notarized, and its signature for updates helps only once you have a real copy. Take it from this repository's releases only.
- **Unencrypted connections.** With an `http://` address on your network, others there could read the files and the key you send. The app says so before you agree.
- **What an agent says.** Its explanation of a command can be wrong. Read the command.
- **Your settings in each tool.** If a tool is set to allow something without asking, RookTurn never sees a request.

What agents print is kept in memory, and the board's data is in `~/Library/Application Support/RookTurn`. Notes and reports can hold private things, so look before you share that folder.
