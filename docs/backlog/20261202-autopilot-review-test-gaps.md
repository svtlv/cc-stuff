---
worth: yes
added: 2026-12-02
finding_key: review-test-gaps
priority: P3
---
# Close the test gaps and small duplicates left by the autopilot 2 review

## Context

The review of `feature/autopilot-2-orchestrator` found paths with no test and small duplicates that were not fixed with the branch.

Test gaps: interrupted merge recovery (`steps.abort_leftover`, a missing published sha, a double merge, a rejected push, an unreadable remote in `publish_epic`); the GitLab path in `publish.py` (`glab` view and create); `questions.settle` when `accept_design` fails (`accept_error`) and the stale session branch; answer validation errors in `questions.answer_args`; the `run --step` guards in `sessions.story_run`; the `check_plan` warnings; the kitty and iTerm wake branches; a stdlib-only and no-cycle import check on Python 3.9.

Duplicates: `questions.resolve` repeats the rules of `answers.build_answer`; `flows.design_rel` repeats `layout.rel`; `backlog.one_line`, `design.flat`, `watch.one_line` and `hooks.squash` are one helper; `flowwatch.named()` rebuilds a map that `tag()` could take directly; `flows.queue_prompts` only wraps `load_flow`.

## Acceptance criteria

- [ ] Each listed test gap has a test that fails when the code is broken.
- [ ] The duplicates have one implementation each.
- [ ] `python3 -m unittest discover -s tests` passes.
