---
worth: later
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/watchdog.py:373
finding_key: autopilot-worker-restart-has-no-budget
priority: P3
---
# Limit the restarts of a lost session by a worker

## Evidence

Story 8 of the limit-recovery epic gave the watchdog a budget. After 3 restarts with no progress, the session becomes `failed` (`count` and `give_up` in `watchdog.py`). Only restarts by the watchdog count. The Story 8 plan accepted this: a resume by a worker, the chat or the user keeps the count and adds nothing to it.

`worker.md` tells a worker to run `AP resume` at once when `AP next` reports `LOST`. The worker is faster than the watchdog, which checks each 2 minutes. So when a supervisor dies again and again at one point, a live worker can resume it with no end, and each resume starts a new runner that uses quota. The restart count of a claim (`flow claim`) does not help: it counts new workers, not resumed sessions.

The value is not decided: no run has shown such a loop. The known supervisor deaths (the second related item) were hours apart. A loop of worker resumes in a real run settles it.

## Acceptance criteria

- [ ] A resume by a worker or a chat counts for the same budget as a restart by the watchdog, along the same chain. Progress starts the count again.
- [ ] At the limit, `AP next` and `AP flow recover` tell the worker to ask a `recovery` question, not to resume.
- [ ] A resume that the user asks for is always possible.
- [ ] Tests: three worker resumes with no progress stop the fourth one; progress starts the count again; a resume by the user works at the limit.

## Related work

- Story 8 of the [limit-recovery epic](../designs/20261206-autopilot-limit-recovery.md): the budget of the watchdog.
- [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md): why a supervisor dies.
