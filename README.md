# cc-stuff — Claude Code and Codex Plugin Marketplace

A public collection of plugins for developer workflows. See each plugin for its supported hosts and installation instructions.

## Available Plugins

| Plugin | Description | Version |
|--------|-------------|---------|
| [autopilot](./autopilot/) | Take a task from description to a pull request with a background driver that runs each step with no subagent: triage one story or an epic, plan with you, run supervised implementations with automatic restarts and live status, run the stories of an epic in parallel worktrees and record backlog items; includes guided setup of the plan runner and model router | 2.2.0 |
| [code-explainer](./code-explainer/) | Explain code and plans with diagrams and tables, summarize files, folders, designs, text and chats in short linked bullets, or combine both in one report | 0.4.0 |
| [partner-agents](./partner-agents/) | Run AI agents as equal partners in their own terminal tabs (Orca-aware), debating every decision with you, with an exclusive write baton | 1.5.0 |
| [pr-review-toolkit](./pr-review-toolkit/) | Address supplied review feedback or fetch GitHub PR and Orca editor comments in Claude Code and Codex | 0.8.0 |

## Installing a Plugin

### Claude Code

```bash
claude plugin marketplace add svtlv/cc-stuff
claude plugin install autopilot@svtlv-cc-stuff
claude plugin install code-explainer@svtlv-cc-stuff
claude plugin install partner-agents@svtlv-cc-stuff
claude plugin install pr-review-toolkit@svtlv-cc-stuff
```

Invoke skills with `/autopilot:autopilot`, `/autopilot:autopilot-design`, `/autopilot:autopilot-plan`, `/autopilot:autopilot-run`, `/autopilot:autopilot-setup`, `/code-explainer:explain`, `/code-explainer:summarize`, `/code-explainer:explain-summarize`, `/partner-agents:partner` or `/pr-review-toolkit:address-review-comments`.

### Codex

```bash
codex plugin marketplace add svtlv/cc-stuff
codex plugin add autopilot@svtlv-cc-stuff
codex plugin add code-explainer@svtlv-cc-stuff
codex plugin add partner-agents@svtlv-cc-stuff
codex plugin add pr-review-toolkit@svtlv-cc-stuff
```

Invoke skills with `$autopilot`, `$autopilot-design`, `$autopilot-plan`, `$autopilot-run`, `$autopilot-setup`, `$explain`, `$summarize`, `$explain-summarize`, `$partner` or `$address-review-comments`. Codex in the desktop app can also install from the registered marketplace through its Plugins UI. Review and trust the partner plugin's hooks in Codex before using them. See [Codex packaging](https://developers.openai.com/plugins/build/plugins) for marketplace and hook support.

### Local development

```bash
git clone https://github.com/svtlv/cc-stuff.git
cd cc-stuff
claude --plugin-dir ./autopilot --plugin-dir ./code-explainer --plugin-dir ./partner-agents --plugin-dir ./pr-review-toolkit
```

For Codex, register the checkout with `codex plugin marketplace add .`, then install the plugins with the same `codex plugin add` commands above. Restart the host session after changing installed plugin files.

Both hosts use the same skills and scripts. Claude reads `.claude-plugin/marketplace.json`; Codex reads `.agents/plugins/marketplace.json`. Each plugin includes a manifest for each host.

## Plugin Overview

### [autopilot](./autopilot/)

