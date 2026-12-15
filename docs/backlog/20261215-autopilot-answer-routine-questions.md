---
worth: yes
added: 2026-12-15
where: autopilot/skills/autopilot/scripts/autopilot_driver/conductprompt.py:364
finding_key: autopilot-answer-routine-questions
priority: P2
---
# Apply recommendations to routine questions throughout a flow

## Goal

At each stage, use the recommended option immediately when the task, the config or an earlier decision settles the choice. Record the answer and its reason. Ask when the choice needs the user's judgment or consent.

## Evidence

Autopilot 2.2.1 already does this for routine plan and design reviews. During implementation, the conductor can still send a question with a default to the queue. Preflight also shows timed offers when the current settings let work start. See [`conductprompt.ask_run`](../../autopilot/skills/autopilot/scripts/autopilot_driver/conductprompt.py#L364) and [Optional Items](../../autopilot/skills/autopilot/references/preflight.md#optional-items).

## Acceptance criteria

- [ ] Apply the same routine-question rule at every stage, including preflight and implementation. Use the same rule when a chat watches the flow and when the flow runs unattended.
- [ ] For a routine choice, take the recommendation immediately. Record the answer and reason once. Continue without a question, notification or timer.
- [ ] When valid settings let the run start, report optional setup issues and continue with the current settings. Keep explicit approval for installing software or changing credentials.
- [ ] Keep critical questions and explicit approvals under their existing rules. A timer default or the first menu option alone does not make a choice routine.
- [ ] Test a routine preflight choice, a routine implementation question and a critical question with no safe answer. Verify that the critical question still reaches the user.

## Related work

- [Validate effective settings before a run](20261215-autopilot-validate-settings-before-run.md).
