---
worth: yes
added: 2026-12-04
finding_key: autopilot-flow-no-auto-continue-after-limit
priority: P1
---
# Continue a limited flow on its own at the reset, without a user message

## Evidence

Ralphex flow `flow-20261203-143539-9fab` (epic "Persistent session resume", 2026-12-04). The chat (orchestrator), the story workers (subagents) and the runners use the same Claude account. When the account hits its limit, all of them stop. The flow continues only when the user types a message in the chat. Sometimes the chat is not set to auto continue at the reset, so nothing wakes it.

| Time | What happened |
|---|---|
| 01:30–01:45 | Both runs hit the default profile limit (reset 06:00 local). Both workers died with "resets 6am"; the chat went idle. The supervisors died during the wait (see the related item). |
| 06:00 | The limit reset. Nothing continued the chat, so nothing resumed the workers or the runs. |
| 10:06 | The user typed "Continue". Only then did the orchestrator resume both workers. **4 h lost.** |
| 10:32 | Both runs and both workers hit the limit again (reset 15:00). |
| 10:41 | The user switched the chat to another profile and typed "Continue where you left off". The orchestrator resumed at once. |

```
 limit ─► runs, workers, chat stop ─► reset time passes ─► nothing happens
                                                              │
                         today: wait for a user message ◄─────┘   (hours lost)
                         wanted: a timer outside the chat continues the flow at reset + margin
```
**Note:** a chat that is out of quota cannot run its own tools, so the wake-up must be armed before the limit hits, or come from outside the chat.

## Acceptance criteria

- [ ] On the `limit` event (with a known reset), the orchestrator arms a wake-up for reset + margin before it goes idle: the host's auto continue where it exists, else a scheduled wake-up (`ScheduleWakeup`, `CronCreate` or an equal host tool) whose prompt continues the flow.
- [ ] Preflight (`preflight.md`) and `doctor` check whether the host continues a limited chat on its own; when it does not, they say so once and name the setting or the fallback that autopilot uses.
- [ ] A wake-up that fires runs the normal limit check first (account, quota probe; see "Check the Account First" in `limits.md`), then resumes the lost workers with `SendMessage` and the lost runs with `resume`.
- [ ] The decision log records each armed wake-up (time, reason) and each fire, so the final report shows how long the flow waited and why.
- [ ] `limits.md` and `orchestrator.md`: "never leave a limited flow without an armed wake-up".
- [ ] A test (driver level): a `limit` episode with a known reset produces the wake-up instruction with the right time; a reset more than 6 h away still asks the user (`Long Limits`).

## Related work

- [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md): its watchdog restarts lost runs; this item continues the chat and the workers.
- [Follow an account switch at any stage (Story 6 of the epic)](../designs/20261206-autopilot-limit-recovery.md): the check that a wake-up runs first.
