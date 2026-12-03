---
worth: yes
added: 2026-12-03
where: autopilot/skills/autopilot/scripts/autopilot_driver/templates.py:170
finding_key: autopilot-codex-wrapper-resume
priority: P2
---
# Make the routed codex wrapper carry ralphex session resumes

## Evidence

ralphex will resume interrupted sessions after a process restart (ralphex epic for
`docs/backlog/session-ids-lost-on-process-restart.md`, flow `flow-20261203-143539-9fab`).
The user decided that ralphex does no wrapper detection: for any `codex_command` it
adds `resume <id> -` at the end of the codex options on a resume run, and sends the
short resume prompt on stdin. The wrapper owns the correctness of the forward.

```
ralphex ─► codex-agrouter.sh exec <opts> resume <id> -
             └─► agrouter exec codex --doc=... -- <opts> resume <id> -
                   └─► codex exec <agrouter flags?> <opts> resume <id> -
```
**Note:** the three generated wrappers (`codex-agrouter.sh`, `assets/codex-agrouter.py`,
`assets/codex-agrouter.cmd`) already send every argument after `--`. Nothing tests
the resume path, and the place of the flags that agrouter adds (model, effort) is not
checked against `codex exec resume`.

A wrapper that drops the arguments makes codex start an empty session with only the
short prompt, and nothing reports an error. ralphex does not guard against this.

No model pin: agrouter may route the resume prompt to any model (user decision).

## Acceptance criteria

- [ ] Confirm with the real CLIs that `agrouter exec codex --doc=... -- <opts> resume <id> -` runs `codex exec ... resume <id> -` and continues the same session (the stderr banner shows the same `session id`), with agrouter's own model and effort flags in a place `codex exec resume` accepts.
- [ ] If agrouter puts its flags where `codex exec resume` refuses them, fix it in agrouter or in the wrapper, and record which.
- [ ] Tests for the bash, Python and cmd wrappers: an argv that ends in `resume <id> -` reaches agrouter after `--` unchanged.
- [ ] `autopilot-setup` (and `set-docs` when it regenerates a wrapper) keeps this forward; `doctor` warns when a hand-written `codex_command` wrapper does not end in `-- "$@"` or an equal form.
- [ ] Note in `autopilot-setup/references/config-recipes.md` that ralphex resumes through `codex_command`, so a custom wrapper must forward all arguments.

## Related work

- ralphex: `docs/backlog/session-ids-lost-on-process-restart.md` and its epic.
- [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md): the other side of the same restart cost.
