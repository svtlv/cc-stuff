---
worth: yes
added: 2026-12-14
where: autopilot/skills/autopilot/scripts/autopilot_driver/ (a new module `notifier.py` next to watchdog.py), autopilot/skills/autopilot-setup/references/notifications.md
finding_key: autopilot-telegram-notifier
priority: P2
---
# Add a Telegram notifier, so a user away from the terminal learns of questions, results and problems

## Goal

Owner decision of 2026-12-14: Telegram only, and the same principle as ralphex. The user creates a bot. Autopilot sends messages through the Telegram Bot API with a bot token and a chat id from the user-level config. A separate driver process, the notifier, does it. It is a plain process built as the watchdog is, not a real service. It reports an open question, finished work (a story, the flow) and a problem. The user can send the bot command `/status` in the same chat to get the state of the flow and the status of the stories. Other messengers (WhatsApp and others) are out of scope.

```
flow files + question queue ──► notifier (notifier) ──► Telegram Bot API ──► chat of the user
   (read only)                      ▲  rules, dedupe        sendMessage
                                    └── /status from the allowlisted chat (getUpdates)
```
**Note:** the notifier only reads the flow state. It never stops or delays a flow.

## Shape of the notifier

It is a plain process of the driver, one for each state root, like the watchdog (`watchdog.py`, `watchdogjob.py`, "The Watchdog" in `control.md`). It has a lock, a folder of its own in the state root, a state file and a log. It is no separate program, repository, container or server. It has no OS service or job of its own: no systemd unit, LaunchAgent or scheduled task.

| Part | Name |
|---|---|
| Module | `notifier.py` beside `watchdog.py` (a start module `notifierjob.py` if the code is long) |
| Commands | `AP notifier status` and `AP notifier stop`; hidden `run` and `ensure`, as `AP watchdog` has |
| Folder | `notifier/` in the state root, with `run.lock`, `state.json` and `notifier.log` |

`notify.py` and `AP notifications` stay as they are: they set up and test the end-of-run channels of ralphex. The notifier sends driver events. No module or command has the name `notifier` today.

Start and end:

- The driver starts it at the same points as the watchdog (session start, `flow start`, `flow next`), only when it is switched on.
- The watchdog already has an OS job. A check of the watchdog starts the notifier again after a crash.
- After the idle time with no work it ends with code 0 and gets no restart, as the watchdog does (`IDLE_S`, 30 minutes).
- Consequence: with no active flow it ends. So `/status` answers only while the notifier runs. A message that came while it was off waits in Telegram, and the notifier reads it at its next start.

## How ralphex does it

ralphex reads these keys from its global config: `notify_channels` (the list of on channels, with `telegram`), `notify_telegram_token` (secret, from BotFather), `notify_telegram_chat` (a chat id, or a channel name) and `notify_timeout_ms`. `notify.py` sends the same way: one `sendMessage` call to `https://api.telegram.org/bot<token>/sendMessage`. ralphex only sends. It never calls `getUpdates`.

Recommendation: reuse `notify_telegram_token` and `notify_telegram_chat` from the global ralphex config. A user who has ralphex notifications set up needs no second setup. The notifier needs its own on-switch, because `notify_channels` turns on the messages of ralphex.

## Evidence

Seen on 2026-12-13 and 2026-12-14 in the flow `flow-20261213-093002-6bc7` (autopilot 2.2.0). Each plan question showed only in the chat. The host push tool answered "Mobile push not sent (Remote Control inactive)" each time. The queue takes the recommended answer after 30 minutes. The user was at the terminal and replied in time. A user away from it would not learn of the question.

What exists today:

- ralphex channels (Telegram, Slack, email, webhook, custom script) report only the end of a run, not a question. Setup is `autopilot-setup/references/notifications.md`; `notify.py` reads the global ralphex config and sends one test message.
- `wake.notify` (`wake.py`) shows a desktop notice with `osascript` or `notify-send`. It does nothing on Windows ([item](20261206-autopilot-windows-desktop-notification.md)). It goes to the machine of the flow, not to a phone.
- `qnudge.py` and `supervisor/attention.py` type wake lines into the chat. They need a chat or a terminal tab. `question shown --nudge` makes no message outside the machine.
- `watchdog.py` restarts lost supervisors, wakes chats and sends no message to the user.
- `AP flow status` (`waiting.status_view`) gives the data for a status reply. The layout is "The Status of All Stories" in `monitoring.md`.

