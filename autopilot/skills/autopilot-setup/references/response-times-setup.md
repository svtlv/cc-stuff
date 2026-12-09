# Response Times (Setup Stage 4b)

How autopilot starts an implementation, and how long each question waits.

```
implement choice ─► AP policy ─► keep or change times ─► which file ─► write ─► AP policy again
```
**Note:** `SKILL.md` holds the summary of Stage 4b. "Interaction Rules" there
apply to every question below. `AP` is the driver ("Paths" in `SKILL.md`).

First ask how autopilot starts an implementation:

| Choice | Effect |
|---|---|
| Ask before each implementation (default, Recommended) | The implement question waits for the user, 60 min by default |
| Implement without asking | `decide = 0`: the run starts right after the plan review |

Then show `AP policy` as a short table (decision, wait, reminder) and ask:
keep the other times (Recommended), or change some. When a value changes,
also for the implement choice, ask where it applies:

| Option | File |
|---|---|
| This repository, committed (Recommended) | `.autopilot/config` |
| Only this user, every repository | `~/.config/autopilot/config` |

```
AP config-set .autopilot/config decide --section timeouts --value 2h
```

For the implement choice, `<file>` is the chosen file of that table:

- **Implement without asking:** run
  `AP config-set <file> decide --section timeouts --value 0`.
- **Ask before each implementation:** when `<file>` sets `decide` to 0, run
  `AP config-unset <file> decide --section timeouts` (only when the file
  exists). Keep a wait such as `2h`: it asks already.

After the implement choice, read `AP policy`. For "Implement without
asking", a `decide` timeout that is not 0 means that the repository file
or `AUTOPILOT_TIMEOUTS` wins over `<file>`. Name that source. Set 0 in
the repository file when the user agrees, or tell the user to change the
variable.

For "Ask before each implementation", when the
`decide` timeout is still 0 (the global config sets it), run
`AP config-set .autopilot/config decide --section timeouts --value 1h`
and read `AP policy` again. When it is still 0, `AUTOPILOT_TIMEOUTS`
sets it: tell the user to change that variable.

The repository file wins over the user's file. Values: `90s`, `10m`, `1h`,
`never` (and `0` for `decide`); `<key>.remind` sets the reminder (details in
`../../autopilot/references/response-times.md`). The template from
`config-init --tool autopilot` lists every key with its default.
