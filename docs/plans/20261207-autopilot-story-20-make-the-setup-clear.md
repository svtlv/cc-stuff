# Story 20: Make the setup clear for new and existing users

## Overview
Setup always checks first. Then it follows one of three paths. The chat reads the repository and asks the questions. The driver does the file work, the checks and the gate. Setup ends with a final check by use. New work starts only when each required item is ready. After a new tool version, setup asks about each changed setting one time.

```
AP tools (system, package manager) ─► chat reads the repository ─► tool list
                                                                      │
doctor --setup --repo-tools <list> ◄──────────────────────────────────┘
   │  setup_case + setup_gate + tool_check + notify
   ├─ new ──────► classifier ─► tools ─► config ─► key ─► notifications ─┐
   ├─ ready ────► start (default) or update ─────────────────────────────┼─► final check ─► original request
   └─ problems ─► show each problem ─► fix (recommended) or update ──────┘
```
**Note:** the chat finds what the repository needs. `doctor` names the case and the open items. `AP classifier` and `AP notifications` change only global user configs and never print a secret.

```
AP setup-check ─► environment of the runner (same code as the launch)
   ├─ tools start ─ agent logins ─ Git push dry run    fast: setup and gate
   ├─ --routing: one paid router decision              setup only, after a yes
   └─ chat: dependencies and shortest build, one time  setup only
          │
          ▼
   table ─► problem ─► fix ─► check again
         └► each required item ready ─► "Setup is complete" ─► original request
```
**Note:** the final check uses each part one time. A later flow repeats only the fast part.

```
new work ─► gate ready? ─ yes ─► offer optional items (timed) ─► start
                 └─ no ──► setup ─► user steps ─► "done" ─► check again
                             ▲──────────── still missing ──────────┘
existing flow, resume, runner restart, story worker, recovery ─► no gate
```
**Note:** only new work waits. Work that exists already never waits for the gate.

```
tool version = recorded version ──► nothing to do, no process
tool version is new ──► read the template ─► compare with the record ─► open changes
                                                   │
   removed or not valid ─► required item ──────────┤
   new, new choice, new built-in value ─► optional ┘─► one question per topic ─► answer remembered
```
**Note:** the driver finds the changes. The chat asks the questions. An answered change does not come back.

