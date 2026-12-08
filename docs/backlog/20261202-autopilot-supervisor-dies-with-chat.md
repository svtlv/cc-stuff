---
worth: yes
added: 2026-12-02
finding_key: autopilot-supervisor-dies-with-chat
priority: P1
---
# Keep the autopilot supervisor alive when the host ends the chat that started it

## Evidence

During the autopilot 2.0.0 run (flow `flow-20261201-092601-ce33`, 2026-12-01/02) the supervisor (`autopilot.py _supervise`) and its ralphex child disappeared eight times, every time during a usage-limit wait. The session state stayed `running`, `supervisor.log` stayed empty and no `stopped`/`failed` event was written, so the process did not exit through its own code: it was killed from outside. Finished commits were safe; the in-place limit wait and any open review session were lost, and every restart repeated the current task iteration or review round (one `claude review 0` at `xhigh` used the whole 5-hour quota in 8 minutes after a restart).

| Run session | Chat went idle (its own limit) | Supervisor last write |
|---|---|---|
| `20261201-105652-run-3ecc` | 11:25 | 11:30 |
| `20261201-170041-run-ece2` | 17:43 | 18:14 |
| `20261201-184304-run-9500` | 19:23 | 19:54 |
| `20261201-222526-run-6d9c` | 22:51 | 23:24 |
| `20261202-030232-run-cc94` | 03:36 | 04:09 |
| `20261202-080045-run-f092` | 08:09 | 08:44 |

What changed against the earlier runs, where limit waits finished well: the chat now runs as an Orca structured agent session with Claude profiles (`ORCA_STRUCTURED_SESSION`, `ORCA_AGENT_SESSION_ID`, `ORCA_AGENT_SESSION_SPAWN_TOKEN`, `CLAUDE_CONFIG_DIR` per profile). The chat and the runner use the same Claude account, so the chat hits its limit together with the runner and goes idle. 5 to 35 minutes later the supervisor is gone, and the chat later comes back under another profile ("Continue where you left off"). The supervisor is started with `start_new_session=True` (its parent is pid 1), so a process-group or session kill cannot reach it, but it inherits the Orca session variables. Probable cause, not yet proved: when Orca ends the agent session, it stops every process that carries the session's variables or belongs to its process coalition. Machine sleep is not the cause: two deaths happened while the Mac was awake.

## Acceptance criteria

- [ ] Prove the cause: start two detached dummy processes from an Orca chat, one with and one without the `ORCA_*` and `CLAUDE*` host variables, then end the chat through a profile switch; record which survives. Repeat with a `launchd` job. (Story 1 added the probe `AP probe host-lifetime`, with the dummies `inherited`, `clean` and `job`; the check is in `recovery.md`. The Orca result is pending: run it from a real Orca chat and record it here. Keep this box open until then.)
- [x] Start the supervisor outside the host's ownership: remove the host session variables from its environment (as the driver already does for the runner), and launch it as a user job (`launchctl submit` or `launchctl asuser` on macOS, `systemd-run --user` on Linux, `CREATE_BREAKAWAY_FROM_JOB` with a detached process on Windows), with a plain `Popen` fallback.
- [x] The ralphex child keeps running too: neither the supervisor nor ralphex stops when the chat ends, hits its limit or switches account. ralphex waits out a limit in place (`--wait`) and continues on its own; nothing outside the run kills it (user requirement, 2026-12-04). (Story 1: true while the supervisor lives, with a regression test. A supervisor crash closes the runner pipes and the runner can die of `SIGPIPE`: the watchdog criterion below and Story 8 handle that.)
- [x] On a Claude account switch, a run that waits on the old account's limit is restarted under the new account at once: the supervisor (or the watchdog) stops ralphex and starts it again with the current account's environment. With the ralphex epic "Persistent session resume" (session record and Story 7, phase skipping) the restart continues the interrupted session and skips finished phases, so it costs almost nothing. (Story 6: `flow next` and `next` stop and resume the session. The watchdog of Story 8 calls the same operation.)
- [x] A supervisor that dies anyway is restarted on its own: a small user-level watchdog (the same job mechanism) checks every live session, and when the pid is gone it runs `resume` with the same flow, after the limit reset when a limit episode was open. The event `supervisor-restarted` names the old and new session. (Story 8: "The Watchdog" in `driver.md`.)
- [x] `next` and `watch-status` report a lost supervisor with its last write time and the open limit episode, and the hooks tell a new chat to resume, not only to watch. (Story 8.)
- [x] Hold a macOS idle-sleep assertion (`caffeinate -i -w <supervisor pid>`) while a run is active, so in-place limit retries happen on time; release it when the run ends. (Story 1 did this for three systems: macOS `caffeinate`, Linux `systemd-inhibit --what=idle`, Windows `SetThreadExecutionState`. `doctor --json` shows it as `sleep_guard`.)
- [x] Recommend in setup and in `limits.md` that the chat and the runner do not share one Claude account (or that the runner uses Codex during long runs), so the chat is not ended at the same moment the runner waits. (Story 5: "Which Account Is Limited" in `limits.md` and the closing summary of setup.)
- [x] Tests: the supervisor launch builds a clean environment without host session variables; the watchdog restarts a session whose pid is gone and keeps the flow; the restart waits for a known limit reset. (Story 1 did the launch environment test, in `tests/test_autopilot_launch.py` and the e2e test. Story 8 did the watchdog tests, in `tests/test_autopilot_watchdog.py` and its sibling files.)

## Related work

- ralphex `docs/backlog/session-ids-lost-on-process-restart.md`: the runner side of the same loss (persist plan, task and review session ids so a new process continues the session).
- ralphex epic "Persistent session resume" (flow `flow-20261203-143539-9fab`, branch `epic/persistent-session-resume`): implements that item and also skips finished phases on a restart (Story 7).
- [Follow an account switch at any stage (Story 6 of the epic)](../designs/20261206-autopilot-limit-recovery.md) and [Continue a limited flow on its own at the reset](20261204-autopilot-flow-no-auto-continue-after-limit.md).
