---
worth: yes
added: 2026-12-02
finding_key: flow-prompt-safety-deadline
priority: P2
---
# Give a queued flow prompt a safety deadline

## Context

A flow session gets `queue_prompts`: its prompts have `deadline: None` and the driver default answer starts only when the worker calls `question add`. If the worker dies or never calls it, the prompt waits for ever. Before v2 the supervisor answered after the `runtime` timeout (10 minutes). Only `flow next` (`NO WORKER`, `QUIET WORKER`) now warns, and that needs a live orchestrator chat.

## Acceptance criteria

- [ ] A queued prompt that no `question add` claimed gets a long safety deadline (for example 2 to 3 times the `runtime` timeout).
- [ ] At the deadline the v1 fallback answer is sent.
- [ ] `question add --session` replaces that deadline with the queue head timer.
- [ ] A test covers a worker that never adds the question.