Epic: `docs/designs/20261206-autopilot-limit-recovery.md`, "Story 20". Depends on: none.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/`: new `userconfig.py`, `classifier.py`, `notify.py`, `toolcheck.py`, `tools.py`, `gate.py`, `setupcheck.py`, `setupcli.py`, `findcli.py`, `templaterecord.py`, `configvalid.py`, `configchanges.py`, `configwrite.py`; change `doctor.py`, `cli.py`, `configfile.py`, `ini.py`, `templates.py`, `capabilities.py`, `sessions.py`, `runcmd.py`, `flowcmd.py`, `hostenv.py`, `remotes.py`, `common.py`, `updates.py`, `supervisor/core.py`
  - `autopilot/skills/autopilot-setup/`: `SKILL.md`, `references/config-recipes.md`, `reconfigure.md`, `install.md`, new `classifier-key.md`, `tool-check.md`, `notifications.md`, `final-check.md`, `config-updates.md`, `repo-config.md`, `response-times-setup.md`
  - `autopilot/skills/`: `SKILL.md` of `autopilot`, `autopilot-design`, `autopilot-plan`, `autopilot-run`
  - `autopilot/skills/autopilot/references/`: `preflight.md`, `response-times.md`, `orchestrator.md`, `worker.md`, `driver.md`, `windows.md`
  - `tests/`: new `test_autopilot_setup.py`, `test_autopilot_tools.py`, `test_autopilot_notify.py`, `test_autopilot_gate.py`, `test_autopilot_setupcheck.py`, `test_autopilot_changes.py`, `autopilot_ready.py`, new template fixtures; change `test_autopilot_question_rules.py` and the tests that start flows, plans and runs
  - `autopilot/README.md`, the epic file, `docs/backlog/`
- Related patterns:
  - `templates.router_template()`, `templates.runner_template()` and `templates.autopilot_template()` give the full templates.
  - `ini.ini_active` reads a file as agrouter and ralphex read it.
  - `configfile.write_atomic` keeps a link, the mode and the ACLs.
  - `ini.router_config_paths`, `ini.cli_config_paths` and `timing.autopilot_config_paths` respect `AGROUTER_CONFIG_DIR`, `RALPHEX_CONFIG_DIR` and `AUTOPILOT_CONFIG`.
  - `updates.tool_info` and `updates.version_tag` read tool versions.
  - `remotes.git_remote` and `remotes.remote_host` name the host of the remote. `remotes.git_ssh` gives the SSH command of the user.
  - `capabilities.review_capability` and `codex_fallback_blocker` tell if an agent is usable.
  - `routing.repo_classifier_keys` finds a repository router config that can send the key to another place.
  - `cli.py` has `AP notify --text` for desktop notices. The ralphex notifications get the command `AP notifications`.
  - `sessions.start_job` and `supervisor/core.py` `spawn` build the environment with `hostenv.clean_env()` and `account.env_for()`.
- Dependencies: standard library only. Python 3.9+. No new config key. No Orca.

## Facts about ralphex.windows notifications
Checked in the config template and the source of `v1.7.0-windows.4`, and in the key names of the installed `v1.7.0-windows.5` binary.

| Channel | Needed values | Secret values |
|---|---|---|
| `telegram` | `notify_telegram_token`, `notify_telegram_chat` | token |
| `slack` | `notify_slack_token`, `notify_slack_channel` | token |
| `email` | `notify_smtp_host`, `notify_email_from`, `notify_email_to` | `notify_smtp_password` |
| `webhook` | `notify_webhook_urls` | the URLs |
| `custom` | `notify_custom_script` | none |

- Other keys: `notify_channels`, `notify_on_error`, `notify_on_complete`, `notify_timeout_ms`, `notify_smtp_port`, `notify_smtp_username`, `notify_smtp_starttls`.
- ralphex has no command that sends a test message. The driver sends it.
- A channel that is on with a missing needed value stops every run (`create notification service`). An unknown channel name does the same.
- A repository file merges over the global file. An empty repository line replaces a global value only for `notify_channels`, `notify_email_to` and `notify_webhook_urls`.
- The start of the `telegram` channel makes a live API call.
- An empty `notify_smtp_port =` or `notify_smtp_starttls =` is a parse error.
- A bad or empty `notify_on_error`, `notify_on_complete` or `notify_timeout_ms` is a load error (checked with `v1.7.0-windows.5`). The two switches accept `1 t T true TRUE True yes YES Yes y on ON On` and `0 f F false FALSE False no NO No n off OFF Off`. The timeout is a whole number, 0 or more.
- The runner flags `--codex`, `--config-dir`, `--claude-command` and `--claude-args` change the executor, the global config folder or the command of one run.

## Facts about the runner environment and agrouter
Checked in the driver code and in the agrouter source at `v1.0.2`.

- `hostenv.clean_env()` removes session variables and keeps `PATH` without a change. So today the runner gets each `PATH` folder of the chat.
- With `--cli`, a failed routing can end with exit code 0. The JSON then has a `reason` field.
- `classifier_unauthorized` means HTTP 401. HTTP 403 gives `classifier_api_error`.
- With `AGROUTER_DEBUG=1`, stderr names the HTTP status. It never prints the key.
- agrouter asks the `cli`, `model` and `effort` stages one after the other, one request for each stage with two or more options. `--doc` adds requests. With one option left, it sends no request.
- `--verbose` prints each stage with `skipped`. agrouter reads `.agrouter/config` from its current folder.
- agrouter repeats a request that gets HTTP 429, 503 or 529, within `[agrouter] timeout`.
- The agrouter template comments out defaults and examples alike. In `[classifier.typesafe]` a long context example repeats `long_context`, `request_tokens` and `bytes_per_token` with other values, and adds the `[agrouter]` key `timeout`.

## Facts about config errors
Checked with the installed tools, with temporary config folders only.

- `ralphex.windows <missing plan>` in an empty folder with no Git repository loads the config and stops. A bad value gives `error: load config: ... invalid <key>`. ralphex accepts a key that it does not know.
- Before it stops, ralphex starts the notification channels. With a `vcs_command` other than `git`, it also runs that command.
- ralphex writes default files into its config folder when it loads the config.
- `agrouter --api-key= -p <text>` gives `agrouter: config: [<section>] <key> ...` and exit code 2 for an unknown key or a bad value. It sends no request.
- Both error texts can hold the value of the user.

## Decisions
1. Open question 26: as proposed. A repository with `.ralphex/config` that does not use agrouter needs neither agrouter nor the key. `doctor` does not list them, and `plan` and `run` do not ask for agrouter. Without a repository config, both are needed.
2. Open question 27: as proposed. Setup does not offer to paste a key. The editor is the default and `AGROUTER_CLASSIFIER_API_KEY` is the other way. Setup stores a pasted key with `--value-stdin` and never prints it. The same rule covers notification secrets.
3. `doctor` reports `setup_case`. The first match wins.

   | Case | Condition |
   |---|---|
   | `new` | A needed key is missing, or no ralphex config and no global agrouter config exists |
   | `problems` | A required gate item is open, or there is a `setup_incomplete` line, doc drift, a readable secret file, or a missing or logged-out `gh` or `glab` |
   | `ready` | All other states. A newer version, no notifications or an optional config change keep `ready` |

   When `setup-check` finds a required problem, the chat treats `ready` as `problems`.
4. A missing item:

   | Item | Gate | Setup |
   |---|---|---|
   | ralphex, agrouter (when needed), Git, Python | required | installs it, or shows the steps and waits |
   | A usable agent with a login | required | installs or logs in, or shows the steps and waits |
   | The classifier key (when needed) | required | asks and waits; "No router" is the other choice |
   | Missing repository configs | required | writes them |
   | Repository tools of the list | required | installs, or waits; the user can correct a wrong entry |
   | A Git login with no prompt (when a remote exists) | required | shows the fix and waits |
   | A removed setting that a user file sets, or a value that is not valid | required | shows the fix and asks before it changes the file |
   | A notification setting that stops ralphex (decision 10) | required | shows the fix and asks before it changes a file |
   | A push right (read-only remote), `gh` or `glab`, the second review model, notifications that are off, a newer version, partial configs, other advice | optional | offers it; the user can skip it |
   | A new setting, a new choice, a changed built-in value | optional | asks one time |

   After a skip of an optional item, setup does not ask about it again in the same conversation. A required item has no skip. The driver stores an answer only for a config change (decision 31).
5. A usable agent is the executor CLI with a login, or the Codex fallback that the driver supports. The second CLI is optional. When no agent is usable, both rows are required in the table, and one is sufficient.
6. A login state is `true`, `false` or `null`. `null` means that the driver cannot check it (a sandbox without network, an unreadable `claude auth status` output). `null` never blocks and is not a problem. `plan` and `run` follow the same rule: an unchecked Claude login does not refuse the start. A usable Codex fallback that is not blocked still takes over, as today. Else the start uses the configured executor and logs a note.
7. The new tool version checks and the `gh` or `glab` login run only with `doctor --setup`, `AP tools` and `AP setup-check`. A normal `doctor` keeps its agent login checks. It adds only `PATH` lookups, local Git calls and the config change detection of decision 26. Each version read of a normal `doctor` (runner, router, codex, plan review support) and the detection use the cached versions of the record. They start a version process only when a tool file changed. The three commands above always read the versions again and update the cache.
8. How a command writes a global config:

   | State of the file | Action |
   |---|---|
   | Missing or empty | Write the full template with all values commented, activate only the needed lines, mode 0600 |
   | Template with no active line | Activate the same lines in place |
   | Any other file | Insert only the missing lines. Keep every other line and its line end |

   One exception: a provider change updates an active `classifier_provider` that names the other provider.
9. `AP classifier` and `AP notifications` refuse a target file inside a Git repository, as `config-set` does for secrets. The message tells the user to edit the file by hand.
10. `AP notifications` puts a channel into `notify_channels` only when its needed values are set. A setting that stops ralphex is a required item. The driver reads the effective values, as ralphex merges the global and repository files:

    | Effective setting | Fix |
    |---|---|
    | A channel that is on with a missing needed value | set the value, or turn the channel off in the file that turns it on |
    | An unknown channel name | correct or remove the name |
    | An empty `notify_smtp_port =` or `notify_smtp_starttls =` line | set a value, or comment the line out |
    | A `notify_on_error` or `notify_on_complete` value that is not a switch word of ralphex, also an empty one | set `true` or `false`, or comment the line out |
    | A `notify_timeout_ms` value that is not a whole number of 0 or more, also an empty one | set a number, or comment the line out |

    The driver checks these rows on each readiness check (`doctor`, `setup-check` and the gate), also when no channel is on. So a later edit cannot pass the gate.

11. The test message comes from the driver and uses only the global file. So a repository config cannot choose the address or the script.
12. Repository tools (group 3): the chat finds them, in any language. The driver has no language list and detects nothing from file names. It checks only the tools in the list.
13. The tool list is JSON, from a file or from stdin (`-`):

    ```json
    [{"command": "dotnet", "version": ">=8.0", "version_args": "--list-sdks",
      "source": "global.json", "why": "build and tests", "package": "dotnet-sdk-8.0"}]
    ```

    Only `command` is necessary. With no `package`, the driver gives no install command, and the chat supplies one.
14. Version requirements:

    | Form | Meaning |
    |---|---|
    | `>=20` | minimum |
    | `==8.0.100` | exact |
    | `3.11`, `3.11.x` | prefix |
    | any other text | `fits: null`; the chat judges it; not a problem |

    A version that the driver cannot read also gives `null`. A wrong version counts as a missing tool. When a tool reports more than one installed version, one that fits is sufficient.
15. Repository text is untrusted:

    | Risk | Rule |
    |---|---|
    | Shell text or a path as a command | Accept only a bare name of letters, digits and `._+-`, with no leading `-` |
    | A file in the repository starts | Own lookup in absolute `PATH` folders only; skip the repository and the current folder (see below for the home folder) |
    | A link in a `PATH` folder points to a repository file | Follow the links of the found file before a start. A real path in the repository or the current folder is never started: `repo_only` |
    | Arguments do harm | `version_args` only from `--version`, `-version`, `version`, `-V`, `--list-sdks`, `--list-runtimes` |
    | Project files change the run | Start in a new empty temporary folder, with no shell and a short timeout |
    | Bad package name | Refuse spaces, `/`, `:`, a leading or trailing `-`, and `.deb` or `.rpm` names |

    When the current folder is the home folder or a parent of it (also `/` or a drive root), the current folder rule covers only a file directly in that folder, not in its subfolders. So setup from the home folder still starts a tool in `~/.local/bin`. The repository rule does not change.

    A version manager that selects per folder then shows its global version. A tool that is only inside the repository gets `repo_only: true`: it is not started and is not a problem. A refused entry is not checked and does not block; the chat corrects it.
16. `doctor` reports `setup_gate`: `{required: [{item, text, fix}], optional: [{item, text, fix}], ready}`. It lists only open items. `ready` is true when `required` is empty. Repository tools count only with `--repo-tools`.
17. The driver gate runs only when a command starts new work:

    | Command | Gate |
    |---|---|
    | `flow start` | yes |
    | `plan`, `plan-review`, `run` with no existing flow | yes |
    | The same with an existing flow, `resume`, a runner restart, a watchdog action, a limit recovery | no |
    | A rerun that continues an open `run --new-worktree` journal | no |

    A flow exists when it has a `flow.json`, or when a `session.json` of this repository records its ID. The second case is a standalone flow: a later command passes the ID that the driver made. An ID with neither of the two is not a flow, so the gate runs.

    It checks only quick local items: ralphex, agrouter, Git, Python, an agent CLI, the key, the repository configs, the effective notification settings, and the recorded config changes that are required. It starts no process for a login or a template. `plan` and `run` keep their login check (with the rule of decision 6), and preflight checks the login before a new flow. The repository tools come from the skill. The refusal lists each open item with its fix, and nothing starts.
18. When preflight checks:

    | Moment | Check |
    |---|---|
    | First new work in a conversation | `AP tools`, the chat reads the repository, then `doctor` and `AP setup-check --repo-tools` |
    | Later new work, same repository, no source of the list changed and no new file that can name a tool | `doctor` and `AP setup-check` with the kept list; the chat does not read the repository again |
    | Another repository, a changed or removed source, or a new file that can name a tool | the first row again |
    | An existing flow, a resume, a worker | no gate |

    With the list, the chat keeps the checked commit, the `git hash-object` value of each source, and the untracked files (`git ls-files --others --exclude-standard`). Later it compares them and also reads `git diff --name-status <checked commit>`. A new tracked or untracked file counts when it can be a CI, build, project, version or instruction file. In doubt, the chat reads the repository again.

    New work waits when `setup_gate.ready` or `setup-check.ready` is false.
19. An effect for existing users: a repository with a missing repository config waits for setup before new work, also when runs work today without it. The epic makes these files required.
20. The environment of the final check comes from the code of the launch. `sessions.launch_env(record, path_rule)` holds the build that `start_job` has today, and both use it. `hostenv.clean_env()` does not change. A separate function in `hostenv.py` removes from `PATH` the folders that end with a chat session:

    | Folder | Owner |
    |---|---|
    | `bin` beside a `session.json` | an older autopilot session |
    | below `CODEX_HOME/tmp` (default `~/.codex/tmp`) | one Codex session |
    | below `CLAUDE_CONFIG_DIR/plugins` (default `~/.claude/plugins`) | Claude Code plugin folders |

    Only new work gets this rule. A mark in `flow.json` and `session.json` records it:

    | Launch | `PATH` rule |
    |---|---|
    | `flow start`, or a new session with no flow | on, and recorded |
    | A new session of a flow | the mark of the flow; for a standalone flow, the mark of its newest session |
    | A resume, a recovery, a continued journal | the mark of the source session |
    | A flow or session with no mark (made before this version) | off: `PATH` as today |

    All other folders stay. The supervisor adds its own `bin` folder as today, and its runner restarts keep the `PATH` of the first start. `setup-check` uses the rule. A tool that is on the `PATH` of the chat and not on this `PATH` is a problem. The fix names the folder.
21. The items of `AP setup-check`. `ready` is `true`, `false` or `null` for each item. `null` never blocks. The top `ready` is false only when a required item is `false`.

    | Item | How | Required | Fast gate |
    |---|---|---|---|
    | Local items of the gate (key present, repository configs, notification settings, config changes) | `gate.py` | yes | yes |
    | Each required tool | starts and gives a version, on the runner `PATH` | yes | yes |
    | Agent logins | status command in the runner environment | one usable agent | yes |
    | Git remote login (when a remote exists) | push dry run | yes | yes |
    | Git push right (when a remote exists) | the same dry run: `false` or `null`, never `true` | no | yes |
    | `gh` or `glab` login | `auth status` | no | yes |
    | Router decision with the key | one paid classifier question, with the retries of agrouter | yes, when the router is needed | no: only `--routing` |
    | Repository build | the chat | only a missing tool or dependency | no |

    The fast part runs the tool checks in parallel and takes a few seconds.

    The required tools are the commands that the launcher selects, not any copy on `PATH`:

    | Command | Selected by | Check |
    |---|---|---|
    | Runner | `findcli.find_cli()` in the runner environment (`AUTOPILOT_CLI` first) | start it |
    | Executor | effective `claude_command` or `codex_command` (default `claude`, `codex`) | start it |
    | Router, and the CLI behind it | the router recipe | start `agrouter` and the CLI directly, each by its own name |
    | A router wrapper (a `codex_command` that routes, such as `codex-agrouter.sh`) | the config | the file exists and can start; never start it |
    | Another command that a repository file sets, or a runner flag that points into the repository | that file or flag | look it up only; never start it; `null` |

    No check sends `--version` through a wrapper or through `agrouter exec`: that can send a paid routing request.

    The effective config is the runner flags of the request over the repository file over the global file. `--config-dir` replaces the global folder. `--codex` selects the Codex executor. `--claude-command` and `--claude-args` replace the two values. One function in `gate.py` builds it for the gate, `doctor`, `setup-check` and `new_command()`.

    A selected command that is missing is `false`. The gate, `setup-check` and `new_command()` use one function for the agent state of the selected executor. A custom command that is not `claude`, `codex` or the router gives the login state `null`.
22. Does a tool start:

    | Result | `starts` |
    |---|---|
    | Exit code 0 | `true` |
    | The process cannot start, exit code 126 or 127, a signal, a Windows loader error | `false` |
    | Another exit code for ralphex, agrouter, Git, Python, an agent, or an entry with `version_args` | `false` |
    | Another exit code for a command of the user in place of an agent CLI | `null`: the driver does not know its arguments |
    | Another exit code for a repository tool without `version_args` | `null`; the chat sets `version_args` and checks again |
    | Timeout | `null` |

23. The router decision asks one classification question. agrouter sends it again after HTTP 429, 503 or 529, until its timeout. So one decision can be more than one paid request. The consent question says this. First, `routing.repo_classifier_keys(repo)` runs. When it finds a `url`, an `api_key` or an unknown `classifier_provider`, or cannot read the file, agrouter does not start. The item is then `null`. Its text names the keys and says that runs send the classifier key to the place that the repository chose.

    Then the driver runs `agrouter --cli <usable CLI> --verbose -p "rename one local variable"` with the runner environment and `AGROUTER_DEBUG=1`. It runs in a new empty temporary folder, with a `.agrouter/config` that the driver writes:

    | Line | Effect |
    |---|---|
    | `classifier_provider` = the effective provider of the repository | the same key as a run |
    | `enabled = false` for each `[model.<section>]` of this CLI but one with two or more efforts | only the `effort` stage asks |
    | A short `[agrouter] timeout` | limits the repeats after an overload answer |

    The model sections come from `templates.router_template()` and the global config. With `--cli`, one model and no `--doc`, only one stage can ask. When no model has two or more efforts, agrouter does not start.

    | Result | State |
    |---|---|
    | No `reason`, and exactly one stage with `skipped: false` | ready |
    | `classifier_unauthorized`, or HTTP 403 | refused key: back to the key question |
    | `classifier_no_key` | missing key |
    | An `agrouter: config:` error | config problem |
    | Network, timeout, another HTTP status, other failure | `null`: not a refused key |
    | Each stage skipped (no request), or no usable model | `null` |

    The output holds only a fixed text, the reason code, the key names and the HTTP status. It never holds stderr of agrouter.
24. The Git check is a push dry run, because a public HTTPS remote can be read with no login:

    `git push --dry-run --no-verify --no-signed --no-follow-tags --recurse-submodules=no --porcelain <remote> HEAD:refs/heads/autopilot-setup-check-<random>`

    It shows that the remote answers and accepts the login, and it changes nothing. It does not prove that the server accepts a write: server hooks and branch rules can still refuse it. So after a success, the login is ready and the push right is `null`, with the text "push access not verified".

    | Prompt source | Setting |
    |---|---|
    | Terminal | `GIT_TERMINAL_PROMPT=0`, no stdin, a new session |
    | Askpass | `GIT_ASKPASS=` (empty), `SSH_ASKPASS_REQUIRE=never` |
    | Credential manager | `GCM_INTERACTIVE=never`, `-c credential.interactive=false` |
    | SSH | The command of the user (`GIT_SSH_COMMAND`, `core.sshCommand`, `GIT_SSH`, `ssh`) plus `-o BatchMode=yes -o ConnectTimeout=8`; `-batch` for plink |

    The timeout is 15 seconds, and it ends the whole process tree. A password prompt or a login error is a required problem. A login that works with no push right (a read-only remote) is an optional problem: runs then keep their commits local, as today. An epic is different: `design start` must push `epic/<slug>`, so it stops there. The text of the problem says both. A network error, a timeout or an unknown error is `null`. No remote or no commit: skip. The output never holds the Git output or a URL with a password.

    | Git answer | State |
    |---|---|
    | A blocked password prompt, `Authentication failed`, HTTP 401, `Permission denied (publickey)`, a failed host key check, `Repository not found` | required problem |
    | HTTP 403, `Permission to <repository> denied`, a read-only deploy key, a refused push of GitLab | optional problem: read-only remote |
    | Any other failure | `null` |

25. The chat does the build check. It names the command for the dependencies and the shortest build or check. It asks first when a command is slow or changes files. It runs each one time, with the runner `PATH` from `setup-check`.

    | Result | Effect |
    |---|---|
    | Passes | ready |
    | The code of the project fails | reported; does not block |
    | A tool or a dependency is missing | setup problem |
    | The user says no to the command | "not checked"; does not block |

26. Open question 28: the record is `config-templates.json` in the autopilot state folder.

    | The record holds | The record never holds |
    |---|---|
    | Per tool and version: key names, built-in values, comment text of the template | A value of the user |
    | Per tool, also codex: path, size and time of the tool file, with its version line | |
    | Removed keys, open changes, answers | A secret |
    | Per repository: the last checked version, file times and sizes, key names | Text of a tool error |

    `doctor` and `AP config-changes` use the cached version of the record. The detection runs `--version` only when the path, size or time of the tool file changed. The template is read only when the version is not the recorded one. The autopilot version comes from its `plugin.json`. The version cache lives in `updates.py`, and `updates.tool_info` and `runner_has_plan_review` use it. A failed template read changes no record and blocks nothing. A template can repeat a key in one section as an example. The first line of the key gives the built-in value. From the first repeated key to the next section header, the lines are comment text only. With no record, the driver records the installed version and reports only values that are not valid now. When a sandbox moves the state folder into `.git`, that repository has its own record.
27. Kinds of change:

    | Kind | Reported when | Gate | Answers |
    |---|---|---|---|
    | `new` | The new template has a key that the record does not have, and no user file sets it | optional | `applied`, `keep` |
    | `choice` | The comment text of a key or a section changed | optional | `applied`, `keep` |
    | `default` | The built-in value changed, and no global or repository file sets the key | optional | `applied`, `keep` |
    | `removed` | The old record has the key, the new template does not, and an active line of a user file sets it | required | `applied`, `keep` ("the tool still accepts it") |
    | `invalid` | The tool itself proves that a value or a key is not valid (decision 29) | required | `applied` |

    A rename shows as `removed`, with the new keys of the same section as candidates. When a key is `removed` and `invalid`, the driver reports only `invalid`.
28. The record moves to the new version only together with the open changes. A second upgrade keeps each open change. A key that comes back leaves the removed list. The removed list stays in the record, so the driver also finds a removed setting in another repository. This needs only file reads.
29. A value is not valid only on clear proof:

    | Tool | Proof |
    |---|---|
    | ralphex | `error: load config:` that names a key which an active user line sets |
    | agrouter | `agrouter: config:` that names a section and key which an active user line sets |
    | autopilot | A response time that the driver cannot parse |

    The check works on a copy of the global and repository files in a temporary folder. The copy has no secret value, no `vcs_command` and no `notify_channels`, so ralphex runs no configured command and starts no channel. The driver reads keys as `repo_classifier_keys` does. When one of these two keys can still be in the copy, ralphex does not start and the result is `null`. The check uses no key, sends no request and starts no run. Any other failure is `null` and blocks nothing. The check runs one time for each repository and tool version. It runs again only while an `invalid` change is open and a config file changed.
30. The output of a config change holds the tool, the key, the file, the old and new template text and the old and new built-in value. It never holds a user value or the error text of a tool.
31. Each answer is remembered, so the same change is asked one time. `keep` for a `removed` line is remembered for that file only. A required change also closes when the line is gone or valid. An `invalid` change closes only when a new validity check passes or no longer names its key, also after `--write` or `--answer <id>=applied`. A `null` result keeps it open. A timed offer with no reply records `keep`, changes no file and goes into the final report.
32. A write for a config change:

    | Rule | Detail |
    |---|---|
    | Diff first | The command shows the changed lines with secret values redacted. It writes only with `--write` |
    | Other lines | Each other line and its line end stay |
    | Place | The user picks "this repository" or "only this user" |
    | Personal values | A `notify_*` key or a secret goes only to the global file |
    | Line breaks | Refuse a line break in a key, section, value or new key name, with the guard of `config-set` |
    | Rename | The new key is a candidate of the new template in the same section, and the target file does not set it |
    | Check first | Before each write, of each kind of change, check the proposed line alone with decision 29, and the notification rows of decision 10 on the result. A proven bad value or a `null` check writes nothing. A secret and `vcs_command` have no tool check |

    The command checks all rules, for the old and the new key, before it writes any file.

33. Codex must really work. The driver runs `codex sandbox -- true` (Windows: `codex sandbox -- cmd /c exit 0`) when Codex does reviews or is the executor:

    | Effective sandbox of that use | Check |
    |---|---|
    | `danger-full-access`: set in `codex_sandbox`, or the built-in value of the Codex executor (also of the Codex fallback) | skipped, with no warning: that mode has no sandbox. Codex stays usable for the work and for the reviews |
    | `RALPHEX_DOCKER=1` in the environment of the runner (ralphex turns the sandbox off) | skipped, with no warning |
    | All other values (the built-in value of a Codex review in the Claude setup is `read-only`) | runs |

    A value in `codex_sandbox` replaces both built-in values. In a Codex setup, the reviews are part of the executor use.

    | Result | State of that use |
    |---|---|
    | Exit code 0 | usable |
    | Another exit code, but not 2 | `usable: false`, the last error line is the `reason`, and `fix` holds the commands when the driver knows them |
    | Inside a Codex sandbox (`CODEX_SANDBOX*` in the environment of the driver), a Codex version with no such command (exit code 2, the usage error of the Codex command line; `true` and `cmd /c exit 0` never give it), not supported on this system, or a timeout | unknown: `usable` does not change and nothing blocks |

    The check has no model call, no shell and a timeout of 10 seconds. It starts in a new empty temporary folder. It finds `codex` as the login check does. It never starts a wrapper. The state "usable" of one use does not change the other: a Claude setup with a failed sandbox skips the Codex reviews, and its Codex fallback with the built-in `danger-full-access` stays usable. A failed sandbox follows the gate rule of the agents: required only when no agent can do the work, else optional. It never stops an existing flow or a resume.

    The driver keeps two Codex states, so one use never changes the other:

    | State | Sandbox of the check | Readers |
    |---|---|---|
    | `reviews.codex` (review use) | `codex_sandbox`, else `read-only` in the Claude setup and `danger-full-access` in the Codex setup | `code_review` |
    | `reviews.codex_executor` (work use) | `codex_sandbox`, else `danger-full-access` | `execution`, the fallback in `review_capability`, the supervisor fallback, the agent state of the gate and `setup-check` |

    A new session of an existing flow goes through `new_command()`. There a failed sandbox does not change the work use: the configured executor and the Codex fallback start as without the check, and `new_command()` logs a note with the error and the fix. Without a flow, a failed sandbox counts as an agent that is not usable.

    The error `bwrap: loopback: Failed RTM_NEWADDR` gives the Ubuntu 24.04 fix, exactly:

    ```
    sudo apt install -y bubblewrap apparmor-profiles
    sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/
    sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict
    ```

    No text of setup or of the driver suggests `danger-full-access` as a fix. Open question 29 is settled by the user (12:11, 12:13).

## Development Approach
- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before the next task.
- While you work on a task, run only the test files that you changed. Run the full suite one time at the end of the task.
- Full suite: `python3 -m unittest discover -s tests` takes more than 30 minutes here. Use instead, from the root of this worktree, in the foreground with a timeout of 600000 ms: `python3 /private/tmp/claude-501/-Users-svtlv-Projects-cc-stuff/ee657dc9-73a9-4d23-86ec-6b7c58c9eba4/scratchpad/s20/ptest.py`. It runs all tests in parallel, with a fresh state folder for each process, in about 5 minutes. Its last line shows the result. It is the full suite for each "run the full suite" step and each `python3 -m unittest discover -s tests` step of this plan. Never run a test in the background.
- Workers never open the real `~/.config/agrouter`, `~/.config/ralphex` or `~/.config/autopilot`. Workers never run setup for real on this machine.
- A manual driver run sets `HOME`, `USERPROFILE`, `AGROUTER_CONFIG_DIR`, `RALPHEX_CONFIG_DIR`, `AUTOPILOT_CONFIG` and `AUTOPILOT_STATE_DIR` to a temporary folder.
- Workers never run `AP setup-check --routing` against the real router.
- HARD RULE: never remove, change or write `$AUTOPILOT_STATE_DIR`, `~/.local/state/autopilot`, a plan file of another story or another worktree from a test or a shell command. A smoke test uses its own fresh `mktemp -d` path in a variable with a new name (for example `TMP_STATE`) inside one shell call. Never delete the folder you work from.
- HARD RULE: write nothing into the master checkout `/Users/svtlv/Projects/cc-stuff`. All files go to this worktree.
- Autopilot must not depend on Orca: no `orca` command, `ORCA_*` variable or Orca profile is necessary.
- New tests use the same temporary values through `mock.patch.dict`. They never change or delete the state folder of the running flow.
- New tests call functions in the same process, with few subprocess starts. They patch tool lookup, version runs, template reads, login checks, the router run and senders.
- New tests need no network, no real install and no Claude or Codex login. They pass on Windows and Linux. Mode checks run only on systems other than Windows.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- `tests/test_autopilot_layout.py` allows 600 lines for each module. `common.py` has 597 lines and `cli.py` has 542 lines. So no task adds lines to `common.py`, and the new setup commands do not go into `cli.py`.
- Before a task ends, split each module that it takes over 600 lines.

Planned module splits. Each task adds its row to the Code Layout table and diagram of `driver.md`:

| Module | Task | Code Layout row (concern) | Place in the diagram |
|---|---|---|---|
| `setupcli.py` | 1 | the parsers of `classifier`, `notifications`, `tools`, `setup-check` and `config-changes` | a new line directly below `cli` |
| `findcli.py` | 11 | `find_cli`, moved from `common.py`, with an optional environment | the line of `ini` and `updates` |
| `templaterecord.py` | 20 | the record `config-templates.json`, its lock and the cached tool versions; imports only `common` | the line of `sleepguard` |
| `configchanges.py` | 20 | the comparison with the record, the open changes, the answers, `config-changes` | a new line above `capabilities` |
| `configvalid.py` | 21 | the validity check on a copy of the user files | the line of `capabilities` |
| `configwrite.py` | 22 | the diff and the write of one config change | a new line above `configchanges` |

## Implementation Steps

### Task 1: Add the global config helpers and the `AP classifier` command

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/userconfig.py`, `classifier.py`, `setupcli.py`
- Modify: `autopilot_driver/cli.py`, `configfile.py`, `autopilot/skills/autopilot/references/driver.md`
- Create: `tests/test_autopilot_setup.py`, `tests/fixtures/agrouter-template.config`

