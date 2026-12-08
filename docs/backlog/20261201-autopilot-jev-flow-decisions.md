---
worth: yes
added: 2026-12-01
finding_key: autopilot-jev-flow-decisions
priority: P2
---
# Use TypeSafe Jev to make decisions in the autopilot flow

## Context

Autopilot 2 (plan `docs/plans/20261201-autopilot-2-orchestrator.md`) makes many closed decisions with the chat model: triage (one story with one plan, or an epic with a design and several story plans), trivial or critical for each question, the recommended option, and recovery choices. These decisions are free-form reasoning today, so they are hard to test and can differ between runs.

TypeSafe's **Jev** decision model answers closed questions: the caller sends a state (facts) and questions with option lists, and every answer is one of the listed options. agrouter already uses Jev as its routing classifier (`api.typesafe.ai/v1/systemone`, `[classifier.typesafe]`), and the classifier key is already in the user's global agrouter config. The svtlv multi-user design describes the same idea for CoreAI (§8.5, open question 12).

First use: triage. State: the task text, the repository docs (the agrouter `--doc` set), the size and spread of the code areas it touches. Question: "SIMPLE (one story, one plan) or COMPLEX (an epic with a design and several stories)?" The answer becomes the orchestrator's recommendation; the user still decides a critical triage.

## Acceptance criteria

- [ ] A driver command (for example `AP decide --question ... --option ... --state-file ...`) sends a state and closed questions to Jev and returns the chosen options as JSON. It uses the classifier key from the agrouter config or `AGROUTER_CLASSIFIER_API_KEY`, never a key in the repository.
- [ ] Triage uses it for its recommendation (SIMPLE or COMPLEX), with the reason fields Jev gives. The question to the user shows that Jev made the recommendation.
- [ ] Further candidates are listed and decided one by one: trivial or critical, the recommended option of a runner question, the recovery choice, the story split of an epic, the model of a story worker (Opus until then; user decision of 2026-12-08).
- [ ] A Jev failure (no key, timeout, limit, request too large) never blocks the flow: the orchestrator decides as today, and the report says so.
- [ ] Every Jev decision is logged in the flow (`decisions.jsonl`, `by: jev`) and appears in the final report.
- [ ] Request limits (about 32k per question and 64k per request without long-context mode) bound the state; large docs are cut or summarized first.
- [ ] Tests cover the request, the answer mapping, the fallback and the log, with Jev mocked.

## Related work

- Subagent model routing through agrouter (done) uses the same classifier for model and effort; the two items can share the client and the key lookup.
- [Partner as flow expert](20261201-autopilot-partner-flow-expert.md) is another way to check flow decisions; Jev gives a fixed option, the partner gives a second opinion.
- svtlv design `docs/designs/20261104-multi-user-digest.md` §8.5 and open question 12: the Jev idea for CoreAI decisions.
