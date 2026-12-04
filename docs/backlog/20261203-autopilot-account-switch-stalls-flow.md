---
worth: yes
added: 2026-12-03
finding_key: autopilot-account-switch-stalls-flow
priority: P1
---
# Continue a limited flow at once when the chat switches to another Claude account

## Evidence

Ralphex flow `flow-20261203-143539-9fab` (epic "Persistent session resume", 2026-12-03). The chat runs in Orca with Claude profiles; each profile is a separate account (`CLAUDE_CONFIG_DIR=.../orca/claude-profiles/<id>/home`).

| Time | What happened |
|---|---|
| 15:18 | The chat account (profile `59c2748e…`) hit its 5-hour limit. Both story workers (subagents) died with it. |
| 15:48 | Both runs hit the same account's limit in the runner; their supervisors died during the wait (see the related item). |
| 20:02 | After the reset the orchestrator resumed the workers; they resumed the runs, still under profile `59c2748e…`. |
| 20:08–20:23 | The workers died again on the chat limit, and the runs hit the limit in `claude review 0` (reset 01:00). Supervisors died again. |
| 20:15 | The user switched the chat to profile `da6bea27…`, which had free quota ("Continue where you left off"). |
| 20:28 | The orchestrator followed `limits.md` ("reset under 6 h: wait") and planned to wait 4.5 h for the OLD account's reset. Nothing checked that the chat now had another account. |
| 20:35 | Only after the user asked did the orchestrator resume both workers on the new profile. |

```
 old profile limited ─► runs, supervisors, workers stop ─► user switches profile
                                                              │
        today: orchestrator waits for the old reset ◄─────────┘   (4.5 h lost)
        wanted: detect the new profile ─► quota probe ─► resume now
```
**Note:** the runner uses the account of the process that launched it (`CLAUDE_CONFIG_DIR` in its environment). A session does not record it, and a limit episode does not say which account it belongs to.

## Acceptance criteria

- [ ] `session.json` and every limit episode record the Claude account of the runner: the `CLAUDE_CONFIG_DIR` path (or the default) and the profile id, never a token.
- [ ] `flow next`, `next` and the hooks compare that account with the current chat environment. On a different account, report `ACCOUNT CHANGED` with the limited sessions and the command to resume them, and stop treating the old reset time as the wait.
- [ ] Before a wait, the orchestrator (and `resume`) runs a quota probe with the current environment (agrouter's claude quota probe, or one cheap CLI call). Free quota: resume at once. Limited: wait for the reset that probe reports.
- [ ] `limits.md` and `orchestrator.md`: a new chat or a "Continue where you left off" after a limit first checks the account and the probe, then decides to resume or wait. A worker lost on a chat limit is resumed (`SendMessage`) on the new account without waiting for the old reset.
- [ ] `resume` passes the current account to the new supervisor on purpose (not by accident of inheritance), and logs `account: <profile>` in the session decisions.
- [ ] A run that is still alive but waits on the old account's limit is restarted under the new account too (not only lost runs): stop it, then `resume` with the current account. The restart relies on ralphex session resume and phase skipping (ralphex epic "Persistent session resume"), so no finished work repeats.
- [ ] A test: a limited session recorded for profile A, a watch from profile B with free quota → `ACCOUNT CHANGED` and a resume, no wait.

## Related work

- [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md): the supervisor deaths in the same incident.