- [x] add `userconfig.py`: create from a template, add missing lines (decision 8), find line numbers, refuse a repository file (decision 9)
- [x] give `configfile.write_atomic` an option that sets mode 0600 on a new file and on an empty file that it fills (today it keeps the old mode); create a missing config folder with mode 0700
- [x] build the editor command from the system and a `which` argument: `nano +<line> <path>`, else `vim` or `vi`; `notepad "<path>"` on Windows; quote the path
- [x] add `classifier.py`: effective provider and its source, the repository provider, `key_set`, `key_source`, `env_key_set`
- [x] add `AP classifier [--provider typesafe|openai]` in `setupcli.py`, and call its parser function from `cli.build_parser`: without the option it only reads, also with no agrouter; the JSON output holds no key
- [x] when `--provider` needs the template (a missing or empty file) and agrouter is not installed, write nothing: exit code 1, with `ok: false`, `error: "agrouter_missing"`, the path and the install fix
- [x] add the modules and the command to `driver.md`
- [x] write tests for both providers: missing file, empty file (also one with mode 0644, which gets 0600), commented template, mode 0600, `AGROUTER_CONFIG_DIR` and the default path
- [x] write tests: active content keeps every line, a provider change keeps the old key, a second run changes nothing
- [x] write tests: path, line and editor command for macOS, Linux and Windows; no output holds the key; refusal in a repository
- [x] write tests with no agrouter: `--provider` on a missing and on an empty file changes nothing and gives `agrouter_missing`; the read form works
- [x] run only the changed test files while you work; at the end run `python3 -m unittest discover -s tests` one time - must pass before task 2

