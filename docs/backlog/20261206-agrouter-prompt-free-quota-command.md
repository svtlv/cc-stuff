---
worth: yes
added: 2026-12-06
finding_key: agrouter-prompt-free-quota-command
priority: P3
---
# Add a prompt-free `agrouter quota` command and `readiness` in the decision JSON

## Evidence

Story 5 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md` added `AP quota-probe`. The epic named agrouter's quota data as probe step 2. The probe does not have this step, because agrouter 1.0.x gives no way to read its quota check without a prompt:

| Way to read the quota | Why autopilot cannot use it |
|---|---|
| The classifier (decision mode) | It spends classifier tokens, and 1.0.x prints no `readiness` in the plain decision JSON. |
| The check `sdk-control-usage-v1` | It is an undocumented control protocol (stream-json `initialize` and `get_usage`, `skip_behaviors`, `--settings` flags). A copy in autopilot would be a second code base for the same protocol. |
| A command of its own | None exists. |

So the probe has three steps: the limit episode, the CLI's own record on disk, and one cheap `claude -p` call (at most once in 10 minutes for one account). The cheap call spends tokens. A prompt-free agrouter step would answer before it.

## Acceptance criteria

- [ ] `agrouter quota --cli claude --json` (and `--cli codex`) prints the availability of the account without any model call or classifier call: `status` (`available`, `limited`, `unknown`), the reset time of a limited window, and the reason of an unknown answer.
- [ ] The plain decision JSON of `agrouter` carries the same `readiness` object, so a caller that already runs the router reads it with no second process.
- [ ] The command honors `CLAUDE_CONFIG_DIR` and `CODEX_HOME` of its environment, so it answers for the account of the caller.
- [ ] Autopilot `quota.py` adds a new step between the limit episode (step 1) and the disk record (step 2) that calls the command. A missing command, an older agrouter or an `unknown` answer is "no answer" and the probe goes on. Update the order in `quota.py`, `limits.md` and the epic.
- [ ] Tests: the new step answers `limited` and `free` from a fake `agrouter`; a missing or failing `agrouter` goes on to the next step; the step starts no model call.

## Related work

- agrouter `docs/backlog/claude-usage-probe-not-reported-on-some-plans.md`: the existing agrouter item for the `not_reported` answer on some plans (for example Claude Ultra). This item does not repeat that problem. It asks only for a prompt-free command and the `readiness` field. The new command needs the fix of that item to give a useful answer on those plans.
- [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md): a shared quota check per account.