Missing: a Telegram message for an open question, for a done story or flow and for a problem, with no chat open. No status on request from Telegram.

## Open questions for the design

- Answering a question from Telegram was NOT requested. Decide later if it is allowed. Status is read only.
- Only one process can long-poll `getUpdates` of one bot. ralphex only sends, so there should be no conflict. Confirm it, and decide what the notifier does when another poller (a bot of the user) holds the bot: fail soft with a clear check line.
- `setMyCommands` replaces the command list of a bot for its scope. On a bot shared with another program, use a scope of only this chat, or do not register.
- Reuse the bot of ralphex as recommended, or allow a separate bot. A shared bot also receives replies, so check both.
- Message text: the question title and options only, or a short summary. Decide how long it may be.

## Acceptance criteria

- [ ] The notifier runs with no chat open, as a driver process of its own. Its failure or a slow network never stops, delays or changes a flow. A send has a timeout and retries later.
- [ ] A message goes out for: a new open question, a story done, the flow done, and a problem (`failed`, a stopped conductor, a limit with no reset, a lost run that needs the user).
- [ ] No message for routine progress lines (task done, phase start). A repeated problem gives one message, then a reminder at a set interval.
- [ ] A restart of the notifier sends no event twice. It keeps a record of the sent events in `state.json`.
- [ ] Status is the bot command `/status`. `/status@<botname>` works too. The reply reuses the layout of "The Status of All Stories" and lists open questions. It changes nothing.
- [ ] The notifier registers `/status` with the Bot API (`setMyCommands`), so it shows in the command menu of the bot.
- [ ] Other text and unknown commands start no flow action. An unknown command from the allowlisted chat may get a one-line hint.
- [ ] With more than one active flow, `/status` shows each one, short. With none, it says so.
- [ ] The token and the chat id come from `notify_telegram_token` and `notify_telegram_chat` of the user-level ralphex config, with no copy. Setup needs no second entry for a user who has them.
- [ ] The token lives only in the user-level config or the environment. It is never in a repository file, a log, a chat or a message.
- [ ] Only an allowlisted chat or user gets a reply. Other senders get no reply.
- [ ] The text sent to the outside holds no secret, code or diff. A test with a secret in a question title proves it.
- [ ] It is off by default until the user sets it up. A switched-off notifier is never started.
- [ ] One notifier runs for each state root, under a lock. The watchdog starts it again after a crash. A normal idle end gets no restart. `/status` is documented to answer only while it runs.
- [ ] No OS service or job is made for it.
- [ ] Setup flow in `autopilot-setup`, a check in `AP doctor` and `AP notifier status`, with an optional test message after a yes.
- [ ] Windows, macOS and Linux work. Claude Code and Codex both work.
- [ ] `control.md`, `notifications.md`, `monitoring.md` and the README of the plugin describe it. Tests cover the rules, the dedupe, the allowlist and the status reply, with a fake Telegram API and no network.

## Related work

- [Send a desktop notification on Windows](20261206-autopilot-windows-desktop-notification.md): the local notice stays separate.
- [Keep notification secrets of a run log out of the chat](20261207-autopilot-runner-log-notification-secrets.md): must come first or together, because a send error can hold a token.
- [Wake the chat for a question that it never showed](20261209-autopilot-question-never-shown-no-wake-up.md) and [Wake the chat for a done flow with no final report](20261209-autopilot-done-flow-report-no-wake-up.md): the notifier covers the user, not the chat. Keep both.
- [Show the flow in a live terminal view](20261210-autopilot-flow-top-terminal-view.md) and [Show the flow live in the orchestrator chat](20261210-autopilot-live-flow-view-in-chat.md): share one read-only snapshot of the flow.
- [Extract the autopilot driver as a CLI tool](20261213-autopilot-extract-the-cli-to-its-own-repository.md): the notifier moves with the driver. Build it so it moves easily.