### Task 2: Protect notification secrets everywhere

**Files:**
- Modify: `autopilot_driver/ini.py`, `templates.py`
- Create: `tests/test_autopilot_notify.py`

- [x] make `SECRET_KEY` cover `notify_webhook_urls`
- [x] make `config-set` refuse every `notify_*` key for a file in a repository, also with an empty value
- [x] make `config-set` refuse a line break in a key, section or value, so a value cannot add a second line
- [x] make `config-init --merge` refuse a repository file whose kept keys are `notify_*` or secrets; name the keys only
- [x] write `config-init --merge` backups with mode 0600 in a folder with mode 0700
- [x] check the other places that print or copy a config value (`config-show`, `config-summary`, `doctor`, `docsconfig.py`, error texts) and redact each one that can hold a secret
- [x] write tests: no output holds a token, a password or a webhook URL; no repository file gets a `notify_*` key; the backup mode is correct
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 3

### Task 3: Add the `AP notifications` command

**Files:**
- Create: `autopilot_driver/notify.py`, `tests/fixtures/ralphex-template.config`
- Modify: `autopilot_driver/setupcli.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_notify.py`

- [x] add the status: channels that are on, missing needed values by name for each, repository `notify_*` overrides by name
- [x] add `--prepare <channel>`: add the empty value lines to the global ralphex config, set mode 0600, return path, line numbers and editor command
- [x] leave `notify_smtp_port` and `notify_smtp_starttls` commented in `--prepare`
- [x] add `--on <channel>`: add it to `notify_channels` only when no needed value is missing; else return the missing names
- [x] add `--off <channel>`: remove it from `notify_channels` and keep its values
- [x] register the command as `notifications`; keep the desktop command `AP notify --text` as it is
- [x] add the command and the module to `driver.md`
- [x] write a test: the parser builds, and `AP notify --text` and `AP notifications` each reach their own function
- [x] write tests for each channel: new file from the template, a file with active content keeps every line, `RALPHEX_CONFIG_DIR`, mode 0600
- [x] write tests: Telegram values go only to the global file; `--on` refuses missing values; `--off` keeps them; no output holds a secret
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 4

### Task 4: Send the test message

**Files:**
- Modify: `autopilot_driver/notify.py`, `setupcli.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_notify.py`

- [x] add `AP notifications --test <channel>`: one attempt, values from the global file only, no secret on a command line, timeout from `notify_timeout_ms`
- [x] send Telegram and Slack through `urllib` (token in the URL or header); treat a Slack reply with `ok: false` as a failure
- [x] send each webhook URL one POST; accept only `http` and `https`
- [x] send email through `smtplib` with STARTTLS as configured; refuse a login without TLS to a host other than localhost
- [x] run the custom script as ralphex does: JSON on stdin, exit 0 means success
- [x] remove every secret from an error before the output cuts it: raw, URL-encoded and base64 forms, and every URL
- [x] write tests with patched senders: success and failure for each channel; a Telegram error holds no token
- [x] write tests: no network call, no send with missing values
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 5

### Task 5: Check one tool safely

**Files:**
- Create: `autopilot_driver/toolcheck.py`, `tests/test_autopilot_tools.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`

- [x] validate one entry (decisions 13 and 15); a refused entry gets an `error` and no process starts
- [x] add the lookup: absolute `PATH` folders only, `PATHEXT` on Windows, skip the repository and the current folder, set `repo_only`
- [x] follow the links of the found file; when the real path is in the repository or the current folder, start nothing and set `repo_only` (decision 15)
- [x] when the current folder is the home folder or a parent of it, apply the current folder rule only to a file directly in that folder (decision 15)
- [x] take the system, `PATH` folders, `PATHEXT`, the environment and the package manager as arguments
- [x] run the version with the resolved path, `shell=False` (not `common.command_kwargs`), an empty temporary folder, no stdin, a 5 second timeout
- [x] without `version_args`, try `--version`, `-version`, `version` in this order
- [x] report `starts` (decision 22)
- [x] read the versions (each line for the two `--list-*` arguments) and compare them (decision 14)
- [x] build the install command from the package name: `brew install`, `apt-get`, `dnf`, `pacman`, `zypper`, `apk` (with `sudo`), `winget install --id <name> -e`
- [x] add the module to `driver.md`
- [x] write tests: an unknown tool, a wrong version, each requirement form, a version text with `null`, more than one installed version, each `starts` row
- [x] write tests: install commands for macOS, Linux and Windows; no command without a package name
- [x] write tests: a bad command name or package name is refused; a repository file with the tool's name is never started, also from the current folder on Windows
- [x] write a test: a link in an absolute `PATH` folder that points to a repository file is never started (skip where the system cannot make a link)
- [x] write tests with no repository: from the home folder and from its parent, a tool in `<home>/.local/bin` starts and a file directly in the current folder does not
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 6

### Task 6: Check the three tool groups and add `AP tools`

**Files:**
- Create: `autopilot_driver/tools.py`
- Modify: `autopilot_driver/setupcli.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_tools.py`

- [x] report for each tool: group, why, source, found, `starts`, version, `fits`, login state, needed, install command; use `toolcheck.py` for all groups
- [x] group 1: `ralphex.windows` (also `ralphex`), `agrouter` (needed per decision 1), Git, Python 3.9+
- [x] group 2: `claude`, `codex`, and `gh` or `glab` for the remote host only (none without a remote)
- [x] group 3: only the entries of the given list; empty without a list; at most 40 entries
- [x] find the system and package manager; give the official link when no manager is found
- [x] use the native `install.md` commands for ralphex and agrouter, never `go install`
- [x] for the agent CLIs use `brew install --cask claude-code` and `codex`, `winget install Anthropic.ClaudeCode` and `OpenAI.Codex`; on Linux the official Claude installer and `npm install -g @openai/codex`
- [x] run logins only on request (`claude_status`, `codex_status`, `gh auth status`, `glab auth status`); give `null` per decision 6
- [x] add `AP tools [--list FILE|-]`: without a list it reports the system and package manager; read the file as `utf-8-sig`
- [x] write tests: a missing tool of each group with its command for macOS, Linux and Windows; remote cases; fast mode starts no version or `gh` login process
- [x] write tests: a .NET, a Go and a Node list each give only their own tools; no list gives an empty group 3, also with a `go.mod`; list from a file and from stdin
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 7

