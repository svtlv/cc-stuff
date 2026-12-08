---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/sessioncarry.py
finding_key: autopilot-carry-older-copy-after-switch-back
priority: P3
---
# Carry the newer conversation after a switch back to an earlier account

## Evidence

The carry overwrites no file of a profile. The Story 7 plan set this rule. The epic sets it too. The same happens when a conversation grows on A after its copy to B: a second carry keeps the shorter copy on B.

A run switches from account A to account B, and the conversation grows on B. Then the run switches back to A. The folder of A still has its file from before the first switch, so `copy_file` keeps it. The runner resumes the older conversation. It does not know the work that the conversation did on B. The log of the old session gets `exact resume lost: session not on the new account (the new account keeps an older copy)`.

Open question: can the carry replace a file of a profile when that file is an exact start of the newer file? The answer settles the value of this item.

## Acceptance criteria

- [ ] After A, B, A, the runner on A resumes the conversation with the work of B.
- [ ] A file that has its own new content on A stays as it is.

## Related work

- Story 7 plan, the design decision "A file that exists".
