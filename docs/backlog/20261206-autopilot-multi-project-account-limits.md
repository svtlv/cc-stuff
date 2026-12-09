---
worth: yes
added: 2026-12-06
where: docs/designs/completed/20261206-autopilot-limit-recovery.md:280
finding_key: autopilot-multi-project-account-limits
priority: P2
---
# Share limits, quota checks and a run cap per account across projects

## Evidence

On 2026-12-06 the user asked how autopilot behaves when several projects run at the same time. All projects share one state folder (`~/.local/state/autopilot`); at that moment the ralphex flow `flow-20261203-143539-9fab` and the cc-stuff flow `flow-20261206-085231-4afd` were both active in it.

The epic `docs/designs/completed/20261206-autopilot-limit-recovery.md` already separates state by flow and session ID and runs one watchdog per state root, but it has these gaps:

| Topic | Gap |
|---|---|
| Limit | A limit belongs to the account, not to the project. Each session keeps its own limit episode, so project B starts work on an account that project A already found limited. |
| Quota check | Each flow can run its own quota check at a wake-up, which spends tokens several times for one account. |
| Account switch | The watchdog reads the profile that Orca selected. With two chats on two profiles, a switch in one chat must not move the runs of the other project. |
| Active runs | The cap of 3 active stories is per flow. Two projects can run 6 sessions on one Claude Pro account. |

The user did not choose to add this to the epic before the design-review yes, so it is recorded here.

## Acceptance criteria

- [ ] One limit episode per account, shared by every flow and session of every project on that account; a session on a limited account does not start before the reset.
- [ ] One quota check per account per wake-up, shared by all flows.
- [ ] Account switch detected per flow, from that flow's own chat environment; a switch in one chat never moves the runs of another project.
- [ ] A cap on active runs per account across all projects (built-in default 3, no config key), filled in order across the flows.
- [ ] Tests: two projects on one account (shared limit, one probe, cap), and two projects on two accounts (independent).

## Related work

- docs/designs/completed/20261206-autopilot-limit-recovery.md (Stories 5, 6, 8, 9)