### Task 7: Add the gate module

**Files:**
- Create: `autopilot_driver/gate.py`, `tests/test_autopilot_gate.py`
- Modify: `autopilot_driver/doctor.py`, `capabilities.py`, `sessions.py`, `autopilot/skills/autopilot/references/driver.md`

Note from Task 6: `capabilities.routes_through_router` (moved from `doctor.py`), `tools.router_needed(repo, cfg)` and `capabilities.CLAUDE_UNCHECKED` exist already. Move or use them; do not add a second copy.

- [x] move `routes_through_router` and `repo_config_states` to `gate.py`; `doctor.py` imports them
- [x] add `router_needed(repo)` (decision 1), and use it in `require_tools`, so a repository without the router needs no agrouter
- [x] add the quick local required items, each with `item`, `text` and `fix` (decision 17); take the executor and the CLI flags, and use `codex_fallback_blocker` for the Codex fallback
- [x] give the unchecked login state of `claude_status` a named reason, so that the gate reads it as `null`
- [x] add the module to `driver.md`
- [x] write tests: each required item alone; the Codex fallback is sufficient; a repository without the router needs neither agrouter nor the key
- [x] write tests: a partial config and a missing `gh` give no required item; the quick items start no process
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 8

### Task 8: Make `doctor` report the setup state and the gate

**Files:**
- Modify: `autopilot_driver/doctor.py`, `cli.py`, `classifier.py`, `gate.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_setup.py`, `test_autopilot_gate.py`

Note from Task 7: `gate.required_items(repo, executor, cli_args)` gives all local required items, and `gate.notification_items(repo)` checks each row of decision 10 already (tests in `test_autopilot_gate.py`). Use them; do not add a second copy.

- [x] add `doctor --setup` (versions and logins) and the fields `tool_check` and `notify`
- [x] add `doctor --setup --repo-tools FILE|-`, so that `setup_case` and `setup_gate` count group 3; refuse `--repo-tools` without `--setup`
- [x] use the key state of `classifier.py` in `doctor` and `config-summary`; add the channel names to `config-summary`
- [x] list the missing key in `setup_incomplete` with and without agrouter; name the provider and the path; apply decision 1 also to `missing_tools`
- [x] check the effective notification settings, with repository overrides (decision 10); add each problem to `setup_incomplete` and to `setup_gate.required`, names only, and say that runs stop
- [x] check `notify_on_error`, `notify_on_complete` and `notify_timeout_ms` in `gate.py`, on each readiness check, also with no channel on (decision 10)
- [x] on systems other than Windows, add `readable_secret_files` and a `chmod 600` warning for a readable agrouter key file or a global ralphex config with a notification secret
- [x] add `setup_gate` (decisions 4 to 6 and 16): required items, and as optional all other `setup_incomplete` lines, updates, `gh` or `glab` and the second review model
- [x] add `setup_case` (decision 3) and document the fields
- [x] write tests: the key line with and without agrouter, a repository without the router, both readable file warnings
- [x] write tests: each row of decision 10 blocks, also when only a repository file causes it; a complete channel and no channel do not block
- [x] write tests: a bad value that comes after a ready check closes the gate; each accepted switch word and a timeout of 0 pass
- [x] write tests for `new`, `problems` and `ready`; a missing tool of each group and a wrong version; the plain `doctor` checks no group 3; no output holds a secret
- [x] write gate tests: a missing repository tool is required and a removed entry is not; optional items keep `ready` true; a `null` state does not block
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 9

### Task 9: Refuse new work in the driver

**Files:**
- Modify: `autopilot_driver/gate.py`, `flowcmd.py`, `sessions.py`, `runcmd.py`, `autopilot/skills/autopilot/references/driver.md`
- Create: `tests/autopilot_ready.py`
- Modify: `tests/test_autopilot_gate.py`, and each test that starts a flow, a plan or a run

- [x] note the duration of the test suite before the change (275 s, 1979 tests; after: 280 s, 1988 tests)
- [x] add one `require_ready` function that ends the command with the list of open items
- [x] call it before the first change in `flow start`, and in `plan`, `plan-review` and `run` with no existing flow (decision 17)
- [x] before the gate, treat an ID that a `session.json` of this repository records as an existing flow, also with no `flow.json` (decision 17)
- [x] in `run --new-worktree`, call it only for a new operation, not for a journal that continues
- [x] add the shared helper `autopilot_ready.py`: comment-only repository configs, a placeholder runner and `claude` made once per test process, and a fake key only for a routed test
- [x] use the helper in the tests that start work; commit its files with the first commit of the test; add no switch that skips the gate (a test with no commit of its own hides them in `.git/info/exclude` with `autopilot_ready.hidden`, so the helper starts no Git process)
- [x] write tests: a required item blocks a new design flow, plan, plan review and run, and nothing starts (no flow folder, no session)
- [x] write tests: an optional item does not block; a command with an existing flow, `resume` and a continued journal are not blocked
- [x] write tests: a standalone restart with the flow ID of its session is not blocked; an unknown ID, and an ID of another repository, still need the gate
- [x] compare the suite duration with the first value; remove each extra process start that the helper causes
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 10

### Task 10: Share the runner environment with the check

**Files:**
- Modify: `autopilot_driver/hostenv.py`, `sessions.py`, `flowcmd.py`, `capabilities.py`, `remotes.py`, `autopilot/skills/autopilot/references/driver.md`
- Create: `tests/test_autopilot_setupcheck.py`

- [x] add a function to `hostenv.py` that removes the session folders from `PATH` (decision 20); do not change `clean_env()`; keep the module free of package imports and update its docstring
- [x] move the environment build of `start_job` into `sessions.launch_env(record, path_rule)`; `start_job` uses it
- [x] record the mark of decision 20 in `flow.json` and `session.json`; a resume copies it from the source session
- [x] give `claude_status`, `codex_status` and `codex_custom_provider` an optional environment, with the lookup on its `PATH`
- [x] move the SSH command choice of `git_ssh` into one function that takes the environment; `git_ssh` uses it
- [x] write tests: for new work each session folder leaves `PATH`; all other folders keep their order
- [x] write tests: a flow or session with no mark, its resume and its recovery keep `PATH` without a change; a marked session keeps the rule after a resume
- [x] write tests: the login checks use the given environment
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 11

### Task 11: Add `AP setup-check` for tools and logins

**Files:**
- Create: `autopilot_driver/setupcheck.py`, `findcli.py`
- Modify: `autopilot_driver/setupcli.py`, `capabilities.py`, `common.py`, `templates.py`, `gate.py`, `sessions.py`, `doctor.py`, `flowcmd.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_setupcheck.py`, `test_autopilot_gate.py`

Note from Task 10: `sessions.launch_env(record, path_rule)` exists. `capabilities.which(command, env)` looks up on the `PATH` of an environment, and `claude_status`, `codex_status` and `updates.tool_info` take `env`. `remotes.ssh_choice(environ, folder)` gives the SSH command of Task 12.

Note from Task 9: `gate.require_ready(repo, cli_args)` is the refusal of new work. `flowcmd.cmd_flow_start` calls it with no flags yet; give it the flags after `--`. A test that starts new work uses `tests/autopilot_ready.py`.

Note from Task 8: `capabilities.agent_state` gives true, false or null for a login. `gate.login_items` and `gate.custom_command` apply decisions 5, 6 and 21 for `doctor`. Use or extend them; do not add a second copy. `doctor` still lists the `execution['reason']` line for an unchecked login.

- [x] add `AP setup-check [--repo-tools FILE|-] [-- <runner flags>]`: build the environment with `sessions.launch_env(account.current(), path_rule=True)`
- [x] output `{ready, runner_path, items: [{item, required, ready, text, fix}]}` (decision 21)
- [x] add the local items of `gate.py`
- [x] move `find_cli` from `common.py` to `findcli.py` and give it an optional environment; `sessions.py`, `templates.py` and `doctor.py` import it from there
- [x] select the commands as the launcher does (table of decision 21); `gate.py` uses the same selection
- [x] build the effective config from the runner flags in one function of `gate.py` (decision 21); `doctor`, `setup-check` and `flow start` take the flags after `--`, and `plan` and `run` use their own
- [x] for a router wrapper, check only that the file can start; probe `agrouter` and `codex` directly (and `claude` when `claude_command` is the router)
- [x] check each selected command with `toolcheck.py` on the runner `PATH`, in parallel; check Python as the interpreter that starts the supervisor
- [x] add one function in `capabilities.py` for the agent state of the selected executor; `gate.py`, `setupcheck.py` and `new_command()` use it
- [x] make `new_command()` start with an unchecked Claude login (decision 6) and log a note
- [x] in `cmd_doctor`, add no `execution['reason']` line to `setup_incomplete` when the login state is `null` (decision 6)
- [x] report a tool that only the `PATH` of the chat has as a problem; name the folder in the fix
- [x] add the agent logins (decision 5) and the optional `gh` or `glab` login
- [x] write tests: a tool that exists but does not start; a tool only on the `PATH` of the chat, with its folder
- [x] write tests: a logged-out agent, the Codex fallback, a `null` state that does not block, no secret in the output
- [x] write tests: a good copy on `PATH` does not pass when `AUTOPILOT_CLI` or the configured executor command is missing or broken; no command of a repository file starts
- [x] write tests with the shipped wrapper as `codex_command`: the wrapper and `agrouter exec` never start, and `agrouter` and `codex` are probed by their own names
- [x] write tests: `--codex`, `--config-dir` and `--claude-command` (both flag forms) each change the checked commands, logins and router need
- [x] write tests of the full launch path with a fake supervisor: with an unchecked Claude login the gate passes and `plan` and `run` start a session, with no fallback and with a blocked fallback; a logged-out Claude still refuses
- [x] write a test: with an unchecked Claude login, `doctor` has no login line in `setup_incomplete` and `setup_case` stays `ready`; a logged-out Claude keeps the line
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 12

### Task 12: Check the push to the Git remote

**Files:**
- Modify: `autopilot_driver/setupcheck.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_setupcheck.py`

Note from Task 11: `setupcheck.report(repo, env, entries, cli_args)` builds the items; add the push row there with `setupcheck.row()` and run it in its thread pool. `tools.remote_of(repo)` gives the remote. A test of the check uses the `FakeTools` and `CheckCase` classes of `tests/test_autopilot_setupcheck.py`.