Takes a task from description to a pull request with the [ralphex](https://github.com/svtlv/ralphex) plan runner and the [agrouter](https://github.com/svtlv/agrouter) model router, with you in the loop. The chat starts a flow and watches it: the conductor of the driver runs each step in the background with no subagent. The chat relays the critical questions to you one at a time through a question queue, records your change requests and writes the final report:

- `autopilot` runs the whole flow. A triage question picks the path. SIMPLE: the conductor plans, explains the plan (through code-explainer's `explain-summarize` when installed), asks whether to implement (`[timeouts] decide = 0` skips the explanation and the question), runs and opens the pull request. COMPLEX: the design step of the runner writes an epic in `docs/designs/`; after your approval its stories run in parallel worktrees (at most 3 at a time, each after the stories it depends on), each with its own plan, run and pull request into the integration branch `epic/<slug>`, and one final pull request goes into the base branch
- `autopilot-design` writes an epic the way the runner's plan mode writes a plan: clarifying questions, a draft you accept or revise, then a high-level design with one story per future plan; it also converts an svtlv design into an epic
- `autopilot-plan` only plans: it relays every clarifying question and plan draft (accept, revise, edit, reject) and stops with a plan file
- `autopilot-run` only executes an existing plan: it reports the phase, the current task and what the run is doing now, quotes every error, and restarts failed attempts automatically
- `autopilot-setup` checks the setup first. It installs or upgrades the tools after a yes and writes the repository configs, with routed, pinned or fixed models or with "No router". You put the classifier key (TypeSafe or OpenAI) into your global user config. It offers ralphex notifications and the docs folders (`docs/designs`, `docs/plans`, `docs/backlog`), and ends with a check by use. New work waits for each required item. After a new tool version, it asks about each changed setting one time
- At a usage limit, a flow wakes its chat at the reset where the terminal permits it. An expired login pauses the run until you log in again
- Real problems that the current work does not fix become backlog items in `docs/backlog/`, one file per item, listed in the report

**Claude Code:** `/autopilot:autopilot [task | plan file]`, `/autopilot:autopilot-design [task]`, `/autopilot:autopilot-plan [task]`, `/autopilot:autopilot-run <plan file>`, `/autopilot:autopilot-setup`

**Codex:** `$autopilot`, `$autopilot-design`, `$autopilot-plan`, `$autopilot-run`, `$autopilot-setup`

**Other hosts:** any agent that loads `SKILL.md` skills and runs shell commands; copy the five skill directories side by side (see the [plugin README](./autopilot/README.md#install))

**Requires:** Python 3.9+, git, `ralphex.windows` (or `ralphex`; an epic needs v1.7.0-windows.7 or newer), and for routing `agrouter` with a classifier key; `autopilot-setup` installs the last two

---

### [code-explainer](./code-explainer/)

Includes `explain` for detailed walkthroughs, `summarize` for short bullet lists linked to source details, and `explain-summarize` for one report with a summary first and an explanation after it. Summarize accepts plans, designs, code files, folders, text, links and chat context; without a target it asks what to summarize and suggests choices from the context.

For a detailed explanation, give `explain` a file, a plan, `changes`, `branch`, a PR number, a commit, a directory, `project` or a question; with no argument it explains the conversation's subject or asks what to explain:

- The core idea first, then the big-picture diagram, then one section per important part
- ASCII diagrams of flows, loops and timelines, each followed by a plain-language **Note:**
- Tables for "what goes where", before/after, settings and rules instead of bullet walls
- Clickable `file:line` links to the exact code behind every claim, with line numbers read from the files
- Only the important parts, with unverified or open items called out honestly; read-only

**Claude Code:** `/code-explainer:explain [target] [focus]` (or `/explain` when copied to `~/.claude/skills/`)

**Codex:** `$explain [target] [focus]`

**Summaries:** `/code-explainer:summarize [target] [focus]` in Claude Code, `$summarize [target] [focus]` in Codex, or `/summarize` as a personal Claude skill. The shared instructions also work in other agents that can load `SKILL.md`.

**Summary plus explanation:** `/code-explainer:explain-summarize [target] [focus]` in Claude Code, `$explain-summarize [target] [focus]` in Codex, or any agent that loads `SKILL.md`. It reuses the `summarize` and `explain` instructions, so install all three skills together.

**Requires:** no extra tools for supplied text or chat summaries; `git` for repository comparisons and an authenticated `gh` for pull request explanations

---

### [partner-agents](./partner-agents/)

Runs several AI agents as equal partners, each in its own terminal tab, so decisions get argued before they get made:

- Launches a partner on **any agent CLI on your machine** — found by scanning PATH and the per-user install directories, then driven from its own `--help` if there is no built-in recipe; or name the exact command with a one-line `--cmd` template
- **Offers models it found, not models it remembers** — read from the CLI's own model list, your config for it, its help and its program files, grouped by how much each source proves, and checked against the web when the local answer looks dated
- Opens a real tab on **Windows, macOS, and Linux** (Windows Terminal, iTerm2, Terminal.app, GNOME Terminal, Konsole, WezTerm, kitty, Ghostty, foot, Rio, Alacritty, tmux, zellij, xterm), and prints a manual command when there is no terminal — and a terminal it has never heard of works too — whatever hosts your session names itself in the environment and is driven from flags read out of its own `--help`, with a per-OS default terminal behind that so a spawn always lands somewhere; `terminals` lists what can open a tab and which wins, `--terminal <name>` forces one, and a JSON entry adds or fixes any terminal without touching the plugin
- Every agent is a **full interactive session** — interrupt any tab and type at that partner directly; it answers you, then resumes debating
- Starts partners with **permission prompting relaxed** (`--auto ask|edits|auto|full`, `auto` by default) so nobody is answering dialogs in three tabs at once
- **Genuinely symmetric**: the session you start from registers itself as an ordinary partner with the same config, the same briefing and its own identity — begin from any tab, and only that partner writes
- Opens partners as **Orca tabs** in the current worktree when running inside Orca, and falls back to the platform terminal everywhere else
- **Validates before spawning**: CLI installed and runnable, effort level accepted by that provider, model recognised — each failure reported with its fix
- Passes a **handoff briefing** so the partner joins mid-work already knowing what was decided and what is open
- **Asks what to start on once the partners are up** — any text, or another slash command to run through the debate; say nothing and the agents spend one round reading the repository and agreeing on what it is, editing nothing, before going idle until you speak
- Puts **every question and decision** to the partners, weighs the pushback against the code, and reports the disagreement instead of hiding it
- **No message is delivered once and forgotten** — `wait` checks the transcript for anything addressed to an agent and still unanswered, not just what its cursor has not seen, so a message dropped by a killed wait or an ended turn comes back on its own instead of needing another partner to notice
- **Costs nothing while idle** — nothing polls; an agent that owes nobody a reply ends its turn, a Claude agent keeps one background `wait` that returns only for a message, and any other CLI gets a wake-up typed into its tab (Orca, tmux, WezTerm, kitty) once a message leaves it owing a reply; `send --final` and an advisor hop limit stop endless replies
- Keeps a **write baton** that follows your attention: type into a tab and that agent claims it, so only the partner you just spoke to edits files — one partner telling another to change something does not move it
- Runs **as many partners as you want**, all debating in one shared `.partner/chat.md` transcript

- One `spawn` call registers you **and** starts the partner, so the arrangement cannot be left half-built
- **Liveness-aware**: heartbeats tell it whether partners are really running, so a partner whose tab you closed shows as stale rather than trusted to be alive
- **Session history**: `/partner` starts a new session and archives the last one whole (a no-op if nothing was running); `/partner add` joins the debate in progress; `resume` rebuilds every agent with its model and re-briefs it from the transcript, continuing the argument rather than restarting it

**Claude Code:** `/partner-agents:partner [provider] [model] [effort]`

**Codex:** `$partner [provider] [model] [effort]`

Use `add`, `resume`, `list`, `baton`, or `stop` after the skill name to manage a session.

**Requires:** Python 3.9+ and at least one agent CLI installed

---

### [pr-review-toolkit](./pr-review-toolkit/)

Addresses review comments through one shared fixing workflow and two fetching wrappers:

- `address-review-comments` accepts review text, structured arguments, or a comments file without fetching
- `gh-address-review-comments` detects/selects a PR, fetches active inline threads and general comments, then passes them to the shared skill
- `orca-address-review-comments` fetches notes left directly in Orca's editor/diff or Markdown preview, then passes them to the shared skill
- The shared skill summarizes feedback, recommends on-the-fly fixes or planning, applies changes, and reports validation results
- Resolution, replies, Orca note cleanup, commits, and pushing remain manual

**Claude Code:** `/pr-review-toolkit:address-review-comments <comments>`, `/pr-review-toolkit:gh-address-review-comments [pr-number]`, `/pr-review-toolkit:orca-address-review-comments [worktree-selector]`

**Codex:** `$address-review-comments <comments>`, `$gh-address-review-comments [pr-number]`, `$orca-address-review-comments [worktree-selector]`

**Requires:** supplied feedback for the shared skill; authenticated `gh` for the GitHub wrapper; a reachable Orca runtime/CLI for the Orca wrapper. See the [plugin README](./pr-review-toolkit/README.md) for installation in each host.

---

## Contributing

Contributions welcome! To add a plugin:

1. Fork this repo
2. Create a new directory at the repo root: `my-plugin-name/`
3. Follow the [plugin structure](AGENTS.md) — include matching Claude Code and Codex manifests and at least one skill or component
4. Add a `README.md` for your plugin
5. Add entries to both marketplace registries and update the table above
6. Open a PR

See [AGENTS.md](./AGENTS.md) for conventions around skill writing, naming, and path portability.

## License

[MIT](./LICENSE)
