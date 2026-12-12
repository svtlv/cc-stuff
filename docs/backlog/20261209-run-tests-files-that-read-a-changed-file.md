---
worth: later
added: 2026-12-09
where: scripts/run_tests.py:217
finding_key: run-tests-files-that-read-a-changed-file
priority: P3
---
# Name the test files that read a changed file

## Evidence

`AGENTS.md` tells each task to run only the test files of its changed modules. Some tests do not test a module: they read the text of a file. Two such tests failed late in the plan of autopilot Story 10 (seen on 2026-12-09).

- Task 2 changed the line `cli = require_tools(` of `sessions.py`. `test_patch_examples_name_real_lookups` in `tests/test_helper_script_layout.py` pins that line. Task 6 found the failure.
- Task 6 added a rights table to `driver.md` that names `danger-full-access`. `NoFullAccessAsAFix` in `tests/test_autopilot_codex_sandbox.py` reads every skill `.md` file. Only the unit run of Task 7 found the failure.

The unit run found both before the pull request, so no broken code merged. But a task cannot know these test files, and the fix comes one or more tasks late.

## Acceptance criteria

- [ ] `scripts/run_tests.py` has an option that takes changed paths and runs the test files of those paths. A test file counts when it names the path or reads every file of its kind (for example `rglob('*.md')`).
- [ ] `AGENTS.md` tells a task to use the option for a changed text file.
- [ ] A test covers a named path, an `rglob` match and a path that no test reads.