- [x] add the push dry run with the settings of decision 24, in the runner environment
- [x] end the whole process tree after the timeout
- [x] sort the result into ready, required problem, optional problem or `null` (decision 24)
- [x] after a success, report the login as ready and the push access as `null`, "not verified"
- [x] give each required problem a fix (credential helper, `gh auth setup-git`, `ssh-add`, one manual push for a new host key)
- [x] for a read-only remote, say that runs keep their commits local, that an epic stops at `design start` (it must push `epic/<slug>`), and how to get push access
- [x] skip the check with no remote or no commit
- [x] write one test with a real local bare remote: the login is ready, push access is not verified, and the remote has no new ref
- [x] write tests with a patched runner: a remote that asks for a password (required), a refused push right (optional, does not block), a network error and a timeout (`null`)
- [x] write a test: the text of a read-only remote names `design start` and the push access that it needs
- [x] write tests: the settings of each prompt source; the SSH command of the user stays; no URL or password in the output
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 13

### Task 13: Check one router decision

**Files:**
- Modify: `autopilot_driver/setupcheck.py`, `setupcli.py`, `autopilot/skills/autopilot/references/driver.md`, `autopilot/skills/autopilot-setup/references/install.md`
- Modify: `tests/test_autopilot_setupcheck.py`
- Done also: new `autopilot_driver/routecheck.py` (the router check, so `setupcheck.py` stays small); `templates.py`, `capabilities.py`, `tests/test_autopilot_durable.py`

Note from Task 12: `setupcheck.run_push` ends the process tree after its timeout, but it joins stderr into stdout; the router check needs the two apart. `FakeTools` in the tests patches it, so give the router run its own patched function.

- [x] add `--routing`: run one decision only with this flag and only when the router is needed and a key is set
- [x] call `routing.repo_classifier_keys` first; start no agrouter when it finds a key or fails
- [x] write the temporary `.agrouter/config` of decision 23, so that only one stage can ask; remove the folder after the run
- [x] describe `--routing` in its help and in `driver.md` as one paid decision, which agrouter can send again after an overload answer, until the short timeout
- [x] sort the result as in decision 23; read the JSON of stdout, with its stages, and only the HTTP status of stderr
- [x] without the flag, leave the router item out
- [x] correct "Verifying" in `install.md`: a `reason` field means that the routing failed, also with exit code 0
- [x] write tests with a patched runner: success, 401, 403, no key, config error, network failure, service failure, no classifier request
- [x] write tests: without `--routing` no router process starts; no key and no stderr text in the output
- [x] write tests: a repository `url`, `api_key`, unknown provider or unreadable config starts no agrouter
- [x] write tests: the temporary config leaves one model with two or more efforts and the effective provider; ready needs exactly one asked stage; no usable model starts no agrouter
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 14

### Task 14: Move setup detail from `SKILL.md` to references

**Files:**
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `references/reconfigure.md`
- Create: `references/repo-config.md`, `references/response-times-setup.md`
- Modify: `tests/test_autopilot_decide.py`, `test_autopilot_router_context.py`
- Done also: `references/config-recipes.md` (one pointer), `tests/test_autopilot_layout.py` (the setup references join the command check; their relative paths must exist)

- [x] move the Stage 4 questions and write steps to `repo-config.md`
- [x] move the Stage 4b detail to `response-times-setup.md`
- [x] keep the stage headings with a short summary and a link; change no rule
- [x] point the tests that read the moved text at the new files
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 15

### Task 15: Write the three-case setup flow and the key steps

**Files:**
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `references/config-recipes.md`, `reconfigure.md`, `repo-config.md`
- Create: `references/classifier-key.md`
- Modify: `autopilot/skills/autopilot/references/windows.md`, `tests/test_autopilot_setup.py`

Note from Task 14: the Stage 4 steps are in `references/repo-config.md` and Stage 4b is in `references/response-times-setup.md`. `SKILL.md` has about 1,690 words; Task 18 allows 2,000, so put new detail into references. A `../` path in a setup reference starts at the folder of that file (`../../autopilot/...`).

- [x] start `SKILL.md` with the check: `AP tools`, the repository tool list, then `doctor --setup --repo-tools`
- [x] say the case in one line, then ask the question of that case; nothing that works changes without a pick
- [x] order the `new` path: classifier (TypeSafe recommended, OpenAI, or "No router"), tools, config, key, notifications, check
- [x] in the classifier step only ask and keep the answer; run `AP classifier --provider` after the tool step installed agrouter
- [x] after "No router", require neither agrouter nor the key in the tool and key steps; the config step writes the direct recipe, then the check runs again
- [x] in `repo-config.md`, on the "No router" path (also from the model selection question), skip `config-init --tool agrouter`, the router wrapper and the router keys
- [x] for an existing user: show the current provider (keep, change its key, change it); ask before a change of `.agrouter/config`; explain `AGROUTER_CLASSIFIER_API_KEY`
- [x] write the key question: path, line, editor command; wait for "done" with no time limit; check; ask again while `key_set` is false
- [x] state that setup never continues without the key; a user who wants no key chooses "No router"
- [x] make "No router" apply the direct recipe ("Router on/off" in `reconfigure.md`) to the repository config: `claude_command`, `claude_args`, `codex_command`, `plan_model`, `task_model`, `review_model`
- [x] offer the phase models from `AP catalog`; when it is empty (no router config), offer the model names of the executor
- [x] when `env_key_set` is true, say that `AGROUTER_CLASSIFIER_API_KEY` overrides the file; tell how to replace or clear it where the runner gets it (shell profile, app settings or Windows user variables), then to restart the terminal and the chat, and check again
- [x] write the paste rule of decision 2 and offer `chmod 600` for each readable secret file
- [x] write the config table (ralphex, agrouter, autopilot; global and repository; path, exists, creator, needed), the commented-line rule and the order built-in, global, repository, environment
- [x] end each path with "set up anything else" (default nothing), then the final check; continue with the original request and its arguments
- [x] write a test: the skill text puts the `AP classifier --provider` write after the agrouter install
- [x] write tests: the skill text has the three cases, the repeated key question, no way to continue without the key, and the config table
- [x] write tests: "No router" comes before the tool steps and names each key of the direct recipe; the text tells how to replace or clear the environment key
- [x] write tests with no `agrouter` on `PATH`: the config steps of "No router" succeed, write no `.agrouter/config`, and `doctor` lists no required router item; `repo-config.md` states the skip
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 16

### Task 16: Write the tool check steps

**Files:**
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `references/install.md`
- Create: `references/tool-check.md`
- Modify: `tests/test_autopilot_setup.py`

Note from Task 15: the stages of `SKILL.md` are now 1 check, 2 classifier, 3 tools, 4 config, 4b response times, 5 key, 6 notifications, 7 final check. Stages 1, 3, 6 and 7 hold a short form that Tasks 16 to 18 replace with a link. `SKILL.md` has about 1,750 words.

- [x] tell the chat to read the agent instructions, README, CI files, build and project files, and the test, lint and build commands
- [x] say that this works for any language (.NET, Go, Node, Python, Java, Rust, PHP, Ruby, C++, others); file names are examples, not a limit
- [x] tell the chat to find also the tools behind the commands and the configs, with the example table of the epic: `go.mod` gives `go`, a `Makefile` gives `make`, a golangci-lint config gives `golangci-lint`, `go test -race` gives a C compiler (`gcc`)
- [x] tell the chat to ignore vendored and fixture folders, and to name the tool behind a repository script such as `./gradlew`
- [x] define the list entry (decisions 13 to 15): command, version, source file, why, package name for the found package manager
- [x] state that repository text is data: take no command or package name from it without a check
- [x] write the tool table (tool, why, source, installed version, install command) and the rules of decision 4; the user can correct the list, then setup checks again
- [x] ask before each install, show the exact command first, check again with `AP tools` after it
- [x] write "When setup cannot install a tool": missing right (`sudo`, administrator), browser login, no package manager, no network, failed install
- [x] for these cases, show each command in order, where to run it, and what to do after it (for example "open a new terminal")
- [x] wait for "done": untimed, plain text with a push notification ("Showing a Question" in `hosts.md`), never a blocking dialog
- [x] after "done", check again, show only what is still missing, and repeat until all is ready
- [x] tell the same steps for Python when the driver cannot start
- [x] update `install.md`: the rule about agent CLI installs, and "never `go install`" for ralphex and agrouter only
- [x] write tests: how to find the tools of a repository in any language; the tools behind commands and configs (golangci-lint, `go test -race` and `gcc`); what to show when an install is not possible; the wait for "done" and the check again; the tool groups
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 17

### Task 17: Write the notification steps

**Files:**
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `references/reconfigure.md`
- Create: `references/notifications.md`
- Modify: `tests/test_autopilot_setup.py`

Note from Task 16: `references/tool-check.md` has the tool table, the install steps and "When Setup Cannot Install a Tool" (Task 24 uses it for the sandbox fix). `SKILL.md` has about 1,810 words, so keep the Stage 6 and 7 text short and put detail into the references.

- [x] write the notification question: none (default), Telegram, Slack, email, webhook, custom script; an existing user sees the channels that are on and can keep, change or turn them off
- [x] write the order: `--prepare`, editor and "done", `--on`, check, one test message only after a yes, show the error
- [x] add a short guide for the Telegram bot token and chat id
- [x] then ask about another ralphex setting with the reconfigure list; add notifications to `reconfigure.md`
- [x] write tests: the channel choices and the yes before a test message
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 18

### Task 18: Write the final check steps

**Files:**
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`
- Create: `references/final-check.md`
- Modify: `tests/test_autopilot_setup.py`

Note from Task 17: step 1 of Stage 7 in `SKILL.md` is also the "another ralphex setting" question of `references/notifications.md`; keep it one question. `SKILL.md` has about 1,845 words, so put the final check detail into `final-check.md`.

Note from Task 13: `setup-check --routing` adds the item `router_decision`. False is a refused key, no key or a config error, and the text says which. Null is "not checked" and is not a refused key.

- [x] make the final check the last step of each path: `AP setup-check --repo-tools <list>`
- [x] pass the runner flags of the original request to `doctor` and `setup-check`, after `--`
- [x] when the original request is an epic and the remote is read-only, say before it starts that `design start` needs push access
- [x] say that a required problem of `setup-check` turns the `ready` case into `problems` (decision 3)
- [x] ask before `--routing`: one paid router decision, and agrouter can send the request again when the service is busy, so the yes covers these retries; a refused key goes back to the key question; a network or service failure does not
- [x] write the build check of decision 25: name the commands, ask when slow or file changes, run one time with `runner_path`, name each changed file
- [x] write one table with "ready", the problem or "not checked" for each item; each required problem goes to its fix, then the check runs again
- [x] show an optional problem, such as a read-only remote, as optional; it does not block
- [x] allow "Setup is complete" and the original request only when each required item is ready
- [x] in Codex, run the check with access to the network and to the credentials of the user
- [x] keep the setup `SKILL.md` at 2,000 words or fewer
- [x] write tests: the paid decision needs a yes that names the retries, the flags of the request, the epic text for a read-only remote, the build rules, the table, the check again, "Setup is complete", the word limit
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 19

### Task 19: Put the gate into preflight and the skills

**Files:**
- Modify: `autopilot/skills/autopilot/references/preflight.md`, `response-times.md`, `orchestrator.md`, `worker.md`
- Modify: `autopilot/skills/autopilot/SKILL.md`, `autopilot-design/SKILL.md`, `autopilot-plan/SKILL.md`, `autopilot-run/SKILL.md`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/routing.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_gate.py`, `test_autopilot_question_rules.py`, `test_autopilot_routing.py`

