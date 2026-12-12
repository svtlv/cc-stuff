# Reviews by the Other Model

Two independent reviews can check the work. A different model reviews what
the main one produced, so it catches what that model missed.

| Review | Owner | Reviews | Default |
|---|---|---|---|
| **External code review** | The runner (ralphex), after the tasks | The branch's code changes | `external_review_tool = codex` in the Claude setup; skipped in the Codex setup |
| **Plan review** | The runner (ralphex), after it writes the plan file; autopilot relays its questions | The plan, read-only | Ralphex always asks; the recommended answer is always External reviewer (Same agent when it is not offered), taken after `review_pick`; the user picks another one in the chat |

A report of a review has the style of "Reports for the User" in `report.md`.
The questions of a review and the one line for a skip are not reports.

## Can Either CLI Review Here?

`doctor` and `config-summary` report `reviews`:

| Field | Meaning |
|---|---|
| `codex.usable`, `codex.reason` | Codex for reviews: installed, ≥ 0.130.0, logged in (`codex login status`), not disabled in the agrouter config, and its sandbox works. The login check is skipped when `~/.codex/config.toml` sets a non-OpenAI `model_provider` (a company gateway has its own key), or with `AUTOPILOT_CODEX_LOGIN_OK=1` |
| `codex_executor.usable`, `codex_executor.reason` | Codex for the work: the same checks, with the sandbox of the work (see "The Codex Sandbox Check") |
| `claude.usable`, `claude.reason` | Installed, logged in (`claude auth status --json`), not disabled in the agrouter config |
| `execution` | Configured executor, whether it is usable, its reason, possible Codex fallback and any configuration blocker |
| `code_review` | `tool` (`codex`, `custom`, `none`), `usable`, `reason` |
| `plan_review` | `external_tool`, the runner's `options` (`External reviewer`, `Same agent`, `Skip review`, each with `usable` and `reason`) and the `recommended` option with `recommended_why` |

The recommendation is always External reviewer: the runner's external review tool, Codex
in the Claude setup. Under the Codex executor the runner offers no
External reviewer, so the plan review is a same-agent review there.

When only Codex is usable, keep planning and executing on Codex and skip
Claude plan review. Report the reason once. Do the same for Codex reviews
when only Claude is usable. Never substitute a review by the producing
model and describe it as a review by the other model.

If a Claude-configured session cannot start, the driver switches that
session to Codex when Codex is usable and configured for implementation.
It also recovers this way when Claude reports a missing executable or that it
is not logged in during planning or execution. An expired login pauses the run
instead, as does a missing login with no usable Codex ("The Expired Login" in
`driver.md`). Phase model flags are reset
to `:` so Claude model names do not reach Codex; the change is logged and
the repository config stays unchanged. Completed checkboxes are kept.
The interrupted agent session is not: Codex starts a new one, and the
driver logs `session not resumable: executor changed`.
Quota limits still follow `limits.md`, rather than switching immediately.

An explicit `codex_sandbox = read-only`, a missing Codex command, or a
missing routing wrapper blocks this fallback, and so does a failed sandbox
check of the work. Use setup's Codex recipe to configure execution first.
Do not silently relax a configured sandbox.
Explicit external-only or external-review flags also block fallback:
honor the requested review, or let the user skip it before switching.

## The Codex Sandbox Check

An installed Codex with a login can still fail at each command, because its
sandbox does not work. So the driver tries the sandbox one time.

```
Codex reviews or works ─► sandbox of that use ─ no sandbox ─► no check
                                  │
                                  ▼
                  codex sandbox -- true ─► works ─► usable
                                  ├──────► fails ─► not usable, with the error and the fix
                                  └──────► cannot tell ─► nothing changes
```
**Note:** the check makes no model call. It uses no shell, has a timeout of
10 seconds and starts in a new empty folder. On Windows the command is
`codex sandbox -- cmd /c exit 0`.

| Use | Sandbox of the check | Field | Who reads it |
|---|---|---|---|
| Review | `codex_sandbox`; else `read-only` in the Claude setup, and no sandbox (`danger-full-access`) in the Codex setup | `codex` | `code_review` |
| Work | `codex_sandbox`; else no sandbox (`danger-full-access`) | `codex_executor` | `execution`, the Codex fallback (also of the supervisor), the agent state of `doctor` and `setup-check` |

No check runs in these cases:

- the use has `danger-full-access`: it has no sandbox;
- Codex does no review (for the review use);
- `RALPHEX_DOCKER=1`: the runner turns the sandbox off;
- `codex_command` is a command of your own (the check starts only `codex`
  from `PATH`, never a wrapper);
- Codex is missing, too old or logged out.

