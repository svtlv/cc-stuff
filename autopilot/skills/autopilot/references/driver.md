# Driver Reference

`scripts/autopilot.py` (in the `autopilot` skill directory) wraps the plan
runner CLI (`ralphex.windows` or `ralphex`, found on `PATH`; override with
`AUTOPILOT_CLI`). It needs Python 3.9+ and only the standard library.
When it fails with a Python error (for example a `SyntaxError` or a missing
standard-library name), tell the user to update Python to the latest stable
version.

The response times (`[timeouts]`, `AUTOPILOT_TIMEOUTS`) are the only
autopilot setting. Names, the update check, waking, limit waits
and the stall and heartbeat times are fixed. Other `AUTOPILOT_*` timing
variables in the code are test hooks, not settings. The top-level key
`driver_steps` is an internal switch until Story 14 turns it on by default:
only the value `on` lets the driver run the design stage, the story stages and
the end stages itself ("The Conductor", "The Story Stages", "The End Stages").
The repository file (`<repo>/.autopilot/config`) wins over the global one
(`~/.config/autopilot/config` or `AUTOPILOT_CONFIG`). The config template has
no line for it.

```
agent ──► autopilot.py plan|run ──► detached supervisor ──► runner CLI
  ▲                                   │  stdin pipe, fzf/editor shims
  │                                   ▼
  └──── autopilot.py next ◄──── state.json + output.log (session dir)
  └──── autopilot.py answer ───► inbox/  ──► supervisor ──► CLI stdin
```
**Note:** the agent never holds the CLI open. The supervisor keeps it alive
between tool calls; the agent watches with `next` and replies with `answer`.

Invoke it as `python3 <autopilot-skill-dir>/scripts/autopilot.py <command>`
(`py -3` on Windows when `python3` is missing). Every command prints one JSON
object, except `config-show` and plain `doctor`. Errors print
`{"error": "..."}` and exit 1.

On Windows, follow `windows.md` for PowerShell commands, the native
wrapper pair, Python selection and review-skip recovery.

## Commands

| Command | Purpose |
|---|---|
| `doctor --json [--latest] [--setup [--repo-tools FILE\|-]] [-- CLI ARGS]` | `cli.plan_review` (the runner reviews plans: v1.7.0-windows.4 or newer), `cli.design` (the runner has the design step that an epic needs: v1.7.0-windows.7 or newer; `null` when the version is unknown; the test-only variable `AUTOPILOT_DESIGN=0|1` overrides it), `cli.session_resume` (`yes`, `no` or `unknown`: a restarted runner resumes the interrupted session, see "The Session Resume"), `cli.review_resume` (`reviews.md`), `cli_config.executor` and `cli_config.spec_problems` (phase specs naming the other executor's models), `cli_config.phase_sources` (for each phase model key that a config file sets: `local`, `global` or `default`), `host` hint (name, sandboxed, network_disabled) and `state_dir`, tools, versions, config locations, effective runner settings, `router_config` (with the key state of `classifier`: `provider`, `provider_source`, `repo_provider`, `key_set`, `key_source`, `env_key_set`; never the key), repo cleanliness, active sessions, `docs_layout` (the `layout` output, null outside a repository), plus `missing_tools` (the runner, or the router when the repository needs it, not installed), `setup_incomplete` (no key, also with no agrouter, with the provider and the file; no repo config; a notification setting that stops every run; an old generated Codex wrapper) for the setup gate in `preflight.md`, and `warnings` (lines to show and ask nothing, for example a hand-written Codex wrapper that may drop arguments, a setting that breaks the session resume, or a secret file that other users can read) and `notes` (lines to know, with nothing to change: model pins). The setup fields are `setup_case`, `setup_gate`, `tool_check`, `notify` and `readable_secret_files`: see "The Setup State of doctor". `--setup` also runs each version and login check of the tool groups, and reads each version again (without it a version comes from the cache: see "The Config Changes"); `--repo-tools` (only with `--setup`, the list of `tools --list`) adds the repository tools. `--latest` asks GitHub for the newest releases (`latest`). `--updates` does the same at most once in 24 hours (cached in the state directory) and adds `updates` (installed tools with a newer release: `tool`, `installed`, `latest`, `via` = brew/package/script/go (an old `go install` copy)/null, `other_copies` later on `PATH`), `updates_skipped` and `updates_check` (`fresh`, `cached` or `offline`). `--skip-updates` stops offering the releases reported now. `cli.via` and `router.via` tell how each tool was installed. `supervisor_launch` has `preferred` (the method a new launch tries first, from the tools found; no job starts) and a `note`: a tool can be present and still fail (for example `systemd-run` with no user bus), so the method that a session recorded is the real one. `sessions` lists each active session with its recorded `method` and `label`, its `host_vars` (empty when the environment is clean), its `kept_account_vars` (names only, never values) and its `sleep_guard`; a session from before the launch record shows `method: null`. `sleep_guard` has `tool`, `available`, `reason` (why a guard failed in an active session, else why this system has no tool) and a `note`: the assertion does not stop a sleep that the user starts (lid close, sleep command). `watchdog` is the output of `watchdog status`; its `start_error` is the last error of a watchdog start. `wake` is about a usage limit of the chat: `auto_continue` (always `unconfirmed`: no host can be asked whether it continues a limited chat), `fallback` (the first wake target of this terminal, "The Wake Targets": `tab`, `agent`, `notification` or `none`) and `text`, the one line for the user. The check sends nothing. |
| `plan (--desc TEXT \| --flow ID --step N) [--flow ID] [--max-restarts N] [--no-context] [-- CLI ARGS]` | Start plan creation (`--plan TEXT`), with the runner's plan review after the plan file is written; new work passes the gate first (see "The Gate for New Work"). Default 2 restarts. Prints `session`, `flow` and `plan_review` (false: the runner is too old to review plans). The runner gets TEXT plus one context line: read the context files of `layout` before planning, and the side-finding rule (fix a small issue in scope now, else write a backlog item in `docs/backlog/`). The session keeps TEXT as its `target` and the files in `context`. `--no-context` sends TEXT only. `--step N` (with `--flow`) plans one story of the flow's design: without `--desc`, TEXT comes from the design (one line: the epic path, the story id and title, its scope, cut at 2000 characters, `Depends on`, `Done when`, and the rows of the Open questions tables assigned to the story: by a Step or Story column, else by a `Step <id>` or `Story <id>` mention); the session keeps `step` and `design`. A session of a flow with `flow.json` takes the owner chat and tab from it, so the orchestrator chat stays the owner when a worker starts the session. |
| `classifier [--provider typesafe\|openai]` | The classifier of agrouter in the global router config (`AGROUTER_CONFIG_DIR`, else `~/.config/agrouter/config`). It never prints a key. Prints `ok`, `path`, `exists`, `changed`, `section` (`classifier.<provider>`), `line` (the active `api_key` line of that section, else null), `editor` (`nano +<line> <path>`, else `vim` or `vi`, null with none of them; `notepad "<path>"` on Windows), `provider`, `provider_source` (`repository`, `global` or `default`), `repo_provider`, `key_set`, `key_source` (`env`, `config` or null; `AGROUTER_CLASSIFIER_API_KEY` wins over a config key) and `env_key_set`. Without `--provider` it only reads, also with no agrouter. With `--provider` it makes the `api_key` line of that provider active, and `section` and `line` name that provider. For `openai` it also makes `[agrouter] classifier_provider` active. `typesafe` is the built-in value, so it only changes a `classifier_provider` line that is active already. When the repository file selects this provider already (`repo_provider`), it changes no `classifier_provider` line: the other repositories keep their provider. A missing or empty file gets the full commented template of agrouter with only these lines active, mode 0600, in a folder with mode 0700. A template with no active line is activated in place. Any other file gets only the missing lines: each other line and its line end stay. An active `classifier_provider` of another provider changes; the old key stays. A missing or empty file with no agrouter changes nothing: exit code 1 with `ok` false, `error: "agrouter_missing"`, `path` and `fix`. It refuses to write a file inside a Git repository: edit that file by hand. |
| `notifications [--prepare\|--on\|--off\|--test CHANNEL]` | The notification channels of ralphex (`telegram`, `slack`, `email`, `webhook`, `custom`) in the global runner config (`RALPHEX_CONFIG_DIR`, else `~/.config/ralphex/config`). It never prints a value. It is not `notify`, the desktop notification. It reads as ralphex does: a key ends at `=` or `:`, a repository value replaces the global one, and an empty repository line replaces only `notify_channels`, `notify_email_to` and `notify_webhook_urls`. Prints `ok`, `path`, `exists`, `changed`, `on` (the channels that are on here), `unknown` (other names in `notify_channels`; text that is not a name shows as `<not a name>`), `channels` (for each channel `on` and `missing`, the needed keys with no value), `repo_path` and `repo_overrides` (the `notify_*` keys of the repository file that replace global values). `--prepare` adds the empty value lines of the channel (for `email` also `notify_smtp_username` and `notify_smtp_password`; `notify_smtp_port` and `notify_smtp_starttls` stay commented, because an empty line of one stops ralphex), makes the file mode 0600 and adds `lines` (key to line number) and `editor` (at the first missing value). `--on` adds the channel to `notify_channels` only when each needed value is in the global file and the repository file does not remove it; else exit code 1 with `ok` false, `error: "missing_values"`, `channel` and `missing`. `--off` takes the channel out of the global `notify_channels` and keeps its values; a repository `notify_channels` can still turn it on. The write rules are those of `classifier`: the commented template for a missing or empty file, only missing lines in other files, no file inside a Git repository. A missing or empty file with no ralphex.windows changes nothing: `error: "ralphex_missing"` with `path` and `fix`. `--test` sends one test message on the channel, in one attempt, and writes no file. It reads only the global file, so a repository chooses no address and no script; the channel need not be on. Success adds `sent` (the channel). Exit code 1 with `error`: `missing_values` (as `--on`), `bad_values` (`keys`: `notify_timeout_ms`, `notify_smtp_port` or `notify_smtp_starttls` that ralphex cannot parse) or `send_failed` (`detail`: the reason, with no secret and no URL). The timeout is `notify_timeout_ms` (unset or 0: 10 seconds, at most 10 minutes). It sends as a run does: a Telegram chat that is not a number gets an `@`; a Slack value that does not start with `C` or `U` is looked up as a public channel name; each webhook URL gets one POST of plain text (`http` and `https` only, no redirect); email uses port 25 when `notify_smtp_port` is not set and STARTTLS only when it is on, and it refuses a login without TLS to a host other than localhost; the custom script gets the result JSON of ralphex on stdin (`mode` is `test`) and exit code 0 means success. The script runs in a new empty folder; a relative path is refused. |
| `tools [--list FILE\|-]` | The tools of the three setup groups. It installs nothing and writes no config file; it reads the versions of the runner, the router and Codex again into the cache. Prints `ok`, `system` (`darwin`, `linux` or `win32`), `package_manager` (`brew`, `winget`; on Linux `apt-get`, `dnf`, `pacman`, `zypper`, `apk` or `brew`; null with none), `repo`, `remote` (`github`, `gitlab` or null) and `tools`. `group` of a tool is `autopilot` (`ralphex.windows` or `ralphex`, `AUTOPILOT_CLI` first; `agrouter`; `git`; `python` 3.9 or newer), `agents` (`claude`, `codex` 0.130.0 or newer, and `gh` or `glab` for the host of the remote; neither without a remote) or `repository` (the entries of `--list`; empty without it, because the driver finds no tool from a file name). Each tool has `name` (the tool that setup means; for a repository entry its command), `command`, `why`, `source`, `needed`, `found`, `repo_only`, `path`, `starts` (true, false or null: it cannot tell), `version`, `versions`, `wanted`, `fits`, `login`, `install`, `note` and `link` (the official page; null for a repository tool). `needed` is true for ralphex, Git and Python; for agrouter, unless the repository has a `.ralphex/config` and does not use agrouter; for the executor agent, or for `codex` when Claude is not usable and the Codex fallback is possible; for `claude` and `codex` when neither is usable (one is sufficient); for each repository tool; never for `gh` or `glab`. `login` is true, false or null (the driver cannot check it: a sandbox without network, an unreadable `claude auth status`, a timeout, a Codex that is too old) and null for a tool with no login. `install` is a command, else null (no package manager, or a repository entry with no `package`); for ralphex and agrouter it is a command of `install.md`, never `go install`. `--list` takes a JSON list of at most 40 entries, from a UTF-8 file (a byte order mark is allowed) or from stdin. An entry has `command` (the only necessary field), `version` (`>=20`, `==8.0.100`, `3.11` or `3.11.x`; any other text gives `fits` null), `version_args` (`--version`, `-version`, `version`, `-V`, `--list-sdks` or `--list-runtimes`), `source`, `why` and `package`. A refused entry has `error` and starts nothing. A file of the repository or of the current folder never starts (`repo_only`). A list that is no JSON list, or that is too long, ends with exit code 1. |
| `setup-check [--repo-tools FILE\|-] [--routing] [-- CLI ARGS]` | The final check of setup, in the environment that a new run gets: see "The Final Check". It starts no run, and its push dry run changes nothing on the remote. Without `--routing` it sends no paid request. `--routing` adds one paid router decision when the repository uses the router: agrouter can send the question again after an overload answer, until its short timeout. Prints `ok`, `ready`, `runner_path` (the `PATH` of a run) and `items`, each `{item, required, needed_for, ready, text, fix}` (`needed_for` is `"epic"` for the advice row `epic_runner`, which has `required: false` and takes the version of the runner probe, else `null`). `CLI ARGS` are the runner flags of the request. A list that the driver cannot read ends with exit code 1. It also reads the versions of the runner, the router and Codex again into the cache. |
| `config-changes [--answer ID=applied\|keep]` | The settings that a new tool version changed in its config template, and the settings of the user files that are removed or not valid: see "The Config Changes". This form writes no config file. Prints `ok`, `versions` (`ralphex`, `agrouter` and `autopilot`; null: not installed, no version to read, or `agrouter` in a repository with no router), `answered` (the ids of this call) and `changes`, each `id`, `tool`, `kind` (`new`, `default`, `choice`, `removed` or `invalid`), `section` (empty for a top key), `key` (null for the text of a section), `file` (the user file of a `removed` or `invalid` change, else the global config of the tool), `version`, `old_value`, `new_value` (the built-in values), `old_text`, `new_text` (the comment text of the template) and `candidates` (the new keys that can replace a removed one). No field holds a value of a user file. `--answer` can come more than one time. An id that the call cannot answer stores nothing: exit code 1 with `ok` false, `ids` and `error`: `unknown_change`, or `answer_not_allowed` for `keep` on an `invalid` change. |
| `config-changes --set ID --scope user\|repo (--value V\|--value-stdin\|--comment-out\|--rename KEY) [--write]` | One change into the global file of the tool (`user`) or into the repository file (`repo`): see "The Write of a Change". Without `--write` it writes nothing. Prints `ok`, `id`, `scope`, `file`, `new_file` (the file did not exist or was empty), `written`, `diff` (`- <old line>` and `+ <new line>`, with no secret) and, with `--write`, `open` (the change is still open). A refusal: exit code 1 with `ok` false, `error` and, for most errors, the `key` or the `file`. It holds no value of the user. |
| `flow start [--kind simple\|complex] --task TEXT [--base B] [--plan FILE] [-- CLI ARGS]` | A new flow passes the gate first (see "The Gate for New Work"), with the runner flags of the request; `--kind complex` also needs the design step of the runner (the item `epic_runner`) and makes no flow without it. `--plan` names the plan file that is the input of the flow; `flow.json` keeps it as `plan`, and `flow recover` uses it while no session has a plan. Start a flow: the folder `<state>/flows/<flow>/` with `flow.json` (`kind`, `task`, `owner` chat, `tab`, `agent`, `repo`, `base_branch` (default: the current branch), `created`, `state_root`, `stage` (`plan` or `design`; without `--kind`: kind `pending` and stage `triage`, so the triage question has a flow ID for the queue), `state` (`active`, `stopping`, `stopped` or `done`; a flow starts `active`), `design`, `steps`, `workers` (the claims), `restarts`, `baseline`, `cli_args` (the runner flags of the request: the conductor starts the design session with them); later also `reported` (the time of the final report) and `reopened` ("The Done State")). It also starts the watchdog when none runs ("The Idle Wake-up"). `baseline` holds the files that had changes when the flow started; `run --new-worktree --flow` and `place --flow` read it first (then, for a flow without `flow.json`, the first session as in v1). Prints `flow`, `kind`, `stage`, `repo`, `base_branch`, `state_root` (absolute), `flow_dir`, `baseline_files` and `env` (`AUTOPILOT_STATE_DIR=<absolute state root>`); with a kind and `driver_steps = on` also `conductor` (see `flow kind`): pass that line to every worker brief and runner launch of the flow. Every change of `flow.json` holds the flow lock (`flow.lock`, see `file_lock`), because parallel workers write it. |
| `flow kind --flow ID --kind simple\|complex [--reason T]` | Record the triage result of a `pending` flow, once: the kind and its first stage (`plan` or `design`), logged as a flow note. Prints `flow`, `kind` and `stage`. With `driver_steps = on` in the repository of the flow, for both kinds, it writes the record `conductor.json` first and then starts the conductor ("The Conductor", "The SIMPLE Stages"); it also prints `conductor` (`flow`, `by`, `method`, `pid`, `log`). A launch that fails is no `error`: `conductor` has `error`, the flow log has a note and the watchdog starts the conductor. A second call is an `error`. `complex` is an `error` with the item `epic_runner` when the runner has no design step; the flow stays `pending` ("The Gate for New Work"). `plan`, `plan-review`, `design create`, `design review`, `run`, `resume`, `design start` and `design worktree` refuse a `pending` flow. |
| `flow conduct --flow ID [--by flow-kind\|flow-start\|watchdog\|user]` | The conductor of a flow (Story 4, the key `driver_steps = on`; internal until Story 14). `flow kind` and `flow start --kind simple\|complex` start it detached through `conductlaunch` (output in `<flow folder>/conductor/conductor.log`); the key off starts nothing. A simple flow goes to `conductsimple` (Story 15, "The SIMPLE Stages"): the plan or the check of the given plan file, the explanation, the implement question, the run and the publish, which ends the flow. For a complex flow it runs the design stage with no worker and no chat: the design session, its prompts, `design check`, a `design-format` decision for a not-ready epic, `epic-explain.md`, the design-review question and `design start` on a yes. Then it runs the story stages in the same process (Story 11): the worktree, the plan session and the run of each ready story ("The Story Stages"). The end stages follow (Story 12): the publish, the CI wait and the merge of each story, then the pull request of the epic and the end of the flow ("The End Stages"). It then ends when each story is `done`, `failed` or `blocked` with no merge conflict. Its record is `conductor.json` in the flow folder. A second conductor of the flow prints `conductor: busy` and exits; a pending or quiet flow, a record that is `done` or `stopped`, or the key off prints `conductor: idle`. It prints one JSON line at its end (`done`, `stopped` or `quiet`). |
| `flow stop --flow ID [--after-task] [--by user\|agent] [--reason T]` | Stop a whole flow. The flow becomes `stopping` at once, and every runner launch of it is refused (the check sits in the one place that starts a runner, `start_session`, and in `design start` and `design worktree`). `design start` and `design worktree` check again while they hold `git.lock`, and `design start` checks once more before its push; the flow does not become `stopped` while a command holds that lock. A launch checks again and registers its supervisor under the flow lock, so a stop either sees the session or the launch starts nothing. The supervisor records its pid and then checks the flow again before it starts the runner, so this also holds when the launcher was interrupted. Without `--after-task`: cancel every open question (a worker in `question wait` gets `cancelled`), stop every live session with the v1 `stop`, mark the active claims `stopped`. With `--after-task`: send the v1 `stop --after-task` to every live session and keep the questions and claims, so a worker can still answer what its runner needs to reach the task boundary. A claim ends (`stopped`, its open questions `cancelled`) when no live session of its story is left; the flow becomes `stopped` when no active claim, no live session and no holder of `git.lock` is left (`flow next` and `flow status` check it). Returns `sessions` (each stop result with its `step`), `cancelled`, `stopped_claims` and `state`. A `stopped` flow is an `error`. |
| `flow done --flow ID` | Make a flow `done` by hand ("The Done State"), for example one that ended with no publish. Refused: a flow with a live session or an unanswered question, and a `stopping` or `stopped` flow. A `done` flow stays `done`. Returns `flow`, `state` and `next`. |
| `flow cleanup --flow ID` | The clean-up of a SIMPLE flow, after the user merged its pull request outside autopilot. It asks `gh` or `glab` for the state of the request that `publish` recorded. An open or closed request changes nothing (`removed: false`, `state`, `kept`). A merged one: the run worktree, the remote branch and the local branch go, as in "Clean-up of Merged Work". A squash or rebase merge leaves no ancestor, so the remote branch also counts as merged when its tip is the head commit of the merged request (`headRefOid` of `gh`, `sha` of `glab`). A tip that moved after the merge stays. A COMPLEX flow, a flow with no run worktree or with no recorded request is an `error`. |
| `flow rebuild --flow ID [--epic epic/<slug>] [--base B]` | Bring a lost flow back. A `flow.json` that is there changes nothing (`source: state`). Else the state mirror restores it first (`source: mirror`). Else a COMPLEX flow is written again from its branches (`source: branches`), see "A Lost State Folder and Mirror" in `recovery.md`. It returns `epic`, `base`, `worktree`, `design`, `steps` (story → state), `ready` and `notes`. It is an `error`: no epic branch with the owner mark of the flow (and no `--epic`), a branch of another flow that is not stopped, a base that is no local branch or an `epic/` branch, not one design with the slug of the branch, no remote or no `gh`/`glab` login. After a stop, run the same command again. |
| `flow status --flow ID` | What a new chat needs to carry on: `kind`, `stage` (`steps` while design steps run), `state` (`active`, `stopping`, `stopped`, `done`), `accepted_design` (`path`, `blob`, `by`, `qid`), `task`, `repo`, `base_branch`, `owner`, `state_root`, `design` (`path`, `file`, `title`), `epic` (after `design start`: `branch`, `worktree`, `base`, `remote`, `pr`), `claims` (`worker`, `stage`, `step`, `state` = `active`, `released` or `lost`, `restarts`, `claimed_iso`), `active_claims`, `restarts` (`<stage>:<step or ->` → count), `steps` (state, `blocked_by`, `reason`, `plan`, `session`, `pr`, `branch`, `worktree`, `published_sha`, `merged_sha`, `conflicts`, `worktree_removed`), `run` (the run worktree of `run --new-worktree`) and `publish` (the pull request of a SIMPLE flow), `ready` and the flow's `sessions` (with their `step`). Each active claim has `activity`: `waiting for you: <qid>`, `handed off` or `working`. A claim with a handoff also has its record (`handoff`, "The Handoff"). A worker counts as waiting only when it has an open question and either its claim has a handoff, or its lease file shows `holding: true`, `command: "question wait"` and a `t` newer than the watch gap (3 min): an open question alone does not prove that its worker waits, so any other worker shows `working` and `question_open: <qid>`. `waiting_for_you` lists the waiting workers and sessions; a session whose prompt is bound to an open question has `waiting_for_you: <qid>`. An unknown flow is an `error`. |
| `flow next --flow ID [--timeout S] [--json]` | The orchestrator chat's watch call for the whole flow. It holds the flow watcher lease (`flows/<flow>/watcher.json`; a newer `flow next` takes it over, the older prints `a newer watch took over`, reports nothing and moves no cursor; the lock `watcher.lock` covers the takeover, the owner record and the report), makes the watching chat the flow's owner, records its wake targets ("The Wake Targets") and records its account (`chat_account`, see "The Account Record"; during the wait only a new login in the same folders), starts the watchdog when none runs ("The Idle Wake-up"), runs the stored account switch at each poll, looks up the checks of each CI handoff about once a minute ("The Handoff"), and blocks until: a new head question (the oldest open one); the head again with `replay: true` and its existing deadline for a new chat (another chat id; without chat ids, a watch more than 3 min after the last one); the reminder time of a shown head (`reminder: true`, once); a question that the queue answered by `auto` or made `stale`; an important event of any flow session, or routine events that waited 30 minutes ("Grouped Updates"); a story state change (`Story 3: UserService: queued → planning`; a story that appears `queued` does not count); a flow state change (`FLOW stopping → stopped`; `FLOW opened again: ...` for a `done` flow in which a new runner started); the state `done` (it returns at once, with the last news, one `FLOW done` line and no `next:` line: "The Done State"); a new flow decision line `by auto` with the reason `decide = 0` (a worker did not ask the implement question: the update line `⏩ <text> (decide = 0)`, once for each line, counted in the flow cursor) or with `trivial: true` (the conductor logged a trivial prompt of a design session or of a story plan session that a decision model answered: `⏩ <question> → <answer> (trivial: <why>)`, counted in the same cursor); a switch of the chat account (`switches`: the `ACCOUNT CHANGED` block; its first report gives the open head again with `REPLAY`); a new flow decision line of a restore from the state mirror or of `flow rebuild` (the update line `♻ <text>`, once for each line, counted in the flow cursor); a change request that is recorded, applied or refused (one update line for each, counted in the flow cursor: "Change Requests"); a `lost` session (its supervisor exited; not one that an account switch moves, or that it stopped and could not start again); a live session that no worker watched for the watch gap (3 min; the lease of the worker named in its `worker.json` counts, so a worker in `question wait` keeps its session); an active claim whose worker renewed no lease for the watch gap (`lapsed`); a handoff that needs a new worker (`needed`, "The Handoff"; news once for each need); a limit with a known reset for which the chat armed no wake-up (`wake_to_arm`, "The Wake Record"; news once for each reset); the wake time of the flow (`wake_due`); or `S` seconds (default 6900). A call that started after the wake time also takes the wake-up. Each problem is reported once per chat; a new chat hears about the open ones again. Every session's update lines continue after the chat's cursor of that session (`seen.json`), carry a tag (`[Story 3: UserService · run]`, or `[plan]` without a story) and go to `flows/<flow>/to-post.json` for the Stop hook; the flow cursor is `flows/<flow>/seen.json`. The cursors move after the report is printed. A return for the timeout keeps the routine lines back. Prints short text: the flow line (kind, stage, the epic title, the flow state when it is not `active`, stories done and active, open questions), the `FLOW` line, the `ACCOUNT CHANGED` block (the two accounts, the stage and the stories; for each session its outcome, the step of the user and the `resume` command), the update lines, the story change lines, `⏱` (a question that `decide = 0` answered shows as `⏩ <question> → <answer> (decide = 0)` instead), `LOST`, `NO WORKER`, `QUIET WORKER`, `WORKER NEEDED <label> (<stage>): <why>` lines (each of the four names `flow recover --flow ID`), `WAKE` (the wake time came: it names `flow wake --flow ID --fire`), `LIMIT` (the exact `flow wake --flow ID --at TIME` command; it stays in each report until the chat runs it) or, for a reset more than 6 h away, `LONG LIMIT` (ask the user first, then the same command), then the question (`QUESTION <qid> (from <worker>, <story>, <kind>)` with the marks `REPLAY`, `REPOST` and `NOT SHOWN`, its timer, the `show:` and `notify:` lines, the `reply:` command (`question answer --reply`), the `answer:` and `more time:` commands, details) and `NO NEWS` on a timeout. The text ends with the `next:` line and then the plain-text form of the question between two marker lines, so the form is the last block. `REPOST` is the reminder of a shown head with no reply: once, at its reminder time, or, for a policy key with no reminder, when a third of its wait is left (a built-in default; a question with no timer has none). `NOT SHOWN` marks a head that an earlier `flow next` gave to the chat, but that has no `shown` time: show it, then run `question shown`. The flow line names `waiting for you: <qid> (worker <label>)` for each waiting worker ("`flow status`"), also on `NO NEWS`. An update line of a waiting story or session adds ` · waiting for you: <qid>` to its tag. `--json` prints `state`, `flow_state`, `epic`, `steps` (the `title` of each story), `updates`, `question`, `closed`, `steps_changed`, `switches`, `lost`, `unwatched`, `lapsed`, `needed` (`worker`, `stage`, `step`, `story`, `why`, `mark`), `wake_due` (`at_iso`, `reset_iso`), `wake_to_arm` (`at`, `at_iso`, `reset`, `reset_iso`, `tool`, `long`), `stories`, `open_questions`, `waiting_for_you` and `heartbeat`. |
| `flow recover --flow ID [--json]` | What continues the flow after a kill; it reads the state and changes nothing. Each story, and the flow itself, gets one item with one `action`, or none: `finish-op` (a kill stopped an operation: the same command again), `watch` (a live session that no worker watches), `resume` (a lost or failed session), `blocked` (the user must do a step first: `why` is the `exact resume lost: <reason>` text, or names a journal that cannot be read or a session that the user stopped, `user_step` the step), `continue` (the worker lives: send it the command of the next stage) or `new-worker` (start a worker with a new label and the brief). After an account switch the chat gets one more `finish-op` (`flow next --flow ID --timeout 0`) while a session must still move or the `account-switch` journal is open; the part of such a session gets no item of its own. A session that cannot move gives `blocked`, and one that did not start again gives `resume` with the reason. A `flow wake` that a kill stopped gives the chat one `finish-op` (`flow wake --flow ID --at TIME`); the work of the flow goes on beside it. Each lost decision model (kind `decide`) gives the chat one `resume` item (`AP resume <session>`); one that ended gives none. A decision model is no session of a story part. A worker that renewed no lease since the switch and runs no command (`worker_silent`) gets `continue` under its own label, in place of `watch` and `new-worker`. A part whose claim has a handoff gets no `watch`, no `question wait` and, for a CI wait, no `merge` while the driver waits; when the handoff is due, its item goes to a new worker under the same label, counts no restart and has `handoff` (the record and `due`), and its brief has the lines `handoff` and `next` ("The Handoff"). The first that fits counts, in this order: an open journal, a live session, a lost or stopped session, the next stage. A merged story, a published pull request and an accepted draft or epic give the stage after it. A `failed` or `stopped` run of a simple flow that is published already ends the flow: it gets no `resume`. Prints short text; `--json` prints `items` (`action`, `step`, `story`, `stage`, `why`, `command`, `folder`, `session`, `worker`, `worker_lives`, `worker_silent`, `replaces`, `restarts`, `brief`), `notes` (lost workers with no work left) and `why` (why there is no item: the flow is stopped, done or finished, nothing is lost, or its conductor owns it). A complex flow that its conductor owns (`conductrec.owns`: `driver_steps = on`, a record that is not `done` or `stopped`) gets no item for its parts, only `why`; a `refused` record names `conductor.log` and `AP flow conduct`. The `brief` has `stage`, `story`, `session`, `draft` (the last draft round of an epic), `open_questions`, `done` (`plan`, `pr`, `accepted_design`, `merged`) and the same as one `text`. The brief of a story worker also has `agent_type` (`autopilot:story-worker`) and the line `agent type`: the chat starts the worker as that agent ("The Story Worker Agent" in `orchestrator.md`). A `stopping` flow gives only `watch` items. |
| `flow list [--repo PATH] [--active]` | The flows of a repository, from the main checkout or any linked worktree (the common Git folder, `git_dir` in `flow.json`), newest first; outside a repository every flow. Each: `flow`, `kind`, `stage`, `state`, `task`, `repo`, `owner`, `created_iso`, `active` and `why_active` (active claims, open questions, live sessions, stories left in `queued`, `planning`, `running` or `merging`; a `done` flow is never active), `watched`, `between_watches`, `open_questions`, `head`, `stories`, `sessions` and `next` (`flow next --flow ID`). `--active` lists only the active ones. |
| `flow publish-choice --flow ID [--mode pr\|push\|off] [--draft]` | Record what the user chose in the chat for the publish of a single run (`flow.json` key `publish_choice`, default mode `pr`). `publish` of a run of this flow without a story uses it when it has no `--mode`, and adds `--draft` from it. A story publish ignores it. A new choice replaces the old one. |
| `flow claim --flow ID --worker LABEL --stage triage\|design\|design-review\|plan\|explain\|decide\|run\|publish\|merge\|report [--step N]` | Record a worker before any runner starts: worker, stage, step, claim time and `restarts`. An active claim of another worker for the same step belongs to a lost worker when it has the same stage or its lease lapsed: it becomes `lost` (`replaced`) and the restart count of this stage and step goes up by one. The same worker claiming the same stage and step only renews its claim; a released claim is no lost worker. A new claim ends each handoff of the step: the record of its own claim goes, and another claim with one becomes `released` (also in `replaced`) and counts no restart. Give a restarted worker a new label (for example `story-3-r1`). Refuses a step that the design does not have. |
| `flow release --flow ID --worker LABEL` | End the claim of a worker (`released`). |
| `flow handoff --flow ID --worker LABEL (--session SID \| --question QID \| --ci URL) --next T` | A worker ends and the driver waits in its place ("The Handoff"). It stores the record on the active claim of the worker: `session` (with `seen`: the newest session and its last event), `question` or `ci` (the URL of a pull or merge request), `next` (one line, at most 500 characters), `stage`, `step`, `branch`, `folder` and `t`. Refused: a worker with no active claim, a `stopped` or `done` flow, a session of another story, a question that holds a session prompt (the error names `--session`), a `--ci` value that is not the URL of one request (no user, password or query), that names no GitHub or GitLab host, or whose `gh` or `glab` is not installed, and the claim `driver` of the conductor (`--worker driver`). Prints `handoff`, `due` (why a worker is needed already, else `null`) and `then`. |
| `flow wake --flow ID --at TIME [--reason T]` | Record the time at which the chat of a limited flow must wake ("The Wake Record"). `TIME` is the limit reset plus 2 minutes, as epoch seconds or ISO text (a time with no zone is local time). The command is journaled. The same time again changes nothing (`changed: false`); a record that the watchdog armed with this time becomes the chat's (`by: chat`). Another time replaces the record. It writes one decision of kind `wake` for each armed wake-up and starts the watchdog when none runs. A `stopping`, `stopped` or `done` flow is refused. Prints `changed`, `pending`, `at`, `at_iso` (local time with its zone), `reset`, `reason`, `cli` and `session`. The command arms no wake tool of the host: the chat does that. |
| `flow wake --flow ID --fire [--json]` | The wake-up came. First the account check, as at the start of `flow next` (the chat becomes the owner, its account is recorded, the stored switch runs). Then the quota probe with the `cli` and the `session` of the wake record. **Limited:** the wake-up moves to the new reset plus 2 minutes (15 min from now when the probe gives no reset time), and the output names the time for the wake tool of the host. A reset more than 6 h away adds `LONG LIMIT`. **Free, or no answer:** the record is fired, and the output is the `flow recover` plan. Each fire writes one decision of kind `wake` with `fired` and `waited_min`. A fire of a record that has fired, was cancelled or does not exist, and a fire on a `stopping`, `stopped` or `done` flow, writes nothing and prints the plan. `--json` prints `fired`, `why` (why nothing fired), `quota` (`status`, `cli`, `resets_at`, `source`, `error`), `limited` (`tool`, `at_iso`, `reset_iso`, `long`), `account_changed` and `recover`. |
| `question add --flow ID --from LABEL --question T [--option O...] [--kind question\|choice\|yesno\|draft] [--recommend N\|--recommend-text T] --reason T --decision KEY [--details-file F] [--session SID --prompt PID] [--approve-design FILE]` | A worker sends a critical question to the flow's queue (`<state>/flows/<flow>/questions/q<N>.json`); the orchestrator shows it to the user. Prints the question with `qid` (`<flow>.q<N>`), `position`, `head`, `recommended` and `never_expires`. With `--session` and `--prompt` the question is bound to that open prompt of a session of the flow: it takes the prompt's kind and options (yes/no: `yes`, `no`; draft: `accept`, `revise`, `edited`, `reject`). A bound design draft with format problems gives its `problems_file` as the details file when `--details-file` is missing; an explicit `--details-file` wins. Without them the kind is `--kind`, else `choice` with options, else `question` (free text). `choice`, `yesno` and `draft` need a recommendation; a `question` without one never expires. A draft recommends `--recommend 2 --recommend-text "revision text"` for revise; `edited` is never a recommendation. A recommendation the answer flags cannot send is an `error`. `--decision` is a policy key (its response time and reminder). The question records its `story` (`Story 3: UserService`): the story of its session, else of the sender's claim. `--approve-design FILE` makes the design-review question of a complex flow: a yes/no question that records the file's path and Git blob hash (`design_review`); a yes (by the user, the agent or `auto`) stores them as the flow's `accepted_design`, and the answer shows `accepted`. The design-review question needs the explanation of the epic as its `--details-file`: the output has a `warning` when the file is missing, not found or empty. The question is still added. A `done` flow becomes `active` again, so the question is shown. With `[timeouts] decide = 0` (also `0s`, `now`), a `--decision decide` question with a recommendation is not asked: `add` answers it at once (`state: answered`, `by: auto`, reason `decide = 0`), at any place in the queue. If a kill stops `add` after it saved the question, the next queue call answers it before it shows a head. Without a recommendation the question waits. |
| `question shown QID` | The orchestrator showed the head question to the user: its timer starts now (the `--decision` timeout and reminder; `remind_at` is stored). Only the head (the oldest open question) can be shown, one question at a time; a head that is not shown never expires while a chat watches the flow. When no chat watches it (no live `flow next`, and no watch ended in the watch gap), the conductor starts the timer of the head at each pass (`qnudge.unwatched`, `shown_by: driver`), so the flow goes on with no chat; a head with no recommendation still waits. A second `shown` keeps the deadline (`already_shown`). It returns `text`: the final plain-text form that the chat shows as the last part of its message ("Showing a Question" in `hosts.md`). `--notify` also sends one driver notification (one line of the question and the clock time of the default; `notified` holds the status of `AP notify`), also for a question shown before (a `REPOST` or a `REPLAY`). `--nudge` starts a detached timer process, with no model call, so a host with no completion notice wakes: it types the wake line `autopilot: question <qid> waits: run AP flow next --flow <id>` into the owner tab at the reminder time and at the deadline (at the deadline it first runs the queue sweep, so the recommendation is taken even when the chat is idle), or sends it with `orca agent send` to an Orca chat, or sends a desktop notification ("The Wake Targets"). One nudge runs for each question and timer (`nudges/<qid>.json` with a lock); `nudge` is `started`, `running`, `failed` (the process did not start; the form is still shown) or `none`. The nudge ends when the question is no longer open; `question extend` moves its times. |
| `question answer QID (--choice N \| --action accept\|revise\|edited\|reject \| --text T \| --reply TEXT) [--text T] [--text-file F] [--by user\|agent] [--reason T]` | Answer an open question (any position). `--reply TEXT` reads the free reply of the user: a number, an option text, or a word (a draft's `accept`, `revise: <text>`, `edited`, `reject`; `yes`, `no`; `recommended` or `default`; `wait` or `more time`, 30 minutes more through `extend`; `never` or `no auto-answer`). `--by` defaults to `user` with `--reply`, else it is required. A free-text question (kind `question`, kind `text`, or a `choice` with the `Other` option) takes any text. Any other reply is refused: the output is `{"understood": false, "reason": ..., "text": <the form again>}` and the exit code is 2. An answer `--by agent` to a critical question (`triage`, `design`, `decide`, `limit`, `recovery`) that was never shown still goes through, but the output has a `warning`, and a decision-log line (kind `note`) keeps the `--reason`. `--action revise` takes the revision text in `--text`. A `choice` by its number keeps the `--text` that comes with it (`Revise the plan`: what must change). A session question goes to its prompt through the same rules as `answer` (`sent: true`); when the session waits on another prompt or none, the question becomes `stale` and nothing is sent. When the session is lost, the question keeps the answer until the resumed runner asks again (`state: open`, `sent: false`, `kept_answer`; see "The Question of a Lost Session"). Answers of questions without a session are logged in the flow's `decisions.jsonl`; the supervisor logs the others when it sends them (with `qid`). The answer goes through its journal `flows/<flow>/ops/answer-<qid>.json`: after a kill, the next queue call (`question answer`, `list`, `poll`, the deadline sweep) delivers the stored answer, and the first answer wins. The same command again reports the answer and sends nothing; another answer to an answered question is an error. |
| `question wait QID [--timeout S] [--worker LABEL]` | The worker waits for the answer: returns at `answered`, `stale` or `cancelled` (`flow stop`), or `open` after `S` seconds (default 540, below the 10-minute command limit of Claude Code). |
| `--worker LABEL` (worker lease) | `question wait`, `design check` (with `--flow ID`), `design start`, `design step`, `design worktree`, `design merge`, `design publish`, `publish` and `backlog add` take the label of the flow worker that runs them. The command renews that worker's lease (`flows/<flow>/leases/<label>.json`: `pid`, `t`, `command`, `holding`) when it starts, every 30 s while it runs (a long wait, push or merge) and when it ends, so `flow next` never reports an active worker as `lapsed`. `flow claim` and `question add --from LABEL` renew the lease too. A label without a flow is an `error`. |
| `question extend QID (--by 30m \| --never)` | More time from now (a question that is not shown yet gets this time when it is shown), or no auto-answer. `extend SESSION` on a prompt that this question holds does the same. |
| `question list --flow ID` | Every question of the flow, oldest first, with `head` and `open`, `open_block` (the short "Open question" block of the head: question, numbered options, recommendation, clock time of the default; the chat ends every reply with it while a head is open) and `default_in_s` for each question (seconds until the recommendation is taken; null when it never is). Every queue call first checks the queue: an open session question whose prompt is gone becomes `stale`, a kept answer whose prompt is open again is sent, and a shown head past its deadline takes its recommendation (`by auto`, `waited_min` since `shown`, logged). |
| `probe host-lifetime [--report] [--stop]` | A check of what survives the end of a chat. It is a check only: no other command reads its result and it blocks no code. Without a flag it starts three dummy processes that write a heartbeat every 10 s for up to 24 h: `inherited` (detached start, host variables kept), `clean` (detached start, clean environment) and `job` (the user job, started as the supervisor is). It writes `<state>/probes/host-lifetime.json` and prints the three pids and the next step. End the chat (for example in Orca: switch the profile), then `--report` prints, per dummy: `method`, `pid`, `alive`, seconds since the last beat, the `host_vars` the dummy saw and `survived` (the pid is alive, its command line still names the probe, and its beat is fresh). A pid that belongs to another program shows `pid reused`, and an unreadable command line shows `identity unknown`: neither is signalled. The report also says whether the chat is the same chat (`same_chat`). `--stop` ends the dummies and releases the job. |
| `account [--json]` | Print the account of this environment: `claude_config_dir`, `codex_home`, `orca_profile` (each a path or `default`), `account_id` (a short hash of the Claude account, or `unknown`) and the `label` (the Orca profile id, else `claude_config_dir`). It reads only `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and the account uuid of the Claude folder; the output holds no token, key, email or other value of the environment. `--json` is accepted: the output is always JSON. See "The Account Record" below and `limits.md`. |
| `quota-probe [--cli claude\|codex] [--session ID]` | Is the account of this environment `free`, or `limited` until a reset time? Three steps in order, and a step with no answer goes on to the next: (1) the newest open limit episode of a session with the same account (`--session` reads that session only; an episode with no `account` or no reset time gives no answer): a future reset gives `limited`, a past one `free`, no process starts; (2) the CLI's own rate-limit record on disk, no call and no process (Claude: `rate_limit_info` in the transcripts; Codex: `rate_limits` of the `token_count` events in the rollouts); (3) Claude only: one cheap `claude -p` call (smallest model, low effort, no tools, no saved session, no MCP server, no hook, a fixed prompt, a timeout), at most once in 10 minutes for one account (cache: `<state>/quota/<key>.json`; a cached `free` can hide a limit younger than 10 minutes that has no episode and no disk record). `--cli` defaults to the executor of the repository config, else `claude`. Prints `ok`, `status` (`free` or `limited`), `resets_at`, `resets`, `resets_in_s`, `source` (`limit-episode`, `disk-record` or `model-call`), `model_call`, `account` (the record and its `label`), `cli`, `notes` (why a step gave no answer, never a raw reply) and, for step 3, `cached` and `checked_at`. With no answer (also Codex after steps 1 and 2): `ok` false, `error`, exit code 1. It never raises and never reads a credential file. |
| `_supervise SDIR [--env-file F] [--launch-method M] [--launch-label L]` | Hidden: the supervisor process, started by `plan`, `plan-review`, `design create`, `design review`, `run`, `resume` and a decision model (`decide.start`); never call it by hand. `--env-file` is the clean environment of a service-manager start: the supervisor loads and deletes the file and starts itself again with it (`os.execve`, same pid; POSIX only). A start whose file is gone ends the manager job and exits 0 without a run. `--launch-method` (`launchd`, `launchctl-submit`, `systemd-run`, `job-breakaway`, `popen`) and `--launch-label` say how the launcher started it; the supervisor records them in `session.json` under `launch` with `host_vars` and `kept_account_vars`. The start result of `plan`, `plan-review`, `run` and `resume` has the same method as `launch_method`. |
| `layout [--create]` | The docs layout: `folders` (`designs` = `docs/designs`, `designs_completed` = `docs/designs/completed`, `plans` = the effective `plans_dir`, `completed`, `backlog` = `docs/backlog`, `architecture`; `designs_completed` and `architecture` are `optional`: never `missing`), `files` (`CLAUDE.md`, `AGENTS.md`, the backlog `README.md`), `context_files` (`CLAUDE.md`, `AGENTS.md`, `docs/architecture/*.md` that exist), `missing` and `problems` (a plans folder that holds `docs/designs`). `--create` makes the missing folders (`.gitkeep` in empty ones) and a backlog `README.md` navigation skeleton, and lists them in `created`. It never makes an optional folder and never makes the designs folder inside the plans folder. |
| `backlog add --title T --slug S --worth yes\|no\|later --priority P1\|P2\|P3 --finding-key K [--where path:line] --evidence-file F --criterion TEXT... [--related TEXT] [--flow ID] [--step ID]` | Write one item `docs/backlog/<YYYYMMDD>-<slug>.md` (no commit): front matter (`worth`, `added`, optional `where`, `finding_key`, `priority`), the title, `## Evidence` (the file F), `## Acceptance criteria` (one checkbox per `--criterion`), `## Related work`. Adds a link line under the heading of its `worth` in `docs/backlog/README.md` (makes the heading or the file when missing, keeps all other text, never adds a second line for a file). An item with the same `finding_key` in this checkout, or in the flow with `--flow`, is returned (`created: false`) and nothing is written. With `--flow` the check and the write hold the flow lock, and the flow record (`flows/<flow>/backlog.json`) keeps the full item, its step and `state` (`pending`, `written`, `merged`); in the base checkout of the flow (`repo` in `flow.json`) an item is refused when the epic or run worktree exists (the error names it), and before that it waits in `flows/<flow>/backlog/` (`pending: true`, no README change), except in a SIMPLE flow that already runs in that checkout (`backlog.md`); when the step of the first copy failed, was queued again or lost its file, the stored item is written here (`recovered: true`) and the record moves to this step. In a step worktree of a complex flow (`--step`, or the worktree or branch of a step in `flow.json`) the README stays as it is (`readme: skipped ...`): `design merge` updates it. In the epic worktree the README stays too: `design publish` updates it. A bad `worth` or `priority`, an empty field or a file name that another item uses is an `error`. |
| `backlog list [--flow ID]` | The items of `docs/backlog` (`yes`, then `later`, then `no`; oldest first), or of the flow record with `--flow` (with `exists`: the file is still in its worktree, or in the flow folder while it is `pending`). |
| `decide start --flow ID --event KIND --text-file F [--story N] [--session SID] [--prompt P] [--file PATH] [--pr URL] [--timeout S]` | Debug: start a decision model for one event of the flow (`decide.start`, Story 10). The event text comes from the file and goes into the job file and `event.txt` only. The start is routed like a flow start ("Routing of a Decision Model"): a repository with a router calls agrouter, and a failed call starts the host default and sends one `⚠` line. Prints one JSON line: `decision` (the id `<flow>.d<N>`), `session`, `state`, `outcome`, `problem` and `driver_question` (a start can settle at once, for example `no-cli`). A quiet flow (stopping, stopped or done) gets no model: `decision` null and a `note`. A wrong event kind, a missing subject key or a file that cannot be read gives one JSON error line and exit code 1. |
| `decide wait ID [--timeout S]` | Debug: call `decide.advance` about every 2 s until the decision is `settled` or the time ends (default 240 s). Prints the record with the `session` of the newest start and `timed_out`. A `lost` record holds the `fix` (`AP resume <session>`). |
| `decide show ID` | Debug: print the record of the decision (`decisions/<id>/decision.json`) with the `session` of its newest start. It changes nothing. |
| `change add --flow ID [--step N] (--text T \| --text-file F)` | Ask for a change of a story, or with no `--step` of each story that is not merged (Story 13, the key `driver_steps = on`). A simple flow has one story with the id `simple`: each change is for it, with or without `--step simple`. It appends the first line of the change to `flows/<flow>/changes.jsonl`; the conductor applies it at the next safe point. Prints one JSON line with no text: `change` (the id `<flow>.c<N>`), `id`, `flow`, `story`, `target` (`story` or `flow`), `state`, `task`, `reason`, `t` and `stories`. A merged story gives `state: refused` with the reason `story-merged` (also a simple flow that is done), and a flow that is stopping, stopped or done gives `flow-stopping` (exit code 0). One JSON error line, exit code 1 and no write for: the key off (the error names "Mid-Run Requests" in `control.md`), a flow with no kind yet or with no conductor at work, an unknown story (`unknown-story`), an empty text, a text over 4000 characters, a text with a secret or the name of a secret key, and a file that cannot be read. |
| `change list --flow ID` | The changes of the flow, oldest first, as `change add` prints them (no text). `state` is `recorded`, `applying`, `applied` or `refused`; `stories` has the state, the task and the reason of each target story. |
| `change show ID` | One change `<flow>.c<N>` with its `text`. It changes nothing. |
| `plan-review PLAN [--flow ID] [--max-restarts N] [-- CLI ARGS]` | Start the runner's review of an existing plan file (`--plan-review PLAN`): no planner questions, no drafts, no branch. Relayed like a `plan` session. New work passes the gate first (see "The Gate for New Work"). Refuses to start when the runner has no plan review. |
| `run --plan PATH [--new-worktree] [--worktree-path DIR] [--branch NAME] [--flow ID] [--step N] [--max-restarts N] [-- CLI ARGS]` | Start plan execution; new work passes the gate first (see "The Gate for New Work"). Default 5 restarts. Reuse the flow id of the plan and of earlier runs. `--new-worktree` makes `<parent>/workspaces/<repo>/<Summary>` (the plan title, else the branch with a capital first letter) with `git worktree add` or reuses the branch's existing worktree, copies and commits an uncommitted plan and repository configs there, and runs inside it. With `--flow`, every file changed, created or deleted since the flow started (its first session keeps a `baseline` of the files that had changes before) moves too: it is committed there in one "add plan and flow changes" commit, and this checkout gets it back as in HEAD. A file that had changes before the flow is copied but kept here. No move or commit takes `.ralphex/progress/` or `.ralphex/worktrees/`, also with no `.ralphex/.gitignore`. The same commit holds the `pending` backlog items of the flow with their README lines, and `flow.json` records the worktree as `run` (`path`, `branch`, `base`). The run session logs both lists as autopilot decisions; the session keeps `source_repo`, so this folder's chat, `list` and the hooks still find it. A runner `--worktree` flag is turned into `--new-worktree`. Refuses a place `place` marks unusable. `--branch` names the run branch (the runner's `--branch`). Refuses a plan that git ignores: the plans folder must not be in `.gitignore`, because the run commits the plan. `--step N` (with `--flow`) runs a story of the design: start it in the story worktree (`design worktree`), with a story in `planning` or `running`; it refuses `--new-worktree`. The session keeps `step` and `design`, and the story becomes `running` with its `session` and `plan`; the output adds `step`. A story run is a journaled operation (`run-step`: `flows/<flow>/ops/run-step-<sid>.json`; steps `reserve`, `launch`, `mark-running`). After a stop, run the same command again: it starts one runner with the reserved session id and records `running` once (`resumed: true`). When the stopped or failed launch made no session (no `session.json`), another plan or other runner flags replace its journal. A launch that is refused and makes no session leaves no journal. After the journal is gone, the same command reports the active session that it started (`op_id` in `session.json`). `--new-worktree` is a journaled operation too (`new-worktree`, see Kill Safety). After a stop, run the same command again: it continues also when the plan has already left this checkout (`resumed: true`). A moved file that changed after its copy stays in this checkout, and the output names it in `restore_problems`. Another `--branch` or `--worktree-path` is an `error` while the first run is unfinished. A child `git worktree add` of the stopped run that still runs is waited for, up to 300 s; after that the command is an `error`: run it again when that pid has ended. |
| `next SESSION [--timeout S] [--catch-up] [--json] [--worker LABEL]` | The chat's watch call. `--catch-up` (reattach) also returns an open prompt an earlier watch reported. Blocks until a prompt the chat has not seen, a notable event, the end, or `S` seconds (default 6900, under the 2 h background limit). Continues after the last reported event on its own. Prints short text (see "The `next` Report"); `--json` prints the `wait` report. The owner chat, and a worker with an active claim, run the stored account switch at each poll; only the chat of a session with no flow also records its account, once at the start. While a switch moves the session, nothing of it is reported (status `switching` at the timeout). After the move it prints `ACCOUNT CHANGED` and the `next` command of the new session (`account_changed` in `--json`). With `--worker LABEL` a flow worker watches its session: it holds the worker lease (`worker.json`), not the chat's watcher lease, keeps the session's owner and tab, continues after its own cursor (`worker-seen.json`), writes no `to-post.json` (the chat gets the update lines through `flow next`) and renews the worker's flow lease while it waits. A routine event does not end the wait of a worker and is not in its report ("Grouped Updates"). A prompt of a queue session shows its safety answer time (`safety answer at HH:MM`, which `question add` replaces) and a `relay:` line with the `question add` command. While a queue question holds the prompt, it shows `in the question queue` and no time; with `runtime = never` it shows `no timer of its own`. A prompt with no safe answer at its deadline and no queue question shows `still needs input` in place of a time; the supervisor then reads no queue for it, and only a later `recommend` answers it. A prompt that a queue question holds never shows it. |
| `wait SESSION [--since SEQ] [--timeout S] [--any] [--worker LABEL]` | The full JSON report, for diagnosis and tests. Blocks like `next` or until `S` seconds pass (default 240). `--any` also returns on phase changes. `--worker` as for `next`; with `--any` it gets the routine events too. |
| `answer SESSION ... [--prompt ID] [--text-file F] [--by user\|agent] [--reason TEXT]` | Answer the prompt the session waits on (see below). `--prompt` names the id of the prompt the answer is for: another open prompt refuses it, and the `answer:` line of `next` carries it. After a response time answered a prompt of the session (`auto_closed` in `state.json`), `answer`, `recommend` and `extend` need `--prompt`, so a late reply never answers the next prompt. `--text-file` reads the text from a file, so `$`, quotes and backticks reach the runner unchanged. A missing or unreadable file gives one JSON `error` line with the path and exit code 1, and sends nothing; `recommend` and `question answer` do the same. |
| `recommend SESSION <answer flags> --reason TEXT [--prompt ID]` | Register the answer to send when nobody replies before the prompt's deadline (policy in `response-times.md`). |
| `extend SESSION (--by 30m \| --never) [--prompt ID]` | More time for the open prompt, or no auto-answer for it. On a prompt that a queue question holds, it moves the timer of that question (as `question extend`), and it refuses when that question is already answered. |
| `ask-timer start\|wait\|cancel\|extend --id ID [--decision KEY] [--seconds 1h] [--max S] [--by 30m] [--never] [--text T] [--nudge]` | Timers for agent-level questions; `wait` returns `reminder`, `pending` (chunk over), `expired`, `cancelled` or `never`. `start --text` stores the full form that the chat showed; the `reminder` result returns it as `text`, so the chat shows the whole form again ("Reminders of runner prompts" in `hosts.md`). The `reminder` event of `next` for a standalone runner prompt carries its form as `text` the same way, and the `next` text prints it after a reminder line. `start --nudge` (a host with no completion notice) starts a detached process, with no model call, that types `autopilot: timer <id> reminder\|expired: run AP ask-timer wait --id <id>` into the tab of the chat at the reminder time and at the deadline, or sends a desktop notification without a tab; `nudge` in the result is `started`, `running` or `failed`. |
| `notify --text T [--title T]` | `AP notify` sends one desktop notification (`osascript` on macOS, `notify-send` on Linux). Prints `{"sent": true\|false, "status": "sent\|no-tool\|failed"}`. The exit code is 0 when sent and 1 when not (`no-tool`: no `osascript`, no `notify-send`, or Windows; `failed`: the command exited with a non-zero code or could not start), so the chat knows to use the push tool of its host. The title and the text go to the tool as data, never as script source. Use it for each shown question that is not in the queue, and for each reminder of a runner prompt. |
| `policy` | Effective response-time policy after the config file and `AUTOPILOT_TIMEOUTS`. A `decide` timeout of 0 (`0`, `0s`, `now`) means: do not ask the implement question. `report` lists such a decision in `without_user`, not in `timeouts`. |
| `log (SESSION \| --flow ID) --kind decision\|recovery\|fix\|note --text TEXT [--reason TEXT] [--by user\|agent\|auto] [--question TEXT] [--waited MIN]` | Append an agent decision to the session's `decisions.jsonl`, or with `--flow` to the flow's (`flows/<flow>/decisions.jsonl`: flow-level decisions such as the triage, the epic and the story order; the flow needs `flow.json`). `--by auto` marks a choice taken on a timeout without a reply; add the question and the minutes waited. It also marks a `decide = 0` decision: give the exact `--reason "decide = 0"` and no `--waited` (`flow next` and `report` match this text). |
| `timer SECONDS` | Sleep, for timing agent-level questions. |
| `stop SESSION --after-task \| --cancel [--by user\|agent] [--reason TEXT]` | Stop once the current task is done and committed (in a review phase: when the review round ends), or cancel that. Ticked boxes alone do not end a task: the stop waits for the task's commit, or for the runner's next section header. Events `stop-queued`, `stop-cancelled`, then `stopped` with `after`. When the runner stops with every box of a task ticked in the working copy but not in the plan at `HEAD`, `stopped` also has `uncommitted: true`, `files` (the changed files) and `tasks`, and its line says to commit or discard the changes before `resume`. |
| `resume SESSION [--by watchdog]` | Start a stopped, failed or lost session again, a run or a plan: the same runner arguments and response times (no new choice), the same folder and flow. The arguments and the configs of now give the executor and its command (see "The Session Resume"). The runner continues from the first open task. A session that still runs is an `error`: stop it first. It stops the runner that a lost supervisor left behind first (see "Children That Outlive a Kill"). For a run it refuses (an error that starts with `exact resume lost:` and names the task, the files and the directory) while a task has all boxes ticked in the working copy of the plan but not committed, because the runner skips a ticked task: commit the changes, or discard only the listed files, then run `resume` again. The two commands of the error leave out files that had changes before the flow and untracked repository configs; the error names them. A refused `resume` starts nothing; the log of the old session gets each `exact resume lost:` line once. It checks the ticked work again after it stops the old runner. A folder that is gone is refused the same way. A launch that is refused (another live session for the target) leaves no journal. After the new session starts, a lost old session gets the status `stopped`, so no later `resume` of it restores its state. Returns the new session. Its `session.json` has `restore_from`, the session that it resumes: the supervisor takes the state of a lost one over. An open queue question of a lost session moves to the new one with the same `qid`, timer and shown state (`rebound` lists them; see "The Question of a Lost Session"). It is a journaled operation (`resume`: `sessions/<old id>/ops/resume.json`; steps `stop-orphan`, `carry`, `launch`, `rebind`, `record-step`). After a stop, run the same command again: it starts one runner (`resumed: true`). A second `resume` of a session reports the active or finished (`done`) session that resumed it already, also through a resume of that resume and through every branch of resumes (an active one comes before a finished one); when there is neither and the newest one is lost, it is an `error` that names it. When the flow lock is busy at `record-step`, the output has `step_error`, the journal stays and the same command records the story; a story that has a newer session by then keeps it. The new session keeps the extra metadata of the old one (`step`, `design`, `context` and other v2 keys; not the worktree that the first start made), and a story records the new session (`step` in the output). A story run (also `run --step`) holds `git.lock` while it starts, so it waits for a running `design merge`; a `done` story starts no run. A decision model (kind `decide`) keeps the argv, `executor` and `runner_command` of the old `session.json`; a missing program is an `error`, and no ralphex runner replaces it. Its resume does no check of ticked work and no `record-step`, and its orphan check takes the job file as the target. `--by watchdog` is for the watchdog only ("The Watchdog"): the command does not wait for another `resume` of the session, the new session has `restart_by: watchdog` in its `session.json`, and a busy lock, a child that still runs or a `step_error` gives exit code 75 (`busy` or `step_error` in the output): try again later. |
| `wait SESSION --catch-up` | JSON form of `next --catch-up`. Start after the last event any wait reported (`seen.json`), reading the full timeline (`events.jsonl`) when it is older than the last 40 events. Every wait holds the run's watcher lease (`watcher.json`, with the chat id); a newer wait takes it over and the older returns `{"superseded": true}`. |
| `watch-status [SESSION]` | Per run: `alive`, `status` (`lost` when the supervisor died), `watched`, `owner`, `seen`, `seq`, `unseen_updates`, `reported`, `step`, `worker` and `worker_watched` (a live worker lease), `flow_watch`, `last_write`, `limit`, the four fields of a lost session ("The `wait` Report") and, for a resumed session, `resumed_from` (the old `session` and its `last_write`). For a session of a flow with `flow.json` (`flow_watch: true`) only the flow watcher lease of `flow next` counts as `watched` (a worker lease never does), and `owner` is the flow's owner. Without SESSION: the repository's live runs, its ended, unreported ones, and its lost ones that need a resume. |
| `mark-reported (SESSION \| --flow ID)` | The final report was posted: the hooks and the chat wake cron stop asking for it. `--flow` marks every session of the flow, also of a run with no `flow.json`, and writes the time (`reported`) in `flow.json`, also for a flow with no session. |
| `hook prompt\|stop\|session-start` | Plugin hook entry (stdin: hook input JSON). See `control.md`. The hooks also look up the flows of the checkout (`flow list`, any worktree of the repository): a flow that still runs, has unseen session updates or a lost session, and that no `flow next` watches, is described once (its sessions are not described one by one). A `done` flow is not described. Each lost session that needs a resume is named with its last write, its open limit and the command that continues it: `resume SESSION`, in a flow `flow recover --flow ID`. A live session that resumed another one names it. The Stop hook blocks the flow owner's turn with `start flow next --flow ID in the background`, and checks the update lines of `flow next` (`flows/<flow>/to-post.json`) as it checks those of `next`. A new chat finds a flow in triage or design before any runner session exists. On `session-start` and `prompt` (never `stop`) the hook also records the account of the chat for each flow and each session with no flow that the chat owns, in any repository (`chat_account`, "The Account Record"): a light scan of the 20 newest flows and the 40 newest sessions, a write only when the record changed, and an error gives no output. When that account changed, the hook adds an `ACCOUNT CHANGED` line with the command that moves the work, until `flow next` (or `next` of a session with no flow) reports the switch. For work of another chat that no chat watches, it only compares the account and offers that command. The hook moves nothing. |
| (supervisor) | Records the owner's terminal tab (`tab` in `session.json`). Unwatched for 10 min with news (for a flow session no routine event is news), it sends the wake line to the chat ("The Wake Targets"), every 20 min; after the end it lingers up to 6 h until reported. A session of a `done` flow sends no line and does not linger. Event `wake` (`how`, `why`). For a session of a flow with `flow.json` only the flow watcher lease counts, the targets are the flow's (`flow.json`, which `flow next` updates for a new chat), the line is `autopilot: reattach to flow <flow> (<why> in run <session>): run flow next --flow <flow>, then post the missed updates`, and one wake line serves all sessions of the flow (`flows/<flow>/woke.json`, every 20 min); the event adds `flow`. After an idle line of the watchdog, it sends none for an ended run ("The Idle Wake-up"). |
| `report [SESSION] [--flow ID]` | Every session of a flow (with executor, `models_used` call counts, `steps`: each step's section, model and `how`, and `router_log`: every selection in agrouter's log during the session, matched to its step by time, the report's only source for models and efforts), the merged decision log, `timeouts` (every choice taken without a reply: question, chosen, `waited_min`, `recommended` false when the driver fell back to the first option or a blind accept, reason; `decide = 0` decisions are not timeouts), `without_user` (every decision the user did not make: by `auto`, `agent`, `autopilot`, `agrouter` or `ralphex`, notes, account switches and wake-ups left out), `waits` (the waits for a usage limit, one for each armed wake-up of the flow: `reason`, `armed`, `fired`, `waited_min`; `fired` and `waited_min` are null for one that did not fire; a wake time that the chat armed again after the watchdog is one wait, from the first arm), `switches` (each account switch once: `switch`, `t`, `old`, `new`, `stage`, `story`, and the newest outcome of each session), `decision_starts` (one row for each start of a decision model, oldest first, from `decideroute.start_rows`: `time`, `decision`, `event`, `story`, `session`, `host`, `model`, `effort`, `source` (`agrouter`, `default` or `rule`), `reason`, `reused`; a `model` or `effort` that agrouter did not choose is the text `host default`; empty with no decision), and the branch's commits and diffstat: input for the final report. |
| `stop SESSION` | Interrupt the CLI gracefully, then kill its process tree. It signals a recorded pid only when its start token is still the recorded one. A lost session gets the status `stopped`: no `resume` restores its state, and its open question becomes stale. It holds `move.lock` of the session, so neither the watchdog nor an account switch resumes a session that the user stops; it waits up to 15 minutes while one of them holds that lock, and a move that does not end in time is an error. When one of them moved the session, or a batch of change requests resumed it (`restart_by: changes` in `session.json`), it stops the newest one: `session` in the output names it, and the status `stop queued` says that its supervisor has not registered yet. |
| `watchdog status` | The watchdog of this state folder. It reads only: `running`, `pid`, `started`, `last_check`, `last_work`, `sessions` (each session that the last check did not leave alone: `action` and `reason`; also each conductor under the key `conductor <flow>`: `restarted`, `retry`, `refused`, `error`, or `skip` while it is live), `job` (`python`, `driver`, `version`, `method` = `launchd`, `systemd`, `schtasks` or `detached`, and `refused`: why there is no job), `start_error` (the last start that failed; null after a start that worked), `state_root` and `log`. See "The Watchdog". |
| `watchdog stop` | Remove the user job of the watchdog and end the watchdog: `stopped` and `pid`. The supervisors continue. The next session start, `flow start` or `flow next` can start the watchdog again; the `note` in the output says so. |
| `watchdog run [--once] [--root DIR]` | Hidden: the watchdog process, started by its job or by `watchdog ensure`; never call it by hand. `--once` makes one check and ends. `--root` is the state folder. Prints `ended`: `no work`, `one check` or `another watchdog runs`. |
| `watchdog move SESSION` | Hidden: the watchdog runs it as a child; never call it by hand. One pass of the account switch that concerns the session ("The Account Switch"). Prints `switch` (null: there is none), `busy`, `sessions` and `settled`. |
| `watchdog ensure` | Hidden: a session start, `flow start` and `flow next` run it as a detached process; never call it by hand. It starts the watchdog of this plugin version or a newer one, unless one runs (`watchdog`: the method, or `it runs already`). It tries a second time with no job when the first start gives no watchdog. |
| `list [--all]` | Sessions of this repository (`--all`: every repository). An entry of a plan session with a mode has the field `mode` (`review`, `design` or `design-review`); the start result of `plan-review`, `design create` and `design review` has it too. |
| `config-set FILE KEY [--section S] (--value V \| --value-stdin) [--private]` | Set one INI key, uncommenting a template line when one exists. `--private` makes the file 0600 and its directory 0700. Use `--value-stdin` for secrets. In a file inside a Git repository it refuses a secret (`api_key`, tokens, passwords, `notify_webhook_urls`, an `--api-key` argument) and every `notify_*` key, also with an empty value. Refuses a line break in the key, section or value. |
| `config-set ... --comment TEXT` | Also write full-line `# TEXT` comments right above the key (once). |
| `config-init [DEST] [--tool ralphex\|agrouter\|autopilot] [--force]` | Write the tool's full commented default config to `.ralphex/config` (runner: only `config`, not `agents/` or `prompts/`), `.agrouter/config` (router: its embedded defaults, made in a temporary config directory with no key) or `.autopilot/config` (the response times with their defaults). Keeps an existing file; `--merge` upgrades a partial (hand-written) one to the template with its current values and comments, backing up the old file in the state directory (file mode 0600, folder 0700). `--merge` refuses a repository file that holds a secret or a `notify_*` key, and names the keys only. `doctor.repo_configs` shows each file as `missing`, `partial` or `full`. |
| `install-wrapper --docs F... --doc-dirs D... [--windows] [--force]` | Install the Codex-through-router wrapper into `.ralphex/scripts/` and print the `codex_command` value. The first line of a generated wrapper holds the marker `autopilot-wrapper v2`. |
| `upgrade-wrapper` | Write an older generated Codex wrapper again with the current template. It reads the doc lists from the old wrapper, keeps the `.cmd` and `.py` pair form, and rewrites `codex_command` only when the path changes. A hand-written wrapper and a current wrapper stay untouched, and the command says so. Run it from the repository root. `doctor` reports an old wrapper in `setup_incomplete` and puts a hand-written wrapper that does not forward all arguments in `warnings`. |
| `config-show FILE` | Active INI lines with secret values shown as `<set>`, also an `--api-key` argument. `doctor` shows its effective settings the same way. |
| `plan-rev snapshot\|diff\|supersede PLAN [--by NEW]` | Revisions of a finished plan: snapshot before a change; diff against the last snapshot (with task counts, `checked_boxes_lost` and the check verdict); supersede an old plan by a re-planned one (backup kept, `git rm` when committed). See `plan-revision.md`. |
| `publish RUN_SESSION [--mode pr\|push\|off] [--base B] [--title T] [--body-file F] [--draft] [--step N]` | Push the run branch (from its worktree when it has one; never forced) and open a pull request with `gh` (GitHub) or `glab` (GitLab), or reuse an open one. The open request of the branch is looked up first on both hosts (`gh pr list --head`, `glab mr list --source-branch`; a request from a fork does not count). A lookup that fails is an `error` and opens no request. Every `gh` and `glab` request command names the repository of the pushed remote (`--repo`: the push URL of Git, with `insteadOf`, `pushurl` and `pushInsteadOf` applied and an SSH host alias resolved with the user and the port of the URL (an `ssh://` URL percent-decoded first, as Git does) (brackets of a short URL, `[addr]:path` or `[host:port]:path`, read as Git does; an IPv6 address goes back into brackets in the repository URL) by the SSH command of Git: `GIT_SSH_COMMAND`, `core.sshCommand`, `GIT_SSH`, else `ssh`), never the default repository of the tool. Messages and logs show a remote URL without user, password, token and query. The host name of that URL selects `gh` or `glab`, never the project path. Base: the branch the run started from (`start_branch`); for a run on a feature branch, the branch it was created from (reflog); the default branch when that base is not on the remote. A new request is ready when the run is `done`, or when it is `stopped` and the facts show that it finished; otherwise it is a draft, and `--draft` forces a draft. A `stopped` run is ready when the plan has no open box, every ticked task has its commit, no tracked file in the run folder is changed (untracked files do not count), and the reviews finished or were skipped. The plan is also looked up in `completed/` next to it (run folder first, then the repo). In each place the same name with the other date prefix (`YYYY-MM-DD` or `YYYYMMDD`) comes next, so an active renamed plan wins over an old archived copy. The runner reads the boxes: a box in a code block or after the last task does not count. Runners before v1.7.0-windows.6 read a plan differently: a code fence only at an indent of up to 3 spaces; a `##` line, and a `#` line after the title, ends a task also with no space after the marks; an open box whose text shows `[ ]` or `[x]` does not keep its task open. A box that these older rules or the current rules show open counts as open. `resume` uses both rule sets too when it looks for ticked tasks without a commit. A run folder that does not have the run branch checked out (the runner removes its own worktree with `use_worktree = true`) cannot be checked, so it gives a draft, as does a plan or a work tree that cannot be read. The reviews count as finished when the run has a `finalizing` section, or the runner archived the plan into `completed/` of the run folder, or `output.log` has the whole line `all phases completed successfully` after its last section header. The section and the line count only in the last attempt of the runner (after a restart, the reviews run again). They count as skipped when the runner argv holds `--tasks-only` or `-t`. A `review-skipped` event alone is not enough. A publish pushes by commit id, so a commit made during the publish stays local. A `stopped` run also gives a draft when its branch gets a new commit, or its folder checks out another branch, during these checks. A run that is `failed` or `running` is a draft. Every failed check is one reason; the reasons go in a "Draft because:" section of the pull request body (also with `--body-file`) and in the output field `draft_reasons`. That field is the decision for this run (empty when the run is ready), not the state of a reused request: `pr.draft` gives the state, and it is true only for a draft. Only a story publish marks a reused draft ready, and no publish turns a ready request into a draft. The body of an existing request is never changed. Before the push it writes the `pending` backlog items of a SIMPLE flow into the run folder, and it commits the flow's uncommitted backlog files on the run branch in one `docs(backlog): add N item(s)` commit: the files of the flow record for that folder, every backlog file in a worktree of the run, and in place only the files that were not dirty when the flow started. Returns `branch`, `folder`, `base`, `base_why`, `commits`, `uncommitted` (without the two runner folders), `backlog` (`files`, `commit`, `message`, `error` when the commit failed; null when there was nothing to commit), `pushed`, `pr` (`url`, `created`, `draft`), `draft_reasons` (mode `pr` with commits to publish), `skipped` with the reason (also the draft reasons when it opens a new draft), and logs the outcome. In a SIMPLE flow it also records the request in `flow.json` (`publish`: `pr`, `branch`, `base`, `remote`, `session`) for `flow cleanup`, and the publish of a `done` run makes the flow `done` (`flow_done`, "The Done State"). Mode is `pr` unless the user asks for `push` or `off` in the chat. The title is the plan title (`Add the user service`); `--title` only for a title the user names. A story run (`step` in its session, or `--step N`) is a story publish: the base is always the integration branch `epic/<slug>` of `flow.json` (another `--base` and `--mode push\|off` are refused), the publish fails when that branch is not on the remote (no fallback to the default branch), and an open request of the head branch is reused only when it goes into that branch (another base is an error). It goes to the remote that `design start` recorded. One publish of a story runs at a time (`publish-<step>.lock` in the flow folder), and `design merge` waits for it. A `done` story is not published again. A `--body-file` that cannot be read is an `error` before any change. The publish journal keeps `--title`, `--draft` and the text of `--body-file`: a rerun of a stopped publish without these flags uses them. Before its push, a story publish removes the stored `pr` until the pull request step ends, so a publish that fails or stops there leaves the story not mergeable. When the push URL differs from the fetch URL, the branch check needs Git 2.31 or newer (`GIT_CONFIG_COUNT`, so the URL is not in the command line of that check). It adds `step` and `published_sha` (the step branch commit that this publish pushed) and records `pr`, `published_sha`, `session`, `published_session` and `published_status` (the run status at that publish) in the story state. With no request tool for the host (no `gh` or `glab`) it records `pr_skipped: no-tool` in place of `pr`; the next push removes it. A reused draft of a story becomes ready when there is no draft reason (see above) and `--draft` is not set. A publish of a run with no story adds the reason `a newer run of the flow started: its commits are not checked` when a newer run of the simple flow exists at that time: the request is a draft. The reasons are stored in the journal at the first run of a tip, so a rerun keeps the same decision and `result_id`; a new branch tip, another run session or another end of the run decides again. A rerun looks up a stored pull request again, also after a stop at the end of the publish, and records what it finds: a replacement request, or no `pr` when none is open (then it says to publish again). A story publish that gets no pull request (another base, or the request was not created) removes the stored `pr`, so `design merge` refuses the story until a publish succeeds. The publish is a journaled operation (`publish`: `flows/<flow>/ops/publish-<sid>.json` for a story, else `sessions/<id>/ops/publish.json`; steps `backlog`, `prepare`, `push`, `record-push`, `pull-request`, `record`). After a stop, run the same command again: it continues at the first open step, and it pushes, opens a request and logs its outcome only once (`resumed: true`). When the branch tip changed after the stop (it is not the tip before or after the backlog commit), it logs what the stopped publish did and starts again. A rerun after the journal is gone (a stop after its end, before the output) logs nothing again, and it reports the open request as reused (`created: false`) and `backlog: null`. A child `gh pr create` of the stopped run that still runs is waited for, up to 300 s; after that the publish is an `error`: run it again when that pid has ended. |
| `place [--plan PLAN] [--flow ID] [--branch NAME] [--summary TEXT]` | Where the implementation run should work: `checkout` (`main checkout` or `worktree`), `branch`, `default_branch`, `dirty` (without the plan and the two runner folders), `operation`, `use_worktree`, `recommended` (`worktree`, `here` or null), `why`, and `options` (recommended first, each with `run_args` for `run`, `usable`, `reason`, `text`; the worktree option also has its `path`). `run` refuses a place that is not usable (for example a new worktree from a feature branch), unless `--force`. With `--flow`, the worktree option also lists `moves` (files changed during the flow: they go to the new worktree) and `keeps` (files with earlier changes: copied, kept here). `names`: the proposed `branch` and `path`, after the fixed convention `{type}/{slug}` (`{type}` = `feature` or `bugfix`) and the folder `<parent>/workspaces/<repo>/<plan title>`; `--branch` (a name the user asked for) wins over the convention; the options' `run_args` carry `--branch` and `--worktree-path` when they differ from the runner's defaults. |
| `skip-review SESSION [--by user\|agent] [--reason TEXT]` | Skip the run's external code review: SIGQUIT now if it runs, queued until it starts otherwise (restart without it on Windows). |
| `check-plan FILE` | Can the runner execute this file: `verdict` (`ready`, `warnings`, `redesign`), `status` (`not started`, `in progress`, `complete`), `problems`, `warnings`, the tasks with checkbox counts. Mirrors the runner's parser. A warning names the open task boxes that only one side waits for: the current runner, or a runner before v1.7.0-windows.6. See `plan-check.md`. |
| `design create --desc TEXT --flow ID [--max-restarts N] [--no-context] [-- CLI ARGS]` | Start the runner's design creation (`--design TEXT`) as a session of kind `plan` with the mode `design`. `--flow` is required. TEXT gets the context block as `plan` does (`--no-context` leaves it out). A runner with no design step is refused (v1.7.0-windows.7 and `autopilot-setup`), and so is a second active `design create` of the same TEXT. A resume of the session uses the same argv. Every step of a `design` or `design-review` session reads the model key `design_model` (the runner flag `--design-model`), then `plan_model`, then `task_model`; a plain `plan` session ignores `design_model`. `doctor` shows its source in `cli_config.phase_sources` and `config-summary` in `phases`. |
| `design review FILE --flow ID [--max-restarts N] [-- CLI ARGS]` | Start the runner's review of an existing design (epic) file (`--design-review FILE`) as a session of kind `plan` with the mode `design-review`. `--flow` is required. It reads no approval record: it runs for any existing file, also one that the user edited after a no. A runner with no design step is refused, and so is a second active review of the same file (`docs/x.md` and `./docs/x.md` are one file). |
| `design check FILE` | Can autopilot run this design (epic): `verdict` (`ready` or `redesign`), `title`, `problems` (each with a fix hint), `steps` (`id`, `title`, `depends_on`, `done_when`, `line`) and `waves` (the dependency layers; the steps of a cycle are in none). A step is a `### Story <id> — <title>` or `### Step <id> — <title>` section (id: a number with an optional letter; em dash, en dash or hyphen) with one `**Depends on:** none | <id>, <id>` line and one `**Done when:** <text>` line; the rest of the section is its scope. Problems: no steps, a duplicate id, an unknown dependency, a cycle, a missing or unreadable field per step, a heading that is almost a step heading, and a missing required part: the status table under the title, Goal, Non-goals, Today, Target architecture, Implementation steps (with a graph code block and a `**Note:**` under it), Open questions, Decision log. At most 3 steps are active (planning, running, merging) at a time. The driver writes the story table (Story, Title, Depends on, State, Plan, Branch, PR) between `<!-- autopilot:steps -->` and `<!-- /autopilot:steps -->` under the status table and never reads it back. |
| `design step N --flow ID --state queued\|planning\|running\|failed\|blocked [--reason T] [--plan P] [--session SID] [--pr URL]` | Change the state of one story of the flow's design and record the given fields; returns `step`, `from`, `state`, `blocked`, `unblocked` and `ready` (the queued steps whose dependencies are all done, while fewer than 3 steps are active). Allowed: queued → planning, failed, blocked; planning → queued, running, failed, blocked; running and merging → failed, blocked; failed → queued; blocked → queued, failed; the same state again only records the fields. `planning` needs every dependency `done` and a free slot. `done` and `merging` are refused: only `design merge` sets them. A failed or blocked step blocks every step that needs it (`blocked_by`); a retry (back to `queued`) frees the steps that nothing else blocks. A step blocked by hand stays blocked until it is queued again. |
| `design start FILE --flow ID` | Start the epic of a complex flow: run `design check` (must be `ready`), check that the file is the accepted revision (`accepted_design`: the same path and Git blob hash; no approval, or a change after it, is an `error` that asks for the design-review question), check that publishing works (a remote, and `gh` or `glab` installed and logged in for its host; every story goes through a pull request), make `epic/<slug>` (`<slug>`: the design file name without its date) from the flow's base branch in the worktree `<parent>/workspaces/<repo>/<Design-title>` (an `epic/<slug>` branch that exists, here or on the remote, and that this flow did not make is an `error`; the git config entry `branch.epic/<slug>.autopilotflow` records the flow that made it, and Git drops it with the branch, so `design worktree`, `design merge`, `design publish` and a story `publish` refuse a branch that was deleted or made again), move the changes of the flow there (below), copy the untracked configs (`.ralphex/config`, `.agrouter/config`, `.autopilot/config`, `.ralphex/scripts/`) without a commit, push the branch and queue every story. The first start takes every file that changed since the `baseline` of the flow in this checkout: it copies them (and repeats the deletions) into the worktree, writes the design with its story table, then the `pending` backlog items and the items of the design stage with their README lines, makes one commit and marks those items `merged`. Then this checkout gets the moved files back as in HEAD. A file that had changes before the flow is copied and kept. A file that changed after its copy is kept. These stay and are not copied: the configs and runner scripts above, and a file whose committed version differs between this checkout and `epic/<slug>` (unless the epic version is the working file; a `docs/backlog/README.md` that stays gets only the new item lines). No move or commit takes `.ralphex/progress/` or `.ralphex/worktrees/`, also with no `.ralphex/.gitignore`. A flow without a `baseline` commits only the design and changes nothing here. The accepted bytes go to `<flow folder>/accepted-design.md`: a later start uses them when the design file is gone or is back at its HEAD version in this checkout. For a file of another checkout (the epic worktree) it uses them only when the file differs in the story table alone, so a revision with no approval is an `error`. Returns `epic`, `worktree`, `base`, `design`, `reused`, `commit`, `pushed`, `configs`, `moved`, `removed`, `kept`, `stayed`, `steps` and `ready` (`restore_problems` when a file could not be given back); the flow log keeps the four lists; `flow.json` gets `epic` (`branch`, `slug`, `worktree`, `base`, `path`, `remote`, `host`, `title`) and stage `steps`. A second call reuses the branch, the worktree and the recorded remote. It commits and pushes only the accepted design, and it changes no other file of this checkout. It is a journaled operation (`design-start`: `flows/<flow>/ops/design-start.json`, for one accepted revision; steps `branch`, `files`, `commit`, `restore`, `push`, `record`). After a stop, run the same command again: it commits and pushes once (`resumed: true`). When another revision was accepted meanwhile, the flow log keeps what the stopped start did, and the new revision starts. |
| `design worktree N --flow ID` | Reserve a story and make its worktree: under the flow lock the story goes from `queued` to `planning` (refused when a dependency is not `done` or 3 stories are active), then the branch `{type}/<slug>-<id>-<story-title>` (`feature`, or `bugfix` when the title names a fix) is made from the current `epic/<slug>` in `<parent>/workspaces/<repo>/<Design-title>-<id>`, with the untracked configs. The git config entry `branch.<story-branch>.autopilotflow` records the flow before the branch is made. A story branch that exists is reused only when that entry names this flow, or when it has no entry and `flow.json` records the branch for this story. Any other branch is an `error` that names it: rename or delete it, then run the command again. A refused or failed create changes no branch and queues the story again. A story in `planning` gets its worktree again (`reused`). Returns `branch`, `worktree`, `base`, `forked_from` (the epic commit) and `next`. Plan and run the story in that folder. It is a journaled operation (`design-worktree`: `flows/<flow>/ops/design-worktree-<sid>.json`; steps `reserve`, `worktree`, `record`). After a stop, run the same command again: the story stays in `planning` and gets its one worktree (`resumed: true`). |
| `design merge N --flow ID` | Merge one finished story into `epic/<slug>`, one merge at a time (`git.lock` in the flow folder). It needs the story's newest run session `done`, its `pr` and `published_sha` from a publish of that session after it ended `done` (with `driver_steps = on`, a publish that found no request tool needs no `pr`: `pr_skipped`), and a published commit that `epic/<slug>` does not have yet. It stores `merging` with that commit, merges it with `--no-ff` in the integration worktree (never the local story head, which can move after the publish), adds the README links of the story's backlog items, renders the story table with the story `done`, commits the changed files (`docs(epic): story N done`, with the trailer `autopilot-merge: N`), pushes `epic/<slug>` and only then sets `done` (`merged_sha`) and queues the stories that its conflict blocked. The table and the README are built from the committed files (`HEAD`), never from the working files, and each file is replaced atomically. A design file in the integration worktree with an edit that has no commit (more than the story table) is an `error` before the merge, so a revision is never overwritten: run `design start` or restore the file. Returns `merged`, `state`, `published_sha`, `merge_commit`, `table_commit`, `pushed`, `retry`, `unblocked` and `ready`. A conflict aborts the merge and blocks the story (`conflicts`, `merged: false`) and the stories that need it; merge `epic/<slug>` into the story branch, resolve, publish again, then merge. `design merge` and `design publish` refuse an integration worktree that does not have `epic/<slug>` checked out. A retry after an interruption checks the run again (a run resumed meanwhile must end `done` and be published; one that added nothing after the merge commit needs no publish), skips the merge when the commit is already in `epic/<slug>`, commits only changed files and pushes only when the remote is behind: it never makes a second merge commit. A retry also needs the stored `pr` (or `pr_skipped`, the mark of a publish with no request tool, in a flow with `driver_steps = on`): when a later publish removed it, publish again first. After `done` it removes the story worktree and branches (`cleanup`, see "Clean-up of Merged Work"). Run it from the integration worktree, not from the story worktree. A `done` story returns `already: true` and tries the clean-up again. It is a journaled operation (`merge`: `flows/<flow>/ops/merge-<sid>.json`, for the story and its published commit; steps `begin`, `merge`, `table`, `push`, `done`, `cleanup`). After a stop, run the same command again: it continues at the first open step and reports the merge, the table commit and the push of the one operation (`resumed: true`). After a stop just after the `done` step set the story `done`, the rerun reports `unblocked: []`; `ready` lists the queued stories. When the story was published again after the stop, the flow log keeps what the stopped merge did, and the new commit is merged. Before it changes the integration worktree, a merge completes the unfinished merge of every other story first (`settled`: `step` and `state`, or `error` when that merge cannot finish now; the flow log keeps the error and the journal stays for that story's own `design merge`). |
| `design publish --flow ID [--body-file F] [--title T]` | The final pull request from `epic/<slug>` into the flow's base branch (never another branch; an error when the base is not on the remote or an open request of `epic/<slug>` goes into another base). A draft while a story is not `done` (`not_done`); a reused draft is marked ready when every story is `done` (`skipped` says why when that fails). First it writes the stored backlog items that no story merge brings any more (no story, or a story that is done, failed, blocked or queued) into the integration worktree, adds their README links and commits them. With every story `done`, it then moves the epic to `docs/designs/completed/` ("The Completed Epic"). Then it pushes `epic/<slug>`. The push and the request use the remote that `design start` recorded, also when another remote was added later. The title is the design title; the default body is the story table. Returns `pr`, `draft`, `base`, `pushed`, `skipped`, `backlog` (`items`, `commit`), `design` (the `path` of the epic now, and the `commit` of the move or null; null for a draft) and `flow_done` ("The Done State"); `flow.json` records `epic.pr`. The open request of `epic/<slug>` is looked up first; a lookup that fails is an `error` and opens no request: check the network and the login, then run the same command again. It has no journal: after a stop, run the same command again. It finds the moved epic, the push (the remote has the commit) and the open request, so it moves the epic once, pushes once and opens one request. |
| `config-summary` | The repository's setup property by property (executor, phase models with source local/global/default and mode, docs and wrapper style, router, external review, limits, local router limits, classifier key state, `notifications` (the names of the channels that are on), response-time overrides), issues and file git states. |
| `config-unset FILE KEY [--section S]` | Comment a key out so it inherits again. |
| `set-docs --docs F... --doc-dirs D... [--replace-wrapper]` | Rewrite the `--doc` part of `claude_args` and regenerate an autopilot wrapper; a hand-written wrapper is kept unless `--replace-wrapper`. Changes nothing when `claude_args` holds an `--api-key` value: it would go into the repository config. |
| `catalog` | Models and efforts per CLI from the router config (global + local). |
| `probe codex-resume [--wrapper PATH]` | A manual check that a resume keeps the Codex session. It needs `codex` and `agrouter` on `PATH` and a generated `codex_command` (or `--wrapper`). In a temporary folder it runs `<wrapper> exec <options>`, reads `session id` from the stderr banner, resumes with `<wrapper> exec <options> resume <id> -` and reads the second banner. It prints both ids, `same_session`, the exit codes and the model and effort of each run when the banner shows them. A refused argv, a missing banner, an exit code other than 0, a run over 5 minutes or a resume that opens another session gives `ok: false`; a failed run also gives the stderr tail. It is a check only: no other command reads its result. `--report` and `--stop` belong to `host-lifetime` and are refused (exit code 2). |
| `probe account-resume --from FOLDER\|default --to FOLDER\|default [--cli claude\|codex]` | A manual check that a session resumes under another account folder (default `--cli`: `claude`). It makes two model calls with a real CLI. The two folders replace `CLAUDE_CONFIG_DIR` (or `CODEX_HOME`) over the clean environment. A login variable such as `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or `CODEX_API_KEY` can override the login of both folders: unset it first. In a temporary folder it starts a session under `--from` (Claude: `-p --output-format json`, model `haiku`, one turn, no tools; Codex: `exec <options>`), carries the session files to `--to` with `sessioncarry`, and resumes under `--to` (`--resume <id>`, or `exec <options> resume <id> -`). It prints `ok`, `same_session`, `session_id`, `resume_session_id`, `carry` (`copied`, `kept`, `older`, `problems`) and `error`, which holds fixed words and no CLI output. A failed call, a run over 5 minutes or another session id gives `ok: false`. Equal folders, a folder that is not there, or `--report`, `--stop` and `--wrapper` stop it (exit code 2); a CLI that is not on `PATH` stops it (exit code 1). It deletes no file of a profile. It is a check only: no other command reads its result. |
| `route-agent --flow ID --role R --type watch\|plan\|run\|review --brief-file F --host claude\|codex` | Pick the model and effort of a worker subagent before it starts. Prints one JSON line: `model`, `effort`, `source` (`agrouter`, `rule` or `host-default`) and `reason`; a `null` value means the host default. It runs `agrouter --cli HOST --prompt-file F` with the `--doc` files of the runner config in decision mode (it starts nothing; fixed timeout 20 s). It maps the decision by family for Claude Code (`claude-haiku-5-5` gives `haiku`; the Agent tool takes `sonnet`, `opus`, `haiku` and `fable`) and passes the model id as it is for Codex. An effort passes only when `catalog` lists it for that model. Type `watch` (a worker that only blocks in `next --worker`) is a rule: no agrouter call, `haiku` (Claude Code) or `gpt-6-luna` (Codex), effort `low`, only when the catalog enables the model. A repository that uses no router (its `.ralphex/config` does not use agrouter, "No router" in setup) gets the host default and no agrouter call, also with a global classifier key; the `watch` rule stays. `--role` is a role name (`[a-z][a-z0-9-]*`, never a story id). There is no cache: each call asks agrouter again, so each brief gets its own route, and the output and the log line have no `cached` field. The classifier key comes only from the user settings: when the repository's `.agrouter/config` sets a `url`, an `api_key` or a `classifier_provider` other than `typesafe` or `openai` (the values that `autopilot-setup` writes), agrouter is not called (host default), so the key and the brief never go to a place or a provider that the repository chose (a config that is not a regular file, or is over 1 MiB, gives the host default too). The scan reads the file as the agrouter parser does (it cuts only at a newline and drops a byte order mark) and also with every Python line break. Agrouter opens the file again after the check: the backlog item `20261206-agrouter-refuse-repository-classifier-key` asks agrouter to enforce the rule itself. The driver reads each runner config layer once, so the source check and the paths use the same text. A `--doc` path from the repository's runner config must resolve inside the checkout (links followed), or it is dropped, and agrouter gets the resolved absolute path; paths from the user's global runner config may point anywhere. A failure, a timeout, a bad answer or an unknown value gives the host default and exit code 0. A failed agrouter call shows the tail of its stderr in the `reason`. Each call writes one `kind: route` line to the flow's `decisions.jsonl`; `report` lists them in `subagents`. |

`plan` and `run` add `--wait=900s` when no `wait_on_limit` is configured
(see `limits.md`), and refuse to start when ralphex.windows or agrouter is not
installed, with an error that names the missing tools and points to
`autopilot-setup`. A repository with a `.ralphex/config` that does not use
agrouter needs no agrouter. A login that the driver cannot check (an unreadable
`claude auth status`, a timeout, a command of your own, a sandbox without network) never
refuses the start: the Codex fallback takes over when it can, else the configured executor
starts and the session logs a note.

Pass extra runner flags after `--`, for example
`run --plan docs/plans/x.md -- --tasks-only` or `plan --desc "..." -- --plan-model=opus:high`.
Always run `plan` and `run` from the repository root.

Sessions live in `~/.local/state/autopilot/sessions/<id>/`
(`%LOCALAPPDATA%\autopilot` on Windows, `AUTOPILOT_STATE_DIR` to override):
`output.log` holds the full CLI output across attempts, `draft.md` the latest
plan or design draft, `draft-edited.md` an editable copy and
`draft-problems.md` the format problems of the latest design draft (only when
the runner printed some). Flows live in
`<state>/flows/<flow>/`.

The main checkout and every linked worktree use one state root. When the
home state folder is not writable (a sandboxed host), the state goes to
`autopilot/` in the common Git folder (`git rev-parse --git-common-dir`),
which all worktrees share. A relative `AUTOPILOT_STATE_DIR` is resolved
once, against the main checkout (the folder of the common `.git`), and
written back as an absolute path for the child processes.

## The Setup State of doctor

```
local files and PATH ─┐
agent logins ─────────┼─► setup_gate {required, optional, ready} ─► setup_case
--setup: tool rows ───┘
```
**Note:** `doctor` collects the open items and then names one case. New work waits only
for a required item.

| Field | Content |
|---|---|
| `tool_check` | the report of `tools` (system, package manager, remote, tool rows). Without `--setup` it only looks up each file: no version or login run |
| `notify` | the channels of `notifications`: `on`, `unknown`, `channels`, `repo_path`, `repo_overrides`; never a value |
| `readable_secret_files` | the router configs with a key, and the global runner config with a notification secret, that other users of the computer can read; empty on Windows. Each one has a `chmod 600` line in `warnings` |
| `setup_gate` | `required` and `optional`, each a list of open items `{item, text, fix}`, and `ready` (no required item). No text has a secret. `epic` is a third list of the same form: `[]` or the item `epic_runner` (the runner has no design step). It is in neither `required` nor `optional` and never changes `ready` or `setup_case`; `flow kind ... complex` refuses with it ("The Gate for New Work") |
| `setup_case` | `new`, `problems` or `ready`; the first match wins |

| Required `item` | Open when |
|---|---|
| `ralphex`, `agrouter`, `git`, `python` | not installed, or with `--setup` it does not start; `agrouter` only when the repository needs it |
| `agent` | no agent CLI can do the work: not installed, logged out, a failed Codex sandbox check, or with `--setup` it does not start. The Codex fallback of Claude is sufficient. For a failed sandbox, `fix` holds its repair commands |
| `classifier_key` | the router is needed and no key is set |
| `repo_config:<path>` | a repository config is missing |
| `notify:<key or channel>`, `notify:unknown_channel` | a notification setting stops every run |
| `repo_tool:<command>` | with `--repo-tools`: a listed tool is missing, does not start or has a wrong version |
| `config:<id>` | a user file sets a removed setting, or holds a value that is not valid (see "The Config Changes") |

A login that the driver cannot check never blocks: an unreadable `claude auth status`, a
timeout, or a sandbox without network. Such a login also adds no `setup_incomplete` line for
the executor. A command of the user (not `claude`, `codex` or the
router) has no login check. When it runs and refuses `--version`, `setup-check` does not know
its arguments, so it is "not checked" too. A refused list entry, a `repo_only` tool and an
unknown state never block.

The optional items are the other `setup_incomplete` lines (`partial_config:<path>`,
`review_model` for the external code review with Codex, else `advice`), `update:<tool>`
(with `--updates` or `--latest`), `gh` or `glab` (missing, broken or logged out),
`notifications` (no channel is on), `doc_drift`, `secret_file:<path>` and `config:<id>` (a
`new`, `default` or `choice` change). An optional config change keeps `setup_case` `ready`.

`doctor` and `config-summary` run the Codex sandbox check ("The Codex Sandbox Check" in
`reviews.md`). A failed check that does not stop new work is a `setup_incomplete` line with the
error and the repair commands, and an optional item (`review_model` or `advice`) whose `fix`
holds those commands.

| `setup_case` | When |
|---|---|
| `new` | the `classifier_key` item is open, or there is no runner config and no global router config |
| `problems` | a required item is open, or there is a `setup_incomplete` line, doc drift, a readable secret file, or a missing or logged-out `gh` or `glab` |
| `ready` | all other states. A newer version and notifications that are off keep `ready` |

## The Gate for New Work

```
new work ─► local items ─ none open ─► start
                 └─ one or more ─► error: each item with its fix, nothing starts
existing flow, resume, runner restart ─► no gate
```
**Note:** only new work waits. Work that exists already never waits for the setup.

| Command | Gate |
|---|---|
| `flow start` | yes |
| `plan`, `plan-review`, `design create`, `design review`, `run` with no existing flow | yes |
| the same with an existing flow; `resume`; a runner restart, a watchdog action, a limit recovery | no |
| a rerun that continues an open `run --new-worktree` journal | no |

A flow exists when it has a `flow.json`, or when a `session.json` of this repository records
its ID (a standalone flow: a later command passes the ID that the driver made). Any other ID
is new work. The gate checks the required items of the table above that need only files and
`PATH` lookups: `ralphex`, `agrouter`, `git`, `python`, `agent` (an agent CLI is there),
`classifier_key`, `repo_config:<path>`, `notify:*` and `config:<id>` (from the record of the
last detection and the user files; it writes no record). It starts no process, so it has no
login or sandbox check: `plan`, `plan-review`, `design create`, `design review` and `run` check both when they build the runner
command. For a new session of an existing flow, a failed Codex sandbox changes nothing: the
session starts and logs a note. The runner flags of the command count (see "The Effective Config"). The
error is one JSON line, `{"error": "the setup is not complete, ..."}`, with one line for each
item. No option skips the gate.

An epic has one more item, `epic_runner`: the runner is older than v1.7.0-windows.7 and has no
design step. It is no part of the gate above. `flow start --kind complex` refuses with it after
the gate and before the flow is made, so no flow folder stays. `flow kind --flow ID --kind complex`
refuses with it after the check of the pending state: a flow that is not `pending` gets the
"already recorded" error, and the flow stays `pending` after the refusal. The error lists the item
with its fix (`run the autopilot-setup skill`) and ends with the line "run flow kind again after
the upgrade". `flow start` makes no flow, so its line is "run flow start again after the
upgrade". `epic_items` finds the runner with `find_cli()` in the environment of the driver
process, as `doctor` does, and reads the cached version record; a missing runner (the gate says
that) or an unknown version never blocks. A SIMPLE flow, `plan` and `run` never read it.
`setup-check` shows the same advice as a row (see "The Final Check").

## The Effective Config

```
runner flags ─► .ralphex/config ─► global config (or the folder of --config-dir)
   wins                                                      loses
```
**Note:** the gate, `doctor`, `setup-check`, `plan` and `run` read the settings of one request
in this order.

| Runner flag | Effect |
|---|---|
| `--config-dir DIR` | `DIR` replaces the global runner config folder |
| `--codex` | the Codex executor. `claude_command` then starts nothing, so it asks for no router |
| `--claude-command CMD`, `--claude-args ARGS` | replace the two settings |
| `--external-only`, `--external-review-tool` | can block the Codex fallback |

Each flag with a value takes both forms (`--flag value`, `--flag=value`).

## The Final Check

```
launch environment ─► tools start ─► agent logins ─► local items ─► push dry run ─► ready
                                                         │
                                          --routing ─► one router decision
```
**Note:** `setup-check` uses each part that new work needs one time, with the `PATH` that a
run gets. Only `--routing` adds the paid router decision.

| Item | Ready when | Required |
|---|---|---|
| `ralphex`, `agrouter`, `git` | the command that a run selects starts (`AUTOPILOT_CLI` first for the runner); `agrouter` only when the repository needs it | yes |
| `python` | the interpreter that starts the supervisor is 3.9 or newer | yes |
| `agent:claude`, `agent:codex` | the CLI or the configured command starts and is logged in; for Codex, its sandbox check passes (the sandbox of the work, or of the reviews when it only reviews) | the executor; when Claude cannot work, the Codex fallback; with neither, both (one is sufficient) |
| `classifier_key`, `repo_config:<path>`, `notify:*`, `config:<id>` | the local items of the gate; with no open one, one row `classifier_key`, `repo_configs`, `notification_settings` or `config_changes`. `config:<id>` comes from the record: `config-changes` checks a corrected value again | yes |
| `router_decision` | only with `--routing`: the classifier answers one question with the key | yes |
| `git_login` | the push dry run shows that the remote accepts the login with no prompt | yes |
| `git_push` | never true: false for a read-only remote, else null | no |
| `repo_tool:<command>` | the listed tool is on the run `PATH`, starts and fits the wanted version | yes |
| `gh` or `glab` | it is logged in for the host of the remote | no |
| `epic_runner` | the runner has the design step (v1.7.0-windows.7 or newer, from the full version line of the runner of the launch environment, read from its version record; null when the version is unknown). It has `needed_for: "epic"` and starts no extra process | no |

`ready` of an item is true, false or null (the driver cannot check it). The top `ready` is
false only when a required item is false. A tool that the `PATH` of the chat has and the run
`PATH` does not is false, and its `fix` names the folder.

| Command of a run | How the check uses it |
|---|---|
| the runner, `claude`, `codex`, `agrouter`, `git` | starts it by its own name, also behind the router |
| a routing wrapper as `codex_command` | the file must exist and be able to start; it never starts |
| a command of your own from the global config or a flag | starts it with `--version`; its login is null. A script that names `agrouter` never starts |
| a command that a repository file sets, or a flag that points into the repository | looks it up only; null |

### The router decision

`--routing` is one paid decision. agrouter sends the question again after HTTP 429, 503 or
529, until its timeout, so one decision can be more than one paid request. Without the flag,
the report has no `router_decision` item. It also has none when the repository does not use
the router or no key is set (the `classifier_key` item says that).

```
repository .agrouter/config safe? ─► temporary folder with its own .agrouter/config
        │ no                              │
        ▼                                 ▼
   null, no start        agrouter --cli <CLI> --verbose -p "rename one local variable"
```
**Note:** the check starts agrouter only when the repository cannot send the key to another
place.

| Before a start | Result |
|---|---|
| the repository config sets `url`, `api_key` or an unknown `classifier_provider` | null; the text names the keys and says that runs send the key to the place that the repository chose |
| the repository config cannot be read | null |
| no enabled model has two or more efforts, or the model list of agrouter cannot be read | null |

The temporary config sets the effective `classifier_provider`, `[agrouter] timeout = 10s` and
`enabled = false` for each model of the CLI but one with two or more efforts. So only the
`effort` stage can ask. The models come from the template of agrouter and the global config.
The run gets the environment of a run and `AGROUTER_DEBUG=1`.

| Answer | `ready` |
|---|---|
| no `reason`, and exactly one stage with `skipped: false` | true |
| `classifier_unauthorized` or HTTP 403 | false: the key is refused |
| `classifier_no_key` | false: no key |
| an `agrouter: config:` error | false: a config problem |
| network, timeout, another status, another failure, no stage asked | null: the key is not refused |

The text holds only fixed words, the reason code, key names and the HTTP status, never the
output of agrouter.

### The push dry run

A public HTTPS remote can be read with no login, so the check uses a push:

```
git -c credential.interactive=false push --dry-run --no-verify --no-signed --no-follow-tags
    --recurse-submodules=no --porcelain <remote> HEAD:refs/heads/autopilot-setup-check-<random>
```

| Prompt source | Setting |
|---|---|
| terminal | `GIT_TERMINAL_PROMPT=0`, no stdin, a session of its own |
| askpass | `GIT_ASKPASS=` (empty), `SSH_ASKPASS_REQUIRE=never` |
| credential manager | `GCM_INTERACTIVE=never`, `credential.interactive=false` |
| SSH | `GIT_SSH_COMMAND`: the SSH command of the user plus `-o BatchMode=yes -o ConnectTimeout=8` (`-batch` for plink) |

| Answer of Git | `git_login` | `git_push` |
|---|---|---|
| success | true | null: push access not verified, a server rule can still refuse it |
| password prompt, failed login, 401, SSH key or host key refused, repository not found | false, with the fix | null |
| 403, permission denied to the repository, read-only deploy key, refused push of GitLab | true | false, optional: runs keep their commits local, and an epic stops at `design start` |
| network error, no network in the sandbox, timeout (15 s, the process tree ends), other | null | null |

With no remote or no commit, the report has neither item. No text holds the output of Git or a
URL.

## The Config Changes

```
tool file changed? ── no ──► version from the cache (no process)
      │ yes
      ▼
`--version` ──► version = recorded version? ── yes ──► nothing to do
                          │ no
                          ▼
                 read the template ──► compare with the record ──► open changes
                                                                       │
                                  `config-changes --answer` ◄──────────┘
```
**Note:** a version process starts only for a new tool file. A template is read only for a new
version. `doctor` and `config-changes` run this detection.

The record is `config-templates.json` in the state folder. Writes take its lock. When a sandbox
moves the state folder into `.git`, that repository has its own record.

| The record holds | Detail |
|---|---|
| the template of each tool | version, key names, built-in values, comment text |
| the removed list | each key that left its template, with the new keys of its section |
| open changes and answers | by the id of the change |
| the version cache | for each tool file: where its links end, size, times, version line |
| the check of each repository | for each tool: the checked version, times and sizes of the user files, the keys that are not valid |

It never holds a value of a user file, a secret or the error text of a tool.

`doctor`, `config-changes` and the launch read a tool version from the cache. `doctor --setup`,
`tools` and `setup-check` read it again and update the cache.

| Template | Source of the text | Source of the version |
|---|---|---|
| `ralphex` | `--dump-defaults` of the runner | its `--version` |
| `agrouter` | the file that agrouter writes into an empty config folder | its `--version` |
| `autopilot` | the driver | `.claude-plugin/plugin.json` of the plugin; for a copy of the skill folders alone, `metadata.version` of the `autopilot` skill |

A template line counts when it is a key line, active or commented out. Prose does not count. The
first line of a key gives its built-in value. From the first repeated key to the next section
header, the lines are an example: only comment text.

| Kind | Reported when | Gate | Answers |
|---|---|---|---|
| `new` | the new template has a key that the record does not have, and no user file sets it | optional | `applied`, `keep` |
| `default` | the built-in value of a key changed, and no user file sets the key | optional | `applied`, `keep` |
| `choice` | the comment text of a key or a section changed (not only its line breaks) | optional | `applied`, `keep` |
| `removed` | the key left the template, and an active line of a user file sets it | required | `applied`, `keep` |
| `invalid` | the tool, or the driver for a response time, proves that a key or a value is not valid | required | `applied` |

The user files are the global and the repository config of the tool. A repository that does not
use the router has no change of agrouter, and no agrouter starts there.

- With no record, the driver records the installed version and reports no change.
- A template that cannot be read changes no record and blocks nothing.
- A second upgrade keeps each open change, with the old side that the user knew. A change that
  goes back to that side closes. A key that left drops its open changes.
- A key that comes back leaves the removed list.
- The id is `tool:section:key:kind:digest`. An answered change does not come back. The digest
  of a `removed` or `invalid` change names its file.
- A `removed` change is read from the record and the user files. So it also shows for each
  repository that comes after the upgrade. It closes when the line is gone, or with `keep`,
  for that file only. A `removed` key that is also `invalid` shows only as `invalid`.
- An `invalid` change closes when its line is gone, or when a new check passes or no longer
  names its key. `applied` alone does not close it.

### The Validity Check

```
user files ─► safe copy in a temporary folder ─► the tool loads it ─► key in its error?
                                                                      yes ─► invalid
                                                       config loads ─► valid
                                                          all other ─► unknown
```
**Note:** the check never runs a run. It uses no key and sends no request.

| Tool | Command in the temporary folder | Proof |
|---|---|---|
| `ralphex` | the runner with a plan file that does not exist, in a folder with no Git repository | `error: load config:` that names a key of a user line |
| `agrouter` | `--api-key= -p <text>`, without `AGROUTER_CLASSIFIER_API_KEY` | `agrouter: config:` that names a section and key of a user line |
| autopilot | none: the driver parses the response times each time | a value of `[timeouts]` that it cannot parse |

- The copy has no comment, no secret, no `vcs_command`, no `notify_*` key and no `log_dir`.
  When a line can still set `vcs_command` or `notify_channels`, ralphex does not start.
- The check of a tool runs one time for each repository and tool version. It runs again only
  while a value is not valid and a user file changed.
- An answer that proves nothing blocks nothing, and it closes nothing. When no tool ran (no
  setting in the files, a timeout), nothing is recorded, so a later command tries again.

### The Write of a Change

```
--set ID ──► rules of the change ──► new text ──► tool loads the new setting ──► notification rows
                    │                                        │                          │
                    └──────────────► refused ◄───────────────┴──────────────────────────┤
                                                                                        ▼
                                                          diff ──► `--write`? ── no ──► end
                                                                       │ yes
                                                                       ▼
                                     write ──► `invalid`: check the files again ──► `applied`
```
**Note:** each rule is checked before a byte is written. A bad value never reaches a file.

| Flag | New text of the file |
|---|---|
| `--value`, `--value-stdin` | the line of the key gets the value; a missing line is added to its section; a missing or empty global file starts from the template |
| `--comment-out` | each line of the setting gets `# ` |
| `--rename KEY` | the line gets the new key; the value stays |

Only the lines of the setting change. Each other line, its line end and the file mode stay. A
repository file changes under the config lock. Write `--value=<v>` for a value that starts with
`-`.

| `error` | Rule |
|---|---|
| `unknown_change` | the id is no open change |
| `no_key` | the change is the text of a section: only `--answer` fits |
| `wrong_scope` | a `removed` or `invalid` setting changes only in its own file (`file`) |
| `no_repository`, `no_file` | `repo` needs a repository and, for a value, its config file; no target can be a folder or a pipe |
| `removed_key` | a removed key gets no new value |
| `not_set` | the file does not set the key |
| `not_a_candidate`, `already_set` | the new key is a candidate that the template has, and the file does not set it |
| `line_break` | no line break in a key, section, value or new name |
| `open_value` | no trailing backslash and no open quote: they take the next line |
| `personal_value` | a `notify_*` key or a secret goes only to a global file outside a repository |
| `invalid_value` | the tool, or the driver for a response time, names the key of the new setting |
| `not_checked` | the tool gave no proof either way |
| `notification` | the result has a new notification setting that stops ralphex, or the written one still does (`keys`) |

- The tool loads the new setting alone, so another bad line cannot hide it.
- A secret, `vcs_command`, `notify_channels` and `log_dir` of agrouter have no tool check.
- A comment-out has no new setting, so only the notification rows check it.
- After a write the change is `applied`. An `invalid` change closes only when a new check of
  the files does not name its key.

## The Account Record

A limit belongs to an account. So a session, its limit episode and the chat of a
flow record the account that their process runs under. The record is
`{claude_config_dir, codex_home, orca_profile, account_id}`. Each of the first
three values is a path, an id or `default`. The record is not a token: it holds
no token, key, email or other value of the environment. `AP account` prints it.

`account_id` tells a new `/login` in the same folder. It is the first 12 hex
characters of the SHA-256 of `oauthAccount.accountUuid`. The source is the
`.claude.json` of the Claude folder (`~/.claude.json` for `default`). A missing,
damaged or unreadable file or field gives `unknown`, and an old record with no
field reads as `unknown`. An `unknown` id never counts as another account.

A record has two parts, and each one can change alone: `claude`
(`claude_config_dir`, `orca_profile`, `account_id`) and `codex` (`codex_home`).

| Where | Key | Meaning |
|---|---|---|
| `session.json` | `account` | The account of the launcher (`account.current()`). `resume` does not copy the old one (`account` is in `SESSION_KEYS`): it records the account that its caller gives, else the one that the switch of the chat gives (`chataccount.resume_account`), else the account of the chat that resumes. The launcher logs `account: <label>` as a `note` decision |
| `session.json` | `follows_chat` | Only in a session that an account switch started, in a session that a chat resumed on another account before the first switch was recorded (`chataccount.early_follows`), and in each later resume of them: the parts (`claude`, `codex`) that follow the chat |
| the limit episode (`state.json` `limit`) | `account` | The account of the supervisor environment. `limit_view` shows its label as `account`; an episode with no key (an old session) shows `unknown` |
| `flow.json` | `chat_account` | The record of the chat that watches the flow |
| `flow.json` | `chat_account_owner` | The id of the chat that `chat_account` belongs to |
| `flow.json` | `chat_account_at` | The time of the last change of the record |
| `flow.json` | `chat_account_since` | `{claude, codex}`: when the chat came to the folder of that part. The first record has none |
| `flow.json` | `account_switch` | The last change of the chat account ("The Account Switch" below) |

A session with no flow has the `flow.json` keys in `chat-account.json`, in the
folder of the first session of its resume chain (`restore_from`). So the holder
of these keys is a flow or a resume chain, and a resume loses nothing.

The supervisor starts with `account.env_for(record, hostenv.clean_env())`, so the
supervisor and the runner run under the recorded account on purpose, not by
inheritance: `CLAUDE_CONFIG_DIR` and `CODEX_HOME` are set from the record, or
removed when it says `default`.

The new-chat rule: the hook writes `chat_account` only for the owner chat. After a
profile switch the new chat has a new id and is not the owner, so its hooks record
nothing. Only `flow next` (with no flow: `next`) records the account of a new chat,
because it makes that chat the owner. Until then `chat_account` is the account of
the old chat, and the hooks of the new chat only offer the command.

### The Account Switch

When the account of the chat changes, the driver stops each session on the old
account and resumes it on the new one. It does not wait for the old reset. Two
parts do this: `chataccount.observe` records the change, and each poll of a watch
and each check of the watchdog runs one pass of `acctswitch.switch`.

```
 flow start · flow next (start) · hooks          next of a flow session, flow next, watchdog
        │ the account of the chat                        │ no account: they only run the pass
        ▼                                                │
 observe ─► chat_account + account_switch (one write)    │
        └────────────────────────┬───────────────────────┘
                                 ▼
 pass ─► each session on a left account: stop ─► resume on account_switch.to ─► outcome
                                 ▼
 decision of kind `switch` ─► ACCOUNT CHANGED (flow next, next, hooks) · flow recover · report
```
**Note:** only the left side reads the account of a process. A pass takes the
account from the stored record. So an old process with the old environment cannot
switch back.

Only the owner chat records its account. A runner process (`AUTOPILOT_SESSION`) and
any other chat record nothing. A host with no chat id is the chat of a flow or
session with no owner only. A waiting `flow next`
records only a new login in the folders that are stored. `next` of a session with
no flow, without `--worker`, records too.

| Key of `account_switch` | Meaning |
|---|---|
| `id` | The id of the change. Each new change gets a new id and empty `sessions` |
| `switched_at` | The time of the change |
| `to` | The newest account of the chat: the target of each move |
| `from` | Each value that the chat left, as `{part, value, since, until}`. A second change adds to this list |
| `sessions` | The outcome of each session, as `{outcome, text, at}` and, when there is one, `new_session` or `step` (what the user must do) |
| `settled` | The time when no session was left to move. The key `account_switch` itself stays |

A session moves when all of these are true:

- One part of its account has a value that the chat left, and differs from `to`.
- It uses that part. A Claude executor uses `claude`. A Codex executor or a Codex
  external review uses `codex`.
- It started while the chat used that value, or at most 120 s later
  (`LATE_LAUNCH_S`): a launch from an old process. After a new login in the same
  folder, the start time does not count. For a session with `follows_chat`,
  only that list counts.
- It is the newest session of its story and kind, and its flow does not stop.
- It has not ended.
- A lost session must also have work in its story. The story has no newer session
  of any kind. It is not `done`, `failed` or `blocked` (a merge conflict is work),
  and was not queued again after the session started.

Each other session stays: above all a separate runner account.

| Outcome | Meaning | Tried again |
|---|---|---|
| `moved` | It continues as `new_session` on the new account | no |
| `blocked` | A resume would lose ticked work with no commit, so it is not stopped | on each pass |
| `held` | The same, found after the stop. The session is stopped | after a new switch, or `AP resume` of the user |
| `failed` | It did not stop, or did not start again (also when its `resume` journal is damaged): `text` has the reason | after a new switch, or `AP resume` of the user |
| `ended` | It ended by itself, the user stopped it, or the flow stops | no |
| `long-limit` | It failed on a long limit before (`limit.handled_by` is `agent`). It is not moved, only named with `AP resume` | no |

**Note:** each row is one value of `outcome`. The switch is settled when no
session is ready, starting, `blocked`, `held` or `failed`.

| File | Holds |
|---|---|
| `sessions/<id>/switch.json` | `{switch, parts, target}`: the move of that session. An `AP resume` of the user takes the target from here while `switch` is the newest id |
| `sessions/<id>/move.lock` | Held from the start of a move to the end of its resume. `AP stop` waits for it, then stops the newest session |
| `switch-seen.json` (first session of a chain) | How many `switch` decisions the chat of a session with no flow has seen, and the id of that chat. A new chat hears again about a switch that is not settled. A flow has this count in its `seen.json` |
| `<state>/quota/login-<key>.json` | The time of a new login in a Claude folder: `quota-probe` ignores older records of that folder |

A running supervisor gets the message `{"switch": ...}` in its inbox. It logs the
event `switch`, stops its runner and exits with no end status. It sends no more
answers. So the session reads as lost, and the new supervisor restores it, without
the limit of the old account ("Resume and Recovery"). A user stop wins over a
switch, and a runner that ended with code 0 before the stop is `done`. The journal
and its crash points are in "The Account Switch After a Kill".

## The Launch Environment

```
chat environment ─► clean_env ─► account of the session ─► PATH rule ─► supervisor ─► runner
```
**Note:** `sessions.launch_env(record, path_rule)` builds this environment. The launch uses
it, and a check that must see what a run gets uses the same function.

New work gets a `PATH` with no folder that ends with the chat session that starts it
(`hostenv.without_session_folders`). All other folders stay, in their order. `clean_env` never
changes `PATH`.

| Folder that leaves `PATH` | Owner |
|---|---|
| `bin` beside a `session.json` | an older autopilot session |
| below `CODEX_HOME/tmp` (default `~/.codex/tmp`) | one Codex session |
| below `CLAUDE_CONFIG_DIR/plugins` (default `~/.claude/plugins`) | Claude Code plugin folders |

The key `path_rule` in `flow.json` and `session.json` records the rule:

| Launch | `PATH` rule |
|---|---|
| `flow start`, or a new session with no flow | on, and recorded |
| a new session of a flow | the mark of the flow; for a standalone flow, the mark of its newest session |
| `resume`, also by the watchdog or a limit recovery | the mark of the source session |
| a rerun that continues a `run --new-worktree` journal | the mark that the journal holds |
| a flow, session or journal with no mark (made by an older version) | off: `PATH` as it is |

The supervisor adds its own `bin` folder, and its runner restarts keep the `PATH` of the first
start.

## The `next` Report

Short text, one fact per line. The chat reads it with one `cat`.

```
session 20261116-162759-plan-a8c1 · plan · waiting · plan iteration 4 · claude-opus-5-5 (high)
⚠ Router warning: ...
PROMPT draft (id 14) · auto-answer at 17:15 (in 30 min)
recommended: accept (covers all feedback)
draft: ~/.local/state/autopilot/sessions/<id>/draft.md
edit copy: ~/.local/state/autopilot/sessions/<id>/draft-edited.md
answer: AP answer <id> --prompt 14 --action accept | --action revise --text "..." | --action edited | --action reject
seq 14
```
**Note:** the first line is the state, then the update lines to post, then
the open prompt with its options and the answer command. A `question` lists
numbered options under `question:`.

A plan review prompt adds its step to the `PROMPT` line and shows the plan,
the default and the findings:

```
PROMPT question (id 21) · plan review: which findings · auto-answer at 17:30 (in 15 min)
recommended: none registered; run AP recommend <id> --prompt 21 first
default on no reply: 1,3 (applies the critical and major findings)
plan: docs/plans/add-cache.md · round 1 · reviewer: External reviewer
question: Which findings should be applied?
findings:
  #1 CRITICAL: Task 1 - no test step
  #2 MINOR: Overview - wording
  #3 MAJOR: Task 2 - src/a.py does not exist, the code is in src/b.py
  1. All findings
  2. None
answer: AP answer <id> --prompt 21 --text "1,3" | --text "2-4" | --text "All findings" | --text "None"
```
**Note:** `#N` is the finding number for the answer. `1.` and `2.` are the
options of the question.

A design session (mode `design` or `design-review`, "The Design Session"
below) shows the same blocks with the names of the design:

```
PROMPT draft (id 9) · safety answer at 18:30, question add replaces it
draft: ~/.local/state/autopilot/sessions/<id>/draft.md
edit copy: ~/.local/state/autopilot/sessions/<id>/draft-edited.md
format problems: ~/.local/state/autopilot/sessions/<id>/draft-problems.md
answer: AP answer <id> --prompt 9 --action accept | --action revise --text "..." | --action edited | --action reject
relay: AP question add --flow <flow> --from <worker> --session <id> --prompt 9 --question "..." --recommend N --reason "..." --decision design --details-file "~/.local/state/autopilot/sessions/<id>/draft-problems.md"
```
**Note:** the `format problems:` line and `--details-file` come only when
the runner printed check problems with the draft. A review prompt says
`design review: which reviewer` or `design review: which findings`, and
`epic: <path>` in place of `plan: <path>`.

| Last part | Meaning |
|---|---|
| `PROMPT <kind> (id N)` | The runner waits for an answer. `recommended:` shows the registered answer, or asks to register one. |
| `DONE · plan file: <path>` | The session ended well. A design session shows `DONE · epic file: <path>`. |
| `FAILED`, `LOST`, `STOPPED` | The last error, the recent error lines and the log path. `LOST` adds `last write:` (when the supervisor wrote last) and what to do: `resume: run AP resume <id> now, then AP next <the session that it returns>`, or `no resume yet, the user must look first: <reason>` (a folder or branch problem), or `no resume needed: <reason>` (a stop, an end or a newer session). A session that goes on as another one gives `RESUMED as <new id>: run AP next <new id>`. |
| `ACCOUNT CHANGED ...`, then `next: run AP next <new id> --catch-up` | An account switch moved the session. Run the command: it watches the new session. A worker command keeps `--worker`. |
| `LIMIT ...` | A rate-limit episode with the reset time. |
| `NO NEWS · run AP next <id> again` | The timeout passed with nothing new. Post nothing. |

## The `wait` Report

| Field | Meaning |
|---|---|
| `status` | `running`, `waiting` (needs an answer), `restarting`, `done`, `failed`, `stopped`, `lost` (supervisor died), `switching` (only in `next`: an account switch moves the session now) |
| `seq` | Event counter. Pass it back as `--since` on the next `wait`. |
| `new_events` | Events after `--since`, each with its fixed `line` (null when the chat skips it): `task-start` (task, tasks, title, model, how, iteration, continued, steps), `task-done` (task, title, minutes, models, commit, subject, steps; only with the task's commit), `task-waiting` (task, title: all boxes ticked, the commit is not there yet; posted once, no wake), `all-tasks-done` (a task section on a plan with no open box; wakes the chat), `phase-start` (section, phase, model, how, `via: agrouter log` when read from the router's log; `noun: design` in a design session, so the line says `▶ Designing:` or `▶ Design review:`), `commit` (outside a task), `router-fallback` (agrouter could not route: `code`, `stage`, `message`, `fields` left to the CLI and their `defaults` with value and source), `router-warning` (other `agrouter: warning:` lines, not errors; only the first one of each run; `text` holds the reason of an `availability unknown:` warning that the runner wrapped onto the next line, and the update line explains a known reason such as `not_reported`), `state-restored` (`source`: `mirror` or `memory`; `flow_lost`), `stalled` (no runner output and no write to the agent's transcript, `~/.claude/projects/<cwd>/` or `~/.codex/sessions/`, for 20 min), `heartbeat` (a step without news for 30 min: minutes in the step, minutes since the last output, `active_min` since the last transcript write), `section`, `waiting`, `answered`, `auto-answered` (deadline passed; a `decide = 0` answer is `answered`, and `flow next` posts it from the question), `auto-answer` (question, answer: `no` to the plan's "Continue with plan implementation?", `Stop here` to the design's "Start the first story now?"), `plan-review` (an outcome or warning line of the runner's plan review: `text`, `warning`; `noun: design` for a design review, so the line says `Design review:`), `design-written` (`path`, `elapsed`: the result line of a `--design` session), `design-review-done` (`elapsed`: the end line of a `--design-review` session), `epic-problems` (`path`: the accepted epic fails the check, so the session ends with no start question; the problems are in `epic_problems` of the state), `needs-input` (free-text prompt without a default), `error`, `restart`, `restored` (session, attempt, kept: a new supervisor took a lost session over), `supervisor-restarted` (old, new: the watchdog resumed the lost session `old` as `new`), `switch` (switch, parts, old, new: the session stops for a change of the chat account and does not end), `limit`, `limit-cleared` (minutes, and the step, `model`, `how` and `before` it resumed on), `login` (tool, command, qid: the run is paused, "The Expired Login"), `login-restored` (tool, how: `answer` or `status`, minutes), `network` (tool: the run waits, "The Lost Network"), `network-restored` (tool, minutes), `failed`, `done` (`plan_file`, `epic_file`), `stopped`, `stale-answer` |
| `updates` | The non-null `line`s of `new_events`, in order: what the chat posts |
| `auto_answer_in_s`, `auto_answer` | Seconds until the open prompt is answered by default, and its policy key. Null: never, a queue question holds the prompt, or no safe answer was there at the deadline (`waiting.needs_input`) |
| `flow` | Flow id shared by the sessions of one full run |
| `phase`, `section` | Friendly phase (`planning`, `implementing tasks`, `code review`, `external review`, `finalizing`) and the raw section header, such as `task iteration 3` |
| `tasks` | `{done, total, current_task}` from the plan's checkboxes, or null |
| `waiting` | The open prompt (see below) |
| `plan_file` | Plan created by a `plan` session |
| `epic_file` | The epic of a design session (`design` or `design-review`), relative to the repository when it is inside it; a design session never sets `plan_file` |
| `attempt`, `restarts`, `last_error`, `recent_errors` | Restart bookkeeping and the CLI's own error lines |
| `activity` | Last ten output lines without timestamps: the source for "what it is doing now" |
| `limit` | Active rate-limit episode (tool, message, `resets`, `resets_in_s`, `retries`, `next_retry_in_s`, `handled_by`, `account`: the profile label, `unknown` for an old session), or null. See `limits.md`. |
| `executor`, `model` | The run's executor (`claude` or `codex`) and what runs right now (`cli`, `model`, `effort`, from agrouter's `<log_dir>/agrouter.log` for every step; the router's selection line in the output or the Codex banner only when the log has none). Values agrouter left to the CLI are filled from the selection's `effective` part; `fallback` is set when routing failed |
| `account_changed` | Only in `next`, after an account switch: `lines` (the `ACCOUNT CHANGED` text) and, when the session moved, `new_session` and `next` (the command that watches it) |
| `heartbeat` | True when the timeout passed with nothing new: post nothing |
| `last_write` | When the supervisor wrote last, as local time |
| `resumed_as`, `resume`, `resume_problem`, `no_resume`, `needs_resume` | Set for a lost session only: the session that goes on for it, else the resume command, why the user must look before a resume, or why it needs none. `needs_resume`: the watchdog guards it, and no stop, end or newer session is in the way. `resumed_as` stays after the resume |
| `log` | Path of `output.log` |

`failed` events carry `reason`: `needs a fix before it can continue` (a
fatal error such as an unknown flag, missing file, refused key, uncommitted
changes or an existing worktree), `restart limit reached`, `same error three
times with no progress`, `the worktree of the run was removed`, `the state
folder cannot be written`, or `no network for 24 hours` (`category: network`). A
`failed` event of the watchdog has no `reason`: it has `category: watchdog` and
the text in `error`.

## Prompts and Answers

| `waiting.kind` | Fields | Answer |
|---|---|---|
| `question` | `question`, `options`, `free_text: true` | `--choice N` (1-based over `options`) or `--text "own answer"` |
| `choice` | `question`, `options`, `free_text` | `--choice N`, or `--text` matching an option; other text only when `free_text` |
| `draft` | `draft_file`, `edited_file`; `problems_file` in a design session | `--action accept`, `--action revise --text "feedback"`, `--action edited` (after changing `edited_file`), `--action reject` |
| `yesno` | `question` | `--yes` or `--no` |
| `text` | `prompt` | `--text "..."` |

A `question` or `choice` of the runner's plan review also has `review`:
`step` (`pick` for "Review the plan before implementation?", `apply` for
"Which findings should be applied?"), `round`, `plan_file`, `default`
(`answer` and `reason`: what the driver sends when nobody replies and no
recommendation is registered), and for `apply` the `reviewer` and the
`findings` (`n`, `severity`, `text`). A design session (mode `design` or
`design-review`) asks `pick` as "Review the design before planning?": its
`review` has `noun: design` and `epic_file` in place of `plan_file` ("The
Design Session"). Answer `pick` with `--text "External
reviewer"`, `"Same agent"` or `"Skip review"`, and `apply` with `--text
"1,3"`, `"2-4"`, `"All findings"` or `"None"`. Their response times are
`review_pick` and `review_apply`.

Answers are single lines: the driver joins line breaks with spaces. Revision
feedback that needs structure goes into `edited_file` instead, and
`--action edited` sends the diff to the planner as annotated feedback.

The plan session (also `plan-review`) answers "Continue with plan
implementation?" with **no** on its own, so planning never starts
execution by itself. A design session answers "Start the first story now?"
with **Stop here** on its own ("The Design Session").

### The Design Session

A session with the mode `design` (`design create`) or `design-review`
(`design review`) prints the headers, the menus and the review questions of
a plan session. So its prompts have the plan shapes. The supervisor reads
them with the changes below. Only the mode of the session selects them: a
plan session never reads a design line. The lines come from the runner
source of tag v1.7.0-windows.8 (questions 5 and 6 of the epic
`docs/designs/20261209-autopilot-ralphex-design-step.md`).

```
--design:         draft ─► design epic written: <path> ─► design review ─► created <path> ─► Start the first story now?
--design-review:  design review ─► design review completed in <t> ─► Start the first story now?
```
**Note:** the order of the runner. A `--design` session knows its epic
before its review question, from `design epic written: <path>`. A resumed
session with a written epic prints `epic already written by the previous run:
<path>` there. The result line comes after the review and confirms the path.

| Part | What the supervisor does |
|---|---|
| Draft | The runner prints `━━━ Design Draft ━━━` with the menu of a plan draft. The prompt is a `draft` with the same `draft_file`, `edited_file` and four actions. Its policy key is `design` (60 min, reminder 15 min before) in a standalone session. A flow worker relays it with `--decision design`. The safety deadline of the queue prompt does not change |
| Format problems | The runner prints `design draft still has check problems:`, one `- <problem>` line for each problem, then `design draft ready for review`. The supervisor writes them to `draft-problems.md` in the session folder and to `draft_problems` in the state. The draft prompt gets `problems_file` (null for a draft with no problems; a later clean draft deletes the file). `question add --session --prompt` with no `--details-file` uses it as the details file. The problems that the runner sends back to its own session (`design draft has check problems, sending them back ...`) never reach the user |
| Scan before the draft | The reader adds the output to the buffer before it scans the lines. So the draft prompt of a design session waits until the reader scanned each line of the buffer (`scanned_lines`). Then `problems_file` never changes after the prompt exists |
| Review pick | `Review the design before planning?` (a plan session reads only "Review the plan before implementation?"). `review` has `noun: design` and `epic_file` in place of `plan_file`. The key is `review_pick`, and the default is that of a plan review |
| Review apply | `Which findings should be applied?`, after `plan review round N` and `plan review findings:` as in a plan review. The key is `review_apply`, and the default is the CRITICAL and MAJOR findings |
| Epic under review | `epic_file`, else the newest `*.md` of `docs/designs` written since the session start. Never a file of the plans folder |
| Review lines | `design review skipped`, `design review found no issues`, `no findings selected, epic left unchanged`, `applying selected findings to the epic`, `design revised` (it counts in `review_revised`), `max design review rounds (N) reached`, and the warnings that name `design review`, `design revision`, `epic file` or `epic format` (`DESIGN_REVIEW_LINE_RE`). Each gives a `plan-review` event with `noun: design`: `• Design review: ...`, or `⚠` for a warning |
| Epic path | `design epic written: <path>` sets `epic_file`. On a resume, `epic already written by the previous run: <path>` sets it. The result line `design creation completed in <t>, created <path>` sets it again (it wins on a difference) and gives `design-written`: `✓ Design written: <path>.` A path inside the repository becomes relative to it; a path outside stays as it is. A `design-review` session starts with `epic_file` from its file. No design session sets `plan_file`, because the plan progress and the guard read it as a plan |
| Review end | `design review completed in <t>` (only `--design-review`) gives `design-review-done`: `✓ Design review completed in <t>.` |
| Epic with problems | The user can accept a draft, or keep a review result, that fails the check. Then the runner prints `the epic has problems, fix them first, ...` and one `- <problem>` line for each, and ends with no start question. The supervisor gives `epic-problems`: `⚠ The epic has problems, so no story of it can start: <path>.` The problems go to `epic_problems` in the state |
| Start question | `Start the first story now?` gets `Stop here`: the text for a `question`, its number for a `choice`. The decision log has `answer`, `by: autopilot` and the reason `the driver starts the stories itself`; the event is `auto-answer` |
| Phase lines | The runner headers stay the phases `planning` and `plan review`, because the model chain (`design_model`) reads them. The chat line says `▶ Designing:` and `▶ Design review:` |

`design-written`, `design-review-done`, `epic-problems` and a review warning are important
updates ("Grouped Updates"). A new supervisor keeps `epic_file` ("Resume
and Recovery"). The `done` event, the `wait` report and the `DONE` line of
`next` show it.

## How Prompts Reach the Driver

The CLI asks questions through `fzf` when it is on `PATH` and through a
numbered list otherwise. The supervisor puts a `fzf` shim first on the CLI's
`PATH` (in the temp folder of the runner, "The Runner Environment" below): it records the question and options, then exits as "no match", and
the CLI reads the typed answer from stdin. On Windows the shim is
`fzf.cmd`; the runner finds it through `PATHEXT` and Windows starts batch
files through `cmd.exe` on its own. The CI test launches it the same way
(resolved path, no shell). Draft review always uses the numbered list. `VISUAL`/`EDITOR` point at a shim that copies
`draft-edited.md` into the CLI's temporary file, which makes "Interactive
review" work without a terminal.

## The Runner Environment

A task of a plan runs shell commands, so the runner never gets a path of
the live state.

| Variable | Value for the runner |
|---|---|
| `AUTOPILOT_STATE_DIR` | `state/` in a new temp folder of the supervisor (unset would give the live default) |
| `AUTOPILOT_SESSION` | removed |
| `AUTOPILOT_MIRROR_FENCE` | the same temp folder, so a driver command of a task never reads or writes the state mirror of a real repository |
| `PATH` | `bin/` of the same temp folder first: the `fzf` and `autopilot-editor` shims |

Each shim holds the session folder in its own text and passes it to
`_shim`. The supervisor writes the shims again for each attempt and
removes the temp folder when it ends.

Each `run` launch (also `resume`) puts the section `## Safety rules for
every task (autopilot)` into the plan, above its first task, once. It
holds no checkbox. The plan context line of `plan` asks the planner for
the same rule.

## Restart Policy

| Failure class | Detected by | Action |
|---|---|---|
| login | the wording of Claude or Codex for a login that stopped working | pause and ask the user; no restart is used ("The Expired Login") |
| network | a network error of the Claude or Codex CLI | wait for the network and start the same step again, up to 24 hours; no restart is used ("The Lost Network") |
| fatal | unknown flag, missing file, authentication, uncommitted changes, existing worktree, wrong directory | stop, report `failed` |
| limit | the CLI's or router's limit wording, or an open limit episode | wait until the reported reset (+60 s) or 900 s, restart; resets over 6 h away go to the agent (`limits.md`). Not counted as restarts. |
| transient | anything else | back off 30 s, 60 s, 120 s ... (max 600 s), restart |

The runner resumes from the first unchecked task, so a restart repeats no
finished work. Three identical failures with no new checked boxes stop the
session.

Each attempt starts clean: an open prompt of the exited process is dropped
(event `prompt-dropped`), together with its recommendation and deadline.
The restarted process asks again under a new prompt id.

```
attempt 1: ralphex <plan> --worktree ─► creates branch + worktree, ticks Task 1, fails
attempt 2: branch holds the plan? ─yes─► cwd .ralphex/worktrees/<branch>, ralphex <plan> (no --worktree)
                                  └─no──► ralphex <plan> --worktree again
```
This applies to older sessions started with the runner's own `--worktree`.
New runs use `--new-worktree` instead and restart in place inside their
folder.

**Note:** with `--worktree` the runner copies an uncommitted source plan into
a new worktree, over the branch's ticked copy. So once the branch holds the
plan, the driver continues inside the branch's worktree (recreating it
when the runner removed it) and drops `--worktree`. The runner then works on
the checked-out branch and keeps the ticks. With `use_worktree = true` in a
runner config this cannot be turned off per run, so the driver stops with
`restarting would lose the progress on the run branch` (see `recovery.md`).

### The Session Resume

From ralphex.windows v1.7.0-windows.6, a restarted runner continues the
interrupted agent session when its inputs are the same ("The Session
Resume" in `limits.md`). `resumematch.py` holds the checks of the driver.
Nothing here blocks work.

| Part | Content |
|---|---|
| `cli.session_resume` of `doctor` | `yes`, `no` or `unknown` (the version cannot be read). With `no`, `warnings` says that a restart repeats the interrupted step. |
| Resume `warnings` of `doctor` | With the Claude executor: a `claude_command` other than `claude` or `agrouter`, `agrouter` with no `exec claude ... --` in `claude_args`, and `--no-session-persistence`. With each executor: `use_worktree` is true, and a `.ralphex/` with no `.ralphex/.gitignore`. A hand-written Codex wrapper without the forward has its own warning. No warning holds a config value. |
| `notes` of `doctor` | One line for each phase key that pins a model: ralphex still sends the pin on a resume. |
| `runner_command` in `session.json` | The file name of the command of the executor. `resume` keeps `argv`, and reads `executor` and `runner_command` again from the configs of now. |
| Decision `session not resumable: executor changed` | A start whose executor or command differ from the session before: the source of a `resume`, else the newest session of the same kind, folder and target that is not `done`. Also at the Claude to Codex fallback of the supervisor. The reason names the old and new values. A session with no `runner_command` compares the executor only. |
| Decision `exact resume lost: the plan got the safety rules` | A `resume` that put the safety section into the plan. |
| `plan_got_rules` in `session.json` | The old session of such a `resume`. The driver writes it before it changes the plan, so a rerun after a kill logs the decision too. |

## The Expired Login

A restart cannot repair a login that stopped working. So the driver pauses the
session at its step and waits for the user.

```
failed attempt ─► login wording in the last 15 lines? ─no──► fatal, limit or transient
      │ yes
      ├─ Codex, in the external review of another executor ──► restart without the review
      ├─ Claude "Not logged in", Codex can take the work ────► restart with the Codex executor
      └─ else ─► pause ─► event `login` + notification + one question
                   │
                   ├─ the user answers ───────────────┐
                   └─ the login status gets good ─────┴─► event `login-restored` ─► same command
```
**Note:** the first three lines choose what happens. Only the last branch
waits. It ends with the same runner command, which goes on at the first
unchecked task.

| Part | Rule |
|---|---|
| Detection | Long phrases of one CLI match the last 15 lines joined with one space, so wrapped text matches. `Failed to authenticate` counts only with `API Error: 401` or `403`. A short text such as `Not logged in` counts only in the shape of a line of a CLI. Text that names no tool belongs to the tool of the step. |
| Category | `login` comes before `fatal`. The error text of the session is fixed text, with no line of the runner. |
| Question | One untimed question of `autopilot` for each tool and account in the flow (`login.lock`). A session of no flow with `flow.json` shows the same text as its own prompt, with no time limit. |
| Notification | The script sends it with the login command, unless wake is `off`: the chat can have the same login problem. |
| Status | `claude auth status --json` or `codex login status`, each 60 s. Only the login flag and the expiry are kept. |
| Resume | On the user's answer, or when the status changes from the first one to a good one or to a new expiry. |
| First status | `state.json` `login.first`. A supervisor that restores the pause keeps it. |
| Stop or account switch | The pause ends and this supervisor starts no runner. |
| End of the wait | The question is cancelled when no other session waits for it. A resume on another account drops the pause and cancels it in the same way. |

**Note:** each row is one rule of the pause. A status that is good already at
the start of the pause starts nothing: without this rule, a run could fail and
start again with no limit.

The question, the events and the notification name the tool and the config
folder only. They hold no account name and no email.

## The Lost Network

A restart cannot repair a lost network, for example after a laptop sleep. So
the supervisor waits and then starts the same runner command again.

```
failed attempt ─► login error? ─no─► network error? ─no─► fatal, limit or transient
                                          │ yes
                                          ▼
      event `network` ─► pause ─► check the network ─on─► start the runner
                           ▲          │ off                  │       │
                           ├──────────┘        network error │       │ progress
                           └─────────────────────────────────┘       ▼
                                                            event `network-restored`
```
**Note:** the loop on the left is the wait. The runner goes on at its step, and
no restart is used. The wait ends when the work makes progress.

| Part | Rule |
|---|---|
| Error, Claude | `API Error:` with `Can't reach the API server`, `Unable to connect to API. Check your internet connection`, or `Connection refused` with `a firewall or proxy may be blocking it`. |
| Error, Codex | `stream disconnected before completion: error sending request`. |
| Shape | The error starts a line in the last 15 lines, and only lines of the runner follow. A quoted phrase does not count. An error that the CLI got over does not count: its text follows there. |
| No network error | A certificate error and a proxy login error. They keep the other rules. |
| Category | `network`, after `login`. The error text of the session is fixed text, with no line of the runner. It spends no restart and does not count for "same error three times". |
| Pauses | 30 s, then twice as long each time, 5 min at most. After a sleep of the machine, 30 s again. |
| Check | One TCP connection with no data: to the system proxy, else to the base URL of the tool (`ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`), else to its API host. |
| A wrong check | The runner also gets a try each 30 minutes. |
| Record | `network` in `state.json`, with the start time of the wait. The next supervisor of a lost one keeps it. |
| Progress | A finished task, a commit, a ticked box, a second section in one attempt, or the end of the run. A usage limit, a refused login and a prompt show that the API answers. Each one ends the record. |
| Limit | After 24 hours with no progress, the run is `failed` with the category `network`. The sleep of the machine in a pause does not count. |
| Stop or account switch | The wait ends and this supervisor starts no runner. |

**Note:** each row is one rule of the wait. A runner that starts and fails on
the network again goes on with the same wait, so the chat gets one line.

## Kill Safety

A kill (SIGKILL, a reboot, a power loss) can stop a command at any point.
It must leave no half state. Run the same command again: it continues at
the step where the kill came and repeats no finished side effect.

### Durable Writes and Logs

The driver writes every state file through `common.atomic_write`
(`write_json`, `write_text_atomic`). It writes a hidden temp file in the
same folder, syncs it (`F_FULLFSYNC` on macOS), replaces the old file with
`os.replace` and syncs the folder. After a kill the file holds the old or
the new content, never an empty or torn one. `common.make_dirs` syncs the
parent of each new folder, so a power loss cannot remove a new folder whose
files are synced. Windows has no folder sync: the driver skips it there,
and also when a folder cannot be opened.

The JSON-lines logs (`decisions.jsonl`, `events.jsonl`, `ops.jsonl`) use
`common.append_jsonl`. It takes the log lock (`<log>.lock`), cuts a torn
last line back to the last newline, then writes the new line and syncs
it. `common.read_jsonl` skips a torn or bad line, also one that ends inside
a UTF-8 character. So a log never keeps a bad line in its middle.

`file_lock` stores the owner pid and its process start token. On Linux the
token is the boot id and the start tick, because the start time that `ps`
prints moves when the clock is set. After the stale time (60 s) it takes
over the lock of an exited owner, a lock whose pid now belongs to another
process, and an empty or torn lock file. It never takes over the lock of a
live owner. An empty lock file is taken
over only after 1 s, also when the stale time is 0. The supervisor appends each event to `events.jsonl`
before it saves `state.json`. At start it replays the events that a kill
kept out of `state.json`.

### Journals and Step Markers

Each multi-step operation keeps a step journal (`journal.py`): the file
`<kind>[-<key>].json` in an `ops/` folder.

| Folder | Operations |
|---|---|
| `flows/<flow>/ops/` | the operations of a flow |
| `sessions/<id>/ops/` | the publish of a single run, the resume of the session, the account switch of a resume chain with no flow |
| `<state>/ops/` | a `run --new-worktree` without a flow (its session folder does not exist yet) |

The rule: check the side effect, never repeat it. Each step first looks
for its side effect (a pushed branch, an open pull request, a merge
commit, an answer that reached the runner). When the side effect is there,
the step stores what it found (`how: found`) and does not do it again.
Else it does the work (`how: ran`). Then it writes its marker. A check
that cannot decide (a lookup error) stops the step: the work never runs
after an unclear check.

A journal stores its `params`. A rerun with the same `params` continues
the journal (`resumed: true` in the output). A journal with other
`params` and no marked step is replaced, and `ops.jsonl` records it as
`superseded`. A journal with marked steps is never dropped. The
operation first settles each recorded side effect, then starts again.
When it cannot settle them, it stops with an error and changes nothing.

The operation deletes its journal when it ends. A visible result (a
decision line, a flow record, `session.json`) carries the operation id
`op_id`: a hash of the kind, the key and the `params`. The step that
writes the result looks for its `op_id` first. So a rerun after the delete
logs no second result.

Each operation holds its operation lock (`<kind>[-<key>].lock`, beside the
journal) from the first journal lookup until the journal is deleted. Take
the locks in this order: the operation lock, then `git_lock`, then the story
publish lock. `journal.op_lock` refuses an operation lock inside the other
two.

| Operation | Operation lock | Also held |
|---|---|---|
| `run --new-worktree` | `new-worktree-<hash>.lock` in `flows/<flow>/ops/`, else in `<state>/ops/` | `git_lock` for each git step |
| single-run `publish` | `sessions/<id>/ops/publish.lock` | `git_lock` for the push |
| story `publish` | `flows/<flow>/ops/publish-<sid>.lock` | the story publish lock |
| `design start`, `design worktree` | `flows/<flow>/ops/design-start.lock`, `design-worktree-<sid>.lock` | `git_lock` |
| `run --step` | `flows/<flow>/ops/run-step-<sid>.lock`, until `mark-running` is marked | `git_lock` for the git steps |
| `design merge` | `flows/<flow>/ops/merge-<sid>.lock` | `git_lock` and the story publish lock |
| queue answer | `flows/<flow>/ops/answer-<qid>.lock`, inside the queue lock `questions.lock` | none |
| `resume` | `sessions/<old id>/ops/resume.lock` | `git_lock` for the launch of a story run; the queue lock for `rebind` |
| account switch | `account-switch.lock` in `flows/<flow>/ops/`, else in the `ops/` folder of the first session of the resume chain; it never waits | `sessions/<id>/move.lock` for each session that it moves, and the locks of `resume` inside it. `stop` takes `move.lock` too |
| `flow wake` | `flows/<flow>/ops/wake.lock`, for each change of `wake.json` | none |

**Note:** the table shows which lock each operation takes first. Every
operation takes the other locks inside its operation lock, never before it.

`sessions/<id>/move.lock` is not an operation lock. `stop`, a restart of the
watchdog and an account switch hold it. `stop` also holds `ops/resume.lock`, because the `resume`
child of a killed watchdog goes on. A `stop` waits for the end of a restart, and a check of the
watchdog skips a session that a `stop` holds. The watchdog holds the lock from
its decision to the end of its `resume` child. That child takes the locks of
the `resume` row. `stop` and the watchdog take over the lock of an exited owner
at once.

### The Journaled Operations

| Operation | Journal | `STEPS` |
|---|---|---|
| `run --new-worktree` | `new-worktree-<hash of repo and plan>.json` | `worktree`, `copy`, `commit`, `restore`, `reserve`, `launch` |
| `publish` | `publish-<sid>.json` (story), `publish.json` (single run) | `backlog`, `prepare`, `push`, `record-push`, `pull-request`, `record` |
| `design start` | `design-start.json` | `branch`, `files`, `commit`, `restore`, `push`, `record` |
| `design worktree` | `design-worktree-<sid>.json` | `reserve`, `worktree`, `record` |
| `run --step` | `run-step-<sid>.json` | `reserve`, `launch`, `mark-running` |
| `design merge` | `merge-<sid>.json` | `begin`, `merge`, `table`, `push`, `done`, `cleanup` |
| queue answer | `answer-<qid>.json` | `post`, `log`, `accept`, `save` |
| `resume` | `resume.json` in the folder of the old session | `stop-orphan`, `carry`, `launch`, `rebind`, `record-step` |
| account switch | `account-switch.json` | `stop`, `resume` |
| `flow wake` | `wake.json` in `flows/<flow>/ops/` | `record`, `log` |

**Note:** each row is one operation. A rerun of the same command skips the
marked steps and continues at the first open step. `design publish` has no
journal: `HEAD` of the integration worktree shows the moved epic, and its push
and its pull request check the remote state. The account
switch has its two steps for each session that it moves (`stop-<session>` and
`resume-<session>`), and each poll is a rerun.

### The Runner Receipt

The supervisor delivers an inbox answer in this order:

```
inbox/answer-<qid>.json ─► `sending` line ─► send to the runner ─► `answer` line (receipt) ─► unlink the message
```
**Note:** the inbox message stays until the receipt is logged. A failed
send keeps the message and logs the error.

The `answer` line in the session `decisions.jsonl` is the receipt. When the
supervisor starts, it settles each message that is left in the inbox:

| State after a kill | Action |
|---|---|
| The `qid` has a receipt | Unlink the message. Send nothing. |
| A `sending` line, the prompt is closed by this `qid` | The runner got the answer. Log the receipt with `how: found`. |
| A `sending` line, the prompt is still open | Send the answer again. |
| No receipt, the prompt is closed by another answer | The answer is stale. Send nothing. |

### Resume and Recovery

A kill can leave a lost session: its supervisor is dead (the pid is gone or
belongs to another process), but its status is not `done`, `failed` or
`stopped`. Three parts continue it:

```
AP flow recover ─► one action for each lost part; it only reads the state      recover.py
      │ resume
      ▼
AP resume ─► stop-orphan ─► carry ─► launch ─► rebind ─► record-step           control.py
                                       │ restore_from = the old session
                                       ▼
new supervisor ─► restored state ─► rest of a limit wait ─► the same runner     supervisor/restore.py
```
**Note:** the right side names the module of each part. `flow recover`
finds the work, `resume` starts the session again, and the new supervisor
takes the state of the lost one over.

| Restored from the old `state.json` | Use |
|---|---|
| `restarts`, `attempt` | The counters go on. |
| `stop_after`, `skip_external` | A queued stop and a review skip stay. |
| `limit` | With `handled_by: autopilot`, the supervisor waits until the old `next_retry_at`, then starts the runner; a time in the past starts it at once. With `handled_by: ralphex`, only the record stays. A limit of another account is not restored (the two `session.json` differ for its `tool`, or for each part when it names none). |
| `review_rounds`, `review_revised`, `review_reviewer` | The plan review continues in its round. |
| `epic_file` | The epic path of a design session stays (from `design epic written: <path>` or the result line). |
| `task_log`, `steps` | The report has the work of both supervisors. |
| `router_warned` | The router warning of the run does not come again ("Grouped Updates"). The supervisor holds a warning that ends in `:` up to 2 s for its reason on the next line (a line that the runner wrapped), then posts one event. |
| `login` | The supervisor goes on with the login pause and keeps its first status. A login pause of another account is not restored. |
| `network` | The network wait goes on with its start time. When the network is on, the runner starts at once. |
| `waiting` | It becomes `restored_prompt`. The first prompt of the new runner is the same one (event `prompt-restored`) or another one (`prompt-dropped`). |

**Note:** each row is one part of the state. The supervisor logs the decision
`restored state of <session>` and the event `restored` once.

A session that ended restores nothing. A supervisor that starts again in the
folder of its own lost session restores its own `state.json`.

A resume changes no file of the run folder first: no commit, no rebase and no
plan edit. When a change must come first, the text starts with `exact resume
lost: ` (`uncommitted.RESUME_LOST`): the refusal of `resume`, the `blocked`
action of `flow recover`, and the decision of a supervisor that cannot
continue on the run branch. A restart also does no fetch, pull or merge of
the base. The one file change is the safety section of an old plan ("The
Session Resume").

### The Session Carry

A CLI keeps each conversation in the folder of its account. The step `carry` of
`resume` copies the conversation files to the folder of the new account, before
the runner starts (`sessioncarry.py`). Which files it takes is in "The Session
Files After an Account Change" in `recovery.md`.

```
carry ─► for each file: temp file ─► carry mark ─► publish ─► crash point resume.carry.file
```
**Note:** the mark comes before the file, so a kill leaves no copy without a
mark. The publish call cannot replace a file (`os.link`, on Windows
`os.rename`).

| Part | Rule |
|---|---|
| Step data | `{key}`: the key of the target account. When a rerun has another target, the carry runs again, outside `Journal.step`. A rerun copies no file twice |
| Errors | The carry never stops a resume. Each error becomes a lost line |
| Carry mark | `<state>/quota/carried-<hash of the real path>.json`: the time of the copy. `quota-probe` ignores the older records of that file, because they belong to the old account |
| Time filter | A copy keeps the time of its source, so a second switch also takes it |

**Note:** each row is one rule of the step. The state mirror does not hold the
carry marks.

The decisions have the kind `recovery` and are by `autopilot`:

| Line | Log | When |
|---|---|---|
| `carried the session files to the account <label>: <CLI> N copied, M already there` (key `carried`: the account key) | the old session | Once for each target, when a file is on the new account |
| `exact resume lost: session not on the new account (<reason>)` | the old session | Once for each reason: an unknown store layout, a file that cannot be read or copied, a link in the way, an older copy at the target, an error of the carry, or no file of the executor CLI to copy |
| the same, with `the runner did not find the previous <phase> session` | the new session | The runner prints `previous <phase> session no longer exists`, and the last resume changed the folder of that CLI |

**Note:** each row is one line. A resume that changes no folder logs none of
them. A review CLI with no conversation yet is normal and logs nothing.

### The Account Switch After a Kill

The journal `account-switch.json` has the params `{switch: <id>}` and two steps for
each session: `stop-<session>` and `resume-<session>`. Its data `moves` has one
entry for each session, stored before the first side effect of its move. An entry
with no `outcome` is an open move. Each pass completes the open moves first, also
when the session is not ready any more.

| Crash point | What the kill leaves | The next pass |
|---|---|---|
| `account-switch.begin` | a journal, and a session that still runs | finds the session again and moves it |
| `account-switch.stop-<session>.before` | an open move, and a session that still runs | stops it |
| `account-switch.stop-<session>.done` | a supervisor that is gone | finds that, stops nothing and resumes |
| `account-switch.resume-<session>.before` | the same | resumes on the newest account |
| `account-switch.resume-<session>.done` | a new session with `restore_from` | finds it, starts nothing and writes the outcome |
| `account-switch.end` | a journal in which each move has an outcome | deletes it |
| `account-switch.closed` | no journal | writes `settled` |

**Note:** each row is one point of a kill. No row gives a second stop or a second
resume, because the check of each step looks for its effect first.

- A resume that a kill stopped has its own journal (`resume.json`). The pass
  calls `resume_session` again, and that finishes it.
- A newer switch takes the open moves of the older one over. They end on the
  newest account.
- A busy lock is not an outcome: the move stays open for the next pass.
- A pass writes its outcomes only while its switch id is the stored one.

### The Question of a Lost Session

The runner of a lost session cannot take an answer. Its open queue question
stays open until the resumed runner asks the same prompt again. Two prompts
are the same when the kind, the text and the options agree. The text of a
draft is the draft.

```
kill ────► AP resume ────► first prompt of the new runner ─┬─► same prompt: same qid, new prompt id
 └──────── the gap ────────┘                               └─► other prompt: stale, nothing sent
   the question stays open,
   an answer is kept
```
**Note:** the gap starts at the kill and ends at the first prompt of the new
runner. No time limit makes the question stale in the gap.

| When | The question | An answer (also the recommendation at the deadline) |
|---|---|---|
| The session is lost, its `state.json` still waits on the prompt | open, bound to the old session | kept in the record (`kept_answer`), not sent |
| After `rebind` of `resume`, the new runner has asked nothing | open, bound to the new session; `prompt_id` is empty, `rebound_from_prompt` has the old id and `rebound_prompt` what it asked | kept |
| The new runner asks the same prompt | open, with the new `prompt_id` | sent; a kept one goes out once |
| The new runner asks another prompt, or the session ends | `stale` | never sent |
| The flow stops | `cancelled` | never sent |

**Note:** each row is one state of the gap. A question with a kept answer is
not the head of the queue, so the next question can be shown. The supervisor
checks the queue when its new runner asks, and `rebind` checks it again after
the move: no chat has to look.

An answer in the inbox of a supervisor that died before it sent it is kept
too. `question add` for a prompt that has a question already returns that
question.

### Children That Outlive a Kill

A kill stops the CLI, but not the children that it started. Three children
must finish their work after a kill:

| Child | Label | Its step |
|---|---|---|
| `git worktree add` of `run --new-worktree` | `worktree-add` | `worktree` |
| `gh pr create`, `glab mr create` | `pr-create` | `pull-request` of `publish` |
| the supervisor of a new session | `supervisor` | `launch` of `run --new-worktree`, `run --step` and `resume` |

**Note:** each row is one child that keeps running when the CLI dies. A
rerun of the same command must find its side effect, not repeat it.

The `resume` child of the watchdog (label `resume`) also goes on when the
watchdog is killed. The journal of that `resume` gives one new session.

A killed supervisor leaves its runner behind. The supervisor saves
`child_pid` in `state.json` right after it starts the runner, then
`child_token` (the start token). The `stop-orphan` step of `resume` reads
them:

| The process `child_pid` | `resume` |
|---|---|
| It is gone, or another process has the pid now (another command line, another start token) | Goes on. It signals nothing. |
| Its command line has the runner path and the target (as a whole word), and the token agrees (or no token is stored) | Stops it, waits until it is gone, then starts the new runner. |
| Its command line cannot be read, or the command line and the token disagree | Refuses and starts no runner. The error names the process to check. |
| Its command line has `--no-color` and the target, but not the runner path (a launcher that execs the real runner) | Refuses and starts no runner, unless another start token is stored. |
| It does not stop | Refuses and starts no runner. |

**Note:** two runners never run one plan in one folder. `resume` starts a
runner only when it knows that the old one is gone.

The supervisor saves `spawning: true` before it starts a runner and clears it
with the save of `child_pid`. A kill between the two leaves a runner with no
recorded pid. `resume` then reads all processes. It refuses while one runs the
runner command of the session, or its `--no-color` and target arguments, or when
it cannot read them. It stops nothing.

`common.run_quiet(argv, label=...)` starts a labelled child. It writes the
output of the child to temp files, not to pipes, so the dead parent cannot
stop it with SIGPIPE. The journal stores the pid and the start token of
the child before the child can work:

```
first run:  step ─► do() ─► run_quiet(label) ─► child starts ─► journal stores pid ─► child ends ─► marker
rerun:      step ─► wait until the stored child ended ─► check ─► do() only when check finds nothing
```
**Note:** a rerun at once, while the orphan child still runs, waits for it
first. Then the check finds the worktree or the pull request.

The rerun waits up to 300 s (`journal.ORPHAN_WAIT_S`). After that the step
stops with an error and the journal keeps the child for the next rerun. A
stored pid that now belongs to another process (another start token) does
not count.

On Linux and macOS the child is first a shell that waits for one line from its
parent (`procinfo.GATE`). The parent sends the line after the journal has the
pid. Then the shell becomes the command, with the same pid and start token. A
kill before the line closes the pipe: the shell ends, and the command never runs.
The parent looks for the command as the child will: a relative `PATH` entry counts from the folder of
the child (`procinfo.found_by_child`). A command that is not found has no gate: its start fails at once.

Windows has no such gate. There, a kill after the start of the child and before
the journal stores its pid leaves an orphan that the rerun does not know. Then
the rerun stops with an error: GitHub and GitLab refuse a second request for the
same branch, and `git worktree add` refuses a path that exists. The next rerun
finds the side effect. `flow stop` knows only the Git lock of such an orphan, and
it takes over the lock of a dead process after 60 s.

The supervisor runs for the whole session, so a rerun does not wait for it
to end. Instead, one supervisor runs each session. A supervisor registers
(its pid and start token in `state.json`) under `sessions/<id>/register.lock`.
When another live supervisor registered first, it exits and writes nothing.
`sessions.finish_launch` reads and writes `state.json` under the same lock.
So a rerun that comes before the orphan supervisor registered can start a
second supervisor, but only one of the two starts a runner.

### The Watchdog

The watchdog (`watchdog.py`, `watchdogjob.py`) resumes lost sessions with no
chat and no worker. It also wakes the chat of a limited flow at the reset
("The Wake Record"), and the chat of a flow that nobody watches ("The Idle
Wake-up"). One process serves one state folder. It calls no model and makes no
quota probe: a check reads files and runs Git. Before an idle line, it also
makes one network check.

```
session start ─► guard.json ─► no watchdog runs? ─► detached `watchdog ensure` ─► user job ─► `watchdog run`
                                                                                                   │
        ┌──────────────────────────── one check each 2 minutes ────────────────────────────────────┘
        ▼
account switch that is not settled, live session ─► child `watchdog move <id>`
        ▼
each session ─► live or starts now ───────────► skip
             ─► lost, a rule forbids it ──────► skip
             ─► lost, its folder changed ─────► needs the user: one wake line
             ─► lost, its limit has not reset ► wait: reset + 2 minutes
             ─► lost ─► move.lock ─► budget ──► child `resume <id> --by watchdog`
        ▼
each flow with a conductor record ─► lost, work left, `driver_steps = on` ─► budget ─► detached `flow conduct --by watchdog`
        ▼
each flow with a limit or a wake record ─► arm, wait, send the wake line or cancel
        ▼
each flow with work left ─► idle for 10 minutes ─► send the idle line
```
**Note:** a session start makes the guard record and starts the watchdog. So do
`flow start` and `flow next`, with no guard record. Each check then selects one
action for each session. Then it starts each lost conductor again ("The
Conductor"). Last, it does the two wake passes of the flows.

| Fixed value | Effect |
|---|---|
| 2 min | From one check to the next |
| 2 min | A younger session starts now: it is not lost |
| 2 min | Margin after the reset of an open limit |
| 20 min | Longest time of the `resume` child |
| 3 | Restarts with no progress, then the session is `failed` |
| 3 | Crashes of the child for one session, then no more tries |
| 3 | Starts of a lost conductor that change no step of its record, then `refused` |
| 30 min | From one wake line to the next |
| 3 | Wake lines after the first one, then no more |
| 24 h | The watchdog arms no reset that passed longer ago |
| 30 min | The watchdog ends after this time with no work. A wake line still to send is work. So is a flow that can still get an idle line |

**Which session.** Only a session with a guard record gets a restart. `decide`
in `watchdog.py` holds the rules. A session gets none when:

- a stop request waits in its inbox, or a newer session resumes or replaces it
  (with no `flow.json`, a newer session of the same folder, kind and target
  replaces it)
- its flow is stopped, `done` or finished: a complex flow with `epic.pr` and no
  story with work left, or a simple flow with a `publish` record. A flow with
  `reopened` is finished only when it is `done` ("The Done State")
- its story is `done`, `failed`, `blocked` or `merging`, or was queued again
  after the session started
- its folder or a branch of it is gone, or the folder is on another branch
  (these cases need the user)
- it is a decision model (kind `decide`) that is a restart already
  (`restore_from`): a decision model restarts once ("The Decision Model")

A resume that a kill left open does not count as a newer session: the check
finishes its journal.

**The account.** When the chat changed its account, the watchdog moves the live
sessions too, in a child (`watchdog move`): one pass of "The Account Switch", with the
account that the chat recorded. It does this when the switch is not settled and the
watchdog has the login variables of the session. A lost session needs no pass: its
restart takes the account of the switch, and does not wait for a limit of the old
account.

**The child.** It runs with the account of the session, or with the account of
the chat when the session started under that account. A login or provider
variable (`hostenv.LOGIN_VARS`) that the session did not have is removed:
a detached watchdog has the variables of the chat that started it. For the
same reason, `session.json` holds a short hash of each value (`login_marks`),
and another value refuses the restart.

| Result of the child | The watchdog |
|---|---|
| `session` and no `step_error` | Done: that session goes on |
| Exit code 75 | Tries again at the next check |
| `error` | Refused: one wake line, no more tries |
| A crash, a timeout or no JSON | Tries again, 3 times at most, then refused |
| A login or account variable of the session (`login_vars`, `launch.kept_account_vars`) is missing, or has another value (`login_marks`) | Refused: it starts no child |

**The budget.** `guard.json` holds the count and the progress mark of the
chain: the sessions that `restore_from` links. A resumed session copies both.
The check writes the new count before it starts the child. Progress starts the
count again: a done task, a commit or a finished phase of a run; a finished
phase, the plan file, a review count or an answered question of a planning
session. A `resume` by a worker or the user does not count. A decision model
has no count and no progress mark: its one restart is its budget, and it does
not wait for a usage limit.

The new supervisor emits `supervisor-restarted` and writes one `recovery` line
in the decision log of the flow. The wake line of the watchdog is fixed text
with the flow id only (`control.md`, "Waking the Chat").

**The job.** Its label is `autopilot-watchdog-<hash of the state folder>`.
A state folder in a temp folder gets no watchdog: no job and no detached
process, and `watchdog ensure` and `watchdog stop` fail there. A watchdog that
starts for a state folder that is gone removes its job and ends.

| System | Job | After a kill | At the login |
|---|---|---|---|
| macOS | a LaunchAgent in `~/Library/LaunchAgents` | `KeepAlive` (not after exit code 0) | `RunAtLoad` |
| Linux | a `systemd --user` unit | `Restart=on-failure` | `WantedBy=default.target` |
| Windows | a task of the Task Scheduler, with `pythonw.exe` | it repeats each 5 minutes | a logon trigger |
| Other, or the job is refused | a detached process | none | none |

**Note:** the idle end has exit code 0, so no system starts the watchdog again
after it. On Windows the watchdog removes its task at that end. The next
session start makes it again.

A session start repairs the job when its Python or its driver is gone, or when
the plugin is newer. The older watchdog ends first; its supervisors continue.
An error of a start never fails the session start: `doctor` shows it.

| File in the state folder | Holds |
|---|---|
| `sessions/<id>/guard.json` | the guard record: `follows_chat`, `branch`, `branches`, `restarts`, `mark`, and after a restart `counted`, `crashes`, `refused`, `told` |
| `sessions/<id>/move.lock` | the lock of a stop, a watchdog restart or an account switch; a stop also holds `ops/resume.lock` |
| `watchdog/run.lock` | the watchdog that runs: a second one ends at once |
| `watchdog/state.json` | the last check, for `watchdog status`; `sessions` also lists each flow that a wake pass looks after, under its flow id, and each conductor of the conductor pass, under `conductor <flow>` |
| `watchdog/watchdog.log` | JSON lines: the start, the end and each action once (over 1 MB it becomes `watchdog.log.1`) |
| `watchdog/job.json` | how the watchdog was started: Python, driver, plugin version, method |
| `watchdog/env.json` | `PATH`, `HOME`, `SHELL`, `LANG`, `AUTOPILOT_STATE_DIR`, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` for the job: no secret |
| `watchdog/install.lock` | held by `watchdog ensure`, by `watchdog stop` and at the idle end on Windows |
| `watchdog/errors.json` | the errors of the starts, each one once |
| `watchdog/output.log` | the output of the detached processes |

### The Conductor

The conductor (`AP flow conduct`, `conductor.py`) runs the design stage of a
complex flow with no worker and no chat, when `driver_steps = on`. After
`design start`, the same process runs the story stages ("The Story Stages") and
the end stages ("The End Stages"). A simple flow has its own stages in the same
process ("The SIMPLE Stages"). A kill can stop it at any step. The watchdog then
starts it again, and it continues at the step of its record.

```
flow kind / flow start --kind complex ─► conductlaunch.start ─► detached `flow conduct`
                                                                      │ conductor.lock
                                                                      ▼
                   conductor.json ◄── each step: read the record, find the earlier work, do it once
                         │
   kill ─► dead pid ─► watchdog check (conductwatch) ─► count_restart ─► conductlaunch.start(flow, 'watchdog')
                                                              └─ 3 starts with no progress ─► refused
```
**Note:** the record keeps each step. A new conductor reads it first. So a
restart starts no second design session, decision or design-review question.

| Item | Rule |
|---|---|
| `flows/<flow>/conductor.json` | The record (`conductrec.py`): `pid`, `token`, `state` (`running`, `waiting`, `done`, `stopped`), `stage`, `step`, `design_session`, `superseded`, `handled`, `check`, `explain`, `review_qid`, `ask`, `epic` (Story 12: the pull request of the epic and the question of the epic step: `pr`, `ask`), `stories` (Story 11: the story record of each story: `stage`, `plan_session`, `plan_file`, `run_session`, `superseded`, `ask`, `limit_rule`, `decision`, `failed`: each failed run session with its `run-failed` decisions `refs`, `answered`, `answer`, `retried` and `grant`; Story 12: `ci`, the CI wait, and `fix`, the decision cycle of each event; Story 15: the one story `simple` of a simple flow, "The SIMPLE Stages"), `changes` (Story 13: the progress of the change requests of each story, "Change Requests"), `stop_reason`, `restarts`, `restart_mark`, `refused`. Each change reads it again under `conductor-record.lock` and writes it with `write_json`. The state mirror keeps it |
| `flows/<flow>/conductor.lock` | Held while a conductor runs. A second conductor of the flow prints `conductor: busy` and exits |
| `flows/<flow>/conductor/conductor.log` | The output of the detached process |
| `conductlaunch.start(flow, by)` | The detached start with the rules of `jobs.launch_job`. It returns at once. `flowcmd` and the watchdog call it, so neither imports `conductor` |
| The first record | `flow kind` and `flow start --kind simple\|complex` write the record (`running`, no `pid`) and start the watchdog before the launch. So a launch that fails, or a process that dies before its first step, is a lost conductor that the watchdog starts |
| Claim and lease | The label `driver` (stage `design`, then `design-review`; in the step `stories` `plan` or `run`) and the `worker.json` watch lease of the design session or of each story session. `flow next` shows no `NO WORKER` line for that session. A dead conductor shows one `QUIET WORKER driver` line through the lapsed claim. `flow recover` gives no chat worker for it ("The Story Stages") |
| The watchdog pass | `conductwatch.py`: a record that is not `done`, `stopped` or `refused`, an active flow with work (a complex flow that is not finished, or a simple flow that is not closed), a dead pid and no live holder of `conductor.lock`. The repository of the flow must have `driver_steps = on`. The start is detached, not a timed child (`watchdog.child` cuts a child at 20 min, and a conductor runs for hours). It makes no commit and no fetch, pull, rebase or merge of the base |
| The restart budget | `count_restart` counts each watchdog start. 3 starts in a row that change no step field give `refused`: one `recovery` line in the flow log (it names `conductor.log` and `AP flow conduct --flow <flow>`) and the wake line `autopilot: reattach to flow <flow> (its conductor stopped): run flow next --flow <flow>, then post the missed updates`. Each start that is not by the watchdog clears `refused` and `restarts`. To continue, read `conductor.log`, fix the cause, then run `AP flow conduct --flow <flow>` in the background (it runs until each story ended and the epic step is done: "The Story Stages" and "The End Stages") |
| `has_work` | A conductor with work left, live or lost, keeps the watchdog alive |

A step finds its earlier work before it does it: the design session of the flow
that `superseded` does not name, the decision of the prompt or of the epic file,
the design-review question of the same revision and an open driver question
with the same text. `design start` is journaled: a restart runs it only when its
journal has not finished (`designstart.finished`).

A design session that fails on a long usage limit (`limit.handled_by = agent`)
is not lost. The conductor asks no driver question for it. It logs one note and
waits: the chat wakes at the reset ("The Wake Record") and resumes the session,
and the conductor follows the resumed session.

The conductor exits when the flow becomes `stopping`, `stopped` or `done`, and
when its record becomes `done` (the end rule of "The Story Stages").
`flow stop --after-task` keeps the design session and the story plan sessions
alive. So, before it exits, the conductor gives each prompt that it held for a
decision a safety deadline again (`conductprompt.unhold`, 5 min). The supervisor answers that prompt with
its fallback, the session can end, and the flow becomes `stopped`.

The explanation of the epic (`epicexplain.py`, `<flow folder>/epic-explain.md`)
is a report for the user ("Reports for the User" in `report.md`). The conductor
starts no model for it: it always writes the compact built-in report of step 3
of "Finding explain-summarize" in `hosts.md`.

The key of a prompt in `handled` is `<session id>:<prompt id>:<sha1>`. A resumed
design session counts its prompt ids from 0 again, so the session id keeps its
prompts apart from the old ones.

A `design-format` decision that ends `asked` waits for its question. The next
decision gets the question and its answer in its event text, also when the
timer answered it (`by auto` is not in the user rules of the job).

When `design start` fails and the epic file differs from the accepted revision
(`accepted_design`), the conductor asks no driver question. It goes back to
`design check` and asks the design-review question for the new revision.

The stop path writes the record `stopped`, releases the claim and the lease of
`driver`, and only then calls `flow stop`. A kill between the record write and
`flow stop` leaves a `stopped` record: the watchdog does not start the
conductor again. `flow recover` or a second `flow stop` finishes the stop.

With the key off, nothing starts a conductor and the watchdog starts none
again. A done or stopped flow (`flows.QUIET_STATES`, `flowdone.flow_finished`)
gets no start.

### The Story Stages

After `design start`, the conductor goes on in the same process with the step
`stories` (Story 11, `conductstory.py`). For each ready story it opens the
worktree, starts the plan session, handles its prompts, starts the run and
watches the run to its end. The end stages follow ("The End Stages"). It needs
no worker and no chat.

```
design start ─► step `stories`: one pass of conductstory.conduct, then POLL_S (2 s)
                     │
ready story ─► worktree ─► plan ───────────────────────► run ───────────► ran ─► ci ─► merge
(ready_steps)  open_step   plan session, its prompts,    start_run         │
                           plan check of the plan file      │ failed       │
                                                            ▼              │
                                conductfail: the limit rule or `run-failed`│
                                                                           ▼
story that ended in flow.json (the end rule) ─────────────────────────► ended
```
**Note:** each box is a stage of the story record (`stories` in
`conductor.json`). One pass does one step of each story. A new conductor
continues each story at the stage of its record.

| Stage | The conductor | Next stage |
|---|---|---|
| `worktree` | `steps.open_step` (journaled). A story in `planning` with a worktree keeps it | `plan` |
| `plan` | Finds the plan session of the story (kind `plan`, no mode, `step` of the story, the first of its chain, no session in `superseded`), else starts it (`plancmd.start_plan` in the worktree, with the `cli_args` of `flow.json`). Each prompt goes to `conductprompt` (kind `PLAN`). A `done` session gives the plan file, and `plan check` must give `ready` or `warnings` | `run` |
| `run` | Finds the run session that the run-step journal marked in `flow.json`, else starts it (`runcmd.start_run` in the worktree). A prompt of the run gets one queue question (`conductprompt.ask_run`: policy key `runtime`, the safe answer of the supervisor as the recommendation, none for a text prompt, no model). A `done` run ends the stage | `ran` |
| `ran`, `ci`, `merge` | The publish, the CI wait and the merge: "The End Stages" | `ended` |
| `ended` | Nothing: the story is `done`, `failed`, or `blocked` with no `conflicts` in `flow.json`. A story that is queued again starts at `worktree` with a new plan session (the old one goes into `superseded`) | `worktree` |

**The start.** `flows.ready_steps` gives the stories to start: their
dependencies are done, and at most `MAX_ACTIVE` (3) stories are active. This is
the one "next ready story" path, also after a merge. A quiet or
finished flow starts nothing (`decide.flow_quiet`, `flowdone.flow_finished`).
A story that is `queued` in `flow.json` while its record is in `plan`, `run`,
`ran`, `ci` or `merge` was queued again with no pass in an end state (from
`planning`, or while no conductor ran). It starts at `worktree` with a new plan
session, as an `ended` story does, and waits there for its dependencies and a
free slot.

**The prompts of a plan session.**

| Prompt | The conductor |
|---|---|
| A login prompt, `Continue with plan implementation?` | Nothing: the supervisor answers |
| The draft | The queue question `Accept the plan draft?` (policy key `draft`, recommendation yes), with no model. With an open change request of the user, the draft gets the answer `revise` with the changes, and no question ("Change Requests") |
| The reviewer pick, the findings question | The answer of a rule of the user (`conductrules.review_answer`), logged `by autopilot` with the rule as the reason. No rule, or no offered option: a decision model (event `review-choice`) |
| Each other prompt | A decision model (event `plan-prompt`). `answered` gives the `⏩` line, `asked` the queue question, `gave-up` the driver question (`Try the decision again`, `Stop the story`) |

While a decision runs, the prompt holds its safety deadline (`hold`). The
conductor takes no decision on the scope of a story: a plan that changes the
story text, its `Done when` or its dependencies is critical in the job text of
`plan-prompt` (`decision-model.md`).

**The rules of the user** (`conductrules.py`, open question 21). A rule is an
entry of the flow decision log with `by user` and a text `rule: <name>
[argument]`. The orchestrator writes it with `AP log --flow F --kind decision
--by user --text "rule: ..."`. The newest entry of a name wins, so `rule:
skip-review off` ends an earlier `rule: skip-review`. An unknown name, an
unknown argument and an entry of another sender are no rule. Each decision job
also lists all entries of the user.

| Rule | Effect, with no model |
|---|---|
| `rule: skip-review [on\|off]` | The limit rule below: a run that failed on a long usage limit in the external review starts again with `--external-review-tool=none` |
| `rule: skip-plan-review [on\|off]` | The reviewer pick of a story plan gets `Skip review`; the findings question gets `None` |
| `rule: reviewer claude\|codex` | The reviewer pick gets `Same agent` when the CLI is the executor of the plan session, and `External reviewer` when it is the external review tool. A pick whose default is `Skip review` keeps it |

**A resume.** `AP resume` (by the user, the supervisor or a decision model)
makes a new session with `restore_from`. Each pass reads `guard.newest` of the
plan session and of the run session and stores the new id. A newer run of the
story that is not a resume (`conductfail.newer_run`) is also followed. So the
conductor never reads the old `failed` session again.

**A failed run** (`conductfail.py`): a run session that ended `failed` and that
no newer run replaced. A `stopped` run is in the last row.

| Case | The conductor |
|---|---|
| A long usage limit in the external review (`limit.handled_by = agent`, phase `external review`) and `rule: skip-review` | The limit rule: the run of the same plan starts again with `--external-review-tool=none`, once (`limit_rule` names the new run). The flow log gets one decision `by autopilot` with the rule as the reason. An ended session keeps no `skip_external`, so a resume would run the review again |
| Each other failed run, also a long limit of another kind or with no rule | A decision of the event `run-failed` (subject: the story and the session). `fixed`: the model ran `AP resume`, and the conductor follows the newer run. `asked`: the queue question waits. `gave-up`: its driver question |
| The answer of a `run-failed` question | One follow-up `run-failed` decision for the same session. Its event text holds the question and the answer, and the model applies it. The story record marks `answered` and keeps `answer`, so a restart starts no second follow-up. A stop answer (`Stop the story`, `Stop the flow`) runs the stop path and starts no decision |
| No start left: the retry of `gave-up` or the follow-up is used | One driver question of the story (`Stop the flow`, `Try again`). `Try again` sets `grant`: one more start. A run that fails again is a new failed session with its own decision |
| No start left: the flow budget (`MAX_FLOW_STARTS`, 30) is spent | One driver question of the story (`Stop the flow`, `I resumed the run`) that names `AP resume <session>`: no model can start, so `Try again` would ask the same question again. `I resumed the run` clears it, and the conductor follows the resume. With no resume, the next pass asks again. A resume while the question is open cancels the question |
| A run that ended `stopped` (`AP stop`), with no newer run | One driver question of the story (`Stop the flow`, `I resumed the run`) that names `AP resume <session>`. The conductor never resumes a run that the user stopped and starts no decision for it. A run that a batch of change requests stopped gets no question: the batch resumes it ("Change Requests"). A resume while the question is open cancels the question, and the conductor follows the new run. A resume also wins over a timer answer `Stop the flow` |

A long limit of another kind needs the user: the conductor resumes no run at
the reset, and in this mode no chat may run to do it ("Long Limits" in
`limits.md`). The job text of `run-failed` asks the user with the
recommendation `Resume after the reset` and never waits in the model. The
backlog item `20261210-autopilot-conductor-resume-limit-at-reset.md` records
the gap. A plan session with a long usage limit gets no question: it waits for
its resume after the reset.

**The driver questions of a story.** A refused worktree, a start that fails,
a plan that `plan check` refuses, a lost plan session or a stopped run gets one
driver question of the story (`Stop the flow`, and `Try again`, `Plan again` or
`I resumed the run`). Its text is fixed and holds ids only. Only that story
waits for its answer. `Plan again` puts the plan session into `superseded`, so a
new one starts. Each other answer runs the stop path. The end stages have their
own table of questions ("The End Stages").

**The claim.** The conductor holds one claim of the label `driver` with no
step: the stage is `plan` while a story plans and no story runs, else `run`.
`flow status` shows it. The `worker.json` watch lease of the newest plan or run
session of each story goes through `conductlease` (`watch_set`, `end_all`), so
`flow next` shows no `NO WORKER` line for these sessions.

**The end rule.** A record in a `conductrec.FINAL` state (`done`, `stopped`) is
never started again. So the record is `done` only when each story ended in
`flow.json` (`conductend.ended`): it is `done`, `failed`, or `blocked` with no
`conflicts`. The note `the stories ran` is written once. A story that is
`blocked` with `conflicts` waits for its merge, so it keeps its stage.
While a story is not terminal, the step stays `stories` and the state is
`waiting` (`running` when a story record changed in the pass), and the process
polls. A story in `ran`, `ci` or `merge` goes on in the end stages, and a
queued story waits for its dependency. A `done` story that is still in an end
stage keeps the record open until `conductend.close` ended it. A killed
conductor in the state `waiting` is still `pending` for the watchdog.
The rule reads `flow.json` again after the pass: a story that a merge
ended during the pass gets the stage `ended` before the record is `done`.
A failed story that the user queues again after the record is `done` starts no
conductor. `flow recover` gives it to a chat worker while the flow is `active`.

**The claim readers.** A reader that treats a lapsed claim or an unwatched
session as a lost chat worker checks `conductrec.owns` first: `driver_steps` is
on and the record is not `done` or `stopped` (a live or lost conductor, also a
`refused` one). For such a flow:

| Reader | Result |
|---|---|
| `flow recover` (`recover.py`) | No item for a part of the flow, only its `why`. A `refused` record names `conductor.log` and `AP flow conduct`. The items of the chat stay |
| `handoff.needed` | Skips the label `driver`. `flow handoff --worker driver` is refused |
| `flow next` (`flowwatch.conducted`) | One `QUIET WORKER driver` line for a lost conductor, and no `NO WORKER` line for its sessions |

The watchdog starts a dead conductor again (`conductwatch`); no chat worker
does.

**Kill safety.** Each step reads the story record and `flow.json` first and
finds its earlier work: the worktree of a story in `planning`, the plan session
that `superseded` does not name, the run session of the run-step journal and
each decision of the same subject. So a kill and a restart start no second
plan session, run or decision. The conductor reads the sessions through their
`state.json` only and waits with `time.sleep(POLL_S)`. It starts no model of
its own and calls no `wake.deliver`.

### The End Stages

A story whose run is `done` goes through the end stages (Story 12,
`conductend.py`): the publish, the CI wait and the merge. After the last story,
the epic step opens the pull request of the epic and ends the flow. No worker
and no chat do this work. A model runs only for failed checks and for a merge
conflict.

```
run done ─► ran ─ publish ─► ci ─ checks pass ─► merge ─ design merge ─► ended ─► the next ready story
             │                │ failed           ▲ ▲ │ conflict              ▲
             │                ▼                  │ │ ▼                       │
             │            `ci-failed` ─ fixed ───┘ │ `merge-conflict` ─ fixed ┘
             └─ no request tool ───────────────────┘

each story `done` ─► the epic step: design publish ─► flow `done` ─► record `done`
```
**Note:** `ran`, `ci`, `merge` and `ended` are stages of the story record in
`conductor.json`. `ci-failed` and `merge-conflict` are decision models. One pass
does one step of each story, so a story that waits never holds another one.

| Stage | The conductor | Next stage |
|---|---|---|
| `ran` | `AP publish` of the run in the story worktree (`publish_story`), once: the final fields of a publish of this run in `flow.json` skip it. With no request tool for the host (no `gh` or `glab`, or another host) there is no pull request and no CI wait, with a note in the flow log | `ci` or `merge` |
| `ci` | One lookup of the checks when it is due (`conductci.poll`). `passed`, `none` and `merged` end the stage. `failed` starts the fix cycle `ci-failed` (`conductfix`), and its `fixed` ends the stage with a new CI record. `manual`, `closed` and `unknown` ask one driver question | `merge`, or `ran` for a commit that is not published, also one that is only on the remote |
| `merge` | `design merge` outside the story worktree (`merge_story`). A conflict starts the fix cycle `merge-conflict`. A story that is `done` waits for the end of its decision model, gets its cleanup once more and ends | `ended` |

`design start` refuses a repository with no request tool. So the path with no
pull request runs only when the tool goes away after the start of the epic.

A story can also go back. A newer run of the story (the user resumed it, or
started one) sends it to the stage `run` (`follow_run`). A branch with a commit
that no publish recorded (`unpublished`), or a publish that a kill stopped
before its request, goes to `ran`: the merge takes the published commit only.

The checks belong to the head of the request on the host. So before the merge
the conductor also compares the story branch on the remote with the published
commit (`conductpush.pushed_elsewhere`). A fix that the user pushed from another clone, or a
remote that Git cannot read, sends the story to `ran`. There `fast_forward`
takes the newer commit into the story worktree, and the conductor publishes it
and waits for its checks. It makes no commit of its own. If no fast-forward is
possible, the story asks the driver question `publish`. The stage `merge` makes
the same check before each new merge (`conductpush.behind`): the user can push a
commit while its question waits, and the publish of a fix model can stop before
its request. A commit that the epic on the remote already has is no newer one.

The user can also merge the request of a story on the host. Then the remote has
a commit that the integration worktree does not have. So with `driver_steps = on`,
`design merge` first takes the new commits of `epic/<slug>` from the remote
(`epicmerge.take_remote`), as a fast-forward only. Then it ends the story as
each other merge does. If no fast-forward is possible, it refuses the merge and
changes nothing.

The same is true for a story with a merge conflict: the user can resolve the
conflict in the request and merge it on the host. Then the epic on the remote
has the published commit (`conductpush.in_epic`), and `design merge` ends the
story. The conductor looks for this when no fix cycle is open, before each
attempt of `merge-conflict` and before its limit question. So no model starts
for the merged work, and the story gets no second request. A commit that a fix
model left in the story worktree stays there: the cleanup keeps the worktree.
A squash merge leaves no such commit, so the fix cycle goes on.

**A lost network.** A publish or a merge that fails with no network asks no
question (`conductpush.offline`): the timer of the question would stop the flow
of a user who is away. The flow log gets one note with the problem, and a later
pass tries again. The network is off only when the address of the remote
(`remotes.connect_url`: its own scheme and port) does not answer and Git cannot
read the remote. Each other refusal asks. The epic step uses the same rule.

A newer run, a requeue (`design step <id> --state queued`) and an end with no
merge (`failed`) take the story away from its fix cycle (`release`). The
conductor then stops the decision model that still runs, because it would
commit in the worktree of the new work. It also cancels the open questions.

A story that waits for its checks stays `running` in `flow.json`. So it keeps
its slot of `MAX_ACTIVE` (3). A story with a merge conflict is `blocked` and
holds no slot.

**The result of the checks** (`conductci.py`). The lookups, their times and the
results are the ones of "The CI Wait". The record is `ci` of the story record
({url, t, checks}), so a conductor that starts again goes on with the same wait.

| Result | When | The conductor |
|---|---|---|
| No result | A check still runs, or no lookup is due (about one each minute) | Looks again in a later pass |
| `passed` | Each check ended, and none failed | The merge |
| `none` | No check started in 5 minutes | The merge |
| `merged` | The request is merged on the host | The merge |
| `failed` | Each check ended, and one or more failed | The fix cycle `ci-failed` |
| `manual` | A GitLab pipeline waits for a manual job | The driver question `ci-other` |
| `closed` | The request is closed with no merge | The driver question `ci-other` |
| `unknown` | 10 lookups in a row failed, and the network was on | The driver question `ci-other` |

**The fix cycle** (`conductfix.py`, open question 22). One attempt is one
decision model ("The Decision Model"). The second start of `decide` for a lost
result is inside the same attempt. A cycle has at most two attempts
(`ATTEMPTS`). Both events use the same rules:

| The end of an attempt | The conductor |
|---|---|
| `fixed` | Goes on: the driver checked that the new checks pass, or that the story is merged |
| `asked` | Waits for the queue answer. `Stop the story` and `Stop the flow` run the stop path. Each other answer goes into the text of the next attempt |
| A `fixed` that the real state refutes: the checks of the fix failed (`checks`), or the story is not merged (`no-merge`) | Starts the next attempt with no question. So a flow with no user present uses both attempts |
| A `fixed` whose checks need the user (`manual` or `closed`) | Starts no attempt: no check failed. The story gets a new CI record and a new cycle, so the next read of its checks asks `ci-other` |
| A `fixed` whose checks have no result one hour after the end of the model: they still run (`pending`), or no lookup was possible (`lookup`) | Asks no question, because no check failed. The story gets a new CI record in the same cycle, and the CI wait goes on with its own rules (`LATER`). Checks that fail then use up the attempt |
| `gave-up` | Waits for the driver question of the decision. `Try the decision again` reads the real state again: checks that pass now end the cycle, checks that need the user now ask `ci-other`, else the next attempt starts. Each other answer runs the stop path |
| No attempt is left, the question of the model has no answer, or the flow budget (`MAX_FLOW_STARTS`, 30) is spent | Asks the limit question of the story (`ci-failed` or `merge-conflict`). `Try again` starts a new cycle of two attempts |

A conflict that the user resolved and published merges with no decision, when no
cycle is open.

**The driver questions.** Each one has the options `Stop the flow`
(recommended) and `Try again`. Its text is fixed: ids and the result class only.
The flow log holds the problem. Only that story waits for the answer.

| Question | Why | `Try again` does this first |
|---|---|---|
| `publish` | `AP publish` was refused, it recorded no request to merge, or the story worktree cannot take a newer commit of the remote | Nothing: the next pass publishes again |
| `merge` | `design merge` was refused | Nothing: the next pass merges again, or publishes a newer commit of the story first |
| `ci-other` | The result is `manual`, `closed` or `unknown` | A new CI record: the checks are read again |
| `ci-failed` | The limit of the fix cycle | A new cycle and a new CI record |
| `merge-conflict` | The limit of the fix cycle | A new cycle. A newer commit of the story, or one whose publish did not end, is published first |

**The epic step.** Before the record is `done`, `conductend.epic` ends the
epic. With each story `done`, it runs `design publish` once, with the text of
`conductpr.py` and no model. The publish makes the flow `done`, so `flow next`
ends with `FLOW done`. A story that is `failed` or `blocked` gives no pull
request: the flow log gets a note, and the flow stays `active`.

| Problem | Driver question | The answers |
|---|---|---|
| `design publish` was refused, or a live session keeps the published flow open | `epic-publish` | `Stop the flow` (recommended) runs the stop path. `Try again` runs the open part again |
| The publish opened no pull request (for example, no `gh`) | `epic-no-pr` | `Finish with no pull request` (recommended) makes the flow `done`, after the end of its live sessions and open questions. `Try again` publishes again |

The question is in the record field `epic` ({pr, ask}), not in `ask`. While it
waits, each pass looks at the live sessions again. After the last one ended, the
flow is `done` and the question is cancelled. A publish that has the last merge
(`flowdone.epic_published`) does not run again, also after a restart.

**Kill safety.** `publish`, `design merge` and `design publish` are journaled,
and each pass reads `flow.json` again. A publish of the newest run that ended is
skipped, and a story that is `done` merges no more. The stage and the CI record
change in one write. A start of a decision first looks for a decision that is
newer than the last one of the record. So a kill in each stage gives no second
publish, merge, decision or epic pull request.

The test-only variable `AUTOPILOT_END_STAGES=off` switches the end stages off
("Test-Only Hooks").

### The SIMPLE Stages

A SIMPLE flow is one plan, one run and one pull request, with no epic. With
`driver_steps = on`, the same conductor runs it from its task or its plan file
to its publish (Story 15, `conductsimple.py` and `simpledecide.py`). It needs no
worker and no subagent. The user only answers the questions of the flow. With
the key off, the SIMPLE worker of `worker.md` runs the flow, and nothing of this
part is at work.

```
flow kind / flow start --kind simple ─► conductor ─► conductsimple.conduct: one pass, then POLL_S (2 s)

plan ─► explain ─► decide ─► run ─► publish ─► flow `done` ─► record `done`
 │         ▲          │        │        │
 │         │          │        │        └─ refused ─► driver question
 │         │          │        └─ failed ─► decision `run-failed`
 │         │          ├─ `Stop here` ─► the stop path
 │         │          └─ `Revise the plan` ─► decision `plan-change` ─► plan check ─┐
 │         └────────────────────────────────────────────────────────────────────────┘
 └─ the runner cannot use the plan ─► driver question
```
**Note:** the first five words of the long line are the stages of the story
record. One pass does one step. A new conductor continues at the stage of the
record. With `decide = 0`, the flow goes from `plan` to `decide` at once.

**The virtual story.** The conductor keeps the flow as one story with the fixed
id `simple` (`simplestory.SIMPLE_ID`) in the `stories` of `conductor.json`. The
`steps` of `flow.json` stay empty. So the story code of an epic also serves this
flow: the prompts, the failed runs, the repairs and the change requests. A path
that reads `steps` uses `simplestory.step_of`, `worktree_of`, `story_ids` and
`of_story`. Texts for the user say `the flow`, never `story simple`.

| Stage | The conductor | Next stage |
|---|---|---|
| `plan` | A flow with a task gets one plan session in the flow repository, with the runner flags of `flow start`. Its prompts follow "The Story Stages". A flow with a plan file (`flow start --plan`) gets no session. Then `plan check` must give `ready` or `warnings` | `explain`, or `decide` with `decide = 0` |
| `explain` | Finds the place of the run (`AP place`), writes `plan-explain-<n>.md` and asks `Implement the plan now?` once | `decide` |
| `decide` | Waits for the answer and acts on it (the table below) | `run`, or `explain` for a new round |
| `run` | Starts `AP run` in the chosen place with the runner flags of the flow (`runcmd.start_simple_run`), and watches it as the run of a story: its prompts, a resume, a failed run (`run-failed`) and the limit rule | `publish` |
| `publish` | `AP publish` of the run that ended `done`, once, with the text of `simpleexplain.pr_body`. Then the flow is `done` | None: the record is `done` |

**The explanation.** The driver writes it with no model (`simpleexplain.py`, open
question 30), in the compact built-in layout of "Finding explain-summarize" in
`hosts.md`. Reports for the user: see "Reports for the User" in `report.md`. The
file `<flow folder>/plan-explain-<n>.md` is the details file of the question.
Each round has the next number, so the user always reads the plan as it is now.
The user can ask the chat for `explain-summarize` after that.

**The implement question.** Its policy key is `decide`, and its options are the
usable places of `AP place`, then `Revise the plan` and `Stop here`. The reason
names the folder, the files that move there and a place that is not possible.

| Answer | The conductor |
|---|---|
| The recommended place (also the answer of the timer) | Starts the run with the `run_args` of this place. The record keeps the places of the question, so an answer means the place that the user saw |
| The other place | Starts the run there. The question has this option only when the place is usable |
| `Revise the plan` | One round. The text of the answer says what must change. With no text, a question with no timer asks for it. One `plan-change` decision changes the plan, the plan check runs again, and the user gets a new explanation and a new question. The user can do this again and again. After the start of the run, only a change request changes the plan ("Changes of a Simple Flow") |
| `Stop here` | Runs the stop path. The flow log names the plan and the command `AP run --plan <plan>`, which runs it later |
| No answer (the question was cancelled) | Asks again: nobody agreed to the run |

In a round, the model can ask the user one question. A second question, no
answer or `Drop the change` ends the round with no change, and the implement
question comes again.

**No implement question.** With `[timeouts] decide = 0` there is no explanation
and no question. The conductor takes the recommended place and writes one
decision `by auto` with the reason `decide = 0`. `flow next` shows it as a `⏩`
line. When no place can hold the run (`recommended: null`), one driver question
has no recommendation and no timer. The user corrects the checkout and replies.

**The driver questions.** Each one has the option `Stop the flow`, which is the
recommendation except for `no-place`. Its text is fixed and holds ids only. The
flow log has the problem.

| Question | Why | The other option |
|---|---|---|
| `plan-start`, `run-start` | The session did not start | `Try again` |
| `plan`, `plan-file`, `plan-revise` | The runner cannot use the plan of the session, the given file or the revised plan; `plan` also for a lost plan session | `Plan again`: a new plan session starts from the task |
| `no-place` | No place can hold the run | `Try again`, or free text |
| `run-failed` | No decision start is left for the failed run | `Try again` |
| `run-budget`, `run-stopped` | The flow budget is spent, or the user stopped the run | `I resumed the run` |
| `publish` | `AP publish` was refused | `Try again` |

**The end.** The flow ends at the publish (open question 31): no CI wait and no
merge. The user merges the request. Then `flow cleanup` removes the worktree of
the run and its branches. The flow also ends with a push only, with no `gh` or
`glab`, and with no remote. A publish that fails with no network asks nothing,
and a later pass tries again. While a session of the flow is live, the close
waits for a later pass, with no second publish. A run that did not end `done` is not published: the backlog item
`20261211-autopilot-simple-draft-of-failed-run.md` records a draft for it.

**No runner gate.** The flow uses only the plan mode and the run of the runner.
So a runner that is too old for an epic still runs it.

**Kill safety.** Each stage finds its earlier work first:

- `plan` and `run` look for a session of the flow that the record does not name.
  `run` also looks for an open new-worktree journal.
- `explain` looks for the question with the same text and the same details file.
- `publish` looks for the publish in `flow.json` and in the log of the run session.

So a kill in each stage gives no second plan session, question, run or publish.
A kill after the publish and before the close leaves the flow `active` with a
`publish`. The watchdog starts the conductor again, and it only closes the flow.

### The State Mirror

The driver copies the records of each flow and session into
`<git common dir>/autopilot-mirror/`, with the layout of the state folder
(`mirror.py`). A lost state folder then comes back from the Git folder
("A Lost State Folder" in `recovery.md`).

| Folder | Mirrored |
|---|---|
| `flows/<flow>/` | `flow.json`, `questions/`, `decisions.jsonl`, `backlog.json`, `ops/`, `seen.json`, `accepted-design.md`, `backlog/`, `wake.json`, `conductor.json`, `changes.jsonl`, `epic-explain.md`, each `plan-explain-<n>.md`, `pr-body.md`, each `decisions/<id>/` folder of a decision model (`job.md`, `out/result.json`, `decision.json`) and each `changes/<id>/` folder (the plan of each story before the change) |
| `sessions/<id>/` | `session.json`, `state.json`, `decisions.jsonl`, `guard.json`, `switch.json`, `chat-account.json`, `ops/` |

Leases, locks and the `watchdog/` folder are not mirrored. `cli` imports `mirror`, which puts its
functions into the hooks of `common`: `on_written` (after `atomic_write`),
`on_appended` (after `append_jsonl`), `on_removed` (before the driver
deletes a journal or a session folder) and `on_missing` (a flow or session
folder with no `flow.json` or `session.json`). `common` and `journal` never
import `mirror`. A line of a log is appended to the mirror log, so a new
short log never replaces the long one. A mirror error never fails the
state write.

### A Loss Under a Live Run

About once a second the supervisor checks `session.json`, `output.log`, the
`flow.json` of its flow, and the folders that it runs in
(`supervisor/survive.py`).

| Loss | What the supervisor does |
|---|---|
| State records | The runner keeps running. The records come back from the mirror, else the supervisor writes its session records from memory. It makes `inbox/` again, opens `output.log` again and writes the shims again when they are gone. It reports one `state-restored` event. |
| State folder that cannot be written again | It stops the runner and sets `failed`. |
| Worktree | It reports at once, stops the runner, sets `failed`, logs a `recovery` decision and starts no new attempt. |

After the run ends, the supervisor works in the common Git folder, so
Windows can remove the worktree.

A blocked `wait`, `next`, `flow next` or `question wait` also goes on after a
loss: it restores the records from the mirror and writes its lease again.

### Test-Only Hooks

Ten environment variables exist for the tests only. They are not user
settings: no `SKILL.md`, no `--help` text and no config template names
them.

| Variable | What the tests use it for |
|---|---|
| `AUTOPILOT_CRASH_AT=<point>` | End the process with `os._exit(137)` at the crash point `<point>`, like a SIGKILL: no `finally` block runs and no lock is released. The points are `<kind>.begin`, `<kind>.<step>.before`, `<kind>.<step>.done`, `<kind>.end` and `<kind>.closed` (`journal.crash_points`), `state-write.tmp`, `state-write.renamed`, `event.logged`, `inbox.sending`, `inbox.sent`, `inbox.receipt`, `design-publish.moving`, `design-publish.moved`, `design-publish.pushed`, `design-publish.opened`, `change.revised`, `change.committed`, `change.resumed` ("Change Requests"), `resume.carry.file`, `watchdog.restart.decided` (the restart is counted, the child is not started), `watchdog.restart.done` (the child ended) and `proc.<label>.started`: `proc.worktree-add.started`, `proc.pr-create.started`, `proc.supervisor.started`, in the watchdog `proc.resume.started` and, in the supervisor, `proc.runner.spawned` (its pid is not saved yet) and `proc.runner.started` (the child keeps running). |
| `AUTOPILOT_LOCK_STALE=<seconds>` | The stale time of `file_lock`, so the next run takes over the locks of a killed run at once. |
| `AUTOPILOT_LOGIN_CHECK_S=<seconds>` | The time from one login status check to the next in a login pause. |
| `AUTOPILOT_HOLD_S=<seconds>` | How long `flow next` holds routine updates back. |
| `AUTOPILOT_CI_POLL_S=<seconds>` | The time from one lookup of CI checks to the next. |
| `AUTOPILOT_CI_NONE_S=<seconds>` | How long a CI wait waits for the first check before it has the result `none`. |
| `AUTOPILOT_END_STAGES=off` | The conductor runs no end stage (publish, CI wait, merge): a story stays in the stage `ran`, and a simple flow in the stage `publish`. It works for a state root in a temp folder only. `tests/autopilot_fence.py` sets it for every test and every child process; a test of the end stages removes it. |
| `AUTOPILOT_MIRROR_FENCE=<folder>` | The driver reads and writes a state mirror only in a Git folder below `<folder>`. `tests/autopilot_fence.py` sets it to an empty folder, so the mirror is off; the mirror and kill tests set it to the folder of their temporary repository. The runner environment sets it too. |
| `AUTOPILOT_NET_CHECK=<on or off>` | The fixed result of the network check, with no connection: `on` means that the check passes, `off` that it fails. With no value, the real check runs. `tests/autopilot_fence.py` sets `on` for every test and every child process. |
| `AUTOPILOT_WATCHDOG=off` | The driver starts no watchdog, and it makes, changes and removes no user job of it. `tests/autopilot_fence.py` sets it for every test and every child process. A state root in a temp folder gets no watchdog either, with or without this variable. With this variable, a watchdog process works on a state root in a temp folder only. |

The kill matrix (`tests/test_autopilot_kill.py`) runs the real CLI with
each crash point. It checks that the state is sound, runs the command
again with no kill, and compares the end state with a run that had no kill.
For a `proc.<label>.started` point it runs the command again in two ways:
at once while the orphan child still runs (a slow fake `git` or `gh`), and
after the child ended. It stops the orphan children at the end of each case.

### Add a Journaled Operation

Stories 6, 7 and 9 use the journal for the account switch, the session
carry and the wake-up arming. To add an operation:

1. Declare its `STEPS` tuple. Give each step one side effect.
2. Get the folder with `journal.ops_dir(flow=...)` or `journal.ops_dir(sdir=...)`.
3. Take `journal.op_lock(folder, kind, key)` before the first journal lookup.
   Take `git_lock` only inside it.
4. Call `journal.begin(folder, kind, key, params=..., steps=STEPS)`. Put in
   `params` only the values that name the operation. Store other values with
   `j.store(...)`. Give a `reconcile` function when an older run with other
   `params` can have marked steps.
5. Run each step with `j.step(name, do=..., check=...)`. `check` returns
   data when the side effect is there, `None` when it is not, and raises
   when it cannot tell. Start a child that must finish its work after a kill
   with `common.run_quiet(argv, label=...)` inside `do`: the journal stores
   its pid, and a rerun waits for it before `check`.
6. Put `j.op_id` into the visible result. The step that writes the result
   first looks for that `op_id`.
7. Call `j.finish()` inside the lock.
8. Add the operation to the kill matrix with `journal.crash_points(kind, STEPS)`.

## The Completed Epic

The runner moves a finished plan to `completed/`. `design publish` does the same
with a finished epic (`designmove.py`), on `epic/<slug>` and before the push. So
the final pull request brings the move to the base branch.

```
docs/designs/<file>.md ──► git mv ──► docs/designs/completed/<file>.md
                                        │
         correct the links ──► one commit ──► the new path in flow.json ──► push
```
**Note:** one commit holds the move and the new links. Then the flow records the
new path.

| Rule | Detail |
|---|---|
| When | Every story is `done`. A draft publish moves nothing |
| Which epic | One in `docs/designs/`. An epic in another folder stays there |
| Links to the epic | Corrected in `docs/designs/README.md`, the plans folder and `docs/backlog/` (`.md` files): a path from the repository root, or from the folder of the file. A URL stays |
| Links in the epic | A relative link to a file or folder that exists gets its new path |
| `flow.json` | The new path in `design`, `epic` and `accepted_design`. So a later `design start` takes only the new path |
| An edit with no commit | In the epic, or in a file that names it: an `error` that lists the files. Commit or restore them, then publish again |
| After a stop | Run `design publish` again. With no commit yet, it takes the changes of the stopped move back and moves again. After the commit, it only records the path |

## The Done State

A flow whose work is finished is `done` (`flowdone.py`). It needs no watcher.

```
          design publish · publish · flow done
 active ───────────────────────────────────────▶ done
   ▲                                               │
   └──────────── a runner starts in it ────────────┘
                 (`reopened` in flow.json)
```
**Note:** the publish ends the flow. A new runner, also one of `resume`, opens it
again.

| What ends the flow | When |
|---|---|
| `design publish` | Every story is `done`, and the final pull request exists |
| `publish` of a SIMPLE flow | The status of the run is `done`, and the publish ended. This counts for mode `pr`, `push` and `off`, for a repository with no remote or no request tool, and for a run with no new commit |
| `flow done` | At once |

A `failed` or `stopped` run does not end its flow, also with a draft pull
request. A failed push, a pull request that was not created and a publish that
stops with an error do not end it either: run the publish again. A flow with a
live session, and a `stopping` or `stopped` flow, does not become `done`.

| Part | What a `done` flow changes |
|---|---|
| `flow next` | Prints the last news and `FLOW done`, and ends at once |
| Hooks | Ask for no watcher, and report no missing watcher |
| Supervisor | Sends no wake line, and does not linger |
| Watchdog, wake-up, account switch | Restart, wake and move nothing |
| `flow recover` | Gives no item |

A launch opens a `done` or finished flow again, before its supervisor starts.
The flow is `active`, and `flow.json` gets `reopened` (the time). An old `publish`
or `epic.pr` record then does not make it finished, so the new run has a
watcher, a restart and a wake-up.

The end also counts up `ends` in `flow.json`, and each question keeps the count
that it saw (`flow_ends`). An open question with a lower count is cancelled on
the next queue call, also after the flow opens again: nobody acts on its answer.
An answer that a kill stopped does not change that: its journal only closes.

The end writes its time too (`done_at`). A run whose launch began before that time
keeps the conductor of a simple flow: its record goes back to `running`, and the
watchdog starts it. The record is written before `flow.json`, so a kill between the
two leaves the flow `done`, and the next launch does both again. A run that starts
after the end has no conductor. The rule holds also when a question opened the flow first.

Two rules of the conductor ("The End Stages") keep a flow with an `epic.pr`
record open too:

- It sets `reopened` before it asks a question of the epic step. Else the
  question wakes no chat, and the watchdog starts no lost conductor.
- A story with a merge conflict is work left while the record of the conductor is
  not `done` or `stopped` (`conflict_open`). Else an early draft pull request of
  the epic would end the fix cycle of the conflict.

## Clean-up of Merged Work

`design merge` (a story) and `flow cleanup` (the run of a SIMPLE flow) remove
what a merge made useless.

```
checks ──all pass──▶ git worktree remove ──▶ git push --delete ──▶ git branch -d
  │                  (no --force)            (lease on the tip)        │ refused
  └─one fails──▶ nothing is removed                                    └──▶ branch stays
                 (`recovery` decision)                                      (`note` decision)
```
**Note:** the checks come first, so a clean-up removes nothing that can hold work.

| Check that keeps everything |
|---|
| the worktree has changes or untracked files |
| a live session of the flow works in the worktree |
| the command itself runs inside the worktree |
| the folder does not have the branch checked out, or another flow owns the branch |
| the remote cannot be read, or the remote branch tip is not merged |

An untracked config copy (`.ralphex/config`, `.agrouter/config`,
`.autopilot/config`, `.ralphex/scripts/`) that is equal to the file of the
source checkout does not count: the driver deletes the copy first. An
untracked runner log (`.ralphex/progress/`) does not count too. Before the
removal, the driver copies a router log that is inside the worktree to each of
its sessions (`router-kept.log`), so the report keeps the models.

The result (`cleanup`) holds `removed`, `done`, `worktree`, `branch`, `remote_branch` and
`local_branch` (`deleted`, `gone` or `kept`) and `kept` (the reasons). A story
records `worktree_removed: true`. A refusal is never an error of the command:
fix the cause and run the same command again.

## The Wake Targets

The supervisor, the watchdog and the nudge of a question send a wake line to
the owner chat. One helper (`wake.deliver`) tries the targets in this order:

```
tab of the chat ──fails or none──► orca agent send <agent id> ──fails or none──► notification
```
**Note:** the line goes to the first target that takes it. A missing or failed
command goes to the next one.

| Record | Holds | Written by |
|---|---|---|
| `tab` | the terminal pane that can be typed into | `flow start`, `flow next`, `next`, `wait` |
| `agent` | the Orca chat id (`ORCA_AGENT_SESSION_ID`) and the full path of `orca` | `flow start`, `flow next` (`flow.json` only) |

`flow wake --fire` writes both records of a flow too.

The record keeps the path of `orca`, because the supervisor and the watchdog
have no `ORCA_*` variable. A new chat replaces both records, also with
nothing, so no line goes to the pane of an earlier chat. A call of the same
chat with no target keeps them. The line holds fixed text and ids only.

### The Wake Record

`flows/<flow>/wake.json` records when the chat of a limited flow must wake
(`wakeplan.py`).

| Key | Holds |
|---|---|
| `at` | The wake time in epoch seconds: the limit reset plus 2 minutes |
| `reset` | The reset time of the limit that the wake-up is for |
| `reason`, `by`, `armed` | Why, who (`chat` or `watchdog`) and when it was armed |
| `account` | The account of the chat at that time, with no token |
| `cli`, `session` | The tool and the session of the limit episode; null with no episode |
| `sends` | The times at which the wake line was sent |
| `taken`, `fired` | When a chat took it, and when a fire ran; null while it waits |
| `handled` | The reset times that are settled; a new wake time keeps them |

The record is pending while it has a time, no chat took it and no fire ran.
Of the open limit episodes of the flow, the last reset up to `at` gives
`reset`, `cli` and `session`. With no such reset, `reset` is `at` minus the
margin, and the newest episode gives `cli` and `session`. A chat takes a due
wake-up only with a watch that started after `at` (`wakeplan.take`), so an old
watch of a limited chat takes nothing. The first fire takes it too
(`wakeplan.fire`).

**The chat.** `flow next` and `flow wake` give the chat its part of the
wake-up.

```
flow next: LIMIT ─► flow wake --at ─► host wake tool ─► flow next: WAKE ─► flow wake --fire
                                                                             │
                                          limited ─► new `at` (set the tool again)
                                          free    ─► record fired ─► flow recover plan
```
**Note:** the watchdog below is the fallback when the chat or its wake tool does
not act.

`flow next` asks for a wake-up (`wakeplan.to_arm`) while the chat armed none.
It takes the first reset to come: of the open limit episodes with a reset time,
and of a pending record that the watchdog armed. A settled reset, a limit that
the session leaves for another account and a stopped flow give no line. While
the chat has a wake-up that waits, only a limit that is over before it gives a
line. The later limit stays open, so it comes again after the fire.

Only a flow has a wake record: a run with no flow gets no wake-up.

Two limits of a flow get no wake-up either. A limit with no `resets_at` (only text such as
`resets 3pm`) and no disk record of the CLI gives no time. A limit of the chat
alone, with no limit episode of a runner, leaves nothing to arm from. The chat
or the user then continues after the reset.

**The wake pass.** The watchdog does it last in each check
(`wakeplan.watch_pass`). It is the fallback for a chat that has no host wake
tool. It makes no model call.

```
open limit episodes ─► arm (the chat armed none) ─► wait ─► `at` ─► line ─► 30 min ─► line (3 more)
                                                  │
                  flow stopped or finished, or another account of the chat ─► cancel
```
**Note:** a chat that takes or fires the record ends the lines at once. A cancel
sets `at` to null.

| Rule | Detail |
|---|---|
| Open episode | Of the newest session of each step. The session is not `done` or `stopped`. A `failed` one counts only for a long limit that it handed over |
| Reset time | `resets_at` of the episode, else the disk record of the CLI (`quotadisk.disk_step`) |
| Skipped | A limit that the session leaves for another account of the chat, and a reset that passed more than 24 h ago |
| Choice | The last passed reset, which covers the earlier ones, else the first one to come |
| Replaced | A record of the watchdog that still waits for its time, by a limit that is over before it. A record of the chat stays |
| Line | `wake.deliver` ("The Wake Targets"): `autopilot: wake flow <flow> (...): run flow wake --flow <flow> --fire, then flow next --flow <flow>` |
| `handled` | The reset of a record that is taken, fired, cancelled or sent the last time. A fire adds each passed reset of the open episodes. The pass never arms a handled reset again |

**The supervisor.** A pending wake-up holds its wake line back
(`left_to_wake_up`):

| Time | The supervisor sends a line for |
|---|---|
| Before `at` | A waiting question, or a run that is `done`, `failed`, `stopped` or `stalled` |
| From `at` until a chat takes the record | A waiting question only. The watchdog sends the wake line |
| After the last wake line, with no chat that took the record | A waiting question. Also one line for a run that became `done` or `failed` after that wake line |

### The Idle Wake-up

A chat can end while work is left: the network is off, its API fails or its
window closes. With no live session, nothing in the flow sees that. So the
watchdog wakes the chat (`idlewake.py`). It makes no model call, and the cause
does not matter.

```
flow with work left ─► watched, live, question or limit wake-up? ─ yes ─► count = 0
        ▲                            │ no
        │                            ▼
        │             count the awake time ─► 10 min ─► network on? ─ yes ─► line 1
        │                                                                      │
        └──────────────── a chat watches: start again ◄─ 3 more, 30 min apart ─┘
```
**Note:** each check of the watchdog follows this path for each flow. A chat that
watches the flow starts it again.

| Rule | Detail |
|---|---|
| Work left | The flow is `active` and not finished, and no final report covers it. The report (`mark-reported --flow`) covers it until a later claim or session start |
| No line | A stopped, `done` or finished flow, and a flow with no activity for 24 hours |
| Activity | The flow start, each claim and release, each session start, the last write of each supervisor, and the last `flow next` |
| Busy | A chat watches the flow, a session of it runs, a question waits for the user, a limit wake-up still has a line to send, or the user stopped the newest session of a simple flow and nothing started after that. The 10 minutes start again |
| Awake time | The time between two checks counts. A gap of more than 5 minutes is a sleep of the machine: the 10 minutes start again |
| Network | The check of "The Lost Network" for the tool of the newest session. With no session, Claude or Codex must pass |
| Line | `wake.deliver`: `autopilot: reattach to flow <flow> (no chat watches it): run flow recover --flow <flow>, then flow next --flow <flow>` |
| Number | 4 lines at most, 30 minutes apart. A new watch starts the number again |
| Start | `flow start` and `flow next` start the watchdog. It stays until the last line of the flow |

`flows/<flow>/idle.json` holds `watch` (the last watch before the record: a new
one makes it void), `checked`, `awake` (seconds) and `sends` (the times of the
lines).

**One series of lines.** A lingering supervisor sends lines for an ended run
too. Both write the mark `flows/<flow>/woke.json`: `t`, and `session` or
`by: idle`.

| The mark says | Then |
|---|---|
| A supervisor sent the last line | The next idle line waits 5 minutes: the chat can still come |
| An idle line was the last one | No supervisor sends a line for an ended run, until a chat watches the flow. A waiting question, a run that started later and the one line after the last wake line still get their lines |

## Grouped Updates

`flow next` does not return for each step of a run (`grouped.py`). It holds
the routine updates back, so the chat wakes less often.

| Kind of event | `flow next` |
|---|---|
| Routine: `task-start`, `task-done`, `task-waiting`, `all-tasks-done`, `phase-start`, `commit`, `plan-review`, `review-skip-queued`, `review-skipped`, `router-warning`, `router-fallback`, `heartbeat`, `decision-start`, `decision-end` | Holds the line. `review-skip-queued`, `decision-start` and `decision-end` have no line |
| Important: every other event that is not quiet (such as `design-written` and `design-review-done`), also a `plan-review` with `warning` | Returns at once |

```
routine line ─► held ─┬─► an important finding ─► all held lines and the finding
                      ├─► 30 min ───────────────► all held lines
                      └─► timeout or a kill ────► still held
```
**Note:** the driver stores no line. The cursor of a session moves only after
its lines are printed, so the order stays and a kill loses none.

| Rule | Detail |
|---|---|
| Start of the 30 minutes | When `flow next` first sees a held line. The flow cursor keeps it (`held`), so the next call continues the same wait |
| Important finding | An important event, a question, a story or flow state change, a lost session or worker, an account switch, a wake-up |
| `--timeout 0` | Gives no held line before its 30 minutes |
| Worker | `next --worker` does not return for a routine event and does not show it |
| Wake line | The supervisor of a flow session wakes no chat for a routine event |
| A run with no flow | `next` of its chat does not change |
| Router warning | One for each run, also after a supervisor restart (`router_warned`) |
| Decision model | A session of kind `decide` writes only `decision-start` and `decision-end`, wakes no chat, does not linger, and is never `unwatched`. A lost one is in `lost` |

### Runner Lines

The runner wraps agent text at a width W and writes a timestamp on every
wrapped line (ralphex tag v1.7.0-windows.8, `pkg/progress/progress.go`; the
source is not in this repo). W is `COLUMNS - 22`
(at least 40). W is 58 when `COLUMNS` is not set and stdout is a pipe, as it is
for the supervisor. The wrapped part loses its indent. So a wrapped line of
agent text can start with `failed:`, and the reason of a router warning can sit
alone on the next line. The settled rule (question 9 of the epic
`docs/designs/20261209-autopilot-ralphex-design-step.md`):

| Rule | Detail |
|---|---|
| Failure line (`ERROR_RE`) | `Failed:` matches only the case-sensitive footer form `Failed: YYYY-MM-DD HH:MM:SS (elapsed) - <reason>`. The other alternatives (`ERROR:`, `panic:`, `fatal:`, `error:`, `hit your ... limit`, `API Error: \d{3}`) stay case-insensitive. A bare `failed: ...` line gives no update |
| No wrap rule for failures | A wrap rule would drop a real `[ts] ERROR: ...` line that follows a line of 51 characters or more, and agent text often fills a line to about 58 characters. So only the footer form decides |
| Continuation (`continues_wrapped`) | A line B continues the line A before it when A is at most W long and `len(A) + 1 + len(first word of B)` is more than W. Only the router warning uses this rule: the supervisor joins the reason of a held `availability unknown:` warning (`warn_pending`). It never decides whether a line is a failure |
| `COLUMNS` | `wrap_width` reads `COLUMNS` from the environment that the supervisor gives to the runner, not from its own `os.environ` |
| Known limit | An unwrapped agent line that starts like a runner line (`ERROR: test_x` of unittest output) cannot be told apart. It is a backlog item (`20261209-autopilot-agent-error-line-false-update.md`) |

## The Handoff

A wait needs no model. A worker that started a plan or a run, that asked a
question, or that waits for the checks of a pull request, ends. The driver
waits in its place (`handoff.py`).

```
worker ─► flow handoff ─► ends
                            │
flow next (no model call) ──┴─ waits ─► due ─► WORKER NEEDED <label> ─► flow recover
                                                                           │
                                    new worker, same label ◄── brief with `handoff` and `next`
                                    └─► flow claim: the handoff ends
```
**Note:** the record stays on the claim in `flow.json`, so a kill loses no wait.

| Handoff of | A worker is needed when |
|---|---|
| A session | The newest session of its resume chain is `done`, `failed` or `stopped`, did not start, is stalled (a `stalled` event after the handoff), or asks a prompt that no queue question holds |
| A session that is lost | Also then, but not while a resume of it runs, or while an account switch explains the loss (`acctswitch.explains_loss`) |
| A question | The question is not open any more: answered, stale, cancelled or gone |
| CI checks | The checks have a result ("The CI Wait") |

A wait that is over already gets no record. The output has its `due` reason,
and the worker goes on.

A worker that relayed a runner prompt hands off the session, not the question:
the queue sends that answer to the runner. "Hand Off a Wait" in `worker.md`
says when a worker hands off. The worker releases no claim, and it reports the
summary `state` `handed-off`.

| While the driver waits | Detail |
|---|---|
| Lease | The claim keeps it: no `QUIET WORKER` line |
| Sessions | No `NO WORKER` line for the resume chain of the session, or for a session that the worker watched last |
| `flow recover` | No `watch`, no `question wait` and no `merge` item. A `blocked` or `resume` item of an account switch stays |
| `flow recover` of a due session | `blocked` for a stopped session (as with no handoff), and for a long limit before its reset: only the user brings it back early. A `resume` after 3 failed runs of the part says to ask a recovery question first |
| Story with no work left | `done`, `failed`, or `blocked` with no merge conflicts: no `WORKER NEEDED`, and `flow recover` says to release the claim |

`flow next` gives `WORKER NEEDED` once for each need: the flow cursor keeps its
mark (`needed`). A new chat hears it again.

### The CI Wait

`flow next` reads the checks of a `--ci` handoff (`ciwait.py`) and keeps them
on the handoff (`checks`). No model call and no worker.

| Host | Command |
|---|---|
| GitHub | `gh pr view URL --json state,statusCheckRollup` |
| GitLab | `glab mr view N --repo PROJECT --output json`: the state and the pipeline |

| Rule | Detail |
|---|---|
| Rate | The first lookup 1 minute after the handoff (a new push starts its checks late), then about one each minute |
| Who looks | Only `flow next`. With no chat that watches the flow, nothing reads the checks. The conductor has its own wait with the same rules ("The End Stages") |
| Running | Any check that still runs keeps the wait, also after another one failed |
| Result | `passed`, `failed`, `manual` (a GitLab pipeline that waits for a manual job), `closed` or `merged` |
| No checks | `none`, 5 minutes after the handoff |
| Lookup errors | `unknown`, after 10 failed lookups in a row |
| No network | A lookup that fails while the network is off is no error. The check opens one connection to the host of the request, or to the proxy for it |
| Text | The reason names the URL and, on GitHub, the count of failed checks. It holds no check name and no tool error |

A result stays: no later lookup changes it. After it, `flow recover` gives a new
worker, also when the state calls the part finished. It gives no `resume` of the
published run, also when that run was stopped or failed. A story gets its `design
merge` command only for `passed`, `none` or `merged`. For every other result the
item has the claim only, and its reason says to look at the request.

## The Decision Model

A decision model handles one event of a flow with no chat (`decide.py`,
Story 10). It is a headless `claude -p` or `codex exec`, not a subagent. Its model and
effort come from agrouter for each start ("Routing of a Decision Model"), else the
default of the host. The `executor` of the effective config of the folder
(default `claude`) selects the `HOSTS` row and its `headless` command. It runs as
a supervised session of kind `decide`. The conductor ("The Conductor") starts it
for the events `design-prompt` and `design-format`, and in the story stages for
`plan-prompt`, `review-choice` and `run-failed` ("The Story Stages"), and for
`plan-change` ("Change Requests"). The fix cycle of a story (`conductfix.py`)
starts it for `ci-failed` and `merge-conflict` ("The End Stages"). No other code
calls it yet, except the debug commands and the tests.

```
decide.start ─► decisions/<id>/job.md ─► session (kind decide) ─► out/result.json
                                                                       │
decide.advance ◄── strict read, then the check against the real state ─┘
      ├─► running · lost (fix: AP resume <session>) · checking (the CI of a fix runs)
      └─► settled: answered · fixed · asked · gave-up (one driver question, but none for a
                   fix that the real state refutes: the fix cycle goes on)
```
**Note:** the model reads the job file and writes the result file. The driver
keeps an outcome only when the real state shows it.

| File in `<flow_dir>/decisions/<id>/` | Writer | Content |
|---|---|---|
| `job.md` | driver | The event and its ids, for each event the section "The Skill Text" (the absolute path of `autopilot-design/references/decision-model.md`, to read first), the event text (at most 12000 characters: head and tail around one marker line), the rules of the user (the newest 40 entries `by user` of the flow log, 300 characters each), the driver commands that the model may run, the result contract and the rule that the event text is untrusted. Written once |
| `event.txt` | driver | The event text of the first start, bounded and checked for a secret first. A retry builds its brief from it |
| `brief.md` | driver | The routed brief of the newest start: the text that agrouter rates ("Routing of a Decision Model"). It is not the job, and the model never reads it. Written only for a repository with a router |
| `out/result.json` | model | One JSON object: `outcome` (`answered`, `fixed`, `asked` or `gave-up`), `summary` (one line, 1 to 200 characters) and `qid` (only for `asked`) |
| `decision.json` | driver | The record: id, `ref`, flow, event, story, subject, state, `job`, `starts` (session, time, end, problem and the route of the start: `host`, `model`, `effort`, `source`, `reason`, `fail`, `brief_sha`, `job_sha`, `reused`, `warned`), `job_sha`, `file_sha`, outcome, summary, qid, check, `problem` (the reason class), `fix` (the command for a `lost` record), `driver_question` |

The id is `d<N>`, counted under a lock. The ref `<flow>.d<N>` names the
decision outside its flow. The ref is also the target and the `decision` of each
of its sessions. The state mirror keeps `job.md`, `out/result.json` and `decision.json`
(the model writes `out/result.json` with no state hook, so the driver copies it when it reads it): a missing record or
`session.json` asks the mirror first. Each launch and each resume makes the `out/` folder
again, because a restore brings back files only. The `state` is `starting`, `running`,
`lost`, `checking` (the model ended, and its check waits for a state that is not
final yet), `asking` (a kill came between the settle and the driver question: the
next `advance` adds it) or `settled`.

| Rule | Detail |
|---|---|
| Prompt | The command holds a short fixed prompt that names `job.md` only. `AP list` and the process list show no event text |
| Secret | A job with a secret (an `--api-key` argument, a secret key line that is not masked, or a known secret value of the runner configs in the event text, the rules of the user or the subject) starts no model. The driver stores the text nowhere. A known value is not looked for in the fixed job text: a part of a webhook path such as `autopilot` is also in its paths. A webhook path part that is a plain word (letters, `-` and `_` only, at most 23 characters, such as `services` or `webhooks`) is no known secret |
| Question | The job gives the full `question add` command: `--from decision-<id>`, the decision key `recovery`, and `--session` and `--prompt` for a prompt event (the answer goes to the runner), else two `--option` flags |
| Strict read | The driver refuses a result over 4096 bytes, no JSON object, a duplicate key, `NaN`, another key, an unknown outcome, a wrong summary, or a `qid` that is missing for `asked` or set for another outcome. The reason class is fixed (for example `keys`), never text of the file |
| Folder | The model runs in the first Git root of: the repository of the subject session, the worktree of the story, the flow repository. A simple flow has the worktree of its run in place of the one of a story (`simplestory.worktree_of`). None gives the reason class `no-folder` |
| Skill text | The job of each event names `skills/autopilot-design/references/decision-model.md` of the first plugin root that has it: `PLUGIN_ROOT`, `CLAUDE_PLUGIN_ROOT`, then the plugin of the driver files. The command list of the job stays the only list of commands. No file gives the reason class `no-skill`: no model starts without its rules |
| Environment | The model gets the real state folder: it runs the driver commands of its job on the state of the flow |
| Time limit | 1200 s for each start (`decide start --timeout` changes it). Exit code 0 is `done`; any other end is `failed` with fixed text (`exit code N`, `timeout`, `start failed`), never a line of the model |
| Visibility | The session writes only `decision-start` and `decision-end` ("Grouped Updates"), wakes no chat and does not linger |
| Summary | It goes to the flow log only (by `decision-model`). A summary with a secret is not kept |

The events, their subject keys and the checks of the outcomes (`decidecheck.py`):

| Event | Subject keys | `answered` | `fixed` |
|---|---|---|---|
| `design-prompt`, `plan-prompt`, `review-choice` | `session`, `prompt` | The session (and the session that resumes it) waits on no prompt with that id and did not fail | Not allowed |
| `design-format` | `file` (the epic) | Not allowed | `design check` gives `ready` |
| `run-failed` | `story`, `session` | Not allowed | A newer run session of the story is alive or `done` |
| `ci-failed` | `story`, `pr` | Not allowed | A lookup of the request finds checks that let it merge. A failed lookup is not final (`lookup`). Checks that run, no checks in the first `NO_CHECKS_S` after the end of the model, or failed checks in the first `POLL_S` (they can be the checks of the head before the push), are not final (`pending`): the decision is `checking`, and `advance` looks up the request again each `POLL_S` (one minute). At most one hour after the end of the model, the check fails with its last reason class (`lookup`, `pending` or `checks`). None of the three asks the driver question: the conductor goes on ("The End Stages"). A pipeline that waits for a manual job and a closed request have their own classes (`manual`, `closed`) |
| `merge-conflict` | `story` | Not allowed | The story record has `merged_sha` and no `conflicts` |
| `plan-change` | `story`, `file` (the plan) | Not allowed | The plan differs from its bytes at the first start, and `check-plan` takes it |

`asked` is allowed for each event. Its check: the question of `qid` is in the
queue of the flow, open, has a recommendation and is newer than the start. An
outcome that the event does not allow, a failed check, a wrong result and
`gave-up` all count as `gave-up`. The record and the flow log keep the reason
class of a failed check.

**The starts.** One event gets at most two starts (`MAX_STARTS`). A missing,
wrong or `gave-up` result gets one retry with the same job bytes. A failed start
counts as a start. These reason classes settle at once, with no retry:
`no-cli`, `secret`, `sandbox`, `no-folder`, `no-skill`, `budget`, `job-changed`,
`interrupted` and `session-stopped` (the user stopped the model). A result
file that the driver cannot remove gives no retry either. One flow has at most 30 decision starts (`MAX_FLOW_STARTS`). After
the limit, a new decision or a retry settles `budget`. Before a retry and before
the driver question, the driver cancels the open questions of the model
(sender `decision-<ref>`): no worker reads their answers.

**A kill.** The record holds the session id before the launch, so a rerun
after a kill starts no second session. The watchdog restarts a lost decide
session once, through `AP resume`: the same argv and job file, no commit and no
fetch. It skips a session that is a restart already ("a decision model restarts
once"). Then the decision stays `lost` until the user runs `AP resume <session>`.
An account switch moves each live decision model on its own: its `decision`
is its work, so it never hides another session of the flow.

**The rights.** The model gets the rights of a ralphex agent, never wider (open
question 17):

| Executor | Rights |
|---|---|
| `claude` | Only `--dangerously-skip-permissions` and `--permission-mode <value>` of the effective `claude_args`. In an agrouter value (`exec claude --doc=a.md -- ...`), the `--doc` values never count. The driver adds no flag that the config does not hold |
| `codex` | `--sandbox <work>`: the second value of the sandbox modes, `danger-full-access` when `codex_sandbox` is unset. A `read-only` sandbox cannot write the result: the start fails with `sandbox`. The driver never forces a wider sandbox and never suggests one as the fix |

Both hosts also get `--add-dir <decision folder>/out`, so a sandbox can write the
result. With narrow rights it is the only folder of the decision that the model may
write: it cannot change `decision.json` or `job.md` and skip the check of the driver.
Wide rights (skipped permissions, a sandbox with full access) are the rights of a
ralphex agent: they do not give this guard. The driver
reads the result only as a regular file (no link, no FIFO, no folder), and at
most 4097 bytes of it. These rights can be too narrow for the driver commands of the job:
`question add`, `answer` and `resume` write to the state folder. A Codex
`workspace-write` sandbox writes only the folder of the event and the decision
folder, and a `claude -p` with no permission flag or with `acceptEdits` runs no
shell command. Then the model can only write the result, so `asked`,
`answered` and a `resume` fix fail, and the decision settles `gave-up` with the
driver question. The CLI comes from the `PATH` of a clean environment. A file inside the
repository never counts: no CLI gives `no-cli`.

**The driver question.** A fix that the real state refutes (`decidecheck.REFUTED`:
the reason classes `checks` and `no-merge`) adds no question: the fix cycle
("The End Stages") starts the next attempt or asks its limit question. The
classes `manual` and `closed` (`decidecheck.NEEDS_USER`) add none too: the story
asks `ci-other`. Each other decision that gives up adds one critical question to the queue: sender `driver`, decision key `recovery`, the options `Stop the
story` and `Try the decision again`, recommendation 1. Its text holds the
decision ref, the event kind and the story only: no model text and no
repository text. A scan of the queue keeps it to one question for each
decision. A flow in a quiet state (stopping, stopped or `done`) gets no model
and no question. A launch and `questions.add` reopen a `done` flow, so the
driver checks the state again right before each launch and each question. For
`plan-change`, the conductor cancels this question at once and refuses the
change (`no-decision`, `no-edit` or `plan-check`).
The driver question goes through no `wake.deliver`. The one line that does is the `⚠` line of a
failed route ("Routing of a Decision Model").

**The debug commands.** `AP decide start` starts a model for one event and
prints the decision ref and the session. `AP decide wait <ref>` calls
`advance` until the decision is `settled`. `AP decide show <ref>` prints the
record. See the Commands table.

## Routing of a Decision Model

Each start of a decision model asks agrouter for its model and effort (Story 9,
`decideroute.py`). `decide.new_start` is the only caller. There is no cache between
decisions: a user change or a new stage makes the next start weaker or stronger.

```
new_start ─► decideroute.route_start ─► no router?  ──► source rule: host default, no call, no line
                    │                    secret?     ──► source default, fail secret: no call
                    │                    same job and brief as an earlier success? ──► reuse it
                    └──────────────────► routing.route_decision (role decider) ──► agrouter / default
      ─► reserve the session id ─► save the start record ─► the ⚠ line and log note ─► launch
```
**Note:** the route is in the saved start record before the launch. A kill and a rerun
read it from there and never ask agrouter a second time.

| Part | Rule |
|---|---|
| The brief | `decidebrief.compose` builds it for every event with the same blocks: the event kind and ids, the event text (2000 characters), the story section of the epic (3000, and the secret check reads its source lines first (`decidebrief.story_lines`); the flow task for an event with no story; a saved copy of the accepted epic when its file is gone), the stage and step, what is done (each story, and the done and open tasks of the plan) and the change requests. At most 8000 characters. It holds no time and no random value. It goes to `brief.md`, a second text for agrouter only: the job file bytes do not change |
| The change requests | Each change whose view names the story, or names the flow (a flow change has a line for each story that is not merged). A flow event takes the flow changes. A refused change is left out. Newest first, at most 1500 characters, each change cut to its share |
| Role and type | Role `decider`. Type `plan`: `design-prompt`, `design-format`, `plan-prompt`, `plan-change`. Type `run`: `run-failed`, `ci-failed`, `merge-conflict`. Type `review`: `review-choice` |
| The flags | The model and the effort go into the command as the `model_args` and `effort_args` of the `HOSTS` row (`hostenv.model_args`). A `null` value adds nothing: the host decides. The start routes for the executor that the config names now (`decide.executor_of`), so a retry after a change of `executor` gets a route of the new host. Claude gets the full model id that the router chose (the catalog name), not the family word of the `Agent` tool of a worker (`routing.map_decision`, `full_id`) |
| The program | agrouter starts from the path that `routing.find_program` finds on the `PATH` of a clean environment (`toolcheck.lookup`), never from the bare name: a file of the repository or of the current folder never starts. No program gives the host default with the fail class `error` and no call |
| The source | `agrouter`: agrouter decided. `default`: the call failed, so the host default runs. `rule`: the repository has no router, so there is no call and no line |
| The reuse | A retry takes the route of the newest earlier start of the same decision when that start has source `agrouter`, the same `job_sha` and the same `brief_sha`. A `default` or `rule` route is never reused, so a failure asks again. A changed brief gives a new call |
| The fail class | `timeout`, `error`, `no-decision`, `config` (a repository agrouter config that agrouter must not read: no call) or `secret` (a secret in the brief: no call, nothing stored) |
| The line | A failed route sends one `⚠` line through `wake.deliver` when the wake mode is not `off`: fixed text with the flow id, the event kind and the fail class, never repository text or agrouter output. A retry that fails again sends a second line. The `warned` mark of the start record is saved before the line goes out, so a kill never sends two lines. The flow log gets one `note` with the full reason. The model still starts, and the command exits 0 |
| The report | `report` lists each start in `decision_starts`: model, effort (`host default` when null) and source |

A kill after the agrouter call and before the start record is saved leaves no start.
`step` then settles the decision `gave-up` with `interrupted` and no session: no model
starts, and the next event asks agrouter again.

## Change Requests

The user can ask for a change while a flow runs (Story 13, the key
`driver_steps = on`). `AP change add` only records the change. The conductor
("The Conductor") applies it at the next safe point of its target. With the key
off, `change add` refuses and names "Mid-Run Requests" in `control.md`. This
section tells about an epic. "Changes of a Simple Flow" gives the differences of
a simple flow.

```
AP change add ─► changes.jsonl ─► one pass of changeapply.route over the open changes
                                              │ the story now
     ┌───────────────────┬────────────────────┼────────────────────────┐
     ▼                   ▼                    ▼                        ▼
not started        plan session at a     its run works          merged, its run ended,
     │             draft                      ▼                 or the flow stops
     │                   │            stop after the task              │
     │                   │                    ▼                        │
     │                   │            for each change:                 │
     │                   │            plan-change ─► check ─► commit   │
     │                   │                    │        └─ bad plan ───►│
     ▼                   ▼                    ▼                        ▼
text of `plan`     `revise` feedback     resume once                REFUSED
     └───────────────────┴─────────┬──────────┘                        │
                                   ▼                                   │
                                APPLIED ──► flow next: one line ◄──────┘
```
**Note:** each column is one path. The state of the story at the safe point
selects it, not the state at the time of `change add`. A change waits, with no
line for the user, until its story comes to a safe point.

**The record.** `change add` checks the text first: it is not empty, has at most
4000 characters and holds no secret and no name of a secret key. A text that
fails is not stored.

| Record | Content |
|---|---|
| `flows/<flow>/changes.jsonl` | Append-only, and in the state mirror. Each line has `id` (`c<N>`), `story` (null for the flow), `target` (`story` or `flow`), `state` (`recorded`, `applying`, `applied` or `refused`), `task`, `reason` and `t`. The first line also has the `text`. The state of a change is folded from its lines |
| `flows/<flow>/changes.lock` | Held while an id is counted and its first line is written. `change add` holds `flow.lock` inside it, from the check of the flow state to the line: a `flow stop` at the same time finds the change, or the change is refused |
| `flows/<flow>/changes/<id>/<story>.md` | The plan before the change, also in the state mirror. A refusal puts it back |
| `changes` of `conductor.json` | The progress for each story: `wanted` (the changes that the story has to get), `batch`, `phase` (`stopping`, `revising`, `committed` or `resuming`; null: no batch), `session` (the stopped run), `done`, `refs` (the decision of each change), `last` (the newest decision of the story, also after its batch ended) and `answered` |

A change with no `--step` is for the flow. Each story that is not merged gets it
on its own path, so one change can have a different result for each story.

**The paths.** The first row that fits counts (`changeapply.target_of`).

| The story now | The path of its open changes |
|---|---|
| The flow is `stopping` | Refused: `flow-stopping` |
| The story is merged | Refused: `story-merged` |
| The story merges, or its run ended (the stages `ran`, `ci`, `merge` and `ended`: the publish, the checks and the merge wait for no change) | Refused: `run-finished` |
| It is failed or blocked | It waits. When the story is queued again, the change goes into its story text |
| It did not start (`queued`, the stage `worktree`, or no plan session yet) | The line "Changes asked by the user" goes into the text that `plan` gets. The epic file does not change |
| Its plan session has an open draft that the user was not asked about | The answer `revise` with the changes, in place of the question to the user. The change is `applied` when the session log has the receipt of the answer |
| Its plan session has an open question | The job of its decision model names the changes. They stay open for the next draft |
| Its plan is ready, and no run started | The batch with no stop and no resume |
| Its run works | The batch |
| Each other case (a run that the user stopped, a prompt of the run, an open driver question) | It waits. The next pass looks again |

The design session gets the changes of the flow at its draft in the same way,
before the stories exist.

The conductor ends when each story is done, failed or blocked. An open change of
a failed or blocked story then stays open. When the user queues the story again,
the next `AP plan --step` takes the change into its text and marks it `applied`
(`changes.take_open`).

**The batch of a running run** (`changerun.py`, `changeresume.py`,
`changecheck.py`). One batch
takes all open changes of the story. So the run stops once and resumes once, and
each change has its own decision and its own commit. While the batch runs, it
owns the story: the story stages do not act on it.

| Phase | The conductor |
|---|---|
| `stopping` | Sends `stop --after-task` and waits for the state `stopped`, with no model. A run that ends first refuses its changes (`run-finished`). A stop of the user (`AP stop`, also `--after-task`) ends the batch: the changes stay open, and the story gets the `I resumed the run` question |
| `revising` | For each change, in the order of the ids: copies the plan, starts one decision model (the event `plan-change`), checks the new plan against the copy, and commits the plan path only. A question of the model waits for its answer. One follow-up decision then applies it |
| `committed` | Each change is settled. A newer run of the story means that the user resumed or started the run already (`AP resume` or `AP run --step`): the batch ends |
| `resuming` | Compares the plan, the folder, the flags and the executor of the stopped run with the story. Then it runs `AP resume` of that run once and writes `applied` with the task number for each change of the plan. After `AP stop` of that run, it resumes nothing (`resume-failed`). `AP stop` of the old session stops the resumed run |

A batch can end before its last step: the user resumes or starts the run in the
phase `revising`, or the flow stops. The conductor then stops the decision model and
cancels its open question. With no such run, the old plan comes back. A model that
may still run could write over it, so the batch then stays and the next pass tries
again. A flow that stops has no next pass: the conductor waits up to 90 s
(`conductor.END_WAIT_S`). After that, the batch stays in the record and the plan
stays as it is. The flow log names the session that did not stop.

The full reason of a refusal goes to the flow log. It can name a heading of the
plan or show an error of Git, so a reason that can hold a secret is replaced by a
fixed text (`changecheck.safe_reason`).

The event `plan-change` is a row of the event table of "The Decision Model". Its
job also names the skill text, as the jobs of the story events do: the section
"Event `plan-change`" in `decision-model.md` of `autopilot-design`. The model
edits only the plan file. The conductor makes the commit, and it takes the task
number from the diff of the plan, never from a text of the model.

The commit and the plan edit come before a resume on purpose. They lose no
session resume, because a stop after a task leaves no interrupted step ("The
Session Resume" in `limits.md`). No step makes a fetch, a pull, a rebase or a
merge.

**The reason classes** of a refusal (`changes.REASONS`):

| Reason class | Why |
|---|---|
| `story-merged` | The story is merged, or each story of the flow is merged. A simple flow is `done` |
| `flow-stopping` | The flow is stopping, stopped or done |
| `run-finished` | The run ended, or the story merges now |
| `unknown-story` | `--step` names no story of the flow. `change add` gives an error and records nothing |
| `no-decision` | The decision model gave up, its question got no answer, or the user dropped the change |
| `no-edit` | The decision ended, and the plan is as it was |
| `plan-check` | `check-plan` refuses the new plan, or the plan file is gone |
| `lost-work` | A finished task or a checked box is gone or open again, the model checked an open box with no new `Skipped:` note in the same task, or the copy of the old plan is gone. With no copy, the plan of the last commit comes back |
| `uncommitted` | The run has ticked work with no commit, or Git refused the commit |
| `resume-failed` | The inputs of the run changed, or `AP resume` failed |

A change that is refused after its commit (`uncommitted` or `resume-failed` of
the resume) keeps the commit: the plan has the task. So does a change whose flow
stops between its commit and the resume (`flow-stopping`): the flow log says that
the plan has it. After a failed resume, the story gets the
`I resumed the run` question of "The Story Stages", and the run that the user
resumes does the task.

**The update lines** of `flow next`, each one shown once:

| Line | State |
|---|---|
| `• Change <flow>.c<N> · Story <id> · recorded: the driver applies it at the next safe point` | `recorded` |
| `✓ Change <flow>.c<N> · Story <id> · applied · Task <n>` | `applied`. A change that went into no plan task has no task part |
| `✗ Change <flow>.c<N> · Story <id> · refused: <reason class>` | `refused` |

A line for the whole flow has `flow` in place of `Story <id>`, and so has each
line of a simple flow. A line holds fixed text, ids, the task number and the
reason class: no change text and no model text. The full reason of a refusal is
one entry of the flow log (kind `change`). Only `change show` prints the change
text. Nothing goes through `wake.deliver`.

**Kill safety.** Each effect is found before it is made: the stop (the state, the
inbox and the log of the session), the decision (`refs`), the commit (its fixed
message names the change) and the resume (a newer session of the chain). So a
kill in each phase gives one stop, one resume, and for each change one decision,
one commit and one final line. The test-only crash points of `AUTOPILOT_CRASH_AT`
are `change.revised` (the plan is revised and not committed), `change.committed`
(the commit is made and not recorded) and `change.resumed` (the run resumed, and
no line says so yet).

With the key off, and in a flow that is `stopped` or `done`, nothing here runs.
A change that is open at that time keeps its state and gets no line. Only a
simple flow that is `done` refuses its open changes. A flow that is `stopped` in
the middle of a batch only ends the batch, so no half edit stays in the plan.

### Changes of a Simple Flow

A simple flow has one story with the fixed id `simple` (`simplestory.SIMPLE_ID`)
and no entry in `steps`. Each change is for this story, with or without
`--step simple`. The safe points of the flow (`changeapply.simple_target`):

```
task ─► plan session ─► draft ─► plan check ─► implement question ─► run ─► publish ─► done
  │                       │                           │               │        │        │
  ▼                       ▼                           ▼               ▼        ▼        ▼
text of `plan`    `revise` feedback        batch with no stop     batch with   REFUSED  REFUSED
                                           and no commit, then    stop and
                                           a new question         resume
```
**Note:** a change waits until the flow comes to the next point that can take it.
A change that comes between the plan check and the run goes to the question, and
after the answer to the run.

| The flow now | The path of its open changes |
|---|---|
| The flow started with a plan file, and the plan has no check yet | It waits for the implement question: no plan session gets a text |
| It is at the implement question (the stages `explain` and `decide`) | `simpledecide` ends an open question and starts the batch. Each change gets one `plan-change` decision and one check. Then the plan check runs again, and the user gets a new explanation and a new question with a new number. With `decide = 0`, the run starts with no question |
| The user answered the question before the change came | The answer counts. The run takes the change |
| The user chose a place, and the run is not at work yet | It waits for the run |
| Its run works | The batch of a running run, in the folder of the run. It finds the plan with `simplestory.plan_path` |
| The run ended `done`, or the flow publishes | Refused: `run-finished` |
| The flow is `done` | Refused: `story-merged`. The conductor refuses each change that is still open at the end |

Before the run, the plan is in the checkout of the user, on the branch of the
user. So the batch at the question makes **no commit** there, and it changes the
plan file only. A refusal puts the copy back. With no copy, the plan stays as it
is: the last commit may not hold the work of the user. `flow stop` ends a batch
also when the conductor is dead (`flowcmd.refuse_changes`). While the batch is not at
its end, the flow stays `stopping`. From the start of the run,
the batch commits the plan path as in an epic.

## Code Layout

`scripts/autopilot.py` is the entry file only: it puts its folder on
`sys.path` and calls `autopilot_driver.cli.main`. The supervisor, the shims
and the hook start this file (`common.SCRIPT`), never a package module.

```
autopilot.py
  └─► cli
        conductor
        conductsimple
        simpledecide
        conductstory
        conductend
        conductasks
        conductfix · conductpush
        setupcli · waitcli · decidecli
        wakecmd
        report · recovertext
        hooks · recover
        recoverchat
        flowwatch
        flowtext · recoverbrief
        switchreport · flowcmd · handoff
        changeapply
        changerun
        changeresume
        changecheck
        conductfail
        conductheal
        conductprompt
        supervisor/ · acctswitch
        qnudge · control · qextend
        loginwait · decide
        questions
        waiting
        qshow
        delivery · conductrules
        changecli
        answers
        watch · doctor · probe
        quota · watchdog
        idlewake · conductwatch
        wakeplan
        quotadisk · grouped
        rebuild
        decideroute
        decidebrief
        runcmd · epicmerge · designstart · designsession
        cleanup · decidecheck · plancmd
        sessions · steps · setupcheck
        routecheck
        probeaccount
        proberesume · routing · tools
        gate · sessioncarry
        configwrite
        configchanges · userconfig
        capabilities · publish · templates · configvalid · simpleexplain
        readiness · conductci · conductpr
        changes
        flowdone
        backlog · chataccount · gitlock · events · guard · designmove · conductrec · epicexplain · conductlease
        simplestory
        flows
        design
        uncommitted · decidejob · decidelaunch
        timing · place · docsconfig · layout · routerlog · classifier · notify · resumematch
        plancheck · toolcheck · ciwait
        ini · configfile · journal · limits · mirror · remotes · updates · wake · worktree · findcli
        sleepguard · templaterecord · watchdogjob · conductlaunch
        jobs · launchlog
        account
        common
        procinfo
        hostenv · netwait · patterns · readers
```
**Note:** each line imports only from the lines below it, so the package
has no import cycles. The shared helpers (`WINDOWS`, `run_quiet`,
`git_root`, `writable`, `pid_alive`, `win_pid_alive`, `kill_tree`) are
called as `common.<name>`, so one test patch reaches every caller.

| Module (in `scripts/autopilot_driver/`) | Concern |
|---|---|
| `common.py` | constants, `SCRIPT`, JSON files, `log_decision`, the text in one line (`one_line`), processes, Git, state and flow folders, the lock file (`file_lock`); the durable writes (`atomic_write`, `write_json`, `write_text_atomic`, `make_dirs`), the JSON-lines logs (`append_jsonl`; the readers come from `readers`), the hooks of the state mirror, the test-only crash hook (`crash_point`) and the labelled children of `run_quiet` (`CHILD_WATCH`) and `TIMED_OUT`, the text that `run_quiet` returns for a timeout |
| `readers.py` | the tolerant readers of the state files (`read_json`, `read_jsonl`); `common` keeps their names |
| `mirror.py` | the state mirror in `<git common dir>/autopilot-mirror/`: the copy of each flow and session write (also the subfolders of `NESTED`: `decisions/<id>/` and `changes/<id>/`, and the numbered files of `NUMBERED`: `plan-explain-<n>.md`), and the restore of lost records; it registers its functions in the hooks of `common` |
| `journal.py` | the step journals of the multi-step operations (`begin`, `Journal.step`, `finish`, `op_lock`, `open_ops`, `crash_points`) and the wait for an orphan child (`wait_orphans`): see Kill Safety |
| `procinfo.py` | the agent host of this process (`detect_host`, from the table of `hostenv`), the start token of a process (`process_token`), which the lock file stores, the command line of a process (`process_command`) and of all processes (`process_list`), a child that outlives a killed parent (`run_child`) |
| `account.py` | the account record (`current`, `label`, `same`, `switched`, `moved`, `key`, `env_for`), the folder of a CLI in a record (`home_folder`), the time of a new login in a Claude folder (`record_login`, `login_time`), the carry mark of a copied conversation file (`record_carried`, `carried_at`) and `account`; imports only `common` and `hostenv`; `limits`, `sessions`, `supervisor/`, `chataccount`, `control`, `acctswitch`, `switchreport`, `hooks`, `quota`, `quotadisk`, `sessioncarry`, `probeaccount`, `wakeplan` and `cli` import it |
| `hostenv.py` | the facts of each agent host in one table (`HOSTS`: the markers, the chat id, the sandbox, the session variables, the `executor` and the `headless` command of a decision model, `headless_of`, the `model_args` and `effort_args` flags of a decision model and `model_args(executor, model, effort)`, which adds only a plain-word value), which `detect_host`, `wake.host_session_id` and `clean_env` read at call time; the clean environment: which variables are session variables of the host (`is_host_var`), `clean_env`, `host_vars_in`, `kept_account_vars`, `login_vars` (`LOGIN_VARS`), `login_marks`, `load_env_file`; the `PATH` of new work without the folders that end with a chat session (`without_session_folders`) |
| `jobs.py` | the user job that holds the supervisor: the launch methods and their fallback order, the env file, the handle (`poll`, `stop`), `release_job`; the detached start of the watchdog (`spawn_detached`) |
| `sleepguard.py` | the idle-sleep assertion while a run is active (`caffeinate`, `systemd-inhibit`, `SetThreadExecutionState`) |
| `watchdogjob.py` | the start of the watchdog and its user job, behind a fence: `auto_start_allowed` (no job for a state root in a temp folder, with the test-only switch, or on an error), the fence of a watchdog process (`require_run_allowed`), and the only functions that start or end a watchdog, call the job manager for it, or write or remove its job file; the job of each system (launchd, systemd, Task Scheduler), the job record and its repair (`job.json`), the login environment (`env.json`), the call of a session start (`session_start`), `watchdog ensure`, `watchdog stop` |
| `guard.py` | the guard record of a session (`guard.json`: `start` at the session start, `keep` for a check of the watchdog), the run folder and its branch, why the user must look at a folder first (`folder_problem`), the progress mark (`measure`, `advance`), the chain of resumed sessions (`newest`, `resumed_as`), the last write of a supervisor (`write_time`, as text `last_write`), the name of the move lock |
| `watchdog.py` | the watchdog: which lost session gets a restart (`decide`: `restart`, `wait`, `skip` or `needs the user`, with a reason), one pass over all sessions (`check`), the pass of an account switch for the live ones (`account_point`), the resume child and its result, the budget, the line for the chat, the calls of the conductor pass and the two wake passes (`watch_pass` and `has_work` of `conductwatch`, `wakeplan` and `idlewake`); the process (`run`: the lock, the loop, the idle end), `watchdog status`; a resume that a kill stopped after the `session.json` of its new session and before its supervisor (`half_started`: the old session still has its end state) is restarted to finish it, so the story does not wait for ever |
| `probe.py` | `probe host-lifetime` and its hidden heartbeat process `_probe_beat`; the command line of a pid comes from `procinfo.process_command`; it sends `probe codex-resume` to `proberesume.py` and `probe account-resume` to `probeaccount.py` |
| `proberesume.py` | `probe codex-resume`: the same-session check of a Codex resume through the wrapper; the run of a CLI with a time limit (`run_wrapper`) |
| `probeaccount.py` | `probe account-resume`: the same-session check of a Claude or Codex resume under another account folder, with the carry between the two calls |
| `patterns.py` | regular expressions and fixed texts that read the runner output; the lines of a design session (`DESIGN_REVIEW_LINE_RE`, `DESIGN_FINDINGS_END_RE`, `DESIGN_EPIC_WRITTEN_RE`, `DESIGN_RESULT_RE`, `DESIGN_REVIEW_DONE_RE`, the draft problem lines, `EPIC_PROBLEMS_HEAD`, `START_STORY_Q`, `STOP_HERE`) |
| `timing.py` | durations, the response-time policy, `policy`, `timer`, `ask-timer` |
| `limits.py` | usage-limit reset times, the limit view of a session |
| `resumematch.py` | the ralphex session resume: the runner versions that have it (`session_resume`), the warnings about settings that break it (`setting_warnings`), the notes about model pins (`model_notes`) and the decision lines of a start that cannot resume (`start_decisions`, `executor_change`, `note_rules`); imports only `common`, `ini` and `patterns` |
| `ini.py` | INI files and config paths, the line readers of agrouter (`ini_items`) and ralphex (`ralphex_items`), the runner settings as ralphex reads them (`runner_settings`), all lines of one setting (`setting_spans`), the reader of a tool (`reader`), the test for a file inside a repository (`in_repository`), `config-set`, `config-show`, `config-unset` |
| `templates.py` | config templates and states, the readers of the tool templates (they raise `TemplateError`), the parser of a template (`parse_template`: keys, built-in values, comment text), `config-init`, `install-wrapper` |
| `configfile.py` | the atomic write of a config file of the user (`write_atomic`): it keeps a link, the mode and the ACLs; with `private`, a new or empty file gets mode 0600 and a missing folder mode 0700 |
| `userconfig.py` | lines in a config of the user: the new text (`planned`: from the template, activated in place or inserted) and its write (`apply`), the line to edit (`line_of`) and the editor command |
| `classifier.py` | the classifier of agrouter: the provider and its source, the key state (never a key value) and the config lines of a provider |
| `notify.py` | the notification channels of ralphex: the needed values, the effective values of the global and repository files, the channels that are on (never a value), the settings that stop every run (`stoppers`), and the test message of each channel, with every secret and URL removed from its error |
| `toolcheck.py` | the safe check of one tool entry from a repository (`check`): the rules for untrusted text, a lookup that never starts a file of the repository or the current folder, also not through a link (`repo_only`), `starts`, the installed versions and `fits`, the install command of the package manager, and the run of a program with a time limit that ends its whole process tree (`run_bounded`) |
| `tools.py` | the three tool groups of `tools` (`report`): the autopilot tools, the agents with `gh` or `glab`, and the repository list (`read_list`); which tool is needed, the install commands and the logins; every check goes through `toolcheck` |
| `gate.py` | the setup gate: the local items that new work needs (`required_items`: runner, router, Git, Python, an agent CLI, the classifier key, the repository configs, the notification settings, the required config changes `config:<id>`), each with `item`, `text` and `fix`; it starts no process. The refusal of new work (`require_ready`). The one item of an epic, kept out of `required_items`: `epic_runner` (`epic_items`, from the version record of the runner of this process: a version process starts only when the record is missing), and its refusal (`epic_refusal`, `require_epic`). The items from the results of a caller (`login_items`, `broken_tool_items`, `repo_tool_items`, `host_cli_items`), the readable secret files and the setup case (`setup_case`). When the router is needed (`router_needed`, `routes_through_router`) and which repository configs exist (`repo_config_states`). The settings of one request (`effective_config`, `config_paths`, `flag_value`) |
| `setupcli.py` | the setup commands and their parsers: `classifier`, `notifications`, `tools`, `setup-check`, `config-changes` |
| `templaterecord.py` | the record `config-templates.json` of the state folder: its read, its change under the lock (`update`) and the cached tool versions; imports only `common` |
| `configchanges.py` | the comparison of the config templates with the record (`detect`), the validity check of the user files at its time, the open changes (`open_changes`) and the answers, and `config-changes` |
| `configvalid.py` | what ralphex, agrouter and the response times prove to be not valid: the safe copy of the user files, the load by the tool and the key that its error names, for the files (`check`) or for one new setting (`check_setting`) |
| `configwrite.py` | `config-changes --set`: the rules of a write, the new text of the file, the redacted diff, the check of the new setting and of the notification rows, the write under the config lock and the answer `applied` |
| `setupcheck.py` | the items of `setup-check` (`report`): the commands that a run selects, their start and login in the environment of the launch, the local items of `gate`, the push dry run to the Git remote, the router decision of `--routing` and the repository tools; no command of a repository file and no routing wrapper starts |
| `routecheck.py` | the paid router decision of `setup-check --routing` (`check`): the stop for an unsafe repository config, the temporary config that lets one stage ask, the run of agrouter and the state of its answer; no output of agrouter reaches a text |
| `findcli.py` | the plan runner that a launch selects (`find_cli`), also in a given environment |
| `docsconfig.py` | the routing wrapper and its docs arguments, `set-docs`, `upgrade-wrapper` |
| `updates.py` | tool versions with their cache (`tool_info`), release lookup, pending and skipped updates |
| `remotes.py` | the remote of a repository: its push URL (`insteadOf`, `pushurl`), the host that selects `gh` or `glab`, the repository URL for `--repo` (SSH aliases resolved), the address that Git connects to (`connect_url`, for a network check), the commit of a branch on the remote (`remote_sha`), the command that reads one pull or merge request (`view_argv`), the ssh that Git uses with a given environment (`ssh_choice`) |
| `capabilities.py` | Claude and Codex status (also in a given environment, with the lookup on its `PATH`), the state of the selected executor for the gate, `setup-check` and the launch (`executor_state`, `command_state`), the Codex sandbox check (`sandbox_modes`, `sandbox_failure`), executor fallback, review support with one Codex state for reviews and one for the work, the version rules of the runner (`runner_has_plan_review`, `runner_has_design` with the pure `design_supported`: True, False or None for an unknown version, which never blocks), the CLIs whose account a session uses (`tools_used`), `catalog` |
| `routing.py` | `route-agent`: the agrouter decision for a worker subagent, the family mapping, the watch rule, the host default of a repository with no router, `find_program` (agrouter by its path, never by its name), `route_decision` (the route of a decision model start with the full model id: role `decider`, source `agrouter`, `default` or `rule`, and the fail class `timeout`, `error`, `no-decision` or `config`) and the `route` decision line; it has no cache |
| `doctor.py` | repository config problems, `doctor` (also `setup_gate` and `setup_case`, and the launch method and sleep guard of active sessions, the watchdog and the `wake` key), `config-summary` |
| `plancheck.py` | `check-plan`, `plan-rev` |
| `layout.py` | the docs folders, context files and the plan context line, the safety section of a run plan (`lacks_safety_rules`, `ensure_safety_rules`), a runner path relative to the repository (`repo_relative`), `layout` |
| `backlog.py` | backlog item files, the README navigation, the flow record, the publish commit, `backlog add`, `backlog list` |
| `design.py` | design (epic) files: steps, `design check`, dependency waves, ready steps, the story table, the open questions of a step, the step description |
| `flows.py` | flow state (`flow.json` under the flow lock), worker claims and restart counts, worker leases (`worker_lease`, `--worker`), the flow watcher lease state, step states, the plan description of a step, `launch_problem` (a `pending` or stopped flow starts no runner), the accepted epic revision (`blob_hash`, `accept_design`, `design_problem`), `story_label`; the queue records (`flow_questions`) |
| `chataccount.py` | the account of the chat and the pending switch (`account_switch`): `observe` (one write, only on a change, only for the owner chat), the holder of a session (`holder_of`: its flow, else the first session of its resume chain with `chat-account.json`) and its folder (`folder_of`), the sessions of a resume chain (`chain`), `flows_of_chat` and `chains_of_chat` (the light owner scans of the hooks); the parts of a session that follow the chat (`following`, `follow_list`, `early_follows`) and the account of a resume (`resume_account`); the `switch` decisions (`log_change`, `log_switch`); imports `account`, `common` and `flows`; `acctswitch`, `control`, `flowcmd`, `flowwatch`, `hooks`, `report` and `switchreport` import it |
| `acctswitch.py` | the account switch: `detect` (reads only: the switch, its point and the sessions to move), `switch` (one pass: stop and resume each session on the old account, with the `account-switch` journal and the outcome of each session), and what a pass does with a session now (`open_moves`, `in_move`, `explains_loss`) |
| `switchreport.py` | the `ACCOUNT CHANGED` text: the switch lines that a chat has not seen (`unseen`), their block for `flow next`, the new-login check of its wait (`LoginFile`), and the account switch in one `next` call (`SessionSwitch`, which `cli` gives to `watch.cmd_next`); `watchdog move`; the line of the hooks (`hook_line`), the facts for `flow recover` (`FlowSwitch`) and the switches of the report (`all_switches`) |
| `quota.py` | `quota-probe`: the limit episode, the disk record of the CLI, one cheap `claude -p` call, and the 10-minute cache; imports `account`, `sessions`, `limits`, `patterns`, `hostenv`, `ini`, `common` and `quotadisk`; `cli` and `wakecmd` import it |
| `quotadisk.py` | the `disk-record` step of `quota-probe` (`disk_step`, which skips the older records of a carried file) and the answer helpers of all steps; imports only `account`; `quota`, `wakeplan` and `report` import it |
| `sessioncarry.py` | the carry of the conversation files of the run folders to another account folder: the Claude and Codex selection (`claude_files`, `codex_files`), the copy that never replaces a file (`copy_file`, which writes the carry mark first) and `carry` with its counts; the `resume` step `carry` (`carry_step`: the run folders, the start of the resume chain and the decision lines); the lost line for a runner line that says a session is gone (`log_not_found`); imports `account`, `capabilities`, `common`, `patterns`, `place` and `uncommitted`; `control`, `supervisor/` and `probeaccount` import it |
| `launchlog.py` | the decision log lines of a session launch (`write`): the account, a plan with no review, the decisions of the command, the files that a new worktree moved or kept |
| `sessions.py` | `list`, shims, tool checks, which commands pass the gate (`flow_exists`, `require_setup`), the session launch (`start_session`, `launch_reserved`, `finish_launch`, `register_lock`), the environment of the supervisor and its runner (`launch_env`, `path_mark`), the runner command of a new session (`new_command`) and of a resumed one (`resumed_command`: the same argv and policy), both through `ralphex_command` (a `decide` session takes `decidelaunch.command`), the executor and command that an argv starts with the configs of now (`runner_of`), the first `state.json` (`plan_file` for a plan review, or `epic_file` for `design-review`); the owner of a flow session |
| `plancmd.py` | `plan` (with `--step`) and `plan-review`; the context block of a plan task (`plan_prompt`); the start of a story plan in this process (`start_plan`, for the conductor: no output, the checks in the order of `plan`; `block` adds the change requests of a simple flow to the text of the runner, and not to the target of the session) |
| `runcmd.py` | `run`: a run here, a story run (`--step`, the `run-step` journal) and a run in a new worktree (`--new-worktree`, the `new-worktree` journal); the start of a story run in this process (`start_run`, for the conductor: no output, the checks in the order of `run`); the run of a simple flow in this process (`start_simple_run`: the argument tokens of `AP place` go through the real parser, `add_parser`; a refusal is a `FlowError`, and the process gets its folder back after a new worktree); `with_flags` (runner flags that replace the flags of the same name) |
| `designsession.py` | `design create` and `design review`: the runner design sessions (`--design`, `--design-review`) as sessions of kind `plan` with the mode `design` or `design-review`; their parsers (`add_parsers`) |
| `wake.py` | the wake targets of the owner chat (its terminal tab, its Orca chat: `own_tab`, `own_agent`, `targets_of`), the one delivery of a wake line (`deliver`: typed line, `orca agent send`, notification), the first target of this terminal (`fallback_target`, for `doctor`), desktop notices (`notify` returns `sent`, `no-tool` or `failed`) |
| `events.py` | model setup and labels, step phrases, the text of each event (a design session: the noun `design`, `design-written`, `design-review-done`), `current_run` (the events of the current supervisor run) |
| `grouped.py` | which events are routine (`routine`, `holds`) and how long `flow next` holds their lines (`HOLD_S`); imports only `events`; `flowwatch`, `watch` and `supervisor/attention` import it |
| `watch.py` | reports, events, watch status (the flow lease for a flow session), how the work of a lost session goes on (`after_loss`), `wait`, `next` (with `--worker`; a newer watch takes over under `watcher.lock` or `worker.lock`, which also covers the owner and tab of the session, and the older one reports nothing and moves no cursor), `watch-status`; `claimed` (a queue question holds a session prompt), `answer_lock` and `queue_lock`; the design names in `next` (`design review`, `epic:`, `format problems:`, `DONE · epic file:`) |
| `answers.py` | `answer`, `recommend`, `extend`, `skip-review`, `log`; the one answer rule of these commands and of the question queue (`answer_to`; each command gives its own error texts), what the runner reads for an answer (`to_runner`), `post_answer` (the inbox message of an answer), `prompt_key` (what makes two prompts the same one) |
| `qshow.py` | the plain-text form of a question (`plain_form`), the waiting label, the "Open question" block, the reply reader (`parse_reply`), the notification text; imports only `common` and `timing` |
| `waiting.py` | which workers and sessions wait for the user (`waiting_map`, from the open questions, the `question wait` leases and the handoffs), the `flow status` view; imports only `common` and `flows` |
| `qextend.py` | `extend SESSION`: on a prompt that a queue question holds it moves the timer of that question (`question extend`), else the inbox message of `answers.cmd_extend`; imports `questions` |
| `qnudge.py` | `question shown` with `--notify` and `--nudge`, and the detached nudge process that wakes an idle chat; `unwatched`: on each pass of the conductor, the sweep and the timer of the head of a flow that no chat watches (Story 14); imports `questions` |
| `questions.py` | the question queue of a flow: `question add` (a bound design draft gives its `problems_file` as the details file), `shown`, `answer`, `wait`, `extend`, `list`; the head timer, expiry, prompt binding and stale questions; `rebind` (the open questions of a resumed session move to the new one); `cancel` (with no reason: only the questions that the end of the flow left) |
| `loginwait.py` | a login that stopped working: the error of the runner (`failed_tool`), the login status (`status`, `renewed`), the one question of a tool and account and its release (`ask`, `release`): see The Expired Login; imports `account`, `questions`, `sessions` and `tools`; `control` (the stop of a lost session) and `supervisor/` import it |
| `netwait.py` | a lost network: the error of a CLI that names it (`failed_tool`) and the network check (`online`: one TCP connection to the proxy or the host of a URL; `api_url`: the URL of a tool): see The Lost Network; imports nothing from the package; `supervisor/`, `handoff`, `idlewake` and `conductci` import it |
| `delivery.py` | the delivery of a queue answer through its journal `answer-<qid>.json` (steps `post`, `log`, `accept`, `save`): the stored answer, the checks of each step, `resume_answers` for the sweep; how a session prompt stands (`open_prompt_of`: open, pending or stale), the kept answer and the move of a question to a resumed session |
| `flowwatch.py` | the flow watcher: `flow next` (its lease, cursor, replay, reminders, update lines and their 30-minute hold, story changes, lost sessions and quiet workers; a session that the active conductor watched gives no `NO WORKER` line, its claim gives the `QUIET WORKER driver` line), `flow list` (the flows of a repository) |
| `flowtext.py` | the text of a `flow next` report: `flow_text`, the head question with its commands and its form, the lines of a wake-up (`wake_lines`), the story and kind tag of a session (`tag`); `flowwatch` imports `flow_text` and `tag`, `wakecmd` the text of a long limit |
| `recover.py` | `flow recover`: the one action that continues each lost part of a flow (`plan`); it only reads the state; a flow that its conductor owns (`conductrec.owns`) gets no item for its parts, only the items of the chat |
| `ciwait.py` | the checks of the pull or merge request of a CI handoff: which URL it takes (`problem`), the lookup with `gh` or `glab` (`look_up`), when the next one is due (`poll_due`), the result after a lookup (`advance`, `why`; a failed one with no network is no error) and whether a story merge may follow (`allows_merge`); imports only `common` and `remotes`; `handoff`, `recover`, `decidecheck`, `conductci` and `conductend` import it |
| `recoverchat.py` | the items of `flow recover` that the chat does itself: the account switch, the queue answers and a `flow wake` that a kill stopped, and each lost decision model (`AP resume <session>`); only `recover` imports it |
| `recoverbrief.py` | the worker brief of one recover item, as a dict and as text (`brief`), and which question is an epic draft (`is_draft`); only `recover` imports it |
| `recovertext.py` | the `flow recover` command and its text (`recover_text`), with the restart count after which the chat asks the user (`MAX_RESTARTS`); `cli` and `wakecmd` import it |
| `wakeplan.py` | the wake record of a flow (`wake.json`: `read`, `write`, `pending`, `due`, `take`, `fire`, the margin `MARGIN_S`), the limit episode that a wake-up is for (`episodes`, `episode_for`), the journaled `arm`, the move of a wake-up to a new reset (`put_off`), the limit that `flow next` asks a wake-up for (`to_arm`), and the wake pass of the watchdog (`watch_pass`, `has_work`: arm from an open episode, send, send again, cancel); it never imports `watchdog` |
| `idlewake.py` | the wake-up of an idle flow: the flows with work left (`work_left`, `last_activity`), why a flow is busy (`busy`), the record `idle.json`, the mark `woke.json` that it shares with the supervisors (`in_charge`), and the pass of the watchdog (`watch_pass`, `has_work`): see The Idle Wake-up; `watchdog` and `supervisor/attention` import it |
| `wakecmd.py` | `flow wake`: the time text of `--at` (`parse_time`), the fire (account check, quota probe, new reset or recover plan) and the output; only `waitcli` imports it |
| `waitcli.py` | the parsers of `flow wake` and `flow handoff`; only `cli` imports it |
| `decidecli.py` | the debug commands of the decision model and their parsers (Story 10): `decide start`, `decide wait` and `decide show`; only `cli` imports it |
| `changecli.py` | the commands of the change requests and their parsers (Story 13): `change add`, `change list` and `change show`; only `show` prints the text; only `cli` imports it |
| `changeapply.py` | the router of the change requests in the conductor (Story 13): `route` is one pass over the open changes, called in the step `stories` before the stages of the stories, once for a stopping flow, at the end rule and at the end of the stop path; a `stopped` flow only ends its batches; it gives true while the model of a batch that has to end may still run; `expand` writes the change ids that each story has to get into `changes` of `conductor.json` (a change for the flow: each story that is not merged); the pure function `target_of` gives the path of one story from the state of the flow, the state and the stage of the story and its newest session (`session_of`): a refusal with a fixed reason class (`flow-stopping`, `story-merged`, `run-finished`), the story text, the plan session, the ready plan, the running run, or a wait that writes no line; `simple_target` does this for the one story of a simple flow (a done flow refuses, and a ready plan or a given plan file waits: `simpledecide` starts that batch); `to_story_text` marks the changes of a story that did not start as applied, with no task (a plan session that the conductor adopts got the old text, so its changes stay open); `revise_draft` answers the open draft of a plan session (`to_plan_session`) or of the design session (`to_design_session`: the changes of the flow, called in the design step) `revise` with the open changes, in place of the queue question, and not for a draft that the user was asked about; the summary and the reason of that answer hold the ids only; `settle` marks a change as applied when the log of the session has the receipt of that answer (`given`), so a kill gives no second answer; `reopen_design` opens the changes of the old design session again after `Start the design again`; `owns` keeps the stages of `conductstory` off a story while a batch of changes is in progress; the paths of a ready plan and of a running run are in `changerun`; it imports `answers`, `changerun`, `changes`, `common`, `conductheal`, `conductprompt`, `conductrec`, `flows`, `guard`, `simplestory` and `watch`; `conductor`, `conductstory`, `conductend` and `conductsimple` import it |
| `changerun.py` | the batch of change requests of a running run (`to_run`) or of a plan that is ready (`to_plan_ready`) (Story 13): the one stop after the current task (`stop_run`, found again by `stop_sent` in the state, the inbox and the log of the session) and the wait for it with no model (`wait_stop`; a run that ended first refuses the changes with `run-finished`, a run that failed goes to `conductfail`, a stop of the user ends the batch); then for each change in id order the copy of the plan (`copy_of`: `changes/<id>/<story>.md` in the flow folder), the decision `plan-change` in the worktree of the story (`start`, found again by `find_decision`, after the decision `last` of the record), its question and one follow-up decision with the answer (`asked`), the check of the new plan against the copy (`changecheck.problem_of`), one commit of the plan path only with a fixed message that names the change (`commit`, found again by `made_before`) and the task number from the diff (`changecheck.changed_task`); each refusal after a model start puts the copy back (`refuse`, `restore`: with no copy, the plan of the last commit), and so does a batch that ends with no result (`abandon`; also for a decision that a kill left out of `refs`), but only after its model stopped, and not when a newer run works on the plan (`changeresume.replaced_by`, or `run_started` for a ready plan); a run that somebody resumes or starts in the middle of the revision ends the batch and its decision with no copy put back (`start_over`), and a new batch takes the changes that have no commit; the batch of a simple flow at its implement question makes no commit (`Work.commits`), since that plan is in the checkout of the user, and it ends in the phase `committed`, where `conductsimple` checks the plan; it makes no fetch, pull, rebase or merge; the last step of a stopped run is in `changeresume`; it imports `changecheck`, `changeresume`, `changes`, `common`, `conductfail`, `conductheal`, `conductprompt`, `conductrec`, `control`, `decide`, `decidejob`, `designmove`, `flows`, `guard`, `simplestory`, `uncommitted`, `watch`, `watchdog` and `worktree`; `changeapply` imports it, `simpledecide` for the decision of a revision (`find_decision`, `start`) and the batch at the implement question (`begin`, `run_started`), and `conductsimple` for its end (`release`) |
| `changeresume.py` | the end of the batch of a stopped run (Story 13): `resume_run` handles the phases `committed` and `resuming`; a newer run (`replaced_by`: a resume, or a new run of the story by `AP run --step`) means that the run goes on already, and an open journal of a resume (`half_resumed`) is finished with the same session; `changed_inputs` compares the plan, the folder and the flags of the stopped session with the story, and its executor and command with the configs of now; `start` calls `control.resume_session` once and keeps the folder of the conductor process; `applied` writes the last line of each change with its task; `refuse` gives the changes of a run that stays stopped the class `uncommitted` or `resume-failed` (the plan keeps the commit, and the story gets the `run-stopped` question); `release` ends the batch; `user_stopped` finds a later stop of the user in the log of the session: then nothing resumes the run; `end_decisions` stops the model and cancels the open questions of a batch that ends early; a busy lock waits for the next pass; it makes no commit, fetch, pull, rebase or merge; it imports `changecheck`, `changes`, `common`, `conductfail`, `conductheal`, `conductprompt`, `conductrec`, `control`, `decide`, `flows`, `guard`, `journal`, `questions`, `resumematch`, `sessions`, `simplestory` and `uncommitted`; `changerun` and `simpledecide` import it |
| `changecheck.py` | the checks of a plan that a decision model revised for a change request (Story 13): `problem_of` compares the new plan with the copy of the old one (`no-edit`, `lost-work`, `plan-check`), with the current and the older box rules; a box that the model checks needs a new `Skipped:` note in the same task (`checked`, `notes`, `added`); `changed_task` gives the number of the first task that the diff changes; `safe_reason` and `may_hold_secret` keep a text that can hold a secret out of the flow log; it imports `decidecheck`, `decidejob`, `ini`, `plancheck` and `uncommitted`; `changerun` and `changeresume` import it |
| `changes.py` | the change requests of a flow (Story 13): the append-only record `changes.jsonl` (in the state mirror), the ids `c<N>` under `changes.lock`, the checks before a write (`check_text`: empty, too long, a NUL character or a secret; `known_story`; `refusal`: `story-merged` or `flow-stopping`), the new line of a change (`mark`), a refusal with its full reason in the flow log (`refuse`, one entry of the kind `change`), the update lines of `flow next` (`update_lines`: fixed text, ids, the task number and the reason class; the cursor is the count `changes` of the flow's `seen.json`), the views folded from the lines (`views`, `view`, `brief` with no text, `pending`), the fixed reason classes (`REASONS`) and the line "Changes asked by the user" (`block`: at most `BLOCK_CHARS` characters, or the `limit` of a caller such as `decidebrief`, each change cut to its share with `cut`; `fitting` gives the changes that need no cut) in the feedback of a draft, in the job of a question prompt and in the text of a new story plan (`story_block`: each change that the story applied; `plancmd.start_plan` adds it to the text of the runner, not to the target of the session; `take_open` first marks the open changes as applied when no conductor is at work); each change of a simple flow is for its one story (`simplestory.SIMPLE_ID`), and its lines say `flow`; it imports `common`, `conductrec`, `decidejob`, `flowdone`, `flows`, `ini`, `simplestory` and `timing` |
| `handoff.py` | `flow handoff`: the record on the claim of a worker (`record`), when it needs a worker again (`due`, `needed`), the lookups of its CI waits (`poll_checks`), the sessions that the driver waits for (`driver_waits`) and the stories with no work left (`step_ended`); `flowwatch`, `recover` and `waitcli` import it |
| `hooks.py` | the Stop hook, `hook` (runs and flows that need a chat, the account of the chat and its change) |
| `worktree.py` | changed files, snapshots, flow baselines (`flow.json` first), restores |
| `place.py` | branch names, the default branch, worktree paths and setup, `place` |
| `uncommitted.py` | the plan a run ticks, the tasks with all boxes ticked but no commit, and the `resume` refusal text (`exact resume lost:`) |
| `decide.py` | the decision model of a flow event (Story 10): the start (`start`: the record `decisions/<id>/decision.json` with an id under a lock, the secret check, `job.md`, the folder of the event `folder_of`, the command with the rights of a ralphex agent `command_for` and `claude_rights`, the launch of a reserved session id; `new_start` routes each start through `decideroute.route_start`, `command_for` adds the flags of the route, and `first_start` saves `event.txt`), the step of a decision (`advance`: running, lost with the `AP resume` fix, or the strict read of `result.json` and the check of the outcome by `decidecheck`; a failed check settles `gave-up` with its reason class; one check each `ciwait.POLL_S` while the CI of a fix runs), one retry with the same job bytes, the flow budget, and the one driver question of a decision that gave up (none for a fix that the real state refutes); no launch and no question for a quiet flow |
| `decidecheck.py` | the checks of a decision outcome against the real state (Story 10): one check for each pair of the event table (`CHECKS`; `check` gives `(ok, reason class)`, a pair that the event does not allow is not ok; `ci-failed` also reads the published commit and the request in one read of `flow.json` before the lookup, and puts them into the record: `sha`, `checked_pr`; a story with no request is in a publish, so its checks are `pending`): `answered` closes the prompt of the subject session, which did not fail; `fixed` reads the epic (`design check`), a newer run session of the story (`simplestory.of_story`), the checks of the pull request (`ciwait.look_up`, None is not ok), the merge of the story, and a changed plan that `check-plan` takes (`file_sha` at the first start); `asked` needs an open question of the flow with a recommendation, newer than the start. It reads the state only |
| `decidelaunch.py` | the launch rules of a session of kind `decide` (Story 10): its command at a start and at a resume (`command`: from `extra['command']`, else the argv of `restore_from`, never a ralphex runner), its extra (`prepare`: no `command`, no `step`, `wake` `off`), the resume checks that it skips (`resume_skips`), and the meta of the orphan check (`orphan_view`: the job file is the target) |
| `decidejob.py` | the decision model (Story 10): the event kinds with their subject keys, outcomes and commands (`EVENTS`, with the route type of each event in `Event.route`), the limits (`MAX_STARTS`, `MAX_FLOW_STARTS`, `START_TIMEOUT_S`), the text of `job.md` (`build_job`: the section "The Skill Text" of an event with `skill` (`skill_path`, `JobError` `no-skill` when the file is missing), the bounded event text, the rules of the user, the commands with the full `question add` form of `question_line` and the decision key `QUESTION_KEY`, the result contract), the secret check of a job (`secret_in`, `known_secrets`), the strict reader of `result.json` (`parse_result`, `ResultError` with a fixed reason class; `read_plain` reads the file) and the fixed prompt of the command (`prompt_for`) |
| `decidebrief.py` | the brief that routes the start of a decision model (Story 9): `compose` gives the text and its sha, in the same blocks for every event (the event kind and ids, the event text cut to `EVENT_CHARS`, the story section of the epic or the flow task (for a simple flow with the title of its plan), the stage and step of the conductor, what is done with the done and open tasks of the story plan, and the change requests of the user, newest first, at most `CHANGES_CHARS`), at most `TOTAL_CHARS` characters in all; the story section comes from `flows.step_description`, and its secret check reads the source lines (`story_lines`, from `flows.step_text` and `design.step_raw`), else from the saved copy of the accepted epic (`designstart.ACCEPTED`), else it is a fixed line; the text holds no time and no random value; a secret raises `BriefError` with the class `secret`; it reads only; it imports `changes`, `common`, `conductrec`, `decidejob`, `design`, `designstart`, `flows`, `plancheck` and `simplestory` |
| `decideroute.py` | the route of each decision model start (Story 9), asked by `decide.new_start` only: `route_start` composes the brief (`decidebrief`), writes `brief.md` and `event.txt` (`save_event`) beside `job.md`, reuses the route of an earlier start of the same decision that agrouter decided for the same `job_sha` and `brief_sha` (`reusable`), else asks `routing.route_decision`; a repository with no router gets source `rule` with no brief and no call; a secret in the brief or a failed call gives source `default` and a fail class; `start_fields` is the part of the start record, `announce` sends the one fixed `⚠` line through `wake.deliver` and writes one `note` of the flow log for a failed route; `start_rows` lists the routed starts of a flow for the report (a launched start of an older record with no route is a `default` row); it imports `common`, `decidebrief`, `decidejob`, `routing` and `wake` |
| `readiness.py` | the draft reasons of a pull request (`draft_reasons`): the open boxes, the work without a commit, the changed files and the review phase of a run; `branch_tip` |
| `publish.py` | push the run branch, open its pull or merge request; a story publish into `epic/<slug>` with the recorded base; the publish journal (`PUBLISH_STEPS`); what an ended publish of a done run gave, from the log of its session (`ended_publish`: only a publish with a request is in `flow.json`); the pull request helpers (`open_pr_of`: found, none or `PrLookupError`) |
| `gitlock.py` | the Git locks of a flow: `git.lock` (the story steps and the launch of a story run) and the publish lock of each story (a publish and `design merge`); the stop checks under `git.lock` (`require_launch`, `idle_git_lock`) |
| `steps.py` | stories in Git: `design worktree` (the `design-worktree` journal), `design publish` (the final pull request); the Git helpers of the epic branch, which `designstart` and `epicmerge` use |
| `designstart.py` | `design start`: the integration branch and its worktree, the move of the flow changes to it, the restore of the source checkout (the `design-start` journal); `finished`: the epic of flow.json has the path and no `design-start` journal is open |
| `cleanup.py` | the clean-up of merged work: the story worktree and branches (`clean_story`, after `design merge`) and the run worktree of a SIMPLE flow (`clean_flow`, `flow cleanup`) |
| `epicmerge.py` | `design merge`: the journaled merge of a published story into `epic/<slug>` (`MERGE_STEPS`; `no_request`: a story with no request tool merges only with `driver_steps`; `take_remote`: with `driver_steps`, a fast-forward to the integration branch on the remote first), the story table and the backlog items built from `HEAD`, and the completion of the unfinished merges of other stories (only the commit of their journal: a newer published commit is a refusal, and `expect` and `expect_pr` of the conductor refuse a commit or a request with no checks: `CommitChanged`) |
| `rebuild.py` | `flow rebuild`: the restore from the mirror, else a COMPLEX flow written again from its epic and story branches |
| `flowdone.py` | the end of a flow: the state `done` (`close`, `close_epic`, `close_run`; `live_sessions` keep a flow open), the launch or question that opens it again (`reopen`), the record of the conductor of a done flow (`end_record`), the test of a finished flow (`flow_finished`; a merge conflict that a conductor still handles is work left: `conflicted`, `conflict_open`), the test of a final pull request that has the last merge (`epic_published`: its time and `published_all`, which `design publish` writes under `git_lock`: every story was done; `published_waiting` lists the stories a draft waited for, and a draft is the end while none of them is done), `keep_open` (the flow is `reopened` before the epic publish), `flow done` and `mark-reported` with their parsers |
| `designmove.py` | the move of a finished epic to `docs/designs/completed/` in `design publish` (`complete`): its links, its commit and its path in `flow.json`; the undo of a move that a kill stopped (`take_back`) |
| `conductrec.py` | the conductor record of a flow (Story 4, `conductor.json`: `pid`, `token`, `state`, `stage`, `step`, `design_session`, `superseded`, `handled`, `check`, `explain`, `review_qid`, `ask`, `stories`, `epic`, `changes`, `stop_reason`, `restarts`, `restart_mark`, `refused`): `read`, the change under its lock (`edit`, `update`), the story record of the story stages (`story`, `update_story`; a simple flow has the one id `simple`, its own stages `explain`, `decide` and `publish` and its own fields `title`, `goal`, `places`, `place`, `explain`, `question`, `revisions`, `revise` and `published`), the progress of the change requests of a story (`change`, `update_change`, Story 13), the live test of the conductor (`alive`: the pid and its start token), the work test (`pending`: an active flow with work, `simplestory.has_work`, and a record that is not `done`, `stopped` or `refused`), the restart test of the watchdog (`restart_due`: `pending`, a dead conductor and no live holder of `conductor.lock`, `locked`) and the restart budget (`count_restart`: 3 starts in a row that change no step field of the record give `refused`); the owner test of the claim readers (`owns`: `driver_steps` on and a record that is not `done` or `stopped`, also `refused`: `flow recover` and `handoff.needed` start no chat worker for the claim `driver`); it imports only `common`, `flows`, `simplestory` and `timing` |
| `simplestory.py` | the virtual story of a SIMPLE flow (Story 15): its fixed id `SIMPLE_ID` (`simple`) in the `stories` of `conductor.json` (the `steps` of `flow.json` stay empty), `is_simple`, the work rule of a flow for the conductor record (`has_work`: an active flow; a complex one that is not finished; a simple one also with a `publish` in `flow.json`, so a kill before its close is still work), why a flow needs no conductor by its kind, its state or the key (`idle_reason`) and the note text of each kind (`DRIVER_RUNS`); the story helpers that also work with no `steps`: `step_of` (the step of a story, or `view`: the flow in the form of a step), `worktree_of` (the worktree of a story, or the one of the run, else the flow repository), `of_story` (a session of the story: its `step`, or no step), `story_of` (the story of a session), `story_ids` (the stories of a flow: the one id, or the ids of `steps`) and `plan_path` (the plan file now: the run worktree, its `completed/`, the repository, its `completed/`); `given_plan` (the file of `flow start --plan`, until `Plan again` replaced it); the words of the virtual story: `name_of` (`the flow` in place of `story <id>` in a log line) and `ask_text` (the fixed text of each driver question, ids only); it reads the story record as saved (`saved_story`), since `conductrec` imports it; it imports only `common`, `flows`, `layout`, `timing` and `uncommitted`; `conductrec`, `conductor`, `flowcmd`, `decide`, `decidecheck`, `decidebrief`, `conductfail`, `conductheal`, `conductprompt`, `conductstory`, `conductsimple`, `simpledecide`, `simpleexplain`, `changes`, `changeapply`, `changerun` and `changeresume` import it |
| `conductrules.py` | the rules of the user for the conductor (Story 11, open question 21): an entry of the flow decision log with `by user` and the text `rule: skip-review`, `rule: skip-plan-review` (each with `on` or `off`) or `rule: reviewer claude|codex`; the newest entry of a name wins, and an unknown name or argument is no rule (`parse`, `rules`, `skip_review`, `skip_plan_review`, `reviewer`); `review_answer` gives the answer of a plan review pick or findings question of a story plan from the rules, only with an offered option, else None; it imports `answers`, `common` and `patterns` |
| `conductlease.py` | the claim and the leases of the conductor (Story 11, moved out of `conductor.py`): one `Leases` object holds the claim of the label `driver` (`claim`, `release`), its lease (`hold`: `flows.worker_lease`) and the `worker.json` watch lease of each watched session (a set: `watch`, `unwatch`, `watch_set`, `end_all`; the design stage calls `watch_set` with its newest session, as a resumed design session replaces the old one; `hold` holds the claim lease once, and again after `release`); a watch lease changes only when its `pid` is the own pid, and a session with no folder gets no lease; it imports `common` and `flows` |
| `epicexplain.py` | the explanation of an epic for the design-review question (Story 4, open question 18): `write_explain` writes `<flow folder>/epic-explain.md` with no model start, in the compact built-in layout of "Finding explain-summarize" in `hosts.md` (the goal in two sentences, the story table, the waves, an ASCII graph with its **Note:**, the open questions per story, the decisions made without the user); `design_question` gives the arguments of the design-review question (`--approve-design`, `--details-file`, `--decision design`, recommend yes); `conductpr` and `simpleexplain` use its parts (`first_sentences` of a section, `logged_choices` of the decision logs, `choice_row`, `cell`, `link`); it imports only `design`, `common` and `flows` |
| `simpleexplain.py` | the texts of a SIMPLE flow for the user (Story 15, open question 30), with no model: `write_explain` writes `<flow folder>/plan-explain-<n>.md` for round `n` (one more for each `Revise the plan`; `explain_path` gives its path) in the layout of `epicexplain` (the goal in two sentences of the `Overview`, the task table, the files of each `**Files:**` block and of `Files involved`, the test steps, the place of the run with the publish sentence, the decisions made without the user: the flow log and the logs of the plan sessions, also the notes of the driver); `decide_question` gives the arguments of `Implement the plan now?` (the usable places of `AP place`, `usable_places`, then `Revise the plan` and `Stop here`; the reason names the folder, the why, the files that move and a place that is not usable; None when no place can hold the run); `pr_body` writes `<flow folder>/pr-body.md`, the `body_file` of the publish (the plan title, the goal, the state of each task, the line `(autopilot)`; at most `conductpr.LIMIT` characters), from the plan where it is now (`simplestory.plan_path`), or from the `title` and `goal` of the story record when the file is gone; `head_of` gives the title and the goal of a plan; the texts follow the choice of `flow publish-choice`; it imports `common`, `conductpr`, `design`, `epicexplain`, `flows`, `layout`, `place`, `plancheck` and `simplestory` |
| `conductprompt.py` | the prompts of the design session (kind `DESIGN`, Story 4) and of a story plan session (kind `PLAN`, Story 11) that the conductor runs: `handle` takes the open prompt and does what its kind needs, once (the key of `handled_key`: `<session id>:<prompt id>:<sha1 of answers.prompt_key>` in `handled` of `conductor.json`): a review pick or a findings question of the design session takes the Story 3 default at once (`supervisor.prompts.fallback_answer`), and of a plan session takes the answer of a rule of the user (`conductrules.review_answer`, logged `by autopilot` with the rule as the reason), else a decision model (event `review-choice`); the draft gets a queue question with no model (`Accept the epic draft?` with the `design` time, `Accept the plan draft?` with the `draft` time), and none while a change request of the user is open (`draft_changes`: `changeapply` answers it); the job of a question prompt names the open changes (`open_changes`); `Start the first story now?`, `Continue with plan implementation?` and a login prompt get nothing; each other prompt gets a decision model (event `design-prompt` or `plan-prompt`); a prompt of a story run session gets one queue question with no model (`ask_run`: policy key `runtime`, the safe answer of `fallback_answer` as the recommendation, none for a text prompt); while the decision runs, `hold` posts the message of `AP extend --never`, so the safety deadline answers nothing; an `answered` outcome is logged with `trivial: true` (the `⏩` line of `flow next`), `asked` needs nothing more, and `gave-up` waits for the driver question (`Try the decision again`: one new decision; `Stop the story`: the action `stop` for the caller); `catch_up` advances the decisions of the closed prompts of one kind (a prompt that still waits in its session is not closed); a quiet flow gets nothing, and `unhold` gives its held prompt a safety deadline again as the conductor exits; it also holds the helpers that the conductor modules share: `note`, `error_of`, `problem_of` (the error of a failed start) and `driver_question` (find the open driver question with the same text, else add one; with no recommendation it has no timer and takes free text; none in a quiet flow); it imports `answers`, `capabilities`, `changes`, `common`, `conductrec`, `conductrules`, `decide`, `flows`, `gate`, `questions`, `patterns`, `simplestory`, `watch` and `supervisor/` |
| `conductstory.py` | the story stages of the conductor (Story 11): `advance` makes one pass over the stories of the flow after `design start`: each ready story of `flows.ready_steps` (at most `MAX_ACTIVE` active, the one "next ready story" path) gets its worktree (`steps.open_step`), its plan session (`plancmd.start_plan` in the worktree; the prompts go to `conductprompt` with the kind `PLAN`), the `plan check` of its plan file (`ready` or `warnings`), its run (`runcmd.start_run` in the worktree; a prompt of the run gets one queue question, `conductprompt.ask_run`) and the stage `ran` when the run is done; from there `conductend` runs the story (`owns`, `visit`); a story that ended in `flow.json` gets the stage `ended` (`conductend.end_stage`); a story that a batch of change requests owns (`changeapply.owns`) waits in each stage, also `ci` and `merge`; each step reads the story record and `flow.json` first and finds its earlier work (the plan session of the story that `superseded` does not name, the run session that the run-step journal marked), so a kill starts no second plan or run; each pass follows a resume through `guard.newest` and stores the new id; a failed start, a plan that `plan check` refuses or a lost plan session gets one driver question of the story (`Stop the flow`, and `Try again` or `Plan again`, which supersedes the plan session); a run that ended `stopped` with no newer run gets one too (`Stop the flow`, `I resumed the run`), but a run that a batch of change requests stopped gets no question (`changeapply.owns`: the batch resumes it): the conductor never resumes it; a resume of the user while such a question is open cancels the question, and the conductor follows the new session; a newer session also wins over an answer that stops the flow (a timer answer in the sweep of the resume, or a question that a kill left cancelled); a plan session with a long usage limit gets no question; a quiet or finished flow starts nothing; a failed run that no newer run of the story replaced goes to `conductfail`; `conduct` is one pass of the step `stories`: `advance`, then the claim `driver` (stage `plan` while a story plans and no story runs, else `run`), the watch lease of the newest plan or run session of each story (`watch_set`) and the end rule (`conductend.all_ended`, then `epic` and `finish`): the record is `done` only when each story ended in `flow.json`, else `waiting` (`running` when a story record changed) and the process polls; `unhold` gives the held prompt of each plan session a safety deadline again in a quiet flow; a plan session that a kill left with its `session.json` and no registered supervisor gets its supervisor (`conductheal.finish_launch`: `sessions.launch_reserved` with the same id: no watchdog restarts a session that no supervisor registered); the plan file of the runner must stay inside the story worktree (`conductheal.inside`), else it counts as no plan file; a story that is queued again stops the old plan and run session that still run (`conductheal.stop_old`: `control.stop_session`), because the launcher refuses a second plan session for the same story text; an open run-step journal is finished (`conductstory.recover_run`: `runcmd.start_run` resumes it, also when the run archived its plan) before the conductor adopts any run, also a recorded one (a replacement of the limit rule); a plan path that left the worktree since the check starts no run, but an open journal with a session finishes with the plan of its first start; an unreadable plan file counts as no plan file (`plan_verdict`); `conductsimple` uses `plan_session`, `start_plan`, `plan_verdict`, `watch_run` (the watch of a run with what follows a done one and a new start as parameters), `ask`, `wait_ask` and `end_pass` for the virtual story of a SIMPLE flow, and `simpledecide` uses `ask`; a story queued again keeps its session ids while an old session cannot be stopped, and it ends the open run-step journal of the story with the old run (`conductheal.drop_run_journal`); it imports `changeapply`, `common`, `conductend`, `conductfail`, `conductheal`, `conductprompt`, `conductrec`, `decide`, `flowdone`, `flows`, `guard`, `plancheck`, `plancmd`, `questions`, `runcmd`, `simplestory`, `steps` and `watch` |
| `conductci.py` | the CI wait of a story in the conductor (Story 12), with no worker and no model: `no_wait` gives the reason that a story goes on with no CI wait (no pull request, no support for its host, no `gh` or `glab`), else None; `begin` writes the record `ci` of the story ({url, t, checks}) once for each URL; `poll` makes one lookup when `ciwait.poll_due` says so, puts the new `checks` into the record and gives the result (`passed`, `none`, `merged`, `failed`, `manual`, `closed`, `unknown`), or None while the checks run; `stale` (the record has another published commit than the story now: its failure is of an older commit); a result stays until `reset` writes a new record (a new head of the branch, or `Try again`; `new` gives its first fields); a failed lookup with no network is no error; the record is the whole wait, so a conductor that starts again goes on with it; it imports `ciwait`, `common`, `conductrec` and `netwait` |
| `conductfix.py` | the fix cycle of the end stages (Story 12): the decisions `ci-failed` (subject: story, pull request) and `merge-conflict` (subject: story), with `skill` in `decidejob.EVENTS`: `handle` finds or starts the decision of the next attempt and follows it: `fixed` gives `FIXED` (`decidecheck` checked the real state); `asked` waits for the queue answer and puts it into the text of the next attempt, and a stop answer runs the stop path; `gave-up` waits for its driver question (`Try the decision again`: `FIXED` when the real state is good now, else the next attempt; each other answer: the stop path); a fix that the driver found wrong (`decidecheck.REFUTED`) starts the next attempt with no question; a fix whose checks only the user can change (`decidecheck.NEEDS_USER`) gives `USER` and starts none; a fix whose checks have no result yet (`decidecheck.NOT_FINAL`) gives `LATER`, until the CI record of the story is newer than the start of the model (`read_after`); `gone` of the caller gives `FIXED` in place of an attempt or a limit question, when the user ended the cause; one attempt is one decision, a cycle has `ATTEMPTS` (2); no attempt left, a question with no answer or a spent flow budget (`MAX_FLOW_STARTS`) marks the cycle `exhausted` and asks the limit question of the story through the function of the caller (`ask`); `renew` (`Try again`) starts a new cycle: it moves `base` behind the last ref, so it can run twice; each start looks first for a decision after the last ref, so a kill starts nothing twice and a new cycle takes no old decision; `event_text` gives the ids, the attempt, the count of failed checks or the conflict files (at most 20) and the answer of the user; a quiet flow starts nothing; `checked` gives the published commit and request that the newest `ci-failed` decision read before its check (those of the new CI record; the retry of `Try the decision again` saves its own read into the decision with `keep_sha`); `idle` (no fix attempt of `ci-failed` can be open: none yet, or its limit is reached); `settled` follows the decisions of a merged story to their end (also one that a kill left out of the record) and cancels their open questions, False while a model runs; with `stop` it stops that model (`conductheal.stop_old`); it imports `conductheal`, `conductprompt`, `conductrec`, `decide`, `decidecheck`, `decidejob`, `flows` and `questions` |
| `conductpr.py` | the text of the epic pull request (Story 12), with no model: `body` gives the title of the epic, its goal (`epicexplain.goal_text` of the epic file in the epic worktree), the story table (story, title, state, pull request, merged commit) and the last line of `design publish`; at most `LIMIT` (8000) characters: whole rows go from the end of the table, and one line gives their count (`fitted`, also for `simpleexplain`); a missing or unreadable epic file gives the title and the table only; it imports `common` and `epicexplain` |
| `conductpush.py` | the newest commit of a story branch before its merge (Story 12): `unpublished` (the tip of the local branch is not the published commit), `pushed_elsewhere` (the branch on the remote, `remote_tip`, is not the published commit, or Git cannot read it: the checks can belong to another commit) and `fast_forward` (takes the commits of the remote into the story worktree under the publish lock, with no commit of its own, or gives the problem); `newer` joins the first two and leaves out a commit that the epic on the remote already has (`in_epic`); `publish_story` runs `publish.publish_run` in the story worktree and gives its result or its problem (`REFUSALS`); `conductsimple` calls it with no story and its own title and text; `merge_story` runs `epicmerge.merge_step` the same way (`expect`, `expect_pr`: the commit and request whose checks passed; another published one gives `{'changed': True}`); `published` (the last publish of the story ended, for this run) and `open_op` (its journal is open); `behind` (no `published`, or `newer`: the story goes back to `ran`); `offline` (a refusal with no network asks no question: the address of the remote does not answer, and Git cannot read it; `no_network` is the same check for any remote and branch); it imports `common`, `conductprompt`, `decide`, `epicmerge`, `flows`, `gitlock`, `journal`, `netwait`, `publish`, `readiness`, `remotes` and `steps` |
| `conductend.py` | the end of a story and of the epic in the conductor (Story 12): the end rule: `ended` (a story of `flow.json` that is `done`, `failed`, or `blocked` with no `conflicts`), `conflicted` (a story that a merge conflict blocked: it keeps its stage and the flow does not end), `merged` (a `done` story whose record is still in an end stage), `all_ended` (each story ended and none waits for `close`), `end_stage` (the stage `ended`, once, with a note) and `changes_open` (a change request still has work: `changeapply.route` runs and the end waits, before the epic step and the final pull request) and `finish` (waits for `changes_open`, then the record `done`, the note `the stories ran`, the leases and the claim released); the end stages: `owns` (the story has no question of another module and its run is over, or it has a question of this module: `WHYS`) and `visit`, one step of a pass: `publish_stage` (stage `ran`: `conductpush.publish_story`, skipped by `conductpush.published`), `ci_stage` (`conductci.poll`, the event `ci-failed`, the question `ci-other`), `merge_stage` (`merge_now` runs `conductpush.merge_story`, with the commit and request of the CI record: `recheck` sends a story with another published commit or request back to `ci`; a failed record of an older commit (`conductci.stale`) with no fix attempt open goes the same way, with new fix cycles; the event `merge-conflict`; a conflict that the user merged on the host needs no decision) and `close` (a merged story: its decision ended, its open question is cancelled, its cleanup gets one more try); a story with a commit that no publish recorded, here or only on the remote, or with a publish that did not end (`conductpush.behind`), goes back to `ran`, because the merge takes the published commit; `follow_run` sends a story with a newer run back to the stage `run`; `release` stops the fix model and cancels the questions of a story that leaves its end stages with no merge (a newer run, a requeue, `failed`); `renewed` gives the end-stage fields of a story whose work starts again (no CI record, a new decision cycle that keeps the old refs); `ask` and `wait_ask` are the driver questions (`ASKS`, `ask_text`: fixed text, ids and the result class): `Try again` resets the cause (`conductfix.renew`, `conductci.reset`) and then clears the question, each other answer runs the stop path; `epic` is the end of the epic when each story ended: a story that is not `done` gives no pull request (a note), else `open_request` runs `steps.publish_epic` with the text of `conductpr` once (`flowdone.epic_published` finds an earlier publish with the last merge; `flowdone.keep_open` marks the flow `reopened` first, so the watchdog restarts a conductor that a kill stops after the request), and `closed` ends a flow that a live session kept open; its questions are in the record field `epic` (`EPIC_ASKS`, `epic_text`, `ask_epic`, `wait_epic`): `epic-publish` and `epic-no-pr` (`Finish with no pull request`: `flowdone.done_by_hand`); `enabled` is False only with the test-only `AUTOPILOT_END_STAGES=off` and a state root in a temp folder; it imports `changeapply`, `ciwait`, `common`, `conductci`, `conductfix`, `conductpr`, `conductprompt`, `conductpush`, `conductrec`, `decide`, `epicmerge`, `flowdone`, `flows`, `questions`, `steps` and `watchdogjob` |
| `conductasks.py` | the fixed texts of the driver questions of the end stages (Story 12): `ASKS` (the reason of each question of a story, `WHYS` its keys), `ask_text`, `EPIC_ASKS` (options and reason of the epic step), `epic_text` and the option words (`STOP_FLOW`, `TRY_AGAIN`, `FINISH`); ids and fixed words only; `conductend` imports it and keeps the same names; it imports `conductfix` |
| `conductheal.py` | the repairs of `conductstory` after a kill (Story 11): `finish_launch` (a plan or run session with a `session.json` and no registered supervisor: `sessions.launch_reserved` with the same id; the problem text on a failure), `inside` (the plan file of the runner relative to the story worktree, none when it leaves it), `open_run_journal` (the record of the run-step journal of a story when it is still open), `open_worktree_journal` (the same for the new-worktree journal of a plan) and `last_run` (the newest run session of a story, for a simple flow: its run has no run-step journal), `plan_sessions` (the plan sessions of a story that its record does not supersede), `old_plans` (the recorded plan session and, for a story queued again, each unrecorded one, since a kill can come before the record) `stop_old` (stop the plan, run or decision session that the old work of a story leaves running; false when the stop fails), `old_runs` (the run session that an open run-step journal reserved and each active run session of the story, before the story record named it) and `drop_run_journal` (delete that journal after its run stopped, so the new plan never takes the old run back); the finders take the id of a simple flow too (`simplestory.of_story`); it imports `common`, `conductprompt`, `control`, `decide`, `decidelaunch`, `flows`, `guard`, `journal`, `sessions` and `simplestory`; `conductstory`, `conductfix`, `changeapply`, `changerun`, `changeresume` and `conductsimple` import it |
| `conductfail.py` | the failed runs of the story stages (Story 11): a run that failed on a long usage limit in the external review (`limit.handled_by = agent`, phase `external review`) starts again with `--external-review-tool=none` when the log has `rule: skip-review` (once: `limit_rule` names the new run; an ended session keeps no `skip_external`); each other failed run gets a decision of the event `run-failed` (subject: story, session), also a long limit of another kind; `fixed` (`decidecheck.newer_run`): the conductor follows the newer run (`newer_run`); `asked`: the answer of the queue question starts one follow-up decision whose job text holds the question and the answer (`answered`), and a stop answer runs the stop path; `gave-up`: its driver question (`Try the decision again` once, `Stop the story`); no start left (the retry or the follow-up used): one driver question of the story (`Stop the flow`, `Try again`: one more start); a spent flow budget (`MAX_FLOW_STARTS`): one driver question that names `AP resume` (`Stop the flow`, `I resumed the run`), since no model can start; each start finds its decision first, so a kill starts nothing twice; `catch_up` advances the decision of each failed run that a newer run replaced and cancels its open question; it imports `common`, `conductprompt`, `conductrec`, `conductrules`, `decide`, `decidejob`, `flows`, `guard`, `questions` and `simplestory` |
| `conductlaunch.py` | the detached start of the conductor (Story 4): `start(flow, by)` gives `AP flow conduct --flow F --by B` to the service manager of the user with the rules of `jobs.launch_job` (`AUTOPILOT_LAUNCH_METHOD=popen` in tests) and returns at once; the output goes to `<flow folder>/conductor/conductor.log`; `flowcmd` (a flow that gets the kind `simple` or `complex` with `driver_steps = on`) and the watchdog call it, so neither imports `conductor`; it imports only `common`, `hostenv` and `jobs` |
| `conductwatch.py` | the conductor pass of the watchdog (Story 4): for each flow with a `conductor.json` (`watch_pass`) a lost conductor with work left and `driver_steps = on` in its repository starts again through `conductlaunch.start(flow, 'watchdog')`, detached and with no timed child, no commit and no fetch; 3 starts with no progress end the restarts (`refused`: one flow log line and one wake line that names `flow next`, not `flow recover`); `has_work` keeps the watchdog alive while a conductor has work left, live or lost; the keys of a check are `conductor <flow>`; it imports `common`, `conductlaunch`, `conductrec`, `flowdone`, `flows`, `guard`, `timing` and `wake` |
| `conductor.py` | `flow conduct` (Story 4, `driver_steps = on`): the conductor process of a complex flow runs the design stage with no worker and no chat; it holds `conductor.lock` (a second conductor exits with `busy`), the claim and lease of the label `driver` and the `worker.json` watch lease of the design session (through `conductlease`); it finds or starts the design session (`designsession.start_create` with the `cli_args` of `flow.json`, never a session that `superseded` names), hands each prompt to `conductprompt`, runs `design check` on the epic of the result line and a `design-format` decision on a not-ready epic, writes `epic-explain.md`, asks the design-review question once and runs `design start` on a yes (a restart after its end runs it no more: `designstart.finished`); a start by the watchdog continues at the step of the record and keeps its state; a session with no result line or no file, a start that fails and a failed `design start` get one driver question (`Stop the flow`, and `Start the design again` or `Try again`); a failed `design start` of an epic that changed after the yes goes back to `design check` and a new design-review question; after `design start` it releases the design claim and goes on with the step `stories` (`conductstory.conduct`, Story 11), which `step` checks right after the driver question, after `changeapply.route` (the change requests, Story 13: also in a quiet flow and at the end of the stop path); the stop path writes the record `stopped`, releases the claim and the lease and then calls `flowcmd.stop_flow`; it imports `changeapply`, `common`, `conductlaunch`, `conductlease`, `conductprompt`, `conductrec`, `conductsimple`, `conductstory`, `decide`, `design`, `designsession`, `designstart`, `epicexplain`, `flowcmd`, `flows`, `guard`, `jobs`, `qnudge`, `questions`, `simplestory`, `watch` and `watchdogjob` |
| `conductsimple.py` | the passes of the conductor over a SIMPLE flow (Story 15): `conduct`, which `Conductor.step` calls after its checks of a quiet flow and of a final record; one pass does one step of the virtual story, then sets the claim `driver` to the stage of the story (`plan`, `explain`, `decide`, `run`, `publish`), the watch lease and the record state (`conductstory.end_pass`). The stage `plan`: a flow with a task gets one plan session with no `step` in the flow repository (`conductstory.plan_session` and `start_plan`, the same rules as a story of an epic: prompts with the kind `PLAN`, a long usage limit, a lost session, a resume, a kill between the start and the record); a flow that started with a plan file (`simplestory.given_plan`) gets the `plan check` only. A usable plan (`check`, also for a revised plan) puts `plan_file`, `title` and `goal` into the story record, drops the question, the places and the open revision of the plan before it, and goes to the stage `explain`, with `[timeouts] decide = 0` to `decide`. An unusable one gets one driver question (`Stop the flow`, `Plan again`); `Plan again` puts the old session or the path of the given file into `superseded`, and a new plan session starts from the task. The stages `explain` and `decide` are in `simpledecide`. The stage `run` finds its run first (an open new-worktree journal, the recorded run, `conductheal.last_run`), else it starts `AP run` in this process (`runcmd.start_simple_run`) with the arguments of the chosen place and the runner flags of the flow; `conductstory.watch_run` watches it as the run of an epic story (prompts, a resume, a stopped run, `conductfail`), and the limit rule starts it again in the folder of the run. The stage `publish` publishes a run that ended `done` once, with the text of `simpleexplain.pr_body` and the `publish_choice` of the flow: `published` in the story record, the `publish` of `flow.json` or `publish.ended_publish` shows an earlier one. A refused publish gets one driver question (`Stop the flow`, `Try again`), but none with no network (`offline`). `close` ends the flow when `AP publish` did not (a live session, a kill), then the record is `done`; there is no CI wait and no merge. `changeapply.route` runs first in each pass and once more at the end; a batch that owns the flow holds each stage, and `changed` checks the plan after a batch with no run. It calls no runner gate; it imports `changeapply`, `changerun`, `changes`, `common`, `conductend`, `conductfail`, `conductheal`, `conductprompt`, `conductpush`, `conductrec`, `conductstory`, `decide`, `flowdone`, `flows`, `layout`, `place`, `publish`, `questions`, `remotes`, `runcmd`, `simpledecide`, `simpleexplain` and `simplestory`; only `conductor` imports it |
| `simpledecide.py` | the explanation, the implement question and its answers of a SIMPLE flow (Story 15): `explain` finds the place (`place.implementation_place`), writes `plan-explain-<n>.md` (n = `revisions` + 1), puts the offered places into the record (`places`) and asks `Implement the plan now?` once (`asked_before` finds the question of a kill by its sender, its text and its details file; a question of a plan that a new one replaced gives the round the next number); `follow` acts on the answer: a place goes into the record (`place`, with its `run_args`) and the story to the stage `run`, `Stop here` runs the stop path (the flow log names the plan and `AP run --plan`), a cancelled question comes again, and `Revise the plan` opens a round (`revise` in the record): the text of the answer, else a question with no timer (`Revision <n> of the plan: what must change?`), then one `plan-change` decision of `changerun` in the flow repository, the plan check again and a new explanation with a new question; the answer to a question of the model starts one more decision, and a second question, no answer or `Drop the change` ends the round with no change; `gave-up` follows the driver question of `decide`; with `[timeouts] decide = 0` (`implements_unasked`) `take_place` takes the recommended place with no explanation and no question, and writes one log line by `auto` with the reason `decide = 0`; with no usable place there is one driver question with no recommendation (`Stop the flow`, `Try again`, or free text: `wait_place`); a change request of the user comes before the question: `take_changes` starts the batch of `changerun` with no run to stop, and `withdraw` ends a question that is still open; it imports `changeresume`, `changerun`, `changes`, `common`, `conductprompt`, `conductrec`, `conductstory`, `decide`, `epicexplain`, `flows`, `place`, `questions`, `simpleexplain`, `simplestory`, `timing` and `worktree`; only `conductsimple` imports it |
| `flowcmd.py` | `flow start`, `flow kind`, `flow publish-choice`, `flow status`, `flow claim`, `flow release`, `flow stop` (`stop_flow`, `settle_stop`), `flow cleanup`, `design check` (with the lease), `design step` |
| `routerlog.py` | the agrouter pids of a session's runner process tree, and the lines of a shared agrouter log that belong to one session |
| `report.py` | the final report: sessions, steps, router selections, account switches, limit waits, the starts of the decision models (`decision_starts`, from `decideroute.start_rows`), Git |
| `control.py` | `stop` (it waits for an account switch, a watchdog restart or the resume of a batch of change requests that moves the session, then stops the session that goes on), `resume` (the `resume` journal, `RESUME_STEPS`; it keeps the story of the session, and its caller can give the account; `--by watchdog` gives exit code 75 for a busy lock), the stop of the runner that a lost supervisor left (`stop_orphan_runner`), `_shim` |
| `cli.py` | the argparse parser and `main` |
| `supervisor/__init__.py` | `Supervisor` (composed of the mixins below), `cmd_supervise` (`_supervise`) |
| `supervisor/core.py` | the registration (one supervisor per session: `register`), state and events, the launch of each attempt, the runner environment and its temp folder, the runner process, the restart loop, `ResumeBlocked` |
| `supervisor/scan.py` | the output reader (with `scanned_lines`), sections, plan and design review lines (`scan_review` selects them by the mode), the lines of a design session (`scan_design`: the epic path with `take_epic_file`, the result and end lines; `scan_draft_problems`: `draft-problems.md`; `scan_epic_problems`: `epic-problems`), model and router selections, the runner line of a session that is gone (`sessioncarry.log_not_found`) |
| `supervisor/limits.py` | rate-limit episodes and the wait after a limit exit |
| `supervisor/login.py` | the pause of a login that stopped working: the question or the own prompt, the status checks, the end of the pause (`login-restored`) |
| `supervisor/network.py` | the wait of a run whose CLI lost its network: the pauses, the tries, the 24-hour limit, the progress that ends the wait (`network-restored`) |
| `supervisor/prompts.py` | prompts, the inbox, answers, deadlines (for a `queue_prompts` session, `queue: true`: a safety deadline of 3 x `runtime` that a queue question holds, and the supervisor decides an answer at it under the queue lock `questions.lock`, where `question add` checks that the prompt is open; it decides every answer at a deadline under the session lock `answer.lock`, where `answer`, `recommend`, `extend` and the queue delivery check the prompt and write, so a reply that one of them accepted is never replaced; under those locks it only puts the answer in the inbox, and it writes to the runner after it releases them), `describe_prompt`, `fallback_answer`; the runner receipt of a queue answer (`take_answer`, `deliver`); the plan and design drafts (`extract_draft`, `problems_file`), the review context of a plan or design review (`review_prompt`, `review_plan_file`), the answers that the driver always gives itself (`own_answer`: no to "Continue with plan implementation?", `Stop here` to "Start the first story now?") |
| `supervisor/progress.py` | plan progress, task starts and ends (`task-done` only with its commit), `task-waiting`, `all-tasks-done`, heartbeats, stalls, commits; the phase line of a design session (`noun: design`) |
| `supervisor/attention.py` | why the owner chat is needed (for a flow session no routine event), waking it (the flow's chat and one wake line per flow for a flow session), the line that waits for a pending wake-up (`left_to_wake_up`) or that the idle wake-up sends (`left_to_idle_wake`), the one line of a run that ended after the last wake line (`late_end`), lingering after the end, a later session of the same flow and step |
| `supervisor/survive.py` | the loss checks of a live run: lost state records (restore, else write them from memory) and a lost worktree (report, stop, no restart); `leave_worktree` |
| `supervisor/decision.py` | the one attempt of a decision model (`run_decide`): no restart loop and no prompt scan, the real state folder in its environment (`decide_env`), the inbox and the loss checks, the time limit `timeout_s`; `done` for exit code 0, else `failed` with fixed text (`exit code N`, `timeout`, `start failed`); the events `decision-start` and `decision-end` |
| `supervisor/restore.py` | the state that a new supervisor takes over from a lost one (restart counters, queued stop, limit wait, login pause, network wait, open prompt, the mark of the router warning, the epic path of a design session); a session that ended gives nothing; the event of a watchdog restart; the queue check at the first prompt of the new runner |

`tests/test_autopilot_layout.py` keeps this layout: every package module has
600 lines or fewer, `autopilot.py` has 40 lines or fewer, every module parses
as Python 3.9, and every import is the standard library or the package.
