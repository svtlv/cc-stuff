# Questions After a New Version

A new version of ralphex.windows, agrouter or autopilot can change its
settings. The driver finds each change. The chat asks about it one time.

```
AP config-changes ─► choice with no new choice ─► answer keep, ask nothing
        │
        ├─ removed, invalid ─► required: wait for the user ──┐
        └─ new, default, choice ─► optional: timed offer ────┤
                                                             ▼
                                   one question for each topic ─► diff ─► write or keep
                                                             │
                                              no reply to an offer ─► keep, change no file
```
**Note:** the driver compares the config templates and the user files. The
chat turns the changes into questions about the work of the user. An answered
change does not come back. `AP` is the driver ("Paths" in `SKILL.md`).

## When It Runs

| Moment | What happens |
|---|---|
| In setup, after an upgrade (Stage 3) | Run `AP config-changes` and ask about each change |
| In setup, when the check of Stage 1 lists a `config:<id>` item | The same |
| At the next start of new work after a version change | `doctor` of the setup gate lists the `config:<id>` items (`preflight.md`). A required item goes to setup. An optional item is the offer below, with no other part of setup |

From the repository root, run `AP config-changes`. Each change has `id`,
`tool`, `kind`, `section`, `key`, `file`, `version`, `old_value`,
`new_value`, `old_text`, `new_text` and `candidates`. The values are the
built-in values of the tool, never a value of the user. Read the current
setup with `AP config-summary`, and a file with `AP config-show <file>`.
With no change, say nothing.

| `kind` | Meaning | Gate |
|---|---|---|
| `new` | the tool has a new setting | optional |
| `default` | a built-in value changed | optional |
| `choice` | the comment text of a setting or a section changed | optional |
| `removed` | a user file sets a setting that the tool no longer has | required |
| `invalid` | the tool cannot read a value or a key of a user file | required |

## Read Each `choice` First

Read `old_text` and `new_text`.

| The new text | Do |
|---|---|
| has no new choice (other words, more detail, a corrected example) | `AP config-changes --answer <id>=keep`. Ask nothing |
| has a new choice (a new value or a new way to use the setting) | Ask. Show the current choice, with keep as the default |

Give `--answer` more than one time to answer several changes in one call.

## One Question for Each Topic

Ask about the work of the user, not about key names. Put related settings
into one question. Ask one question for each topic that has a change. Ask
the required changes first, then offer the optional ones.

| Topic, in the words of the user | Settings, for example |
|---|---|
| With agrouter or without it | `claude_command`, `claude_args`, `codex_command`, the classifier sections of agrouter |
| Claude or Codex for the work | `executor`, `codex_sandbox`, `pass_claude_md` |
| The second model for reviews | `external_review_tool`, `custom_review_script`, `max_external_iterations` |
| Fixed or routed models | `plan_model`, `design_model`, `task_model`, `review_model`, `codex_model`, the model sections of agrouter |
| Notifications | each `notify_*` key |
| Other settings, one topic for each group | limits and timeouts, response times of autopilot, folders, colors |

In each question:

- Explain each new setting in one sentence: what it changes for the user.
  Name the key and the tool version after that sentence.
- Give a recommendation that fits the current setup, as the first option.
  For example, when Claude does the work and the reviews, recommend "Keep
  the built-in value" for a Codex setting. Recommend it also when no choice
  is clearly better.
- Always offer "Keep the built-in value". It writes nothing.
- For `default`, also offer "Keep the old behaviour": write `old_value`.
- Offer "Take all recommendations": this topic and each topic after it.
  Name the recommendation of each of these topics in one line. For each one
  that writes, name the place and show the diff ("Write a Change"), so that
  one answer takes all of them.

## A Removed or Invalid Setting

These changes are required. Name the `file` and the setting.

| `kind` | Options |
|---|---|
| `removed` | The fix: use a new key of `candidates` (`--rename <key>`), or comment the line out (`--comment-out`). Or "The tool still accepts it: keep the line" (`--answer <id>=keep`, for this file only) |
| `invalid` | Set a valid value (`--value=<v>`), use a key of `candidates`, or comment the line out. There is no keep |

A required change has no skip and no default. Wait for the user with no time
limit ("Interaction Rules" in `SKILL.md`). When the user changed the file by
hand, run `AP config-changes`: it checks the file again.

## The Offer of an Optional Change

Setup or the next start of new work offers the optional changes. This offer
is timed: it uses the `preflight` response time (10 min,
`response-times.md` of the autopilot skill). Show it in plain text with a
push notification, as the last part of the message, with no dialog ("Showing
a Question" in `../../autopilot/references/hosts.md`). Nothing follows the
question. Each later question about an optional change follows the same
rule, also the yes before a write. Keep the time with the agent timer
("Agent timer flow" in `response-times.md`):
`AP ask-timer start --id <name> --decision preflight --text "<the question>"`.

Without a reply within the response time:

1. Record `keep` for each optional change that is still open:
   `AP config-changes --answer <id>=keep --answer <id>=keep`.
2. Change no file.
3. Continue the original request.
4. Put the decision into the final report, under the decisions made without
   the user: the changes, and "kept the built-in value". When the flow or
   the session exists, log it:
   `AP log --flow <flow> --kind decision --by auto --text "<the changes>: kept" --question "<the question>" --waited 10`
   (a session: `AP log <session>` with the same flags). Before that, keep
   the line and log it after the start.

## Write a Change

Every write needs a yes. Do these steps in order:

1. Ask for the place: "this repository" (`--scope repo`, a clone gets it) or
   "only this user" (`--scope user`, the global file). Put the question into
   the topic question when that is short. A `removed` or `invalid` setting
   changes only in its own `file`, so do not ask. A `notify_*` key and a
   secret go only to the global file.
2. Run the command without `--write`. It writes nothing:
   `AP config-changes --set <id> --scope user|repo --value=<v>`.
   Use `--rename <key>` or `--comment-out` in place of `--value`.
3. Show the `diff`. It holds no secret.
4. After a yes, run the same command with `--write`. It records the answer.
   When `open` is true, the change is not closed (the check of the file
   still names the key): say so, and ask again.

For "Keep the built-in value", write nothing and run
`AP config-changes --answer <id>=keep`. A change of a section text (`key` is
null) has no line to write: change the matching property with
`reconfigure.md`, then answer `applied`.

A secret (a token, a password, a key, a webhook URL) never goes into the
chat or a command line. The user types it in an editor: use the editor
command of `AP notifications --prepare <channel>` or `AP classifier`, or
name the file. After "done", run `AP config-changes`: it checks an
`invalid` setting again. Answer `applied` for a `new`, `default` or `choice`
change.

| `error` of the command | Do |
|---|---|
| `invalid_value`, `open_value`, `line_break` | the value is not valid: ask for another one |
| `not_checked` | the tool gave no proof: nothing was written. Keep the built-in value, or let the user edit the file |
| `personal_value` | use `--scope user` |
| `no_file` | the repository has no such config: write it first (`repo-config.md`), or use `--scope user` |
| `notification` | the result stops every run: "A Setting That Stops Runs" in `notifications.md` |
| other | show the `error` ("The Write of a Change" in `../../autopilot/references/driver.md`) |

## While a Session Runs

Change no repository file while a session runs in the repository
(`doctor.active_sessions`): the runner reads its config at start. For an
optional change, offer "only this user", or keep. For a required change in a
repository file, offer to wait for the session or to stop it first.