| Answer of the check | State of that use |
|---|---|
| exit code 0 | usable |
| another exit code, but not 2 | `usable: false`. `reason` is `codex sandbox:` and the last error line. `fix` holds the commands that the driver knows, else `[]` |
| exit code 2 (this Codex has no such command), a timeout, "not supported on this system", or the driver runs inside a Codex sandbox (`CODEX_SANDBOX*`) | unknown: `usable` does not change and nothing blocks |

For the error `bwrap: loopback: Failed RTM_NEWADDR` (Ubuntu 24.04), `fix`
holds these commands, in this order:

```
sudo apt install -y bubblewrap apparmor-profiles
sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/
sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict
```

Never suggest `danger-full-access` as a fix.

| When | Effect of a failed check |
|---|---|
| New work, and another agent can do it | optional item; runs skip a Codex review |
| New work, and no other agent can do it | required item; `plan`, `plan-review`, `design create`, `design review` and `run` start nothing |
| A new session of an existing flow | the configured executor and the Codex fallback start as without the check. The session logs a note with the error and the fix |
| A resume or a runner restart | no check |
| Claude fails during a run | the supervisor reads `codex_executor`: a failed check stops the switch to Codex |

## External Code Review: Skipping and Recovering

```
run starts ─▶ code review = codex but Codex not usable? ─yes─▶ add --external-review-tool=none, log why
     │
tasks ─▶ claude review ─▶ codex iteration (external review) ─▶ review 2 ─▶ done
                               │
                               ├─ user: "skip it" ─▶ skip-review ─▶ SIGQUIT ─▶ review ends, run goes on
                               └─ Codex fails (missing, logged out) ─▶ restart without it, log why
```
**Note:** the runner treats SIGQUIT as "end the external review loop" only
while that loop runs; during tasks it pauses instead. That is why
`skip-review` sends it only in the review phase and queues the request
otherwise. On Windows (no SIGQUIT) the attempt restarts without the review;
finished tasks are kept either way.

| Situation | What happens | Who acts |
|---|---|---|
| Codex not installed, too old, logged out, disabled for routing, or its review sandbox fails | `run` adds `--external-review-tool=none` and logs the reason | driver, automatically |
| Codex fails during the review | The run restarts with the review skipped (`restart`, category `review-skipped`) | driver, automatically |
| Codex hits a long rate limit during the review | Decide per "Long Limits" in `limits.md`; skipping is one option | agent, with `limit` response time |
| User: "skip the external review" before the run | Start with `-- --external-review-tool=none` | agent |
| User asks the same during the run | `AP skip-review <session>`: now if the review runs, else when it starts (`review-skip-queued` event) | agent |
| For good | Reconfigure: `external_review_tool = none` (setup, property 6) | setup |

Tell the user every skip in one line and include it in the final report:
a run without the external review has had one check fewer.

## Code Review Rounds Keep Their Session

ralphex.windows v1.7.0-windows.5 or newer gives each code review round
one session. When the round is retried in the same runner process, it
continues that session with a short "continue" prompt. It does not repeat
the research it did before.

```
review round N ─► session S (full prompt)
     ├─ rate-limit wait, transient API error ─► resume S ("continue") ─► ...
     ├─ session timeout ─► resume S once ─► second timeout ─► new session, full prompt
     ├─ HEAD moved (the round committed) ─► new session, full prompt
     └─ runner exits ─► autopilot restarts the runner ─► review round again
          ├─ windows.6 or newer, same inputs ─► resume S
          └─ older runner ─► new session, full prompt
next round (N+1) ─► new session
```
**Note:** windows.5 keeps the session id only in memory, so a restart by
autopilot loses the context. windows.6 can resume the session after a
restart. Autopilot adds `--wait` in both cases, so the runner retries in
place first.

Two decision lines say that a restart cannot resume the round:

| Decision | Cause |
|---|---|
| `session not resumable: executor changed` | another executor or command |
| `exact resume lost: the plan got the safety rules` | `resume` changed the plan content |

"The Session Resume" in `limits.md` lists each input of the match.

`doctor` reports `cli.review_resume` (`resumes`, `reason`) for the
configured executor:

| Configuration | Resumes |
|---|---|
| `claude_command = claude` (or empty) | yes |
| `claude_command = agrouter`, `claude_args` starts with `exec claude` | yes |
| `claude_args` has `--no-session-persistence` | no |
| Another `claude_command` wrapper | no |
| `executor = codex`, `codex_command = codex` | yes |
| `executor = codex` through a wrapper, runner windows.6 or newer | yes |
| The same, but the wrapper does not forward all arguments | no |
| `executor = codex` through a wrapper, runner windows.5 | no: routing has priority |
| Runner older than v1.7.0-windows.5 | no |

The runner prints nothing when it resumes a session. Do not report a
resume as a restart. Never trade routing for the resume without the
user. When the user asks why a retried Codex review repeated its research,
explain the row of this table that applies.

## Plan Review

