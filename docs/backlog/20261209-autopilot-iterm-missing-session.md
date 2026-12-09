---
worth: yes
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/wake.py:70
finding_key: autopilot-iterm-missing-session
priority: P3
---
# Show a notification when the iTerm session of the chat is gone

## Evidence

`wake.wake_argv` types the wake line into iTerm2 with an AppleScript. The script looks at each session and writes the line into the one with the recorded id. When no session has that id, the loops end with no error and `osascript` exits with 0. So `wake.deliver` reports `typed into the iterm tab`, tries no other target and shows no notification. The wake line is lost, and the driver counts it as sent.

This happens when the user closed the tab of the chat, or started iTerm2 again. With the other terminals, a missing tab is a failed command, and the next target gets the line.

Found on 2026-12-09 by reading the script. An AppleScript loop with no match does exit with 0. Not checked: a real iTerm2.

## Acceptance criteria

- [ ] With no session of that id, the script exits with a non-zero code, so the next target gets the line.
- [ ] The script does not start iTerm2 when it does not run.
- [ ] A test checks the script, and a manual check in iTerm2 shows both cases.
