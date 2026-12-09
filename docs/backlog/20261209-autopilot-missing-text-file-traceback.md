---
worth: later
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/questions.py:551
finding_key: autopilot-missing-text-file-traceback
priority: P3
---
# Give an error line for a `--text-file` that cannot be read

## Evidence

`question answer`, `answer` and `recommend` read `--text-file` with no error check (`questions.py:551`, `answers.py:128`). A missing file ends the command with a Python traceback and no JSON line. The other errors of these commands give `{"error": ...}`.

Seen on 2026-12-09 with `question answer f.q1 --text-file none.txt --by user`: `FileNotFoundError`, exit code 1. Nothing is sent, so no answer is lost.

## Acceptance criteria

- [ ] A missing or unreadable `--text-file` gives one JSON error line with the path and exit code 1, in all three commands.
- [ ] A test covers each command.