Ralphex reviews the plan itself (ralphex.windows v1.7.0-windows.4 or
newer). After it writes the plan file, it asks which reviewer to use. The
reviewer reads the plan and the code read-only and prints findings. Ralphex
asks which findings to apply, and a planner session edits the plan file.
Autopilot does not review the plan itself: it relays these questions like
every other ralphex prompt.

```
ralphex: questions ─► drafts ─► accept ─► plan file
                                              │
ralphex: "Review the plan before implementation?" ─► reviewer ─► findings
            (review_pick, 10 min)                                    │
ralphex: "Which findings should be applied?" ─► planner edits the plan ─► ask again
            (review_apply, 15 min)                                   (max 5 rounds)
chat:    relays each question with a recommendation; no reply: the driver answers
```
**Note:** ralphex leads every step and waits for each answer. The chat runs
no review of its own, so the user always sees one open question. Each
question has a default answer, so the flow never blocks on it.

In a SIMPLE flow or an epic flow, the conductor answers these questions with
no chat. A rule of the user answers first. Else a decision model (the event
`review-choice`) answers, or it adds one queue question when a finding
changes the scope. The chat relays only that queue question ("Relay a
Question" in `orchestrator.md`). The design session takes the default answer
at once. The steps below are the relay of a plan with no conductor, such as
`autopilot-plan` alone or `AP plan-review`.

The runner's reviewers:

| Option | Who reviews | Offered |
|---|---|---|
| `External reviewer` | The external review tool (`external_review_tool`: codex, or the custom script) | When that tool is set up and usable; never under the Codex executor |
| `Same agent` | The planning executor, read-only | Always |
| `Skip review` | Nobody | Always |

The default answer when nobody replies and no recommendation is
registered (`default on no reply:` in the `next` text):

| Question | Default |
|---|---|
| Which reviewer, round 1 | `External reviewer`; `Same agent` when it is not offered |
| Which reviewer, after a revision | `Skip review`: one round is enough without the user |
| Which findings | The CRITICAL and MAJOR findings (`1,3`), else `None` |

No config changes these defaults. The user changes the answer in the chat
(see the end of this section).

1. Relay the reviewer question (`autopilot-plan` Step 4). Register a
   recommendation with `AP recommend <session> --prompt <id> --text "<option>"
   --reason "..."`. The driver takes it after `review_pick`.
2. Ralphex runs the reviewer. Its section is `plan review round N`. It
   parses only the reviewer's stdout, in the form `CRITICAL|MAJOR|MINOR:
   <section> - <text>` or `NO ISSUES FOUND`.
3. The findings question shows the numbered findings (`#N SEVERITY:
   text`). Show every finding with your own assessment. The reviewer did
   not see this chat: a finding can be settled already by the user's
   answers, or be noise. Recommend the CRITICAL and MAJOR findings that
   your assessment accepts. Answer with numbers (`1,3`, `2-4`), `All
   findings` or `None`. The driver takes the recommendation after
   `review_apply`.
4. A planner session applies the chosen findings to the plan file.
   Ralphex then asks the reviewer question again.

Ralphex ends the review on `Skip review`, no issues, no findings applied,
5 rounds, or a warning. A failed or timed-out review never blocks the
plan. A read-only guard checks the repository before and after each
review: on a change it warns, restores the plan file, drops that round's
findings and ends the review. Post every `⚠ Plan review:` line. Ralphex
does not revert other changed files: check them with `git status` and
tell the user.

The driver logs each round (`Plan review round 1 (External reviewer): 3
findings (...)`) and each answer in the session's decision log. The final
report lists the answers taken without the user under "Decided without
you".

Honor "skip the plan review": answer `Skip review` and log the user's
choice. For "skip the Codex review" or "skip the Claude review", do not
pick the reviewer that runs that CLI. Pick the other reviewer when ralphex
offers it, else `Skip review`. A wish such as "no plan reviews in this
flow" or "always review with Claude" holds for the rest of the flow: keep
it in mind for every later reviewer question and register it as the
recommendation with its reason. In a flow, record it as a rule for the
conductor: `AP log --flow <flow> --kind decision --by user --text "rule:
skip-plan-review"` or `"rule: reviewer claude"` ("The Story Stages" in
`driver.md`). Keep external code
review skips separate: `skip-review` controls the runner's external code
review only.

The user can also ask any time: "review the plan with codex" for a plan
file, or for a plan passed to `autopilot-run`. Start `AP plan-review
<plan> [--flow ID]` and relay it as `autopilot-plan` Step 4 does. Answer
the reviewer question with the reviewer the user named. After the review,
the driver answers no to "Continue with plan implementation?": start the
run as usual.

An older runner (`doctor`: `cli.plan_review: false`) has no plan review.
`plan` then reports `plan_review: false`, and `plan-review` refuses to
start. Upgrade the runner with `autopilot-setup`. Do not review the plan
in another way.