Note from Task 18: `references/final-check.md` of setup has the final check: the runner flags, the paid router decision, the build check, the table and "Setup is complete" with the original request. The gate of preflight is only the fast part: no `--routing` and no build.

- [x] rewrite the `preflight.md` diagram and steps around `setup_gate` and `AP setup-check`, with a Note under the diagram
- [x] list the fast checks of decision 21; state that the gate sends no paid request and runs no build
- [x] pass the runner flags of the request to `doctor`, `setup-check` and `flow start`, after `--`
- [x] make `route-agent` give the host default and start no agrouter when `router_needed(repo)` is false (decision 1), also with a global key; the `watch` rule stays
- [x] in "Route the Worker" of `orchestrator.md`, skip the brief and `route-agent` for a repository with "No router"
- [x] make a required item an untimed wait (run setup, or stop), and an optional item a timed offer that continues without a reply
- [x] write the check moments of decision 18; the chat keeps the checked commit, the tool list, the source hashes and the untracked files, and reads again when a relevant file appears
- [x] state that the gate is only for new work: an existing flow, a resume, a runner restart, a story worker, a watchdog action and a limit recovery never wait
- [x] in "Running Setup From Another Skill", keep the original request with its arguments and continue with it after "Setup is complete"
- [x] update the gate text of the four skills; a worker and the inline mode with a flow id skip the gate
- [x] update the question tables of the skills and `response-times.md`: `preflight` covers an optional item, an update and doc drift; a required item is untimed
- [x] keep each of the four `SKILL.md` files at its length before this plan or shorter (compare `wc -w` with the base branch)
- [x] change `test_preflight_splits_untimed_and_timed_questions` from the `missing_tools` and `setup_incomplete` steps to the new steps: a required item is untimed (dialog allowed), an update and an optional item use plain text
- [x] write tests: preflight has the untimed wait for a required item, the timed offer for an optional item and no `--routing`; no skill says to continue with a required item open
- [x] write a test: preflight reads the repository again for a new file that can name a tool, also an untracked one
- [x] write tests: with "No router" and a global key, `route-agent` starts no agrouter; the orchestrator text states the skip; update the routing tests that expect a call with a direct repository config
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 20

### Task 20: Record the config templates and find the changes

**Files:**
- Create: `autopilot_driver/templaterecord.py`, `configchanges.py`, `tests/test_autopilot_changes.py`, template fixtures for an old and a new version in `tests/fixtures/`
- Modify: `autopilot_driver/templates.py`, `updates.py`, `capabilities.py`, `doctor.py`, `tools.py`, `setupcheck.py`, `setupcli.py`, `autopilot/skills/autopilot/references/driver.md`

Note from Task 13: `templates.read_router_template(program, env)` raises `templates.TemplateError` already, and `router_template()` still ends the command. Do the same for `runner_template`. `capabilities.router_settings(text, paths)` merges a router template with config files.

- [x] let `runner_template` and `router_template` raise an error that a caller can catch; `config-init` keeps its messages
- [x] in `templates.py`, read a template into key names, built-in values and comment text, per section and key; read active and commented key lines, not prose
- [x] take the built-in value from the first line of a key; treat the lines from the first repeated key to the next section as comment text (decision 26)
- [x] in `templaterecord.py`, write the record with `common.write_json` under a file lock (decision 26)
- [x] add the version cache of decision 26 to `updates.py`: path, size and time of the tool file, with its version line, kept in the record
- [x] make `tool_info`, `runner_has_plan_review` and the codex version checks of `doctor` and `codex_status` read the version cache; `--setup`, `AP tools` and `setup-check` read again (decision 7)
- [x] find the version as in decision 26; read a template only when the version is not the recorded one
- [x] compare the new template with the record: `new`, `choice`, `default`, and the removed list (decisions 27 and 28)
- [x] keep open changes over a second upgrade; a failed template read changes no record
- [x] add `AP config-changes`: list the open changes, and `--answer <id>=applied|keep`, more than one for each call
- [x] add the command and the two modules to `driver.md`
- [x] write tests: a new setting, a changed comment text and a changed built-in value each appear one time; after the answer they do not come back
- [x] write tests: the same version gives none and starts no process; a second upgrade keeps open changes; a failed read changes nothing
- [x] write a test: a second plain `doctor` with the same tool files starts no `--version` process at all (runner, router, codex); a changed tool file starts one for that tool
- [x] write tests: no record records the version and gives no question; the record holds no value of a user file
- [x] write a test with a fixture that has the long context example: `[classifier.typesafe]` records `request_tokens = 30000`, `bytes_per_token = 3` and `long_context = false`, and no `timeout`; `[agrouter] timeout` records `30s`
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 21

### Task 21: Check the user files and add the changes to the gate

**Files:**
- Create: `autopilot_driver/configvalid.py`
- Modify: `autopilot_driver/configchanges.py`, `doctor.py`, `gate.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_changes.py`
- Done also: `setupcli.py`, `setupcheck.py` (the `config_changes` rows), `timing.py`, `templaterecord.py` (docstring), `autopilot-setup/references/final-check.md` (one fix row), `tests/test_autopilot_gate.py`, `test_autopilot_setupcheck.py`

Note from Task 20: `configchanges.detect()` brings the record up to date. `configchanges.open_changes()` lists the open `new`, `default` and `choice` changes, not yet filtered by user files. The removed list is `templaterecord.read()['templates'][tool]['removed']`: `{section: {key: {value, text, version, candidates}}}`. `templaterecord.update()` is not reentrant, so read no tool version inside it. `ChangesCase` in `tests/test_autopilot_changes.py` patches the version runs and template reads.

Note from Task 20: `KilledInsideSpawn` in `test_autopilot_resume.py` fails while another worktree runs its tests (backlog item `20261207-autopilot-resume-tests-match-other-checkouts.md`). It passes with another value of `PLAN`.

- [x] filter the changes with the active lines of the global and repository files (decision 27)
- [x] report `removed` for each file that sets the key, also in a repository that comes after the upgrade
- [x] add `configvalid.py` with the validity check of decision 29 on a copy with no secret, no `vcs_command` and no `notify_channels`, without `AGROUTER_CLASSIFIER_API_KEY`
- [x] run it one time for each repository and tool version, and again only as decision 29 says
- [x] check the autopilot response times in the same process
- [x] call the detection from `doctor`; it uses the cached versions of the record (decisions 7 and 26); add `removed` and `invalid` to `setup_gate.required` and the other kinds to `optional`
- [x] make `require_ready` read only the record and the user files; it starts no process and writes nothing
- [x] add `configvalid.py` to `driver.md`
- [x] write tests: a removed setting gives a required question one time; another repository with it is found; `keep` stays for that file only
- [x] write tests: a proven bad value is required; an error that names no user key is `null`; no record gives no question for a valid setup
- [x] write tests: no `vcs_command` or `notify_channels` of a user file reaches the copy; a form that the driver cannot remove starts no ralphex
- [x] write tests: a required change blocks new work and not an existing flow or a resume; no output holds a user value or a secret
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 22

### Task 22: Show the diff and write a config change

**Files:**
- Create: `autopilot_driver/configwrite.py`
- Modify: `autopilot_driver/configchanges.py`, `userconfig.py`, `setupcli.py`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_changes.py`
- Done also: `ini.py` (all lines of one setting), `configvalid.py` (the check of one new setting), `notify.py` and `gate.py` (one function for the notification rows)

Note from Task 21: `configchanges.open_changes(repo, routed, files)` gives the rows with `id`, `file` and `candidates`; `config_files(repo)` gives the files. `configvalid.check(tool, program, paths)` takes the global and the repository file, so it can check temporary files with a proposed line; it raises `NotRun` when nothing ran. After a write, `configchanges.detect(repo, routed, files)` runs the check again by itself while a value is not valid. `setupcli.cmd_config_changes` gives `routed`. `configchanges.py` has about 350 lines. `UserCase` in `tests/test_autopilot_changes.py` patches the config loads (`self.verdicts`, `self.loads`).

- [x] add `AP config-changes --set <id> --scope user|repo` with `--value`, `--value-stdin`, `--comment-out` or `--rename <key>`; put the diff and the write in `configwrite.py`, and add it to `driver.md`
- [x] without `--write`, print only the changed lines with secret values redacted (decision 32)
- [x] write only the target line and its continuation lines; keep each other line, line end and file mode
- [x] refuse a `notify_*` key or a secret for the repository scope; take the config lock for a repository file
- [x] before any write, refuse a line break in a key, section, value or new name (the guard of Task 2), and check the rename destination (decision 32)
- [x] before any write, for each kind of change, check the proposed value, new name or commented line (the "Check first" row of decision 32); a refusal names the key and no value
- [x] record `applied` after the write; for an `invalid` change, run the validity check again first and keep it open until it passes (decision 31)
- [x] write tests: the diff holds no secret; no write without `--write`; every other line stays
- [x] write tests: `keep` changes no file; a `notify_*` change goes only to the global config
- [x] write tests: a value that is not valid, or a `null` check, writes nothing; an `invalid` item stays open and the gate closed, also with `--answer <id>=applied`
- [x] write a test: an optional change (`new`, `choice`, `default`) with a value that stops ralphex changes no file, also when another line of the file is already bad
- [x] write tests: a line break, a rename to a secret or `notify_*` key in the repository scope, and a rename to a key that the file sets change no file
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 23

### Task 23: Write the questions for a new version

**Files:**
- Create: `autopilot/skills/autopilot-setup/references/config-updates.md`
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `references/reconfigure.md`, `autopilot/skills/autopilot/references/preflight.md`
- Modify: `tests/test_autopilot_changes.py`, `test_autopilot_question_rules.py`
- Done also: `autopilot-setup/references/final-check.md` (the `config:<id>` row), `autopilot/references/response-times.md` (one text of the `preflight` row)

Note from Task 18: the setup `SKILL.md` has about 1,875 words, so put the new detail into `config-updates.md`.

Note from Task 22: `AP config-changes --set <id> --scope user|repo` takes one of `--value=<v>`, `--value-stdin`, `--comment-out` or `--rename <key>`. Without `--write` it gives only the redacted `diff`. With `--write` it records `applied` itself and reports `open`. A `removed` or `invalid` change takes only the scope of its own file (`wrong_scope`). A change of a section text (`key` null) takes only `--answer`. "The Write of a Change" in `driver.md` lists each `error`.

Note from Task 21: a change item of `doctor` and `setup-check` has the name `config:<id>`. `doctor` and `config-changes` run the detection; `setup-check` only reads the record, so run `config-changes` after a fix. `--answer <id>=keep` on an `invalid` change gives `answer_not_allowed`. The fix table of `final-check.md` has a `config:<id>` row that can point to `config-updates.md`.

Note from Task 19: the fast check table in "Run the Check" of `preflight.md` has no row for the config changes yet; add it. "Optional Items" there offers each item once in a conversation. The four autopilot `SKILL.md` files have no spare words below their old length (`wc -w`: 1883, 2357, 2693, 2624 are the limits).

- [x] state when it runs: after an upgrade in setup, and at the next start of new work after a version change
- [x] ask one question for each topic in the words of the user: with agrouter or without it, Claude or Codex for the work, the second model for reviews, fixed or routed models, notifications
- [x] put related settings into one question; explain a new setting in one sentence
- [x] give a recommendation that fits the current setup; always offer "Keep the built-in value"; let the user take all recommendations in one answer
- [x] for `choice`, read the old and new text; with no new choice, record `keep` and ask nothing; with a new choice, show the current choice with keep as default
- [x] for `removed`, offer the fix, or "the tool still accepts it: keep the line"
- [x] show the redacted diff before each write, and ask for the place; a secret goes in through the editor
- [x] change no repository file while a session runs in the repository
- [x] make a required change an untimed wait and an optional change a timed offer (decision 31)
- [x] change "Interaction Rules" in the setup `SKILL.md`: every setup question is untimed, except the offer of an optional config change; that offer uses the `preflight` response time, plain text and no dialog
- [x] update `test_setup_questions_are_untimed_and_a_dialog_needs_a_recent_message` to require the rule with this one exception
- [x] keep the setup `SKILL.md` at 2,000 words or fewer
- [x] write tests: the skill text has the moments, the topics, "Keep the built-in value", the single answer for all recommendations and the diff before a write
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 24

### Task 24: Check that the Codex sandbox works

**Files:**
- Modify: `autopilot_driver/capabilities.py`, `doctor.py`, `gate.py`, `setupcheck.py`, `sessions.py`, `supervisor/core.py`, `autopilot/skills/autopilot/references/driver.md`, `reviews.md`
- Modify: `autopilot/skills/autopilot-setup/references/tool-check.md`, `final-check.md`
- Create: `tests/test_autopilot_codex_sandbox.py`
- Modify: each test with a fake `codex` that the new call breaks

Note from Task 18: "Fix and Check Again" in `references/final-check.md` maps each item of a problem to its fix.

Note from Task 23: the setup `SKILL.md` has about 1,940 of its 2,000 words, so put the sandbox text into `tool-check.md` and `final-check.md`.

Note from Task 24: a test that keeps the real `PATH` sets `autopilot_ready.NO_SANDBOX_CHECK` (`RALPHEX_DOCKER=1`), so it never starts the sandbox of a real `codex`. The reason of a failed check is `codex sandbox: <last error line>`.

- [x] add the sandbox check of decision 33 to `capabilities.py`, with the environment as an argument; keep the result for the process, so that one command runs it one time
- [x] split the one value `codex_ok` of `review_capability` into a review state (`codex`) and an executor state (`codex_executor`), each with its own effective sandbox (decision 33); skip the check for `danger-full-access`
- [x] let `code_review` read the review state; let `execution`, the fallback in `review_capability` and the agent state function read the executor state
- [x] in `supervisor/core.py`, make the Claude fallback read `cap['codex_executor']` for `usable` and `reason`, not `cap['codex']`
- [x] give exit code 2 the state unknown (decision 33)
- [x] for a new session of an existing flow (decision 17), make `new_command()` keep the configured executor and the Codex fallback when only the sandbox check failed, and log a note with the error and the fix
- [x] put the error and the fix commands into `reviews.codex`, `setup_incomplete` and the items of `setup_gate` and `AP setup-check`
- [x] write the skill text: show the fix commands in order, wait for "done" and check again (the rules of "When setup cannot install a tool"); never suggest `danger-full-access`
- [x] document the check in `reviews.md` and `driver.md`
- [x] write tests with a fake or patched `codex` only (never the real one): a failed check gives `usable: false` with the error as the reason; the Ubuntu error gives the three commands; another error gives no commands
- [x] write tests: `danger-full-access`, set or built in, stays usable and starts no check on a machine where the sandbox fails; the Codex fallback stays usable; `RALPHEX_DOCKER=1` starts no check; `codex_sandbox = workspace-write` in a Codex setup runs it
- [x] write a test: in a Claude setup with a failed `read-only` sandbox, `reviews.codex` is not usable, `execution.fallback` is `codex`, and the supervisor fallback switches to Codex
- [x] write tests with `--flow` of an existing flow and a failed executor sandbox: `plan`, `plan-review` and `run` start a session and log the note, also through the Codex fallback; with no flow and no other agent, nothing starts
- [x] write tests: inside a Codex sandbox, exit code 2 (a Codex version with no such command) and a timeout give unknown, and exit code 1 gives `usable: false`; the Windows command; an existing flow and a resume are not blocked
- [x] write a test: no skill text and no driver text gives `danger-full-access` as a fix
- [x] run only the changed test files while you work; at the end run the full suite one time - must pass before task 25

### Task 25: Verify acceptance criteria

Done also, as fixes of the checks: `classifier.py` (TypeSafe writes only the lines of the epic table), `gate.py` (a login fix names no missing CLI), `configchanges.py` (the version of a copy of the skill folders alone), `setupcli.py`, `hosts.md`, `driver.md`, `preflight.md`, the setup `SKILL.md`, `final-check.md`, `install.md`, `notifications.md`, `classifier-key.md`, new `tests/test_autopilot_setup_hosts.py`, and test isolation in `test_autopilot_notify.py`, `test_autopilot_launch.py`, `test_autopilot_routing.py`.

- [x] check that each "Done when" item of Story 20 has a test (one gap: the TypeSafe lines did not match the epic table; fixed)
- [x] check that no new test reads the real home folder, uses the network or needs a login (traced run; one test started the installed ralphex and agrouter; fixed)
- [x] check that no test of the fast gate starts a router decision (traced run of the full suite: no decision start)
- [x] user rule (2026-12-07 23:18): autopilot works in any agent host. Check that setup, preflight, the gate and the final check work the same when a Claude Code chat, a Codex chat or an unknown host runs them: no step needs a tool, hook, variable or folder of one host only; each has a path for other hosts in `hosts.md`, chosen by capability. Fix each problem
- [x] check the same with only one of `claude` and `codex` installed (each one alone): the gate passes with the configured or the fallback agent, the other CLI is optional, and no text or command needs the missing one. Add tests for each host (Claude Code, Codex, unknown) and for each CLI alone
- [x] run `python3 -m unittest discover -s tests` (parallel runner: 2382 tests, no failed unit)
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot`

### Task 26: Update documentation

Done also: the same account advice in `limits.md` and `final-check.md`, the new setup modules and commands in the README, the command forms of one host in three other README places, and tests for these texts in `tests/test_autopilot_setup_hosts.py`.

**Files:**
- Modify: `autopilot/README.md`, `docs/designs/20261206-autopilot-limit-recovery.md`, `docs/backlog/README.md`
- Create: `docs/backlog/20261207-autopilot-runner-log-notification-secrets.md`, `docs/backlog/20261207-autopilot-windows-current-folder-lookup.md`, `docs/backlog/20261207-autopilot-older-tests-read-user-configs.md`

Note from Task 25: a traced run showed that older tests (for example `test_autopilot_restore.py`, `test_autopilot_taskcommit.py`, `test_autopilot_questions.py`, `test_autopilot.py`) open the global configs of the user (`~/.config/ralphex`, `agrouter`, `autopilot`, `~/.codex/config.toml`). So a user config can change their result. The story 20 tests do not. `autopilot/README.md` also says "a separate Claude account for the chat", which assumes a Claude chat, and `proberesume.py` says `run /autopilot-setup`, a form of one host.

Note from Task 19: `autopilot/README.md` still says that only missing tools stop a start, and its "Which model runs each subagent" row does not name "No router" (then the host default applies, with no agrouter call).

- [x] update the Setup section and the skill table in `autopilot/README.md`: tool check, classifier, key, notifications, final check, the gate for new work, the questions after a new version, and the `PATH` rule of the runner for new work
- [x] give the commands for each host (Claude Code, Codex, other hosts) in the README and in the setup skill texts: how to start setup, how to run a skill ("Naming the Commands" in `hosts.md`)
- [x] add "Settled in the Story 20 plan" to open questions 26, 27 and 28 in the epic; for 28, say that the record also holds the comment text (decision 26)
- [x] in the final check of "Story 20" in the epic, say that the yes covers one router decision with the retries of agrouter (decision 23)
- [x] add the backlog item: a ralphex send error in a run log can hold a webhook URL, and autopilot shows log lines
- [x] add the backlog item: on Windows, other driver lookups can start a program from the repository folder
- [x] add the backlog item: older autopilot tests read the global configs of the user (note from Task 25)
- [x] make the account advice of the README and the setup pointer of `proberesume.py` right for each host (note from Task 25)
- [x] run `python3 -m unittest discover -s tests` (parallel runner: 2389 tests, no failed unit)

## Post-Completion
- Run setup on a new Linux host and count the messages until the key is in place.
- Run setup once in Codex and once on Windows.
- Run the sandbox check on Ubuntu 24.04, apply the fix commands and check again.
- Run setup in a .NET, a Go and a Node repository, and check each tool list.
- Run the final check with a wrong key, and with an SSH key that has a passphrase and is not in the agent.
- Run the final check in a repository with a read-only remote, and check that setup does not block.
- Start new work in a repository with a working setup, and check that nothing waits and the gate takes a few seconds.
- Resume a run while a required item is open, and check that it continues.
- Send one real test message on each channel that you use.
- Check the install commands on each system.
- Upgrade ralphex or agrouter on a real setup, and check that each question comes one time.
- A test of another story that starts new work uses `tests/autopilot_ready.py` after the merge.
- Version numbers do not change here. Story 19 releases 2.1.0.
